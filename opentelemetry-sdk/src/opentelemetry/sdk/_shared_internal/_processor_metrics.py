# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import weakref
from collections import Counter
from collections.abc import Callable
from typing import Literal, Protocol

from opentelemetry.metrics import CallbackOptions, MeterProvider, Observation
from opentelemetry.semconv._incubating.attributes.otel_attributes import (
    OTEL_COMPONENT_NAME,
    OTEL_COMPONENT_TYPE,
    OtelComponentTypeValues,
)
from opentelemetry.semconv._incubating.metrics.otel_metrics import (
    OTEL_SDK_PROCESSOR_LOG_QUEUE_CAPACITY,
    OTEL_SDK_PROCESSOR_LOG_QUEUE_SIZE,
    OTEL_SDK_PROCESSOR_SPAN_QUEUE_CAPACITY,
    OTEL_SDK_PROCESSOR_SPAN_QUEUE_SIZE,
    create_otel_sdk_processor_log_processed,
    create_otel_sdk_processor_span_processed,
)
from opentelemetry.semconv.attributes.error_attributes import ERROR_TYPE

_component_counter = Counter()


class ProcessorMetricsT(Protocol):
    def register_queue_size(self, get_queue_size: Callable[[], int]) -> None: ...

    def drop_items(self, count: int, error_type: str = "queue_full") -> None: ...

    def finish_items(self, count: int) -> None: ...


class NoOpProcessorMetrics:
    def register_queue_size(self, get_queue_size: Callable[[], int]) -> None:
        pass

    def drop_items(self, count: int, error_type: str = "queue_full") -> None:
        pass

    def finish_items(self, count: int) -> None:
        pass


class ProcessorMetrics:
    def __init__(
        self,
        signal: Literal["traces", "logs"],
        component_type: OtelComponentTypeValues,
        meter_provider: MeterProvider,
        *,
        capacity: int | None = None,
    ) -> None:
        self._signal = signal
        meter = meter_provider.get_meter("opentelemetry-sdk")
        self._meter = meter

        count = _component_counter[component_type.value]
        _component_counter[component_type.value] = count + 1

        self._standard_attrs = {
            OTEL_COMPONENT_TYPE: component_type.value,
            OTEL_COMPONENT_NAME: f"{component_type.value}/{count}",
        }

        self._dropped_attrs = {
            **self._standard_attrs,
            ERROR_TYPE: "queue_full",
        }

        self._already_shutdown_attrs = {
            **self._standard_attrs,
            ERROR_TYPE: "already_shutdown",
        }

        self._recursion_attrs = {
            **self._standard_attrs,
            ERROR_TYPE: "recursion",
        }

        if signal == "traces":
            create_processed = create_otel_sdk_processor_span_processed
        else:
            create_processed = create_otel_sdk_processor_log_processed

        self._processed = create_processed(meter)

        if capacity is not None:
            # Callbacks can't be unregistered, so they must not keep the processor alive.
            weak_self = weakref.ref(self)
            attributes = self._standard_attrs

            def record_queue_capacity(
                _options: CallbackOptions,
            ) -> tuple[Observation, ...]:
                if weak_self() is None:
                    return ()
                return (Observation(capacity, attributes),)

            if signal == "traces":
                queue_capacity_name = OTEL_SDK_PROCESSOR_SPAN_QUEUE_CAPACITY
                queue_capacity_description = (
                    "The maximum number of spans the queue of a given instance of an SDK span processor can hold."
                )
                queue_capacity_unit = "{span}"
            else:
                queue_capacity_name = OTEL_SDK_PROCESSOR_LOG_QUEUE_CAPACITY
                queue_capacity_description = (
                    "The maximum number of log records the queue of a given"
                    " instance of an SDK Log Record processor can hold."
                )
                queue_capacity_unit = "{log_record}"

            self._meter.create_observable_up_down_counter(
                queue_capacity_name,
                callbacks=(record_queue_capacity,),
                description=queue_capacity_description,
                unit=queue_capacity_unit,
            )

    def register_queue_size(self, get_queue_size: Callable[[], int]) -> None:
        # Held weakly for the same reason as in the queue capacity callback.
        weak_get_queue_size = weakref.WeakMethod(get_queue_size)
        attributes = self._standard_attrs

        def record_queue_size(
            _options: CallbackOptions,
        ) -> tuple[Observation, ...]:
            get_queue_size = weak_get_queue_size()
            if get_queue_size is None:
                return ()
            return (Observation(get_queue_size(), attributes),)

        if self._signal == "traces":
            queue_size_name = OTEL_SDK_PROCESSOR_SPAN_QUEUE_SIZE
            queue_size_description = "The number of spans in the queue of a given instance of an SDK span processor."
            queue_size_unit = "{span}"
        else:
            queue_size_name = OTEL_SDK_PROCESSOR_LOG_QUEUE_SIZE
            queue_size_description = (
                "The number of log records in the queue of a given instance of an SDK log processor."
            )
            queue_size_unit = "{log_record}"

        self._meter.create_observable_up_down_counter(
            queue_size_name,
            callbacks=(record_queue_size,),
            description=queue_size_description,
            unit=queue_size_unit,
        )

    def drop_items(self, count: int, error_type: str = "queue_full") -> None:
        if error_type == "already_shutdown":
            self._processed.add(count, self._already_shutdown_attrs)
        elif error_type == "recursion":
            self._processed.add(count, self._recursion_attrs)
        else:
            self._processed.add(count, self._dropped_attrs)

    def finish_items(self, count: int) -> None:
        self._processed.add(count, self._standard_attrs)


def create_processor_metrics(
    signal: Literal["traces", "logs"],
    component_type: OtelComponentTypeValues,
    meter_provider: MeterProvider,
    *,
    capacity: int | None = None,
    enabled: bool,
) -> ProcessorMetricsT:
    if not enabled:
        return NoOpProcessorMetrics()

    return ProcessorMetrics(
        signal,
        component_type,
        meter_provider,
        capacity=capacity,
    )
