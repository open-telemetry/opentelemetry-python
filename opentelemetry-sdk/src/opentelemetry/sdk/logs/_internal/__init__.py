# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import abc
import atexit
import base64
import concurrent.futures
import json
import logging
import os
import threading
import warnings
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from functools import partial
from os import environ
from threading import Lock
from time import time_ns
from typing import (  # noqa
    Any,
    Tuple,
    Union,
    cast,
    overload,
)
from weakref import WeakMethod, WeakSet

from typing_extensions import Never

from opentelemetry.attributes import BoundedAttributes
from opentelemetry.context import get_current
from opentelemetry.context.context import Context
from opentelemetry.logs import Logger as APILogger
from opentelemetry.logs import LoggerProvider as APILoggerProvider
from opentelemetry.logs import (
    LogRecord,
    NoOpLogger,
    SeverityNumber,
)
from opentelemetry.metrics import MeterProvider, get_meter_provider
from opentelemetry.sdk.environment_variables import (
    OTEL_ATTRIBUTE_COUNT_LIMIT,
    OTEL_ATTRIBUTE_VALUE_LENGTH_LIMIT,
    OTEL_LOGRECORD_ATTRIBUTE_COUNT_LIMIT,
    OTEL_LOGRECORD_ATTRIBUTE_VALUE_LENGTH_LIMIT,
    OTEL_PYTHON_SDK_INTERNAL_METRICS_ENABLED,
    OTEL_SDK_DISABLED,
)
from opentelemetry.sdk.environment_variables._internal import (
    parse_boolean_environment_variable,
)
from opentelemetry.sdk.logs._internal._exceptions import (
    _copy_log_record_with_exception,
    _create_log_record_with_exception,
    _set_log_record_exception_attributes,
)
from opentelemetry.sdk.logs._internal._logger_metrics import (
    LoggerMetricsT,
    create_logger_metrics,
)
from opentelemetry.sdk.resources import (
    Resource,
    _get_process_dependent_resource,
)
from opentelemetry.sdk.util import ns_to_iso_str
from opentelemetry.sdk.util._configurator import RuleBasedConfigurator
from opentelemetry.sdk.util.instrumentation import (
    InstrumentationScope,
)
from opentelemetry.trace import (
    format_span_id,
    format_trace_id,
    get_current_span,
)
from opentelemetry.util.types import AnyValue, Attributes

# pylint: disable=too-many-lines

_DEFAULT_OTEL_ATTRIBUTE_COUNT_LIMIT = 128
_ENV_VALUE_UNSET = ""

_logger = logging.getLogger(__name__)


class BytesEncoder(json.JSONEncoder):
    def default(self, o):
        if isinstance(o, bytes):
            return base64.b64encode(o).decode()
        return super().default(o)


class LogRecordDroppedAttributesWarning(UserWarning):
    """Custom warning to indicate dropped log attributes due to limits.

    This class is used to filter and handle these specific warnings separately
    from other warnings, ensuring that they are only shown once without
    interfering with default user warnings.
    """


warnings.simplefilter("once", LogRecordDroppedAttributesWarning)


class LogRecordLimits:
    """This class is based on a SpanLimits class in the Tracing module.

    This class represents the limits that should be enforced on recorded data such as events, links, attributes etc.

    This class does not enforce any limits itself. It only provides a way to read limits from env,
    default values and from user provided arguments.

    All limit arguments must be either a non-negative integer, ``None`` or ``LogRecordLimits.UNSET``.

    - All limit arguments are optional.
    - If a limit argument is not set, the class will try to read its value from the corresponding
      environment variable.
    - If the environment variable is not set, the default value, if any, will be used.

    Limit precedence:

    - If a model specific limit is set, it will be used.
    - Else if the corresponding global limit is set, it will be used.
    - Else if the model specific limit has a default value, the default value will be used.
    - Else if the global limit has a default value, the default value will be used.

    Args:
        max_attributes: Maximum number of attributes that can be added to a log record (global fallback).
            Environment variable: ``OTEL_ATTRIBUTE_COUNT_LIMIT``
            Default: {_DEFAULT_OTEL_ATTRIBUTE_COUNT_LIMIT}
        max_attribute_length: Maximum length an attribute value can have (global fallback). Values
            longer than the specified length will be truncated.
        max_log_record_attributes: Maximum number of attributes that can be added to a log record.
            Environment variable: ``OTEL_LOGRECORD_ATTRIBUTE_COUNT_LIMIT``
            Falls back to ``max_attributes`` when unset.
        max_log_record_attribute_length: Maximum length a log record attribute value can have.
            Environment variable: ``OTEL_LOGRECORD_ATTRIBUTE_VALUE_LENGTH_LIMIT``
            Falls back to ``max_attribute_length`` when unset.
    """

    UNSET = -1

    def __init__(
        self,
        *,
        max_attributes: int | None = None,
        max_attribute_length: int | None = None,
        max_log_record_attributes: int | None = None,
        max_log_record_attribute_length: int | None = None,
    ):
        # global attribute count
        global_max_attributes = self._from_env_if_absent(max_attributes, OTEL_ATTRIBUTE_COUNT_LIMIT)
        self.max_attributes = (
            global_max_attributes if global_max_attributes is not None else _DEFAULT_OTEL_ATTRIBUTE_COUNT_LIMIT
        )

        # global attribute length
        self.max_attribute_length = self._from_env_if_absent(
            max_attribute_length,
            OTEL_ATTRIBUTE_VALUE_LENGTH_LIMIT,
        )

        self.max_log_record_attributes = self._from_env_if_absent(
            max_log_record_attributes,
            OTEL_LOGRECORD_ATTRIBUTE_COUNT_LIMIT,
            default=self.max_attributes,
        )

        self.max_log_record_attribute_length = self._from_env_if_absent(
            max_log_record_attribute_length,
            OTEL_LOGRECORD_ATTRIBUTE_VALUE_LENGTH_LIMIT,
            default=self.max_attribute_length,
        )

    def __repr__(self):
        return (
            f"{type(self).__name__}("
            f"max_attributes={self.max_attributes}, "
            f"max_attribute_length={self.max_attribute_length}, "
            f"max_log_record_attributes={self.max_log_record_attributes}, "
            f"max_log_record_attribute_length={self.max_log_record_attribute_length})"
        )

    @classmethod
    def _from_env_if_absent(cls, value: int | None, env_var: str, default: int | None = None) -> int | None:
        if value == cls.UNSET:
            return None

        err_msg = "{} must be a non-negative integer but got {}"

        # if no value is provided for the limit, try to load it from env
        if value is None:
            # return default value if env var is not set
            if env_var not in environ:
                return default

            str_value = environ.get(env_var, "").strip().lower()
            if str_value == _ENV_VALUE_UNSET:
                return None

            try:
                value = int(str_value)
            except ValueError:
                raise ValueError(err_msg.format(env_var, str_value))

        if value < 0:
            raise ValueError(err_msg.format(env_var, value))
        return value


@dataclass(frozen=True, slots=True)
class ReadableLogRecord:
    """Readable LogRecord should be kept exactly in-sync with ReadWriteLogRecord, only difference is the frozen=True param."""

    log_record: LogRecord
    resource: Resource
    instrumentation_scope: InstrumentationScope | None = None
    limits: LogRecordLimits | None = None

    @property
    def dropped_attributes(self) -> int:
        if isinstance(self.log_record.attributes, BoundedAttributes):
            return self.log_record.attributes.dropped
        return 0

    def to_json(self, indent: int | None = 4) -> str:
        return json.dumps(
            {
                "body": self.log_record.body,
                "severity_number": self.log_record.severity_number.value
                if self.log_record.severity_number is not None
                else None,
                "severity_text": self.log_record.severity_text,
                "attributes": (dict(self.log_record.attributes) if bool(self.log_record.attributes) else None),
                "dropped_attributes": self.dropped_attributes,
                "timestamp": ns_to_iso_str(self.log_record.timestamp)
                if self.log_record.timestamp is not None
                else None,
                "observed_timestamp": ns_to_iso_str(self.log_record.observed_timestamp),
                "trace_id": (
                    f"0x{format_trace_id(self.log_record.trace_id)}" if self.log_record.trace_id is not None else ""
                ),
                "span_id": (
                    f"0x{format_span_id(self.log_record.span_id)}" if self.log_record.span_id is not None else ""
                ),
                "trace_flags": self.log_record.trace_flags,
                "resource": json.loads(self.resource.to_json()),
                "instrumentation_scope": json.loads(self.instrumentation_scope.to_json())
                if self.instrumentation_scope is not None
                else None,
                "event_name": self.log_record.event_name if self.log_record.event_name else "",
            },
            indent=indent,
            cls=BytesEncoder,
        )


@dataclass(slots=True)
class ReadWriteLogRecord:
    """A ReadWriteLogRecord instance represents an event being logged.
    ReadWriteLogRecord instances are created and emitted via `Logger`
    every time something is logged. They contain all the information
    pertinent to the event being logged.
    """

    log_record: LogRecord
    resource: Resource | None = Resource.create({})
    instrumentation_scope: InstrumentationScope | None = None
    limits: LogRecordLimits = field(default_factory=LogRecordLimits)

    def __post_init__(self):
        self.log_record.attributes = BoundedAttributes(
            maxlen=self.limits.max_log_record_attributes,
            attributes=self.log_record.attributes if self.log_record.attributes else None,
            immutable=False,
            max_value_len=self.limits.max_log_record_attribute_length,
            extended_attributes=True,
        )
        if self.dropped_attributes > 0:
            warnings.warn(
                "Log record attributes were dropped due to limits",
                LogRecordDroppedAttributesWarning,
                stacklevel=2,
            )

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, ReadWriteLogRecord):
            return NotImplemented
        return (
            self.log_record == other.log_record
            and self.resource == other.resource
            and self.instrumentation_scope == other.instrumentation_scope
            and self.limits == other.limits
        )

    @property
    def dropped_attributes(self) -> int:
        if isinstance(self.log_record.attributes, BoundedAttributes):
            return self.log_record.attributes.dropped
        return 0

    @classmethod
    def _from_api_log_record(
        cls,
        *,
        record: LogRecord,
        resource: Resource,
        instrumentation_scope: InstrumentationScope | None = None,
        limits: LogRecordLimits | None = None,
    ) -> ReadWriteLogRecord:
        return cls(
            log_record=record,
            resource=resource,
            instrumentation_scope=instrumentation_scope,
            **({} if limits is None else {"limits": limits}),
        )


class LogRecordProcessor(abc.ABC):
    """Interface to hook the log record emitting action.

    Log processors can be registered directly using
    :func:`LoggerProvider.add_log_record_processor` and they are invoked
    in the same order as they were registered.

    Implementers of custom log processors should be aware of the following:

    Error Handling
    --------------
    According to the OpenTelemetry error handling principles, the SDK should
    not throw unhandled exceptions at runtime. When implementing a custom
    ``LogRecordProcessor``, it is the **processor's responsibility** to handle
    any exceptions that may be raised by the exporter's ``export()`` method.

    The ``LogRecordExporter.export()`` method may raise exceptions (e.g.,
    network errors, timeouts). If these exceptions are not caught, they will
    propagate up and potentially crash the application.

    Custom processor implementations should wrap exporter calls in a
    try/except block. See ``SimpleLogRecordProcessor`` for a reference
    implementation::

        def on_emit(self, log_record: ReadWriteLogRecord):
            try:
                self._exporter.export((log_record,))
            except Exception:  # pylint: disable=broad-exception-caught
                logger.exception("Exception while exporting logs.")

    The ``BatchLogRecordProcessor`` handles this implicitly since export
    operations occur in a background thread where exceptions cannot bubble
    up to the caller.
    """

    @abc.abstractmethod
    def on_emit(self, log_record: ReadWriteLogRecord) -> None:
        """Emits the ``ReadWriteLogRecord``.

        Implementers should handle any exceptions raised during log processing
        to prevent application crashes. See the class docstring for details
        on error handling expectations.
        """

    def enabled(  # pylint: disable=no-self-use,unused-argument
        self,
        *,
        context: Context | None = None,
        instrumentation_scope: InstrumentationScope | None = None,
        severity_number: SeverityNumber | None = None,
        event_name: str | None = None,
    ) -> bool:
        """Returns whether this processor would emit a record for the given arguments.

        Processors that support filtering MAY override this method. The default
        implementation returns ``True``.
        """
        return True

    @abc.abstractmethod
    def shutdown(self, timeout_millis: float = 30_000, **_kwargs: Never) -> None:
        """Called when a :class:`opentelemetry.sdk.logs.LoggerProvider` is shutdown.

        Args:
            timeout_millis: The maximum amount of time to wait for the shutdown
                to complete, in milliseconds.
        """

    @abc.abstractmethod
    def force_flush(self, timeout_millis: int = 30000) -> bool:
        """Export all the received logs to the configured Exporter that have not yet
        been exported.

        Args:
            timeout_millis: The maximum amount of time to wait for logs to be
                exported.

        Returns:
            False if the timeout is exceeded, True otherwise.
        """


# Temporary fix until https://github.com/PyCQA/pylint/issues/4098 is resolved
# pylint:disable=no-member
class SynchronousMultiLogRecordProcessor(LogRecordProcessor):
    """Implementation of class:`LogRecordProcessor` that forwards all received
    events to a list of log processors sequentially.

    The underlying log processors are called in sequential order as they were
    added.
    """

    def __init__(self) -> None:
        # use a tuple to avoid race conditions when adding a new log and
        # iterating through it on "emit".
        self._log_record_processors = ()  # type: tuple[LogRecordProcessor, ...]
        self._lock = threading.Lock()

    def add_log_record_processor(self, log_record_processor: LogRecordProcessor) -> None:
        """Adds a Logprocessor to the list of log processors handled by this instance"""
        with self._lock:
            self._log_record_processors += (log_record_processor,)

    def on_emit(self, log_record: ReadWriteLogRecord) -> None:
        for lp in self._log_record_processors:
            lp.on_emit(log_record)

    def enabled(
        self,
        *,
        context: Context | None = None,
        instrumentation_scope: InstrumentationScope | None = None,
        severity_number: SeverityNumber | None = None,
        event_name: str | None = None,
    ) -> bool:
        for lp in self._log_record_processors:
            if lp.enabled(
                context=context,
                instrumentation_scope=instrumentation_scope,
                severity_number=severity_number,
                event_name=event_name,
            ):
                return True
        return False

    def shutdown(self, timeout_millis: float = 30_000, **_kwargs: Never) -> None:
        """Shutdown the log processors one by one

        Args:
            timeout_millis: The maximum amount of time to wait for all log
                processors to shut down. Each log processor is passed the time
                remaining until the deadline. Log processors are still shut down
                (with a timeout of 0) once the deadline has passed, so that they
                release their resources.
        """
        deadline_ns = time_ns() + int(timeout_millis * 1e6)
        for lp in self._log_record_processors:
            lp.shutdown(timeout_millis=max(0, (deadline_ns - time_ns()) / 1e6))

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        """Force flush the log processors one by one

        Args:
            timeout_millis: The maximum amount of time to wait for logs to be
                exported. If the first n log processors exceeded the timeout
                then remaining log processors will not be flushed.

        Returns:
            True if all the log processors flushes the logs within timeout,
            False otherwise.
        """
        deadline_ns = time_ns() + timeout_millis * 1000000
        all_flushed = True
        for lp in self._log_record_processors:
            current_ts = time_ns()
            if current_ts >= deadline_ns:
                return False

            if lp.force_flush((deadline_ns - current_ts) // 1000000) is False:
                all_flushed = False

        return all_flushed


class ConcurrentMultiLogRecordProcessor(LogRecordProcessor):
    """Implementation of :class:`LogRecordProcessor` that forwards all received
    events to a list of log processors in parallel.

    Calls to the underlying log processors are forwarded in parallel by
    submitting them to a thread pool executor and waiting until each log
    processor finished its work.

    Args:
        max_workers: The number of threads managed by the thread pool executor
            and thus defining how many log processors can work in parallel.
    """

    def __init__(self, max_workers: int = 2) -> None:
        # use a tuple to avoid race conditions when adding a new log and
        # iterating through it on "emit".
        self._log_record_processors = ()  # type: tuple[LogRecordProcessor, ...]
        self._lock = threading.Lock()
        self._executor = concurrent.futures.ThreadPoolExecutor(max_workers=max_workers)
        self._shutdown = False

    def add_log_record_processor(self, log_record_processor: LogRecordProcessor) -> None:
        with self._lock:
            self._log_record_processors += (log_record_processor,)

    def _submit_and_wait(
        self,
        func: Callable[[LogRecordProcessor], Callable[..., None]],
        *args: Any,
        **kwargs: Any,
    ):
        with self._lock:
            if self._shutdown:
                return
            futures = [self._executor.submit(func(lp), *args, **kwargs) for lp in self._log_record_processors]
        for future in futures:
            future.result()

    def on_emit(self, log_record: ReadWriteLogRecord) -> None:
        self._submit_and_wait(lambda lp: lp.on_emit, log_record)

    def enabled(
        self,
        *,
        context: Context | None = None,
        instrumentation_scope: InstrumentationScope | None = None,
        severity_number: SeverityNumber | None = None,
        event_name: str | None = None,
    ) -> bool:
        if self._shutdown:
            return False
        for lp in self._log_record_processors:
            if lp.enabled(
                context=context,
                instrumentation_scope=instrumentation_scope,
                severity_number=severity_number,
                event_name=event_name,
            ):
                return True
        return False

    @staticmethod
    def _shutdown_processor(lp: LogRecordProcessor, deadline_ns: int) -> None:
        lp.shutdown(timeout_millis=max(0, (deadline_ns - time_ns()) / 1e6))

    def _submit_shutdown(
        self, deadline_ns: int
    ) -> tuple[list[concurrent.futures.Future[None]], list[LogRecordProcessor]]:
        futures: list[concurrent.futures.Future[None]] = []
        fallback_processors: list[LogRecordProcessor] = []
        for lp in self._log_record_processors:
            try:
                futures.append(self._executor.submit(self._shutdown_processor, lp, deadline_ns))
            except RuntimeError:
                # ThreadPoolExecutor refuses new submissions during interpreter exit
                # because threading._shutdown() runs before atexit hooks.
                fallback_processors.append(lp)
        return futures, fallback_processors

    @staticmethod
    def _run_and_collect_first_exc(
        tasks: Iterable[Callable[[], Any]],
        first_exc: Exception | None,
    ) -> Exception | None:
        for task in tasks:
            try:
                task()
            except Exception as exc:  # pylint: disable=broad-exception-caught
                if first_exc is None:
                    first_exc = exc
                else:
                    _logger.exception("Exception while calling LogRecordProcessor.shutdown.")
        return first_exc

    def shutdown(self, timeout_millis: float = 30_000, **_kwargs: Never) -> None:
        """Shutdown the log processors in parallel.

        Args:
            timeout_millis: The maximum amount of time to wait for all log
                processors to shut down. Each log processor is passed the time
                remaining until the deadline when its shutdown starts, which can
                be later than this call if there are more log processors than
                worker threads. Log processors whose shutdown starts after the
                deadline are still shut down, with a timeout of 0. This call
                returns at the deadline even if some log processors are still
                shutting down.
        """
        deadline_ns = time_ns() + int(timeout_millis * 1e6)
        with self._lock:
            if self._shutdown:
                return
            self._shutdown = True
            futures, fallback_processors = self._submit_shutdown(deadline_ns)
        try:
            first_exc = self._run_and_collect_first_exc(
                (partial(self._shutdown_processor, lp, deadline_ns) for lp in fallback_processors),
                None,
            )
            if futures:
                done_futures, _ = concurrent.futures.wait(futures, max(0, (deadline_ns - time_ns()) / 1e9))
                first_exc = self._run_and_collect_first_exc(
                    (future.result for future in done_futures),
                    first_exc,
                )
            if first_exc is not None:
                raise first_exc
        finally:
            # Return at the deadline instead of waiting on log processors or
            # in-flight operations still running on the executor.
            self._executor.shutdown(wait=False)

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        """Force flush the log processors in parallel.

        Args:
            timeout_millis: The maximum amount of time to wait for logs to be
                exported.

        Returns:
            True if all the log processors flushes the logs within timeout,
            False otherwise.
        """
        with self._lock:
            if self._shutdown:
                return False
            futures = [self._executor.submit(lp.force_flush, timeout_millis) for lp in self._log_record_processors]

        done_futures, not_done_futures = concurrent.futures.wait(futures, timeout_millis / 1e3)

        if not_done_futures:
            return False

        for future in done_futures:
            if future.result() is False:
                return False

        return True


@dataclass
class _LoggerConfig:
    is_enabled: bool = True
    minimum_severity: SeverityNumber = SeverityNumber.UNSPECIFIED
    trace_based: bool = False

    @classmethod
    def default(cls) -> _LoggerConfig:
        return _LoggerConfig()


class Logger(APILogger):
    def __init__(
        self,
        resource: Resource,
        multi_log_record_processor: SynchronousMultiLogRecordProcessor | ConcurrentMultiLogRecordProcessor,
        instrumentation_scope: InstrumentationScope,
        *,
        logger_metrics: LoggerMetricsT,
        log_record_limits: LogRecordLimits | None = None,
        _logger_config: _LoggerConfig,
    ):
        super().__init__(
            instrumentation_scope.name,
            instrumentation_scope.version,
            instrumentation_scope.schema_url,
            instrumentation_scope.attributes,
        )
        self._resource = resource
        self._multi_log_record_processor = multi_log_record_processor
        self._instrumentation_scope = instrumentation_scope
        self._logger_metrics = logger_metrics
        self._logger_config = _logger_config
        self._log_record_limits = log_record_limits or LogRecordLimits()

    def enabled(
        self,
        *,
        context: Context | None = None,
        severity_number: SeverityNumber | None = None,
        event_name: str | None = None,
        **_kwargs: Never,
    ) -> bool:
        if not self._logger_config.is_enabled:
            return False
        if (
            severity_number is not None
            and severity_number is not SeverityNumber.UNSPECIFIED
            and severity_number < self._logger_config.minimum_severity
        ):
            return False
        if self._logger_config.trace_based:
            span_context = get_current_span(context).get_span_context()
            if span_context.is_valid and not span_context.trace_flags.sampled:
                return False
        return self._multi_log_record_processor.enabled(
            context=context,
            instrumentation_scope=self._instrumentation_scope,
            severity_number=severity_number,
            event_name=event_name,
        )

    def _set_logger_config(self, logger_config: _LoggerConfig) -> None:
        self._logger_config = logger_config

    def _set_resource(self, resource: Resource) -> None:
        self._resource = resource

    @property
    def instrumentation_scope(self):
        return self._instrumentation_scope

    @property
    def resource(self):
        return self._resource

    # pylint: disable=arguments-differ,too-many-locals
    def emit(
        self,
        record: LogRecord | None = None,
        *,
        timestamp: int | None = None,
        observed_timestamp: int | None = None,
        context: Context | None = None,
        severity_number: SeverityNumber | None = None,
        severity_text: str | None = None,
        body: AnyValue | None = None,
        attributes: Attributes = None,
        event_name: str | None = None,
        exception: BaseException | None = None,
        **_kwargs: Never,
    ) -> None:
        """Emits the :class:`ReadWriteLogRecord` by setting instrumentation scope
        and forwarding to the processor.
        """
        if not self._logger_config.is_enabled:
            return
        self._logger_metrics.emit_log()
        instrumentation_scope = self._instrumentation_scope
        if record is not None:
            if isinstance(record, ReadWriteLogRecord):
                instrumentation_scope = record.instrumentation_scope
                api_record = record.log_record
            else:
                api_record = record
            context = api_record.context
            severity_number = api_record.severity_number
            event_name = api_record.event_name
        else:
            context = context or get_current()
        # Skip building the record when no processor would accept it.
        if not self._multi_log_record_processor.enabled(
            context=context,
            instrumentation_scope=instrumentation_scope,
            severity_number=severity_number,
            event_name=event_name,
        ):
            return
        # If a record is provided, use it directly
        if record is not None:
            if not isinstance(record, ReadWriteLogRecord):
                if record.exception is not None:
                    record = _copy_log_record_with_exception(record)
                # pylint:disable=protected-access
                writable_record = ReadWriteLogRecord._from_api_log_record(
                    record=record,
                    resource=self._resource,
                    instrumentation_scope=self._instrumentation_scope,
                    limits=self._log_record_limits,
                )
            else:
                _set_log_record_exception_attributes(record.log_record)
                writable_record = record
        else:
            # Create a record from individual parameters
            log_record = _create_log_record_with_exception(
                timestamp=timestamp,
                observed_timestamp=observed_timestamp,
                context=context,
                severity_number=severity_number,
                severity_text=severity_text,
                body=body,
                attributes=attributes,
                event_name=event_name,
                exception=exception,
            )
            # pylint:disable=protected-access
            writable_record = ReadWriteLogRecord._from_api_log_record(
                record=log_record,
                resource=self._resource,
                instrumentation_scope=self._instrumentation_scope,
                limits=self._log_record_limits,
            )

        self._multi_log_record_processor.on_emit(writable_record)


_LoggerConfiguratorT = Callable[[InstrumentationScope], _LoggerConfig]
_RuleBasedLoggerConfigurator = RuleBasedConfigurator[_LoggerConfig]


def _default_logger_configurator(
    _logger_scope: InstrumentationScope,
) -> _LoggerConfig:
    return _LoggerConfig.default()


def _disable_logger_configurator(
    _logger_scope: InstrumentationScope,
) -> _LoggerConfig:
    return _LoggerConfig(is_enabled=False)


class LoggerProvider(APILoggerProvider):
    def __init__(
        self,
        resource: Resource | None = None,
        *,
        shutdown_on_exit: bool = True,
        multi_log_record_processor: SynchronousMultiLogRecordProcessor
        | ConcurrentMultiLogRecordProcessor
        | None = None,
        meter_provider: MeterProvider | None = None,
        log_record_limits: LogRecordLimits | None = None,
        _logger_configurator: _LoggerConfiguratorT | None = None,
    ):
        if resource is None:
            self._resource = Resource.create({})
        else:
            self._resource = resource
        self._multi_log_record_processor = multi_log_record_processor or SynchronousMultiLogRecordProcessor()
        self._logger_metrics = create_logger_metrics(
            meter_provider or get_meter_provider(),
            parse_boolean_environment_variable(OTEL_PYTHON_SDK_INTERNAL_METRICS_ENABLED),
        )
        disabled = environ.get(OTEL_SDK_DISABLED, "")
        self._disabled = disabled.lower().strip() == "true"
        self._logger_configurator = _logger_configurator or _default_logger_configurator
        self._log_record_limits = log_record_limits or LogRecordLimits()
        self._at_exit_handler = None
        if shutdown_on_exit:
            self._at_exit_handler = atexit.register(self.shutdown)
        self._logger_cache = {}
        self._logger_cache_lock = Lock()
        self._active_loggers: WeakSet[Logger] = WeakSet()
        self._active_loggers_lock = Lock()
        if hasattr(os, "register_at_fork"):
            weak_at_fork = WeakMethod(self._handle_fork)

            def _after_in_child() -> None:
                if at_fork := weak_at_fork():
                    at_fork()

            os.register_at_fork(after_in_child=_after_in_child)

    def _handle_fork(self) -> None:
        self._logger_cache_lock = Lock()
        self._active_loggers_lock = Lock()
        self._update_resource(_get_process_dependent_resource())

    @property
    def resource(self):
        return self._resource

    def _update_resource(self, resource: Resource) -> None:
        with self._active_loggers_lock:
            self._resource = self._resource.merge(resource)
            for logger in list(self._active_loggers):
                # pylint: disable-next=protected-access
                logger._set_resource(self._resource)

    def _get_logger_no_cache(
        self,
        name: str,
        version: str | None = None,
        schema_url: str | None = None,
        attributes: Attributes = None,
    ) -> Logger:
        scope = InstrumentationScope(name, version, schema_url, attributes)

        return Logger(
            self._resource,
            self._multi_log_record_processor,
            scope,
            logger_metrics=self._logger_metrics,
            _logger_config=self._apply_logger_configurator(scope),
            log_record_limits=self._log_record_limits,
        )

    def _get_logger_cached(
        self,
        name: str,
        version: str | None = None,
        schema_url: str | None = None,
    ) -> Logger:
        with self._logger_cache_lock:
            key = (name, version, schema_url)
            if key in self._logger_cache:
                return self._logger_cache[key]

            self._logger_cache[key] = self._get_logger_no_cache(name, version, schema_url)
            return self._logger_cache[key]

    def get_logger(
        self,
        name: str,
        version: str | None = None,
        schema_url: str | None = None,
        attributes: Attributes = None,
        **_kwargs: Never,
    ) -> APILogger:
        if self._disabled:
            return NoOpLogger(
                name,
                version=version,
                schema_url=schema_url,
                attributes=attributes,
            )
        logger = (
            self._get_logger_cached(name, version, schema_url)
            if attributes is None
            else self._get_logger_no_cache(name, version, schema_url, attributes)
        )
        with self._active_loggers_lock:
            self._active_loggers.add(logger)
        return logger

    def add_log_record_processor(self, log_record_processor: LogRecordProcessor):
        """Registers a new :class:`LogRecordProcessor` for this `LoggerProvider` instance.

        The log processors are invoked in the same order they are registered.
        """
        self._multi_log_record_processor.add_log_record_processor(log_record_processor)

    def _set_logger_configurator(self, *, logger_configurator: _LoggerConfiguratorT):
        """Set a new LoggerConfigurator for this LoggerProvider.

        Setting a new LoggerConfigurator will result in the configurator being called
        for each outstanding Logger and for any newly created loggers thereafter.
        Therefore, it is important that the provided function returns quickly.
        """
        self._logger_configurator = logger_configurator
        with self._active_loggers_lock:
            for logger in list(self._active_loggers):
                # pylint: disable-next=protected-access
                logger._set_logger_config(self._apply_logger_configurator(logger.instrumentation_scope))

    def _apply_logger_configurator(self, instrumentation_scope: InstrumentationScope) -> _LoggerConfig:
        try:
            return self._logger_configurator(instrumentation_scope)
        # pylint: disable-next=broad-exception-caught
        except Exception:
            _logger.exception(
                "logger configurator failed for scope '%s', using default config",
                instrumentation_scope.name,
            )
            return _LoggerConfig.default()

    def shutdown(self, timeout_millis: float = 30_000) -> None:
        """Shuts down the log processors.

        Args:
            timeout_millis: The maximum amount of time to wait for the log
                processors to shut down.
        """
        self._multi_log_record_processor.shutdown(timeout_millis=timeout_millis)
        if self._at_exit_handler is not None:
            atexit.unregister(self._at_exit_handler)
            self._at_exit_handler = None

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        """Force flush the log processors.

        Args:
            timeout_millis: The maximum amount of time to wait for logs to be
                exported.

        Returns:
            True if all the log processors flushes the logs within timeout,
            False otherwise.
        """
        return self._multi_log_record_processor.force_flush(timeout_millis)
