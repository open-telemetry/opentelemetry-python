# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

"""Read view over declarative instrumentation configuration.

Implements the spec's ``ConfigProvider`` / ``ConfigProperties`` API
(https://github.com/open-telemetry/opentelemetry-specification/blob/main/specification/configuration/api.md):
a stateless, typed read view over the parsed ``instrumentation`` node of a
declarative configuration, plus a global ``ConfigProvider`` that makes it
retrievable by instrumentation code.

``ConfigProperties`` wraps a mapping (a parsed sub-tree of the config) and
exposes typed getters that return ``None`` when a key is absent or cannot
be coerced to the requested type, matching the spec's "return null" and
Java's ``DeclarativeConfigProperties`` semantics.
"""

from __future__ import annotations

from collections.abc import Mapping
from logging import getLogger
from typing import Any

from opentelemetry.util._once import Once

_logger = getLogger(__name__)


class ConfigProperties:
    """A typed read view over a parsed configuration sub-tree.

    Wraps a mapping of configuration keys to values. Typed getters coerce
    the stored value to the requested type and return ``None`` when the key
    is missing or the value has an incompatible type. ``get_config`` returns
    a nested :class:`ConfigProperties` for a sub-mapping, enabling traversal
    of the full instrumentation tree.

    A getter returns ``None`` both for an absent key and for a key that is
    present with a null value. Use ``name in properties`` or :meth:`keys` to
    tell those two cases apart.
    """

    def __init__(self, properties: Mapping[str, Any] | None = None) -> None:
        self._properties: dict[str, Any] = dict(properties) if properties is not None else {}

    @staticmethod
    def _log_type_mismatch(name: str, value: Any, expected: str) -> None:
        _logger.warning(
            "Config property %r has type %s, expected %s; ignoring.",
            name,
            type(value).__name__,
            expected,
        )

    @staticmethod
    def _as_string(value: Any) -> str | None:
        return value if isinstance(value, str) else None

    @staticmethod
    def _as_bool(value: Any) -> bool | None:
        return value if isinstance(value, bool) else None

    @staticmethod
    def _as_int(value: Any) -> int | None:
        # ``bool`` is a subclass of ``int`` in Python but is not an integer
        # value for config purposes, so it is rejected.
        if isinstance(value, bool):
            return None
        return value if isinstance(value, int) else None

    @staticmethod
    def _as_float(value: Any) -> float | None:
        if isinstance(value, bool):
            return None
        if isinstance(value, (int, float)):
            return float(value)
        return None

    def get_string(self, name: str) -> str | None:
        """Return the value of ``name`` as a ``str``, or ``None``.

        Logs a warning if ``name`` is present with an incompatible type.
        """
        value = self._properties.get(name)
        result = self._as_string(value)
        if result is None and value is not None:
            self._log_type_mismatch(name, value, "string")
        return result

    def get_bool(self, name: str) -> bool | None:
        """Return the value of ``name`` as a ``bool``, or ``None``.

        Logs a warning if ``name`` is present with an incompatible type.
        """
        value = self._properties.get(name)
        result = self._as_bool(value)
        if result is None and value is not None:
            self._log_type_mismatch(name, value, "bool")
        return result

    def get_int(self, name: str) -> int | None:
        """Return the value of ``name`` as an ``int``, or ``None``.

        ``bool`` values are rejected (they are not treated as integers). Logs
        a warning if ``name`` is present with an incompatible type.
        """
        value = self._properties.get(name)
        result = self._as_int(value)
        if result is None and value is not None:
            self._log_type_mismatch(name, value, "int")
        return result

    def get_float(self, name: str) -> float | None:
        """Return the value of ``name`` as a ``float``, or ``None``.

        Accepts ``int`` values (widened to ``float``); rejects ``bool``. Logs
        a warning if ``name`` is present with an incompatible type.
        """
        value = self._properties.get(name)
        result = self._as_float(value)
        if result is None and value is not None:
            self._log_type_mismatch(name, value, "float")
        return result

    def get_config(self, name: str) -> ConfigProperties | None:
        """Return the sub-mapping at ``name`` as :class:`ConfigProperties`.

        Returns ``None`` when ``name`` is absent or its value is not a
        mapping. Logs a warning if ``name`` is present with an
        incompatible type.
        """
        value = self._properties.get(name)
        if value is None:
            return None
        if isinstance(value, Mapping):
            return ConfigProperties(value)
        self._log_type_mismatch(name, value, "mapping")
        return None

    def get_config_list(self, name: str) -> list[ConfigProperties] | None:
        """Return the list at ``name`` as a list of :class:`ConfigProperties`.

        Every element must be a mapping. An empty mapping is
        valid and yields an empty view. Returns ``None`` when ``name`` is
        absent, is not a list, or holds an element that is not a mapping (a
        null element included). Logs a warning naming the offending element.
        """
        value = self._properties.get(name)
        if value is None:
            return None
        if not isinstance(value, list):
            self._log_type_mismatch(name, value, "list of mappings")
            return None
        result: list[ConfigProperties] = []
        for index, item in enumerate(value):
            if isinstance(item, Mapping):
                result.append(ConfigProperties(item))
            else:
                self._log_type_mismatch(f"{name}[{index}]", item, "mapping")
                return None
        return result

    def get_string_list(self, name: str) -> list[str] | None:
        """Return the sequence at ``name`` as a list of ``str``.

        Incompatible elements are skipped. An empty list returns ``[]``.
        Returns ``None`` for a missing key, a non-list value, or a non-empty
        list with no compatible elements.
        """
        return self._scalar_list(name, self._as_string)

    def get_bool_list(self, name: str) -> list[bool] | None:
        """Return the sequence at ``name`` as a list of ``bool``.

        Incompatible elements are skipped. An empty list returns ``[]``.
        Returns ``None`` for a missing key, a non-list value, or a non-empty
        list with no compatible elements.
        """
        return self._scalar_list(name, self._as_bool)

    def get_int_list(self, name: str) -> list[int] | None:
        """Return the sequence at ``name`` as a list of ``int``.

        Booleans are excluded.
        Incompatible elements are skipped. An empty list returns ``[]``.
        Returns ``None`` for a missing key, a non-list value, or a non-empty
        list with no compatible elements.
        """
        return self._scalar_list(name, self._as_int)

    def get_float_list(self, name: str) -> list[float] | None:
        """Return the sequence at ``name`` as a list of ``float``.

        Integers are converted to floats.
        Incompatible elements are skipped. An empty list returns ``[]``.
        Returns ``None`` for a missing key, a non-list value, or a non-empty
        list with no compatible elements.
        """
        return self._scalar_list(name, self._as_float)

    def _scalar_list(self, name: str, coerce) -> list | None:
        value = self._properties.get(name)
        if value is None:
            return None
        if not isinstance(value, list):
            self._log_type_mismatch(name, value, "list of scalars")
            return None
        if not value:
            return []
        result: list = []
        for item in value:
            coerced = coerce(item)
            if coerced is not None:
                result.append(coerced)
        return result or None

    def keys(self) -> set[str]:
        """Return the set of property keys present in this view."""
        return set(self._properties.keys())

    def __contains__(self, name: object) -> bool:
        return name in self._properties

    def __repr__(self) -> str:
        return f"ConfigProperties(keys={self.keys()!r})"


class ConfigProvider:
    """Holds the instrumentation :class:`ConfigProperties` for global access."""

    def __init__(self, instrumentation_config: ConfigProperties) -> None:
        self._instrumentation_config = instrumentation_config

    def get_instrumentation_config(self, name: str | None = None) -> ConfigProperties:
        """Return the full ``instrumentation/development`` node or a Python instrumentation's settings.

        With a name, return the mapping under ``python`` for that instrumentation,
        or empty properties if the mapping is absent.
        """
        if name is None:
            return self._instrumentation_config
        python_config = self._instrumentation_config.get_config("python")
        if python_config is None:
            return ConfigProperties()
        return python_config.get_config(name) or ConfigProperties()

    def get_general_instrumentation_config(self) -> ConfigProperties:
        """Return the ``general`` instrumentation settings or empty properties if absent."""
        return self._instrumentation_config.get_config("general") or ConfigProperties()


class NoOpConfigProvider(ConfigProvider):
    """A :class:`ConfigProvider` exposing empty instrumentation config.

    Mirrors ``NoOpTracerProvider`` and Java's ``ConfigProvider.noop()`` — an
    explicit no-op for callers that want an empty provider.
    """

    def __init__(self) -> None:
        super().__init__(ConfigProperties())


_CONFIG_PROVIDER_SET_ONCE = Once()
_CONFIG_PROVIDER: ConfigProvider = NoOpConfigProvider()


def set_config_provider(config_provider: ConfigProvider) -> None:
    """Set the global :class:`ConfigProvider`.

    This can only be done once; a warning is logged on any further attempt and
    the existing provider is kept, matching the set-once behavior of the other
    OpenTelemetry globals (e.g. :func:`opentelemetry.trace.set_tracer_provider`).
    """

    def set_cp() -> None:
        global _CONFIG_PROVIDER  # pylint: disable=global-statement
        _CONFIG_PROVIDER = config_provider

    did_set = _CONFIG_PROVIDER_SET_ONCE.do_once(set_cp)

    if not did_set:
        _logger.warning("Overriding of current ConfigProvider is not allowed")


def get_config_provider() -> ConfigProvider:
    """Return the global :class:`ConfigProvider`.

    Before registration this returns a :class:`NoOpConfigProvider`. Call
    this function again after registration to obtain the installed provider.
    """
    return _CONFIG_PROVIDER
