# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

# Tests access private members of SDK classes to assert correct configuration.
# pylint: disable=protected-access
# pylint: disable=too-many-lines

import math
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from opentelemetry import trace as trace_api
from opentelemetry.configuration._conversion import _dict_to_dataclass
from opentelemetry.configuration._tracer_provider import (
    _create_span_processor,
    configure_tracer_provider,
    create_tracer_provider,
)
from opentelemetry.configuration.file._loader import ConfigurationError
from opentelemetry.configuration.models import (
    AlwaysRecordSampler as AlwaysRecordSamplerConfig,
)
from opentelemetry.configuration.models import (
    AttributeLimits,
    OtlpHttpEncoding,
)
from opentelemetry.configuration.models import (
    BatchSpanProcessor as BatchSpanProcessorConfig,
)
from opentelemetry.configuration.models import (
    ExperimentalComposableProbabilitySampler as ComposableProbabilityConfig,
)
from opentelemetry.configuration.models import (
    ExperimentalComposableRuleBasedSampler as RuleBasedSamplerConfig,
)
from opentelemetry.configuration.models import (
    ExperimentalComposableRuleBasedSamplerRule as RuleBasedSamplerRuleConfig,
)
from opentelemetry.configuration.models import (
    ExperimentalComposableRuleBasedSamplerRuleAttributePatterns as RuleAttributePatternsConfig,
)
from opentelemetry.configuration.models import (
    ExperimentalComposableRuleBasedSamplerRuleAttributeValues as RuleAttributeValuesConfig,
)
from opentelemetry.configuration.models import (
    ExperimentalComposableSampler as ComposableSamplerConfig,
)
from opentelemetry.configuration.models import (
    ExperimentalOtlpFileExporter as ExperimentalOtlpFileExporterConfig,
)
from opentelemetry.configuration.models import (
    ExperimentalSpanParent as SpanParentConfig,
)
from opentelemetry.configuration.models import (
    ExperimentalTracerConfig as TracerConfigConfig,
)
from opentelemetry.configuration.models import (
    ExperimentalTracerConfigurator as TracerConfiguratorConfig,
)
from opentelemetry.configuration.models import (
    ExperimentalTracerMatcherAndConfig as TracerMatcherAndConfig,
)
from opentelemetry.configuration.models import (
    GrpcTls as GrpcTlsConfig,
)
from opentelemetry.configuration.models import (
    HttpTls as HttpTlsConfig,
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
    SimpleSpanProcessor as SimpleSpanProcessorConfig,
)
from opentelemetry.configuration.models import (
    SpanExporter as SpanExporterConfig,
)
from opentelemetry.configuration.models import (
    SpanKind as SpanKindConfig,
)
from opentelemetry.configuration.models import (
    SpanLimits as SpanLimitsConfig,
)
from opentelemetry.configuration.models import (
    SpanProcessor as SpanProcessorConfig,
)
from opentelemetry.configuration.models import (
    TraceIdRatioBasedSampler as TraceIdRatioBasedConfig,
)
from opentelemetry.configuration.models import (
    TracerProvider as TracerProviderConfig,
)
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    ConsoleSpanExporter,
    SimpleSpanProcessor,
)
from opentelemetry.sdk.trace.id_generator import RandomIdGenerator
from opentelemetry.sdk.trace.sampling import (
    ALWAYS_OFF,
    ALWAYS_ON,
    AlwaysRecordSampler,
    Decision,
    ParentBased,
    Sampler,
    TraceIdRatioBased,
)
from opentelemetry.sdk.util.instrumentation import InstrumentationScope
from opentelemetry.trace import SpanContext, TraceFlags
from opentelemetry.trace import SpanKind as TraceSpanKind

TRACE_ID = int("00112233445566778800000000000000", 16)
SPAN_ID = int("0123456789abcdef", 16)


class TestCreateTracerProviderBasic(unittest.TestCase):
    def test_none_config_returns_provider(self):
        resource = Resource({"service.name": "test"})
        provider = create_tracer_provider(None, resource)
        self.assertIsInstance(provider, TracerProvider)

    def test_none_config_uses_supplied_resource(self):
        resource = Resource({"service.name": "svc"})
        provider = create_tracer_provider(None, resource)
        self.assertIs(provider._resource, resource)

    def test_none_config_uses_default_sampler(self):
        provider = create_tracer_provider(None)
        self.assertIsInstance(provider.sampler, ParentBased)

    def test_none_config_no_processors(self):
        provider = create_tracer_provider(None)
        self.assertEqual(len(provider._active_span_processor._span_processors), 0)

    def test_none_config_does_not_read_sampler_env_var(self):
        with patch.dict(os.environ, {"OTEL_TRACES_SAMPLER": "always_off"}):
            provider = create_tracer_provider(None)
        self.assertIsInstance(provider.sampler, ParentBased)

    def test_none_config_does_not_read_span_limit_env_var(self):
        with patch.dict(os.environ, {"OTEL_SPAN_ATTRIBUTE_COUNT_LIMIT": "1"}):
            provider = create_tracer_provider(None)
        self.assertEqual(provider._span_limits.max_span_attributes, 128)

    def test_configure_none_does_not_set_global(self):
        original = __import__("opentelemetry.trace", fromlist=["get_tracer_provider"]).get_tracer_provider()
        configure_tracer_provider(None)
        after = __import__("opentelemetry.trace", fromlist=["get_tracer_provider"]).get_tracer_provider()
        self.assertIs(original, after)

    def test_configure_with_config_sets_global(self):
        config = TracerProviderConfig(processors=[])
        with patch("opentelemetry.configuration._tracer_provider.trace.set_tracer_provider") as mock_set:
            configure_tracer_provider(config)
            mock_set.assert_called_once()
            arg = mock_set.call_args[0][0]
            self.assertIsInstance(arg, TracerProvider)

    def test_processors_added_in_order(self):
        mock_proc_a = MagicMock()
        mock_proc_b = MagicMock()
        config = TracerProviderConfig(processors=[])
        provider = create_tracer_provider(config)
        provider.add_span_processor(mock_proc_a)
        provider.add_span_processor(mock_proc_b)
        procs = provider._active_span_processor._span_processors
        self.assertIs(procs[0], mock_proc_a)
        self.assertIs(procs[1], mock_proc_b)

    def test_span_limits_from_config(self):
        config = TracerProviderConfig(
            processors=[],
            limits=SpanLimitsConfig(
                attribute_count_limit=5,
                event_count_limit=10,
                link_count_limit=3,
            ),
        )
        provider = create_tracer_provider(config)
        self.assertEqual(provider._span_limits.max_span_attributes, 5)
        self.assertEqual(provider._span_limits.max_events, 10)
        self.assertEqual(provider._span_limits.max_links, 3)


class TestCreateSampler(unittest.TestCase):
    @staticmethod
    def _make_provider(sampler_config):
        return create_tracer_provider(TracerProviderConfig(processors=[], sampler=sampler_config))

    def test_always_on(self):
        provider = self._make_provider(SamplerConfig(always_on={}))
        self.assertIs(provider.sampler, ALWAYS_ON)

    def test_always_off(self):
        provider = self._make_provider(SamplerConfig(always_off={}))
        self.assertIs(provider.sampler, ALWAYS_OFF)

    def test_always_record_wraps_root_sampler(self):
        provider = self._make_provider(
            SamplerConfig(always_record=AlwaysRecordSamplerConfig(root=SamplerConfig(always_off={})))
        )
        self.assertIsInstance(provider.sampler, AlwaysRecordSampler)
        self.assertEqual(provider.sampler.get_description(), f"AlwaysRecordSampler{{{ALWAYS_OFF.get_description()}}}")
        result = provider.sampler.should_sample(None, TRACE_ID, "span")
        self.assertEqual(result.decision, Decision.RECORD_ONLY)

    def test_trace_id_ratio_based(self):
        provider = self._make_provider(SamplerConfig(trace_id_ratio_based=TraceIdRatioBasedConfig(ratio=0.5)))
        self.assertIsInstance(provider.sampler, TraceIdRatioBased)
        self.assertAlmostEqual(provider.sampler._rate, 0.5)

    def test_trace_id_ratio_based_none_ratio_defaults_to_1(self):
        provider = self._make_provider(SamplerConfig(trace_id_ratio_based=TraceIdRatioBasedConfig()))
        self.assertIsInstance(provider.sampler, TraceIdRatioBased)
        self.assertAlmostEqual(provider.sampler._rate, 1.0)

    def test_parent_based_with_root(self):
        provider = self._make_provider(
            SamplerConfig(parent_based=ParentBasedSamplerConfig(root=SamplerConfig(always_on={})))
        )
        self.assertIsInstance(provider.sampler, ParentBased)

    def test_parent_based_no_root_defaults_to_always_on(self):
        provider = self._make_provider(SamplerConfig(parent_based=ParentBasedSamplerConfig()))
        self.assertIsInstance(provider.sampler, ParentBased)
        self.assertIs(provider.sampler._root, ALWAYS_ON)

    def test_parent_based_with_delegate_samplers(self):
        provider = self._make_provider(
            SamplerConfig(
                parent_based=ParentBasedSamplerConfig(
                    root=SamplerConfig(always_on={}),
                    remote_parent_sampled=SamplerConfig(always_on={}),
                    remote_parent_not_sampled=SamplerConfig(always_off={}),
                    local_parent_sampled=SamplerConfig(always_on={}),
                    local_parent_not_sampled=SamplerConfig(always_off={}),
                )
            )
        )
        sampler = provider.sampler
        self.assertIsInstance(sampler, ParentBased)
        self.assertIs(sampler._remote_parent_sampled, ALWAYS_ON)
        self.assertIs(sampler._remote_parent_not_sampled, ALWAYS_OFF)
        self.assertIs(sampler._local_parent_sampled, ALWAYS_ON)
        self.assertIs(sampler._local_parent_not_sampled, ALWAYS_OFF)

    def test_no_sampler_raises_configuration_error(self):
        with self.assertRaises(ConfigurationError):
            self._make_provider(SamplerConfig())

    def test_null_valued_always_on_from_parsed_config(self):
        # Regression test for #5451: a leaf sampler written as ``always_on:``
        # (present, null) is parsed to ``None`` by the YAML loader. It must be
        # treated the same as ``always_on: {}`` rather than failing type
        # dispatch.
        sampler_config = _dict_to_dataclass({"always_on": None}, SamplerConfig)
        provider = self._make_provider(sampler_config)
        self.assertIs(provider.sampler, ALWAYS_ON)

    def test_null_valued_parent_based_delegates_from_parsed_config(self):
        # Regression test for #5451: the exact parent_based config from the
        # issue, where every leaf delegate is written with a null value.
        sampler_config = _dict_to_dataclass(
            {
                "parent_based": {
                    "root": {"always_on": None},
                    "remote_parent_sampled": {"always_on": None},
                    "remote_parent_not_sampled": {"always_off": None},
                    "local_parent_sampled": {"always_on": None},
                    "local_parent_not_sampled": {"always_off": None},
                }
            },
            SamplerConfig,
        )
        provider = self._make_provider(sampler_config)
        sampler = provider.sampler
        self.assertIsInstance(sampler, ParentBased)
        self.assertIs(sampler._root, ALWAYS_ON)
        self.assertIs(sampler._remote_parent_sampled, ALWAYS_ON)
        self.assertIs(sampler._remote_parent_not_sampled, ALWAYS_OFF)
        self.assertIs(sampler._local_parent_sampled, ALWAYS_ON)
        self.assertIs(sampler._local_parent_not_sampled, ALWAYS_OFF)

    def test_user_defined_sampler_loaded_via_entry_point(self):
        mock_sampler = MagicMock(spec=Sampler)
        mock_class = MagicMock(return_value=mock_sampler)
        with patch(
            "opentelemetry.configuration._common.entry_points",
            return_value=[MagicMock(**{"load.return_value": mock_class})],
        ):
            # pylint: disable=unexpected-keyword-arg
            provider = self._make_provider(SamplerConfig(my_custom_sampler={}))
        self.assertIs(provider.sampler, mock_sampler)
        mock_class.assert_called_once_with()

    def test_user_defined_sampler_receives_plugin_config(self):
        cases = [
            ({"my_custom_sampler": {"ratio": 0.25, "label": "x"}}, {"ratio": 0.25, "label": "x"}),
            ({"my_custom_sampler": {}}, {}),
            ({"my_custom_sampler": None}, {}),
        ]
        for config_dict, expected_kwargs in cases:
            with self.subTest(config=config_dict):
                mock_sampler = MagicMock(spec=Sampler)
                mock_class = MagicMock(return_value=mock_sampler)
                with patch(
                    "opentelemetry.configuration._common.entry_points",
                    return_value=[MagicMock(**{"load.return_value": mock_class})],
                ):
                    provider = self._make_provider(_dict_to_dataclass(config_dict, SamplerConfig))
                self.assertIs(provider.sampler, mock_sampler)
                mock_class.assert_called_once_with(**expected_kwargs)

    def test_user_defined_parent_based_root_receives_plugin_config(self):
        mock_sampler = MagicMock(spec=Sampler)
        mock_class = MagicMock(return_value=mock_sampler)
        sampler_config = _dict_to_dataclass(
            {"parent_based": {"root": {"my_custom_sampler": {"ratio": 0.25}}}},
            SamplerConfig,
        )
        with patch(
            "opentelemetry.configuration._common.entry_points",
            return_value=[MagicMock(**{"load.return_value": mock_class})],
        ):
            provider = self._make_provider(sampler_config)
        self.assertIsInstance(provider.sampler, ParentBased)
        self.assertIs(provider.sampler._root, mock_sampler)
        mock_class.assert_called_once_with(ratio=0.25)

    def test_user_defined_sampler_not_found_raises_configuration_error(self):
        with (
            patch(
                "opentelemetry.configuration._common.entry_points",
                return_value=[],
            ),
            self.assertRaises(ConfigurationError),
        ):
            # pylint: disable=unexpected-keyword-arg
            self._make_provider(SamplerConfig(no_such_sampler={}))


class TestCreateCompositeRuleBasedSampler(unittest.TestCase):
    @staticmethod
    def _make_provider(rule_based_config):
        return create_tracer_provider(
            TracerProviderConfig(
                processors=[],
                sampler=SamplerConfig(composite_development=ComposableSamplerConfig(rule_based=rule_based_config)),
            )
        )

    @staticmethod
    def _rule(sampler, **kwargs):
        return RuleBasedSamplerRuleConfig(sampler=sampler, **kwargs)

    @staticmethod
    def _always_on():
        return ComposableSamplerConfig(always_on={})

    @staticmethod
    def _always_off():
        return ComposableSamplerConfig(always_off={})

    @staticmethod
    def _attribute_values(key, values):
        return RuleAttributeValuesConfig(key=key, values=values)

    @staticmethod
    def _attribute_patterns(key, included=None, excluded=None):
        return RuleAttributePatternsConfig(
            key=key,
            included=included,
            excluded=excluded,
        )

    def _decision(
        self,
        rule_based_config,
        *,
        name="span",
        kind=None,
        attributes=None,
        parent_context=None,
    ):
        provider = self._make_provider(rule_based_config)
        return provider.sampler.should_sample(
            parent_context,
            TRACE_ID,
            name,
            kind,
            attributes,
            None,
        ).decision

    def test_composite_rule_based_no_rules_drops(self):
        decision = self._decision(RuleBasedSamplerConfig())

        self.assertEqual(decision, Decision.DROP)

    def test_composite_rule_based_no_condition_rule_matches(self):
        decision = self._decision(RuleBasedSamplerConfig(rules=[self._rule(self._always_on())]))

        self.assertEqual(decision, Decision.RECORD_AND_SAMPLE)

    def test_composite_rule_based_first_match_wins(self):
        rule_based = RuleBasedSamplerConfig(
            rules=[
                self._rule(
                    self._always_off(),
                    attribute_values=self._attribute_values("http.route", ["/health"]),
                ),
                self._rule(
                    self._always_on(),
                    attribute_values=self._attribute_values("http.route", ["/health"]),
                ),
            ]
        )

        decision = self._decision(rule_based, attributes={"http.route": "/health"})

        self.assertEqual(decision, Decision.DROP)

    def test_composite_rule_based_attribute_values_stringifies_values(self):
        decision = self._decision(
            RuleBasedSamplerConfig(
                rules=[
                    self._rule(
                        self._always_on(),
                        attribute_values=self._attribute_values("http.response.status_code", ["404"]),
                    )
                ]
            ),
            attributes={"http.response.status_code": 404},
        )

        self.assertEqual(decision, Decision.RECORD_AND_SAMPLE)

    def test_composite_rule_based_attribute_values_match_array_item(self):
        decision = self._decision(
            RuleBasedSamplerConfig(
                rules=[
                    self._rule(
                        self._always_on(),
                        attribute_values=self._attribute_values("http.request.method", ["POST"]),
                    )
                ]
            ),
            attributes={"http.request.method": ("GET", "POST")},
        )

        self.assertEqual(decision, Decision.RECORD_AND_SAMPLE)

    def test_composite_rule_based_attribute_patterns_include_exclude(self):
        rule_based = RuleBasedSamplerConfig(
            rules=[
                self._rule(
                    self._always_on(),
                    attribute_patterns=self._attribute_patterns(
                        "http.route",
                        ["/api/*"],
                        ["/api/private/*"],
                    ),
                )
            ]
        )

        included = self._decision(rule_based, attributes={"http.route": "/api/users"})
        excluded = self._decision(rule_based, attributes={"http.route": "/api/private/user"})
        case_mismatch = self._decision(rule_based, attributes={"http.route": "/API/users"})

        self.assertEqual(included, Decision.RECORD_AND_SAMPLE)
        self.assertEqual(excluded, Decision.DROP)
        self.assertEqual(case_mismatch, Decision.DROP)

    def test_composite_rule_based_attribute_patterns_literal_brackets(self):
        cases = [
            (["/api/[bc]"], None, "/api/[bc]", True),
            (["/api/[bc]"], None, "/api/b", False),
            (["/api/[bc]*"], None, "/api/[bc]/users", True),
            (["/api/[bc]*"], None, "/api/b/users", False),
            (None, ["/api/[bc]"], "/api/[bc]", False),
            (None, ["/api/[bc]"], "/api/b", True),
            (None, ["/api/[bc]*"], "/api/[bc]/users", False),
            (None, ["/api/[bc]*"], "/api/b/users", True),
            (["/api/*"], ["/api/[bc]*"], "/api/[bc]/users", False),
            (["/api/[bc]"], ["/api/[bc]"], "/api/[bc]", False),
            (["/api/[bc]*"], None, "/API/[bc]/users", False),
            (["/api/[bc]"], None, ("/api/b", "/api/[bc]"), True),
        ]
        for included, excluded, value, expected in cases:
            with self.subTest(included=included, excluded=excluded, value=value):
                rule_based = RuleBasedSamplerConfig(
                    rules=[
                        self._rule(
                            self._always_on(),
                            attribute_patterns=self._attribute_patterns("http.route", included, excluded),
                        )
                    ]
                )
                decision = self._decision(rule_based, attributes={"http.route": value})
                self.assertEqual(decision, Decision.RECORD_AND_SAMPLE if expected else Decision.DROP)

    def test_composite_rule_based_span_kind(self):
        rule_based = RuleBasedSamplerConfig(
            rules=[
                self._rule(
                    self._always_on(),
                    span_kinds=[SpanKindConfig.server],
                )
            ]
        )

        server = self._decision(rule_based, kind=TraceSpanKind.SERVER)
        client = self._decision(rule_based, kind=TraceSpanKind.CLIENT)

        self.assertEqual(server, Decision.RECORD_AND_SAMPLE)
        self.assertEqual(client, Decision.DROP)

    def test_composite_rule_based_parent(self):
        local_parent_context = trace_api.set_span_in_context(
            trace_api.NonRecordingSpan(
                SpanContext(
                    TRACE_ID,
                    SPAN_ID,
                    is_remote=False,
                    trace_flags=TraceFlags.get_default(),
                )
            )
        )
        remote_parent_context = trace_api.set_span_in_context(
            trace_api.NonRecordingSpan(
                SpanContext(
                    TRACE_ID,
                    SPAN_ID,
                    is_remote=True,
                    trace_flags=TraceFlags.get_default(),
                )
            )
        )
        rule_based = RuleBasedSamplerConfig(
            rules=[
                self._rule(
                    self._always_on(),
                    parent=[SpanParentConfig.local],
                )
            ]
        )

        local = self._decision(rule_based, parent_context=local_parent_context)
        remote = self._decision(rule_based, parent_context=remote_parent_context)
        no_parent = self._decision(rule_based)

        self.assertEqual(local, Decision.RECORD_AND_SAMPLE)
        self.assertEqual(remote, Decision.DROP)
        self.assertEqual(no_parent, Decision.DROP)

    def test_composite_rule_based_multiple_conditions_are_anded(self):
        rule_based = RuleBasedSamplerConfig(
            rules=[
                self._rule(
                    self._always_on(),
                    attribute_values=self._attribute_values("http.route", ["/users"]),
                    span_kinds=[SpanKindConfig.server],
                )
            ]
        )

        matching = self._decision(
            rule_based,
            kind=TraceSpanKind.SERVER,
            attributes={"http.route": "/users"},
        )
        wrong_kind = self._decision(
            rule_based,
            kind=TraceSpanKind.CLIENT,
            attributes={"http.route": "/users"},
        )

        self.assertEqual(matching, Decision.RECORD_AND_SAMPLE)
        self.assertEqual(wrong_kind, Decision.DROP)

    def test_composite_rule_based_nested_probability_sampler(self):
        provider = self._make_provider(
            RuleBasedSamplerConfig(
                rules=[self._rule(ComposableSamplerConfig(probability=ComposableProbabilityConfig(ratio=0.0)))]
            )
        )

        expected = "ComposableRuleBased{[(AlwaysMatch:ComposableProbability{threshold=max, ratio=0.0})]}"
        self.assertEqual(
            provider.sampler.get_description(),
            expected,
        )


class TestCreateSpanExporterAndProcessor(unittest.TestCase):  # pylint: disable=too-many-public-methods
    # pylint: disable=no-self-use

    @staticmethod
    def _make_batch_config(exporter_config):
        return TracerProviderConfig(
            processors=[SpanProcessorConfig(batch=BatchSpanProcessorConfig(exporter=exporter_config))]
        )

    @staticmethod
    def _make_simple_config(exporter_config):
        return TracerProviderConfig(
            processors=[SpanProcessorConfig(simple=SimpleSpanProcessorConfig(exporter=exporter_config))]
        )

    def test_console_exporter_batch(self):
        config = self._make_batch_config(SpanExporterConfig(console={}))
        provider = create_tracer_provider(config)
        procs = provider._active_span_processor._span_processors
        self.assertEqual(len(procs), 1)
        self.assertIsInstance(procs[0], BatchSpanProcessor)
        self.assertIsInstance(procs[0].span_exporter, ConsoleSpanExporter)

    def test_batch_processor_zero_schedule_delay(self):
        config = TracerProviderConfig(
            processors=[
                SpanProcessorConfig(
                    batch=BatchSpanProcessorConfig(exporter=SpanExporterConfig(console={}), schedule_delay=0)
                )
            ]
        )
        provider = create_tracer_provider(config)
        procs = provider._active_span_processor._span_processors
        self.assertEqual(procs[0]._batch_processor._schedule_delay_millis, 0)
        provider.shutdown()

    def test_console_exporter_simple(self):
        config = self._make_simple_config(SpanExporterConfig(console={}))
        provider = create_tracer_provider(config)
        procs = provider._active_span_processor._span_processors
        self.assertIsInstance(procs[0], SimpleSpanProcessor)
        self.assertIsInstance(procs[0].span_exporter, ConsoleSpanExporter)

    def test_otlp_http_missing_package_raises(self):
        config = self._make_batch_config(SpanExporterConfig(otlp_http=OtlpHttpExporterConfig()))
        with (
            patch.dict(
                sys.modules,
                {
                    "opentelemetry.exporter.otlp.proto.http.trace_exporter": None,
                    "opentelemetry.exporter.otlp.proto.http": None,
                },
            ),
            self.assertRaises(ConfigurationError) as ctx,
        ):
            create_tracer_provider(config)
        self.assertIn("otlp-proto-http", str(ctx.exception))

    def test_otlp_http_created_with_endpoint(self):
        mock_exporter_cls = MagicMock()
        mock_compression_cls = MagicMock()
        mock_compression_cls.Gzip = "gzip_val"
        mock_module = MagicMock()
        mock_module.OTLPSpanExporter = mock_exporter_cls
        mock_http_module = MagicMock()
        mock_http_module.Compression = mock_compression_cls

        with patch.dict(
            sys.modules,
            {
                "opentelemetry.exporter.otlp.proto.http.trace_exporter": mock_module,
                "opentelemetry.exporter.otlp.proto.http": mock_http_module,
            },
        ):
            config = self._make_batch_config(
                SpanExporterConfig(
                    otlp_http=OtlpHttpExporterConfig(
                        endpoint="http://localhost:4318",
                        encoding=OtlpHttpEncoding.protobuf,
                    )
                )
            )
            create_tracer_provider(config)

        mock_exporter_cls.assert_called_once_with(
            endpoint="http://localhost:4318",
            certificate_file=None,
            client_key_file=None,
            client_certificate_file=None,
            headers=None,
            timeout=10.0,
            compression=mock_compression_cls.NoCompression,
            max_request_size=None,
        )

    def test_otlp_http_max_request_size_passed_through(self):
        mock_exporter_cls = MagicMock()
        mock_module = MagicMock()
        mock_module.OTLPSpanExporter = mock_exporter_cls

        with patch.dict(
            sys.modules,
            {
                "opentelemetry.exporter.otlp.proto.http.trace_exporter": mock_module,
                "opentelemetry.exporter.otlp.proto.http": MagicMock(),
            },
        ):
            create_tracer_provider(
                self._make_batch_config(SpanExporterConfig(otlp_http=OtlpHttpExporterConfig(max_request_size=1024)))
            )

        self.assertEqual(mock_exporter_cls.call_args.kwargs["max_request_size"], 1024)

    def test_otlp_unsupported_size_limits_warn(self):
        modules = {
            "opentelemetry.exporter.otlp.proto.grpc.exporter": MagicMock(),
            "opentelemetry.exporter.otlp.proto.grpc.trace_exporter": MagicMock(),
            "opentelemetry.exporter.otlp.proto.http": MagicMock(),
            "opentelemetry.exporter.otlp.proto.http.trace_exporter": MagicMock(),
            "opentelemetry.exporter.otlp.common.http": MagicMock(),
            "opentelemetry.exporter.otlp.json.http.trace_exporter": MagicMock(),
        }
        cases = [
            (
                "grpc max_request_size",
                SpanExporterConfig(otlp_grpc=OtlpGrpcExporterConfig(max_request_size=1024)),
                "max_request_size is not yet supported for otlp_grpc exporter for spans",
            ),
            (
                "grpc max_response_size",
                SpanExporterConfig(otlp_grpc=OtlpGrpcExporterConfig(max_response_size=1024)),
                "max_response_size is not yet supported for otlp_grpc exporter for spans",
            ),
            (
                "http max_response_size",
                SpanExporterConfig(otlp_http=OtlpHttpExporterConfig(max_response_size=1024)),
                "max_response_size is not yet supported for otlp_http exporter for spans",
            ),
            (
                "http json max_request_size",
                SpanExporterConfig(
                    otlp_http=OtlpHttpExporterConfig(max_request_size=1024, encoding=OtlpHttpEncoding.json)
                ),
                "max_request_size is not yet supported for otlp_http JSON exporter for spans",
            ),
        ]
        for name, exporter_config, expected in cases:
            with (
                self.subTest(name),
                patch.dict(sys.modules, modules),
                self.assertLogs("opentelemetry.configuration._common", level="WARNING") as logs,
            ):
                create_tracer_provider(self._make_batch_config(exporter_config))
                self.assertTrue(any(expected in message for message in logs.output), logs.output)

    def test_otlp_http_zero_timeout_is_unlimited(self):
        mock_exporter_cls = MagicMock()
        mock_module = MagicMock()
        mock_module.OTLPSpanExporter = mock_exporter_cls

        with patch.dict(
            sys.modules,
            {
                "opentelemetry.exporter.otlp.proto.http.trace_exporter": mock_module,
                "opentelemetry.exporter.otlp.proto.http": MagicMock(),
            },
        ):
            config = self._make_batch_config(SpanExporterConfig(otlp_http=OtlpHttpExporterConfig(timeout=0)))
            create_tracer_provider(config)

        self.assertEqual(mock_exporter_cls.call_args.kwargs["timeout"], math.inf)

    def test_otlp_http_json_missing_package_raises(self):
        config = self._make_batch_config(
            SpanExporterConfig(otlp_http=OtlpHttpExporterConfig(encoding=OtlpHttpEncoding.json))
        )
        with (
            patch.dict(
                sys.modules,
                {
                    "opentelemetry.exporter.otlp.common.http": None,
                    "opentelemetry.exporter.otlp.json.http.trace_exporter": None,
                },
            ),
            self.assertRaises(ConfigurationError) as ctx,
        ):
            create_tracer_provider(config)
        self.assertIn("opentelemetry-exporter-otlp-json-http", str(ctx.exception))

    def test_otlp_http_json_created_with_config(self):
        mock_exporter_cls = MagicMock()
        mock_compression_cls = SimpleNamespace(DEFLATE="json_deflate")
        mock_common_module = MagicMock()
        mock_common_module.Compression = mock_compression_cls
        mock_exporter_module = MagicMock()
        mock_exporter_module.OTLPSpanExporter = mock_exporter_cls

        with patch.dict(
            sys.modules,
            {
                "opentelemetry.exporter.otlp.common.http": mock_common_module,
                "opentelemetry.exporter.otlp.json.http.trace_exporter": mock_exporter_module,
            },
        ):
            config = self._make_batch_config(
                SpanExporterConfig(
                    otlp_http=OtlpHttpExporterConfig(
                        endpoint="http://collector:4318/v1/traces",
                        headers_list="x-api-key=secret",
                        compression="deflate",
                        timeout=5000,
                        encoding=OtlpHttpEncoding.json,
                    )
                )
            )
            create_tracer_provider(config)

        mock_exporter_cls.assert_called_once_with(
            endpoint="http://collector:4318/v1/traces",
            certificate_file=None,
            client_key_file=None,
            client_certificate_file=None,
            headers={"x-api-key": "secret"},
            timeout=5.0,
            compression="json_deflate",
        )

    def test_otlp_http_created_with_deflate_compression(self):
        mock_exporter_cls = MagicMock()
        mock_compression_cls = MagicMock()
        mock_compression_cls.Deflate = "deflate_val"
        mock_module = MagicMock()
        mock_module.OTLPSpanExporter = mock_exporter_cls
        mock_http_module = MagicMock()
        mock_http_module.Compression = mock_compression_cls

        with patch.dict(
            sys.modules,
            {
                "opentelemetry.exporter.otlp.proto.http.trace_exporter": mock_module,
                "opentelemetry.exporter.otlp.proto.http": mock_http_module,
            },
        ):
            config = self._make_batch_config(
                SpanExporterConfig(otlp_http=OtlpHttpExporterConfig(compression="deflate"))
            )
            create_tracer_provider(config)

        _, kwargs = mock_exporter_cls.call_args
        self.assertEqual(kwargs["compression"], "deflate_val")

    def test_otlp_http_headers_list(self):
        mock_exporter_cls = MagicMock()
        mock_http_module = MagicMock()
        mock_module = MagicMock()
        mock_module.OTLPSpanExporter = mock_exporter_cls

        with patch.dict(
            sys.modules,
            {
                "opentelemetry.exporter.otlp.proto.http.trace_exporter": mock_module,
                "opentelemetry.exporter.otlp.proto.http": mock_http_module,
            },
        ):
            config = self._make_batch_config(
                SpanExporterConfig(otlp_http=OtlpHttpExporterConfig(headers_list="x-api-key=secret,env=prod"))
            )
            create_tracer_provider(config)

        _, kwargs = mock_exporter_cls.call_args
        self.assertEqual(kwargs["headers"], {"x-api-key": "secret", "env": "prod"})

    def test_otlp_file_development_missing_package_raises(self):
        config = self._make_batch_config(SpanExporterConfig(otlp_file_development=ExperimentalOtlpFileExporterConfig()))
        with (
            patch.dict(
                sys.modules,
                {
                    "opentelemetry.exporter.otlp.json.file.trace_exporter": None,
                },
            ),
            self.assertRaises(ConfigurationError) as ctx,
        ):
            create_tracer_provider(config)
        self.assertIn("opentelemetry-exporter-otlp-json-file", str(ctx.exception))

    def test_otlp_file_development_default_stdout(self):
        mock_exporter_cls = MagicMock()
        mock_module = MagicMock()
        mock_module.FileSpanExporter = mock_exporter_cls

        with patch.dict(
            sys.modules,
            {
                "opentelemetry.exporter.otlp.json.file.trace_exporter": mock_module,
            },
        ):
            config = self._make_batch_config(
                SpanExporterConfig(otlp_file_development=ExperimentalOtlpFileExporterConfig())
            )
            create_tracer_provider(config)

        mock_exporter_cls.assert_called_once_with()

    def test_otlp_file_development_file_uri(self):
        mock_exporter_cls = MagicMock()
        mock_module = MagicMock()
        mock_module.FileSpanExporter = mock_exporter_cls

        with patch.dict(
            sys.modules,
            {
                "opentelemetry.exporter.otlp.json.file.trace_exporter": mock_module,
            },
        ):
            config = self._make_batch_config(
                SpanExporterConfig(
                    otlp_file_development=ExperimentalOtlpFileExporterConfig(output_stream="file:///tmp/traces.jsonl")
                )
            )
            create_tracer_provider(config)

        mock_exporter_cls.assert_called_once_with("/tmp/traces.jsonl")

    def test_otlp_file_development_unsupported_output_stream_raises(self):
        mock_exporter_cls = MagicMock()
        mock_module = MagicMock()
        mock_module.FileSpanExporter = mock_exporter_cls

        with patch.dict(
            sys.modules,
            {
                "opentelemetry.exporter.otlp.json.file.trace_exporter": mock_module,
            },
        ):
            config = self._make_batch_config(
                SpanExporterConfig(
                    otlp_file_development=ExperimentalOtlpFileExporterConfig(output_stream="http://example")
                )
            )
            with self.assertRaises(ConfigurationError) as ctx:
                create_tracer_provider(config)
        self.assertIn("output_stream", str(ctx.exception))
        mock_exporter_cls.assert_not_called()

    def test_otlp_grpc_missing_package_raises(self):
        config = self._make_batch_config(SpanExporterConfig(otlp_grpc=OtlpGrpcExporterConfig()))
        with (
            patch.dict(
                sys.modules,
                {
                    "opentelemetry.exporter.otlp.proto.grpc.trace_exporter": None,
                    "opentelemetry.exporter.otlp.proto.grpc.exporter": None,
                },
            ),
            self.assertRaises(ConfigurationError) as ctx,
        ):
            create_tracer_provider(config)
        self.assertIn("otlp-proto-grpc", str(ctx.exception))

    def test_no_processor_type_raises(self):
        config = TracerProviderConfig(processors=[SpanProcessorConfig()])
        with self.assertRaises(ConfigurationError):
            create_tracer_provider(config)

    def test_no_exporter_type_raises(self):
        config = self._make_batch_config(SpanExporterConfig())
        with self.assertRaises(ConfigurationError):
            create_tracer_provider(config)

    def test_plugin_span_exporter_loaded_via_entry_point(self):
        mock_exporter = MagicMock()
        mock_class = MagicMock(return_value=mock_exporter)
        with patch(
            "opentelemetry.configuration._common.entry_points",
            return_value=[MagicMock(**{"load.return_value": mock_class})],
        ):
            config = self._make_batch_config(
                # pylint: disable=unexpected-keyword-arg
                SpanExporterConfig(my_custom_exporter={})
            )
            provider = create_tracer_provider(config)
        self.assertEqual(len(provider._active_span_processor._span_processors), 1)

    def test_unknown_span_exporter_raises_configuration_error(self):
        with patch(
            "opentelemetry.configuration._common.entry_points",
            return_value=[],
        ):
            config = self._make_batch_config(
                # pylint: disable=unexpected-keyword-arg
                SpanExporterConfig(no_such_exporter={})
            )
            with self.assertRaises(ConfigurationError):
                create_tracer_provider(config)


class TestCreateSpanExporterTls(unittest.TestCase):
    @staticmethod
    def _make_batch_config(exporter_config):
        return TracerProviderConfig(
            processors=[SpanProcessorConfig(batch=BatchSpanProcessorConfig(exporter=exporter_config))]
        )

    @patch.dict(os.environ, {"OTEL_EXPORTER_OTLP_INSECURE": "true", "OTEL_EXPORTER_OTLP_TRACES_INSECURE": "true"})
    def test_otlp_grpc_secure_default_ignores_insecure_env(self):
        for tls in (None, GrpcTlsConfig()):
            mock_module = MagicMock()
            with (
                self.subTest(tls=tls),
                patch.dict(
                    sys.modules,
                    {
                        "opentelemetry.exporter.otlp.proto.grpc.exporter": MagicMock(),
                        "opentelemetry.exporter.otlp.proto.grpc.trace_exporter": mock_module,
                    },
                ),
            ):
                mock_exporter_cls = mock_module.OTLPSpanExporter
                config = self._make_batch_config(
                    SpanExporterConfig(otlp_grpc=OtlpGrpcExporterConfig(endpoint="collector:4317", tls=tls))
                )
                provider = create_tracer_provider(config)
                try:
                    self.assertIs(mock_exporter_cls.call_args.kwargs["insecure"], False)
                finally:
                    provider.shutdown()

    def test_otlp_http_tls_files_passed(self):
        for encoding in (None, OtlpHttpEncoding.protobuf, OtlpHttpEncoding.json):
            with self.subTest(encoding=encoding):
                protocol = "json" if encoding == OtlpHttpEncoding.json else "proto"
                mock_exporter_cls = MagicMock()
                mock_module = MagicMock()
                mock_module.OTLPSpanExporter = mock_exporter_cls

                with (
                    tempfile.TemporaryDirectory() as tmp_dir,
                    patch.dict(
                        sys.modules,
                        {
                            f"opentelemetry.exporter.otlp.{protocol}.http.trace_exporter": mock_module,
                            "opentelemetry.exporter.otlp.proto.http": MagicMock(),
                            "opentelemetry.exporter.otlp.common.http": MagicMock(),
                        },
                    ),
                ):
                    paths = {}
                    for name in ("ca", "client", "client_key"):
                        paths[name] = os.path.join(tmp_dir, f"{name}.pem")
                        with open(paths[name], "wb") as file:
                            file.write(b"data")

                    config = self._make_batch_config(
                        SpanExporterConfig(
                            otlp_http=OtlpHttpExporterConfig(
                                encoding=encoding,
                                tls=HttpTlsConfig(
                                    ca_file=paths["ca"],
                                    key_file=paths["client_key"],
                                    cert_file=paths["client"],
                                ),
                            )
                        )
                    )
                    create_tracer_provider(config)

                _, kwargs = mock_exporter_cls.call_args
                self.assertEqual(kwargs["certificate_file"], paths["ca"])
                self.assertEqual(kwargs["client_key_file"], paths["client_key"])
                self.assertEqual(kwargs["client_certificate_file"], paths["client"])

    def test_otlp_http_tls_missing_file_raises(self):
        mock_module = MagicMock()
        with (
            tempfile.TemporaryDirectory() as tmp_dir,
            patch.dict(
                sys.modules,
                {
                    "opentelemetry.exporter.otlp.proto.http.trace_exporter": mock_module,
                    "opentelemetry.exporter.otlp.proto.http": MagicMock(),
                },
            ),
            self.assertRaises(ConfigurationError) as ctx,
        ):
            config = self._make_batch_config(
                SpanExporterConfig(
                    otlp_http=OtlpHttpExporterConfig(tls=HttpTlsConfig(ca_file=os.path.join(tmp_dir, "missing.pem")))
                )
            )
            create_tracer_provider(config)
        self.assertIn("tls.ca_file", str(ctx.exception))
        mock_module.OTLPSpanExporter.assert_not_called()

    def test_otlp_http_tls_key_without_cert_raises(self):
        mock_module = MagicMock()

        with (
            patch.dict(
                sys.modules,
                {
                    "opentelemetry.exporter.otlp.proto.http.trace_exporter": mock_module,
                    "opentelemetry.exporter.otlp.proto.http": MagicMock(),
                },
            ),
            self.assertRaises(ConfigurationError),
        ):
            config = self._make_batch_config(
                SpanExporterConfig(otlp_http=OtlpHttpExporterConfig(tls=HttpTlsConfig(key_file="/certs/client.key")))
            )
            create_tracer_provider(config)
        mock_module.OTLPSpanExporter.assert_not_called()

    def test_otlp_grpc_tls_insecure(self):
        mock_exporter_cls = MagicMock()
        mock_grpc = MagicMock()
        mock_module = MagicMock()
        mock_module.OTLPSpanExporter = mock_exporter_cls

        with patch.dict(
            sys.modules,
            {
                "opentelemetry.exporter.otlp.proto.grpc.exporter": mock_grpc,
                "opentelemetry.exporter.otlp.proto.grpc.trace_exporter": mock_module,
            },
        ):
            config = self._make_batch_config(
                SpanExporterConfig(otlp_grpc=OtlpGrpcExporterConfig(tls=GrpcTlsConfig(insecure=True)))
            )
            create_tracer_provider(config)

        _, kwargs = mock_exporter_cls.call_args
        self.assertTrue(kwargs["insecure"])
        self.assertIsNone(kwargs["credentials"])
        mock_grpc.ssl_channel_credentials.assert_not_called()

    def test_otlp_grpc_http_endpoint_overrides_tls_insecure(self):
        mock_exporter_cls = MagicMock()
        mock_module = MagicMock()
        mock_module.OTLPSpanExporter = mock_exporter_cls

        with patch.dict(
            sys.modules,
            {
                "opentelemetry.exporter.otlp.proto.grpc.exporter": MagicMock(),
                "opentelemetry.exporter.otlp.proto.grpc.trace_exporter": mock_module,
            },
        ):
            config = self._make_batch_config(
                SpanExporterConfig(
                    otlp_grpc=OtlpGrpcExporterConfig(
                        endpoint="http://collector:4317", tls=GrpcTlsConfig(insecure=False)
                    )
                )
            )
            create_tracer_provider(config)

        _, kwargs = mock_exporter_cls.call_args
        self.assertTrue(kwargs["insecure"])

    def test_otlp_grpc_tls_files_build_credentials(self):
        mock_exporter_cls = MagicMock()
        mock_grpc = MagicMock()
        mock_module = MagicMock()
        mock_module.OTLPSpanExporter = mock_exporter_cls

        with (
            tempfile.TemporaryDirectory() as tmp_dir,
            patch.dict(
                sys.modules,
                {
                    "opentelemetry.exporter.otlp.proto.grpc.exporter": mock_grpc,
                    "opentelemetry.exporter.otlp.proto.grpc.trace_exporter": mock_module,
                },
            ),
        ):
            ca_file = os.path.join(tmp_dir, "ca.pem")
            with open(ca_file, "wb") as file:
                file.write(b"ca-bytes")
            config = self._make_batch_config(
                SpanExporterConfig(
                    otlp_grpc=OtlpGrpcExporterConfig(
                        endpoint="https://collector:4317", tls=GrpcTlsConfig(ca_file=ca_file)
                    )
                )
            )
            create_tracer_provider(config)

        mock_grpc.ssl_channel_credentials.assert_called_once_with(
            root_certificates=b"ca-bytes",
            private_key=None,
            certificate_chain=None,
        )
        _, kwargs = mock_exporter_cls.call_args
        self.assertIs(kwargs["credentials"], mock_grpc.ssl_channel_credentials.return_value)
        self.assertFalse(kwargs["insecure"])

    def test_otlp_grpc_does_not_import_grpc(self):
        # An OTLP gRPC exporter implementation that does not use grpcio must work.
        mock_exporter_cls = MagicMock()
        mock_exporter_module = MagicMock()
        mock_module = MagicMock()
        mock_module.OTLPSpanExporter = mock_exporter_cls

        with (
            tempfile.TemporaryDirectory() as tmp_dir,
            patch.dict(
                sys.modules,
                {
                    "grpc": None,
                    "opentelemetry.exporter.otlp.proto.grpc.exporter": mock_exporter_module,
                    "opentelemetry.exporter.otlp.proto.grpc.trace_exporter": mock_module,
                },
            ),
        ):
            ca_file = os.path.join(tmp_dir, "ca.pem")
            with open(ca_file, "wb") as file:
                file.write(b"ca-bytes")
            config = self._make_batch_config(
                SpanExporterConfig(
                    otlp_grpc=OtlpGrpcExporterConfig(
                        endpoint="https://collector:4317",
                        compression="gzip",
                        tls=GrpcTlsConfig(ca_file=ca_file),
                    )
                )
            )
            create_tracer_provider(config)

        _, kwargs = mock_exporter_cls.call_args
        self.assertIs(kwargs["compression"], mock_exporter_module.Compression.Gzip)
        self.assertIs(kwargs["credentials"], mock_exporter_module.ssl_channel_credentials.return_value)


class TestSpanExporterAndProcessorSchemaDefaults(unittest.TestCase):
    """Absent fields resolve to schema defaults."""

    _make_batch_config = staticmethod(TestCreateSpanExporterAndProcessor._make_batch_config)

    @patch.dict(
        os.environ,
        {
            "OTEL_BSP_SCHEDULE_DELAY": "1",
            "OTEL_BSP_EXPORT_TIMEOUT": "2",
            "OTEL_BSP_MAX_QUEUE_SIZE": "3",
            "OTEL_BSP_MAX_EXPORT_BATCH_SIZE": "3",
        },
    )
    def test_batch_processor_absent_fields_do_not_read_env_vars(self):
        provider = create_tracer_provider(self._make_batch_config(SpanExporterConfig(console={})))
        batch_processor = provider._active_span_processor._span_processors[0]._batch_processor
        self.assertEqual(batch_processor._schedule_delay_millis, 5000)
        self.assertEqual(batch_processor._export_timeout_millis, 30000)
        self.assertEqual(batch_processor._max_queue_size, 2048)
        self.assertEqual(batch_processor._max_export_batch_size, 512)
        provider.shutdown()

    def test_otlp_http_absent_fields_use_schema_defaults(self):
        mock_exporter_cls = MagicMock()
        mock_compression_cls = MagicMock()
        mock_module = MagicMock()
        mock_module.OTLPSpanExporter = mock_exporter_cls
        mock_http_module = MagicMock()
        mock_http_module.Compression = mock_compression_cls

        with patch.dict(
            sys.modules,
            {
                "opentelemetry.exporter.otlp.proto.http.trace_exporter": mock_module,
                "opentelemetry.exporter.otlp.proto.http": mock_http_module,
            },
        ):
            create_tracer_provider(self._make_batch_config(SpanExporterConfig(otlp_http=OtlpHttpExporterConfig())))

        mock_exporter_cls.assert_called_once_with(
            endpoint="http://localhost:4318/v1/traces",
            certificate_file=None,
            client_key_file=None,
            client_certificate_file=None,
            headers=None,
            timeout=10.0,
            compression=mock_compression_cls.NoCompression,
            max_request_size=None,
        )

    def test_otlp_grpc_absent_fields_use_schema_defaults(self):
        mock_exporter_cls = MagicMock()
        mock_grpc_module = MagicMock()
        mock_module = MagicMock()
        mock_module.OTLPSpanExporter = mock_exporter_cls

        with patch.dict(
            sys.modules,
            {
                "opentelemetry.exporter.otlp.proto.grpc.exporter": mock_grpc_module,
                "opentelemetry.exporter.otlp.proto.grpc.trace_exporter": mock_module,
            },
        ):
            create_tracer_provider(self._make_batch_config(SpanExporterConfig(otlp_grpc=OtlpGrpcExporterConfig())))

        mock_exporter_cls.assert_called_once_with(
            endpoint="http://localhost:4317",
            insecure=True,
            credentials=None,
            headers=None,
            timeout=10.0,
            compression=mock_grpc_module.Compression.NoCompression,
        )


class TestCreateSpanLimits(unittest.TestCase):
    # pylint: disable=no-self-use

    @staticmethod
    def _create_with_limits(limits_config):
        return create_tracer_provider(TracerProviderConfig(processors=[], limits=limits_config))

    def test_explicit_attribute_count_limit(self):
        provider = self._create_with_limits(SpanLimitsConfig(attribute_count_limit=10))
        self.assertEqual(provider._span_limits.max_span_attributes, 10)

    def test_explicit_event_count_limit(self):
        provider = self._create_with_limits(SpanLimitsConfig(event_count_limit=5))
        self.assertEqual(provider._span_limits.max_events, 5)

    def test_explicit_link_count_limit(self):
        provider = self._create_with_limits(SpanLimitsConfig(link_count_limit=2))
        self.assertEqual(provider._span_limits.max_links, 2)

    def test_explicit_attribute_value_length_limit(self):
        provider = self._create_with_limits(SpanLimitsConfig(attribute_value_length_limit=64))
        self.assertEqual(provider._span_limits.max_attribute_length, 64)

    def test_attribute_value_depth_limit_warns(self):
        for name, limits, global_limits in (
            ("per-signal", SpanLimitsConfig(attribute_value_depth_limit=3), None),
            ("global", None, AttributeLimits(attribute_value_depth_limit=3)),
        ):
            with (
                self.subTest(name),
                self.assertLogs("opentelemetry.configuration._common", level="WARNING") as logs,
            ):
                create_tracer_provider(
                    TracerProviderConfig(processors=[], limits=limits),
                    global_attribute_limits=global_limits,
                )
                self.assertIn("attribute_value_depth_limit is not yet supported", logs.output[0])

    def test_absent_limits_use_spec_defaults(self):
        provider = self._create_with_limits(SpanLimitsConfig())
        self.assertEqual(provider._span_limits.max_span_attributes, 128)
        self.assertEqual(provider._span_limits.max_events, 128)
        self.assertEqual(provider._span_limits.max_links, 128)

    def test_absent_limits_do_not_read_env_vars(self):
        with patch.dict(
            os.environ,
            {
                "OTEL_SPAN_ATTRIBUTE_COUNT_LIMIT": "1",
                "OTEL_SPAN_EVENT_COUNT_LIMIT": "2",
                "OTEL_ATTRIBUTE_VALUE_LENGTH_LIMIT": "3",
                "OTEL_SPAN_ATTRIBUTE_VALUE_LENGTH_LIMIT": "4",
            },
        ):
            provider = self._create_with_limits(SpanLimitsConfig())
        self.assertEqual(provider._span_limits.max_span_attributes, 128)
        self.assertEqual(provider._span_limits.max_events, 128)
        self.assertIsNone(provider._span_limits.max_attribute_length)
        self.assertIsNone(provider._span_limits.max_span_attribute_length)


class TestCreateIdGenerator(unittest.TestCase):
    """Tests for _create_id_generator and id_generator wiring in create_tracer_provider."""

    @staticmethod
    def _make_provider(id_generator_config):
        return create_tracer_provider(TracerProviderConfig(processors=[], id_generator=id_generator_config))

    def test_absent_id_generator_uses_sdk_default(self):
        """When id_generator is omitted, the SDK's default RandomIdGenerator is used."""
        provider = create_tracer_provider(TracerProviderConfig(processors=[]))
        self.assertIsInstance(provider.id_generator, RandomIdGenerator)

    def test_builtin_random_id_generator(self):
        """Built-in 'random' id_generator resolves to RandomIdGenerator."""
        provider = self._make_provider(IdGeneratorConfig(random={}))
        self.assertIsInstance(provider.id_generator, RandomIdGenerator)

    def test_plugin_id_generator_loaded_via_entry_point(self):
        """Unknown id_generator name is loaded from opentelemetry_id_generator entry point group."""
        mock_generator = MagicMock()
        mock_class = MagicMock(return_value=mock_generator)
        with patch(
            "opentelemetry.configuration._common.entry_points",
            return_value=[MagicMock(**{"load.return_value": mock_class})],
        ):
            # pylint: disable=unexpected-keyword-arg
            provider = self._make_provider(IdGeneratorConfig(my_custom_generator={}))
        self.assertIs(provider.id_generator, mock_generator)

    def test_unknown_id_generator_raises_configuration_error(self):
        """Unknown id_generator name with no matching entry point raises ConfigurationError."""
        with (
            patch(
                "opentelemetry.configuration._common.entry_points",
                return_value=[],
            ),
            self.assertRaises(ConfigurationError),
        ):
            # pylint: disable=unexpected-keyword-arg
            self._make_provider(IdGeneratorConfig(no_such_generator={}))

    def test_empty_id_generator_raises_configuration_error(self):
        """Empty IdGenerator config (no type specified) raises ConfigurationError."""
        with self.assertRaises(ConfigurationError):
            self._make_provider(IdGeneratorConfig())


# Configurator tests access the SDK TracerProvider private
# _apply_tracer_configurator to assert the wired config takes effect.
class TestTracerConfigurator(unittest.TestCase):
    @staticmethod
    def _enabled(provider, name):
        return provider._apply_tracer_configurator(InstrumentationScope(name)).is_enabled

    def test_no_configurator_leaves_tracers_enabled(self):
        provider = create_tracer_provider(TracerProviderConfig(processors=[]))
        self.assertTrue(self._enabled(provider, "any.scope"))

    def test_matching_glob_disables_tracer(self):
        config = TracerProviderConfig(
            processors=[],
            tracer_configurator_development=TracerConfiguratorConfig(
                default_config=TracerConfigConfig(enabled=True),
                tracers=[
                    TracerMatcherAndConfig(
                        name="noisy.*",
                        config=TracerConfigConfig(enabled=False),
                    )
                ],
            ),
        )
        provider = create_tracer_provider(config)
        self.assertFalse(self._enabled(provider, "noisy.http"))
        self.assertTrue(self._enabled(provider, "app.service"))

    def test_scope_patterns_treat_brackets_literally(self):
        for pattern in ("noisy.[bc]", "noisy.[bc]*"):
            with self.subTest(pattern=pattern):
                config = TracerProviderConfig(
                    processors=[],
                    tracer_configurator_development=TracerConfiguratorConfig(
                        default_config=TracerConfigConfig(enabled=True),
                        tracers=[
                            TracerMatcherAndConfig(
                                name=pattern,
                                config=TracerConfigConfig(enabled=False),
                            )
                        ],
                    ),
                )
                provider = create_tracer_provider(config)
                self.assertFalse(self._enabled(provider, "noisy.[bc]"))
                self.assertTrue(self._enabled(provider, "noisy.b"))
                self.assertTrue(self._enabled(provider, "noisy.btail"))
                self.assertTrue(self._enabled(provider, "Noisy.[bc]"))
                self.assertEqual(self._enabled(provider, "noisy.[bc]tail"), pattern == "noisy.[bc]")

    def test_default_config_applies_to_unmatched_scopes(self):
        config = TracerProviderConfig(
            processors=[],
            tracer_configurator_development=TracerConfiguratorConfig(
                default_config=TracerConfigConfig(enabled=False),
                tracers=[
                    TracerMatcherAndConfig(
                        name="keep.*",
                        config=TracerConfigConfig(enabled=True),
                    )
                ],
            ),
        )
        provider = create_tracer_provider(config)
        self.assertTrue(self._enabled(provider, "keep.me"))
        self.assertFalse(self._enabled(provider, "other"))

    def test_first_matching_rule_wins(self):
        config = TracerProviderConfig(
            processors=[],
            tracer_configurator_development=TracerConfiguratorConfig(
                tracers=[
                    TracerMatcherAndConfig(
                        name="a.*",
                        config=TracerConfigConfig(enabled=False),
                    ),
                    TracerMatcherAndConfig(
                        name="a.b",
                        config=TracerConfigConfig(enabled=True),
                    ),
                ],
            ),
        )
        provider = create_tracer_provider(config)
        self.assertFalse(self._enabled(provider, "a.b"))

    def test_absent_enabled_defaults_to_enabled(self):
        config = TracerProviderConfig(
            processors=[],
            tracer_configurator_development=TracerConfiguratorConfig(
                default_config=TracerConfigConfig(),
            ),
        )
        provider = create_tracer_provider(config)
        self.assertTrue(self._enabled(provider, "any.scope"))


class TestGlobalAttributeLimitsFallback(unittest.TestCase):
    # pylint: disable=no-self-use

    def test_global_attribute_count_limit_used_when_no_per_signal_limits(self):
        global_limits = AttributeLimits(attribute_count_limit=42)
        provider = create_tracer_provider(
            TracerProviderConfig(processors=[]),
            global_attribute_limits=global_limits,
        )
        self.assertEqual(provider._span_limits.max_span_attributes, 42)

    def test_global_attribute_value_length_limit_used_when_no_per_signal_limits(
        self,
    ):
        global_limits = AttributeLimits(attribute_value_length_limit=64)
        provider = create_tracer_provider(
            TracerProviderConfig(processors=[]),
            global_attribute_limits=global_limits,
        )
        self.assertEqual(provider._span_limits.max_attribute_length, 64)

    def test_per_signal_limits_take_precedence_over_global(self):
        global_limits = AttributeLimits(
            attribute_count_limit=99,
            attribute_value_length_limit=99,
        )
        provider = create_tracer_provider(
            TracerProviderConfig(
                processors=[],
                limits=SpanLimitsConfig(
                    attribute_count_limit=7,
                    attribute_value_length_limit=16,
                ),
            ),
            global_attribute_limits=global_limits,
        )
        self.assertEqual(provider._span_limits.max_span_attributes, 7)
        self.assertEqual(provider._span_limits.max_attribute_length, 16)

    def test_global_limits_absent_uses_sdk_defaults(self):
        provider = create_tracer_provider(
            TracerProviderConfig(processors=[]),
        )
        self.assertEqual(provider._span_limits.max_span_attributes, 128)
        self.assertIsNone(provider._span_limits.max_attribute_length)

    def test_global_limits_absent_does_not_read_env_vars(self):
        with patch.dict(
            os.environ,
            {
                "OTEL_ATTRIBUTE_COUNT_LIMIT": "1",
                "OTEL_ATTRIBUTE_VALUE_LENGTH_LIMIT": "2",
                "OTEL_SPAN_ATTRIBUTE_VALUE_LENGTH_LIMIT": "3",
            },
        ):
            provider = create_tracer_provider(
                TracerProviderConfig(processors=[]),
            )
        self.assertEqual(provider._span_limits.max_attributes, 128)
        self.assertEqual(provider._span_limits.max_span_attributes, 128)
        self.assertIsNone(provider._span_limits.max_attribute_length)
        self.assertIsNone(provider._span_limits.max_span_attribute_length)

    @patch.dict(os.environ, {"OTEL_ATTRIBUTE_COUNT_LIMIT": "not-a-number"})
    def test_global_limits_absent_ignores_invalid_env_var(self):
        provider = create_tracer_provider(TracerProviderConfig(processors=[]))
        self.assertEqual(provider._span_limits.max_attributes, 128)


class TestCreateSpanProcessorPlugin(unittest.TestCase):
    @staticmethod
    def _patch_entry_points(plugin_class):
        return patch(
            "opentelemetry.configuration._common.entry_points",
            return_value=[MagicMock(**{"load.return_value": plugin_class})],
        )

    def test_plugin_processor_loaded_via_entry_point(self):
        for plugin_config, expected_kwargs in (({"x": 1}, {"x": 1}), (None, {}), ({}, {})):
            with self.subTest(plugin_config=plugin_config):
                mock_processor = MagicMock(spec=SpanProcessor)
                mock_class = MagicMock(return_value=mock_processor)
                with self._patch_entry_points(mock_class) as mock_entry_points:
                    provider = create_tracer_provider(
                        TracerProviderConfig(
                            # pylint: disable=unexpected-keyword-arg
                            processors=[SpanProcessorConfig(my_processor=plugin_config)]
                        )
                    )
                mock_entry_points.assert_called_once_with(group="opentelemetry_traces_processor", name="my_processor")
                mock_class.assert_called_once_with(**expected_kwargs)
                self.assertEqual(
                    provider._active_span_processor._span_processors,
                    (mock_processor,),
                )

    def test_plugin_processor_from_parsed_dict(self):
        mock_processor = MagicMock(spec=SpanProcessor)
        constructors = MagicMock()
        constructors.provider.side_effect = TracerProvider
        constructors.processor.return_value = mock_processor
        config = _dict_to_dataclass(
            {"processors": [{"my_processor": {"x": 1}}]},
            TracerProviderConfig,
        )
        with (
            patch("opentelemetry.configuration._tracer_provider.TracerProvider", constructors.provider),
            self._patch_entry_points(constructors.processor),
        ):
            provider = create_tracer_provider(config)
        self.addCleanup(provider.shutdown)
        self.assertEqual([name for name, _, _ in constructors.mock_calls], ["provider", "processor"])
        constructors.processor.assert_called_once_with(x=1)
        self.assertEqual(provider._active_span_processor._span_processors, (mock_processor,))

    def test_duplicate_plugin_processor_entry_points_raise(self):
        factory = MagicMock(return_value=MagicMock(spec=SpanProcessor))
        entries = [
            MagicMock(value=f"{module}:Processor", dist=None, **{"load.return_value": factory})
            for module in ("plugin_a", "plugin_b")
        ]
        config = _dict_to_dataclass({"my_processor": {}}, SpanProcessorConfig)
        with (
            patch("opentelemetry.configuration._common.entry_points", return_value=entries),
            self.assertRaisesRegex(
                ConfigurationError,
                "Multiple entry points.*my_processor.*opentelemetry_traces_processor.*plugin_a.*plugin_b",
            ),
        ):
            _create_span_processor(config)
        for entry in entries:
            entry.load.assert_not_called()

    def test_plugin_processor_order_preserved_with_builtin(self):
        mock_processor = MagicMock(spec=SpanProcessor)
        with self._patch_entry_points(MagicMock(return_value=mock_processor)):
            provider = create_tracer_provider(
                TracerProviderConfig(
                    processors=[
                        SpanProcessorConfig(simple=SimpleSpanProcessorConfig(exporter=SpanExporterConfig(console={}))),
                        # pylint: disable=unexpected-keyword-arg
                        SpanProcessorConfig(my_processor={}),
                    ]
                )
            )
        procs = provider._active_span_processor._span_processors
        self.assertEqual(len(procs), 2)
        self.assertIsInstance(procs[0], SimpleSpanProcessor)
        self.assertIs(procs[1], mock_processor)

    def test_unknown_plugin_processor_shuts_down_previous_processor(self):
        processor = MagicMock(spec=SpanProcessor)
        entry = MagicMock(**{"load.return_value": MagicMock(return_value=processor)})
        config = _dict_to_dataclass(
            {"processors": [{"my_processor": {}}, {"no_such_processor": {}}]}, TracerProviderConfig
        )
        with (
            patch("opentelemetry.configuration._common.entry_points", side_effect=[[entry], []]),
            self.assertRaisesRegex(ConfigurationError, "no_such_processor"),
        ):
            create_tracer_provider(config)
        processor.shutdown.assert_called_once_with()

    def test_plugin_returning_non_processor_raises_configuration_error(self):
        with self._patch_entry_points(MagicMock(return_value=ConsoleSpanExporter())):
            with self.assertRaises(ConfigurationError) as ctx:
                create_tracer_provider(
                    TracerProviderConfig(
                        # pylint: disable=unexpected-keyword-arg
                        processors=[SpanProcessorConfig(my_processor={})]
                    )
                )
        self.assertIn("my_processor", str(ctx.exception))
        self.assertIn("ConsoleSpanExporter", str(ctx.exception))

    def test_plugin_processor_init_error_propagates(self):
        error = RuntimeError("boom")
        with self._patch_entry_points(MagicMock(side_effect=error)):
            with self.assertRaises(RuntimeError) as ctx:
                create_tracer_provider(
                    TracerProviderConfig(
                        # pylint: disable=unexpected-keyword-arg
                        processors=[SpanProcessorConfig(my_processor={})]
                    )
                )
        self.assertIs(ctx.exception, error)
