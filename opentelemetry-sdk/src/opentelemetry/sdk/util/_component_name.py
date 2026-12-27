# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

from collections import Counter
from threading import Lock
from typing import Literal

# Every value of `OtelComponentTypeValues`
_ComponentType = Literal[
    "batching_span_processor",
    "simple_span_processor",
    "batching_log_processor",
    "simple_log_processor",
    "otlp_grpc_span_exporter",
    "otlp_http_span_exporter",
    "otlp_http_json_span_exporter",
    "zipkin_http_span_exporter",
    "otlp_grpc_log_exporter",
    "otlp_http_log_exporter",
    "otlp_http_json_log_exporter",
    "periodic_metric_reader",
    "otlp_grpc_metric_exporter",
    "otlp_http_metric_exporter",
    "otlp_http_json_metric_exporter",
    "prometheus_http_text_metric_exporter",
]

_component_counter: Counter[str] = Counter()
_component_counter_lock = Lock()


def _get_component_type_name(component_type: _ComponentType | type[object]) -> str:
    """Return the `otel.component.type` value, which is the class name for non-standard components."""
    return component_type if isinstance(component_type, str) else component_type.__qualname__


def _next_component_name(component_type: _ComponentType | type[object]) -> str:
    """Return a new `otel.component.name` value that is unique within the process."""
    type_name = _get_component_type_name(component_type)
    with _component_counter_lock:
        count = _component_counter[type_name]
        _component_counter[type_name] = count + 1
    return f"{type_name}/{count}"
