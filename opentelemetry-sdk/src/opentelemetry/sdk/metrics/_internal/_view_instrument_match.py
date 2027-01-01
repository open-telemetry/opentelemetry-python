# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from collections.abc import Mapping, Sequence
from logging import getLogger
from threading import Lock
from time import time_ns
from types import NoneType
from typing import TYPE_CHECKING, cast

from typing_extensions import assert_never

from opentelemetry.metrics import Asynchronous
from opentelemetry.metrics._internal.instrument import _InstrumentAdvisory
from opentelemetry.sdk.metrics._internal.aggregation import (
    Aggregation,
    AggregationTemporality,
    DefaultAggregation,
    DropAggregation,
    _Aggregation,
    _DropAggregation,
    _SumAggregation,
)
from opentelemetry.sdk.metrics._internal.instrument import _Instrument
from opentelemetry.sdk.metrics._internal.measurement import Measurement
from opentelemetry.sdk.metrics._internal.point import DataPointT
from opentelemetry.sdk.metrics._internal.view import View
from opentelemetry.util.types import AnyValue, Attributes

_logger = getLogger(__name__)

# Aggregation keys must keep apart values that Python considers equal but the
# OTel data model does not: True/1/1.0, or a sequence of pairs and the mapping
# it resembles. str, int and bytes never compare equal to one another or to a
# tuple, so they are stored bare (no wrapper allocation per attribute value).
# bool (an int subclass), float (1.0 == 1), None and containers are wrapped in
# a tagged 2-tuple. Subclasses such as IntEnum or str-mixin Enum members hash
# like their plain value, matching how OTLP encodes them.
_HashedAttributes = (
    str
    | int
    | bytes
    | tuple[
        str | type,
        bool | float | None | tuple["_HashedAttributes", ...] | tuple[tuple[str, "_HashedAttributes"], ...],
    ]
)

_EMPTY_MAPPING_HASH: _HashedAttributes = ("mapping", ())
_NONE_HASH: _HashedAttributes = (NoneType, None)
_TRUE_HASH: _HashedAttributes = (bool, True)
_FALSE_HASH: _HashedAttributes = (bool, False)
_SCALAR_DIRECT_TYPES = (str, int, bytes)


# pylint: disable=inconsistent-return-statements,too-many-return-statements,consider-using-generator
def _hash_attributes(value: Attributes | AnyValue) -> _HashedAttributes:
    # Attributes have been cleaned and validated when Measurement was instantiated,
    # so value is guaranteed to match one of the branches below at runtime.
    if isinstance(value, (dict, Mapping)):
        if not value:
            return _EMPTY_MAPPING_HASH
        try:
            sorted_keys = sorted(value)
        except TypeError:
            sorted_keys = sorted(
                value,
                key=lambda item: item if isinstance(item, str) else str(item),
            )
        return (
            "mapping",
            tuple(
                [
                    (
                        key,
                        val
                        if isinstance(val := value[key], _SCALAR_DIRECT_TYPES) and not isinstance(val, bool)
                        else _hash_attributes(val),
                    )
                    for key in sorted_keys
                ]
            ),
        )
    if isinstance(value, bool):
        return _TRUE_HASH if value else _FALSE_HASH
    if isinstance(value, _SCALAR_DIRECT_TYPES):
        return value
    if isinstance(value, float):
        return (float, value)
    if value is None:
        return _NONE_HASH
    if isinstance(value, (tuple, list, Sequence)):
        return (
            "sequence",
            tuple(
                [
                    val
                    if isinstance(val, _SCALAR_DIRECT_TYPES) and not isinstance(val, bool)
                    else _hash_attributes(val)
                    for val in value
                ]
            ),
        )
    if TYPE_CHECKING:
        assert_never(value)


_DEFAULT_CARDINALITY_LIMIT = 2000

_OVERFLOW_ATTRIBUTES: dict[str, AnyValue] = {"otel.metric.overflow": True}
_OVERFLOW_KEY = _hash_attributes(_OVERFLOW_ATTRIBUTES)


def _is_view_stream_disabled(view: View, instrument: _Instrument) -> bool:
    # pylint: disable=protected-access
    if view._enabled is False:
        return True
    advisory = getattr(instrument, "_advisory", None)
    opt_in = isinstance(advisory, _InstrumentAdvisory) and advisory.opt_in
    return opt_in and view._enabled is not True


class _ViewInstrumentMatch:
    def __init__(
        self,
        view: View,
        instrument: _Instrument,
        instrument_class_aggregation: dict[type, Aggregation],
        cardinality_limit: int = _DEFAULT_CARDINALITY_LIMIT,
        reset_on_collect: bool = False,
        start_time_unix_nano: int | None = None,
    ):
        self._view = view
        self._cardinality_limit = cardinality_limit
        self._reset_on_collect = reset_on_collect
        # Track the active start boundary for delta and asynchronous series.
        self._previous_collection_start_nanos = start_time_unix_nano
        self._instrument = instrument
        self._attributes_aggregation: dict[_HashedAttributes, _Aggregation] = {}
        self._lock = Lock()
        self._instrument_class_aggregation = instrument_class_aggregation
        self._name = self._view._name or self._instrument.name
        self._description = self._view._description or self._instrument.description
        advisory = getattr(self._instrument, "_advisory", None)
        # A view that specifies attribute keys takes precedence over the
        # instrument's attributes advisory. The advisory only applies when no
        # view configures this aspect of the stream
        self._attribute_keys = self._view._attribute_keys
        if self._attribute_keys is None and isinstance(advisory, _InstrumentAdvisory):
            self._attribute_keys = advisory.attributes
        self._aggregation_factory: Aggregation
        if _is_view_stream_disabled(self._view, self._instrument):
            self._aggregation_factory = DropAggregation()
        elif not isinstance(self._view._aggregation, DefaultAggregation):
            self._aggregation_factory = self._view._aggregation
        else:
            self._aggregation_factory = self._instrument_class_aggregation[self._instrument.__class__]
        self._aggregation = self._aggregation_factory._create_aggregation(
            self._instrument,
            None,
            self._view._exemplar_reservoir_factory,
            0,
        )

    def conflicts(self, other: "_ViewInstrumentMatch") -> bool:
        # pylint: disable=protected-access
        if isinstance(self._aggregation, _DropAggregation) or isinstance(other._aggregation, _DropAggregation):
            return False

        result = (
            self._name == other._name
            and self._instrument.unit == other._instrument.unit
            # The aggregation class is being used here instead of data point
            # type since they are functionally equivalent.
            and self._aggregation.__class__ == other._aggregation.__class__
        )
        if not result:
            return result

        if isinstance(self._aggregation, _SumAggregation):
            # if result is True the two aggregation are of the same type
            self._aggregation = cast(_SumAggregation, self._aggregation)
            other._aggregation = cast(_SumAggregation, other._aggregation)

            result = (
                self._aggregation._instrument_is_monotonic == other._aggregation._instrument_is_monotonic
                and self._aggregation._instrument_aggregation_temporality
                == other._aggregation._instrument_aggregation_temporality
            )

        return result

    # pylint: disable=protected-access
    def consume_measurement(
        self,
        measurement: Measurement,
        should_sample_exemplar: bool = True,
    ) -> None:
        if isinstance(self._aggregation, _DropAggregation):
            return

        attribute_keys = self._attribute_keys
        raw_attributes = measurement.attributes
        attributes: Attributes = None
        if attribute_keys is not None:
            if raw_attributes:
                attributes = {k: v for k, v in raw_attributes.items() if k in attribute_keys}
                aggr_key = _hash_attributes(attributes)
            else:
                aggr_key = _EMPTY_MAPPING_HASH
        elif raw_attributes:
            # The hash key is independent of the view and the reader, so it is
            # computed once per measurement and cached on it.
            aggr_key = measurement._hashed_attributes
            if aggr_key is None:
                aggr_key = measurement._hashed_attributes = _hash_attributes(raw_attributes)
        else:
            aggr_key = _EMPTY_MAPPING_HASH

        if self._reset_on_collect:
            # collect() discards the aggregations, so hold the lock until the
            # measurement is aggregated to not lose it.
            with self._lock:
                self._get_or_create_aggregation(aggr_key, attributes, raw_attributes).aggregate(
                    measurement, should_sample_exemplar
                )
            return

        aggregation = self._attributes_aggregation.get(aggr_key)
        if aggregation is None:
            with self._lock:
                aggregation = self._get_or_create_aggregation(aggr_key, attributes, raw_attributes)

        aggregation.aggregate(measurement, should_sample_exemplar)

    def _get_or_create_aggregation(
        self,
        aggr_key: _HashedAttributes,
        attributes: Attributes,
        raw_attributes: Attributes = None,
    ) -> _Aggregation:
        """Must be called with ``self._lock`` held.

        ``attributes`` is the dict a new stream keeps, already filtered or
        copied by the caller. ``None`` means the stream keeps all of
        ``raw_attributes``; they are copied here, only when a stream is
        actually created.
        """
        aggregation = self._attributes_aggregation.get(aggr_key)
        if aggregation is not None:
            return aggregation

        # Overflow is only used once the limit of distinct attribute sets is
        # reached, so the overflow point is exported in addition to them.
        if len(self._attributes_aggregation) >= self._cardinality_limit:
            aggr_key = _OVERFLOW_KEY
            attributes = dict(_OVERFLOW_ATTRIBUTES)
            aggregation = self._attributes_aggregation.get(aggr_key)
            if aggregation is not None:
                return aggregation
        elif attributes is None:
            # Make a shallow copy since the user can mutate the dict after the fact.
            # The user can still modify mutable attribute values (lists/dicts)
            # leading to unexpected behavior, but deep copying is expensive.
            attributes = dict(raw_attributes) if raw_attributes else {}

        start_time_unix_nano = self._previous_collection_start_nanos
        if start_time_unix_nano is None or (
            not isinstance(self._instrument, Asynchronous) and not self._reset_on_collect
        ):
            start_time_unix_nano = time_ns()
        # pylint: disable=protected-access
        aggregation = self._aggregation_factory._create_aggregation(
            self._instrument,
            attributes,
            self._view._exemplar_reservoir_factory,
            start_time_unix_nano,
        )
        self._attributes_aggregation[aggr_key] = aggregation
        return aggregation

    def collect(
        self,
        collection_aggregation_temporality: AggregationTemporality,
        collection_start_nanos: int,
    ) -> Sequence[DataPointT] | None:
        if isinstance(self._aggregation, _DropAggregation):
            return None

        data_points: list[DataPointT] = []
        with self._lock:
            aggregations = self._attributes_aggregation
            if self._reset_on_collect and collection_aggregation_temporality is AggregationTemporality.DELTA:
                self._attributes_aggregation = {}

            self._previous_collection_start_nanos = collection_start_nanos

            for aggregation in aggregations.values():
                data_point = aggregation.collect(collection_aggregation_temporality, collection_start_nanos)
                if data_point is not None:
                    data_points.append(data_point)

        # Returning here None instead of an empty list because the caller
        # does not consume a sequence and to be consistent with the rest of
        # collect methods that also return None.
        return data_points or None
