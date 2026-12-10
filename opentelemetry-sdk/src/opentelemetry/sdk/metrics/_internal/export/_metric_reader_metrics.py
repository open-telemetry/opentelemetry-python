# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from collections import Counter
from collections.abc import Callable
from functools import wraps
from typing import Concatenate, ParamSpec, Protocol, TypeVar

from opentelemetry.metrics import MeterProvider, NoOpMeterProvider
from opentelemetry.semconv._incubating.attributes.otel_attributes import (
    OTEL_COMPONENT_NAME,
    OTEL_COMPONENT_TYPE,
)
from opentelemetry.semconv._incubating.metrics.otel_metrics import (
    create_otel_sdk_metric_reader_collection_duration,
)

_component_counter: Counter[str] = Counter()

_P = ParamSpec("_P")


class _ComponentWithID(Protocol):
    _otel_component_type: str
    _otel_component_id: int


_T = TypeVar("_T", bound=_ComponentWithID)


def auto_component_id(
    init: Callable[Concatenate[_T, _P], None],
) -> Callable[Concatenate[_T, _P], None]:
    """Decorator for MetricReader.__init__ that allocates an auto-incrementing
    component ID once per reader type."""

    @wraps(init)
    def wrapper(self: _T, *args: _P.args, **kwargs: _P.kwargs) -> None:
        init(self, *args, **kwargs)
        # pylint: disable=protected-access
        component_type = self._otel_component_type
        component_id = _component_counter[component_type]
        _component_counter[component_type] = component_id + 1
        self._otel_component_id = component_id

    return wrapper


class MetricReaderMetricsT(Protocol):
    def record_collection(self, duration: float) -> None: ...


class NoOpMetricReaderMetrics:
    def record_collection(self, duration: float) -> None:
        pass


class MetricReaderMetrics:
    def __init__(
        self,
        component_type: str,
        meter_provider: MeterProvider,
        component_id: int,
    ) -> None:
        meter = meter_provider.get_meter("opentelemetry-sdk")

        self._standard_attrs = {
            OTEL_COMPONENT_TYPE: component_type,
            OTEL_COMPONENT_NAME: f"{component_type}/{component_id}",
        }

        self._collection_duration = create_otel_sdk_metric_reader_collection_duration(meter)

    def record_collection(self, duration: float) -> None:
        self._collection_duration.record(duration, self._standard_attrs)


def create_metric_reader_metrics(
    component_type: str,
    meter_provider: MeterProvider,
    enabled: bool,
    component_id: int,
) -> MetricReaderMetricsT:
    if not enabled or isinstance(meter_provider, NoOpMeterProvider):
        return NoOpMetricReaderMetrics()

    return MetricReaderMetrics(component_type, meter_provider, component_id=component_id)
