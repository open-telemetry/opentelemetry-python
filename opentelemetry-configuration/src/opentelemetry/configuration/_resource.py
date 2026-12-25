# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import dataclasses
import logging
import os
import sys
from collections.abc import Callable
from typing import Any
from urllib import parse

from opentelemetry.configuration._common import _include_exclude_predicate, load_entry_point
from opentelemetry.configuration._exceptions import ConfigurationError
from opentelemetry.configuration.models import (
    AttributeNameValue,
    AttributeType,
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
    ResourceDetector,
    ServiceInstanceIdResourceDetector,
    ServiceNameFallbackDetector,
    _apply_service_name_fallbacks,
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
        result[parse.unquote(key.strip())] = parse.unquote(value.strip())
    return result


def create_resource(config: ResourceConfig | None) -> Resource:
    """Create an SDK Resource from declarative config.

    Does NOT read OTEL_RESOURCE_ATTRIBUTES. Resource detectors are only run
    when explicitly listed under detection_development.detectors in the config.
    Starts from SDK telemetry defaults (telemetry.sdk.*), merges any detected
    attributes, then merges explicit config attributes on top (highest priority).
    Listed ServiceNameFallbackDetector detectors run last, only if service.name
    is still unset. Unlike other detectors, a fallback that raises or times out
    is logged and skipped, as in Resource.create.

    Args:
        config: Resource config from the parsed config file, or None.

    Returns:
        A Resource with SDK defaults, optional detector attributes, and any
        config-specified attributes merged in priority order.

    Raises:
        ConfigurationError: If an attribute value does not match its declared
            type (string when type is omitted).
    """
    if config is None:
        return _with_default_service_name(_DEFAULT_RESOURCE)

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
    result = _DEFAULT_RESOURCE
    fallback_detectors: list[ServiceNameFallbackDetector] = []
    include_attribute = None
    if config.detection_development:
        detected_attrs: dict[str, object] = {}
        if config.detection_development.detectors:
            for detector_config in config.detection_development.detectors:
                _run_detectors(detector_config, detected_attrs, fallback_detectors)

        filter_config = config.detection_development.attributes
        if filter_config is not None:
            include_attribute = _include_exclude_predicate(filter_config)
        filtered = _filter_attributes(detected_attrs, filter_config)
        if filtered:
            result = result.merge(Resource(filtered))  # type: ignore[arg-type]

    config_resource = Resource(config_attrs, schema_url)  # type: ignore[arg-type]
    result = _apply_service_name_fallbacks(result.merge(config_resource), fallback_detectors, include_attribute)
    return _with_default_service_name(result)


def _with_default_service_name(resource: Resource) -> Resource:
    # Spec requires service.name to always be present; detectors and explicit
    # config attributes take precedence over this default.
    if resource.attributes.get(SERVICE_NAME):
        return resource
    executable_name = os.path.basename(sys.executable) if sys.executable else None
    default_service_name = f"unknown_service:{executable_name}" if executable_name else "unknown_service"
    return resource.merge(Resource({SERVICE_NAME: default_service_name}))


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


def _run_detectors(
    detector_config: ExperimentalResourceDetector,
    detected_attrs: dict[str, object],
    fallback_detectors: list[ServiceNameFallbackDetector],
) -> None:
    """Run detectors present in a single detector config entry.

    Known detectors (service, host, process) are handled directly via
    _RESOURCE_DETECTOR_REGISTRY. All other detectors — including known
    schema fields like container that require contrib packages, and
    unknown plugin detectors captured in additional_properties — are
    loaded via the ``opentelemetry_resource_detector`` entry point group.
    Detectors that cannot be loaded are skipped with a warning.

    The detected_attrs dict is updated in-place; later detectors overwrite
    earlier ones for the same key. ServiceNameFallbackDetector instances are
    not run here; they are appended to fallback_detectors instead.
    """
    for field in dataclasses.fields(detector_config):
        if not field.init:
            continue

        value = getattr(detector_config, field.name, None)
        if value is None:
            continue
        if field.name in _RESOURCE_DETECTOR_REGISTRY:
            detected_attrs.update(_RESOURCE_DETECTOR_REGISTRY[field.name](value))
        elif (cls := _load_detector(field.name)) is not None:
            _run_or_defer(cls(**(value or {})), detected_attrs, fallback_detectors)

    for name, plugin_config in detector_config.additional_properties.items():
        if (cls := _load_detector(name)) is not None:
            _run_or_defer(cls(**(plugin_config or {})), detected_attrs, fallback_detectors)


def _filter_attributes(attrs: dict[str, object], filter_config: IncludeExclude | None) -> dict[str, object]:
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


def _run_or_defer(
    detector: ResourceDetector,
    detected_attrs: dict[str, object],
    fallback_detectors: list[ServiceNameFallbackDetector],
) -> None:
    if isinstance(detector, ServiceNameFallbackDetector):
        fallback_detectors.append(detector)
    else:
        detected_attrs.update(detector.detect().attributes)
