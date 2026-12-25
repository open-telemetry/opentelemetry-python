# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

"""Top-level orchestrator for declarative SDK configuration.

Takes a parsed ``OpenTelemetryConfiguration`` and applies it by calling
each per-signal ``configure_*`` factory in order. This is the single
entry point for "apply this config" on the declarative path.
"""

from __future__ import annotations

from collections.abc import Mapping
from logging import CRITICAL, DEBUG, ERROR, INFO, WARNING, getLogger

from opentelemetry._configuration import (
    ConfigProperties,
    ConfigProvider,
    set_config_provider,
)
from opentelemetry._configuration._internal import _node_to_mapping
from opentelemetry.configuration._common import _RAW_MAPPING_ATTRIBUTE
from opentelemetry.configuration._logger_provider import (
    configure_logger_provider,
)
from opentelemetry.configuration._meter_provider import (
    configure_meter_provider,
)
from opentelemetry.configuration._propagator import configure_propagator
from opentelemetry.configuration._resource import create_resource
from opentelemetry.configuration._tracer_provider import (
    configure_tracer_provider,
)
from opentelemetry.configuration.instrumentation import (
    configure_instrumentation,
)
from opentelemetry.configuration.models import (
    OpenTelemetryConfiguration,
    SeverityNumber,
)

_logger = getLogger(__name__)

# Maps OTel SeverityNumber groups to Python logging levels.
# The numbered variants (debug2, info3, …) are sub-levels within the same
# Python tier, so they collapse to the same level constant.
_SEVERITY_TO_LOGGING_LEVEL: dict[SeverityNumber, int] = {
    SeverityNumber.trace: DEBUG,
    SeverityNumber.trace2: DEBUG,
    SeverityNumber.trace3: DEBUG,
    SeverityNumber.trace4: DEBUG,
    SeverityNumber.debug: DEBUG,
    SeverityNumber.debug2: DEBUG,
    SeverityNumber.debug3: DEBUG,
    SeverityNumber.debug4: DEBUG,
    SeverityNumber.info: INFO,
    SeverityNumber.info2: INFO,
    SeverityNumber.info3: INFO,
    SeverityNumber.info4: INFO,
    SeverityNumber.warn: WARNING,
    SeverityNumber.warn2: WARNING,
    SeverityNumber.warn3: WARNING,
    SeverityNumber.warn4: WARNING,
    SeverityNumber.error: ERROR,
    SeverityNumber.error2: ERROR,
    SeverityNumber.error3: ERROR,
    SeverityNumber.error4: ERROR,
    SeverityNumber.fatal: CRITICAL,
    SeverityNumber.fatal2: CRITICAL,
    SeverityNumber.fatal3: CRITICAL,
    SeverityNumber.fatal4: CRITICAL,
}


def configure_sdk(config: OpenTelemetryConfiguration) -> None:
    """Configure the global SDK from a parsed declarative configuration.

    Builds a :class:`Resource` from ``config.resource`` and applies it to
    each signal provider. Sets the global tracer provider, meter provider,
    logger provider, and text map propagator from their respective config
    sections. Sections absent from the config (``None``) leave the
    corresponding global untouched — matching the spec's "noop default"
    behavior. When not disabled, the global
    :class:`opentelemetry._configuration.ConfigProvider` is set,
    exposing the ``instrumentation/development`` config node as a read view
    (empty when absent) for instrumentation libraries to consume. That view
    holds the node as the file wrote it, so a caller can tell a key the file
    omitted from a key the file set to null. Changes made to
    ``config.instrumentation_development`` after ``load_config_file`` are not
    reflected in that view.

    Honors the top-level ``disabled`` flag: when true, the function returns
    early without setting any globals. Otherwise the ``log_level`` field is
    applied to the internal ``opentelemetry`` logger to control the verbosity
    of SDK self-diagnostics. When ``log_level`` is omitted, ``INFO`` is used.

    Args:
        config: Parsed ``OpenTelemetryConfiguration`` (typically from
            ``load_config_file``).

    Example:
        >>> from opentelemetry.configuration.file import (
        ...     load_config_file,
        ...     configure_sdk,
        ... )
        >>> config = load_config_file("otel-config.yaml")
        >>> configure_sdk(config)
    """
    if config.disabled:
        _logger.warning("Declarative configuration has disabled=true; skipping SDK setup.")
        return

    log_level = config.log_level if config.log_level is not None else SeverityNumber.info
    getLogger("opentelemetry").setLevel(_SEVERITY_TO_LOGGING_LEVEL[log_level])

    global_attribute_limits = config.attribute_limits
    resource = create_resource(config.resource)
    configure_tracer_provider(config.tracer_provider, resource, global_attribute_limits)
    configure_meter_provider(config.meter_provider, resource)
    configure_logger_provider(config.logger_provider, resource, global_attribute_limits)
    configure_propagator(config.propagator)
    # Read the instrumentation node from the mapping the file was parsed into,
    # so the view holds only the keys the file wrote. The typed model reports a
    # field for every language the schema defines, which would make a key the
    # file never mentioned indistinguishable from one written as null. Fall
    # back to the model when the caller built it by hand.
    raw_mapping = getattr(config, _RAW_MAPPING_ATTRIBUTE, None)
    if isinstance(raw_mapping, Mapping):
        instrumentation_node = raw_mapping.get("instrumentation/development")
    else:
        instrumentation_node = config.instrumentation_development
    set_config_provider(ConfigProvider(ConfigProperties(_node_to_mapping(instrumentation_node))))
    configure_instrumentation(config.instrumentation_development)
