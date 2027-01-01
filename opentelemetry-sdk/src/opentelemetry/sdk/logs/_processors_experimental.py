# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

"""Experimental log record processors. These may change without notice."""

import logging

from typing_extensions import Never

from opentelemetry.context import Context
from opentelemetry.logs import SeverityNumber
from opentelemetry.sdk.logs import LogRecordProcessor, ReadWriteLogRecord
from opentelemetry.sdk.util.instrumentation import InstrumentationScope
from opentelemetry.trace import get_current_span

_logger = logging.getLogger(__name__)


class EventToSpanEventBridgeLogRecordProcessor(LogRecordProcessor):
    """Copy named log records to the matching recording span as span events."""

    def __init__(self) -> None:
        self._shutdown = False

    def enabled(
        self,
        *,
        context: Context | None = None,
        instrumentation_scope: InstrumentationScope | None = None,
        severity_number: SeverityNumber | None = None,
        event_name: str | None = None,
    ) -> bool:
        return not self._shutdown and bool(event_name)

    def on_emit(self, log_record: ReadWriteLogRecord) -> None:
        record = log_record.log_record
        if self._shutdown or not record.event_name:
            return

        try:
            span = get_current_span(record.context)
            if not span.is_recording():
                return

            span_context = span.get_span_context()
            if (
                not span_context.is_valid
                or record.trace_id != span_context.trace_id
                or record.span_id != span_context.span_id
            ):
                return

            span.add_event(
                name=record.event_name,
                attributes=record.attributes,
                timestamp=record.timestamp if record.timestamp is not None else record.observed_timestamp,
            )
        except Exception:  # pylint: disable=broad-exception-caught
            _logger.exception("Exception while bridging a log record to a span event.")

    def shutdown(self, timeout_millis: float = 30_000, **_kwargs: Never) -> None:
        self._shutdown = True

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return True
