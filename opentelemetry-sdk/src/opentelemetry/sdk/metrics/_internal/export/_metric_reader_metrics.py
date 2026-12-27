# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

from typing import Protocol

from opentelemetry.metrics import MeterProvider
from opentelemetry.sdk.util._component_name import (
    _ComponentType,
    _get_component_type_name,
    _next_component_name,
)
from opentelemetry.semconv._incubating.attributes.otel_attributes import (
    OTEL_COMPONENT_NAME,
    OTEL_COMPONENT_TYPE,
)
from opentelemetry.semconv._incubating.metrics.otel_metrics import (
    create_otel_sdk_metric_reader_collection_duration,
)


class MetricReaderMetricsT(Protocol):
    def record_collection(self, duration: float) -> None: ...


class NoOpMetricReaderMetrics:
    def record_collection(self, duration: float) -> None:
        pass


class MetricReaderMetrics:
    def __init__(self, component_type: _ComponentType | type[object], meter_provider: MeterProvider) -> None:
        meter = meter_provider.get_meter("opentelemetry-sdk")

        self._standard_attrs = {
            OTEL_COMPONENT_TYPE: _get_component_type_name(component_type),
            OTEL_COMPONENT_NAME: _next_component_name(component_type),
        }

        self._collection_duration = create_otel_sdk_metric_reader_collection_duration(meter)

    def record_collection(self, duration: float) -> None:
        self._collection_duration.record(duration, self._standard_attrs)


def create_metric_reader_metrics(
    component_type: _ComponentType | type[object],
    meter_provider: MeterProvider,
    enabled: bool,
) -> MetricReaderMetricsT:
    if not enabled:
        return NoOpMetricReaderMetrics()

    return MetricReaderMetrics(component_type, meter_provider)
