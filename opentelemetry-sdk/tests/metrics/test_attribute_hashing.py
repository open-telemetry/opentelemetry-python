# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

"""Attribute sets that differ in the OTel data model must not share a stream.

`_hash_attributes` builds the aggregation key. Python compares `True == 1 ==
1.0` and hashes them identically, but OTLP encodes them as `bool_value`,
`int_value` and `double_value` -- three different values. Folding them
together merges unrelated time series and mislabels the survivor.
"""

import unittest
from enum import Enum, IntFlag
from time import time_ns
from unittest.mock import Mock, patch

from opentelemetry.context import Context
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics._internal._view_instrument_match import (
    _hash_attributes,
    _ViewInstrumentMatch,
)
from opentelemetry.sdk.metrics._internal.instrument import _Counter
from opentelemetry.sdk.metrics._internal.measurement import Measurement
from opentelemetry.sdk.metrics.export import (
    AggregationTemporality,
    InMemoryMetricReader,
)
from opentelemetry.sdk.metrics.view import DefaultAggregation, View


class TestHashAttributesDistinguishesTypes(unittest.TestCase):
    def test_bool_int_and_float_are_distinct(self):
        keys = [
            _hash_attributes({"k": True}),
            _hash_attributes({"k": 1}),
            _hash_attributes({"k": 1.0}),
        ]
        self.assertEqual(len(set(keys)), 3)

    def test_false_and_zero_are_distinct(self):
        self.assertNotEqual(_hash_attributes({"k": False}), _hash_attributes({"k": 0}))

    def test_none_and_the_string_none_are_distinct(self):
        self.assertNotEqual(_hash_attributes({"k": None}), _hash_attributes({"k": "None"}))

    def test_sequence_of_pairs_and_mapping_are_distinct(self):
        """A list of pairs must not hash like the equivalent mapping."""
        self.assertNotEqual(
            _hash_attributes({"k": (("x", 1),)}),
            _hash_attributes({"k": {"x": 1}}),
        )

    def test_nested_types_are_distinguished(self):
        self.assertNotEqual(_hash_attributes({"k": (True,)}), _hash_attributes({"k": (1,)}))

    def test_key_order_still_does_not_matter(self):
        """Ordering must remain irrelevant; this is the property that matters most."""
        self.assertEqual(
            _hash_attributes({"a": 1, "b": 2}),
            _hash_attributes({"b": 2, "a": 1}),
        )

    def test_equal_attributes_still_share_a_key(self):
        self.assertEqual(_hash_attributes({"a": "x"}), _hash_attributes({"a": "x"}))

    def test_result_is_hashable(self):
        key = _hash_attributes({"a": 1, "b": (1, 2), "c": {"d": None}})
        self.assertIsInstance(hash(key), int)

    def test_str_and_int_enums_hash_as_scalars_not_sequences(self):
        class _StrEnum(str, Enum):
            GET = "GET"

        class _IntEnum(int, Enum):
            OK = 200

        self.assertEqual(
            _hash_attributes({"method": _StrEnum.GET, "status": _IntEnum.OK}),
            _hash_attributes({"method": "GET", "status": 200}),
        )

    def test_bare_scalars_of_different_types_are_distinct(self):
        """str, int and bytes are stored without a type tag; they must still
        never collide with each other or with the tagged bool/float forms,
        at the top level and nested inside a sequence."""
        values = [1, "1", b"1", 1.0, True]
        self.assertEqual(len({_hash_attributes({"k": v}) for v in values}), len(values))
        self.assertEqual(len({_hash_attributes({"k": (v,)}) for v in values}), len(values))
        self.assertNotEqual(_hash_attributes({"k": (1, 2)}), _hash_attributes({"k": "(1, 2)"}))

    def test_scalar_subclasses_match_canonical_types_and_stay_distinct_from_bool_float(self):
        class _IntEnum(int, Enum):
            ONE = 1

        class _CustomBytes(bytes):
            pass

        class _CustomFloat(float):
            pass

        self.assertEqual(_hash_attributes({"k": _IntEnum.ONE}), _hash_attributes({"k": 1}))
        self.assertNotEqual(_hash_attributes({"k": _IntEnum.ONE}), _hash_attributes({"k": True}))
        self.assertNotEqual(_hash_attributes({"k": _IntEnum.ONE}), _hash_attributes({"k": 1.0}))
        self.assertEqual(_hash_attributes({"k": _CustomBytes(b"x")}), _hash_attributes({"k": b"x"}))
        self.assertEqual(_hash_attributes({"k": _CustomFloat(1.5)}), _hash_attributes({"k": 1.5}))

    def test_heterogeneous_mapping_keys_fallback_is_order_independent(self):
        self.assertEqual(
            _hash_attributes({"a": 1, 2: "b"}),
            _hash_attributes({2: "b", "a": 1}),
        )
        self.assertEqual(
            _hash_attributes({"a": 1, None: 2}),
            _hash_attributes({None: 2, "a": 1}),
        )


class TestHashedAttributesCache(unittest.TestCase):
    """An unfiltered view keys a stream on the full attribute set, so the key
    is computed once per ``Measurement`` and cached on it. A view with
    ``attribute_keys`` keys on a subset and must never reuse that cache."""

    # pylint: disable=protected-access

    _HASH = "opentelemetry.sdk.metrics._internal._view_instrument_match._hash_attributes"

    def setUp(self):
        self.instrument = _Counter("counter", Mock(), Mock())

    def _match(self, **view_kwargs):
        return _ViewInstrumentMatch(
            view=View(instrument_name="counter", **view_kwargs),
            instrument=self.instrument,
            instrument_class_aggregation={_Counter: DefaultAggregation()},
        )

    def _measurement(self, attributes):
        return Measurement(1, time_ns(), self.instrument, Context(), attributes)

    def test_unfiltered_views_hash_once_per_measurement(self):
        attributes = {"b": 2, "a": 1}
        measurement = self._measurement(attributes)
        self.assertIsNone(measurement._hashed_attributes)

        with patch(self._HASH, wraps=_hash_attributes) as hash_mock:
            self._match().consume_measurement(measurement)
            self._match(name="second").consume_measurement(measurement)

        self.assertEqual(hash_mock.call_count, 1)
        self.assertEqual(measurement._hashed_attributes, _hash_attributes(attributes))

    def test_filtered_view_keys_on_filtered_attributes_not_cached_key(self):
        attributes = {"keep": "x", "drop": "y"}
        measurement = self._measurement(attributes)
        unfiltered = self._match()
        filtered = self._match(name="filtered", attribute_keys={"keep"})

        unfiltered.consume_measurement(measurement)
        filtered.consume_measurement(measurement)

        self.assertEqual(list(unfiltered._attributes_aggregation), [_hash_attributes(attributes)])
        self.assertEqual(list(filtered._attributes_aggregation), [_hash_attributes({"keep": "x"})])
        unfiltered_points = list(unfiltered.collect(AggregationTemporality.CUMULATIVE, 0))
        filtered_points = list(filtered.collect(AggregationTemporality.CUMULATIVE, 0))
        self.assertEqual([dict(point.attributes) for point in unfiltered_points], [attributes])
        self.assertEqual([dict(point.attributes) for point in filtered_points], [{"keep": "x"}])

    def test_filtered_view_alone_does_not_populate_cache(self):
        measurement = self._measurement({"keep": "x", "drop": "y"})
        self._match(attribute_keys={"keep"}).consume_measurement(measurement)
        self.assertIsNone(measurement._hashed_attributes)

    def test_empty_and_none_attributes_skip_hashing(self):
        for attrs in (None, {}):
            measurement = self._measurement(attrs)
            with patch(self._HASH, wraps=_hash_attributes) as hash_mock:
                self._match().consume_measurement(measurement)
            self.assertEqual(hash_mock.call_count, 0)
            self.assertIsNone(measurement._hashed_attributes)

    def test_deferred_copy_isolates_caller_mutation_including_reset_on_collect(self):
        for reset_on_collect in (False, True):
            attributes = {"http.route": "/a", "status": 200}
            measurement = self._measurement(attributes)
            match = _ViewInstrumentMatch(
                view=View(instrument_name="counter"),
                instrument=self.instrument,
                instrument_class_aggregation={_Counter: DefaultAggregation()},
                reset_on_collect=reset_on_collect,
            )
            match.consume_measurement(measurement)
            attributes["status"] = 500
            temporality = AggregationTemporality.DELTA if reset_on_collect else AggregationTemporality.CUMULATIVE
            points = list(match.collect(temporality, 0))
            self.assertEqual([dict(p.attributes) for p in points], [{"http.route": "/a", "status": 200}])


class TestDistinctAttributeTypesProduceDistinctStreams(unittest.TestCase):
    def setUp(self):
        self.reader = InMemoryMetricReader()
        self.provider = MeterProvider(metric_readers=[self.reader])
        self.meter = self.provider.get_meter(__name__)

    def tearDown(self):
        self.provider.shutdown()

    def _data_points(self):
        data = self.reader.get_metrics_data()
        return data.resource_metrics[0].scope_metrics[0].metrics[0].data.data_points

    def test_counter_keeps_bool_int_and_float_apart(self):
        counter = self.meter.create_counter("counter")
        counter.add(1, {"k": True})
        counter.add(1, {"k": 1})
        counter.add(1, {"k": 1.0})

        points = self._data_points()
        self.assertEqual(len(points), 3)
        self.assertEqual([p.value for p in points], [1, 1, 1])
        self.assertEqual(
            sorted(type(dict(p.attributes)["k"]).__name__ for p in points),
            ["bool", "float", "int"],
        )

    def test_histogram_keeps_false_and_zero_apart(self):
        histogram = self.meter.create_histogram("histogram")
        histogram.record(1, {"flag": False})
        histogram.record(2, {"flag": 0})

        points = self._data_points()
        self.assertEqual(len(points), 2)
        self.assertEqual(
            sorted(type(dict(p.attributes)["flag"]).__name__ for p in points),
            ["bool", "int"],
        )

    def test_same_attributes_still_aggregate_together(self):
        counter = self.meter.create_counter("counter")
        counter.add(1, {"k": "same"})
        counter.add(1, {"k": "same"})

        points = self._data_points()
        self.assertEqual(len(points), 1)
        self.assertEqual(points[0].value, 2)

    def test_int_and_str_enum_subclasses_share_stream_with_plain_values(self):
        class _StrMethod(str, Enum):
            GET = "GET"

        class _IntStatus(int, Enum):
            OK = 200

        class _Flags(IntFlag):
            READ = 1

        counter = self.meter.create_counter("requests")
        counter.add(1, {"method": _StrMethod.GET, "status": _IntStatus.OK, "flag": _Flags.READ})
        counter.add(1, {"method": "GET", "status": 200, "flag": 1})

        points = self._data_points()
        self.assertEqual(len(points), 1)
        self.assertEqual(points[0].value, 2)
