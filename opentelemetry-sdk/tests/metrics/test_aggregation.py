# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

# pylint: disable=protected-access

from json import loads
from math import inf
from time import sleep, time_ns
from unittest import TestCase
from unittest.mock import Mock

from opentelemetry.context import Context
from opentelemetry.metrics._internal.instrument import _HistogramAdvisory, _InstrumentAdvisory
from opentelemetry.sdk.metrics._internal.aggregation import (
    _DEFAULT_EXPLICIT_BUCKET_HISTOGRAM_AGGREGATION_BOUNDARIES,
    _ExplicitBucketHistogramAggregation,
    _LastValueAggregation,
    _SumAggregation,
)
from opentelemetry.sdk.metrics._internal.exemplar import (
    AlignedHistogramBucketExemplarReservoir,
    SimpleFixedSizeExemplarReservoir,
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
from opentelemetry.sdk.metrics._internal.measurement import Measurement
from opentelemetry.sdk.metrics._internal.view import _default_reservoir_factory
from opentelemetry.sdk.metrics.export import (
    AggregationTemporality,
    NumberDataPoint,
)
from opentelemetry.sdk.metrics.view import (
    DefaultAggregation,
    ExplicitBucketHistogramAggregation,
    LastValueAggregation,
    SumAggregation,
)
from opentelemetry.util.types import Attributes


def measurement(value: float, attributes: Attributes = None) -> Measurement:
    return Measurement(
        value,
        time_ns(),
        instrument=Mock(),
        context=Context(),
        attributes=attributes,
    )


class TestSynchronousSumAggregation(TestCase):
    def test_aggregate_delta(self):
        """
        `SynchronousSumAggregation` aggregates data for sum metric points
        """

        synchronous_sum_aggregation = _SumAggregation(
            Mock(),
            True,
            AggregationTemporality.DELTA,
            0,
            _default_reservoir_factory(_SumAggregation),
        )

        synchronous_sum_aggregation.aggregate(measurement(1))
        synchronous_sum_aggregation.aggregate(measurement(2))
        synchronous_sum_aggregation.aggregate(measurement(3))

        self.assertEqual(synchronous_sum_aggregation._value, 6)

        synchronous_sum_aggregation = _SumAggregation(
            Mock(),
            True,
            AggregationTemporality.DELTA,
            0,
            _default_reservoir_factory(_SumAggregation),
        )

        synchronous_sum_aggregation.aggregate(measurement(1))
        synchronous_sum_aggregation.aggregate(measurement(-2))
        synchronous_sum_aggregation.aggregate(measurement(3))

        self.assertEqual(synchronous_sum_aggregation._value, 2)

    def test_aggregate_cumulative(self):
        """
        `SynchronousSumAggregation` aggregates data for sum metric points
        """

        synchronous_sum_aggregation = _SumAggregation(
            Mock(),
            True,
            AggregationTemporality.CUMULATIVE,
            0,
            _default_reservoir_factory(_SumAggregation),
        )

        synchronous_sum_aggregation.aggregate(measurement(1))
        synchronous_sum_aggregation.aggregate(measurement(2))
        synchronous_sum_aggregation.aggregate(measurement(3))

        self.assertEqual(synchronous_sum_aggregation._value, 6)

        synchronous_sum_aggregation = _SumAggregation(
            Mock(),
            True,
            AggregationTemporality.CUMULATIVE,
            0,
            _default_reservoir_factory(_SumAggregation),
        )

        synchronous_sum_aggregation.aggregate(measurement(1))
        synchronous_sum_aggregation.aggregate(measurement(-2))
        synchronous_sum_aggregation.aggregate(measurement(3))

        self.assertEqual(synchronous_sum_aggregation._value, 2)

    def test_collect_delta(self):
        """
        `SynchronousSumAggregation` collects sum metric points
        """

        synchronous_sum_aggregation = _SumAggregation(
            Mock(),
            True,
            AggregationTemporality.DELTA,
            0,
            _default_reservoir_factory(_SumAggregation),
        )

        synchronous_sum_aggregation.aggregate(measurement(1))
        # 1 is used here directly to simulate the instant the first
        # collection process starts.
        first_sum = synchronous_sum_aggregation.collect(AggregationTemporality.CUMULATIVE, 1)

        self.assertEqual(first_sum.value, 1)

        synchronous_sum_aggregation.aggregate(measurement(1))
        # 2 is used here directly to simulate the instant the first
        # collection process starts.
        second_sum = synchronous_sum_aggregation.collect(AggregationTemporality.CUMULATIVE, 2)

        self.assertEqual(second_sum.value, 2)

        self.assertEqual(second_sum.start_time_unix_nano, first_sum.start_time_unix_nano)

        synchronous_sum_aggregation = _SumAggregation(
            Mock(),
            True,
            AggregationTemporality.DELTA,
            0,
            _default_reservoir_factory(_SumAggregation),
        )

        synchronous_sum_aggregation.aggregate(measurement(1))
        # 1 is used here directly to simulate the instant the first
        # collection process starts.
        first_sum = synchronous_sum_aggregation.collect(AggregationTemporality.DELTA, 1)

        self.assertEqual(first_sum.value, 1)

        synchronous_sum_aggregation.aggregate(measurement(1))
        # 2 is used here directly to simulate the instant the first
        # collection process starts.
        second_sum = synchronous_sum_aggregation.collect(AggregationTemporality.DELTA, 2)

        self.assertEqual(second_sum.value, 1)

        self.assertGreater(second_sum.start_time_unix_nano, first_sum.start_time_unix_nano)

    def test_collect_cumulative(self):
        """
        `SynchronousSumAggregation` collects number data points
        """

        sum_aggregation = _SumAggregation(
            Mock(),
            True,
            AggregationTemporality.CUMULATIVE,
            0,
            _default_reservoir_factory(_SumAggregation),
        )

        sum_aggregation.aggregate(measurement(1))
        first_sum = sum_aggregation.collect(AggregationTemporality.CUMULATIVE, 1)

        self.assertEqual(first_sum.value, 1)

        # should have been reset after first collect
        sum_aggregation.aggregate(measurement(1))
        second_sum = sum_aggregation.collect(AggregationTemporality.CUMULATIVE, 1)

        self.assertEqual(second_sum.value, 1)

        self.assertEqual(second_sum.start_time_unix_nano, first_sum.start_time_unix_nano)

        # if no point seen for a whole interval, should return None
        third_sum = sum_aggregation.collect(AggregationTemporality.CUMULATIVE, 1)
        self.assertIsNone(third_sum)


class TestLastValueAggregation(TestCase):
    def test_aggregate(self):
        """
        `LastValueAggregation` collects data for gauge metric points with delta
        temporality
        """

        last_value_aggregation = _LastValueAggregation(
            Mock(),
            _default_reservoir_factory(_LastValueAggregation),
            instrument_is_synchronous=True,
        )

        last_value_aggregation.aggregate(measurement(1))
        self.assertEqual(last_value_aggregation._value, 1)

        last_value_aggregation.aggregate(measurement(2))
        self.assertEqual(last_value_aggregation._value, 2)

        last_value_aggregation.aggregate(measurement(3))
        self.assertEqual(last_value_aggregation._value, 3)

    def test_collect(self):
        """
        `LastValueAggregation` collects number data points
        """

        last_value_aggregation = _LastValueAggregation(
            Mock(),
            _default_reservoir_factory(_LastValueAggregation),
            instrument_is_synchronous=True,
            start_time_unix_nano=1000,
        )

        self.assertIsNone(last_value_aggregation.collect(AggregationTemporality.CUMULATIVE, 1))

        last_value_aggregation.aggregate(measurement(1))
        # 1 is used here directly to simulate the instant the first
        # collection process starts.
        first_number_data_point = last_value_aggregation.collect(AggregationTemporality.CUMULATIVE, 1)
        self.assertIsInstance(first_number_data_point, NumberDataPoint)

        self.assertEqual(first_number_data_point.value, 1)

        self.assertEqual(first_number_data_point.start_time_unix_nano, 1000)

        last_value_aggregation.aggregate(measurement(2))

        # CI fails the last assertion without this
        sleep(0.1)

        # 2 is used here directly to simulate the instant the second
        # collection process starts.
        second_number_data_point = last_value_aggregation.collect(AggregationTemporality.CUMULATIVE, 2)

        self.assertEqual(second_number_data_point.value, 2)

        self.assertEqual(second_number_data_point.start_time_unix_nano, 1000)

        self.assertGreater(
            second_number_data_point.time_unix_nano,
            first_number_data_point.time_unix_nano,
        )

        # 3 is used here directly to simulate the instant the third
        # collection process starts.
        third_number_data_point = last_value_aggregation.collect(AggregationTemporality.CUMULATIVE, 3)
        self.assertIsInstance(third_number_data_point, NumberDataPoint)
        self.assertEqual(third_number_data_point.value, 2)
        self.assertEqual(third_number_data_point.start_time_unix_nano, 1000)
        self.assertGreater(
            third_number_data_point.time_unix_nano,
            second_number_data_point.time_unix_nano,
        )

    def test_collect_delta_resets_value(self):
        last_value_aggregation = _LastValueAggregation(
            Mock(),
            _default_reservoir_factory(_LastValueAggregation),
            instrument_is_synchronous=True,
            start_time_unix_nano=1000,
        )

        last_value_aggregation.aggregate(measurement(1))

        number_data_point = last_value_aggregation.collect(AggregationTemporality.DELTA, 1)
        self.assertEqual(number_data_point.value, 1)
        self.assertEqual(number_data_point.start_time_unix_nano, 1000)

        self.assertIsNone(last_value_aggregation.collect(AggregationTemporality.DELTA, 2))

        last_value_aggregation.aggregate(measurement(2))

        second_number_data_point = last_value_aggregation.collect(AggregationTemporality.DELTA, 3)
        self.assertEqual(second_number_data_point.value, 2)
        self.assertEqual(second_number_data_point.start_time_unix_nano, 2)

    def test_collect_asynchronous_resets_value(self):
        last_value_aggregation = _LastValueAggregation(
            Mock(),
            _default_reservoir_factory(_LastValueAggregation),
            instrument_is_synchronous=False,
        )

        last_value_aggregation.aggregate(measurement(1))

        number_data_point = last_value_aggregation.collect(AggregationTemporality.CUMULATIVE, 1)
        self.assertEqual(number_data_point.value, 1)

        self.assertIsNone(last_value_aggregation.collect(AggregationTemporality.CUMULATIVE, 2))


class TestExplicitBucketHistogramAggregation(TestCase):
    def test_aggregate(self):
        """
        Test `ExplicitBucketHistogramAggregation with custom boundaries
        """

        explicit_bucket_histogram_aggregation = _ExplicitBucketHistogramAggregation(
            Mock(),
            AggregationTemporality.DELTA,
            0,
            _default_reservoir_factory(_ExplicitBucketHistogramAggregation),
            boundaries=[0, 2, 4],
        )

        explicit_bucket_histogram_aggregation.aggregate(measurement(-1))
        explicit_bucket_histogram_aggregation.aggregate(measurement(0))
        explicit_bucket_histogram_aggregation.aggregate(measurement(1))
        explicit_bucket_histogram_aggregation.aggregate(measurement(2))
        explicit_bucket_histogram_aggregation.aggregate(measurement(3))
        explicit_bucket_histogram_aggregation.aggregate(measurement(4))
        explicit_bucket_histogram_aggregation.aggregate(measurement(5))

        # The first bucket keeps count of values between (-inf, 0] (-1 and 0)
        self.assertEqual(explicit_bucket_histogram_aggregation._value[0], 2)

        # The second bucket keeps count of values between (0, 2] (1 and 2)
        self.assertEqual(explicit_bucket_histogram_aggregation._value[1], 2)

        # The third bucket keeps count of values between (2, 4] (3 and 4)
        self.assertEqual(explicit_bucket_histogram_aggregation._value[2], 2)

        # The fourth bucket keeps count of values between (4, inf) (3 and 4)
        self.assertEqual(explicit_bucket_histogram_aggregation._value[3], 1)

        histo = explicit_bucket_histogram_aggregation.collect(AggregationTemporality.CUMULATIVE, 1)
        self.assertEqual(histo.sum, 14)

    def test_min_max(self):
        """
        `record_min_max` indicates the aggregator to record the minimum and
        maximum value in the population
        """

        explicit_bucket_histogram_aggregation = _ExplicitBucketHistogramAggregation(
            Mock(),
            AggregationTemporality.CUMULATIVE,
            0,
            _default_reservoir_factory(_ExplicitBucketHistogramAggregation),
        )

        explicit_bucket_histogram_aggregation.aggregate(measurement(-1))
        explicit_bucket_histogram_aggregation.aggregate(measurement(2))
        explicit_bucket_histogram_aggregation.aggregate(measurement(7))
        explicit_bucket_histogram_aggregation.aggregate(measurement(8))
        explicit_bucket_histogram_aggregation.aggregate(measurement(9999))

        self.assertEqual(explicit_bucket_histogram_aggregation._min, -1)
        self.assertEqual(explicit_bucket_histogram_aggregation._max, 9999)

        explicit_bucket_histogram_aggregation = _ExplicitBucketHistogramAggregation(
            Mock(),
            AggregationTemporality.CUMULATIVE,
            0,
            _default_reservoir_factory(_ExplicitBucketHistogramAggregation),
            record_min_max=False,
        )

        explicit_bucket_histogram_aggregation.aggregate(measurement(-1))
        explicit_bucket_histogram_aggregation.aggregate(measurement(2))
        explicit_bucket_histogram_aggregation.aggregate(measurement(7))
        explicit_bucket_histogram_aggregation.aggregate(measurement(8))
        explicit_bucket_histogram_aggregation.aggregate(measurement(9999))

        self.assertEqual(explicit_bucket_histogram_aggregation._min, inf)
        self.assertEqual(explicit_bucket_histogram_aggregation._max, -inf)

    def test_collect_without_min_max(self):
        """
        With `record_min_max=False`, collected points leave min and max unset
        """

        for collection_temporality in AggregationTemporality.DELTA, AggregationTemporality.CUMULATIVE:
            with self.subTest(collection_temporality=collection_temporality):
                explicit_bucket_histogram_aggregation = _ExplicitBucketHistogramAggregation(
                    {},
                    AggregationTemporality.DELTA,
                    0,
                    _default_reservoir_factory(_ExplicitBucketHistogramAggregation),
                    record_min_max=False,
                )

                explicit_bucket_histogram_aggregation.aggregate(measurement(5))
                explicit_bucket_histogram_aggregation.aggregate(measurement(50))

                histo = explicit_bucket_histogram_aggregation.collect(collection_temporality, 1)

                self.assertIsNone(histo.min)
                self.assertIsNone(histo.max)

                point_json = loads(histo.to_json(), parse_constant=self.fail)
                self.assertIsNone(point_json["min"])
                self.assertIsNone(point_json["max"])

    def test_collect(self):
        """
        `_ExplicitBucketHistogramAggregation` collects sum metric points
        """

        explicit_bucket_histogram_aggregation = _ExplicitBucketHistogramAggregation(
            Mock(),
            AggregationTemporality.DELTA,
            0,
            _default_reservoir_factory(_ExplicitBucketHistogramAggregation),
            boundaries=[0, 1, 2],
        )

        explicit_bucket_histogram_aggregation.aggregate(measurement(1))
        # 1 is used here directly to simulate the instant the first
        # collection process starts.
        first_histogram = explicit_bucket_histogram_aggregation.collect(AggregationTemporality.CUMULATIVE, 1)

        self.assertEqual(first_histogram.bucket_counts, (0, 1, 0, 0))
        self.assertEqual(first_histogram.sum, 1)

        # CI fails the last assertion without this
        sleep(0.1)

        explicit_bucket_histogram_aggregation.aggregate(measurement(1))
        # 2 is used here directly to simulate the instant the second
        # collection process starts.

        second_histogram = explicit_bucket_histogram_aggregation.collect(AggregationTemporality.CUMULATIVE, 2)

        self.assertEqual(second_histogram.bucket_counts, (0, 2, 0, 0))
        self.assertEqual(second_histogram.sum, 2)

        self.assertGreater(second_histogram.time_unix_nano, first_histogram.time_unix_nano)

    def test_boundaries(self):
        self.assertEqual(
            _ExplicitBucketHistogramAggregation(
                Mock(),
                AggregationTemporality.CUMULATIVE,
                0,
                _default_reservoir_factory(_ExplicitBucketHistogramAggregation),
            )._boundaries,
            (
                0.0,
                5.0,
                10.0,
                25.0,
                50.0,
                75.0,
                100.0,
                250.0,
                500.0,
                750.0,
                1000.0,
                2500.0,
                5000.0,
                7500.0,
                10000.0,
            ),
        )

    def test_create_aggregation_on_instrument_without_boundaries(self):
        """ExplicitBucketHistogramAggregation should not crash when applied
        to a non-Histogram instrument without explicit boundaries.
        """
        aggregation = ExplicitBucketHistogramAggregation()
        result = aggregation._create_aggregation(
            _Counter("test.counter", Mock(), Mock()),
            Mock(),
            _default_reservoir_factory,
            0,
        )
        self.assertIsInstance(result, _ExplicitBucketHistogramAggregation)

    def test_unsorted_boundaries_raise(self):
        with self.assertRaises(ValueError):
            _ExplicitBucketHistogramAggregation(
                Mock(),
                AggregationTemporality.DELTA,
                0,
                _default_reservoir_factory(_ExplicitBucketHistogramAggregation),
                boundaries=[100, 10, 50],
            )

    def test_duplicate_boundaries_raise(self):
        with self.assertRaises(ValueError):
            _ExplicitBucketHistogramAggregation(
                Mock(),
                AggregationTemporality.DELTA,
                0,
                _default_reservoir_factory(_ExplicitBucketHistogramAggregation),
                boundaries=[10, 50, 50, 100],
            )

    def test_nan_boundary_raises(self):
        with self.assertRaises(ValueError):
            _ExplicitBucketHistogramAggregation(
                Mock(),
                AggregationTemporality.DELTA,
                0,
                _default_reservoir_factory(_ExplicitBucketHistogramAggregation),
                boundaries=[10, float("nan"), 100],
            )

    def test_inf_boundary_raises(self):
        with self.assertRaises(ValueError):
            _ExplicitBucketHistogramAggregation(
                Mock(),
                AggregationTemporality.DELTA,
                0,
                _default_reservoir_factory(_ExplicitBucketHistogramAggregation),
                boundaries=[10, 50, float("inf")],
            )

    def test_negative_inf_boundary_raises(self):
        with self.assertRaises(ValueError):
            _ExplicitBucketHistogramAggregation(
                Mock(),
                AggregationTemporality.DELTA,
                0,
                _default_reservoir_factory(_ExplicitBucketHistogramAggregation),
                boundaries=[float("-inf"), 50, 100],
            )

    def test_public_aggregation_invalid_boundaries_raises_value_error(self):
        invalid_boundaries_list = [
            [100, 10, 50],
            [10, 50, 50, 100],
            [10, float("nan"), 100],
            [10, 50, float("inf")],
            [float("-inf"), 50, 100],
            [True, 10, 20],
            [10, 10**400],
            "invalid_string_boundaries",
            b"invalid_bytes_boundaries",
            123,
        ]
        for invalid_boundaries in invalid_boundaries_list:
            with self.subTest(boundaries=invalid_boundaries):
                with self.assertRaises(ValueError):
                    ExplicitBucketHistogramAggregation(boundaries=invalid_boundaries)

    def test_public_aggregation_valid_boundaries(self):
        valid_boundaries_list = [
            None,
            [],
            (),
            [0.0, 10.0, 50.0],
            (1, 2, 3),
        ]
        for valid_boundaries in valid_boundaries_list:
            with self.subTest(boundaries=valid_boundaries):
                aggregation = ExplicitBucketHistogramAggregation(boundaries=valid_boundaries)
                expected = tuple(valid_boundaries) if valid_boundaries is not None else None
                self.assertEqual(aggregation._boundaries, expected)

        # Mutating the input list after construction must not affect stored boundaries
        mutable_boundaries = [1.0, 2.0, 3.0]
        aggregation = ExplicitBucketHistogramAggregation(boundaries=mutable_boundaries)
        mutable_boundaries.append(4.0)
        self.assertEqual(aggregation._boundaries, (1.0, 2.0, 3.0))


class TestAggregationFactory(TestCase):
    def test_sum_factory(self):
        counter = _Counter("name", Mock(), Mock())
        factory = SumAggregation()
        aggregation = factory._create_aggregation(counter, Mock(), _default_reservoir_factory, 0)
        self.assertIsInstance(aggregation, _SumAggregation)
        self.assertTrue(aggregation._instrument_is_monotonic)
        self.assertEqual(
            aggregation._instrument_aggregation_temporality,
            AggregationTemporality.DELTA,
        )
        aggregation2 = factory._create_aggregation(counter, Mock(), _default_reservoir_factory, 0)
        self.assertNotEqual(aggregation, aggregation2)

        counter = _UpDownCounter("name", Mock(), Mock())
        factory = SumAggregation()
        aggregation = factory._create_aggregation(counter, Mock(), _default_reservoir_factory, 0)
        self.assertIsInstance(aggregation, _SumAggregation)
        self.assertFalse(aggregation._instrument_is_monotonic)
        self.assertEqual(
            aggregation._instrument_aggregation_temporality,
            AggregationTemporality.DELTA,
        )

        counter = _ObservableCounter("name", Mock(), Mock(), None)
        factory = SumAggregation()
        aggregation = factory._create_aggregation(counter, Mock(), _default_reservoir_factory, 0)
        self.assertIsInstance(aggregation, _SumAggregation)
        self.assertTrue(aggregation._instrument_is_monotonic)
        self.assertEqual(
            aggregation._instrument_aggregation_temporality,
            AggregationTemporality.CUMULATIVE,
        )

    def test_explicit_bucket_histogram_factory(self):
        histo = _Histogram("name", Mock(), Mock())
        factory = ExplicitBucketHistogramAggregation(
            boundaries=(
                0.0,
                5.0,
            ),
            record_min_max=False,
        )
        aggregation = factory._create_aggregation(histo, Mock(), _default_reservoir_factory, 0)
        self.assertIsInstance(aggregation, _ExplicitBucketHistogramAggregation)
        self.assertFalse(aggregation._record_min_max)
        self.assertEqual(aggregation._boundaries, (0.0, 5.0))
        aggregation2 = factory._create_aggregation(histo, Mock(), _default_reservoir_factory, 0)
        self.assertNotEqual(aggregation, aggregation2)

    def test_last_value_factory(self):
        counter = _Counter("name", Mock(), Mock())
        factory = LastValueAggregation()
        aggregation = factory._create_aggregation(counter, Mock(), _default_reservoir_factory, 0)
        self.assertIsInstance(aggregation, _LastValueAggregation)
        self.assertEqual(aggregation._start_time_unix_nano, 0)
        aggregation2 = factory._create_aggregation(counter, Mock(), _default_reservoir_factory, 123456)
        self.assertNotEqual(aggregation, aggregation2)
        self.assertEqual(aggregation2._start_time_unix_nano, 123456)


class TestDefaultAggregation(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.default_aggregation = DefaultAggregation()

    def test_counter(self):
        aggregation = self.default_aggregation._create_aggregation(
            _Counter("name", Mock(), Mock()),
            Mock(),
            _default_reservoir_factory,
            0,
        )
        self.assertIsInstance(aggregation, _SumAggregation)
        self.assertTrue(aggregation._instrument_is_monotonic)
        self.assertEqual(
            aggregation._instrument_aggregation_temporality,
            AggregationTemporality.DELTA,
        )

    def test_up_down_counter(self):
        aggregation = self.default_aggregation._create_aggregation(
            _UpDownCounter("name", Mock(), Mock()),
            Mock(),
            _default_reservoir_factory,
            0,
        )
        self.assertIsInstance(aggregation, _SumAggregation)
        self.assertFalse(aggregation._instrument_is_monotonic)
        self.assertEqual(
            aggregation._instrument_aggregation_temporality,
            AggregationTemporality.DELTA,
        )

    def test_observable_counter(self):
        aggregation = self.default_aggregation._create_aggregation(
            _ObservableCounter("name", Mock(), Mock(), callbacks=[Mock()]),
            Mock(),
            _default_reservoir_factory,
            0,
        )
        self.assertIsInstance(aggregation, _SumAggregation)
        self.assertTrue(aggregation._instrument_is_monotonic)
        self.assertEqual(
            aggregation._instrument_aggregation_temporality,
            AggregationTemporality.CUMULATIVE,
        )

    def test_observable_up_down_counter(self):
        aggregation = self.default_aggregation._create_aggregation(
            _ObservableUpDownCounter("name", Mock(), Mock(), callbacks=[Mock()]),
            Mock(),
            _default_reservoir_factory,
            0,
        )
        self.assertIsInstance(aggregation, _SumAggregation)
        self.assertFalse(aggregation._instrument_is_monotonic)
        self.assertEqual(
            aggregation._instrument_aggregation_temporality,
            AggregationTemporality.CUMULATIVE,
        )

    def test_histogram(self):
        aggregation = self.default_aggregation._create_aggregation(
            _Histogram(
                "name",
                Mock(),
                Mock(),
            ),
            Mock(),
            _default_reservoir_factory,
            0,
        )
        self.assertIsInstance(aggregation, _ExplicitBucketHistogramAggregation)

    def test_histogram_with_advisory(self):
        boundaries = [1.0, 2.0, 3.0]
        aggregation = self.default_aggregation._create_aggregation(
            _Histogram(
                "name",
                Mock(),
                Mock(),
                _advisory=_HistogramAdvisory(explicit_bucket_boundaries=boundaries),
            ),
            Mock(),
            _default_reservoir_factory,
            0,
        )
        self.assertIsInstance(aggregation, _ExplicitBucketHistogramAggregation)
        self.assertEqual(aggregation._boundaries, tuple(boundaries))

    def test_explicit_bucket_aggregation_on_non_histogram_uses_default_boundaries(self):
        aggregation = ExplicitBucketHistogramAggregation()._create_aggregation(
            _Counter(
                "name",
                Mock(),
                Mock(),
                _advisory=_InstrumentAdvisory(attributes=frozenset({"a"})),
            ),
            Mock(),
            _default_reservoir_factory,
            0,
        )
        self.assertIsInstance(aggregation, _ExplicitBucketHistogramAggregation)
        self.assertEqual(
            aggregation._boundaries,
            tuple(_DEFAULT_EXPLICIT_BUCKET_HISTOGRAM_AGGREGATION_BOUNDARIES),
        )

    def test_gauge(self):
        aggregation = self.default_aggregation._create_aggregation(
            _Gauge(
                "name",
                Mock(),
                Mock(),
            ),
            Mock(),
            _default_reservoir_factory,
            123456,
        )
        self.assertIsInstance(aggregation, _LastValueAggregation)
        self.assertEqual(aggregation._start_time_unix_nano, 123456)

    def test_observable_gauge(self):
        aggregation = self.default_aggregation._create_aggregation(
            _ObservableGauge(
                "name",
                Mock(),
                Mock(),
                callbacks=[Mock()],
            ),
            Mock(),
            _default_reservoir_factory,
            654321,
        )
        self.assertIsInstance(aggregation, _LastValueAggregation)
        self.assertEqual(aggregation._start_time_unix_nano, 654321)


class TestExemplarsFromAggregations(TestCase):
    def test_collection_simple_fixed_size_reservoir(self):
        synchronous_sum_aggregation = _SumAggregation(
            Mock(),
            True,
            AggregationTemporality.DELTA,
            0,
            lambda: SimpleFixedSizeExemplarReservoir(size=3),
        )

        synchronous_sum_aggregation.aggregate(measurement(1))
        synchronous_sum_aggregation.aggregate(measurement(2))
        synchronous_sum_aggregation.aggregate(measurement(3))

        self.assertEqual(synchronous_sum_aggregation._value, 6)
        datapoint = synchronous_sum_aggregation.collect(AggregationTemporality.CUMULATIVE, 0)
        # As the reservoir as multiple buckets, it may store up to
        # 3 exemplars
        self.assertGreater(len(datapoint.exemplars), 0)
        self.assertLessEqual(len(datapoint.exemplars), 3)

    def test_collection_simple_fixed_size_reservoir_with_default_reservoir(
        self,
    ):
        synchronous_sum_aggregation = _SumAggregation(
            Mock(),
            True,
            AggregationTemporality.DELTA,
            0,
            _default_reservoir_factory(_SumAggregation),
        )

        synchronous_sum_aggregation.aggregate(measurement(1))
        synchronous_sum_aggregation.aggregate(measurement(2))
        synchronous_sum_aggregation.aggregate(measurement(3))

        self.assertEqual(synchronous_sum_aggregation._value, 6)
        datapoint = synchronous_sum_aggregation.collect(AggregationTemporality.CUMULATIVE, 0)
        self.assertEqual(len(datapoint.exemplars), 1)

    def test_collection_aligned_histogram_bucket_reservoir(self):
        boundaries = [5.0, 10.0, 20.0]
        synchronous_sum_aggregation = _SumAggregation(
            Mock(),
            True,
            AggregationTemporality.DELTA,
            0,
            lambda: AlignedHistogramBucketExemplarReservoir(boundaries),
        )

        synchronous_sum_aggregation.aggregate(measurement(2.0))
        synchronous_sum_aggregation.aggregate(measurement(4.0))
        synchronous_sum_aggregation.aggregate(measurement(6.0))
        synchronous_sum_aggregation.aggregate(measurement(15.0))
        synchronous_sum_aggregation.aggregate(measurement(25.0))

        datapoint = synchronous_sum_aggregation.collect(AggregationTemporality.CUMULATIVE, 0)
        self.assertEqual(len(datapoint.exemplars), 4)

        # Verify that exemplars are associated with the correct boundaries
        expected_buckets = [
            (
                4.0,
                boundaries[0],
            ),  # First bucket, should hold the last value <= 5.0
            (
                6.0,
                boundaries[1],
            ),  # Second bucket, should hold the last value <= 10.0
            (
                15.0,
                boundaries[2],
            ),  # Third bucket, should hold the last value <= 20.0
            (25.0, None),  # Last bucket, should hold the value > 20.0
        ]

        for exemplar, (value, boundary) in zip(datapoint.exemplars, expected_buckets):
            self.assertEqual(exemplar.value, value)
            if boundary is not None:
                self.assertLessEqual(exemplar.value, boundary)
            else:
                self.assertGreater(exemplar.value, boundaries[-1])
