# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0
"""Public names of the log record export pipeline."""

from opentelemetry.sdk.logs._internal.export import (
    BatchLogRecordProcessor,
    ConsoleLogRecordExporter,
    LogRecordExporter,
    LogRecordExportResult,
    SimpleLogRecordProcessor,
)

# The point module is not in the export directory to avoid a circular import.
from opentelemetry.sdk.logs._internal.export.in_memory_log_exporter import (
    InMemoryLogRecordExporter,
)

for _obj in [
    BatchLogRecordProcessor,
    ConsoleLogRecordExporter,
    InMemoryLogRecordExporter,
    LogRecordExporter,
    LogRecordExportResult,
    SimpleLogRecordProcessor,
]:
    _obj.__module__ = __name__

__all__ = [
    "BatchLogRecordProcessor",
    "ConsoleLogRecordExporter",
    "InMemoryLogRecordExporter",
    "LogRecordExportResult",
    "LogRecordExporter",
    "SimpleLogRecordProcessor",
]
