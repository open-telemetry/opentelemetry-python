# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

# pylint: disable=protected-access

from logging import WARNING
from unittest import TestCase
from unittest.mock import Mock

from opentelemetry.metrics import Observation
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics._internal.instrument import _Counter
from opentelemetry.sdk.metrics._internal.metric_reader_storage import (
    MetricReaderStorage,
)
from opentelemetry.sdk.metrics.export import (
    Gauge,
    Histogram,
    InMemoryMetricReader,
    Sum,
)
from opentelemetry.sdk.metrics.view import (
    DefaultAggregation,
    DropAggregation,
    ExplicitBucketHistogramAggregation,
    LastValueAggregation,
    SumAggregation,
    View,
)


def _create_meter(views, mode="composable"):
    reader = InMemoryMetricReader()
    meter_provider = MeterProvider(metric_readers=[reader], views=views, _view_matching_mode=mode)
    return reader, meter_provider.get_meter("testmeter")


def _collect_metrics(reader):
    metrics_data = reader.get_metrics_data()
    if metrics_data is None:
        return []
    return list(metrics_data.resource_metrics[0].scope_metrics[0].metrics)


class TestComposableViews(TestCase):
    def test_no_matching_views_preserves_separate_meter_scopes(self):
        for views in ((), (View(instrument_name="other"),)):
            with self.subTest(views=views):
                reader = InMemoryMetricReader()
                provider = MeterProvider(metric_readers=[reader], views=views, _view_matching_mode="composable")
                self.addCleanup(provider.shutdown)

                with self.assertNoLogs(level=WARNING):
                    provider.get_meter("first").create_counter("requests").add(1)
                    provider.get_meter("second").create_counter("requests").add(2)
                    data = reader.get_metrics_data()

                self.assertCountEqual(
                    [
                        (scope_metrics.scope.name, metric.name, point.value)
                        for scope_metrics in data.resource_metrics[0].scope_metrics
                        for metric in scope_metrics.metrics
                        for point in metric.data.data_points
                    ],
                    [("first", "requests", 1), ("second", "requests", 2)],
                )

    def test_independent_mode_creates_stream_per_view(self):
        reader, meter = _create_meter(
            [
                View(instrument_name="*", attribute_keys={"a"}),
                View(instrument_name="counter", aggregation=LastValueAggregation()),
            ],
            mode="independent",
        )
        meter.create_counter("counter").add(1, {"a": "1", "b": "2"})

        self.assertEqual(len(_collect_metrics(reader)), 2)

    def test_merges_views_into_single_stream(self):
        reader, meter = _create_meter(
            [
                View(instrument_name="*", attribute_keys={"a"}),
                View(
                    instrument_name="histogram",
                    aggregation=ExplicitBucketHistogramAggregation(boundaries=[1.0, 10.0]),
                ),
            ]
        )
        meter.create_histogram("histogram").record(5, {"a": "1", "b": "2"})

        (metric,) = _collect_metrics(reader)
        self.assertEqual(metric.name, "histogram")
        self.assertIsInstance(metric.data, Histogram)
        (data_point,) = metric.data.data_points
        self.assertEqual(dict(data_point.attributes), {"a": "1"})
        self.assertEqual(data_point.explicit_bounds, (1.0, 10.0))

    def test_last_specified_setting_wins(self):
        reader, meter = _create_meter(
            [
                View(
                    instrument_name="*",
                    description="first",
                    aggregation=ExplicitBucketHistogramAggregation(boundaries=[1.0], record_min_max=False),
                    aggregation_cardinality_limit=1,
                ),
                View(
                    instrument_name="histogram",
                    description="second",
                    aggregation=ExplicitBucketHistogramAggregation(boundaries=[2.0, 3.0]),
                ),
                View(instrument_name="hist*"),
            ]
        )
        histogram = meter.create_histogram("histogram", description="instrument")
        histogram.record(1, {"a": "1"})
        histogram.record(1, {"a": "2"})

        (metric,) = _collect_metrics(reader)
        self.assertEqual(metric.description, "second")
        data_points = metric.data.data_points
        # The cardinality limit of 1 is kept from the first view.
        self.assertEqual(
            [dict(data_point.attributes) for data_point in data_points],
            [{"a": "1"}, {"otel.metric.overflow": True}],
        )
        # Aggregations are atomic: record_min_max of the first view is not merged.
        self.assertEqual(data_points[0].explicit_bounds, (2.0, 3.0))
        self.assertEqual(data_points[0].min, 1)

    def test_explicit_default_aggregation_overrides_preceding(self):
        reader, meter = _create_meter(
            [
                View(instrument_name="*", aggregation=LastValueAggregation()),
                View(instrument_name="counter", aggregation=DefaultAggregation()),
            ]
        )
        meter.create_counter("counter").add(1)

        (metric,) = _collect_metrics(reader)
        self.assertIsInstance(metric.data, Sum)

    def test_attribute_keys_are_intersected(self):
        for views, expected in (
            (
                [
                    View(instrument_name="*", attribute_keys={"a", "b"}),
                    View(instrument_name="counter", attribute_keys={"b", "c"}),
                ],
                {"b": "2"},
            ),
            (
                [
                    View(instrument_name="*", attribute_keys={"a", "b"}),
                    View(instrument_name="counter", description="no attribute keys"),
                ],
                {"a": "1", "b": "2"},
            ),
            (
                [
                    View(instrument_name="*", attribute_keys={"a"}),
                    View(instrument_name="counter", attribute_keys={"c"}),
                ],
                {},
            ),
        ):
            with self.subTest(expected=expected):
                reader, meter = _create_meter(views)
                meter.create_counter("counter").add(1, {"a": "1", "b": "2", "c": "3"})

                (metric,) = _collect_metrics(reader)
                (data_point,) = metric.data.data_points
                self.assertEqual(dict(data_point.attributes), expected)

    def test_view_attribute_keys_override_advisory(self):
        for views, expected in (
            ([View(instrument_name="counter", description="d")], {"a": "1"}),
            ([View(instrument_name="counter", attribute_keys={"b"})], {"b": "2"}),
        ):
            with self.subTest(expected=expected):
                reader, meter = _create_meter(views)
                meter.create_counter("counter", _attributes_advisory=["a"]).add(1, {"a": "1", "b": "2"})

                (metric,) = _collect_metrics(reader)
                (data_point,) = metric.data.data_points
                self.assertEqual(dict(data_point.attributes), expected)

    def test_groups_by_stream_name(self):
        reader, meter = _create_meter(
            [
                View(instrument_name="*", attribute_keys={"a"}),
                View(instrument_name="counter", name="first", aggregation=LastValueAggregation()),
                View(instrument_name="counter", name="second", description="second"),
                View(instrument_name="counter", name="first", description="first"),
                View(instrument_name="other", name="unmatched"),
            ]
        )
        meter.create_counter("counter").add(1, {"a": "1", "b": "2"})

        collected = _collect_metrics(reader)
        self.assertEqual(len(collected), 2)
        metrics = {metric.name: metric for metric in collected}
        self.assertEqual(set(metrics), {"first", "second"})
        self.assertIsInstance(metrics["first"].data, Gauge)
        self.assertEqual(metrics["first"].description, "first")
        self.assertIsInstance(metrics["second"].data, Sum)
        self.assertEqual(metrics["second"].description, "second")
        for metric in metrics.values():
            (data_point,) = metric.data.data_points
            self.assertEqual(dict(data_point.attributes), {"a": "1"})

    def test_enabled_last_specified_wins(self):
        for views, opt_in_advisory, expect_enabled in (
            (
                [View(instrument_name="*", _enabled=False), View(instrument_name="counter", _enabled=True)],
                None,
                True,
            ),
            (
                [View(instrument_name="counter", _enabled=True), View(instrument_name="*", _enabled=False)],
                None,
                False,
            ),
            (
                [View(instrument_name="*", _enabled=True), View(instrument_name="counter", description="d")],
                True,
                True,
            ),
            ([View(instrument_name="counter", description="d")], True, False),
            (
                [
                    View(instrument_name="counter", _enabled=False),
                    View(instrument_name="*", aggregation=SumAggregation()),
                ],
                None,
                False,
            ),
            (
                [
                    View(instrument_name="*", aggregation=DropAggregation()),
                    View(instrument_name="counter", _enabled=True),
                ],
                None,
                False,
            ),
        ):
            with self.subTest(views=views, opt_in_advisory=opt_in_advisory):
                reader, meter = _create_meter(views)
                meter.create_counter("counter", _opt_in_advisory=opt_in_advisory).add(1)

                self.assertEqual(len(_collect_metrics(reader)), int(expect_enabled))

    def test_semantic_error_falls_back_to_preceding_setting(self):
        for views, expected_type in (
            (
                [
                    View(instrument_name="*", attribute_keys={"a"}, aggregation=LastValueAggregation()),
                    View(instrument_name="observable_counter", aggregation=ExplicitBucketHistogramAggregation()),
                ],
                Gauge,
            ),
            (
                [
                    View(instrument_name="observable_counter", attribute_keys={"a"}),
                    View(instrument_name="observable_counter", aggregation=ExplicitBucketHistogramAggregation()),
                ],
                Sum,
            ),
        ):
            with self.subTest(expected_type=expected_type):
                reader, meter = _create_meter(views)
                meter.create_observable_counter(
                    "observable_counter",
                    callbacks=[lambda options: [Observation(1, {"a": "1", "b": "2"})]],
                )

                with self.assertLogs(level=WARNING) as logs:
                    (metric,) = _collect_metrics(reader)
                self.assertIn("will produce semantic errors", logs.output[0])
                self.assertIsInstance(metric.data, expected_type)
                (data_point,) = metric.data.data_points
                self.assertEqual(dict(data_point.attributes), {"a": "1"})

    def test_semantic_error_not_reported_for_disabled_stream(self):
        reader, meter = _create_meter(
            [
                View(instrument_name="*", _enabled=False),
                View(instrument_name="observable_counter", aggregation=ExplicitBucketHistogramAggregation()),
            ]
        )
        meter.create_observable_counter("observable_counter", callbacks=[lambda options: [Observation(1)]])

        with self.assertNoLogs(level=WARNING):
            self.assertEqual(_collect_metrics(reader), [])

    def test_compose_views_exemplar_reservoir_factory(self):
        counter = _Counter("counter", Mock(), Mock())

        def first_factory(_aggregation_type):
            return Mock()

        def second_factory(_aggregation_type):
            return Mock()

        for views, expected in (
            ([View(instrument_name="*", exemplar_reservoir_factory=first_factory)], first_factory),
            (
                [
                    View(instrument_name="*", exemplar_reservoir_factory=first_factory),
                    View(instrument_name="counter", exemplar_reservoir_factory=second_factory),
                ],
                second_factory,
            ),
            (
                [
                    View(instrument_name="*", exemplar_reservoir_factory=first_factory),
                    View(instrument_name="counter", description="no reservoir"),
                ],
                first_factory,
            ),
        ):
            with self.subTest(expected=expected.__name__):
                (merged,) = MetricReaderStorage._compose_views(views, counter)
                self.assertIs(merged._exemplar_reservoir_factory, expected)
                self.assertIsNone(merged._name)
