# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

import json
from dataclasses import dataclass
from unittest import TestCase
from unittest.mock import patch

from opentelemetry.sdk.metrics import Exemplar
from opentelemetry.sdk.metrics._internal import point as point_module
from opentelemetry.sdk.metrics.export import (
    AggregationTemporality,
    Buckets,
    ExponentialHistogram,
    ExponentialHistogramDataPoint,
    Gauge,
    Histogram,
    HistogramDataPoint,
    Metric,
    MetricsData,
    NumberDataPoint,
    ResourceMetrics,
    ScopeMetrics,
    Sum,
)
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.util.instrumentation import InstrumentationScope


class TestToJson(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.attributes_0 = {
            "a": "b",
            "b": True,
            "c": 1,
            "d": 1.1,
            "e": ["a", "b"],
            "f": [True, False],
            "g": [1, 2],
            "h": [1.1, 2.2],
            "i": b"123",
        }
        cls.attributes_0_str = '{"a": "b", "b": true, "c": 1, "d": 1.1, "e": ["a", "b"], "f": [true, false], "g": [1, 2], "h": [1.1, 2.2], "i": "MTIz"}'

        cls.attributes_1 = {
            "i": "a",
            "j": False,
            "k": 2,
            "l": 2.2,
            "m": ["b", "a"],
            "n": [False, True],
            "o": [2, 1],
            "p": [2.2, 1.1],
        }
        cls.attributes_1_str = '{"i": "a", "j": false, "k": 2, "l": 2.2, "m": ["b", "a"], "n": [false, true], "o": [2, 1], "p": [2.2, 1.1]}'

        cls.number_data_point_0 = NumberDataPoint(
            attributes=cls.attributes_0,
            start_time_unix_nano=1,
            time_unix_nano=2,
            value=3.3,
        )
        cls.number_data_point_0_str = f'{{"attributes": {cls.attributes_0_str}, "start_time_unix_nano": 1, "time_unix_nano": 2, "value": 3.3, "exemplars": []}}'

        cls.number_data_point_1 = NumberDataPoint(
            attributes=cls.attributes_1,
            start_time_unix_nano=2,
            time_unix_nano=3,
            value=4.4,
        )
        cls.number_data_point_1_str = f'{{"attributes": {cls.attributes_1_str}, "start_time_unix_nano": 2, "time_unix_nano": 3, "value": 4.4, "exemplars": []}}'

        cls.histogram_data_point_0 = HistogramDataPoint(
            attributes=cls.attributes_0,
            start_time_unix_nano=1,
            time_unix_nano=2,
            count=3,
            sum=3.3,
            bucket_counts=[1, 1, 1],
            explicit_bounds=[0.1, 1.2, 2.3, 3.4],
            min=0.2,
            max=3.3,
        )
        cls.histogram_data_point_0_str = f'{{"attributes": {cls.attributes_0_str}, "start_time_unix_nano": 1, "time_unix_nano": 2, "count": 3, "sum": 3.3, "bucket_counts": [1, 1, 1], "explicit_bounds": [0.1, 1.2, 2.3, 3.4], "min": 0.2, "max": 3.3, "exemplars": []}}'

        cls.histogram_data_point_1 = HistogramDataPoint(
            attributes=cls.attributes_1,
            start_time_unix_nano=2,
            time_unix_nano=3,
            count=4,
            sum=4.4,
            bucket_counts=[2, 1, 1],
            explicit_bounds=[1.2, 2.3, 3.4, 4.5],
            min=0.3,
            max=4.4,
        )
        cls.histogram_data_point_1_str = f'{{"attributes": {cls.attributes_1_str}, "start_time_unix_nano": 2, "time_unix_nano": 3, "count": 4, "sum": 4.4, "bucket_counts": [2, 1, 1], "explicit_bounds": [1.2, 2.3, 3.4, 4.5], "min": 0.3, "max": 4.4, "exemplars": []}}'

        cls.exp_histogram_data_point_0 = ExponentialHistogramDataPoint(
            attributes=cls.attributes_0,
            start_time_unix_nano=1,
            time_unix_nano=2,
            count=1,
            sum=10,
            scale=1,
            zero_count=0,
            positive=Buckets(offset=0, bucket_counts=[1]),
            negative=Buckets(offset=0, bucket_counts=[0]),
            flags=0,
            min=10,
            max=10,
        )
        cls.exp_histogram_data_point_0_str = f'{{"attributes": {cls.attributes_0_str}, "start_time_unix_nano": 1, "time_unix_nano": 2, "count": 1, "sum": 10, "scale": 1, "zero_count": 0, "positive": {{"offset": 0, "bucket_counts": [1]}}, "negative": {{"offset": 0, "bucket_counts": [0]}}, "flags": 0, "min": 10, "max": 10, "exemplars": []}}'

        cls.sum_0 = Sum(
            data_points=[cls.number_data_point_0, cls.number_data_point_1],
            aggregation_temporality=AggregationTemporality.DELTA,
            is_monotonic=False,
        )
        cls.sum_0_str = f'{{"data_points": [{cls.number_data_point_0_str}, {cls.number_data_point_1_str}], "aggregation_temporality": 1, "is_monotonic": false}}'

        cls.gauge_0 = Gauge(
            data_points=[cls.number_data_point_0, cls.number_data_point_1],
        )
        cls.gauge_0_str = f'{{"data_points": [{cls.number_data_point_0_str}, {cls.number_data_point_1_str}]}}'

        cls.histogram_0 = Histogram(
            data_points=[
                cls.histogram_data_point_0,
                cls.histogram_data_point_1,
            ],
            aggregation_temporality=AggregationTemporality.DELTA,
        )
        cls.histogram_0_str = f'{{"data_points": [{cls.histogram_data_point_0_str}, {cls.histogram_data_point_1_str}], "aggregation_temporality": 1}}'

        cls.exp_histogram_0 = ExponentialHistogram(
            data_points=[
                cls.exp_histogram_data_point_0,
            ],
            aggregation_temporality=AggregationTemporality.CUMULATIVE,
        )
        cls.exp_histogram_0_str = (
            f'{{"data_points": [{cls.exp_histogram_data_point_0_str}], "aggregation_temporality": 2}}'
        )

        cls.metric_0 = Metric(
            name="metric_0",
            description="description_0",
            unit="unit_0",
            data=cls.sum_0,
        )
        cls.metric_0_str = (
            f'{{"name": "metric_0", "description": "description_0", "unit": "unit_0", "data": {cls.sum_0_str}}}'
        )

        cls.metric_1 = Metric(name="metric_1", description=None, unit="unit_1", data=cls.gauge_0)
        cls.metric_1_str = f'{{"name": "metric_1", "description": "", "unit": "unit_1", "data": {cls.gauge_0_str}}}'

        cls.metric_2 = Metric(
            name="metric_2",
            description="description_2",
            unit=None,
            data=cls.histogram_0,
        )
        cls.metric_2_str = (
            f'{{"name": "metric_2", "description": "description_2", "unit": "", "data": {cls.histogram_0_str}}}'
        )

        cls.scope_metrics_0 = ScopeMetrics(
            scope=InstrumentationScope(
                name="name_0",
                version="version_0",
                schema_url="schema_url_0",
            ),
            metrics=[cls.metric_0, cls.metric_1, cls.metric_2],
            schema_url="schema_url_0",
        )
        cls.scope_metrics_0_str = f'{{"scope": {{"name": "name_0", "version": "version_0", "schema_url": "schema_url_0", "attributes": null}}, "metrics": [{cls.metric_0_str}, {cls.metric_1_str}, {cls.metric_2_str}], "schema_url": "schema_url_0"}}'

        cls.scope_metrics_1 = ScopeMetrics(
            scope=InstrumentationScope(
                name="name_1",
                version="version_1",
                schema_url="schema_url_1",
                attributes=cls.attributes_0,
            ),
            metrics=[cls.metric_0, cls.metric_1, cls.metric_2],
            schema_url="schema_url_1",
        )
        cls.scope_metrics_1_str = f'{{"scope": {{"name": "name_1", "version": "version_1", "schema_url": "schema_url_1", "attributes": {cls.attributes_0_str}}}, "metrics": [{cls.metric_0_str}, {cls.metric_1_str}, {cls.metric_2_str}], "schema_url": "schema_url_1"}}'

        cls.resource_metrics_0 = ResourceMetrics(
            resource=Resource(attributes=cls.attributes_0, schema_url="schema_url_0"),
            scope_metrics=[cls.scope_metrics_0, cls.scope_metrics_1],
            schema_url="schema_url_0",
        )
        cls.resource_metrics_0_str = f'{{"resource": {{"attributes": {cls.attributes_0_str}, "schema_url": "schema_url_0"}}, "scope_metrics": [{cls.scope_metrics_0_str}, {cls.scope_metrics_1_str}], "schema_url": "schema_url_0"}}'

        cls.resource_metrics_1 = ResourceMetrics(
            resource=Resource(attributes=cls.attributes_1, schema_url="schema_url_1"),
            scope_metrics=[cls.scope_metrics_0, cls.scope_metrics_1],
            schema_url="schema_url_1",
        )
        cls.resource_metrics_1_str = f'{{"resource": {{"attributes": {cls.attributes_1_str}, "schema_url": "schema_url_1"}}, "scope_metrics": [{cls.scope_metrics_0_str}, {cls.scope_metrics_1_str}], "schema_url": "schema_url_1"}}'

        cls.metrics_data_0 = MetricsData(resource_metrics=[cls.resource_metrics_0, cls.resource_metrics_1])
        cls.metrics_data_0_str = f'{{"resource_metrics": [{cls.resource_metrics_0_str}, {cls.resource_metrics_1_str}]}}'

    def test_number_data_point(self):
        self.assertEqual(
            self.number_data_point_0.to_json(indent=None),
            self.number_data_point_0_str,
        )
        self.assertEqual(
            self.number_data_point_1.to_json(indent=None),
            self.number_data_point_1_str,
        )

    def test_histogram_data_point(self):
        self.assertEqual(
            self.histogram_data_point_0.to_json(indent=None),
            self.histogram_data_point_0_str,
        )
        self.assertEqual(
            self.histogram_data_point_1.to_json(indent=None),
            self.histogram_data_point_1_str,
        )

    def test_exp_histogram_data_point(self):
        self.assertEqual(
            self.exp_histogram_data_point_0.to_json(indent=None),
            self.exp_histogram_data_point_0_str,
        )

    def test_sum(self):
        self.assertEqual(self.sum_0.to_json(indent=None), self.sum_0_str)

    def test_gauge(self):
        self.assertEqual(self.gauge_0.to_json(indent=None), self.gauge_0_str)

    def test_histogram(self):
        self.assertEqual(self.histogram_0.to_json(indent=None), self.histogram_0_str)

    def test_exp_histogram(self):
        self.assertEqual(self.exp_histogram_0.to_json(indent=None), self.exp_histogram_0_str)

    def test_metric(self):
        self.assertEqual(self.metric_0.to_json(indent=None), self.metric_0_str)

        self.assertEqual(self.metric_1.to_json(indent=None), self.metric_1_str)

        self.assertEqual(self.metric_2.to_json(indent=None), self.metric_2_str)

    def test_scope_metrics(self):
        self.assertEqual(self.scope_metrics_0.to_json(indent=None), self.scope_metrics_0_str)
        self.assertEqual(self.scope_metrics_1.to_json(indent=None), self.scope_metrics_1_str)

    def test_resource_metrics(self):
        self.assertEqual(
            self.resource_metrics_0.to_json(indent=None),
            self.resource_metrics_0_str,
        )
        self.assertEqual(
            self.resource_metrics_1.to_json(indent=None),
            self.resource_metrics_1_str,
        )

    def test_metrics_data(self):
        self.assertEqual(self.metrics_data_0.to_json(indent=None), self.metrics_data_0_str)

    def test_metrics_data_to_json_avoids_intermediate_roundtrips(self):
        with (
            patch.object(point_module, "loads", wraps=point_module.loads) as mock_loads,
            patch.object(point_module, "asdict", wraps=point_module.asdict) as mock_asdict,
            patch.object(point_module, "dumps", wraps=point_module.dumps) as mock_dumps,
        ):
            compact = self.metrics_data_0.to_json(indent=None)
            self.assertEqual(mock_loads.call_count, 0)
            self.assertEqual(mock_asdict.call_count, 0)
            self.assertEqual(mock_dumps.call_count, 1)

            mock_dumps.reset_mock()
            indented = self.metrics_data_0.to_json(indent=4)
            self.assertEqual(mock_loads.call_count, 0)
            self.assertEqual(mock_asdict.call_count, 0)
            self.assertEqual(mock_dumps.call_count, 1)

        self.assertEqual(compact, self.metrics_data_0_str)
        self.assertEqual(
            indented,
            json.dumps(json.loads(self.metrics_data_0_str), indent=4),
        )

    def test_data_points_to_json_serializes_exemplars_and_bytes(self):
        exemplars = [
            Exemplar(
                filtered_attributes={"tag": "a", "raw": b"\x01\x02"},
                value=1.5,
                time_unix_nano=10,
                span_id=123,
                trace_id=456,
            ),
            Exemplar(
                filtered_attributes=None,
                value=2,
                time_unix_nano=20,
            ),
        ]
        number_point = NumberDataPoint(
            attributes={"k": b"abc"},
            start_time_unix_nano=1,
            time_unix_nano=2,
            value=3,
            exemplars=exemplars,
        )
        histogram_point = HistogramDataPoint(
            attributes={"k": b"abc"},
            start_time_unix_nano=1,
            time_unix_nano=2,
            count=1,
            sum=1.5,
            bucket_counts=(1, 0),
            explicit_bounds=(1.0,),
            min=None,
            max=None,
            exemplars=exemplars,
        )
        exp_histogram_point = ExponentialHistogramDataPoint(
            attributes={"k": b"abc"},
            start_time_unix_nano=1,
            time_unix_nano=2,
            count=1,
            sum=1.5,
            scale=2,
            zero_count=0,
            positive=Buckets(offset=1, bucket_counts=[1]),
            negative=Buckets(offset=0, bucket_counts=[]),
            flags=0,
            min=None,
            max=None,
            exemplars=exemplars,
        )
        metrics_data = MetricsData(
            resource_metrics=[
                ResourceMetrics(
                    resource=Resource({"raw_res": b"xyz"}),
                    scope_metrics=[
                        ScopeMetrics(
                            scope=InstrumentationScope("s", "1.0", attributes={"raw_scope": b"123"}),
                            metrics=[
                                Metric(
                                    "m_sum",
                                    None,
                                    None,
                                    Sum([number_point], AggregationTemporality.CUMULATIVE, True),
                                ),
                                Metric("m_hist", "d", "u", Histogram([histogram_point], AggregationTemporality.DELTA)),
                                Metric(
                                    "m_exp",
                                    "d",
                                    "u",
                                    ExponentialHistogram([exp_histogram_point], AggregationTemporality.CUMULATIVE),
                                ),
                            ],
                            schema_url="",
                        )
                    ],
                    schema_url="",
                )
            ]
        )

        with (
            patch.object(point_module, "loads", wraps=point_module.loads) as mock_loads,
            patch.object(point_module, "asdict", wraps=point_module.asdict) as mock_asdict,
        ):
            encoded = metrics_data.to_json(indent=None)
            self.assertEqual(mock_loads.call_count, 0)
            self.assertEqual(mock_asdict.call_count, 0)

        parsed = json.loads(encoded)
        resource_metrics = parsed["resource_metrics"][0]
        self.assertEqual(resource_metrics["resource"]["attributes"]["raw_res"], "eHl6")
        scope_metrics = resource_metrics["scope_metrics"][0]
        self.assertEqual(scope_metrics["scope"]["attributes"]["raw_scope"], "MTIz")
        sum_point = scope_metrics["metrics"][0]["data"]["data_points"][0]
        self.assertEqual(sum_point["attributes"]["k"], "YWJj")
        self.assertEqual(sum_point["exemplars"][0]["filtered_attributes"]["raw"], "AQI=")
        self.assertIsNone(sum_point["exemplars"][1]["filtered_attributes"])
        self.assertIsNone(scope_metrics["metrics"][1]["data"]["data_points"][0]["min"])
        self.assertEqual(
            scope_metrics["metrics"][2]["data"]["data_points"][0]["positive"],
            {"offset": 1, "bucket_counts": [1]},
        )

    def test_to_json_respects_custom_subclass_overrides(self):
        class CustomResource(Resource):
            def to_json(self, indent=4):
                return json.dumps({"custom_resource": True}, indent=indent)

        class CustomScope(InstrumentationScope):
            def to_json(self, indent=4):
                return json.dumps({"custom_scope": True}, indent=indent)

        class CustomPoint(NumberDataPoint):
            def to_json(self, indent=4):
                return json.dumps({"custom_point": self.value}, indent=indent)

        class CustomHistogramPoint(HistogramDataPoint):
            def to_json(self, indent=4):
                return json.dumps({"custom_hist": self.count}, indent=indent)

        class CustomExpHistogramPoint(ExponentialHistogramDataPoint):
            def to_json(self, indent=4):
                return json.dumps({"custom_exp": self.count}, indent=indent)

        class CustomGauge(Gauge):
            def to_json(self, indent=4):
                return json.dumps({"custom_gauge": len(self.data_points)}, indent=indent)

        class CustomMetric(Metric):
            def to_json(self, indent=4):
                return json.dumps({"custom_metric": self.name}, indent=indent)

        class CustomScopeMetrics(ScopeMetrics):
            def to_json(self, indent=4):
                return json.dumps({"custom_scope_metrics": self.schema_url}, indent=indent)

        class CustomResourceMetrics(ResourceMetrics):
            def to_json(self, indent=4):
                return json.dumps({"custom_resource_metrics": self.schema_url}, indent=indent)

        metrics_data = MetricsData(
            resource_metrics=[
                ResourceMetrics(
                    resource=CustomResource({}),
                    scope_metrics=[
                        ScopeMetrics(
                            scope=CustomScope("s"),
                            metrics=[
                                Metric("m", "d", "1", Gauge([CustomPoint({}, 0, 1, 99)])),
                                Metric(
                                    "h",
                                    "d",
                                    "1",
                                    Histogram(
                                        [CustomHistogramPoint({}, 0, 1, 5, 1.0, [1], [1.0], 1.0, 1.0)],
                                        AggregationTemporality.DELTA,
                                    ),
                                ),
                                Metric(
                                    "eh",
                                    "d",
                                    "1",
                                    ExponentialHistogram(
                                        [
                                            CustomExpHistogramPoint(
                                                {},
                                                0,
                                                1,
                                                3,
                                                1.0,
                                                0,
                                                0,
                                                Buckets(0, []),
                                                Buckets(0, []),
                                                0,
                                                None,
                                                None,
                                            )
                                        ],
                                        AggregationTemporality.CUMULATIVE,
                                    ),
                                ),
                                Metric("cg", "d", "1", CustomGauge([])),
                                CustomMetric("cm", "d", "1", Gauge([])),
                            ],
                            schema_url="",
                        ),
                        CustomScopeMetrics(InstrumentationScope("s2"), [], "custom_sm"),
                    ],
                    schema_url="",
                ),
                CustomResourceMetrics(Resource.get_empty(), [], "custom_rm"),
            ]
        )

        parsed = json.loads(metrics_data.to_json(indent=None))

        resource_metrics = parsed["resource_metrics"][0]
        scope_metrics = resource_metrics["scope_metrics"][0]
        self.assertEqual(resource_metrics["resource"], {"custom_resource": True})
        self.assertEqual(scope_metrics["scope"], {"custom_scope": True})
        self.assertEqual(scope_metrics["metrics"][0]["data"]["data_points"], [{"custom_point": 99}])
        self.assertEqual(scope_metrics["metrics"][1]["data"]["data_points"], [{"custom_hist": 5}])
        self.assertEqual(scope_metrics["metrics"][2]["data"]["data_points"], [{"custom_exp": 3}])
        self.assertEqual(scope_metrics["metrics"][3]["data"], {"custom_gauge": 0})
        self.assertEqual(scope_metrics["metrics"][4], {"custom_metric": "cm"})
        self.assertEqual(resource_metrics["scope_metrics"][1], {"custom_scope_metrics": "custom_sm"})
        self.assertEqual(parsed["resource_metrics"][1], {"custom_resource_metrics": "custom_rm"})

    def test_to_json_preserves_dataclass_subclass_extra_fields(self):
        @dataclass(frozen=True)
        class ExtraFieldPoint(NumberDataPoint):
            extra: int = 42

        @dataclass(frozen=True)
        class ExtraFieldExemplar(Exemplar):
            extra_exemplar: str = "e"

        @dataclass(frozen=True)
        class ExtraFieldBuckets(Buckets):
            extra_bucket: str = "b"

        extra_point = ExtraFieldPoint({"p": 1}, 0, 2, 7, extra=9)
        exp_with_extras = ExponentialHistogramDataPoint(
            attributes={},
            start_time_unix_nano=0,
            time_unix_nano=1,
            count=1,
            sum=1.0,
            scale=0,
            zero_count=0,
            positive=ExtraFieldBuckets(offset=0, bucket_counts=[1], extra_bucket="pos"),
            negative=Buckets(offset=0, bucket_counts=[]),
            flags=0,
            min=1.0,
            max=1.0,
            exemplars=[ExtraFieldExemplar(filtered_attributes=None, value=1, time_unix_nano=1, extra_exemplar="x")],
        )
        metrics_data = MetricsData(
            resource_metrics=[
                ResourceMetrics(
                    resource=Resource.get_empty(),
                    scope_metrics=[
                        ScopeMetrics(
                            scope=InstrumentationScope("s"),
                            metrics=[
                                Metric("m", "d", "1", Gauge([extra_point])),
                                Metric(
                                    "eh",
                                    "d",
                                    "1",
                                    ExponentialHistogram([exp_with_extras], AggregationTemporality.CUMULATIVE),
                                ),
                            ],
                            schema_url="",
                        )
                    ],
                    schema_url="",
                )
            ]
        )

        parsed = json.loads(metrics_data.to_json(indent=None))
        direct_extra = json.loads(extra_point.to_json(indent=None))

        scope_metrics = parsed["resource_metrics"][0]["scope_metrics"][0]
        self.assertEqual(parsed["resource_metrics"][0]["resource"]["attributes"], {})
        self.assertEqual(scope_metrics["metrics"][0]["data"]["data_points"][0]["extra"], 9)
        self.assertEqual(scope_metrics["metrics"][1]["data"]["data_points"][0]["positive"]["extra_bucket"], "pos")
        self.assertEqual(scope_metrics["metrics"][1]["data"]["data_points"][0]["exemplars"][0]["extra_exemplar"], "x")
        self.assertEqual(direct_extra["extra"], 9)
