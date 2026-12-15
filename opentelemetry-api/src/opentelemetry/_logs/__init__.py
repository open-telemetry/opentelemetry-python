# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0
"""
Deprecated alias of :mod:`opentelemetry.logs`.

.. deprecated:: 1.46.0
    This module will be removed in a future release. Use
    :mod:`opentelemetry.logs` instead.
"""

from __future__ import annotations

import warnings
from typing import TYPE_CHECKING

# pylint: disable-next=useless-import-alias
from opentelemetry._logs import severity as severity
from opentelemetry.logs import (
    Logger,
    LoggerProvider,
    LogRecord,
    NoOpLogger,
    NoOpLoggerProvider,
    SeverityNumber,
    get_logger_provider,
    set_logger_provider,
)
from opentelemetry.logs import get_logger as _get_logger

if TYPE_CHECKING:
    from opentelemetry.util.types import Attributes

warnings.warn(
    "The opentelemetry._logs module is deprecated since version 1.46.0 "
    "and will be removed in a future release. "
    "Use opentelemetry.logs instead.",
    DeprecationWarning,
    stacklevel=2,
)


def get_logger(
    instrumenting_module_name: str,
    instrumenting_library_version: str | None = None,
    logger_provider: LoggerProvider | None = None,
    schema_url: str | None = None,
    attributes: Attributes = None,
) -> Logger:
    """Deprecated alias of :func:`opentelemetry.logs.get_logger`."""
    return _get_logger(
        instrumenting_module_name,
        version=instrumenting_library_version,
        logger_provider=logger_provider,
        schema_url=schema_url,
        attributes=attributes,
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
