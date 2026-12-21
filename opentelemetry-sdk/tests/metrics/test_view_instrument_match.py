# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

# pylint: disable=protected-access,too-many-lines
from __future__ import annotations

from collections.abc import Callable, Sequence
from time import time_ns
from unittest import TestCase
from unittest.mock import MagicMock, Mock, patch

from opentelemetry.context import Context
from opentelemetry.metrics._internal.instrument import _HistogramAdvisory, _InstrumentAdvisory
from opentelemetry.sdk.metrics._internal._view_instrument_match import (
    _hash_attributes,
    _ViewInstrumentMatch,
)
from opentelemetry.sdk.metrics._internal.aggregation import (
    _Aggregation,
    _DropAggregation,
    _ExplicitBucketHistogramAggregation,
    _LastValueAggregation,
)
from opentelemetry.sdk.metrics._internal.exemplar import (
    AlignedHistogramBucketExemplarReservoir,
    ExemplarReservoirBuilder,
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
from opentelemetry.sdk.metrics._internal.sdk_configuration import (
    SdkConfiguration,
)
from opentelemetry.sdk.metrics._internal.view import _default_reservoir_factory
from opentelemetry.sdk.metrics.export import AggregationTemporality
from opentelemetry.sdk.metrics.view import (
    DefaultAggregation,
    DropAggregation,
    LastValueAggregation,
    View,
)


def generalized_reservoir_factory(
    size: int = 1, boundaries: Sequence[float] | None = None
) -> Callable[[type[_Aggregation]], ExemplarReservoirBuilder]:
    def factory(
        aggregation_type: type[_Aggregation],
    ) -> ExemplarReservoirBuilder:
        if issubclass(aggregation_type, _ExplicitBucketHistogramAggregation):
            return lambda **kwargs: AlignedHistogramBucketExemplarReservoir(
                boundaries=boundaries or [],
                **{k: v for k, v in kwargs.items() if k != "boundaries"},
            )

        return lambda **kwargs: SimpleFixedSizeExemplarReservoir(
            size=size,
            **{k: v for k, v in kwargs.items() if k != "size"},
        )

    return factory


class Test_ViewInstrumentMatch(TestCase):  # pylint: disable=invalid-name
    @classmethod
    def setUpClass(cls):
        cls.mock_aggregation_factory = Mock()
        cls.mock_created_aggregation = cls.mock_aggregation_factory._create_aggregation()
        cls.mock_resource = Mock()
        cls.mock_instrumentation_scope = Mock()
        cls.sdk_configuration = SdkConfiguration(
            exemplar_filter=Mock(),
            resource=cls.mock_resource,
            views=[],
        )

    def test_consume_measurement_with_exclude_attribute_keys(self):
        test_cases = [
            {
                "name": "excluded attribute removed",
                "exclude_attribute_keys": {"f"},
                "measurement_attributes": {"c": "d", "f": "g"},
                "expected_attributes": {"c": "d"},
            },
            {
                "name": "star is literal",
                "exclude_attribute_keys": {"k8s.*"},
                "measurement_attributes": {
                    "k8s.*": "literal",
                    "k8s.node": "node1",
                    "k8s.cluster": "cluster1",
                },
                "expected_attributes": {
                    "k8s.node": "node1",
                    "k8s.cluster": "cluster1",
                },
            },
            {
                "name": "question mark is literal",
                "exclude_attribute_keys": {"node?"},
                "measurement_attributes": {
                    "node?": "literal",
                    "node1": "a",
                    "node2": "b",
                },
                "expected_attributes": {"node1": "a", "node2": "b"},
            },
            {
                "name": "empty exclusion preserves attributes",
                "exclude_attribute_keys": set(),
                "measurement_attributes": {"region": "us", "service.name": "svc"},
                "expected_attributes": {"region": "us", "service.name": "svc"},
            },
            {
                "name": "bracketed exclusion is literal",
                "exclude_attribute_keys": {"header[0]"},
                "measurement_attributes": {"header[0]": "remove", "header0": "keep"},
                "expected_attributes": {"header0": "keep"},
            },
            {
                "name": "none attributes become empty attributes",
                "exclude_attribute_keys": {"f"},
                "measurement_attributes": None,
                "expected_attributes": {},
            },
        ]

        for case in test_cases:
            with self.subTest(case=case["name"]):
                instrument = Mock(name="instrument1")
                instrument.instrumentation_scope = self.mock_instrumentation_scope
                view_instrument_match = _ViewInstrumentMatch(
                    view=View(
                        instrument_name="instrument1",
                        name="name",
                        aggregation=self.mock_aggregation_factory,
                        exclude_attribute_keys=case["exclude_attribute_keys"],
                    ),
                    instrument=instrument,
                    instrument_class_aggregation=MagicMock(**{"__getitem__.return_value": DefaultAggregation()}),
                )
                view_instrument_match.consume_measurement(
                    Measurement(
                        value=0,
                        time_unix_nano=time_ns(),
                        instrument=instrument,
                        context=Context(),
                        attributes=case["measurement_attributes"],
                    )
                )
                self.assertEqual(
                    view_instrument_match._attributes_aggregation,
                    {_hash_attributes(case["expected_attributes"]): self.mock_created_aggregation},
                )

    def test_consume_measurement_without_filter_preserves_attributes(self):
        instrument = Mock(name="instrument1")
        instrument.instrumentation_scope = self.mock_instrumentation_scope
        view_instrument_match = _ViewInstrumentMatch(
            view=View(
                instrument_name="instrument1",
                name="name",
                aggregation=self.mock_aggregation_factory,
            ),
            instrument=instrument,
            instrument_class_aggregation=MagicMock(**{"__getitem__.return_value": DefaultAggregation()}),
        )

        for region in ("us", "eu"):
            view_instrument_match.consume_measurement(
                Measurement(
                    value=1,
                    time_unix_nano=time_ns(),
                    instrument=instrument,
                    context=Context(),
                    attributes={"region": region},
                )
            )

        self.assertEqual(
            set(view_instrument_match._attributes_aggregation),
            {
                _hash_attributes({"region": "us"}),
                _hash_attributes({"region": "eu"}),
            },
        )

    def test_consume_measurement_applies_exclusion_after_inclusion(self):
        instrument = Mock(name="instrument1")
        instrument.instrumentation_scope = self.mock_instrumentation_scope
        view_instrument_match = _ViewInstrumentMatch(
            view=View(
                instrument_name="instrument1",
                name="name",
                aggregation=self.mock_aggregation_factory,
                attribute_keys={"region", "host"},
                exclude_attribute_keys={"region"},
            ),
            instrument=instrument,
            instrument_class_aggregation=MagicMock(**{"__getitem__.return_value": DefaultAggregation()}),
        )
        view_instrument_match.consume_measurement(
            Measurement(
                value=1,
                time_unix_nano=time_ns(),
                instrument=instrument,
                context=Context(),
                attributes={"region": "us", "host": "server1", "zone": "z1"},
            )
        )
        self.assertEqual(
            view_instrument_match._attributes_aggregation,
            {_hash_attributes({"host": "server1"}): self.mock_created_aggregation},
        )

    def test_consume_measurement_bracketed_inclusion_is_literal(self):
        instrument = Mock(name="instrument1")
        instrument.instrumentation_scope = self.mock_instrumentation_scope
        view_instrument_match = _ViewInstrumentMatch(
            view=View(
                instrument_name="instrument1",
                name="name",
                aggregation=self.mock_aggregation_factory,
                attribute_keys={"header[0]"},
            ),
            instrument=instrument,
            instrument_class_aggregation=MagicMock(**{"__getitem__.return_value": DefaultAggregation()}),
        )
        view_instrument_match.consume_measurement(
            Measurement(
                value=1,
                time_unix_nano=time_ns(),
                instrument=instrument,
                context=Context(),
                attributes={"header[0]": "literal", "header0": "lookalike"},
            )
        )
        self.assertEqual(
            view_instrument_match._attributes_aggregation,
            {_hash_attributes({"header[0]": "literal"}): self.mock_created_aggregation},
        )

    def test_consume_measurement(self):
        instrument1 = Mock(name="instrument1")
        instrument1.instrumentation_scope = self.mock_instrumentation_scope
        view_instrument_match = _ViewInstrumentMatch(
            view=View(
                instrument_name="instrument1",
                name="name",
                aggregation=self.mock_aggregation_factory,
                attribute_keys={"a", "c"},
            ),
            instrument=instrument1,
            instrument_class_aggregation=MagicMock(**{"__getitem__.return_value": DefaultAggregation()}),
        )

        view_instrument_match.consume_measurement(
            Measurement(
                value=0,
                time_unix_nano=time_ns(),
                instrument=instrument1,
                context=Context(),
                attributes={"c": "d", "f": "g"},
            )
        )
        self.assertEqual(
            view_instrument_match._attributes_aggregation,
            {_hash_attributes({"c": "d"}): self.mock_created_aggregation},
        )

        view_instrument_match.consume_measurement(
            Measurement(
                value=0,
                time_unix_nano=time_ns(),
                instrument=instrument1,
                context=Context(),
                attributes={"w": "x", "y": "z"},
            )
        )

        self.assertEqual(
            view_instrument_match._attributes_aggregation,
            {
                _hash_attributes({}): self.mock_created_aggregation,
                _hash_attributes({"c": "d"}): self.mock_created_aggregation,
            },
        )

        # wildcard attribute_keys should match multiple attributes
        view_instrument_match = _ViewInstrumentMatch(
            view=View(
                instrument_name="instrument1",
                name="name",
                aggregation=self.mock_aggregation_factory,
                attribute_keys={"k8s.node", "k8s.cluster"},
            ),
            instrument=instrument1,
            instrument_class_aggregation=MagicMock(**{"__getitem__.return_value": DefaultAggregation()}),
        )

        view_instrument_match.consume_measurement(
            Measurement(
                value=0,
                time_unix_nano=time_ns(),
                instrument=instrument1,
                context=Context(),
                attributes={
                    "k8s.node": "node1",
                    "k8s.cluster": "cluster1",
                    "service.name": "svc",
                },
            )
        )

        self.assertEqual(
            view_instrument_match._attributes_aggregation,
            {
                _hash_attributes(
                    {
                        "k8s.node": "node1",
                        "k8s.cluster": "cluster1",
                    }
                ): self.mock_created_aggregation,
            },
        )

        # setup new instrument match without `attribute_keys` set, defaults to keeping
        # all attributes.
        view_instrument_match = _ViewInstrumentMatch(
            view=View(
                instrument_name="instrument1",
                name="name",
                aggregation=self.mock_aggregation_factory,
            ),
            instrument=instrument1,
            instrument_class_aggregation=MagicMock(**{"__getitem__.return_value": DefaultAggregation()}),
        )

        view_instrument_match.consume_measurement(
            Measurement(
                value=0,
                time_unix_nano=time_ns(),
                instrument=instrument1,
                context=Context(),
                attributes={"c": "d", "f": "g"},
            )
        )
        self.assertEqual(
            view_instrument_match._attributes_aggregation,
            {_hash_attributes({"c": "d", "f": "g"}): self.mock_created_aggregation},
        )

        # empty set attribute_keys will drop all attributes and aggregate
        # everything together
        view_instrument_match = _ViewInstrumentMatch(
            view=View(
                instrument_name="instrument1",
                name="name",
                aggregation=self.mock_aggregation_factory,
                attribute_keys={},
            ),
            instrument=instrument1,
            instrument_class_aggregation=MagicMock(**{"__getitem__.return_value": DefaultAggregation()}),
        )
        view_instrument_match.consume_measurement(
            Measurement(
                value=0,
                time_unix_nano=time_ns(),
                instrument=instrument1,
                context=Context(),
                attributes={"a": 1, "b": 2},
            )
        )
        self.assertEqual(
            view_instrument_match._attributes_aggregation,
            {_hash_attributes({}): self.mock_created_aggregation},
        )

        # Test that a drop aggregation short-circuits without creating
        # per-attribute aggregations.
        drop_aggregation = DropAggregation()

        view_instrument_match = _ViewInstrumentMatch(
            view=View(
                instrument_name="instrument1",
                name="name",
                aggregation=drop_aggregation,
                attribute_keys={},
            ),
            instrument=instrument1,
            instrument_class_aggregation=MagicMock(**{"__getitem__.return_value": DefaultAggregation()}),
        )
        self.assertIsInstance(view_instrument_match._aggregation, _DropAggregation)
        view_instrument_match.consume_measurement(
            Measurement(
                value=0,
                time_unix_nano=time_ns(),
                instrument=instrument1,
                context=Context(),
                attributes=None,
            )
        )
        self.assertEqual(view_instrument_match._attributes_aggregation, {})
        self.assertIsNone(view_instrument_match.collect(AggregationTemporality.CUMULATIVE, 0))

    def test_attributes_advisory(self):
        for instrument_class in (
            _Counter,
            _UpDownCounter,
            _Histogram,
            _Gauge,
            _ObservableCounter,
            _ObservableUpDownCounter,
            _ObservableGauge,
        ):
            for view_attribute_keys, advisory_attributes, expected_attributes in (
                (None, {"a"}, {"a": 1}),
                (None, None, {"a": 1, "b": 2}),
                (None, (), {}),
                ({"b"}, {"a"}, {"b": 2}),
                (set(), {"a"}, {}),
            ):
                with self.subTest(
                    instrument_class=instrument_class,
                    view_attribute_keys=view_attribute_keys,
                    advisory_attributes=advisory_attributes,
                ):
                    advisory_class = _HistogramAdvisory if instrument_class is _Histogram else _InstrumentAdvisory
                    instrument = instrument_class(
                        "instrument",
                        self.mock_instrumentation_scope,
                        Mock(),
                        _advisory=advisory_class(
                            attributes=None if advisory_attributes is None else frozenset(advisory_attributes)
                        ),
                    )
                    view_instrument_match = _ViewInstrumentMatch(
                        view=View(
                            instrument_name="instrument",
                            name="name",
                            aggregation=Mock(),
                            attribute_keys=view_attribute_keys,
                        ),
                        instrument=instrument,
                        instrument_class_aggregation=MagicMock(**{"__getitem__.return_value": DefaultAggregation()}),
                    )

                    view_instrument_match.consume_measurement(
                        Measurement(
                            value=0,
                            time_unix_nano=time_ns(),
                            instrument=instrument,
                            context=Context(),
                            attributes={"a": 1, "b": 2},
                        )
                    )

                    self.assertEqual(
                        list(view_instrument_match._attributes_aggregation),
                        [_hash_attributes(expected_attributes)],
                    )

    def test_attributes_advisory_missing(self):
        instrument = Mock(name="instrument")
        instrument.instrumentation_scope = self.mock_instrumentation_scope
        view_instrument_match = _ViewInstrumentMatch(
            view=View(
                instrument_name="instrument",
                name="name",
                aggregation=Mock(),
            ),
            instrument=instrument,
            instrument_class_aggregation=MagicMock(**{"__getitem__.return_value": DefaultAggregation()}),
        )

        view_instrument_match.consume_measurement(
            Measurement(
                value=0,
                time_unix_nano=time_ns(),
                instrument=instrument,
                context=Context(),
                attributes={"a": 1, "b": 2},
            )
        )

        self.assertEqual(
            list(view_instrument_match._attributes_aggregation),
            [_hash_attributes({"a": 1, "b": 2})],
        )

    def test_disabled_stream_uses_drop_aggregation(self):
        cases = (
            (
                "view_enabled_false",
                View(instrument_name="instrument", _enabled=False),
                _Counter(
                    name="instrument",
                    instrumentation_scope=Mock(),
                    measurement_consumer=Mock(),
                ),
            ),
            (
                "opt_in_default_disabled",
                View(instrument_name="instrument"),
                _Counter(
                    name="instrument",
                    instrumentation_scope=Mock(),
                    measurement_consumer=Mock(),
                    _advisory=_InstrumentAdvisory(opt_in=True),
                ),
            ),
        )
        for case_name, view, instrument in cases:
            with self.subTest(case=case_name):
                match = _ViewInstrumentMatch(
                    view=view,
                    instrument=instrument,
                    instrument_class_aggregation={_Counter: DefaultAggregation()},
                )
                self.assertIsInstance(match._aggregation, _DropAggregation)

                for idx in range(5):
                    match.consume_measurement(
                        Measurement(
                            value=1,
                            time_unix_nano=time_ns(),
                            instrument=instrument,
                            context=Context(),
                            attributes={"key": f"val_{idx}"},
                        )
                    )

                self.assertEqual(match._attributes_aggregation, {})
                self.assertIsNone(match.collect(AggregationTemporality.CUMULATIVE, 0))
                self.assertIsNone(match.collect(AggregationTemporality.DELTA, 0))

    def test_collect(self):
        instrument1 = _Counter(
            "instrument1",
            Mock(),
            Mock(),
            description="description",
            unit="unit",
        )
        instrument1.instrumentation_scope = self.mock_instrumentation_scope
        view_instrument_match = _ViewInstrumentMatch(
            view=View(
                instrument_name="instrument1",
                name="name",
                aggregation=DefaultAggregation(),
                attribute_keys={"a", "c"},
            ),
            instrument=instrument1,
            instrument_class_aggregation=MagicMock(**{"__getitem__.return_value": DefaultAggregation()}),
        )

        view_instrument_match.consume_measurement(
            Measurement(
                value=0,
                time_unix_nano=time_ns(),
                instrument=Mock(name="instrument1"),
                context=Context(),
                attributes={"c": "d", "f": "g"},
            )
        )

        number_data_points = view_instrument_match.collect(AggregationTemporality.CUMULATIVE, 0)
        number_data_points = list(number_data_points)
        self.assertEqual(len(number_data_points), 1)

        number_data_point = number_data_points[0]

        self.assertEqual(number_data_point.attributes, {"c": "d"})
        self.assertEqual(number_data_point.value, 0)

    def test_consume_measurement_attributes_are_copied(self):
        """Mutating the attributes dict after recording must not affect stored data points."""
        # Note mutating mutable objects in the attributes dict will still cause issues,
        # as they are not deep copied.
        instrument1 = _Counter(
            "instrument1",
            Mock(),
            Mock(),
            description="description",
            unit="unit",
        )
        instrument1.instrumentation_scope = self.mock_instrumentation_scope
        view_instrument_match = _ViewInstrumentMatch(
            view=View(
                instrument_name="instrument1",
                name="name",
                aggregation=DefaultAggregation(),
            ),
            instrument=instrument1,
            instrument_class_aggregation=MagicMock(**{"__getitem__.return_value": DefaultAggregation()}),
        )

        attributes = {"key": "original"}
        view_instrument_match.consume_measurement(
            Measurement(
                value=1,
                time_unix_nano=time_ns(),
                instrument=instrument1,
                context=Context(),
                attributes=attributes,
            )
        )

        # Mutate the original dict after recording
        attributes["key"] = "mutated"
        number_data_points = view_instrument_match.collect(AggregationTemporality.CUMULATIVE, 0)
        number_data_points = list(number_data_points)
        self.assertEqual(len(number_data_points), 1)
        self.assertEqual(
            number_data_points[0].attributes,
            {"key": "original"},
        )

    @patch(
        "opentelemetry.sdk.metrics._internal._view_instrument_match.time_ns",
        side_effect=[0, 1, 2],
    )
    def test_collect_resets_start_time_unix_nano(self, mock_time_ns):
        instrument = Mock(name="instrument")
        instrument.instrumentation_scope = self.mock_instrumentation_scope
        view_instrument_match = _ViewInstrumentMatch(
            view=View(
                instrument_name="instrument",
                name="name",
                aggregation=self.mock_aggregation_factory,
            ),
            instrument=instrument,
            instrument_class_aggregation=MagicMock(**{"__getitem__.return_value": DefaultAggregation()}),
        )
        start_time_unix_nano = 0
        self.assertEqual(mock_time_ns.call_count, 0)

        # +1 call to _create_aggregation
        view_instrument_match.consume_measurement(
            Measurement(
                value=0,
                time_unix_nano=time_ns(),
                instrument=instrument,
                attributes={"foo": "bar0"},
                context=Context(),
            )
        )
        view_instrument_match._view._aggregation._create_aggregation.assert_called_with(
            instrument,
            {"foo": "bar0"},
            _default_reservoir_factory,
            start_time_unix_nano,
        )
        collection_start_time_unix_nano = time_ns()
        collected_data_points = view_instrument_match.collect(
            AggregationTemporality.CUMULATIVE, collection_start_time_unix_nano
        )
        self.assertIsNotNone(collected_data_points)
        self.assertEqual(len(collected_data_points), 1)

        # +1 call to _create_aggregation
        view_instrument_match.consume_measurement(
            Measurement(
                value=0,
                time_unix_nano=time_ns(),
                instrument=instrument,
                attributes={"foo": "bar1"},
                context=Context(),
            )
        )
        view_instrument_match._view._aggregation._create_aggregation.assert_called_with(
            instrument, {"foo": "bar1"}, _default_reservoir_factory, 1
        )
        collection_start_time_unix_nano = time_ns()
        collected_data_points = view_instrument_match.collect(
            AggregationTemporality.CUMULATIVE, collection_start_time_unix_nano
        )
        self.assertIsNotNone(collected_data_points)
        self.assertEqual(len(collected_data_points), 2)
        collected_data_points = view_instrument_match.collect(
            AggregationTemporality.CUMULATIVE, collection_start_time_unix_nano
        )
        # +1 call to create_aggregation
        view_instrument_match.consume_measurement(
            Measurement(
                value=0,
                time_unix_nano=time_ns(),
                instrument=instrument,
                attributes={"foo": "bar"},
                context=Context(),
            )
        )
        view_instrument_match._view._aggregation._create_aggregation.assert_called_with(
            instrument, {"foo": "bar"}, _default_reservoir_factory, 2
        )
        # No new calls to _create_aggregation because attributes remain the same
        view_instrument_match.consume_measurement(
            Measurement(
                value=0,
                time_unix_nano=time_ns(),
                instrument=instrument,
                attributes={"foo": "bar"},
                context=Context(),
            )
        )
        view_instrument_match.consume_measurement(
            Measurement(
                value=0,
                time_unix_nano=time_ns(),
                instrument=instrument,
                attributes={"foo": "bar"},
                context=Context(),
            )
        )
        # In total we have 5 calls for _create_aggregation
        # 1 from the _ViewInstrumentMatch initialization and 4
        # from the consume_measurement calls with different attributes
        self.assertEqual(
            view_instrument_match._view._aggregation._create_aggregation.call_count,
            5,
        )

    def test_data_point_check(self):
        instrument1 = _Counter(
            "instrument1",
            Mock(),
            Mock(),
            description="description",
            unit="unit",
        )
        instrument1.instrumentation_scope = self.mock_instrumentation_scope

        view_instrument_match = _ViewInstrumentMatch(
            view=View(
                instrument_name="instrument1",
                name="name",
                aggregation=DefaultAggregation(),
            ),
            instrument=instrument1,
            instrument_class_aggregation=MagicMock(
                **{
                    "__getitem__.return_value": Mock(
                        **{
                            "_create_aggregation.return_value": Mock(
                                **{
                                    "collect.side_effect": [
                                        Mock(),
                                        Mock(),
                                        None,
                                        Mock(),
                                    ]
                                }
                            )
                        }
                    )
                }
            ),
        )

        view_instrument_match.consume_measurement(
            Measurement(
                value=0,
                time_unix_nano=time_ns(),
                instrument=Mock(name="instrument1"),
                context=Context(),
                attributes={"c": "d", "f": "g"},
            )
        )
        view_instrument_match.consume_measurement(
            Measurement(
                value=0,
                time_unix_nano=time_ns(),
                instrument=Mock(name="instrument1"),
                context=Context(),
                attributes={"h": "i", "j": "k"},
            )
        )
        view_instrument_match.consume_measurement(
            Measurement(
                value=0,
                time_unix_nano=time_ns(),
                instrument=Mock(name="instrument1"),
                context=Context(),
                attributes={"l": "m", "n": "o"},
            )
        )
        view_instrument_match.consume_measurement(
            Measurement(
                value=0,
                time_unix_nano=time_ns(),
                instrument=Mock(name="instrument1"),
                context=Context(),
                attributes={"p": "q", "r": "s"},
            )
        )

        result = view_instrument_match.collect(AggregationTemporality.CUMULATIVE, 0)

        self.assertEqual(len(list(result)), 3)

    def test_setting_aggregation(self):
        instrument1 = _Counter(
            name="instrument1",
            instrumentation_scope=Mock(),
            measurement_consumer=Mock(),
            description="description",
            unit="unit",
        )
        instrument1.instrumentation_scope = self.mock_instrumentation_scope
        view_instrument_match = _ViewInstrumentMatch(
            view=View(
                instrument_name="instrument1",
                name="name",
                aggregation=DefaultAggregation(),
                attribute_keys={"a", "c"},
            ),
            instrument=instrument1,
            instrument_class_aggregation={_Counter: LastValueAggregation()},
        )

        view_instrument_match.consume_measurement(
            Measurement(
                value=0,
                time_unix_nano=time_ns(),
                instrument=Mock(name="instrument1"),
                context=Context(),
                attributes={"c": "d", "f": "g"},
            )
        )

        self.assertIsInstance(
            view_instrument_match._attributes_aggregation[_hash_attributes({"c": "d"})],
            _LastValueAggregation,
        )

    def test_hash_attributes_works_as_stable_hash_key(self):
        attributes = {
            "a": [1, 2],
            "b": [2, 1],
            "c": b"1234asf",
            "d": 1.2324124,
            "e": -2.32323124,
            "f": {1: 2, 2: (1, 2, 3), 3: "a", 4: "bc"},
        }
        self.assertEqual(
            _hash_attributes(attributes),
            _hash_attributes(attributes),
        )

        self.assertNotEqual(
            _hash_attributes({"1": (1, "2", 3, "4")}),
            _hash_attributes({"1": ("1", 2, "3", 4)}),
        )

    def test_hash_attributes_stable_hash_key_order_independence(self):
        attrs1 = {"b": 2, "a": 1, "c": 3}
        attrs2 = {"a": 1, "c": 3, "b": 2}
        self.assertEqual(
            _hash_attributes(attrs1),
            _hash_attributes(attrs2),
        )

        nested1 = {"root": {"z": (3, 2, 1), "x": "val", "y": b"bytes_data"}}
        nested2 = {"root": {"y": b"bytes_data", "z": (3, 2, 1), "x": "val"}}
        self.assertEqual(
            _hash_attributes(nested1),
            _hash_attributes(nested2),
        )

    def test_hash_attributes_stable_hash_with_tuples_and_nested_dicts(self):
        complex_attrs_a = {
            "service": {"name": "test-svc", "version": "1.0"},
            "tags": ("prod", "us-east-1"),
            "endpoints": (
                {"host": "a.com", "port": 80},
                {"host": "b.com", "port": 443},
            ),
            "payload": b"binary-content",
        }
        complex_attrs_b = {
            "payload": b"binary-content",
            "endpoints": (
                {"port": 80, "host": "a.com"},
                {"port": 443, "host": "b.com"},
            ),
            "service": {"version": "1.0", "name": "test-svc"},
            "tags": ("prod", "us-east-1"),
        }
        self.assertEqual(
            _hash_attributes(complex_attrs_a),
            _hash_attributes(complex_attrs_b),
        )

    def test_hash_attributes_tuple_and_list_equivalence(self):
        attrs_tuple = {"values": (1, 2, 3), "nested": {"items": ("a", "b")}}
        attrs_list = {"values": [1, 2, 3], "nested": {"items": ["a", "b"]}}
        self.assertEqual(
            _hash_attributes(attrs_tuple),
            _hash_attributes(attrs_list),
        )

    def test_consume_measurement_with_non_string_keys(self):
        instrument1 = _Counter(
            name="instrument1",
            instrumentation_scope=Mock(),
            measurement_consumer=Mock(),
            description="description",
            unit="unit",
        )
        instrument1.instrumentation_scope = self.mock_instrumentation_scope
        view_instrument_match = _ViewInstrumentMatch(
            view=View(
                instrument_name="instrument1",
                name="name",
                aggregation=DefaultAggregation(),
            ),
            instrument=instrument1,
            instrument_class_aggregation={_Counter: LastValueAggregation()},
        )

        attributes = {"c": 1, 22: 3, (1,): 2}

        measurement = Measurement(
            value=0,
            time_unix_nano=time_ns(),
            instrument=Mock(name="instrument1"),
            context=Context(),
            attributes=attributes,
        )
        view_instrument_match.consume_measurement(measurement)
        self.assertEqual(
            measurement.attributes,
            {"c": 1, "22": 3, "(1,)": 2},
        )
        self.assertIn(
            _hash_attributes(measurement.attributes),
            view_instrument_match._attributes_aggregation,
        )

    def test_consume_measurement_stable_hash_key_order(self):
        instrument1 = _Counter(
            "instrument1",
            Mock(),
            Mock(),
            description="description",
            unit="unit",
        )
        instrument1.instrumentation_scope = self.mock_instrumentation_scope
        view_instrument_match = _ViewInstrumentMatch(
            view=View(
                instrument_name="instrument1",
                name="name",
                aggregation=DefaultAggregation(),
            ),
            instrument=instrument1,
            instrument_class_aggregation=MagicMock(**{"__getitem__.return_value": DefaultAggregation()}),
        )

        attrs1 = {
            "service": {"version": "1.0", "name": "app"},
            "tags": ("prod", "v1"),
            "region": "us-east-1",
        }
        attrs2 = {
            "region": "us-east-1",
            "tags": ("prod", "v1"),
            "service": {"name": "app", "version": "1.0"},
        }
        view_instrument_match.consume_measurement(
            Measurement(
                value=1,
                time_unix_nano=time_ns(),
                instrument=instrument1,
                context=Context(),
                attributes=attrs1,
            )
        )
        view_instrument_match.consume_measurement(
            Measurement(
                value=2,
                time_unix_nano=time_ns(),
                instrument=instrument1,
                context=Context(),
                attributes=attrs2,
            )
        )

        self.assertEqual(len(view_instrument_match._attributes_aggregation), 1)
        expected_key = _hash_attributes(attrs1)
        self.assertIn(expected_key, view_instrument_match._attributes_aggregation)


class TestSimpleFixedSizeExemplarReservoir(TestCase):
    def test_consume_measurement_with_custom_reservoir_factory(self):
        simple_fixed_size_factory = generalized_reservoir_factory(size=10)

        # Create an instance of _Counter
        instrument1 = _Counter(
            name="instrument1",
            instrumentation_scope=None,
            measurement_consumer=None,
            description="description",
            unit="unit",
        )

        view_instrument_match = _ViewInstrumentMatch(
            view=View(
                instrument_name="instrument1",
                name="name",
                aggregation=DefaultAggregation(),
                exemplar_reservoir_factory=simple_fixed_size_factory,
            ),
            instrument=instrument1,
            instrument_class_aggregation={_Counter: DefaultAggregation()},
        )

        # Consume measurements with the same attributes to ensure aggregation
        view_instrument_match.consume_measurement(
            Measurement(
                value=2.0,
                time_unix_nano=time_ns(),
                instrument=instrument1,
                context=Context(),
                attributes={"attribute1": "value1"},
            )
        )

        view_instrument_match.consume_measurement(
            Measurement(
                value=4.0,
                time_unix_nano=time_ns(),
                instrument=instrument1,
                context=Context(),
                attributes={"attribute2": "value2"},
            )
        )

        view_instrument_match.consume_measurement(
            Measurement(
                value=5.0,
                time_unix_nano=time_ns(),
                instrument=instrument1,
                context=Context(),
                attributes={"attribute2": "value2"},
            )
        )

        data_points = list(view_instrument_match.collect(AggregationTemporality.CUMULATIVE, 0))

        # Ensure only one data point is collected
        self.assertEqual(len(data_points), 2)

        # Verify that exemplars have been correctly stored and collected
        self.assertEqual(len(data_points[0].exemplars), 1)
        self.assertEqual(len(data_points[1].exemplars), 2)

        self.assertEqual(data_points[0].exemplars[0].value, 2.0)
        self.assertEqual(data_points[1].exemplars[0].value, 4.0)
        self.assertEqual(data_points[1].exemplars[1].value, 5.0)

    def test_consume_measurement_with_exemplars(self):
        # Create an instance of _Counter
        instrument1 = _Counter(
            name="instrument1",
            instrumentation_scope=None,  # No mock, set to None or actual scope if available
            measurement_consumer=None,  # No mock, set to None or actual consumer if available
            description="description",
            unit="unit",
        )

        view_instrument_match = _ViewInstrumentMatch(
            view=View(
                instrument_name="instrument1",
                name="name",
                aggregation=DefaultAggregation(),
            ),
            instrument=instrument1,
            instrument_class_aggregation={_Counter: DefaultAggregation()},
        )

        # Consume measurements with the same attributes to ensure aggregation
        view_instrument_match.consume_measurement(
            Measurement(
                value=4.0,
                time_unix_nano=time_ns(),
                instrument=instrument1,
                context=Context(),
                attributes={"attribute2": "value2"},
            )
        )

        view_instrument_match.consume_measurement(
            Measurement(
                value=5.0,
                time_unix_nano=time_ns(),
                instrument=instrument1,
                context=Context(),
                attributes={"attribute2": "value2"},
            )
        )

        # Collect the data points
        data_points = list(view_instrument_match.collect(AggregationTemporality.CUMULATIVE, 0))

        # Ensure only one data point is collected
        self.assertEqual(len(data_points), 1)

        # Verify that exemplars have been correctly stored and collected
        # As the default reservoir as only one bucket, it will retain
        # either one of the measurements based on random selection
        self.assertEqual(len(data_points[0].exemplars), 1)

        self.assertIn(data_points[0].exemplars[0].value, [4.0, 5.0])

    def test_consume_measurement_with_exemplars_and_view_attributes_filter(
        self,
    ):
        value = 22
        # Create an instance of _Counter
        instrument1 = _Counter(
            name="instrument1",
            instrumentation_scope=None,  # No mock, set to None or actual scope if available
            measurement_consumer=None,  # No mock, set to None or actual consumer if available
        )

        view_instrument_match = _ViewInstrumentMatch(
            view=View(
                instrument_name="instrument1",
                name="name",
                attribute_keys={"X", "Y"},
            ),
            instrument=instrument1,
            instrument_class_aggregation={_Counter: DefaultAggregation()},
        )

        view_instrument_match.consume_measurement(
            Measurement(
                value=value,
                time_unix_nano=time_ns(),
                instrument=instrument1,
                context=Context(),
                attributes={"X": "x-value", "Y": "y-value", "Z": "z-value"},
            )
        )

        # Collect the data points
        data_points = list(view_instrument_match.collect(AggregationTemporality.CUMULATIVE, 0))

        # Ensure only one data point is collected
        self.assertEqual(len(data_points), 1)

        # Verify that exemplars have been correctly stored and collected
        self.assertEqual(len(data_points[0].exemplars), 1)

        # Check the exemplar has the dropped attribute
        exemplar = list(data_points[0].exemplars)[0]
        self.assertEqual(exemplar.value, value)
        self.assertDictEqual(exemplar.filtered_attributes, {"Z": "z-value"})


class TestAlignedHistogramBucketExemplarReservoir(TestCase):
    def test_consume_measurement_with_custom_reservoir_factory(self):
        # Custom factory for AlignedHistogramBucketExemplarReservoir with specific boundaries
        histogram_reservoir_factory = generalized_reservoir_factory(boundaries=[0, 5, 10, 25])

        # Create an instance of _Histogram
        instrument1 = _Histogram(
            name="instrument1",
            instrumentation_scope=None,
            measurement_consumer=None,
            description="description",
            unit="unit",
        )

        view_instrument_match = _ViewInstrumentMatch(
            view=View(
                instrument_name="instrument1",
                name="name",
                aggregation=DefaultAggregation(),
                exemplar_reservoir_factory=histogram_reservoir_factory,
            ),
            instrument=instrument1,
            instrument_class_aggregation={_Histogram: DefaultAggregation()},
        )

        # Consume measurements with different values to ensure they are placed in the correct buckets
        view_instrument_match.consume_measurement(
            Measurement(
                value=2.0,  # Should go into the first bucket (0 to 5)
                time_unix_nano=time_ns(),
                instrument=instrument1,
                context=Context(),
                attributes={"attribute1": "value1"},
            )
        )

        view_instrument_match.consume_measurement(
            Measurement(
                value=7.0,  # Should go into the second bucket (5 to 10)
                time_unix_nano=time_ns(),
                instrument=instrument1,
                context=Context(),
                attributes={"attribute2": "value2"},
            )
        )

        view_instrument_match.consume_measurement(
            Measurement(
                value=8.0,  # Should go into the second bucket (5 to 10)
                time_unix_nano=time_ns(),
                instrument=instrument1,
                context=Context(),
                attributes={"attribute2": "value2"},
            )
        )

        view_instrument_match.consume_measurement(
            Measurement(
                value=15.0,  # Should go into the third bucket (10 to 25)
                time_unix_nano=time_ns(),
                instrument=instrument1,
                context=Context(),
                attributes={"attribute3": "value3"},
            )
        )

        # Collect the data points
        data_points = list(view_instrument_match.collect(AggregationTemporality.CUMULATIVE, 0))

        # Ensure three data points are collected, one for each bucket
        self.assertEqual(len(data_points), 3)

        # Verify that exemplars have been correctly stored and collected in their respective buckets
        self.assertEqual(len(data_points[0].exemplars), 1)
        self.assertEqual(len(data_points[1].exemplars), 1)
        self.assertEqual(len(data_points[2].exemplars), 1)

        self.assertEqual(data_points[0].exemplars[0].value, 2.0)  # First bucket
        self.assertEqual(data_points[1].exemplars[0].value, 8.0)  # Second bucket
        self.assertEqual(data_points[2].exemplars[0].value, 15.0)  # Third bucket
