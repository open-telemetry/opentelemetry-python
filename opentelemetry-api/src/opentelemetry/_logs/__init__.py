# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0
"""
Deprecated alias of :mod:`opentelemetry.logs`.

.. deprecated:: 1.46.0
    This module will be removed in a future release. Use
    :mod:`opentelemetry.logs` instead.
"""

import warnings
from functools import wraps

# pylint: disable-next=useless-import-alias
from opentelemetry._logs import severity as severity
from opentelemetry.logs import (
    Logger,
    LoggerProvider,
    LogRecord,
    NoOpLogger,
    NoOpLoggerProvider,
    SeverityNumber,
    get_logger,
    set_logger_provider,
)
from opentelemetry.logs import (
    get_logger_provider as _get_logger_provider,
)
from opentelemetry.logs._internal import (
    _PROXY_LOGGER_PROVIDER,
)
from opentelemetry.logs._internal import (
    ProxyLoggerProvider as _ProxyLoggerProvider,
)


class _LegacyProxyLoggerProvider(_ProxyLoggerProvider):
    pass


_LegacyProxyLoggerProvider.__name__ = "ProxyLoggerProvider"
_LegacyProxyLoggerProvider.__module__ = "opentelemetry._logs._internal"
_LEGACY_PROXY_LOGGER_PROVIDER = _LegacyProxyLoggerProvider()


@wraps(_get_logger_provider)
def get_logger_provider() -> LoggerProvider:
    provider = _get_logger_provider()
    if provider is _PROXY_LOGGER_PROVIDER:
        return _LEGACY_PROXY_LOGGER_PROVIDER
    return provider


warnings.warn(
    "The opentelemetry._logs module is deprecated since version 1.46.0 "
    "and will be removed in a future release. "
    "Use opentelemetry.logs instead.",
    DeprecationWarning,
    stacklevel=2,
)

__all__ = [
    "LogRecord",
    "Logger",
    "LoggerProvider",
    "NoOpLogger",
    "NoOpLoggerProvider",
    "SeverityNumber",
    "get_logger",
    "get_logger_provider",
    "set_logger_provider",
]
