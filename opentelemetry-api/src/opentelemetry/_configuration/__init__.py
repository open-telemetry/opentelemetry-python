# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

"""
The OpenTelemetry Instrumentation Configuration API gives instrumentation
libraries read access to the ``instrumentation/development`` node of a
declarative configuration file.

The :class:`.ConfigProvider` holds a :class:`.ConfigProperties`, a typed read
view over that node. During initialization, an instrumentation library
can read its own configuration under the ``python`` key::

    from opentelemetry._configuration import get_config_provider

    provider = get_config_provider()
    example = provider.get_instrumentation_config("example")
    enabled = example.get_bool("enabled")
    general = provider.get_general_instrumentation_config()
    stability = general.get_string("stability_opt_in_list")

Both accessors return empty properties for missing sections. Calling
``provider.get_instrumentation_config()`` without a name returns the full
``instrumentation/development`` node.

The provider is installed by whatever applies a declarative configuration, such
as ``opentelemetry.configuration.configure_sdk`` in the
``opentelemetry-configuration`` package. Until one is installed,
:func:`.get_config_provider` returns a :class:`.NoOpConfigProvider` exposing
empty configuration, so an instrumentation library never needs the SDK or a
configuration file to be present.

``ConfigProvider`` is at Development stability in the specification
(https://github.com/open-telemetry/opentelemetry-specification/blob/main/specification/configuration/api.md),
which is why this module carries a leading underscore.
"""

from opentelemetry._configuration._internal import (
    ConfigProperties,
    ConfigProvider,
    NoOpConfigProvider,
    get_config_provider,
    set_config_provider,
)

__all__ = [
    "ConfigProperties",
    "ConfigProvider",
    "NoOpConfigProvider",
    "get_config_provider",
    "set_config_provider",
]
