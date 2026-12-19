# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

# pylint: disable=protected-access

from collections.abc import Iterable
from unittest import TestCase
from unittest.mock import patch

from opentelemetry.sdk.metrics import (
    Counter,
    Histogram,
    MeterProvider,
    ObservableGauge,
)
from opentelemetry.sdk.metrics import _Gauge as _SDKGauge
from opentelemetry.sdk.metrics._internal.exceptions import MetricsTimeoutError
from opentelemetry.sdk.metrics._internal.export import _metric_reader_metrics
from opentelemetry.sdk.metrics._internal.instrument import (
    _Counter,
    _Gauge,
    _Histogram,
    _ObservableCounter,
    _ObservableGauge,
    _ObservableUpDownCounter,
    _UpDownCounter,
)
from opentelemetry.sdk.metrics.export import (
    AggregationTemporality,
    InMemoryMetricReader,
    Metric,
    MetricReader,
)
from opentelemetry.sdk.metrics.view import (
    Aggregation,
    DefaultAggregation,
    LastValueAggregation,
)

_expected_keys = [
    _Counter,
    _UpDownCounter,
    _Gauge,
    _Histogram,
    _ObservableCounter,
    _ObservableUpDownCounter,
    _ObservableGauge,
]


class DummyMetricReader(MetricReader):
    def __init__(
        self,
        preferred_temporality: dict[type, AggregationTemporality] = None,
        preferred_aggregation: dict[type, Aggregation] = None,
    ) -> None:
        super().__init__(
            preferred_temporality=preferred_temporality,
            preferred_aggregation=preferred_aggregation,
        )

    def _receive_metrics(
        self,
        metrics_data: Iterable[Metric],
        timeout_millis: float = 10_000,
        **kwargs,
    ) -> None:
        pass

    def shutdown(self, timeout_millis: float = 30_000, **kwargs) -> None:
        return True


class TestMetricReader(TestCase):
    def test_configure_temporality(self):
        dummy_metric_reader = DummyMetricReader(
            preferred_temporality={
                Histogram: AggregationTemporality.DELTA,
                ObservableGauge: AggregationTemporality.DELTA,
                _SDKGauge: AggregationTemporality.DELTA,
            }
        )

        self.assertEqual(
            dummy_metric_reader._instrument_class_temporality.keys(),
            set(_expected_keys),
        )
        self.assertEqual(
            dummy_metric_reader._instrument_class_temporality[_Counter],
            AggregationTemporality.CUMULATIVE,
        )
        self.assertEqual(
            dummy_metric_reader._instrument_class_temporality[_UpDownCounter],
            AggregationTemporality.CUMULATIVE,
        )
        self.assertEqual(
            dummy_metric_reader._instrument_class_temporality[_Histogram],
            AggregationTemporality.DELTA,
        )
        self.assertEqual(
            dummy_metric_reader._instrument_class_temporality[_ObservableCounter],
            AggregationTemporality.CUMULATIVE,
        )
        self.assertEqual(
            dummy_metric_reader._instrument_class_temporality[_ObservableUpDownCounter],
            AggregationTemporality.CUMULATIVE,
        )
        self.assertEqual(
            dummy_metric_reader._instrument_class_temporality[_ObservableGauge],
            AggregationTemporality.DELTA,
        )

        self.assertEqual(
            dummy_metric_reader._instrument_class_temporality[_Gauge],
            AggregationTemporality.DELTA,
        )

    def test_configure_aggregation(self):
        dummy_metric_reader = DummyMetricReader()
        self.assertEqual(
            dummy_metric_reader._instrument_class_aggregation.keys(),
            set(_expected_keys),
        )
        for value in dummy_metric_reader._instrument_class_aggregation.values():
            self.assertIsInstance(value, DefaultAggregation)

        dummy_metric_reader = DummyMetricReader(preferred_aggregation={Counter: LastValueAggregation()})
        self.assertEqual(
            dummy_metric_reader._instrument_class_aggregation.keys(),
            set(_expected_keys),
        )
        self.assertIsInstance(
            dummy_metric_reader._instrument_class_aggregation[_Counter],
            LastValueAggregation,
        )

    # pylint: disable=no-self-use
    def test_force_flush(self):
        with patch.object(DummyMetricReader, "collect") as mock_collect:
            DummyMetricReader().force_flush(timeout_millis=10)
            mock_collect.assert_called_with(timeout_millis=10)


class TestMetricReaderSelfObservability(TestCase):
    @staticmethod
    def _get_collection_duration_points(metrics_data):
        points = []
        if metrics_data is None:
            return points
        for rm in metrics_data.resource_metrics:
            for sm in rm.scope_metrics:
                if sm.scope.name != "opentelemetry-sdk":
                    continue
                for metric in sm.metrics:
                    if metric.name == "otel.sdk.metric_reader.collection.duration":
                        points.extend(metric.data.data_points)
        return points

    @patch.dict("os.environ", {"OTEL_PYTHON_SDK_INTERNAL_METRICS_ENABLED": "true"})
    def test_add_metric_reader_wires_meter_provider(self):

        provider = MeterProvider()
        reader = InMemoryMetricReader()
        provider.add_metric_reader(reader)

        # First collection records the duration; second collection observes it.
        reader.get_metrics_data()
        metrics_data = reader.get_metrics_data()

        points = self._get_collection_duration_points(metrics_data)
        self.assertEqual(len(points), 1)
        self.assertEqual(points[0].count, 1)
        attrs = points[0].attributes
        self.assertIsNotNone(attrs)
        self.assertEqual(attrs["otel.component.type"], "InMemoryMetricReader")
        self.assertTrue(str(attrs["otel.component.name"]).startswith("InMemoryMetricReader/"))
        self.assertNotIn("error.type", attrs)

        provider.shutdown()

    @patch.dict("os.environ", {"OTEL_PYTHON_SDK_INTERNAL_METRICS_ENABLED": "true"})
    def test_collect_records_error_type_on_failure(self):

        reader = InMemoryMetricReader()
        provider = MeterProvider(metric_readers=[reader])

        original_collect = reader._collect

        def failing_collect(*args, **kwargs):
            raise MetricsTimeoutError("collection timed out")

        reader._set_collect_callback(failing_collect)
        with self.assertRaises(MetricsTimeoutError):
            reader.collect()

        reader._set_collect_callback(original_collect)
        metrics_data = reader.get_metrics_data()

        points = self._get_collection_duration_points(metrics_data)
        self.assertEqual(len(points), 1)
        self.assertEqual(points[0].count, 1)
        attrs = points[0].attributes
        self.assertIsNotNone(attrs)
        self.assertEqual(attrs["error.type"], "MetricsTimeoutError")

        # Subsequent successful collection omits error.type.
        metrics_data_after_ok = reader.get_metrics_data()
        points_after_ok = self._get_collection_duration_points(metrics_data_after_ok)
        ok_points = [p for p in points_after_ok if "error.type" not in (p.attributes or {})]
        self.assertEqual(len(ok_points), 1)
        self.assertEqual(ok_points[0].count, 1)

        provider.shutdown()

    @patch.dict("os.environ", {"OTEL_PYTHON_SDK_INTERNAL_METRICS_ENABLED": "true"})
    def test_meter_provider_init_increments_component_id_once(self):

        with patch.object(_metric_reader_metrics, "_component_counter", _metric_reader_metrics.Counter()):
            reader_0 = InMemoryMetricReader()
            reader_1 = InMemoryMetricReader()
            self.assertEqual(_metric_reader_metrics._component_counter["InMemoryMetricReader"], 0)

            provider = MeterProvider(metric_readers=[reader_0, reader_1])
            self.assertEqual(_metric_reader_metrics._component_counter["InMemoryMetricReader"], 2)
            self.assertEqual(
                reader_0._metrics._standard_attrs["otel.component.name"],
                "InMemoryMetricReader/0",
            )
            self.assertEqual(
                reader_1._metrics._standard_attrs["otel.component.name"],
                "InMemoryMetricReader/1",
            )
            provider.shutdown()

    @patch.dict("os.environ", {"OTEL_PYTHON_SDK_INTERNAL_METRICS_ENABLED": "true"})
    def test_add_metric_reader_increments_component_id_once(self):

        with patch.object(_metric_reader_metrics, "_component_counter", _metric_reader_metrics.Counter()):
            provider = MeterProvider()
            reader = InMemoryMetricReader()
            self.assertEqual(_metric_reader_metrics._component_counter["InMemoryMetricReader"], 0)

            provider.add_metric_reader(reader)
            self.assertEqual(_metric_reader_metrics._component_counter["InMemoryMetricReader"], 1)
            self.assertEqual(
                reader._metrics._standard_attrs["otel.component.name"],
                "InMemoryMetricReader/0",
            )
            provider.shutdown()
