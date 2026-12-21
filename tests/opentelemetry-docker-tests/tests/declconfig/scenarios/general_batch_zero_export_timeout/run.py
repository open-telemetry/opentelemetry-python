# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from opentelemetry import trace
from opentelemetry.logs import SeverityNumber, get_logger

tracer = trace.get_tracer(__name__)
logger = get_logger(__name__)

for _ in range(5):
    with tracer.start_as_current_span("zero-timeout-span"):
        pass

with tracer.start_as_current_span("handler"):
    logger.emit(body="zero timeout log", severity_number=SeverityNumber.INFO)
