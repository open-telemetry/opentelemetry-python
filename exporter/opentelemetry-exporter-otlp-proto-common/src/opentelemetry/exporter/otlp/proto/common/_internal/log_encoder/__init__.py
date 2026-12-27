# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence

from opentelemetry.exporter.otlp.proto.common._internal import (
    _encode_attributes,
    _encode_instrumentation_scope,
    _encode_resource,
    _encode_span_id,
    _encode_trace_id,
    _encode_value,
)
from opentelemetry.logs import SeverityNumber
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import (
    ExportLogsServiceRequest,
)
from opentelemetry.proto.logs.v1.logs_pb2 import LogRecord as PB2LogRecord
from opentelemetry.proto.logs.v1.logs_pb2 import (
    ResourceLogs,
    ScopeLogs,
)
from opentelemetry.proto.logs.v1.logs_pb2 import (
    SeverityNumber as PB2SeverityNumber,
)
from opentelemetry.sdk.logs import ReadableLogRecord
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.util.instrumentation import InstrumentationScope

_SEVERITY_NUMBER_MAP = {
    SeverityNumber.UNSPECIFIED: PB2SeverityNumber.SEVERITY_NUMBER_UNSPECIFIED,
    SeverityNumber.TRACE: PB2SeverityNumber.SEVERITY_NUMBER_TRACE,
    SeverityNumber.TRACE2: PB2SeverityNumber.SEVERITY_NUMBER_TRACE2,
    SeverityNumber.TRACE3: PB2SeverityNumber.SEVERITY_NUMBER_TRACE3,
    SeverityNumber.TRACE4: PB2SeverityNumber.SEVERITY_NUMBER_TRACE4,
    SeverityNumber.DEBUG: PB2SeverityNumber.SEVERITY_NUMBER_DEBUG,
    SeverityNumber.DEBUG2: PB2SeverityNumber.SEVERITY_NUMBER_DEBUG2,
    SeverityNumber.DEBUG3: PB2SeverityNumber.SEVERITY_NUMBER_DEBUG3,
    SeverityNumber.DEBUG4: PB2SeverityNumber.SEVERITY_NUMBER_DEBUG4,
    SeverityNumber.INFO: PB2SeverityNumber.SEVERITY_NUMBER_INFO,
    SeverityNumber.INFO2: PB2SeverityNumber.SEVERITY_NUMBER_INFO2,
    SeverityNumber.INFO3: PB2SeverityNumber.SEVERITY_NUMBER_INFO3,
    SeverityNumber.INFO4: PB2SeverityNumber.SEVERITY_NUMBER_INFO4,
    SeverityNumber.WARN: PB2SeverityNumber.SEVERITY_NUMBER_WARN,
    SeverityNumber.WARN2: PB2SeverityNumber.SEVERITY_NUMBER_WARN2,
    SeverityNumber.WARN3: PB2SeverityNumber.SEVERITY_NUMBER_WARN3,
    SeverityNumber.WARN4: PB2SeverityNumber.SEVERITY_NUMBER_WARN4,
    SeverityNumber.ERROR: PB2SeverityNumber.SEVERITY_NUMBER_ERROR,
    SeverityNumber.ERROR2: PB2SeverityNumber.SEVERITY_NUMBER_ERROR2,
    SeverityNumber.ERROR3: PB2SeverityNumber.SEVERITY_NUMBER_ERROR3,
    SeverityNumber.ERROR4: PB2SeverityNumber.SEVERITY_NUMBER_ERROR4,
    SeverityNumber.FATAL: PB2SeverityNumber.SEVERITY_NUMBER_FATAL,
    SeverityNumber.FATAL2: PB2SeverityNumber.SEVERITY_NUMBER_FATAL2,
    SeverityNumber.FATAL3: PB2SeverityNumber.SEVERITY_NUMBER_FATAL3,
    SeverityNumber.FATAL4: PB2SeverityNumber.SEVERITY_NUMBER_FATAL4,
}


def encode_logs(
    batch: Sequence[ReadableLogRecord],
) -> ExportLogsServiceRequest:
    return ExportLogsServiceRequest(resource_logs=_encode_resource_logs(batch))


def _encode_log(readable_log_record: ReadableLogRecord) -> PB2LogRecord:
    span_id = (
        b"" if not readable_log_record.log_record.span_id else _encode_span_id(readable_log_record.log_record.span_id)
    )
    trace_id = (
        b""
        if not readable_log_record.log_record.trace_id
        else _encode_trace_id(readable_log_record.log_record.trace_id)
    )
    severity_number = (
        _SEVERITY_NUMBER_MAP[readable_log_record.log_record.severity_number]
        if readable_log_record.log_record.severity_number is not None
        else PB2SeverityNumber.SEVERITY_NUMBER_UNSPECIFIED
    )
    return PB2LogRecord(
        time_unix_nano=readable_log_record.log_record.timestamp or 0,
        observed_time_unix_nano=readable_log_record.log_record.observed_timestamp or 0,
        span_id=span_id,
        trace_id=trace_id,
        flags=int(readable_log_record.log_record.trace_flags),
        body=_encode_value(readable_log_record.log_record.body),
        severity_text=readable_log_record.log_record.severity_text or "",
        attributes=_encode_attributes(readable_log_record.log_record.attributes),
        dropped_attributes_count=readable_log_record.dropped_attributes,
        severity_number=severity_number,
        event_name=readable_log_record.log_record.event_name or "",
    )


def _encode_resource_logs(
    batch: Sequence[ReadableLogRecord],
) -> list[ResourceLogs]:
    sdk_resource_logs: defaultdict[Resource, defaultdict[InstrumentationScope | None, list[PB2LogRecord]]] = (
        defaultdict(lambda: defaultdict(list))
    )

    for readable_log in batch:
        sdk_resource = readable_log.resource
        sdk_instrumentation = readable_log.instrumentation_scope or None
        pb2_log = _encode_log(readable_log)

        sdk_resource_logs[sdk_resource][sdk_instrumentation].append(pb2_log)

    pb2_resource_logs = []

    for sdk_resource, sdk_instrumentations in sdk_resource_logs.items():
        scope_logs = []
        for sdk_instrumentation, pb2_logs in sdk_instrumentations.items():
            scope_logs.append(
                ScopeLogs(
                    scope=(_encode_instrumentation_scope(sdk_instrumentation)),
                    log_records=pb2_logs,
                    schema_url=(sdk_instrumentation.schema_url or "") if sdk_instrumentation else "",
                )
            )
        pb2_resource_logs.append(
            ResourceLogs(
                resource=_encode_resource(sdk_resource),
                scope_logs=scope_logs,
                schema_url=sdk_resource.schema_url,
            )
        )

    return pb2_resource_logs
