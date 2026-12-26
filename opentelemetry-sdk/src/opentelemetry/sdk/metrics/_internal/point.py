# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

# pylint: disable=unused-import

from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from json import dumps, loads
from typing import Any

# This kind of import is needed to avoid Sphinx errors.
import opentelemetry.sdk.metrics._internal
from opentelemetry.attributes import BoundedAttributes
from opentelemetry.sdk.metrics._internal.exemplar import Exemplar
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.util._json import BytesEncoder
from opentelemetry.sdk.util.instrumentation import InstrumentationScope
from opentelemetry.util.types import Attributes


@dataclass(frozen=True)
class NumberDataPoint:
    """Single data point in a timeseries that describes the time-varying scalar
    value of a metric.
    """

    attributes: Attributes
    start_time_unix_nano: int
    time_unix_nano: int
    value: int | float
    exemplars: Sequence[Exemplar] = field(default_factory=list)

    def to_json(self, indent: int | None = 4) -> str:
        # pylint: disable=unidiomatic-typecheck
        data = _number_data_point_fields(self) if type(self) is NumberDataPoint else asdict(self)
        return dumps(data, indent=indent, cls=BytesEncoder)


@dataclass(frozen=True)
class HistogramDataPoint:
    """Single data point in a timeseries that describes the time-varying scalar
    value of a metric.
    """

    attributes: Attributes
    start_time_unix_nano: int
    time_unix_nano: int
    count: int
    sum: int | float
    bucket_counts: Sequence[int]
    explicit_bounds: Sequence[float]
    min: float | None
    max: float | None
    exemplars: Sequence[Exemplar] = field(default_factory=list)

    def to_json(self, indent: int | None = 4) -> str:
        # pylint: disable=unidiomatic-typecheck
        data = _histogram_data_point_fields(self) if type(self) is HistogramDataPoint else asdict(self)
        return dumps(data, indent=indent, cls=BytesEncoder)


@dataclass(frozen=True)
class Buckets:
    offset: int
    bucket_counts: Sequence[int]


@dataclass(frozen=True)
class ExponentialHistogramDataPoint:
    """Single data point in a timeseries whose boundaries are defined by an
    exponential function. This timeseries describes the time-varying scalar
    value of a metric.
    """

    attributes: Attributes
    start_time_unix_nano: int
    time_unix_nano: int
    count: int
    sum: int | float
    scale: int
    zero_count: int
    positive: Buckets
    negative: Buckets
    flags: int
    min: float | None
    max: float | None
    exemplars: Sequence[Exemplar] = field(default_factory=list)

    def to_json(self, indent: int | None = 4) -> str:
        # pylint: disable=unidiomatic-typecheck
        data = (
            _exponential_histogram_data_point_fields(self)
            if type(self) is ExponentialHistogramDataPoint
            else asdict(self)
        )
        return dumps(data, indent=indent, cls=BytesEncoder)


@dataclass(frozen=True)
class ExponentialHistogram:
    """Represents the type of a metric that is calculated by aggregating as an
    ExponentialHistogram of all reported measurements over a time interval.
    """

    data_points: Sequence[ExponentialHistogramDataPoint]
    aggregation_temporality: "opentelemetry.sdk.metrics.export.AggregationTemporality"

    def to_json(self, indent: int | None = 4) -> str:
        return dumps(_exponential_histogram_fields(self, indent), indent=indent, cls=BytesEncoder)


@dataclass(frozen=True)
class Sum:
    """Represents the type of a scalar metric that is calculated as a sum of
    all reported measurements over a time interval."""

    data_points: Sequence[NumberDataPoint]
    aggregation_temporality: "opentelemetry.sdk.metrics.export.AggregationTemporality"
    is_monotonic: bool

    def to_json(self, indent: int | None = 4) -> str:
        return dumps(_sum_fields(self, indent), indent=indent, cls=BytesEncoder)


@dataclass(frozen=True)
class Gauge:
    """Represents the type of a scalar metric that always exports the current
    value for every data point. It should be used for an unknown
    aggregation."""

    data_points: Sequence[NumberDataPoint]

    def to_json(self, indent: int | None = 4) -> str:
        return dumps(_gauge_fields(self, indent), indent=indent, cls=BytesEncoder)


@dataclass(frozen=True)
class Histogram:
    """Represents the type of a metric that is calculated by aggregating as a
    histogram of all reported measurements over a time interval."""

    data_points: Sequence[HistogramDataPoint]
    aggregation_temporality: "opentelemetry.sdk.metrics.export.AggregationTemporality"

    def to_json(self, indent: int | None = 4) -> str:
        return dumps(_histogram_fields(self, indent), indent=indent, cls=BytesEncoder)


# pylint: disable=invalid-name
DataT = Sum | Gauge | Histogram | ExponentialHistogram
DataPointT = NumberDataPoint | HistogramDataPoint | ExponentialHistogramDataPoint


@dataclass(frozen=True)
class Metric:
    """Represents a metric point in the OpenTelemetry data model to be
    exported."""

    name: str
    description: str | None
    unit: str | None
    data: DataT

    def to_json(self, indent: int | None = 4) -> str:
        return dumps(_metric_fields(self, indent), indent=indent, cls=BytesEncoder)


@dataclass(frozen=True)
class ScopeMetrics:
    """A collection of Metrics produced by a scope"""

    scope: InstrumentationScope
    metrics: Sequence[Metric]
    schema_url: str

    def to_json(self, indent: int | None = 4) -> str:
        return dumps(_scope_metrics_fields(self, indent), indent=indent, cls=BytesEncoder)


@dataclass(frozen=True)
class ResourceMetrics:
    """A collection of ScopeMetrics from a Resource"""

    resource: Resource
    scope_metrics: Sequence[ScopeMetrics]
    schema_url: str

    def to_json(self, indent: int | None = 4) -> str:
        return dumps(_resource_metrics_fields(self, indent), indent=indent, cls=BytesEncoder)


@dataclass(frozen=True)
class MetricsData:
    """An array of ResourceMetrics"""

    resource_metrics: Sequence[ResourceMetrics]

    def to_json(self, indent: int | None = 4) -> str:
        return dumps(
            {
                "resource_metrics": [
                    _resource_metrics_to_dict(resource_metrics, indent) for resource_metrics in self.resource_metrics
                ]
            },
            indent=indent,
            cls=BytesEncoder,
        )


def _exemplar_to_dict(exemplar: Exemplar) -> dict[str, Any]:
    # pylint: disable=unidiomatic-typecheck
    if type(exemplar) is Exemplar:
        return {
            "filtered_attributes": exemplar.filtered_attributes,
            "value": exemplar.value,
            "time_unix_nano": exemplar.time_unix_nano,
            "span_id": exemplar.span_id,
            "trace_id": exemplar.trace_id,
        }
    return asdict(exemplar)


def _buckets_to_dict(buckets: Buckets) -> dict[str, Any]:
    # pylint: disable=unidiomatic-typecheck
    if type(buckets) is Buckets:
        return {
            "offset": buckets.offset,
            "bucket_counts": buckets.bucket_counts,
        }
    return asdict(buckets)


def _number_data_point_fields(point: NumberDataPoint) -> dict[str, Any]:
    return {
        "attributes": point.attributes,
        "start_time_unix_nano": point.start_time_unix_nano,
        "time_unix_nano": point.time_unix_nano,
        "value": point.value,
        "exemplars": [_exemplar_to_dict(exemplar) for exemplar in point.exemplars],
    }


def _histogram_data_point_fields(point: HistogramDataPoint) -> dict[str, Any]:
    return {
        "attributes": point.attributes,
        "start_time_unix_nano": point.start_time_unix_nano,
        "time_unix_nano": point.time_unix_nano,
        "count": point.count,
        "sum": point.sum,
        "bucket_counts": point.bucket_counts,
        "explicit_bounds": point.explicit_bounds,
        "min": point.min,
        "max": point.max,
        "exemplars": [_exemplar_to_dict(exemplar) for exemplar in point.exemplars],
    }


def _exponential_histogram_data_point_fields(
    point: ExponentialHistogramDataPoint,
) -> dict[str, Any]:
    return {
        "attributes": point.attributes,
        "start_time_unix_nano": point.start_time_unix_nano,
        "time_unix_nano": point.time_unix_nano,
        "count": point.count,
        "sum": point.sum,
        "scale": point.scale,
        "zero_count": point.zero_count,
        "positive": _buckets_to_dict(point.positive),
        "negative": _buckets_to_dict(point.negative),
        "flags": point.flags,
        "min": point.min,
        "max": point.max,
        "exemplars": [_exemplar_to_dict(exemplar) for exemplar in point.exemplars],
    }


def _number_data_point_to_dict(point: NumberDataPoint, indent: int | None) -> dict[str, Any]:
    # pylint: disable=unidiomatic-typecheck
    if type(point) is NumberDataPoint:
        return _number_data_point_fields(point)
    return loads(point.to_json(indent=indent))


def _histogram_data_point_to_dict(point: HistogramDataPoint, indent: int | None) -> dict[str, Any]:
    # pylint: disable=unidiomatic-typecheck
    if type(point) is HistogramDataPoint:
        return _histogram_data_point_fields(point)
    return loads(point.to_json(indent=indent))


def _exponential_histogram_data_point_to_dict(
    point: ExponentialHistogramDataPoint,
    indent: int | None,
) -> dict[str, Any]:
    # pylint: disable=unidiomatic-typecheck
    if type(point) is ExponentialHistogramDataPoint:
        return _exponential_histogram_data_point_fields(point)
    return loads(point.to_json(indent=indent))


def _exponential_histogram_fields(data: ExponentialHistogram, indent: int | None) -> dict[str, Any]:
    return {
        "data_points": [
            _exponential_histogram_data_point_to_dict(data_point, indent) for data_point in data.data_points
        ],
        "aggregation_temporality": data.aggregation_temporality,
    }


def _sum_fields(data: Sum, indent: int | None) -> dict[str, Any]:
    return {
        "data_points": [_number_data_point_to_dict(data_point, indent) for data_point in data.data_points],
        "aggregation_temporality": data.aggregation_temporality,
        "is_monotonic": data.is_monotonic,
    }


def _gauge_fields(data: Gauge, indent: int | None) -> dict[str, Any]:
    return {
        "data_points": [_number_data_point_to_dict(data_point, indent) for data_point in data.data_points],
    }


def _histogram_fields(data: Histogram, indent: int | None) -> dict[str, Any]:
    return {
        "data_points": [_histogram_data_point_to_dict(data_point, indent) for data_point in data.data_points],
        "aggregation_temporality": data.aggregation_temporality,
    }


def _metric_data_to_dict(data: DataT, indent: int | None) -> dict[str, Any]:
    # pylint: disable=unidiomatic-typecheck
    if type(data) is Sum:
        return _sum_fields(data, indent)
    if type(data) is Gauge:
        return _gauge_fields(data, indent)
    if type(data) is Histogram:
        return _histogram_fields(data, indent)
    if type(data) is ExponentialHistogram:
        return _exponential_histogram_fields(data, indent)
    return loads(data.to_json(indent=indent))


def _metric_fields(metric: Metric, indent: int | None) -> dict[str, Any]:
    return {
        "name": metric.name,
        "description": metric.description or "",
        "unit": metric.unit or "",
        "data": _metric_data_to_dict(metric.data, indent),
    }


def _metric_to_dict(metric: Metric, indent: int | None) -> dict[str, Any]:
    # pylint: disable=unidiomatic-typecheck
    if type(metric) is Metric:
        return _metric_fields(metric, indent)
    return loads(metric.to_json(indent=indent))


def _scope_to_dict(scope: InstrumentationScope, indent: int | None) -> dict[str, Any]:
    # pylint: disable=unidiomatic-typecheck
    if type(scope) is InstrumentationScope:
        attrs = scope.attributes
        attrs_dict: Any = (attrs.copy() if type(attrs) is BoundedAttributes else dict(attrs)) if attrs else None
        return {
            "name": scope.name,
            "version": scope.version,
            "schema_url": scope.schema_url,
            "attributes": attrs_dict,
        }
    return loads(scope.to_json(indent=indent))


def _scope_metrics_fields(scope_metrics: ScopeMetrics, indent: int | None) -> dict[str, Any]:
    return {
        "scope": _scope_to_dict(scope_metrics.scope, indent),
        "metrics": [_metric_to_dict(metric, indent) for metric in scope_metrics.metrics],
        "schema_url": scope_metrics.schema_url,
    }


def _scope_metrics_to_dict(scope_metrics: ScopeMetrics, indent: int | None) -> dict[str, Any]:
    # pylint: disable=unidiomatic-typecheck
    if type(scope_metrics) is ScopeMetrics:
        return _scope_metrics_fields(scope_metrics, indent)
    return loads(scope_metrics.to_json(indent=indent))


def _resource_to_dict(resource: Resource, indent: int | None) -> dict[str, Any]:
    # pylint: disable=unidiomatic-typecheck
    if type(resource) is Resource:
        attrs = resource.attributes
        attrs_dict: Any = attrs.copy() if type(attrs) is BoundedAttributes else (dict(attrs) if attrs else {})
        return {
            "attributes": attrs_dict,
            "schema_url": resource.schema_url,
        }
    return loads(resource.to_json(indent=indent))


def _resource_metrics_fields(resource_metrics: ResourceMetrics, indent: int | None) -> dict[str, Any]:
    return {
        "resource": _resource_to_dict(resource_metrics.resource, indent),
        "scope_metrics": [
            _scope_metrics_to_dict(scope_metrics, indent) for scope_metrics in resource_metrics.scope_metrics
        ],
        "schema_url": resource_metrics.schema_url,
    }


def _resource_metrics_to_dict(resource_metrics: ResourceMetrics, indent: int | None) -> dict[str, Any]:
    # pylint: disable=unidiomatic-typecheck
    if type(resource_metrics) is ResourceMetrics:
        return _resource_metrics_fields(resource_metrics, indent)
    return loads(resource_metrics.to_json(indent=indent))
