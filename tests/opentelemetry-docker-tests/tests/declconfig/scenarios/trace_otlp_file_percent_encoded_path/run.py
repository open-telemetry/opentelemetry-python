# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

import sys
from pathlib import Path

from opentelemetry import trace

OUTPUT_PATH = Path("/tmp/declconfig otlp file traces.jsonl")

tracer = trace.get_tracer(__name__)

with tracer.start_as_current_span("file-span") as span:
    trace_id = format(span.get_span_context().trace_id, "032x")

try:
    exported = OUTPUT_PATH.read_text(encoding="utf-8")
finally:
    OUTPUT_PATH.unlink(missing_ok=True)

if trace_id not in exported:
    sys.exit(f"span {trace_id} was not written to {OUTPUT_PATH}")
print(f"span written to {OUTPUT_PATH}")
