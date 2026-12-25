# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

"""OTLP Exporter

This module provides a mixin class for OTLP exporters that send telemetry data
to an OTLP-compatible receiver via gRPC. It includes a configurable reconnection
logic to handle transient collector outages.

"""

import math
import random
import threading
from abc import ABC, abstractmethod
from collections.abc import (
    Callable,
    Iterable,
    Sequence,  # noqa: F401
)
from collections.abc import Sequence as TypingSequence
from logging import getLogger
from time import time
from typing import (  # noqa: F401
    Any,
    Generic,
    Literal,
    NewType,
    Optional,
    TypeVar,
)
from urllib.parse import urlparse

from google.protobuf.message import DecodeError
from google.rpc.error_details_pb2 import RetryInfo
from google.rpc.status_pb2 import Status
from typing_extensions import deprecated

from grpc import (
    ChannelCredentials,
    Compression,
    RpcError,
    StatusCode,
    insecure_channel,
    secure_channel,
    ssl_channel_credentials,
)
from opentelemetry.exporter.otlp.common._exporter_metrics import (
    create_exporter_metrics,
)
from opentelemetry.exporter.otlp.proto.common._internal import (
    _get_resource_data,
)
from opentelemetry.exporter.otlp.proto.grpc import _OTLP_GRPC_CHANNEL_OPTIONS
from opentelemetry.metrics import MeterProvider
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import (
    ExportLogsServiceRequest,
)
from opentelemetry.proto.collector.logs.v1.logs_service_pb2_grpc import (
    LogsServiceStub,
)
from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import (
    ExportMetricsServiceRequest,
)
from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2_grpc import (
    MetricsServiceStub,
)
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
)
from opentelemetry.proto.collector.trace.v1.trace_service_pb2_grpc import (
    TraceServiceStub,
)
from opentelemetry.proto.common.v1.common_pb2 import (  # noqa: F401
    AnyValue,
    ArrayValue,
    KeyValue,
)
from opentelemetry.proto.resource.v1.resource_pb2 import Resource  # noqa: F401
from opentelemetry.sdk._shared_internal import DuplicateFilter
from opentelemetry.sdk.environment_variables import (
    _OTEL_PYTHON_EXPORTER_OTLP_GRPC_CREDENTIAL_PROVIDER,
    _OTEL_PYTHON_EXPORTER_OTLP_GRPC_RETRYABLE_ERROR_CODES,
    OTEL_EXPORTER_OTLP_CERTIFICATE,
    OTEL_EXPORTER_OTLP_CLIENT_CERTIFICATE,
    OTEL_EXPORTER_OTLP_CLIENT_KEY,
    OTEL_EXPORTER_OTLP_COMPRESSION,
    OTEL_EXPORTER_OTLP_ENDPOINT,
    OTEL_EXPORTER_OTLP_HEADERS,
    OTEL_EXPORTER_OTLP_INSECURE,
    OTEL_EXPORTER_OTLP_TIMEOUT,
    OTEL_PYTHON_SDK_INTERNAL_METRICS_ENABLED,
    parse_boolean_env_var,
    parse_enum_env_var,
    parse_float_env_var,
    parse_string_env_var,
)
from opentelemetry.sdk.logs import ReadableLogRecord
from opentelemetry.sdk.logs.export import LogRecordExportResult
from opentelemetry.sdk.metrics.export import MetricExportResult, MetricsData
from opentelemetry.sdk.resources import Resource as SDKResource
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import SpanExportResult
from opentelemetry.semconv._incubating.attributes.otel_attributes import (
    OtelComponentTypeValues,
)
from opentelemetry.semconv._incubating.attributes.rpc_attributes import (
    RPC_RESPONSE_STATUS_CODE,
)
from opentelemetry.util._importlib_metadata import entry_points
from opentelemetry.util.re import parse_env_headers

_DEFAULT_ENDPOINT = "http://localhost:4317"
_DEFAULT_TIMEOUT = 10
_SECURE_SCHEMES = ("https", "grpcs", "tls")
_RETRYABLE_ERROR_CODES = frozenset(
    [
        StatusCode.CANCELLED,
        StatusCode.DEADLINE_EXCEEDED,
        StatusCode.RESOURCE_EXHAUSTED,
        StatusCode.ABORTED,
        StatusCode.OUT_OF_RANGE,
        StatusCode.UNAVAILABLE,
        StatusCode.DATA_LOSS,
    ]
)
_MAX_RETRYS = 6
_CHANNEL_RECONNECT_ERROR_CODES = frozenset([StatusCode.UNAVAILABLE, StatusCode.DEADLINE_EXCEEDED])
_CHANNEL_RECONNECT_ERROR_THRESHOLD = 3
logger = getLogger(__name__)
# This prevents logs generated when a log fails to be written to generate another log which fails to be written etc. etc.
logger.addFilter(DuplicateFilter())
SDKDataT = TypeVar(
    "SDKDataT",
    TypingSequence[ReadableLogRecord],
    MetricsData,
    TypingSequence[ReadableSpan],
)
ResourceDataT = TypeVar("ResourceDataT")
TypingResourceT = TypeVar("TypingResourceT")
ExportServiceRequestT = TypeVar(
    "ExportServiceRequestT",
    ExportTraceServiceRequest,
    ExportMetricsServiceRequest,
    ExportLogsServiceRequest,
)
ExportResultT = TypeVar(
    "ExportResultT",
    LogRecordExportResult,
    MetricExportResult,
    SpanExportResult,
)
ExportStubT = TypeVar("ExportStubT", TraceServiceStub, MetricsServiceStub, LogsServiceStub)

_ENVIRON_TO_COMPRESSION = {
    "none": Compression.NoCompression,
    "gzip": Compression.Gzip,
}


class InvalidCompressionValueException(Exception):
    def __init__(self, environ_key: str, environ_value: str):
        super().__init__(f'Invalid value "{environ_value}" for compression envvar {environ_key}')


def environ_to_compression(environ_key: str, *fallback_environ_keys: str) -> Compression | None:
    """Return the compression of the first valid value among ``environ_key`` and ``fallback_environ_keys``, else ``None``.

    Invalid values log a warning and are skipped.
    """
    value = parse_enum_env_var(environ_key, *fallback_environ_keys, choices=tuple(_ENVIRON_TO_COMPRESSION))
    return None if value is None else _ENVIRON_TO_COMPRESSION[value]


@deprecated(
    "Use one of the encoders from opentelemetry-exporter-otlp-proto-common instead. Deprecated since version 1.18.0.",
)
def get_resource_data(
    sdk_resource_scope_data: dict[SDKResource, ResourceDataT],
    resource_class: Callable[..., TypingResourceT],
    name: str,
) -> list[TypingResourceT]:
    return _get_resource_data(sdk_resource_scope_data, resource_class, name)


def _read_file(file_path: str) -> bytes:
    try:
        with open(file_path, "rb") as file:
            return file.read()
    except FileNotFoundError as e:
        logger.error(
            "Failed to read file: %s. Please check if the file exists and is accessible.",
            e.filename,
        )
        raise


def _load_credentials(
    certificate_file: str | None,
    client_key_file: str | None,
    client_certificate_file: str | None,
) -> ChannelCredentials:
    root_certificates = _read_file(certificate_file) if certificate_file else None
    private_key = _read_file(client_key_file) if client_key_file else None
    certificate_chain = _read_file(client_certificate_file) if client_certificate_file else None

    return ssl_channel_credentials(
        root_certificates=root_certificates,
        private_key=private_key,
        certificate_chain=certificate_chain,
    )


def _resolve_endpoint_and_insecure(
    endpoint: str | None,
    insecure: bool | None,
    *,
    endpoint_env_var: str | None = None,
    insecure_env_var: str | None = None,
) -> tuple[str, bool]:
    """Resolve the endpoint and channel security, falling back to generic OTLP settings."""
    endpoint = endpoint or parse_string_env_var(
        *((endpoint_env_var, OTEL_EXPORTER_OTLP_ENDPOINT) if endpoint_env_var else (OTEL_EXPORTER_OTLP_ENDPOINT,)),
        default=_DEFAULT_ENDPOINT,
    )
    scheme = urlparse(endpoint).scheme
    if scheme in _SECURE_SCHEMES:
        return endpoint, False
    if insecure is None:
        insecure = parse_boolean_env_var(
            *((insecure_env_var, OTEL_EXPORTER_OTLP_INSECURE) if insecure_env_var else (OTEL_EXPORTER_OTLP_INSECURE,)),
            default=scheme == "http",
        )
    return endpoint, insecure


def _load_credential_provider(name: str) -> ChannelCredentials:
    try:
        maybe_channel_creds = next(
            iter(
                entry_points(
                    group="opentelemetry_otlp_credential_provider",
                    name=name,
                )
            )
        ).load()()
    except StopIteration:
        raise RuntimeError(
            f"Requested component '{name}' not found in entry point 'opentelemetry_otlp_credential_provider'"
        )
    if isinstance(maybe_channel_creds, ChannelCredentials):
        return maybe_channel_creds
    raise RuntimeError(
        f"Requested component '{name}' is of type {type(maybe_channel_creds)} must be of type `grpc.ChannelCredentials`."
    )


def _get_credentials(
    creds: ChannelCredentials | None,
    *,
    credential_provider_env_var: str | None = None,
    certificate_env_var: str | None = None,
    client_key_env_var: str | None = None,
    client_certificate_env_var: str | None = None,
) -> ChannelCredentials:
    """Prefer a provider over TLS files at each level, checking signal settings first."""
    if creds is not None:
        return creds

    if credential_provider_env_var and (provider := parse_string_env_var(credential_provider_env_var)):
        return _load_credential_provider(provider)

    certificate_file = parse_string_env_var(certificate_env_var) if certificate_env_var else None
    client_key_file = parse_string_env_var(client_key_env_var) if client_key_env_var else None
    client_certificate_file = parse_string_env_var(client_certificate_env_var) if client_certificate_env_var else None

    if not (certificate_file or client_key_file or client_certificate_file):
        if provider := parse_string_env_var(_OTEL_PYTHON_EXPORTER_OTLP_GRPC_CREDENTIAL_PROVIDER):
            return _load_credential_provider(provider)

    certificate_file = certificate_file or parse_string_env_var(OTEL_EXPORTER_OTLP_CERTIFICATE)
    client_key_file = client_key_file or parse_string_env_var(OTEL_EXPORTER_OTLP_CLIENT_KEY)
    client_certificate_file = client_certificate_file or parse_string_env_var(OTEL_EXPORTER_OTLP_CLIENT_CERTIFICATE)

    if client_key_file is None and client_certificate_file is not None:
        names = (
            (client_key_env_var, OTEL_EXPORTER_OTLP_CLIENT_KEY)
            if client_key_env_var
            else (OTEL_EXPORTER_OTLP_CLIENT_KEY,)
        )
        raise ValueError(f"A client certificate requires a client key: set {' or '.join(names)}")
    if client_certificate_file is None and client_key_file is not None:
        names = (
            (client_certificate_env_var, OTEL_EXPORTER_OTLP_CLIENT_CERTIFICATE)
            if client_certificate_env_var
            else (OTEL_EXPORTER_OTLP_CLIENT_CERTIFICATE,)
        )
        raise ValueError(f"A client key requires a client certificate: set {' or '.join(names)}")
    return _load_credentials(certificate_file, client_key_file, client_certificate_file)


def _get_status_details_retry_delay(status_bin: bytes | None) -> float | None:
    if status_bin is not None:
        retry_info = RetryInfo()
        status = Status()
        try:
            status.ParseFromString(status_bin)
            for detail in status.details:
                # Unpack returns False when the detail is not a RetryInfo.
                if detail.Unpack(retry_info):
                    delay = retry_info.retry_delay.seconds + retry_info.retry_delay.nanos / 1.0e9
                    return delay if delay > 0 else None
        except DecodeError:
            pass

    return None


def _get_legacy_retry_delay(retry_info_bin: bytes | None) -> float | None:
    if retry_info_bin is not None:
        retry_info = RetryInfo()
        try:
            retry_info.ParseFromString(retry_info_bin)
            delay = retry_info.retry_delay.seconds + retry_info.retry_delay.nanos / 1.0e9
            return delay if delay > 0 else None
        except DecodeError:
            pass

    return None


def _get_retry_delay(error: RpcError) -> float | None:
    try:
        trailers = dict(error.trailing_metadata() or ())  # type: ignore [reportAttributeAccessIssue]
        status_bin = trailers.get("grpc-status-details-bin")  # type: ignore [reportArgumentType]
        status_details_retry_delay = _get_status_details_retry_delay(status_bin)
        if status_details_retry_delay is not None:
            return status_details_retry_delay

        retry_info_bin = trailers.get("google.rpc.retryinfo-bin")  # type: ignore [reportArgumentType]
        return _get_legacy_retry_delay(retry_info_bin)
    except Exception:
        # force the use of the exponential backoff
        return None


# pylint: disable=no-member
class OTLPExporterMixin(ABC, Generic[SDKDataT, ExportServiceRequestT, ExportResultT, ExportStubT]):
    """OTLP gRPC exporter mixin.

    This class provides the base functionality for OTLP exporters that send
    telemetry data (spans or metrics) to an OTLP-compatible receiver via gRPC.
    It includes a configurable reconnection mechanism to handle transient
    receiver outages.

    Args:
        endpoint: OTLP-compatible receiver endpoint
        insecure: Connection type
        credentials: ChannelCredentials object for server authentication
        headers: Headers to send when exporting
        timeout: Backend request timeout in seconds. Zero or ``math.inf`` disables the deadline.
        compression: gRPC compression method to use
        channel_options: gRPC channel options
    """

    def __init__(
        self,
        stub: ExportStubT,
        result: ExportResultT,
        endpoint: str | None = None,
        insecure: bool | None = None,
        credentials: ChannelCredentials | None = None,
        headers: TypingSequence[tuple[str, str]] | dict[str, str] | str | None = None,
        timeout: float | None = None,
        compression: Compression | None = None,
        channel_options: tuple[tuple[str, str]] | None = None,
        retryable_error_codes: Iterable[StatusCode] | None = None,
        *,
        component_type: OtelComponentTypeValues | None = None,
        signal: Literal["traces", "metrics", "logs"] = "traces",
        meter_provider: MeterProvider | None = None,
    ):
        super().__init__()
        self._result = result
        self._stub = stub
        self._endpoint, insecure = _resolve_endpoint_and_insecure(endpoint, insecure)

        parsed_url = urlparse(self._endpoint)

        if parsed_url.netloc:
            self._endpoint = parsed_url.netloc
            if parsed_url.path and parsed_url.path.strip("/"):
                logger.warning(
                    "Endpoint path '%s' will be ignored. gRPC exporter uses '%s' without path. "
                    "If you intended to use HTTP, import from opentelemetry.exporter.otlp.proto.http instead.",
                    parsed_url.path,
                    self._endpoint,
                )

        self._insecure = insecure
        self._credentials = credentials
        self._headers = headers or parse_string_env_var(OTEL_EXPORTER_OTLP_HEADERS)
        if isinstance(self._headers, str):
            temp_headers = parse_env_headers(self._headers, liberal=True)
            self._headers = tuple(temp_headers.items())
        elif isinstance(self._headers, dict):
            self._headers = tuple(self._headers.items())
        if self._headers is None:
            self._headers = tuple()

        if channel_options:
            # merge the default channel options with the one passed as parameter
            overridden_options = {opt_name for (opt_name, _) in channel_options}
            default_options = tuple(
                (opt_name, opt_value)
                for opt_name, opt_value in _OTLP_GRPC_CHANNEL_OPTIONS
                if opt_name not in overridden_options
            )
            self._channel_options = default_options + channel_options
        else:
            self._channel_options = tuple(_OTLP_GRPC_CHANNEL_OPTIONS)

        if timeout is None:
            timeout = parse_float_env_var(OTEL_EXPORTER_OTLP_TIMEOUT, default=_DEFAULT_TIMEOUT)
        self._timeout = math.inf if timeout == 0 else timeout
        self._collector_kwargs = None

        self._compression = (
            environ_to_compression(OTEL_EXPORTER_OTLP_COMPRESSION) if compression is None else compression
        ) or Compression.NoCompression

        self._retryable_error_codes = retryable_error_codes or parse_string_env_var(
            _OTEL_PYTHON_EXPORTER_OTLP_GRPC_RETRYABLE_ERROR_CODES
        )
        if isinstance(self._retryable_error_codes, str):
            self._retryable_error_codes = frozenset(
                StatusCode[code.strip().upper()] for code in self._retryable_error_codes.split(",") if code.strip()
            )
        elif self._retryable_error_codes is not None:
            self._retryable_error_codes = frozenset(self._retryable_error_codes)
        else:
            self._retryable_error_codes = _RETRYABLE_ERROR_CODES

        self._channel = None
        self._client = None
        self._consecutive_reconnect_errors = 0

        self._shutdown_in_progress = threading.Event()
        self._shutdown = False

        if not self._insecure:
            self._credentials = _get_credentials(self._credentials)

        self._component_type = component_type
        self._signal: Literal["traces", "metrics", "logs"] = signal
        self._metrics = create_exporter_metrics(
            self._component_type,
            signal,
            self._endpoint,
            meter_provider,
            parse_boolean_env_var(OTEL_PYTHON_SDK_INTERNAL_METRICS_ENABLED),
        )

        self._initialize_channel_and_stub()

    def _initialize_channel_and_stub(self):
        """
        Create a new gRPC channel and stub.

        This method is used during initialization and by the reconnection
        mechanism to reinitialize the channel on transient errors.
        """
        if self._insecure:
            self._channel = insecure_channel(
                self._endpoint,
                compression=self._compression,
                options=self._channel_options,
            )
        else:
            assert self._credentials is not None
            self._channel = secure_channel(
                self._endpoint,
                self._credentials,
                compression=self._compression,
                options=self._channel_options,
            )
        self._client = self._stub(self._channel)  # type: ignore [reportCallIssue]

    @abstractmethod
    def _translate_data(
        self,
        data: SDKDataT,
    ) -> ExportServiceRequestT:
        pass

    @abstractmethod
    def _count_data(
        self,
        data: SDKDataT,
    ) -> int:
        pass

    def _export(
        self,
        data: SDKDataT,
    ) -> ExportResultT:
        if self._shutdown:
            logger.warning("Exporter already shutdown, ignoring batch")
            return self._result.FAILURE  # type: ignore [reportReturnType]

        with self._metrics.export_operation(self._count_data(data)) as result:
            # FIXME remove this check if the export type for traces
            # gets updated to a class that represents the proto
            # TracesData and use the code below instead.
            deadline_sec = time() + self._timeout
            for retry_num in range(_MAX_RETRYS):
                try:
                    if self._client is None:
                        return self._result.FAILURE
                    self._client.Export(
                        request=self._translate_data(data),
                        metadata=self._headers,
                        # An infinite deadline means no limit, which gRPC expresses as None.
                        timeout=None if math.isinf(deadline_sec) else deadline_sec - time(),
                    )
                    self._consecutive_reconnect_errors = 0
                    return self._result.SUCCESS  # type: ignore [reportReturnType]
                except RpcError as error:
                    retry_delay = _get_retry_delay(error)
                    # multiplying by a random number between .8 and 1.2 introduces a +/20% jitter to each backoff.
                    backoff_seconds = 2**retry_num * random.uniform(0.8, 1.2)

                    # use the max between the server's RetryInfo and exponential backoff
                    if retry_delay is not None:
                        backoff_seconds = max(backoff_seconds, retry_delay)

                    # After consecutive UNAVAILABLE or DEADLINE_EXCEEDED errors, reinitialize
                    # the channel to force reconnection.
                    if error.code() in _CHANNEL_RECONNECT_ERROR_CODES:  # type: ignore [reportAttributeAccessIssue]
                        self._consecutive_reconnect_errors += 1
                    else:
                        self._consecutive_reconnect_errors = 0
                    if self._consecutive_reconnect_errors >= _CHANNEL_RECONNECT_ERROR_THRESHOLD:
                        self._consecutive_reconnect_errors = 0
                        logger.debug(
                            "Reinitializing gRPC channel for %s exporter due to %s error",
                            self._exporting,
                            error.code(),  # type: ignore [reportAttributeAccessIssue]
                        )
                        try:
                            if self._channel:
                                self._channel.close()
                        except Exception as e:
                            logger.debug(
                                "Error closing channel for %s exporter to %s: %s",
                                self._exporting,
                                self._endpoint,
                                str(e),
                            )
                        # Enable channel reconnection for subsequent calls
                        self._initialize_channel_and_stub()

                    if (
                        error.code() not in self._retryable_error_codes  # type: ignore [reportAttributeAccessIssue]
                        or retry_num + 1 == _MAX_RETRYS
                        or backoff_seconds > (deadline_sec - time())
                        or self._shutdown
                    ):
                        logger.error(
                            "Failed to export %s to %s, error code: %s, error details: %s",
                            self._exporting,
                            self._endpoint,
                            error.code(),  # type: ignore [reportAttributeAccessIssue]
                            error.details(),
                            exc_info=error.code() == StatusCode.UNKNOWN,  # type: ignore [reportAttributeAccessIssue]
                        )
                        result.error = error
                        result.error_attrs = {RPC_RESPONSE_STATUS_CODE: error.code().name}
                        return self._result.FAILURE  # type: ignore [reportReturnType]
                    logger.warning(
                        "Transient error %s encountered while exporting %s to %s, retrying in %.2fs. Error details: %s",
                        error.code(),  # type: ignore [reportAttributeAccessIssue]
                        self._exporting,
                        self._endpoint,
                        backoff_seconds,
                        error.details(),
                    )
                shutdown = self._shutdown_in_progress.wait(backoff_seconds)
                if shutdown:
                    logger.warning("Shutdown in progress, aborting retry.")
                    break
            # Not possible to reach here but the linter is complaining.
            return self._result.FAILURE  # type: ignore [reportReturnType]

    def shutdown(self, timeout_millis: float = 30_000, **kwargs) -> None:
        """
        Shut down the exporter.

        Args:
            timeout_millis: Timeout in milliseconds for shutting down the exporter.
        """
        if self._shutdown:
            logger.warning("Exporter already shutdown, ignoring call")
            return
        self._shutdown = True
        self._shutdown_in_progress.set()
        if self._channel:
            self._channel.close()

    @property
    @abstractmethod
    def _exporting(self) -> str:
        """
        Returns a string that describes the overall exporter, to be used in
        warning messages.
        """

    def _set_meter_provider(self, meter_provider: MeterProvider) -> None:
        self._metrics = create_exporter_metrics(
            self._component_type,
            self._signal,
            self._endpoint,
            meter_provider,
            parse_boolean_env_var(OTEL_PYTHON_SDK_INTERNAL_METRICS_ENABLED),
        )
