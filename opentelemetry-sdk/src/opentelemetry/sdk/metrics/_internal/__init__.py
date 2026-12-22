# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import os
import weakref
from atexit import register, unregister
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from logging import getLogger
from threading import Lock
from time import time_ns

from typing_extensions import Never

# This kind of import is needed to avoid Sphinx errors.
import opentelemetry.sdk.metrics
from opentelemetry.metrics import Counter as APICounter
from opentelemetry.metrics import Histogram as APIHistogram
from opentelemetry.metrics import Meter as APIMeter
from opentelemetry.metrics import MeterProvider as APIMeterProvider
from opentelemetry.metrics import NoOpMeter
from opentelemetry.metrics import ObservableCounter as APIObservableCounter
from opentelemetry.metrics import ObservableGauge as APIObservableGauge
from opentelemetry.metrics import (
    ObservableUpDownCounter as APIObservableUpDownCounter,
)
from opentelemetry.metrics import UpDownCounter as APIUpDownCounter
from opentelemetry.metrics import _Gauge as APIGauge
from opentelemetry.metrics._internal.instrument import (
    _histogram_advisory,
    _instrument_advisory,
)
from opentelemetry.sdk.environment_variables import (
    OTEL_METRICS_EXEMPLAR_FILTER,
    OTEL_SDK_DISABLED,
    parse_boolean_env_var,
    parse_enum_env_var,
)
from opentelemetry.sdk.metrics._internal.exceptions import MetricsTimeoutError
from opentelemetry.sdk.metrics._internal.exemplar import (
    AlwaysOffExemplarFilter,
    AlwaysOnExemplarFilter,
    ExemplarFilter,
    TraceBasedExemplarFilter,
)
from opentelemetry.sdk.metrics._internal.instrument import (
    _Counter,
    _Gauge,
    _Histogram,
    _ObservableCounter,
    _ObservableGauge,
    _ObservableUpDownCounter,
    _UpDownCounter,
)
from opentelemetry.sdk.metrics._internal.measurement_consumer import (
    MeasurementConsumer,
    SynchronousMeasurementConsumer,
)
from opentelemetry.sdk.metrics._internal.sdk_configuration import (
    SdkConfiguration,
)
from opentelemetry.sdk.resources import (
    Resource,
    _get_process_dependent_resource,
)
from opentelemetry.sdk.util._configurator import RuleBasedConfigurator
from opentelemetry.sdk.util.instrumentation import (
    InstrumentationScope,
)
from opentelemetry.util._once import Once
from opentelemetry.util.types import (
    Attributes,
)

_logger = getLogger(__name__)


@dataclass
class _MeterConfig:
    is_enabled: bool = True

    @classmethod
    def default(cls) -> _MeterConfig:
        return _MeterConfig()


class _ProxyMeterConfig:
    def __init__(self, config: _MeterConfig):
        self._config = config

    @property
    def is_enabled(self) -> bool:
        return self._config.is_enabled

    def update(self, config: _MeterConfig) -> None:
        self._config = config


class Meter(APIMeter):
    """See `opentelemetry.metrics.Meter`.

    Args:
        instrumentation_scope: Identifies the library this meter was created
            for. Every instrument created here carries it, and a ``View``
            matches its ``meter_name``, ``meter_version`` and
            ``meter_schema_url`` criteria against it.
        measurement_consumer: Handed to every instrument created here, and
            told about each asynchronous instrument so that collection can
            call back into it.
        _meter_config: The configuration this meter starts with. ``None``
            means ``_MeterConfig.default()``, which is enabled. It is
            wrapped in a ``_ProxyMeterConfig`` so that
            ``MeterProvider._set_meter_configurator`` can replace it later.
    """

    def __init__(
        self,
        instrumentation_scope: InstrumentationScope,
        measurement_consumer: MeasurementConsumer,
        *,
        _meter_config: _MeterConfig | None = None,
    ):
        super().__init__(
            name=instrumentation_scope.name,
            version=instrumentation_scope.version,
            schema_url=instrumentation_scope.schema_url,
        )
        self._instrumentation_scope = instrumentation_scope
        self._measurement_consumer = measurement_consumer
        self._instrument_id_instrument = {}
        self._instrument_registration_lock = Lock()
        self._meter_config = _ProxyMeterConfig(_meter_config or _MeterConfig.default())

    def _is_enabled(self) -> bool:
        return self._meter_config.is_enabled

    def _set_meter_config(self, meter_config: _MeterConfig) -> None:
        self._meter_config.update(meter_config)

    def create_counter(
        self,
        name,
        unit="",
        description="",
        *,
        _attributes_advisory: Sequence[str] | None = None,
        _opt_in_advisory: bool | None = None,
        **_kwargs: Never,
    ) -> APICounter:
        """Create or look up a counter on this meter.

        Args:
            name: The instrument name. It has to match
                ``[a-zA-Z][-_./a-zA-Z0-9]{0,254}``, and the constructor of
                the instrument raises if it does not. It is stripped and
                lower-cased for the identity check and lower-cased on the
                instrument itself.
            unit: The unit of measure, an ASCII string of at most 63
                characters. It is part of the instrument identity, so the
                same name with a different unit is a different instrument.
            description: Free-form text describing the instrument. It is
                part of the instrument identity as well.

        Returns:
            A ``Counter``. The same object comes back on every later call with
            the same name, unit and description, without a second instrument
            being built. A repeated call with a different advisory logs a
            warning.
        """
        advisory = _instrument_advisory(_attributes_advisory, _opt_in_advisory)

        with self._instrument_registration_lock:
            status = self._register_instrument(name, _Counter, unit, description, advisory)
            if not status.already_registered:
                self._instrument_id_instrument[status.instrument_id] = _Counter(
                    name,
                    self._instrumentation_scope,
                    self._measurement_consumer,
                    unit,
                    description,
                    _advisory=advisory,
                    _meter_config=self._meter_config,
                )
            instrument = self._instrument_id_instrument[status.instrument_id]

        if status.conflict:
            # FIXME #2558 go through all views here and check if this
            # instrument registration conflict can be fixed. If it can be, do
            # not log the following warning.
            self._log_instrument_registration_conflict(
                name,
                APICounter.__name__,
                unit,
                description,
                status,
            )
        return instrument

    def create_up_down_counter(
        self,
        name,
        unit="",
        description="",
        *,
        _attributes_advisory: Sequence[str] | None = None,
        _opt_in_advisory: bool | None = None,
        **_kwargs: Never,
    ) -> APIUpDownCounter:
        """Create or look up an up-down counter on this meter.

        Args:
            name: The instrument name. It has to match
                ``[a-zA-Z][-_./a-zA-Z0-9]{0,254}``, and the constructor of
                the instrument raises if it does not. It is stripped and
                lower-cased for the identity check and lower-cased on the
                instrument itself.
            unit: The unit of measure, an ASCII string of at most 63
                characters. It is part of the instrument identity.
            description: Free-form text describing the instrument. It is
                part of the instrument identity as well.

        Returns:
            An ``UpDownCounter``. The same object comes back on every later call with
            the same name, unit and description, without a second instrument
            being built. A repeated call with a different advisory logs a
            warning.
        """
        advisory = _instrument_advisory(_attributes_advisory, _opt_in_advisory)

        with self._instrument_registration_lock:
            status = self._register_instrument(name, _UpDownCounter, unit, description, advisory)
            if not status.already_registered:
                self._instrument_id_instrument[status.instrument_id] = _UpDownCounter(
                    name,
                    self._instrumentation_scope,
                    self._measurement_consumer,
                    unit,
                    description,
                    _advisory=advisory,
                    _meter_config=self._meter_config,
                )
            instrument = self._instrument_id_instrument[status.instrument_id]

        if status.conflict:
            # FIXME #2558 go through all views here and check if this
            # instrument registration conflict can be fixed. If it can be, do
            # not log the following warning.
            self._log_instrument_registration_conflict(
                name,
                APIUpDownCounter.__name__,
                unit,
                description,
                status,
            )
        return instrument

    def create_observable_counter(
        self,
        name,
        callbacks=None,
        unit="",
        description="",
        *,
        _attributes_advisory: Sequence[str] | None = None,
        _opt_in_advisory: bool | None = None,
        **_kwargs: Never,
    ) -> APIObservableCounter:
        """Create or look up an observable counter on this meter.

        Args:
            name: The instrument name. It has to match
                ``[a-zA-Z][-_./a-zA-Z0-9]{0,254}``, and the constructor of
                the instrument raises if it does not.
            callbacks: The callbacks the SDK invokes on every collection,
                each a callable or a generator yielding
                ``opentelemetry.metrics.Observation`` values. ``None``, the
                default, means the instrument reports nothing. Callbacks do
                not take part in the instrument identity, so the ones passed
                to a repeated call are discarded with the rest of that call.
            unit: The unit of measure, an ASCII string of at most 63
                characters. It is part of the instrument identity.
            description: Free-form text describing the instrument. It is
                part of the instrument identity as well.

        Returns:
            An ``ObservableCounter``. The same object comes back on every
            later call with the same name, unit and description, keeping the
            callbacks it was first given.
        """
        advisory = _instrument_advisory(_attributes_advisory, _opt_in_advisory)

        with self._instrument_registration_lock:
            status = self._register_instrument(name, _ObservableCounter, unit, description, advisory)
            if not status.already_registered:
                self._instrument_id_instrument[status.instrument_id] = _ObservableCounter(
                    name,
                    self._instrumentation_scope,
                    self._measurement_consumer,
                    callbacks,
                    unit,
                    description,
                    _advisory=advisory,
                    _meter_config=self._meter_config,
                )
            instrument = self._instrument_id_instrument[status.instrument_id]

        if not status.already_registered:
            self._measurement_consumer.register_asynchronous_instrument(instrument)

        if status.conflict:
            # FIXME #2558 go through all views here and check if this
            # instrument registration conflict can be fixed. If it can be, do
            # not log the following warning.
            self._log_instrument_registration_conflict(
                name,
                APIObservableCounter.__name__,
                unit,
                description,
                status,
            )
        return instrument

    def create_histogram(
        self,
        name: str,
        unit: str = "",
        description: str = "",
        *,
        explicit_bucket_boundaries_advisory: Sequence[float] | None = None,
        _attributes_advisory: Sequence[str] | None = None,
        _opt_in_advisory: bool | None = None,
        **_kwargs: Never,
    ) -> APIHistogram:
        """Create or look up a histogram on this meter.

        Args:
            name: The instrument name. It has to match
                ``[a-zA-Z][-_./a-zA-Z0-9]{0,254}``, and the constructor of
                the instrument raises if it does not.
            unit: The unit of measure, an ASCII string of at most 63
                characters. It is part of the instrument identity.
            description: Free-form text describing the instrument. It is
                part of the instrument identity as well.
            explicit_bucket_boundaries_advisory: The bucket boundaries this
                histogram suggests to whatever aggregates it, which a
                ``View`` naming an explicit aggregation overrides. ``None``,
                the default, means no suggestion. Anything that is not a
                sequence of numbers is replaced by ``None`` and logged at
                warning level, so a bad advisory does not stop the
                instrument from being created. The advisory is not part of
                the instrument identity.

        Returns:
            A ``Histogram``. The same object comes back on every later call
            with the same name, unit and description, keeping the advisory
            it was first given. A repeated call whose advisory differs from
            the first logs a warning naming the advisory already in force.
        """
        advisory = _histogram_advisory(_attributes_advisory, explicit_bucket_boundaries_advisory, _opt_in_advisory)

        with self._instrument_registration_lock:
            status = self._register_instrument(
                name,
                _Histogram,
                unit,
                description,
                advisory,
            )
            if not status.already_registered:
                self._instrument_id_instrument[status.instrument_id] = _Histogram(
                    name,
                    self._instrumentation_scope,
                    self._measurement_consumer,
                    unit,
                    description,
                    _advisory=advisory,
                    _meter_config=self._meter_config,
                )
            instrument = self._instrument_id_instrument[status.instrument_id]

        if status.conflict:
            # FIXME #2558 go through all views here and check if this
            # instrument registration conflict can be fixed. If it can be, do
            # not log the following warning.
            self._log_instrument_registration_conflict(
                name,
                APIHistogram.__name__,
                unit,
                description,
                status,
            )
        return instrument

    def create_gauge(
        self,
        name,
        unit="",
        description="",
        *,
        _attributes_advisory: Sequence[str] | None = None,
        _opt_in_advisory: bool | None = None,
        **_kwargs: Never,
    ) -> APIGauge:
        """Create or look up a synchronous gauge on this meter.

        Args:
            name: The instrument name. It has to match
                ``[a-zA-Z][-_./a-zA-Z0-9]{0,254}``, and the constructor of
                the instrument raises if it does not.
            unit: The unit of measure, an ASCII string of at most 63
                characters. It is part of the instrument identity.
            description: Free-form text describing the instrument. It is
                part of the instrument identity as well.

        Returns:
            A ``Gauge``. The same object comes back on every later call with
            the same name, unit and description, without a second instrument
            being built. A repeated call with a different advisory logs a
            warning.
        """
        advisory = _instrument_advisory(_attributes_advisory, _opt_in_advisory)

        with self._instrument_registration_lock:
            status = self._register_instrument(name, _Gauge, unit, description, advisory)
            if not status.already_registered:
                self._instrument_id_instrument[status.instrument_id] = _Gauge(
                    name,
                    self._instrumentation_scope,
                    self._measurement_consumer,
                    unit,
                    description,
                    _advisory=advisory,
                    _meter_config=self._meter_config,
                )
            instrument = self._instrument_id_instrument[status.instrument_id]

        if status.conflict:
            # FIXME #2558 go through all views here and check if this
            # instrument registration conflict can be fixed. If it can be, do
            # not log the following warning.
            self._log_instrument_registration_conflict(
                name,
                APIGauge.__name__,
                unit,
                description,
                status,
            )
        return instrument

    def create_observable_gauge(
        self,
        name,
        callbacks=None,
        unit="",
        description="",
        *,
        _attributes_advisory: Sequence[str] | None = None,
        _opt_in_advisory: bool | None = None,
        **_kwargs: Never,
    ) -> APIObservableGauge:
        """Create or look up an observable gauge on this meter.

        Args:
            name: The instrument name. It has to match
                ``[a-zA-Z][-_./a-zA-Z0-9]{0,254}``, and the constructor of
                the instrument raises if it does not.
            callbacks: The callbacks the SDK invokes on every collection,
                each a callable or a generator yielding
                ``opentelemetry.metrics.Observation`` values. ``None``, the
                default, means the instrument reports nothing. Callbacks do
                not take part in the instrument identity, so the ones passed
                to a repeated call are discarded with the rest of that call.
            unit: The unit of measure, an ASCII string of at most 63
                characters. It is part of the instrument identity.
            description: Free-form text describing the instrument. It is
                part of the instrument identity as well.

        Returns:
            An ``ObservableGauge``. The same object comes back on every
            later call with the same name, unit and description, keeping the
            callbacks it was first given.
        """
        advisory = _instrument_advisory(_attributes_advisory, _opt_in_advisory)

        with self._instrument_registration_lock:
            status = self._register_instrument(name, _ObservableGauge, unit, description, advisory)
            if not status.already_registered:
                self._instrument_id_instrument[status.instrument_id] = _ObservableGauge(
                    name,
                    self._instrumentation_scope,
                    self._measurement_consumer,
                    callbacks,
                    unit,
                    description,
                    _advisory=advisory,
                    _meter_config=self._meter_config,
                )
            instrument = self._instrument_id_instrument[status.instrument_id]

        if not status.already_registered:
            self._measurement_consumer.register_asynchronous_instrument(instrument)

        if status.conflict:
            # FIXME #2558 go through all views here and check if this
            # instrument registration conflict can be fixed. If it can be, do
            # not log the following warning.
            self._log_instrument_registration_conflict(
                name,
                APIObservableGauge.__name__,
                unit,
                description,
                status,
            )
        return instrument

    def create_observable_up_down_counter(
        self,
        name,
        callbacks=None,
        unit="",
        description="",
        *,
        _attributes_advisory: Sequence[str] | None = None,
        _opt_in_advisory: bool | None = None,
        **_kwargs: Never,
    ) -> APIObservableUpDownCounter:
        """Create or look up an observable up-down counter on this meter.

        Args:
            name: The instrument name. It has to match
                ``[a-zA-Z][-_./a-zA-Z0-9]{0,254}``, and the constructor of
                the instrument raises if it does not.
            callbacks: The callbacks the SDK invokes on every collection,
                each a callable or a generator yielding
                ``opentelemetry.metrics.Observation`` values. ``None``, the
                default, means the instrument reports nothing. Callbacks do
                not take part in the instrument identity, so the ones passed
                to a repeated call are discarded with the rest of that call.
            unit: The unit of measure, an ASCII string of at most 63
                characters. It is part of the instrument identity.
            description: Free-form text describing the instrument. It is
                part of the instrument identity as well.

        Returns:
            An ``ObservableUpDownCounter``. The same object comes back on
            every later call with the same name, unit and description,
            keeping the callbacks it was first given.
        """
        advisory = _instrument_advisory(_attributes_advisory, _opt_in_advisory)

        with self._instrument_registration_lock:
            status = self._register_instrument(name, _ObservableUpDownCounter, unit, description, advisory)
            if not status.already_registered:
                self._instrument_id_instrument[status.instrument_id] = _ObservableUpDownCounter(
                    name,
                    self._instrumentation_scope,
                    self._measurement_consumer,
                    callbacks,
                    unit,
                    description,
                    _advisory=advisory,
                    _meter_config=self._meter_config,
                )
            instrument = self._instrument_id_instrument[status.instrument_id]

        if not status.already_registered:
            self._measurement_consumer.register_asynchronous_instrument(instrument)

        if status.conflict:
            # FIXME #2558 go through all views here and check if this
            # instrument registration conflict can be fixed. If it can be, do
            # not log the following warning.
            self._log_instrument_registration_conflict(
                name,
                APIObservableUpDownCounter.__name__,
                unit,
                description,
                status,
            )
        return instrument


_EXEMPLAR_FILTERS: dict[str, type[ExemplarFilter]] = {
    "always_on": AlwaysOnExemplarFilter,
    "always_off": AlwaysOffExemplarFilter,
    "trace_based": TraceBasedExemplarFilter,
}


_MeterConfiguratorT = Callable[[InstrumentationScope], _MeterConfig]
_RuleBasedMeterConfigurator = RuleBasedConfigurator[_MeterConfig]


def _default_meter_configurator(
    _meter_scope: InstrumentationScope,
) -> _MeterConfig:
    return _MeterConfig.default()


def _disable_meter_configurator(
    _meter_scope: InstrumentationScope,
) -> _MeterConfig:
    return _MeterConfig(is_enabled=False)


class MeterProvider(APIMeterProvider):
    r"""See `opentelemetry.metrics.MeterProvider`.

    Args:
        metric_readers: Register metric readers to collect metrics from the SDK
            on demand. Each :class:`opentelemetry.sdk.metrics.export.MetricReader` is
            completely independent and will collect separate streams of
            metrics. For push-based export, use
            :class:`opentelemetry.sdk.metrics.export.PeriodicExportingMetricReader`.
        resource: The resource representing what the metrics emitted from the SDK pertain to.
            If ``None``, ``Resource.create({})`` is used, which gathers the
            detectors configured through the environment. The resource is
            not frozen: a fork merges the process dependent attributes of
            the child into it.
        exemplar_filter: Decides which measurements are eligible to become
            exemplars. If ``None``, the value of
            ``OTEL_METRICS_EXEMPLAR_FILTER`` is read instead, defaulting to
            ``trace_based``. That is the only moment the variable is
            consulted.
        shutdown_on_exit: If true, registers an `atexit` handler to call
            `MeterProvider.shutdown`
        views: The views to configure the metric output the SDK.
            An instrument that matches no view is aggregated with the
            default aggregation for its kind, and an instrument that matches
            several of them feeds one metric stream per matching view.
        _meter_configurator: Called with one ``InstrumentationScope`` and
            returns the ``_MeterConfig`` for the meter of that scope, which
            is how individual meters are turned off. If ``None``,
            ``_default_meter_configurator`` is used and every meter is
            enabled. Keep it fast: it runs while the meter lock is held.

    .. code-block:: python
        :caption: Push-based export with PeriodicExportingMetricReader

        from opentelemetry.sdk.metrics import MeterProvider
        from opentelemetry.sdk.metrics.export import (
            ConsoleMetricExporter,
            PeriodicExportingMetricReader,
        )

        reader = PeriodicExportingMetricReader(ConsoleMetricExporter())
        provider = MeterProvider(metric_readers=[reader])

    By default, instruments which do not match any :class:`opentelemetry.sdk.metrics.view.View` (or if no :class:`opentelemetry.sdk.metrics.view.View`\ s
    are provided) will report metrics with the default aggregation for the
    instrument's kind. To disable instruments by default, configure a match-all
    :class:`opentelemetry.sdk.metrics.view.View` with `DropAggregation` and then create :class:`opentelemetry.sdk.metrics.view.View`\ s to re-enable
    individual instruments:

    .. code-block:: python
        :caption: Disable default views

        MeterProvider(
            views=[
                View(instrument_name="*", aggregation=DropAggregation()),
                View(instrument_name="mycounter"),
            ],
            # ...
        )
    """

    _all_metric_readers_lock = Lock()
    _all_metric_readers = weakref.WeakSet()

    def __init__(
        self,
        metric_readers: Sequence[opentelemetry.sdk.metrics.export.MetricReader] = (),
        resource: Resource | None = None,
        exemplar_filter: ExemplarFilter | None = None,
        shutdown_on_exit: bool = True,
        views: Sequence[opentelemetry.sdk.metrics.view.View] = (),
        *,
        _meter_configurator: _MeterConfiguratorT | None = None,
    ):
        self._lock = Lock()
        self._meter_lock = Lock()
        self._atexit_handler = None
        if resource is None:
            resource = Resource.create({})
        self._sdk_config = SdkConfiguration(
            exemplar_filter=(
                exemplar_filter
                or _EXEMPLAR_FILTERS[
                    parse_enum_env_var(
                        OTEL_METRICS_EXEMPLAR_FILTER, choices=tuple(_EXEMPLAR_FILTERS), default="trace_based"
                    )
                ]()
            ),
            resource=resource,
            views=views,
        )
        self._metric_readers = metric_readers
        self._measurement_consumer = SynchronousMeasurementConsumer(
            sdk_config=self._sdk_config,
            metric_readers=metric_readers,
        )
        self._disabled = parse_boolean_env_var(OTEL_SDK_DISABLED)

        if shutdown_on_exit:
            self._atexit_handler = register(self.shutdown)

        self._meters: dict[InstrumentationScope, Meter] = {}
        self._shutdown_once = Once()
        self._shutdown = False
        self._meter_configurator = _meter_configurator or _default_meter_configurator

        for metric_reader in self._metric_readers:
            with self._all_metric_readers_lock:
                if metric_reader in self._all_metric_readers:
                    # pylint: disable=broad-exception-raised
                    raise Exception(
                        f"MetricReader {metric_reader} has been registered already in other MeterProvider instance"
                    )

                self._all_metric_readers.add(metric_reader)

            metric_reader._set_collect_callback(self._measurement_consumer.collect)
            metric_reader._set_meter_provider(self)

        if hasattr(os, "register_at_fork"):
            weak_at_fork = weakref.WeakMethod(self._handle_fork)

            def _after_in_child() -> None:
                """Run the provider's fork handler in the freshly forked child.

                ``os.register_at_fork`` keeps a strong reference to whatever is handed
                to it, so this closure holds the provider only weakly. A provider that
                has been garbage collected leaves the weak reference empty and the
                handler does nothing.
                """
                if at_fork := weak_at_fork():
                    at_fork()

            os.register_at_fork(after_in_child=_after_in_child)

    def _handle_fork(self) -> None:
        self._lock = Lock()
        self._meter_lock = Lock()
        type(self)._all_metric_readers_lock = Lock()
        self._update_resource(_get_process_dependent_resource())

    def _set_meter_configurator(self, *, meter_configurator: _MeterConfiguratorT):
        """Set a new MeterConfigurator for this MeterProvider.

        Setting a new MeterConfigurator will result in the configurator being called
        for each outstanding Meter and for any newly created meters thereafter.
        Therefore, it is important that the provided function returns quickly.
        """
        with self._meter_lock:
            self._meter_configurator = meter_configurator
            for instrumentation_scope, meter in self._meters.items():
                # pylint: disable-next=protected-access
                meter._set_meter_config(self._apply_meter_configurator(instrumentation_scope))

    def _update_resource(self, resource: Resource) -> None:
        with self._meter_lock:
            self._sdk_config.resource = self._sdk_config.resource.merge(resource)

    def _apply_meter_configurator(self, instrumentation_scope: InstrumentationScope) -> _MeterConfig:
        try:
            return self._meter_configurator(instrumentation_scope)
        # pylint: disable-next=broad-exception-caught
        except Exception:
            _logger.exception(
                "meter configurator failed for scope '%s', using default config",
                instrumentation_scope.name,
            )
            return _MeterConfig.default()

    def force_flush(self, timeout_millis: float = 10_000) -> bool:
        """Make every metric reader export what it is holding right now.

        Args:
            timeout_millis: Upper bound on the whole operation, in
                milliseconds, shared by all the readers.

        Returns:
            ``True``. There is no return value meaning failure, since a
            failure is raised instead.

        Raises:
            Exception: If any reader raised, or was reached after the
                deadline. The message lists the class name and the ``repr``
                of the error for each one.
        """
        deadline_ns = time_ns() + timeout_millis * 10**6

        metric_reader_error = {}

        for metric_reader in self._metric_readers:
            current_ts = time_ns()
            try:
                if current_ts >= deadline_ns:
                    raise MetricsTimeoutError("Timed out while flushing metric readers")
                metric_reader.force_flush(timeout_millis=(deadline_ns - current_ts) / 10**6)

            # pylint: disable=broad-exception-caught
            except Exception as error:
                metric_reader_error[metric_reader] = error

        if metric_reader_error:
            metric_reader_error_string = "\n".join(
                [
                    f"{metric_reader.__class__.__name__}: {error!r}"
                    for metric_reader, error in metric_reader_error.items()
                ]
            )

            # pylint: disable=broad-exception-raised
            raise Exception(
                "MeterProvider.force_flush failed because the following "
                "metric readers failed during collect:\n"
                f"{metric_reader_error_string}"
            )
        return True

    def shutdown(self, timeout_millis: float = 30_000):
        """Shut the metric readers down and stop handing out real meters.

        Args:
            timeout_millis: Upper bound on the whole operation, in
                milliseconds, shared by all the readers.

        Raises:
            Exception: If any reader raised, or was reached after the
                deadline. Every reader is attempted first and the failures
                are reported together, listing the class name and the
                ``repr`` of the error for each one.
        """
        deadline_ns = time_ns() + timeout_millis * 10**6

        def _shutdown():
            """Mark the provider as shut down.

            It runs through ``Once``, so only the first ``shutdown`` call on
            this provider reaches it.
            """
            self._shutdown = True

        did_shutdown = self._shutdown_once.do_once(_shutdown)

        if not did_shutdown:
            _logger.warning("shutdown can only be called once")
            return

        metric_reader_error = {}

        for metric_reader in self._metric_readers:
            current_ts = time_ns()
            try:
                if current_ts >= deadline_ns:
                    # pylint: disable=broad-exception-raised
                    raise Exception("Didn't get to execute, deadline already exceeded")
                metric_reader.shutdown(timeout_millis=(deadline_ns - current_ts) / 10**6)

            # pylint: disable=broad-exception-caught
            except Exception as error:
                metric_reader_error[metric_reader] = error

        if self._atexit_handler is not None:
            unregister(self._atexit_handler)
            self._atexit_handler = None

        if metric_reader_error:
            metric_reader_error_string = "\n".join(
                [
                    f"{metric_reader.__class__.__name__}: {error!r}"
                    for metric_reader, error in metric_reader_error.items()
                ]
            )

            # pylint: disable=broad-exception-raised
            raise Exception(
                "MeterProvider.shutdown failed because the following "
                "metric readers failed during shutdown:\n"
                f"{metric_reader_error_string}"
            )

    def get_meter(
        self,
        name: str,
        version: str | None = None,
        schema_url: str | None = None,
        attributes: Attributes = None,
        **_kwargs: Never,
    ) -> APIMeter:
        """Return the meter of an instrumentation scope, creating it once.

        Args:
            name: The name of the instrumenting library. An empty name, or
                ``None``, is refused with a warning and gets a no-op meter.
            version: The version of the instrumenting library. ``None``
                means unversioned, and two versions of one library get two
                meters.
            schema_url: The schema URL of the telemetry this meter emits.
                ``None`` means none was declared.
            attributes: Further attributes describing the scope. ``None``
                means none. They take part in the identity of the scope,
                although not in its hash, so two scopes differing only in
                attributes collide in the cache and are then told apart by
                comparison.

        Returns:
            The ``Meter`` already held for this exact scope, or a new one
            registered under it. A ``NoOpMeter`` comes back instead when
            ``OTEL_SDK_DISABLED`` was true at construction, when this
            provider has been shut down, or when ``name`` is empty. The last
            two are logged at warning level, the disabled case is silent.
        """
        if self._disabled:
            return NoOpMeter(name, version=version, schema_url=schema_url)

        if self._shutdown:
            _logger.warning("A shutdown `MeterProvider` can not provide a `Meter`")
            return NoOpMeter(name, version=version, schema_url=schema_url)

        if not name:
            _logger.warning("Meter name cannot be None or empty.")
            return NoOpMeter(name, version=version, schema_url=schema_url)

        instrumentation_scope = InstrumentationScope(name, version, schema_url, attributes)
        with self._meter_lock:
            if not self._meters.get(instrumentation_scope):
                # FIXME #2558 pass SDKConfig object to meter so that the meter
                # has access to views.
                self._meters[instrumentation_scope] = Meter(
                    instrumentation_scope,
                    self._measurement_consumer,
                    _meter_config=self._apply_meter_configurator(instrumentation_scope),
                )
            return self._meters[instrumentation_scope]

    def add_metric_reader(self, metric_reader: opentelemetry.sdk.metrics.export.MetricReader) -> None:
        """Attach a metric reader to this provider after construction.

        Args:
            metric_reader: The reader to attach.
        """
        with self._all_metric_readers_lock:
            if metric_reader in self._all_metric_readers:
                _logger.warning(
                    "MetricReader '%s' has been registered already!",
                    metric_reader,
                )
                return
            self._measurement_consumer.add_metric_reader(metric_reader)
            # pylint: disable-next=protected-access
            metric_reader._set_collect_callback(self._measurement_consumer.collect)
            self._all_metric_readers.add(metric_reader)

    def remove_metric_reader(
        self,
        metric_reader: opentelemetry.sdk.metrics.export.MetricReader,
    ) -> None:
        """Detach a metric reader from this provider and shut it down.

        Args:
            metric_reader: The reader to detach.
        """
        with self._all_metric_readers_lock:
            if metric_reader not in self._all_metric_readers:
                _logger.warning("MetricReader '%s' has not been registered!", metric_reader)
                return
            self._measurement_consumer.remove_metric_reader(metric_reader)
            # pylint: disable-next=protected-access
            metric_reader._set_collect_callback(None)
            metric_reader.shutdown()
            self._all_metric_readers.remove(metric_reader)
