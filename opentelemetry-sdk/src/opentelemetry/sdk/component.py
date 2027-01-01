# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from threading import Lock

_component_counter: Counter[str] = Counter()
_component_counter_lock = Lock()


@dataclass(frozen=True, slots=True)
class ComponentId:
    """Identifies an OpenTelemetry SDK component instance."""

    type: str
    name: str

    @classmethod
    def create(
        cls,
        component_type: str | type,
        *,
        name: str | None = None,
    ) -> ComponentId:
        """Create an identity for a new component instance.

        Args:
            component_type: A standardized component type or a Python
                class from which to derive the component type.
            name: An optional application-configured component name.
                Applications should choose a name unique within the SDK.
        """
        type_name = (
            component_type
            if isinstance(component_type, str)
            else f"{component_type.__module__}.{component_type.__qualname__}"
        )
        if name is None:
            with _component_counter_lock:
                count = _component_counter[type_name]
                _component_counter[type_name] = count + 1
            name = f"{type_name}/{count}"
        return cls(type=type_name, name=name)
