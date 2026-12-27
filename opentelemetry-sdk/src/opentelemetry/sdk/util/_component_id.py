# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from threading import Lock

from opentelemetry.semconv._incubating.attributes.otel_attributes import (
    OtelComponentTypeValues,
)

_component_counter: Counter[str] = Counter()
_component_counter_lock = Lock()

# Defined here because `type` is a field name inside `ComponentId`
_ComponentType = OtelComponentTypeValues | type[object]


@dataclass(frozen=True)
class ComponentId:
    """The `otel.component.type` and `otel.component.name` of an SDK component instance."""

    type: str
    name: str

    @classmethod
    def create(cls, component_type: _ComponentType) -> ComponentId:
        """Create an ID with a name that is unique within the process.

        Components without a standard type should pass their class. Create one ID per component and reuse it.
        """
        type_name = (
            component_type.value if isinstance(component_type, OtelComponentTypeValues) else component_type.__qualname__
        )
        with _component_counter_lock:
            count = _component_counter[type_name]
            _component_counter[type_name] = count + 1
        return cls(type=type_name, name=f"{type_name}/{count}")
