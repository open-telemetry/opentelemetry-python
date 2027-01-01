# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from collections import defaultdict
from collections.abc import Iterable, Sequence  # pylint: disable=unused-import
from logging import getLogger
from threading import RLock
from time import time_ns
from typing import TypeVar, cast

from opentelemetry.metrics import (
    Asynchronous,
    Counter,
    ObservableCounter,
)
from opentelemetry.sdk.metrics._internal._view_instrument_match import (
    _DEFAULT_CARDINALITY_LIMIT,
    _is_stream_disabled,
    _is_view_stream_disabled,
    _ViewInstrumentMatch,
)
from opentelemetry.sdk.metrics._internal.aggregation import (
    Aggregation,
    AggregationTemporality,
    ExplicitBucketHistogramAggregation,
    ExponentialBucketHistogramAggregation,
    _DropAggregation,
    _ExplicitBucketHistogramAggregation,
    _ExponentialBucketHistogramAggregation,
    _LastValueAggregation,
    _SumAggregation,
)
from opentelemetry.sdk.metrics._internal.instrument import (
    _Asynchronous,
    _Instrument,
)
from opentelemetry.sdk.metrics._internal.measurement import Measurement

# pylint: disable=unused-import
from opentelemetry.sdk.metrics._internal.point import (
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
from opentelemetry.sdk.metrics._internal.sdk_configuration import (
    SdkConfiguration,
)
from opentelemetry.sdk.metrics._internal.view import View
from opentelemetry.sdk.util.instrumentation import InstrumentationScope

_logger = getLogger(__name__)

_DEFAULT_VIEW = View(instrument_name="")

_T = TypeVar("_T")


def _last_specified(values: Iterable[_T | None]) -> _T | None:
    return next((value for value in reversed(list(values)) if value is not None), None)


class MetricReaderStorage:
    """The SDK's storage for a given reader"""

    def __init__(
        self,
        sdk_config: SdkConfiguration,
        instrument_class_temporality: dict[type, AggregationTemporality],
        instrument_class_aggregation: dict[type, Aggregation],
        instrument_class_cardinality_limit: dict[type, int] | None = None,
    ) -> None:
        self._lock = RLock()
        self._previous_collection_start_nanos: int | None = None
        self._sdk_config = sdk_config
        self._instrument_view_instrument_matches: dict[_Instrument, list[_ViewInstrumentMatch]] = {}
        self._instrument_class_temporality = instrument_class_temporality
        self._instrument_class_aggregation = instrument_class_aggregation
        self._instrument_class_cardinality_limit = instrument_class_cardinality_limit or {}

    def _new_view_instrument_match(self, view: View, instrument: _Instrument) -> _ViewInstrumentMatch:
        # pylint: disable=protected-access
        cardinality_limit = view._aggregation_cardinality_limit
        if cardinality_limit is None:
            cardinality_limit = self._instrument_class_cardinality_limit.get(
                instrument.__class__, _DEFAULT_CARDINALITY_LIMIT
            )

        # Idle attribute sets of synchronous instruments are only released on
        # delta collection, so that the limit applies per collection cycle.
        # Asynchronous instruments keep their state, which delta conversion
        # relies on.
        reset_on_collect = self._instrument_class_temporality[
            instrument.__class__
        ] is AggregationTemporality.DELTA and not isinstance(instrument, _Asynchronous)

        previous_collection_start_nanos = self._previous_collection_start_nanos
        if previous_collection_start_nanos is None:
            start_time_unix_nano = instrument._creation_time_unix_nano
        else:
            start_time_unix_nano = max(previous_collection_start_nanos, instrument._creation_time_unix_nano)

        return _ViewInstrumentMatch(
            view=view,
            instrument=instrument,
            instrument_class_aggregation=self._instrument_class_aggregation,
            cardinality_limit=cardinality_limit,
            reset_on_collect=reset_on_collect,
            start_time_unix_nano=start_time_unix_nano,
        )

    def _get_or_init_view_instrument_match(self, instrument: _Instrument) -> list[_ViewInstrumentMatch]:
        # Optimistically get the relevant views for the given instrument. Once set for a given
        # instrument, the mapping will never change

        if instrument in self._instrument_view_instrument_matches:
            return self._instrument_view_instrument_matches[instrument]

        with self._lock:
            # double check if it was set before we held the lock
            if instrument in self._instrument_view_instrument_matches:
                return self._instrument_view_instrument_matches[instrument]

            # not present, hold the lock and add a new mapping
            view_instrument_matches = []

            self._handle_view_instrument_match(instrument, view_instrument_matches)

            # if no view targeted the instrument, use the default
            if not view_instrument_matches:
                view_instrument_matches.append(self._new_view_instrument_match(_DEFAULT_VIEW, instrument))
            self._instrument_view_instrument_matches[instrument] = view_instrument_matches

            return view_instrument_matches

    def consume_measurement(self, measurement: Measurement, should_sample_exemplar: bool = True) -> None:
        for view_instrument_match in self._get_or_init_view_instrument_match(measurement.instrument):
            view_instrument_match.consume_measurement(measurement, should_sample_exemplar)

    def collect(self) -> MetricsData | None:
        # Use a list instead of yielding to prevent a slow reader from holding
        # SDK locks

        # While holding the lock, new _ViewInstrumentMatch can't be added from
        # another thread (so we are sure we collect all existing view).
        # However, instruments can still send measurements that will make it
        # into the individual aggregations; collection will acquire those locks
        # iteratively to keep locking as fine-grained as possible. One side
        # effect is that end times can be slightly skewed among the metric
        # streams produced by the SDK, but we still align the output timestamps
        # for a single instrument.

        with self._lock:
            # A newly registered instrument must not be newer than the end of
            # the collection interval that includes its measurements.
            collection_start_nanos = time_ns()
            metrics_by_scope: defaultdict[InstrumentationScope, list[Metric]] = defaultdict(list)

            instrument_matches_snapshot = list(self._instrument_view_instrument_matches.items())

            for (
                instrument,
                view_instrument_matches,
            ) in instrument_matches_snapshot:
                aggregation_temporality = self._instrument_class_temporality[instrument.__class__]

                metrics: list[Metric] = []

                for view_instrument_match in view_instrument_matches:
                    data_points = view_instrument_match.collect(aggregation_temporality, collection_start_nanos)

                    if data_points is None:
                        continue

                    if isinstance(
                        # pylint: disable=protected-access
                        view_instrument_match._aggregation,
                        _SumAggregation,
                    ):
                        data = Sum(
                            aggregation_temporality=aggregation_temporality,
                            data_points=cast("Sequence[NumberDataPoint]", data_points),
                            is_monotonic=isinstance(instrument, (Counter, ObservableCounter)),
                        )
                    elif isinstance(
                        # pylint: disable=protected-access
                        view_instrument_match._aggregation,
                        _LastValueAggregation,
                    ):
                        data = Gauge(data_points=cast("Sequence[NumberDataPoint]", data_points))
                    elif isinstance(
                        # pylint: disable=protected-access
                        view_instrument_match._aggregation,
                        _ExplicitBucketHistogramAggregation,
                    ):
                        data = Histogram(
                            data_points=cast("Sequence[HistogramDataPoint]", data_points),
                            aggregation_temporality=aggregation_temporality,
                        )
                    elif isinstance(
                        # pylint: disable=protected-access
                        view_instrument_match._aggregation,
                        _DropAggregation,
                    ):
                        continue

                    elif isinstance(
                        # pylint: disable=protected-access
                        view_instrument_match._aggregation,
                        _ExponentialBucketHistogramAggregation,
                    ):
                        data = ExponentialHistogram(
                            data_points=cast("Sequence[ExponentialHistogramDataPoint]", data_points),
                            aggregation_temporality=aggregation_temporality,
                        )
                    else:
                        raise RuntimeError(
                            # pylint: disable=protected-access
                            f"Unsupported aggregation type {type(view_instrument_match._aggregation).__name__}"
                        )

                    metrics.append(
                        Metric(
                            # pylint: disable=protected-access
                            name=view_instrument_match._name,
                            description=view_instrument_match._description,
                            unit=view_instrument_match._instrument.unit,
                            data=data,
                        )
                    )

                if metrics:
                    metrics_by_scope[instrument.instrumentation_scope].extend(metrics)

            self._previous_collection_start_nanos = collection_start_nanos
            if metrics_by_scope:
                return MetricsData(
                    resource_metrics=[
                        ResourceMetrics(
                            resource=self._sdk_config.resource,
                            scope_metrics=[
                                ScopeMetrics(scope=scope, metrics=metrics, schema_url=scope.schema_url or "")
                                for scope, metrics in metrics_by_scope.items()
                            ],
                            schema_url=self._sdk_config.resource.schema_url,
                        )
                    ]
                )

            return None

    def _handle_view_instrument_match(
        self,
        instrument: _Instrument,
        view_instrument_matches: list["_ViewInstrumentMatch"],
    ) -> None:
        # pylint: disable=protected-access
        matching_views = [view for view in self._sdk_config.views if view._match(instrument)]

        if self._sdk_config.view_matching_mode == "composable" and matching_views:
            stream_views = self._compose_views(matching_views, instrument)
        else:
            stream_views = [
                view for view in matching_views if self._check_view_instrument_compatibility(view, instrument)
            ]

        for view in stream_views:
            new_view_instrument_match = self._new_view_instrument_match(view, instrument)

            for existing_view_instrument_matches in self._instrument_view_instrument_matches.values():
                for existing_view_instrument_match in existing_view_instrument_matches:
                    if existing_view_instrument_match.conflicts(new_view_instrument_match):
                        _logger.warning(
                            "Views %s and %s will cause conflicting metrics identities",
                            existing_view_instrument_match._view,
                            new_view_instrument_match._view,
                        )

            view_instrument_matches.append(new_view_instrument_match)

    @classmethod
    def _compose_views(cls, views: list[View], instrument: _Instrument) -> list[View]:
        """Merges the matching views into one view per stream, grouped by the
        configured stream name."""
        # pylint: disable=protected-access
        names: list[str | None] = list(dict.fromkeys(view._name for view in views if view._name is not None))
        if not names:
            names = [None]
        return [
            cls._merge_view_group([view for view in views if view._name in (name, None)], name, instrument)
            for name in names
        ]

    @classmethod
    def _merge_view_group(cls, views: list[View], name: str | None, instrument: _Instrument) -> View:
        # pylint: disable=protected-access
        enabled = _last_specified(view._enabled for view in views)

        allow_lists = [view._attribute_keys for view in views if view._attribute_keys is not None]
        attribute_keys = set.intersection(*(set(keys) for keys in allow_lists)) if allow_lists else None

        aggregation = None
        stream_disabled = _is_stream_disabled(enabled, instrument)
        for view in reversed(views):
            if not view._aggregation_specified:
                continue
            if not stream_disabled and cls._aggregation_has_semantic_error(view._aggregation, instrument):
                _logger.warning(
                    "Aggregation %s of view %s and instrument %s will produce semantic errors when matched, "
                    "falling back to the aggregation of a preceding view.",
                    view._aggregation,
                    view,
                    instrument,
                )
                continue
            aggregation = view._aggregation
            break

        return View(
            instrument_name=instrument.name,
            name=name,
            description=_last_specified(view._description for view in views),
            attribute_keys=attribute_keys,
            aggregation=aggregation,
            exemplar_reservoir_factory=_last_specified(
                view._exemplar_reservoir_factory if view._exemplar_reservoir_factory_specified else None
                for view in views
            ),
            aggregation_cardinality_limit=_last_specified(view._aggregation_cardinality_limit for view in views),
            _enabled=enabled,
        )

    @staticmethod
    def _aggregation_has_semantic_error(aggregation: Aggregation, instrument: _Instrument) -> bool:
        return isinstance(instrument, Asynchronous) and isinstance(
            aggregation,
            (
                ExplicitBucketHistogramAggregation,
                ExponentialBucketHistogramAggregation,
            ),
        )

    @classmethod
    def _check_view_instrument_compatibility(cls, view: View, instrument: _Instrument) -> bool:
        """
        Checks if a view and an instrument are compatible.

        Returns `true` if they are compatible and a `_ViewInstrumentMatch`
        object should be created, `false` otherwise.
        """

        # pylint: disable=protected-access
        if not _is_view_stream_disabled(view, instrument) and cls._aggregation_has_semantic_error(
            view._aggregation, instrument
        ):
            _logger.warning(
                "View %s and instrument %s will produce semantic errors when matched, the view has not been applied.",
                view,
                instrument,
            )
            return False

        return True
