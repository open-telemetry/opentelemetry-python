# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import logging
import math

from opentelemetry import metrics
from opentelemetry.configuration._common import (
    _grpc_credentials_from_tls,
    _grpc_insecure_from_tls,
    _include_exclude_predicate,
    _map_compression,
    _parse_headers,
    _parse_otlp_file_output_stream,
    _resolve_export_timeout,
    _resolve_otlp_grpc_endpoint,
    _resolve_otlp_http_endpoint,
    _scope_name_matches_glob,
    _validate_http_tls,
    _warn_unsupported_otlp_size_limits,
    load_entry_point,
)
from opentelemetry.configuration._exceptions import (
    ConfigurationError,
    MissingDependencyError,
)
from opentelemetry.configuration.models import (
    Aggregation as AggregationConfig,
)
from opentelemetry.configuration.models import (
    CardinalityLimits as CardinalityLimitsConfig,
)
from opentelemetry.configuration.models import (
    ConsoleMetricExporter as ConsoleMetricExporterConfig,
)
from opentelemetry.configuration.models import (
    ExemplarFilter as ExemplarFilterConfig,
)
from opentelemetry.configuration.models import (
    ExperimentalMeterConfig as MeterConfigConfig,
)
from opentelemetry.configuration.models import (
    ExperimentalMeterConfigurator as MeterConfiguratorConfig,
)
from opentelemetry.configuration.models import (
    ExperimentalOtlpFileMetricExporter as ExperimentalOtlpFileMetricExporterConfig,
)
from opentelemetry.configuration.models import (
    ExperimentalPrometheusMetricExporter as PrometheusMetricExporterConfig,
)
from opentelemetry.configuration.models import (
    ExporterDefaultHistogramAggregation,
    ExporterTemporalityPreference,
    InstrumentType,
    OtlpHttpEncoding,
)
from opentelemetry.configuration.models import (
    MeterProvider as MeterProviderConfig,
)
from opentelemetry.configuration.models import (
    MetricProducer as MetricProducerConfig,
)
from opentelemetry.configuration.models import (
    MetricReader as MetricReaderConfig,
)
from opentelemetry.configuration.models import (
    OtlpGrpcMetricExporter as OtlpGrpcMetricExporterConfig,
)
from opentelemetry.configuration.models import (
    OtlpHttpMetricExporter as OtlpHttpMetricExporterConfig,
)
from opentelemetry.configuration.models import (
    PeriodicMetricReader as PeriodicMetricReaderConfig,
)
from opentelemetry.configuration.models import (
    PullMetricExporter as PullMetricExporterConfig,
)
from opentelemetry.configuration.models import (
    PullMetricReader as PullMetricReaderConfig,
)
from opentelemetry.configuration.models import (
    PushMetricExporter as PushMetricExporterConfig,
)
from opentelemetry.configuration.models import (
    View as ViewConfig,
)
from opentelemetry.sdk.metrics import (
    AlwaysOffExemplarFilter,
    AlwaysOnExemplarFilter,
    Counter,
    Histogram,
    MeterProvider,
    ObservableCounter,
    ObservableGauge,
    ObservableUpDownCounter,
    TraceBasedExemplarFilter,
    UpDownCounter,
    _Gauge,
)
from opentelemetry.sdk.metrics._internal import (
    _MeterConfig,
    _RuleBasedMeterConfigurator,
)
from opentelemetry.sdk.metrics.export import (
    AggregationTemporality,
    CardinalityLimits,
    ConsoleMetricExporter,
    MetricExporter,
    MetricProducer,
    MetricReader,
    PeriodicExportingMetricReader,
)
from opentelemetry.sdk.metrics.view import (
    Aggregation,
    DefaultAggregation,
    DropAggregation,
    ExplicitBucketHistogramAggregation,
    ExponentialBucketHistogramAggregation,
    LastValueAggregation,
    SumAggregation,
    View,
)
from opentelemetry.sdk.resources import Resource

_logger = logging.getLogger(__name__)


# Default interval/timeout per OTel spec (milliseconds).
_DEFAULT_EXPORT_INTERVAL_MILLIS = 60000
_DEFAULT_EXPORT_TIMEOUT_MILLIS = 30000

# Instrument type → SDK instrument class mapping (for View selectors).
_INSTRUMENT_TYPE_MAP: dict[InstrumentType, type] = {
    InstrumentType.counter: Counter,
    InstrumentType.up_down_counter: UpDownCounter,
    InstrumentType.histogram: Histogram,
    InstrumentType.gauge: _Gauge,
    InstrumentType.observable_counter: ObservableCounter,
    InstrumentType.observable_gauge: ObservableGauge,
    InstrumentType.observable_up_down_counter: ObservableUpDownCounter,
}


def _map_temporality(
    pref: ExporterTemporalityPreference | None,
) -> dict[type, AggregationTemporality]:
    """Map a temporality preference to an explicit preferred_temporality dict.

    Always returns an explicit dict to suppress OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE.
    Default (None or cumulative) → all instruments CUMULATIVE.
    """
    if pref is None or pref == ExporterTemporalityPreference.cumulative:
        return {
            Counter: AggregationTemporality.CUMULATIVE,
            UpDownCounter: AggregationTemporality.CUMULATIVE,
            Histogram: AggregationTemporality.CUMULATIVE,
            ObservableCounter: AggregationTemporality.CUMULATIVE,
            ObservableUpDownCounter: AggregationTemporality.CUMULATIVE,
            ObservableGauge: AggregationTemporality.CUMULATIVE,
        }
    if pref == ExporterTemporalityPreference.delta:
        return {
            Counter: AggregationTemporality.DELTA,
            UpDownCounter: AggregationTemporality.CUMULATIVE,
            Histogram: AggregationTemporality.DELTA,
            ObservableCounter: AggregationTemporality.DELTA,
            ObservableUpDownCounter: AggregationTemporality.CUMULATIVE,
            ObservableGauge: AggregationTemporality.CUMULATIVE,
        }
    if pref == ExporterTemporalityPreference.low_memory:
        return {
            Counter: AggregationTemporality.DELTA,
            UpDownCounter: AggregationTemporality.CUMULATIVE,
            Histogram: AggregationTemporality.DELTA,
            ObservableCounter: AggregationTemporality.CUMULATIVE,
            ObservableUpDownCounter: AggregationTemporality.CUMULATIVE,
            ObservableGauge: AggregationTemporality.CUMULATIVE,
        }
    raise ConfigurationError(
        f"Unsupported temporality preference '{pref}'. Supported values: cumulative, delta, low_memory."
    )


def _map_histogram_aggregation(
    pref: ExporterDefaultHistogramAggregation | None,
) -> dict[type, Aggregation]:
    """Map a histogram aggregation preference to an explicit preferred_aggregation dict.

    Always returns an explicit dict to suppress
    OTEL_EXPORTER_OTLP_METRICS_DEFAULT_HISTOGRAM_AGGREGATION.
    Default (None or explicit_bucket_histogram) → ExplicitBucketHistogramAggregation.
    """
    if pref is None or pref == ExporterDefaultHistogramAggregation.explicit_bucket_histogram:
        return {Histogram: ExplicitBucketHistogramAggregation()}
    if pref == ExporterDefaultHistogramAggregation.base2_exponential_bucket_histogram:
        return {Histogram: ExponentialBucketHistogramAggregation()}
    raise ConfigurationError(
        f"Unsupported default histogram aggregation '{pref}'. "
        "Supported values: explicit_bucket_histogram, base2_exponential_bucket_histogram."
    )


def _create_aggregation(config: AggregationConfig) -> Aggregation:
    """Create an SDK Aggregation from config, passing through detail parameters."""
    if config.default is not None:
        return DefaultAggregation()
    if config.drop is not None:
        return DropAggregation()
    if config.explicit_bucket_histogram is not None:
        return ExplicitBucketHistogramAggregation(
            boundaries=config.explicit_bucket_histogram.boundaries,
            record_min_max=(
                config.explicit_bucket_histogram.record_min_max
                if config.explicit_bucket_histogram.record_min_max is not None
                else True
            ),
        )
    if config.base2_exponential_bucket_histogram is not None:
        kwargs = {}
        if config.base2_exponential_bucket_histogram.max_size is not None:
            kwargs["max_size"] = config.base2_exponential_bucket_histogram.max_size
        if config.base2_exponential_bucket_histogram.max_scale is not None:
            kwargs["max_scale"] = config.base2_exponential_bucket_histogram.max_scale
        if config.base2_exponential_bucket_histogram.record_min_max is not None:
            kwargs["record_min_max"] = config.base2_exponential_bucket_histogram.record_min_max
        return ExponentialBucketHistogramAggregation(**kwargs)
    if config.last_value is not None:
        return LastValueAggregation()
    if config.sum is not None:
        return SumAggregation()
    raise ConfigurationError(
        f"Unknown or unsupported aggregation type in config: {config!r}. "
        "Supported types: default, drop, explicit_bucket_histogram, "
        "base2_exponential_bucket_histogram, last_value, sum."
    )


def _create_view(config: ViewConfig) -> View:
    """Create an SDK View from config."""
    selector = config.selector
    stream = config.stream

    instrument_type = None
    if selector.instrument_type is not None:
        instrument_type = _INSTRUMENT_TYPE_MAP.get(selector.instrument_type)
        if instrument_type is None:
            raise ConfigurationError(f"Unknown instrument type: {selector.instrument_type!r}")

    attribute_keys: set[str] | None = None
    if stream.attribute_keys is not None:
        if stream.attribute_keys.excluded:
            _logger.warning(
                "attribute_keys.excluded is not supported by the Python SDK View; the exclusion list will be ignored."
            )
        if stream.attribute_keys.included is not None:
            attribute_keys = set(stream.attribute_keys.included)

    aggregation = None
    if stream.aggregation is not None:
        aggregation = _create_aggregation(stream.aggregation)

    return View(
        instrument_type=instrument_type,
        instrument_name=selector.instrument_name,
        meter_name=selector.meter_name,
        meter_version=selector.meter_version,
        meter_schema_url=selector.meter_schema_url,
        instrument_unit=selector.unit,
        name=stream.name,
        description=stream.description,
        attribute_keys=attribute_keys,
        aggregation=aggregation,
        aggregation_cardinality_limit=stream.aggregation_cardinality_limit,
    )


def _create_console_metric_exporter(
    config: ConsoleMetricExporterConfig,
) -> MetricExporter:
    """Create a ConsoleMetricExporter from config."""
    preferred_temporality = _map_temporality(config.temporality_preference)
    preferred_aggregation = _map_histogram_aggregation(config.default_histogram_aggregation)
    return ConsoleMetricExporter(
        preferred_temporality=preferred_temporality,
        preferred_aggregation=preferred_aggregation,
    )


def _create_otlp_http_metric_exporter(
    config: OtlpHttpMetricExporterConfig,
) -> MetricExporter:
    """Create an OTLP HTTP metric exporter from config."""
    _validate_http_tls(config.tls, "otlp_http")
    tls = config.tls
    headers = _parse_headers(config.headers, config.headers_list)
    timeout = _resolve_export_timeout(config.timeout)
    preferred_temporality = _map_temporality(config.temporality_preference)
    preferred_aggregation = _map_histogram_aggregation(config.default_histogram_aggregation)

    match config.encoding:
        case None | OtlpHttpEncoding.protobuf:
            _warn_unsupported_otlp_size_limits(
                "otlp_http",
                "metrics",
                config.max_request_size,
                config.max_response_size,
                max_request_size_supported=True,
            )
            try:
                # pylint: disable=import-outside-toplevel,no-name-in-module
                from opentelemetry.exporter.otlp.proto.http import (  # noqa: PLC0415
                    Compression,
                )
                from opentelemetry.exporter.otlp.proto.http.metric_exporter import (  # noqa: PLC0415
                    OTLPMetricExporter,
                )
            except ImportError as exc:
                raise MissingDependencyError(
                    package="opentelemetry-exporter-otlp-proto-http",
                    feature="otlp_http metric exporter",
                ) from exc

            compression = _map_compression(config.compression, Compression, allow_deflate=True)
            return OTLPMetricExporter(
                endpoint=_resolve_otlp_http_endpoint(config.endpoint, "metrics"),
                certificate_file=tls.ca_file if tls is not None else None,
                client_key_file=tls.key_file if tls is not None else None,
                client_certificate_file=tls.cert_file if tls is not None else None,
                headers=headers,
                timeout=timeout,
                compression=compression,
                preferred_temporality=preferred_temporality,
                preferred_aggregation=preferred_aggregation,
                max_request_size=config.max_request_size,
            )
        case OtlpHttpEncoding.json:
            _warn_unsupported_otlp_size_limits(
                "otlp_http JSON",
                "metrics",
                config.max_request_size,
                config.max_response_size,
                max_request_size_supported=False,
            )
            try:
                # pylint: disable=import-outside-toplevel,no-name-in-module
                from opentelemetry.exporter.otlp.common.http import (  # noqa: PLC0415
                    Compression as JsonCompression,
                )
                from opentelemetry.exporter.otlp.json.http.metric_exporter import (  # noqa: PLC0415
                    OTLPMetricExporter as JsonOTLPMetricExporter,
                )
            except ImportError as exc:
                raise MissingDependencyError(
                    package="opentelemetry-exporter-otlp-json-http",
                    feature="otlp_http JSON metric exporter",
                ) from exc

            compression = _map_compression(config.compression, JsonCompression, allow_deflate=True)
            return JsonOTLPMetricExporter(
                endpoint=_resolve_otlp_http_endpoint(config.endpoint, "metrics"),
                certificate_file=tls.ca_file if tls is not None else None,
                client_key_file=tls.key_file if tls is not None else None,
                client_certificate_file=tls.cert_file if tls is not None else None,
                headers=headers,
                timeout=timeout,
                compression=compression,
                preferred_temporality=preferred_temporality,
                preferred_aggregation=preferred_aggregation,
            )
        case _:
            raise ConfigurationError(
                f"Unsupported OTLP HTTP encoding '{config.encoding}'. Supported values: protobuf, json."
            )


def _create_otlp_grpc_metric_exporter(
    config: OtlpGrpcMetricExporterConfig,
) -> MetricExporter:
    """Create an OTLP gRPC metric exporter from config."""
    try:
        # pylint: disable=import-outside-toplevel,no-name-in-module
        import grpc  # noqa: PLC0415  # type: ignore[import-untyped]

        from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import (  # noqa: PLC0415  # type: ignore[import-untyped]
            OTLPMetricExporter,
        )
    except ImportError as exc:
        raise MissingDependencyError(
            package="opentelemetry-exporter-otlp-proto-grpc",
            feature="otlp_grpc metric exporter",
        ) from exc

    _warn_unsupported_otlp_size_limits(
        "otlp_grpc", "metrics", config.max_request_size, config.max_response_size, max_request_size_supported=False
    )
    compression = _map_compression(config.compression, grpc.Compression)
    headers = _parse_headers(config.headers, config.headers_list)
    endpoint = _resolve_otlp_grpc_endpoint(config.endpoint)
    timeout = _resolve_export_timeout(config.timeout)
    preferred_temporality = _map_temporality(config.temporality_preference)
    preferred_aggregation = _map_histogram_aggregation(config.default_histogram_aggregation)

    return OTLPMetricExporter(  # type: ignore[return-value]
        endpoint=endpoint,
        insecure=_grpc_insecure_from_tls(endpoint, config.tls),
        credentials=_grpc_credentials_from_tls(config.tls),
        headers=headers,
        timeout=timeout,
        compression=compression,  # type: ignore[arg-type]
        preferred_temporality=preferred_temporality,
        preferred_aggregation=preferred_aggregation,
    )


def _create_otlp_file_development_metric_exporter(
    config: ExperimentalOtlpFileMetricExporterConfig,
) -> MetricExporter:
    """Create an OTLP file (JSON Lines) metric exporter from config."""
    try:
        # pylint: disable=import-outside-toplevel,no-name-in-module
        from opentelemetry.exporter.otlp.json.file.metric_exporter import (  # noqa: PLC0415  # type: ignore[import-untyped]
            FileMetricExporter,
        )
    except ImportError as exc:
        raise ConfigurationError(
            "otlp_file_development metric exporter requires 'opentelemetry-exporter-otlp-json-file'. "
            "Install it with: pip install opentelemetry-exporter-otlp-json-file"
        ) from exc

    path = _parse_otlp_file_output_stream(config.output_stream)
    preferred_temporality = _map_temporality(config.temporality_preference)
    preferred_aggregation = _map_histogram_aggregation(config.default_histogram_aggregation)
    return (
        FileMetricExporter(
            path,
            preferred_temporality=preferred_temporality,
            preferred_aggregation=preferred_aggregation,
        )
        if path is not None
        else FileMetricExporter(
            preferred_temporality=preferred_temporality,
            preferred_aggregation=preferred_aggregation,
        )
    )


def _create_push_metric_exporter(
    config: PushMetricExporterConfig,
) -> MetricExporter:
    """Create a push metric exporter from config.

    Known exporter types are checked via typed fields on the PushMetricExporter
    dataclass. Unknown exporter names captured in additional_properties
    by the @_additional_properties decorator are loaded via the
    ``opentelemetry_metrics_exporter`` entry point group.
    """
    match config:
        case PushMetricExporterConfig(otlp_http=exporter_config) if exporter_config is not None:
            return _create_otlp_http_metric_exporter(exporter_config)
        case PushMetricExporterConfig(otlp_grpc=exporter_config) if exporter_config is not None:
            return _create_otlp_grpc_metric_exporter(exporter_config)
        case PushMetricExporterConfig(console=exporter_config) if exporter_config is not None:
            return _create_console_metric_exporter(exporter_config)
        case PushMetricExporterConfig(otlp_file_development=exporter_config) if exporter_config is not None:
            return _create_otlp_file_development_metric_exporter(exporter_config)
        case PushMetricExporterConfig(additional_properties=additional_properties) if additional_properties:
            name, plugin_config = next(iter(additional_properties.items()))
            return load_entry_point("opentelemetry_metrics_exporter", name)(**(plugin_config or {}))
        case _:
            raise ConfigurationError(
                "No exporter type specified in push metric exporter config. "
                "Supported types: console, otlp_http, otlp_grpc, otlp_file_development."
            )


def _create_cardinality_limits(config: CardinalityLimitsConfig | None) -> CardinalityLimits | None:
    """Create the SDK per-instrument cardinality limits from config.

    Each instrument type uses its own limit and falls back to ``default``.
    Instrument types left out of the result use the SDK default limit.
    """
    if config is None:
        return None
    limits: CardinalityLimits = {}
    for instrument_class, limit in (
        (Counter, config.counter),
        (UpDownCounter, config.up_down_counter),
        (Histogram, config.histogram),
        (_Gauge, config.gauge),
        (ObservableCounter, config.observable_counter),
        (ObservableUpDownCounter, config.observable_up_down_counter),
        (ObservableGauge, config.observable_gauge),
    ):
        limit = limit if limit is not None else config.default
        if limit is not None:
            limits[instrument_class] = limit
    return limits


def _create_metric_producer(config: MetricProducerConfig) -> MetricProducer | None:
    """Create a MetricProducer from config.

    Plugin producers are loaded via the ``opentelemetry_metric_producer``
    entry point group. The deprecated ``opencensus`` producer is not supported
    and is skipped with a warning, so ``None`` is returned for it.
    """
    if config.opencensus is not None:
        _logger.warning("The opencensus metric producer is not supported and will be ignored.")
        return None
    if config.additional_properties:
        name, plugin_config = next(iter(config.additional_properties.items()))
        producer = load_entry_point("opentelemetry_metric_producer", name, require_unique=True)(**(plugin_config or {}))
        if not isinstance(producer, MetricProducer):
            raise ConfigurationError(
                f"Metric producer plugin '{name}' returned {type(producer).__name__}, which is not a MetricProducer."
            )
        return producer
    raise ConfigurationError("No producer type specified in metric producer config.")


def _create_metric_producers(configs: list[MetricProducerConfig] | None) -> list[MetricProducer]:
    """Create the MetricProducers for a reader, skipping unsupported producers."""
    producers = (_create_metric_producer(config) for config in configs or ())
    return [producer for producer in producers if producer is not None]


def _create_periodic_metric_reader(
    config: PeriodicMetricReaderConfig,
) -> PeriodicExportingMetricReader:
    """Create a PeriodicExportingMetricReader from config.

    Passes explicit interval/timeout defaults to suppress env var reading.
    Producers are created before the exporter so that a producer failure
    does not leave an exporter behind.
    """
    metric_producers = _create_metric_producers(config.producers)
    cardinality_limits = _create_cardinality_limits(config.cardinality_limits)
    exporter = _create_push_metric_exporter(config.exporter)
    interval = config.interval if config.interval is not None else _DEFAULT_EXPORT_INTERVAL_MILLIS
    timeout = config.timeout if config.timeout is not None else _DEFAULT_EXPORT_TIMEOUT_MILLIS
    # A timeout of 0 means no limit.
    export_timeout_millis = math.inf if timeout == 0 else float(timeout)
    return PeriodicExportingMetricReader(
        exporter=exporter,
        export_interval_millis=float(interval),
        export_timeout_millis=export_timeout_millis,
        cardinality_limits=cardinality_limits,
        metric_producers=metric_producers,
    )


def _create_prometheus_metric_reader(
    config: PrometheusMetricExporterConfig,
    cardinality_limits: CardinalityLimits | None = None,
) -> MetricReader:
    """Create a PrometheusMetricReader from config.

    Dynamically imports the prometheus exporter package to avoid a hard
    dependency. Maps config fields to constructor parameters. The reader
    starts the HTTP server and stops it on shutdown. Exporter versions
    without HttpServerPrometheusMetricReader fall back to starting the
    server separately, which leaves it running after shutdown.
    """
    disable_target_info = (
        config.target_info_enabled_development is not None and not config.target_info_enabled_development
    )

    scope_info_enabled = config.scope_info_enabled is None or config.scope_info_enabled
    resource_attribute_filter = (
        _include_exclude_predicate(config.resource_constant_labels)
        if config.resource_constant_labels is not None
        else None
    )

    port = config.port if config.port is not None else 9464
    host = config.host if config.host is not None else "localhost"

    # pylint: disable=import-outside-toplevel,no-name-in-module
    try:
        from opentelemetry.exporter.prometheus import (  # noqa: PLC0415
            HttpServerPrometheusMetricReader,
        )
    except ImportError:
        pass
    else:
        return HttpServerPrometheusMetricReader(
            port=port,
            addr=host,
            disable_target_info=disable_target_info,
            scope_info_enabled=scope_info_enabled,
            resource_attribute_filter=resource_attribute_filter,
            cardinality_limits=cardinality_limits,
        )

    try:
        from prometheus_client import start_http_server  # noqa: PLC0415

        from opentelemetry.exporter.prometheus import (  # noqa: PLC0415
            PrometheusMetricReader,
        )
    except ImportError as exc:
        raise MissingDependencyError(
            package="opentelemetry-exporter-prometheus",
            feature="prometheus pull metric exporter",
        ) from exc

    _logger.warning(
        "The installed opentelemetry-exporter-prometheus does not provide HttpServerPrometheusMetricReader, "
        "so the Prometheus HTTP server will not be stopped on shutdown. "
        "Upgrade opentelemetry-exporter-prometheus to stop it on shutdown."
    )
    reader = PrometheusMetricReader(
        disable_target_info=disable_target_info,
        scope_info_enabled=scope_info_enabled,
        resource_attribute_filter=resource_attribute_filter,
        cardinality_limits=cardinality_limits,
    )
    start_http_server(port=port, addr=host)
    return reader


def _create_pull_metric_exporter(
    config: PullMetricExporterConfig,
    cardinality_limits: CardinalityLimits | None = None,
) -> MetricReader:
    """Create a pull metric exporter (which is itself a MetricReader) from config.

    Pull metric exporters like Prometheus are combined reader+exporter objects:
    the "exporter" IS the reader. The config schema models them as separate
    exporter configs, but the factory returns a MetricReader.

    Plugin pull exporters are loaded via the ``opentelemetry_pull_metric_exporter``
    entry point group.
    """
    if config.prometheus_development is not None:
        return _create_prometheus_metric_reader(config.prometheus_development, cardinality_limits)
    if config.additional_properties:
        name, plugin_config = next(iter(config.additional_properties.items()))
        if cardinality_limits is not None:
            _logger.warning(
                "cardinality_limits is not yet supported for pull metric exporter plugins and will be ignored."
            )
        return load_entry_point("opentelemetry_pull_metric_exporter", name)(**(plugin_config or {}))
    raise ConfigurationError(
        "No exporter type specified in pull metric exporter config. Supported types: prometheus_development."
    )


def _create_pull_metric_reader(
    config: PullMetricReaderConfig,
) -> MetricReader:
    """Create a pull MetricReader from config.

    The pull reader's exporter is itself a MetricReader (combined reader+exporter).
    producers are not yet supported.
    """
    if config.producers:
        _logger.warning(
            "MetricProducer configuration is not yet supported for pull metric readers and will be ignored."
        )
    return _create_pull_metric_exporter(config.exporter, _create_cardinality_limits(config.cardinality_limits))


def _create_metric_reader(config: MetricReaderConfig) -> MetricReader:
    """Create a MetricReader from config."""
    if config.periodic is not None:
        return _create_periodic_metric_reader(config.periodic)
    if config.pull is not None:
        return _create_pull_metric_reader(config.pull)
    raise ConfigurationError("No reader type specified in metric reader config. Supported types: periodic, pull.")


def _create_exemplar_filter(
    value: ExemplarFilterConfig,
) -> object:
    """Create an SDK exemplar filter from config enum value."""
    if value == ExemplarFilterConfig.always_on:
        return AlwaysOnExemplarFilter()
    if value == ExemplarFilterConfig.always_off:
        return AlwaysOffExemplarFilter()
    if value == ExemplarFilterConfig.trace_based:
        return TraceBasedExemplarFilter()
    raise ConfigurationError(
        f"Unknown exemplar filter value: {value!r}. Supported values: always_on, always_off, trace_based."
    )


def _to_meter_config(config: MeterConfigConfig | None) -> _MeterConfig:
    """Map an experimental per-meter config to an SDK ``_MeterConfig``.

    Only ``enabled`` is honored — it is the sole field the SDK
    ``_MeterConfig`` exposes. An absent ``enabled`` leaves the meter enabled.
    """
    if config is None or config.enabled is None:
        return _MeterConfig.default()
    return _MeterConfig(is_enabled=config.enabled)


def _create_meter_configurator(
    config: MeterConfiguratorConfig,
) -> _RuleBasedMeterConfigurator:
    """Build a rule-based meter configurator from experimental config.

    Each entry in ``meters`` maps an instrumentation-scope name glob to a
    per-meter config; ``default_config`` applies to scopes matching no glob.
    Rules are evaluated in order, so earlier entries take precedence.
    """
    rules = [
        (
            _scope_name_matches_glob(matcher.name),
            _to_meter_config(matcher.config),
        )
        for matcher in (config.meters or [])
    ]
    return _RuleBasedMeterConfigurator(
        rules=rules,
        default_config=_to_meter_config(config.default_config),
    )


def create_meter_provider(
    config: MeterProviderConfig | None,
    resource: Resource | None = None,
) -> MeterProvider:
    """Create an SDK MeterProvider from declarative config.

    Does NOT read OTEL_METRIC_EXPORT_INTERVAL, OTEL_METRICS_EXEMPLAR_FILTER,
    or any other env vars for values explicitly controlled by the config.
    Absent config values use OTel spec defaults, matching Java SDK behavior.

    Args:
        config: MeterProvider config from the parsed config file, or None.
        resource: Resource to attach to the provider.

    Returns:
        A configured MeterProvider.
    """
    # Always pass an explicit exemplar filter to suppress env var reading.
    # Spec default is trace_based.
    exemplar_filter: object = TraceBasedExemplarFilter()
    if config is not None and config.exemplar_filter is not None:
        exemplar_filter = _create_exemplar_filter(config.exemplar_filter)

    readers: list[MetricReader] = []
    views: list[View] = []

    try:
        if config is not None:
            for reader_config in config.readers:
                readers.append(_create_metric_reader(reader_config))
            if config.views:
                for view_config in config.views:
                    views.append(_create_view(view_config))
            if config.view_matching_mode_development is not None:
                _logger.warning("view_matching_mode/development is not yet supported and will be ignored.")

        meter_configurator = (
            _create_meter_configurator(config.meter_configurator_development)
            if config is not None and config.meter_configurator_development is not None
            else None
        )

        return MeterProvider(
            resource=resource,
            metric_readers=readers,
            exemplar_filter=exemplar_filter,  # type: ignore[arg-type]
            views=views,
            _meter_configurator=meter_configurator,
        )
    except Exception:
        # Readers created so far are not owned by any provider yet, shut them
        # down so their exporters and background threads do not leak.
        for reader in readers:
            try:
                reader.shutdown()
            # pylint: disable-next=broad-exception-caught
            except Exception:
                _logger.exception("Failed to shut down metric reader after configuration error.")
        raise


def configure_meter_provider(
    config: MeterProviderConfig | None,
    resource: Resource | None = None,
) -> None:
    """Configure the global MeterProvider from declarative config.

    When config is None (meter_provider section absent from config file),
    the global is not set — matching Java/JS SDK behavior.

    Args:
        config: MeterProvider config from the parsed config file, or None.
        resource: Resource to attach to the provider.
    """
    if config is None:
        return
    metrics.set_meter_provider(create_meter_provider(config, resource))
