# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import logging
from contextlib import ExitStack

from opentelemetry.configuration._common import (
    _grpc_credentials_from_tls,
    _grpc_insecure_from_tls,
    _map_compression,
    _parse_headers,
    _parse_otlp_file_output_stream,
    _resolve_export_timeout,
    _resolve_otlp_grpc_endpoint,
    _resolve_otlp_http_endpoint,
    _run_cleanup_callback,
    _scope_name_matches_glob,
    _validate_http_tls,
    _warn_unsupported_attribute_value_depth_limit,
    _warn_unsupported_otlp_size_limits,
    load_entry_point,
)
from opentelemetry.configuration._exceptions import (
    ConfigurationError,
    MissingDependencyError,
)
from opentelemetry.configuration.models import (
    AttributeLimits,
    OtlpHttpEncoding,
)
from opentelemetry.configuration.models import (
    BatchLogRecordProcessor as BatchLogRecordProcessorConfig,
)
from opentelemetry.configuration.models import (
    ExperimentalLoggerConfig as LoggerConfigConfig,
)
from opentelemetry.configuration.models import (
    ExperimentalLoggerConfigurator as LoggerConfiguratorConfig,
)
from opentelemetry.configuration.models import (
    ExperimentalOtlpFileExporter as ExperimentalOtlpFileExporterConfig,
)
from opentelemetry.configuration.models import (
    LoggerProvider as LoggerProviderConfig,
)
from opentelemetry.configuration.models import (
    LogRecordExporter as LogRecordExporterConfig,
)
from opentelemetry.configuration.models import (
    LogRecordLimits as LogRecordLimitsConfig,
)
from opentelemetry.configuration.models import (
    LogRecordProcessor as LogRecordProcessorConfig,
)
from opentelemetry.configuration.models import (
    OtlpGrpcExporter as OtlpGrpcExporterConfig,
)
from opentelemetry.configuration.models import (
    OtlpHttpExporter as OtlpHttpExporterConfig,
)
from opentelemetry.configuration.models import (
    SimpleLogRecordProcessor as SimpleLogRecordProcessorConfig,
)
from opentelemetry.logs import set_logger_provider
from opentelemetry.sdk.logs import (
    LoggerProvider,
    LogRecordLimits,
    LogRecordProcessor,
)
from opentelemetry.sdk.logs._internal import (
    _LoggerConfig,
    _RuleBasedLoggerConfigurator,
)
from opentelemetry.sdk.logs._processors_experimental import (
    EventToSpanEventBridgeLogRecordProcessor,
)
from opentelemetry.sdk.logs.export import (
    BatchLogRecordProcessor,
    ConsoleLogRecordExporter,
    LogRecordExporter,
    SimpleLogRecordProcessor,
)
from opentelemetry.sdk.resources import Resource

_logger = logging.getLogger(__name__)

_DEFAULT_OTEL_LOG_ATTRIBUTE_COUNT_LIMIT = 128

# BatchLogRecordProcessor defaults per OTel spec (milliseconds).
_DEFAULT_SCHEDULE_DELAY_MILLIS = 1000
_DEFAULT_EXPORT_TIMEOUT_MILLIS = 30000
_DEFAULT_MAX_QUEUE_SIZE = 2048
_DEFAULT_MAX_EXPORT_BATCH_SIZE = 512


def _create_console_log_exporter() -> ConsoleLogRecordExporter:
    """Create a ConsoleLogRecordExporter."""
    return ConsoleLogRecordExporter()


def _create_otlp_http_log_exporter(
    config: OtlpHttpExporterConfig,
) -> LogRecordExporter:
    """Create an OTLP HTTP log exporter from config."""
    _validate_http_tls(config.tls, "otlp_http")
    tls = config.tls
    headers = _parse_headers(config.headers, config.headers_list)
    timeout = _resolve_export_timeout(config.timeout)

    match config.encoding:
        case None | OtlpHttpEncoding.protobuf:
            _warn_unsupported_otlp_size_limits(
                "otlp_http", "logs", config.max_request_size, config.max_response_size, max_request_size_supported=True
            )
            try:
                # pylint: disable=import-outside-toplevel,no-name-in-module
                from opentelemetry.exporter.otlp.proto.http import (  # noqa: PLC0415
                    Compression,
                )
                from opentelemetry.exporter.otlp.proto.http.log_exporter import (  # noqa: PLC0415
                    OTLPLogExporter,
                )
            except ImportError as exc:
                raise MissingDependencyError(
                    package="opentelemetry-exporter-otlp-proto-http",
                    feature="otlp_http log exporter",
                ) from exc

            compression = _map_compression(config.compression, Compression, allow_deflate=True)
            return OTLPLogExporter(
                endpoint=_resolve_otlp_http_endpoint(config.endpoint, "logs"),
                certificate_file=tls.ca_file if tls is not None else None,
                client_key_file=tls.key_file if tls is not None else None,
                client_certificate_file=tls.cert_file if tls is not None else None,
                headers=headers,
                timeout=timeout,
                compression=compression,
                max_request_size=config.max_request_size,
            )
        case OtlpHttpEncoding.json:
            _warn_unsupported_otlp_size_limits(
                "otlp_http JSON",
                "logs",
                config.max_request_size,
                config.max_response_size,
                max_request_size_supported=False,
            )
            try:
                # pylint: disable=import-outside-toplevel,no-name-in-module
                from opentelemetry.exporter.otlp.common.http import (  # noqa: PLC0415
                    Compression as JsonCompression,
                )
                from opentelemetry.exporter.otlp.json.http.log_exporter import (  # noqa: PLC0415
                    OTLPLogExporter as JsonOTLPLogExporter,
                )
            except ImportError as exc:
                raise MissingDependencyError(
                    package="opentelemetry-exporter-otlp-json-http",
                    feature="otlp_http JSON log exporter",
                ) from exc

            compression = _map_compression(config.compression, JsonCompression, allow_deflate=True)
            return JsonOTLPLogExporter(
                endpoint=_resolve_otlp_http_endpoint(config.endpoint, "logs"),
                certificate_file=tls.ca_file if tls is not None else None,
                client_key_file=tls.key_file if tls is not None else None,
                client_certificate_file=tls.cert_file if tls is not None else None,
                headers=headers,
                timeout=timeout,
                compression=compression,
            )
        case _:
            raise ConfigurationError(
                f"Unsupported OTLP HTTP encoding '{config.encoding}'. Supported values: protobuf, json."
            )


def _create_otlp_grpc_log_exporter(
    config: OtlpGrpcExporterConfig,
) -> LogRecordExporter:
    """Create an OTLP gRPC log exporter from config."""
    try:
        # pylint: disable=import-outside-toplevel,no-name-in-module
        from opentelemetry.exporter.otlp.proto.grpc.exporter import Compression  # noqa: PLC0415
        from opentelemetry.exporter.otlp.proto.grpc.log_exporter import (  # noqa: PLC0415  # type: ignore[import-untyped]
            OTLPLogExporter,
        )
    except ImportError as exc:
        raise MissingDependencyError(
            package="opentelemetry-exporter-otlp-proto-grpc",
            feature="otlp_grpc log exporter",
        ) from exc

    _warn_unsupported_otlp_size_limits(
        "otlp_grpc", "logs", config.max_request_size, config.max_response_size, max_request_size_supported=False
    )
    compression = _map_compression(config.compression, Compression)
    headers = _parse_headers(config.headers, config.headers_list)
    endpoint = _resolve_otlp_grpc_endpoint(config.endpoint)
    timeout = _resolve_export_timeout(config.timeout)

    return OTLPLogExporter(  # type: ignore[return-value]
        endpoint=endpoint,
        insecure=_grpc_insecure_from_tls(endpoint, config.tls),
        credentials=_grpc_credentials_from_tls(config.tls),
        headers=headers,
        timeout=timeout,
        compression=compression,  # type: ignore[arg-type]
    )


def _create_otlp_file_development_log_exporter(
    config: ExperimentalOtlpFileExporterConfig,
) -> LogRecordExporter:
    """Create an OTLP file (JSON Lines) log exporter from config."""
    try:
        # pylint: disable=import-outside-toplevel,no-name-in-module
        from opentelemetry.exporter.otlp.json.file.log_exporter import (  # noqa: PLC0415  # type: ignore[import-untyped]
            FileLogExporter,
        )
    except ImportError as exc:
        raise ConfigurationError(
            "otlp_file_development log exporter requires 'opentelemetry-exporter-otlp-json-file'. "
            "Install it with: pip install opentelemetry-exporter-otlp-json-file"
        ) from exc

    path = _parse_otlp_file_output_stream(config.output_stream)
    return FileLogExporter(path) if path is not None else FileLogExporter()


def _create_log_record_exporter(
    config: LogRecordExporterConfig,
) -> LogRecordExporter:
    """Create a log record exporter from config.

    Known exporter types are checked via typed fields on the LogRecordExporter
    dataclass. Unknown exporter names captured in additional_properties
    by the @_additional_properties decorator are loaded via the
    ``opentelemetry_logs_exporter`` entry point group.
    """
    match config:
        case LogRecordExporterConfig(otlp_http=exporter_config) if exporter_config is not None:
            return _create_otlp_http_log_exporter(exporter_config)
        case LogRecordExporterConfig(otlp_grpc=exporter_config) if exporter_config is not None:
            return _create_otlp_grpc_log_exporter(exporter_config)
        case LogRecordExporterConfig(console=exporter_config) if exporter_config is not None:
            return ConsoleLogRecordExporter()
        case LogRecordExporterConfig(otlp_file_development=exporter_config) if exporter_config is not None:
            return _create_otlp_file_development_log_exporter(exporter_config)
        case LogRecordExporterConfig(additional_properties=additional_properties) if additional_properties:
            name, plugin_config = next(iter(additional_properties.items()))
            return load_entry_point("opentelemetry_logs_exporter", name)(**(plugin_config or {}))
        case _:
            raise ConfigurationError(
                "No exporter type specified in log record exporter config. "
                "Supported types: console, otlp_http, otlp_grpc, otlp_file_development."
            )


def _create_batch_log_record_processor(
    config: BatchLogRecordProcessorConfig,
) -> BatchLogRecordProcessor:
    """Create a BatchLogRecordProcessor from config.

    Passes explicit defaults to suppress OTEL_BLRP_* env var reading.
    """
    exporter = _create_log_record_exporter(config.exporter)
    schedule_delay = config.schedule_delay if config.schedule_delay is not None else _DEFAULT_SCHEDULE_DELAY_MILLIS
    export_timeout = config.export_timeout if config.export_timeout is not None else _DEFAULT_EXPORT_TIMEOUT_MILLIS
    max_queue_size = config.max_queue_size if config.max_queue_size is not None else _DEFAULT_MAX_QUEUE_SIZE
    max_export_batch_size = (
        config.max_export_batch_size if config.max_export_batch_size is not None else _DEFAULT_MAX_EXPORT_BATCH_SIZE
    )
    return BatchLogRecordProcessor(
        exporter=exporter,
        schedule_delay_millis=float(schedule_delay),
        export_timeout_millis=float(export_timeout),
        max_queue_size=max_queue_size,
        max_export_batch_size=max_export_batch_size,
    )


def _create_simple_log_record_processor(
    config: SimpleLogRecordProcessorConfig,
) -> SimpleLogRecordProcessor:
    """Create a SimpleLogRecordProcessor from config."""
    exporter = _create_log_record_exporter(config.exporter)
    return SimpleLogRecordProcessor(exporter)


def _create_log_record_processor(
    config: LogRecordProcessorConfig,
) -> LogRecordProcessor:
    """Create a log record processor from config."""
    if config.batch is not None:
        return _create_batch_log_record_processor(config.batch)
    if config.simple is not None:
        return _create_simple_log_record_processor(config.simple)
    if config.event_to_span_event_bridge_development is not None:
        return EventToSpanEventBridgeLogRecordProcessor()
    if config.additional_properties:
        name, plugin_config = next(iter(config.additional_properties.items()))
        processor = load_entry_point("opentelemetry_logs_processor", name, require_unique=True)(**(plugin_config or {}))
        if not isinstance(processor, LogRecordProcessor):
            raise ConfigurationError(
                f"Log record processor plugin '{name}' returned {type(processor).__name__}, "
                "which is not a LogRecordProcessor."
            )
        return processor
    raise ConfigurationError(
        "No processor type specified in log record processor config. "
        "Supported types: batch, simple, event_to_span_event_bridge/development."
    )


def _to_logger_config(config: LoggerConfigConfig | None) -> _LoggerConfig:
    """Map an experimental per-logger config to an SDK ``_LoggerConfig``.

    Only ``enabled`` is honored. ``minimum_severity`` and ``trace_based`` are
    accepted by the config schema but not supported by the Python SDK
    ``_LoggerConfig``; the ones that are set are ignored with a warning naming
    them. An absent ``enabled`` leaves the logger enabled.
    """
    if config is None:
        return _LoggerConfig.default()
    unsupported_fields = [
        field_name for field_name in ("minimum_severity", "trace_based") if getattr(config, field_name) is not None
    ]
    if unsupported_fields:
        _logger.warning(
            "Ignoring logger_configurator fields that are not supported by the Python SDK LoggerProvider: %s",
            ", ".join(unsupported_fields),
        )
    if config.enabled is None:
        return _LoggerConfig.default()
    return _LoggerConfig(is_enabled=config.enabled)


def _create_logger_configurator(
    config: LoggerConfiguratorConfig,
) -> _RuleBasedLoggerConfigurator:
    """Build a rule-based logger configurator from experimental config.

    Each entry in ``loggers`` maps an instrumentation-scope name glob to a
    per-logger config; ``default_config`` applies to scopes matching no glob.
    Rules are evaluated in order, so earlier entries take precedence.
    """
    rules = [
        (
            _scope_name_matches_glob(matcher.name),
            _to_logger_config(matcher.config),
        )
        for matcher in (config.loggers or [])
    ]
    return _RuleBasedLoggerConfigurator(
        rules=rules,
        default_config=_to_logger_config(config.default_config),
    )


def _create_log_record_limits(
    config: LogRecordLimitsConfig,
    global_limits: AttributeLimits | None = None,
) -> LogRecordLimits:
    """Create LogRecordLimits from config.

    Absent fields fall back to global_limits (if provided), then to OTel spec
    defaults (128 for counts, unlimited for lengths).
    Explicit values suppress env-var reading — matching Java SDK behavior.
    """
    attribute_count_limit = config.attribute_count_limit
    if attribute_count_limit is None and global_limits is not None:
        attribute_count_limit = global_limits.attribute_count_limit

    attribute_value_length_limit = config.attribute_value_length_limit
    if attribute_value_length_limit is None and global_limits is not None:
        attribute_value_length_limit = global_limits.attribute_value_length_limit

    _warn_unsupported_attribute_value_depth_limit(config.attribute_value_depth_limit, global_limits)

    max_attributes = (
        attribute_count_limit if attribute_count_limit is not None else _DEFAULT_OTEL_LOG_ATTRIBUTE_COUNT_LIMIT
    )
    max_attribute_length = (
        attribute_value_length_limit if attribute_value_length_limit is not None else LogRecordLimits.UNSET
    )

    # The log-record-specific fields are the ones the SDK enforces, so they are
    # set explicitly too. Leaving them absent would let OTEL_LOGRECORD_ATTRIBUTE_*
    # override the configured values.
    return LogRecordLimits(
        max_attributes=max_attributes,
        max_attribute_length=max_attribute_length,
        max_log_record_attributes=max_attributes,
        max_log_record_attribute_length=max_attribute_length,
    )


def create_logger_provider(
    config: LoggerProviderConfig | None,
    resource: Resource | None = None,
    global_attribute_limits: AttributeLimits | None = None,
) -> LoggerProvider:
    """Create an SDK LoggerProvider from declarative config.

    Does NOT read OTEL_BLRP_* or other env vars for values explicitly
    controlled by the config. Absent config values use OTel spec defaults.

    Args:
        config: LoggerProvider config from the parsed config file, or None.
        resource: Resource to attach to the provider.
        global_attribute_limits: Top-level attribute_limits from the root config,
            used as a fallback when per-signal limits are not specified.

    Returns:
        A configured LoggerProvider.
    """
    logger_configurator = (
        _create_logger_configurator(config.logger_configurator_development)
        if config is not None and config.logger_configurator_development is not None
        else None
    )

    if config is not None and config.limits is not None:
        limits = config.limits

    else:
        limits = LogRecordLimitsConfig()

    log_record_limits = _create_log_record_limits(limits, global_attribute_limits)

    provider = LoggerProvider(
        resource=resource,
        log_record_limits=log_record_limits,
        _logger_configurator=logger_configurator,
    )

    if config is None:
        return provider

    processors = []
    with ExitStack() as cleanup:
        cleanup.callback(_run_cleanup_callback, provider.shutdown)
        for processor_config in config.processors:
            processor = _create_log_record_processor(processor_config)
            cleanup.callback(_run_cleanup_callback, processor.shutdown)
            processors.append(processor)
        cleanup.pop_all()

    for processor in processors:
        provider.add_log_record_processor(processor)

    return provider


def configure_logger_provider(
    config: LoggerProviderConfig | None,
    resource: Resource | None = None,
    global_attribute_limits: AttributeLimits | None = None,
) -> None:
    """Configure the global LoggerProvider from declarative config.

    When config is None (logger_provider section absent from config file),
    the global is not set — matching Java/JS SDK behavior.

    Args:
        config: LoggerProvider config from the parsed config file, or None.
        resource: Resource to attach to the provider.
        global_attribute_limits: Top-level attribute_limits from the root config,
            used as a fallback when per-signal limits are not specified.
    """
    if config is None:
        return
    set_logger_provider(create_logger_provider(config, resource, global_attribute_limits))
