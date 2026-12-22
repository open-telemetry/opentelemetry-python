# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import logging
from contextlib import ExitStack

from opentelemetry import trace
from opentelemetry.configuration._common import (
    _grpc_credentials_from_tls,
    _grpc_insecure_from_tls,
    _map_compression,
    _matches_glob,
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
    ExperimentalComposableRuleBasedSampler as RuleBasedSamplerConfig,
)
from opentelemetry.configuration.models import (
    ExperimentalComposableRuleBasedSamplerRule as RuleBasedSamplerRuleConfig,
)
from opentelemetry.configuration.models import (
    ExperimentalComposableSampler as ComposableSamplerConfig,
)
from opentelemetry.configuration.models import (
    ExperimentalOtlpFileExporter as ExperimentalOtlpFileExporterConfig,
)
from opentelemetry.configuration.models import (
    ExperimentalTracerConfig as TracerConfigConfig,
)
from opentelemetry.configuration.models import (
    ExperimentalTracerConfigurator as TracerConfiguratorConfig,
)
from opentelemetry.configuration.models import (
    IdGenerator as IdGeneratorConfig,
)
from opentelemetry.configuration.models import (
    OtlpGrpcExporter as OtlpGrpcExporterConfig,
)
from opentelemetry.configuration.models import (
    OtlpHttpExporter as OtlpHttpExporterConfig,
)
from opentelemetry.configuration.models import (
    ParentBasedSampler as ParentBasedSamplerConfig,
)
from opentelemetry.configuration.models import (
    Sampler as SamplerConfig,
)
from opentelemetry.configuration.models import (
    SpanExporter as SpanExporterConfig,
)
from opentelemetry.configuration.models import (
    SpanLimits as SpanLimitsConfig,
)
from opentelemetry.configuration.models import (
    SpanProcessor as SpanProcessorConfig,
)
from opentelemetry.configuration.models import (
    TracerProvider as TracerProviderConfig,
)
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import (
    _DEFAULT_OTEL_EVENT_ATTRIBUTE_COUNT_LIMIT,
    _DEFAULT_OTEL_LINK_ATTRIBUTE_COUNT_LIMIT,
    _DEFAULT_OTEL_SPAN_ATTRIBUTE_COUNT_LIMIT,
    _DEFAULT_OTEL_SPAN_EVENT_COUNT_LIMIT,
    _DEFAULT_OTEL_SPAN_LINK_COUNT_LIMIT,
    SpanLimits,
    SpanProcessor,
    TracerProvider,
    _RuleBasedTracerConfigurator,
    _TracerConfig,
)
from opentelemetry.sdk.trace._sampling_experimental import (
    ComposableSampler,
    composable_always_off,
    composable_always_on,
    composable_parent_threshold,
    composable_probability,
    composable_rule_based,
    composite_sampler,
)
from opentelemetry.sdk.trace._sampling_experimental._rule_based import (
    AllPredicate,
    AlwaysMatchPredicate,
    AttributePatternsPredicate,
    AttributeValuesPredicate,
    ParentPredicate,
    PredicateT,
    RulesT,
    SpanKindPredicate,
)
from opentelemetry.sdk.trace.export import (
    _DEFAULT_EXPORT_TIMEOUT_MILLIS,
    _DEFAULT_MAX_EXPORT_BATCH_SIZE,
    _DEFAULT_MAX_QUEUE_SIZE,
    _DEFAULT_SCHEDULE_DELAY_MILLIS,
    BatchSpanProcessor,
    ConsoleSpanExporter,
    SimpleSpanProcessor,
    SpanExporter,
)
from opentelemetry.sdk.trace.id_generator import IdGenerator, RandomIdGenerator
from opentelemetry.sdk.trace.sampling import (
    ALWAYS_OFF,
    ALWAYS_ON,
    AlwaysRecordSampler,
    ParentBased,
    Sampler,
    TraceIdRatioBased,
)
from opentelemetry.trace import SpanKind as TraceSpanKind

_logger = logging.getLogger(__name__)

# Default sampler per the OTel spec: parent_based with always_on root.
_DEFAULT_SAMPLER = ParentBased(root=ALWAYS_ON)


def _create_otlp_http_span_exporter(
    config: OtlpHttpExporterConfig,
) -> SpanExporter:
    """Create an OTLP HTTP span exporter from config."""
    _validate_http_tls(config.tls, "otlp_http")
    tls = config.tls
    headers = _parse_headers(config.headers, config.headers_list)
    timeout = _resolve_export_timeout(config.timeout)

    match config.encoding:
        case None | OtlpHttpEncoding.protobuf:
            _warn_unsupported_otlp_size_limits(
                "otlp_http", "spans", config.max_request_size, config.max_response_size, max_request_size_supported=True
            )
            try:
                # pylint: disable=import-outside-toplevel,no-name-in-module
                from opentelemetry.exporter.otlp.proto.http import (  # noqa: PLC0415
                    Compression,
                )
                from opentelemetry.exporter.otlp.proto.http.trace_exporter import (  # noqa: PLC0415
                    OTLPSpanExporter,
                )
            except ImportError as exc:
                raise MissingDependencyError(
                    package="opentelemetry-exporter-otlp-proto-http",
                    feature="otlp_http span exporter",
                ) from exc

            compression = _map_compression(config.compression, Compression, allow_deflate=True)
            return OTLPSpanExporter(
                endpoint=_resolve_otlp_http_endpoint(config.endpoint, "traces"),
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
                "spans",
                config.max_request_size,
                config.max_response_size,
                max_request_size_supported=False,
            )
            try:
                # pylint: disable=import-outside-toplevel,no-name-in-module
                from opentelemetry.exporter.otlp.common.http import (  # noqa: PLC0415
                    Compression as JsonCompression,
                )
                from opentelemetry.exporter.otlp.json.http.trace_exporter import (  # noqa: PLC0415
                    OTLPSpanExporter as JsonOTLPSpanExporter,
                )
            except ImportError as exc:
                raise MissingDependencyError(
                    package="opentelemetry-exporter-otlp-json-http",
                    feature="otlp_http JSON span exporter",
                ) from exc

            compression = _map_compression(config.compression, JsonCompression, allow_deflate=True)
            return JsonOTLPSpanExporter(
                endpoint=_resolve_otlp_http_endpoint(config.endpoint, "traces"),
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


def _create_otlp_grpc_span_exporter(
    config: OtlpGrpcExporterConfig,
) -> SpanExporter:
    """Create an OTLP gRPC span exporter from config."""
    try:
        # pylint: disable=import-outside-toplevel,no-name-in-module
        from opentelemetry.exporter.otlp.proto.grpc.exporter import Compression  # noqa: PLC0415
        from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import (  # noqa: PLC0415  # type: ignore[import-untyped]
            OTLPSpanExporter,
        )
    except ImportError as exc:
        raise MissingDependencyError(
            package="opentelemetry-exporter-otlp-proto-grpc",
            feature="otlp_grpc span exporter",
        ) from exc

    _warn_unsupported_otlp_size_limits(
        "otlp_grpc", "spans", config.max_request_size, config.max_response_size, max_request_size_supported=False
    )
    compression = _map_compression(config.compression, Compression)
    headers = _parse_headers(config.headers, config.headers_list)
    endpoint = _resolve_otlp_grpc_endpoint(config.endpoint)
    timeout = _resolve_export_timeout(config.timeout)

    return OTLPSpanExporter(  # type: ignore[return-value]
        endpoint=endpoint,
        insecure=_grpc_insecure_from_tls(endpoint, config.tls),
        credentials=_grpc_credentials_from_tls(config.tls),
        headers=headers,
        timeout=timeout,
        compression=compression,  # type: ignore[arg-type]
    )


def _create_otlp_file_development_span_exporter(
    config: ExperimentalOtlpFileExporterConfig,
) -> SpanExporter:
    """Create an OTLP file (JSON Lines) span exporter from config."""
    try:
        # pylint: disable=import-outside-toplevel,no-name-in-module
        from opentelemetry.exporter.otlp.json.file.trace_exporter import (  # noqa: PLC0415  # type: ignore[import-untyped]
            FileSpanExporter,
        )
    except ImportError as exc:
        raise ConfigurationError(
            "otlp_file_development span exporter requires 'opentelemetry-exporter-otlp-json-file'. "
            "Install it with: pip install opentelemetry-exporter-otlp-json-file"
        ) from exc

    path = _parse_otlp_file_output_stream(config.output_stream)
    return FileSpanExporter(path) if path is not None else FileSpanExporter()


def _create_span_exporter(config: SpanExporterConfig) -> SpanExporter:
    """Create a span exporter from config.

    Known exporter types are checked via typed fields on the SpanExporter
    dataclass. Unknown exporter names captured in additional_properties
    by the @_additional_properties decorator are loaded via the
    ``opentelemetry_traces_exporter`` entry point group.
    """
    match config:
        case SpanExporterConfig(otlp_http=exporter_config) if exporter_config is not None:
            return _create_otlp_http_span_exporter(exporter_config)
        case SpanExporterConfig(otlp_grpc=exporter_config) if exporter_config is not None:
            return _create_otlp_grpc_span_exporter(exporter_config)
        case SpanExporterConfig(console=exporter_config) if exporter_config is not None:
            return ConsoleSpanExporter()
        case SpanExporterConfig(otlp_file_development=exporter_config) if exporter_config is not None:
            return _create_otlp_file_development_span_exporter(exporter_config)
        case SpanExporterConfig(additional_properties=additional_properties) if additional_properties:
            name, plugin_config = next(iter(additional_properties.items()))
            return load_entry_point("opentelemetry_traces_exporter", name)(**(plugin_config or {}))
        case _:
            raise ConfigurationError(
                "No exporter type specified in span exporter config. "
                "Supported types: otlp_http, otlp_grpc, console, otlp_file_development."
            )


def _create_span_processor(
    config: SpanProcessorConfig,
) -> SpanProcessor:
    """Create a span processor from config, applying schema defaults to absent fields."""
    if config.batch is not None:
        batch = config.batch
        exporter = _create_span_exporter(batch.exporter)
        return BatchSpanProcessor(
            exporter,
            max_queue_size=(batch.max_queue_size if batch.max_queue_size is not None else _DEFAULT_MAX_QUEUE_SIZE),
            schedule_delay_millis=(
                batch.schedule_delay if batch.schedule_delay is not None else _DEFAULT_SCHEDULE_DELAY_MILLIS
            ),
            max_export_batch_size=(
                batch.max_export_batch_size
                if batch.max_export_batch_size is not None
                else _DEFAULT_MAX_EXPORT_BATCH_SIZE
            ),
            export_timeout_millis=(
                batch.export_timeout if batch.export_timeout is not None else _DEFAULT_EXPORT_TIMEOUT_MILLIS
            ),
        )
    if config.simple is not None:
        return SimpleSpanProcessor(_create_span_exporter(config.simple.exporter))
    if config.additional_properties:
        name, plugin_config = next(iter(config.additional_properties.items()))
        processor = load_entry_point("opentelemetry_traces_processor", name, require_unique=True)(
            **(plugin_config or {})
        )
        if not isinstance(processor, SpanProcessor):
            raise ConfigurationError(
                f"Span processor plugin '{name}' returned {type(processor).__name__}, which is not a SpanProcessor."
            )
        return processor
    raise ConfigurationError("No processor type specified in span processor config. Supported types: batch, simple.")


def _create_experimental_composable_sampler(
    config: ComposableSamplerConfig,
) -> ComposableSampler:
    """Create an experimental composable sampler from config"""
    if config.always_on is not None:
        return composable_always_on()
    if config.always_off is not None:
        return composable_always_off()
    if config.parent_threshold is not None:
        return composable_parent_threshold(_create_experimental_composable_sampler(config.parent_threshold.root))
    if config.probability is not None:
        ratio = config.probability.ratio
        return composable_probability(ratio if ratio is not None else 1.0)
    if config.rule_based is not None:
        return composable_rule_based(_create_rule_based_sampler_rules(config.rule_based))
    raise ConfigurationError(
        f"Unknown or unsupported experimental composable sampler type in config: {config!r}. "
        "Supported types: always_on, always_off, parent_threshold, probability, rule_based."
    )


def _create_rule_based_sampler_rules(
    config: RuleBasedSamplerConfig,
) -> RulesT:
    if config.rules is None:
        return []
    return [
        (
            _create_rule_based_sampler_rule_predicate(rule),
            _create_experimental_composable_sampler(rule.sampler),
        )
        for rule in config.rules
    ]


def _create_rule_based_sampler_rule_predicate(
    config: RuleBasedSamplerRuleConfig,
) -> PredicateT:
    predicates: list[PredicateT] = []
    if config.attribute_values is not None:
        predicates.append(
            AttributeValuesPredicate(
                config.attribute_values.key,
                config.attribute_values.values,
            )
        )
    if config.attribute_patterns is not None:
        predicates.append(
            AttributePatternsPredicate(
                config.attribute_patterns.key,
                config.attribute_patterns.included,
                config.attribute_patterns.excluded,
                matcher=_matches_glob,
            )
        )
    if config.span_kinds is not None:
        predicates.append(
            SpanKindPredicate([TraceSpanKind[span_kind.value.upper()] for span_kind in config.span_kinds])
        )
    if config.parent is not None:
        predicates.append(ParentPredicate([parent.value for parent in config.parent]))
    if not predicates:
        return AlwaysMatchPredicate()
    if len(predicates) == 1:
        return predicates[0]
    return AllPredicate(predicates)


# pylint: disable-next=too-many-return-statements
def _create_sampler(config: SamplerConfig) -> Sampler:
    """Create a sampler from config.

    Built-in sampler types are checked via typed fields on the Sampler
    dataclass. User-defined sampler names captured in additional_properties
    by the @_additional_properties decorator are loaded via the
    ``opentelemetry_sampler`` entry point group, and the plugin's
    configuration mapping is passed to the factory as keyword arguments.
    """
    if config.always_on is not None:
        return ALWAYS_ON
    if config.always_off is not None:
        return ALWAYS_OFF
    if config.always_record is not None:
        return AlwaysRecordSampler(_create_sampler(config.always_record.root))
    if config.trace_id_ratio_based is not None:
        ratio = config.trace_id_ratio_based.ratio
        return TraceIdRatioBased(ratio if ratio is not None else 1.0)
    if config.composite_development is not None:
        return composite_sampler(_create_experimental_composable_sampler(config.composite_development))
    if config.parent_based is not None:
        return _create_parent_based_sampler(config.parent_based)
    if config.additional_properties:
        name, plugin_config = next(iter(config.additional_properties.items()))
        return load_entry_point("opentelemetry_sampler", name)(**(plugin_config or {}))
    raise ConfigurationError(
        f"Unsupported sampler type in config: {config!r}. "
        "Supported types: always_on, always_off, always_record, composite_development, "
        "trace_id_ratio_based, parent_based."
    )


def _create_id_generator(config: IdGeneratorConfig) -> IdGenerator:
    """Create an IdGenerator from config.

    Built-in ``random`` resolves to ``RandomIdGenerator``; unknown names
    load from the ``opentelemetry_id_generator`` entry point group (the
    same group ``OTEL_PYTHON_ID_GENERATOR`` uses today).
    """
    if config.random is not None:
        return RandomIdGenerator()
    if config.additional_properties:
        name, plugin_config = next(iter(config.additional_properties.items()))
        return load_entry_point("opentelemetry_id_generator", name)(**(plugin_config or {}))
    raise ConfigurationError("No id_generator type specified in config. Supported built-in types: random.")


def _create_parent_based_sampler(config: ParentBasedSamplerConfig) -> Sampler:
    """Create a ParentBased sampler from config, applying SDK defaults for absent delegates."""
    root = _create_sampler(config.root) if config.root is not None else ALWAYS_ON
    kwargs: dict = {"root": root}
    if config.remote_parent_sampled is not None:
        kwargs["remote_parent_sampled"] = _create_sampler(config.remote_parent_sampled)
    if config.remote_parent_not_sampled is not None:
        kwargs["remote_parent_not_sampled"] = _create_sampler(config.remote_parent_not_sampled)
    if config.local_parent_sampled is not None:
        kwargs["local_parent_sampled"] = _create_sampler(config.local_parent_sampled)
    if config.local_parent_not_sampled is not None:
        kwargs["local_parent_not_sampled"] = _create_sampler(config.local_parent_not_sampled)
    return ParentBased(**kwargs)


def _create_span_limits(
    config: SpanLimitsConfig,
    global_limits: AttributeLimits | None = None,
) -> SpanLimits:
    """Create SpanLimits from config.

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

    resolved_attribute_count_limit = (
        attribute_count_limit if attribute_count_limit is not None else _DEFAULT_OTEL_SPAN_ATTRIBUTE_COUNT_LIMIT
    )
    return SpanLimits(
        max_attributes=resolved_attribute_count_limit,
        max_span_attributes=resolved_attribute_count_limit,
        max_events=(
            config.event_count_limit if config.event_count_limit is not None else _DEFAULT_OTEL_SPAN_EVENT_COUNT_LIMIT
        ),
        max_links=(
            config.link_count_limit if config.link_count_limit is not None else _DEFAULT_OTEL_SPAN_LINK_COUNT_LIMIT
        ),
        max_event_attributes=(
            config.event_attribute_count_limit
            if config.event_attribute_count_limit is not None
            else _DEFAULT_OTEL_EVENT_ATTRIBUTE_COUNT_LIMIT
        ),
        max_link_attributes=(
            config.link_attribute_count_limit
            if config.link_attribute_count_limit is not None
            else _DEFAULT_OTEL_LINK_ATTRIBUTE_COUNT_LIMIT
        ),
        max_attribute_length=(
            attribute_value_length_limit if attribute_value_length_limit is not None else SpanLimits.UNSET
        ),
        max_span_attribute_length=(
            attribute_value_length_limit if attribute_value_length_limit is not None else SpanLimits.UNSET
        ),
    )


def _to_tracer_config(config: TracerConfigConfig | None) -> _TracerConfig:
    """Map an experimental per-tracer config to an SDK ``_TracerConfig``.

    Only ``enabled`` is honored — it is the sole field the SDK
    ``_TracerConfig`` exposes. An absent ``enabled`` leaves the tracer enabled.
    """
    if config is None or config.enabled is None:
        return _TracerConfig.default()
    return _TracerConfig(is_enabled=config.enabled)


def _create_tracer_configurator(
    config: TracerConfiguratorConfig,
) -> _RuleBasedTracerConfigurator:
    """Build a rule-based tracer configurator from experimental config.

    Each entry in ``tracers`` maps an instrumentation-scope name glob to a
    per-tracer config; ``default_config`` applies to scopes matching no glob.
    Rules are evaluated in order, so earlier entries take precedence.
    """
    rules = [
        (
            _scope_name_matches_glob(matcher.name),
            _to_tracer_config(matcher.config),
        )
        for matcher in (config.tracers or [])
    ]
    return _RuleBasedTracerConfigurator(
        rules=rules,
        default_config=_to_tracer_config(config.default_config),
    )


def create_tracer_provider(
    config: TracerProviderConfig | None,
    resource: Resource | None = None,
    global_attribute_limits: AttributeLimits | None = None,
) -> TracerProvider:
    """Create an SDK TracerProvider from declarative config.

    Does NOT read OTEL_TRACES_SAMPLER, OTEL_SPAN_*_LIMIT, or any other env vars
    for values that are explicitly controlled by the config. Absent config values
    use OTel spec defaults (not env vars), matching Java SDK behavior.

    Args:
        config: TracerProvider config from the parsed config file, or None.
        resource: Resource to attach to the provider.
        global_attribute_limits: Top-level attribute_limits from the root config,
            used as a fallback when per-signal limits are not specified.

    Returns:
        A configured TracerProvider.
    """
    sampler = _create_sampler(config.sampler) if config is not None and config.sampler is not None else _DEFAULT_SAMPLER
    id_generator = (
        _create_id_generator(config.id_generator) if config is not None and config.id_generator is not None else None
    )
    if config is not None and config.limits is not None:
        limits = config.limits

    else:
        limits = SpanLimitsConfig()

    span_limits = _create_span_limits(limits, global_attribute_limits)

    tracer_configurator = (
        _create_tracer_configurator(config.tracer_configurator_development)
        if config is not None and config.tracer_configurator_development is not None
        else None
    )

    provider = TracerProvider(
        resource=resource,
        sampler=sampler,
        span_limits=span_limits,
        id_generator=id_generator,
        _tracer_configurator=tracer_configurator,
    )

    if config is None:
        return provider

    processors = []
    with ExitStack() as cleanup:
        cleanup.callback(_run_cleanup_callback, provider.shutdown)
        for proc_config in config.processors:
            processor = _create_span_processor(proc_config)
            cleanup.callback(_run_cleanup_callback, processor.shutdown)
            processors.append(processor)
        cleanup.pop_all()

    for processor in processors:
        provider.add_span_processor(processor)

    return provider


def configure_tracer_provider(
    config: TracerProviderConfig | None,
    resource: Resource | None = None,
    global_attribute_limits: AttributeLimits | None = None,
) -> None:
    """Configure the global TracerProvider from declarative config.

    When config is None (tracer_provider section absent from config file),
    the global is not set — matching Java/JS SDK behavior and the spec's
    "a noop tracer provider is used" default.

    Args:
        config: TracerProvider config from the parsed config file, or None.
        resource: Resource to attach to the provider.
        global_attribute_limits: Top-level attribute_limits from the root config,
            used as a fallback when per-signal limits are not specified.
    """
    if config is None:
        return
    trace.set_tracer_provider(create_tracer_provider(config, resource, global_attribute_limits))
