# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import dataclasses
import logging
import os
import sys
from collections.abc import Callable, Iterator
from typing import Any
from urllib import parse

from opentelemetry.configuration._common import _include_exclude_predicate, load_entry_point
from opentelemetry.configuration._exceptions import ConfigurationError
from opentelemetry.configuration.models import (
    AttributeNameValue,
    AttributeType,
    ExperimentalResourceDetection,
    ExperimentalResourceDetector,
    IncludeExclude,
)
from opentelemetry.configuration.models import Resource as ResourceConfig
from opentelemetry.sdk.environment_variables import OTEL_SERVICE_NAME
from opentelemetry.sdk.resources import (
    _DEFAULT_RESOURCE,
    SERVICE_NAME,
    OsResourceDetector,
    ProcessResourceDetector,
    Resource,
    ServiceInstanceIdResourceDetector,
    _HostResourceDetector,
)
from opentelemetry.util.types import AnyValue

_logger = logging.getLogger(__name__)


def _as_string(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _as_bool(value: object) -> bool | None:
    return value if isinstance(value, bool) else None


def _as_int(value: object) -> int | None:
    # bool is a subclass of int, but true/false are not integer values. An
    # integral float (3.0) is accepted, matching JSON Schema's notion of integer.
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def _as_double(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


# Maps AttributeType to (element converter, is array). A converter returns
# None when the value does not match the type.
_ATTRIBUTE_TYPES: dict[AttributeType, tuple[Callable[[object], object | None], bool]] = {
    AttributeType.string: (_as_string, False),
    AttributeType.bool: (_as_bool, False),
    AttributeType.int: (_as_int, False),
    AttributeType.double: (_as_double, False),
    AttributeType.string_array: (_as_string, True),
    AttributeType.bool_array: (_as_bool, True),
    AttributeType.int_array: (_as_int, True),
    AttributeType.double_array: (_as_double, True),
}


def _validate_attribute_value(attr: AttributeNameValue) -> object:
    """Validate an attribute value against its declared type and normalize it.

    The value must match the declared type, when type is omitted, string is
    used. Values are never converted across types (e.g. 42 is not a string and
    "true" is not a bool), a mismatch raises ConfigurationError.
    """
    attr_type = attr.type or AttributeType.string
    convert, is_array = _ATTRIBUTE_TYPES[attr_type]
    if is_array:
        if isinstance(attr.value, list):
            items = [convert(item) for item in attr.value]
            if None not in items:
                return items
    else:
        converted = convert(attr.value)
        if converted is not None:
            return converted
    message = f"Resource attribute '{attr.name}' has value {attr.value!r} that does not match type '{attr_type.value}'"
    # A number or bool where a string is expected is usually an unquoted
    # YAML scalar, e.g. value: ${APP_VERSION} with APP_VERSION=2.
    if attr_type is AttributeType.string and isinstance(attr.value, (bool, int, float)):
        if attr.type is None:
            message += " (the default when type is omitted)"
        message += ', quote the value (e.g. "${VAR}") or set type'
    raise ConfigurationError(message)


def _parse_attributes_list(attributes_list: str) -> dict[str, str]:
    """Parse a comma-separated key=value string into a dict.

    Format is the same as OTEL_RESOURCE_ATTRIBUTES: key=value,key=value
    Values are always strings (no type coercion).
    """
    result: dict[str, str] = {}
    for item in attributes_list.split(","):
        item = item.strip()
        if not item:
            continue
        if "=" not in item:
            _logger.warning(
                "Invalid resource attribute pair in attributes_list: %s",
                item,
            )
            continue
        key, value = item.split("=", maxsplit=1)
        result[key.strip()] = parse.unquote(value.strip())
    return result


def create_resource(config: ResourceConfig | None) -> Resource:
    """Create an SDK Resource from declarative config.

    Does NOT read OTEL_RESOURCE_ATTRIBUTES. Resource detectors are only run
    when explicitly listed under detection_development.detectors in the config.
    Starts from SDK telemetry defaults (telemetry.sdk.*), merges any detected
    attributes, then merges explicit config attributes on top (highest priority).

    Args:
        config: Resource config from the parsed config file, or None.

    Returns:
        A Resource with SDK defaults, optional detector attributes, and any
        config-specified attributes merged in priority order.

    Raises:
        ConfigurationError: If an attribute value does not match its declared
            type (string when type is omitted).
    """
    # Spec requires service.name to always be present; detectors and explicit
    # config attributes can override this default.
    executable_name = os.path.basename(sys.executable) if sys.executable else None
    default_service_name = f"unknown_service:{executable_name}" if executable_name else "unknown_service"
    base = _DEFAULT_RESOURCE.merge(Resource({SERVICE_NAME: default_service_name}))

    if config is None:
        # pylint: disable=protected-access
        base._set_fork_resource_factory(lambda: base)  # pyright: ignore[reportPrivateUsage]
        return base

    # attributes_list is lower priority; explicit attributes overwrite conflicts.
    config_attrs: dict[str, object] = {}
    if config.attributes_list:
        config_attrs.update(_parse_attributes_list(config.attributes_list))

    if config.attributes:
        for attr in config.attributes:
            # An unset ${VAR} with no default substitutes an empty value that
            # the YAML parser reads as null. Skip such attributes rather than
            # inserting a None (or coercing it into garbage like "None"/0).
            if attr.value is None:
                _logger.warning(
                    "Ignoring resource attribute '%s' with empty value",
                    attr.name,
                )
                continue
            config_attrs[attr.name] = _validate_attribute_value(attr)

    schema_url = config.schema_url

    # Run detectors only if detection_development is configured. Collect all
    # detected attributes, apply the include/exclude filter, then merge before
    # config attributes so explicit values always win.
    result, detector_stages = _build_detected_resource(base, config.detection_development)

    config_resource = Resource(config_attrs, schema_url)  # type: ignore[arg-type]
    final = result.merge(config_resource)
    return _attach_fork_refresh(final, base, config_resource, config.detection_development, detector_stages)


def _build_detected_resource(
    base: Resource,
    detection: ExperimentalResourceDetection | None,
) -> tuple[Resource, list[dict[str, AnyValue] | Callable[[], dict[str, AnyValue]]]]:
    """Detect configured resource attributes and retain ordered refresh stages."""
    detected_attrs: dict[str, AnyValue] = {}
    detector_stages: list[dict[str, AnyValue] | Callable[[], dict[str, AnyValue]]] = []
    if detection and detection.detectors:
        for detector_config in detection.detectors:
            for is_dynamic, detect in _detector_stages(detector_config):
                attrs = dict(detect())
                detected_attrs.update(attrs)
                detector_stages.append(detect if is_dynamic else attrs)

    filtered = _filter_attributes(detected_attrs, detection.attributes if detection else None)
    result = base.merge(Resource(filtered)) if filtered else base
    return result, detector_stages


def _attach_fork_refresh(
    resource: Resource,
    base: Resource,
    config_resource: Resource,
    detection: ExperimentalResourceDetection | None,
    detector_stages: list[dict[str, AnyValue] | Callable[[], dict[str, AnyValue]]],
) -> Resource:
    """Attach the declarative strategy for refreshing this resource after fork."""
    if not detection:
        # pylint: disable=protected-access
        resource._set_fork_resource_factory(lambda: resource)  # pyright: ignore[reportPrivateUsage]
        return resource

    cached_pid = os.getpid()
    cached_resource = resource

    def refresh_resource() -> Resource:
        nonlocal cached_pid, cached_resource
        pid = os.getpid()
        if pid == cached_pid:
            return cached_resource
        detected: dict[str, AnyValue] = {}
        for stage in detector_stages:
            attrs = stage() if callable(stage) else stage
            detected.update(attrs)
        filtered = _filter_attributes(detected, detection.attributes)
        refreshed = base.merge(Resource(filtered)) if filtered else base
        refreshed = refreshed.merge(config_resource)
        cached_pid = pid
        cached_resource = refreshed
        # pylint: disable=protected-access
        refreshed._set_fork_resource_factory(refresh_resource)  # pyright: ignore[reportPrivateUsage]
        return refreshed

    # pylint: disable=protected-access
    resource._set_fork_resource_factory(refresh_resource)  # pyright: ignore[reportPrivateUsage]
    return resource


def _detect_service(_config: Any) -> dict[str, AnyValue]:
    """Service detector: generates instance ID and reads OTEL_SERVICE_NAME."""
    attrs: dict[str, AnyValue] = dict(ServiceInstanceIdResourceDetector().detect().attributes)
    if service_name := os.environ.get(OTEL_SERVICE_NAME):
        attrs[SERVICE_NAME] = service_name
    return attrs


_RESOURCE_DETECTOR_REGISTRY: dict[str, Callable[[Any], dict[str, AnyValue]]] = {
    "service": _detect_service,
    "host": lambda _: dict(_HostResourceDetector().detect().merge(OsResourceDetector().detect()).attributes),
    "process": lambda _: dict(ProcessResourceDetector().detect().attributes),
}

# Schema detector names whose providers register under a different entry point name.
_DETECTOR_ENTRY_POINT_NAMES: dict[str, str] = {
    "container": "containerid",
}


def _load_detector(name: str) -> type | None:
    """Load a resource detector class by its config name.

    Returns None, after logging a warning, when the detector cannot be loaded,
    so that an unrecognized detector does not fail SDK construction.
    """
    try:
        return load_entry_point(
            "opentelemetry_resource_detector",
            _DETECTOR_ENTRY_POINT_NAMES.get(name, name),
        )
    except ConfigurationError as exc:
        _logger.warning(
            "Resource detector '%s' could not be loaded and will be ignored: %s",
            name,
            exc,
        )
        return None


def _detector_stages(
    detector_config: ExperimentalResourceDetector,
) -> Iterator[tuple[bool, Callable[[], dict[str, AnyValue]]]]:
    """Yield detectors in configuration order with fork eligibility."""
    for field in dataclasses.fields(detector_config):
        if not field.init:
            continue

        value = getattr(detector_config, field.name, None)
        if value is None:
            continue
        if field.name in _RESOURCE_DETECTOR_REGISTRY:
            yield (
                field.name in ("process", "service"),
                lambda value=value, name=field.name: _RESOURCE_DETECTOR_REGISTRY[name](value),
            )
        elif (cls := _load_detector(field.name)) is not None:
            detector = cls(**(value or {}))
            yield (
                detector.is_process_dependent(),
                lambda detector=detector: dict(detector.detect().attributes),
            )

    for name, plugin_config in detector_config.additional_properties.items():
        if (cls := _load_detector(name)) is not None:
            detector = cls(**(plugin_config or {}))
            yield (
                detector.is_process_dependent(),
                lambda detector=detector: dict(detector.detect().attributes),
            )


def _filter_attributes(attrs: dict[str, AnyValue], filter_config: IncludeExclude | None) -> dict[str, AnyValue]:
    """Filter detected attribute keys using include/exclude glob patterns.

    Mirrors other SDK IncludeExcludePredicate.createPatternMatching behavior:
    - No filter config (attributes absent) → include all detected attributes.
    - included patterns are checked first; excluded patterns are applied after.
    - An empty included list is treated as "include everything".
    """
    if filter_config is None:
        return attrs

    included = filter_config.included
    excluded = filter_config.excluded

    if not included and not excluded:
        return attrs

    matches = _include_exclude_predicate(filter_config)
    return {key: value for key, value in attrs.items() if matches(key)}
