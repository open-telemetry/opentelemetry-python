# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

# pylint: disable=protected-access

from time import sleep
from unittest import TestCase
from unittest.mock import Mock, patch

from opentelemetry.metrics import NoOpMeterProvider, Observation
from opentelemetry.sdk.environment_variables import (
    OTEL_PYTHON_SDK_INTERNAL_METRICS_ENABLED,
)
from opentelemetry.sdk.metrics import Counter, MeterProvider
from opentelemetry.sdk.metrics._internal.export._metric_reader_metrics import (
    MetricReaderMetrics,
    NoOpMetricReaderMetrics,
    _component_counter,
)
from opentelemetry.sdk.metrics._internal.point import (
    MetricsData,
    ResourceMetrics,
    ScopeMetrics,
)
from opentelemetry.sdk.metrics.export import (
    AggregationTemporality,
    InMemoryMetricReader,
    Metric,
    NumberDataPoint,
    Sum,
)
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.util.instrumentation import InstrumentationScope


class TestInMemoryMetricReader(TestCase):
    def test_no_metrics(self):
        mock_collect_callback = Mock(return_value=MetricsData(resource_metrics=[]))
        reader = InMemoryMetricReader()
        reader._set_collect_callback(mock_collect_callback)
        self.assertEqual(reader.get_metrics_data(), MetricsData(resource_metrics=[]))
        mock_collect_callback.assert_called_once()

    def test_converts_metrics_to_list(self):
        metric = Metric(
            name="foo",
            description="",
            unit="",
            data=Sum(
                data_points=[
                    NumberDataPoint(
                        attributes={"myattr": "baz"},
                        start_time_unix_nano=1647626444152947792,
                        time_unix_nano=1647626444153163239,
                        value=72.3309814450449,
                    )
                ],
                aggregation_temporality=AggregationTemporality.CUMULATIVE,
                is_monotonic=True,
            ),
        )
        metric_data = MetricsData(
            resource_metrics=[
                ResourceMetrics(
                    scope_metrics=[
                        ScopeMetrics(
                            metrics=[metric],
                            scope=InstrumentationScope(name="test"),
                            schema_url="",
                        )
                    ],
                    resource=Resource.create(),
                    schema_url="",
                )
            ]
        )
        mock_collect_callback = Mock(return_value=metric_data)
        reader = InMemoryMetricReader()
        reader._set_collect_callback(mock_collect_callback)

        returned_metrics = reader.get_metrics_data()
        mock_collect_callback.assert_called_once()
        self.assertIsNotNone(returned_metrics)
        self.assertIs(
            returned_metrics.resource_metrics[0].scope_metrics[0].metrics[0],
            metric,
        )

    def test_shutdown(self):
        # shutdown should always be successful
        self.assertIsNone(InMemoryMetricReader().shutdown())

    def test_integration(self):
        reader = InMemoryMetricReader()
        meter = MeterProvider(metric_readers=[reader]).get_meter("test_meter")
        counter1 = meter.create_counter("counter1")
        meter.create_observable_gauge(
            "observable_gauge1",
            callbacks=[lambda options: [Observation(value=12)]],
        )
        counter1.add(1, {"foo": "1"})
        counter1.add(1, {"foo": "2"})

        metrics = reader.get_metrics_data()
        # should be 3 number data points, one from the observable gauge and one
        # for each labelset from the counter
        self.assertEqual(len(metrics.resource_metrics[0].scope_metrics), 1)
        self.assertEqual(len(metrics.resource_metrics[0].scope_metrics[0].metrics), 2)
        self.assertEqual(
            len(list(metrics.resource_metrics[0].scope_metrics[0].metrics[0].data.data_points)),
            2,
        )
        self.assertEqual(
            len(list(metrics.resource_metrics[0].scope_metrics[0].metrics[1].data.data_points)),
            1,
        )

    def test_collect_preserves_scope_schema_urls(self):
        reader = InMemoryMetricReader()
        provider = MeterProvider(metric_readers=[reader])
        self.addCleanup(provider.shutdown)
        schema_url = "https://example.com/schemas/1.0.0"

        meter_with_schema = provider.get_meter("with_schema", schema_url=schema_url)
        meter_without_schema = provider.get_meter("without_schema")
        meter_with_schema.create_counter("first").add(1)
        meter_without_schema.create_counter("second").add(1)
        meter_with_schema.create_counter("third").add(1)

        metrics = reader.get_metrics_data()

        self.assertIsNotNone(metrics)
        (resource_metrics,) = metrics.resource_metrics
        self.assertCountEqual(
            [
                (
                    scope_metrics.scope.name,
                    scope_metrics.schema_url,
                    tuple(metric.name for metric in scope_metrics.metrics),
                )
                for scope_metrics in resource_metrics.scope_metrics
            ],
            [
                ("with_schema", schema_url, ("first", "third")),
                ("without_schema", "", ("second",)),
            ],
        )

    def test_cumulative_multiple_collect(self):
        reader = InMemoryMetricReader(preferred_temporality={Counter: AggregationTemporality.CUMULATIVE})
        meter = MeterProvider(metric_readers=[reader]).get_meter("test_meter")
        counter = meter.create_counter("counter1")
        counter.add(1, attributes={"key": "value"})

        reader.collect()

        number_data_point_0 = list(
            reader._metrics_data.resource_metrics[0].scope_metrics[0].metrics[0].data.data_points
        )[0]

        # Windows tests fail without this sleep because both time_unix_nano
        # values are the same.
        sleep(0.1)
        reader.collect()

        number_data_point_1 = list(
            reader._metrics_data.resource_metrics[0].scope_metrics[0].metrics[0].data.data_points
        )[0]

        self.assertEqual(number_data_point_0.attributes, number_data_point_1.attributes)
        self.assertEqual(
            number_data_point_0.start_time_unix_nano,
            number_data_point_1.start_time_unix_nano,
        )
        self.assertEqual(
            number_data_point_0.start_time_unix_nano,
            number_data_point_1.start_time_unix_nano,
        )
        self.assertEqual(number_data_point_0.value, number_data_point_1.value)
        self.assertGreater(
            number_data_point_1.time_unix_nano,
            number_data_point_0.time_unix_nano,
        )

    def test_synchronous_gauge_cumulative_multiple_collect(self):
        reader = InMemoryMetricReader()
        meter = MeterProvider(metric_readers=[reader]).get_meter("test_meter")
        gauge = meter.create_gauge("gauge1")
        gauge.set(5, attributes={"key": "value"})

        first_metrics_data = reader.get_metrics_data()
        second_metrics_data = reader.get_metrics_data()

        self.assertIsNotNone(second_metrics_data)

        first_gauge_data = first_metrics_data.resource_metrics[0].scope_metrics[0].metrics[0].data
        second_gauge_data = second_metrics_data.resource_metrics[0].scope_metrics[0].metrics[0].data

        self.assertEqual(
            [(point.attributes, point.value) for point in first_gauge_data.data_points],
            [({"key": "value"}, 5)],
        )
        self.assertEqual(
            [(point.attributes, point.value) for point in second_gauge_data.data_points],
            [({"key": "value"}, 5)],
        )

    @patch.dict("os.environ", {OTEL_PYTHON_SDK_INTERNAL_METRICS_ENABLED: "true"})
    def test_add_metric_reader_wires_meter_provider(self):
        initial_count = _component_counter["InMemoryMetricReader"]
        reader = InMemoryMetricReader()
        meter_provider = MeterProvider()
        self.addCleanup(meter_provider.shutdown)
        self.addCleanup(reader.shutdown)

        # Before registration, reader metrics is a no-op and component ID is allocated once
        self.assertIsInstance(reader._metrics, NoOpMetricReaderMetrics)
        self.assertEqual(reader._otel_component_id, initial_count)
        self.assertEqual(_component_counter["InMemoryMetricReader"], initial_count + 1)

        meter_provider.add_metric_reader(reader)

        # After registration via add_metric_reader, reader metrics is wired and component ID is reused
        self.assertIsInstance(reader._metrics, MetricReaderMetrics)
        self.assertEqual(reader._otel_component_id, initial_count)
        self.assertEqual(_component_counter["InMemoryMetricReader"], initial_count + 1)
        self.assertEqual(
            reader._metrics._standard_attrs["otel.component.name"],
            f"InMemoryMetricReader/{initial_count}",
        )

        # First collection records duration
        reader.collect()
        # Second collection captures the recorded duration metric
        metrics_data = reader.get_metrics_data()
        self.assertIsNotNone(metrics_data)
        found_duration_metric = False
        for rm in metrics_data.resource_metrics:
            for sm in rm.scope_metrics:
                for metric in sm.metrics:
                    if metric.name == "otel.sdk.metric_reader.collection.duration":
                        found_duration_metric = True
                        data_point = metric.data.data_points[0]
                        self.assertEqual(
                            data_point.attributes["otel.component.name"],
                            f"InMemoryMetricReader/{initial_count}",
                        )
                        self.assertEqual(
                            data_point.attributes["otel.component.type"],
                            "InMemoryMetricReader",
                        )
        self.assertTrue(found_duration_metric)

    @patch.dict("os.environ", {OTEL_PYTHON_SDK_INTERNAL_METRICS_ENABLED: "true"})
    def test_component_id_preserved_when_rebound_to_noop_meter_provider(self):
        initial_count = _component_counter["InMemoryMetricReader"]
        reader = InMemoryMetricReader()
        meter_provider = MeterProvider(metric_readers=[reader])
        self.addCleanup(meter_provider.shutdown)
        self.addCleanup(reader.shutdown)

        self.assertIsInstance(reader._metrics, MetricReaderMetrics)
        self.assertEqual(reader._otel_component_id, initial_count)
        self.assertEqual(_component_counter["InMemoryMetricReader"], initial_count + 1)

        # Re-binding to NoOpMeterProvider must keep the allocated component ID intact
        reader._set_meter_provider(NoOpMeterProvider())
        self.assertIsInstance(reader._metrics, NoOpMetricReaderMetrics)
        self.assertEqual(reader._otel_component_id, initial_count)

        # Re-binding to a real MeterProvider must reuse the preserved component ID
        reader._set_meter_provider(meter_provider)
        self.assertIsInstance(reader._metrics, MetricReaderMetrics)
        self.assertEqual(reader._otel_component_id, initial_count)
        self.assertEqual(
            reader._metrics._standard_attrs["otel.component.name"],
            f"InMemoryMetricReader/{initial_count}",
        )
        self.assertEqual(_component_counter["InMemoryMetricReader"], initial_count + 1)

    @patch.dict("os.environ", {"OTEL_PYTHON_SDK_INTERNAL_METRICS_ENABLED": "true"})
    def test_metric_reader_metrics(self):
        reader = InMemoryMetricReader()
        meter_provider = Mock()
        meter = Mock()
        meter_provider.get_meter.return_value = meter
        reader._set_meter_provider(meter_provider)
        self.assertIsNotNone(reader._metrics)
        meter_provider.get_meter.assert_called_once_with("opentelemetry-sdk")
        meter.create_histogram.assert_called_once_with(
            name="otel.sdk.metric_reader.collection.duration",
            description="The duration of the collect operation of the metric reader.",
            unit="s",
            explicit_bucket_boundaries_advisory=[],
        )


class TestInMemoryMetricReaderCardinalityLimits(TestCase):
    def test_default_limit(self):
        reader = InMemoryMetricReader()
        self.assertEqual(set(reader._instrument_class_cardinality_limit.values()), {2000})
        self.assertEqual(len(reader._instrument_class_cardinality_limit), 7)

    def test_override_limit_per_instrument_class(self):
        reader = InMemoryMetricReader(cardinality_limits={Counter: 5})
        limits = reader._instrument_class_cardinality_limit
        self.assertEqual(sorted(limits.values()), [5] + [2000] * 6)

    def test_invalid_limit(self):
        for limit in (0, -1, 1.5, "5", True):
            with self.subTest(limit=limit):
                with self.assertRaises(ValueError):
                    InMemoryMetricReader(cardinality_limits={Counter: limit})

    def test_invalid_instrument_class(self):
        with self.assertRaises(ValueError):
            InMemoryMetricReader(cardinality_limits={int: 5})
