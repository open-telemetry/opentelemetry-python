# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0
"""
Deprecated alias of :mod:`opentelemetry.exporter.otlp.json.http.log_exporter`.

.. deprecated:: 0.67b0
    This module will be removed in a future release. Use
    :mod:`opentelemetry.exporter.otlp.json.http.log_exporter` instead.
"""

import warnings

from opentelemetry.exporter.otlp.json.http.log_exporter import (
    OTLPLogExporter,
)

warnings.warn(
    "The opentelemetry.exporter.otlp.json.http._log_exporter module is deprecated since version 0.67b0 "
    "and will be removed in a future release. "
    "Use opentelemetry.exporter.otlp.json.http.log_exporter instead.",
    DeprecationWarning,
    stacklevel=2,
)

__all__ = [
    "OTLPLogExporter",
]
