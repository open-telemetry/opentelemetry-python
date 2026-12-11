# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from opentelemetry import logs, trace

with trace.get_tracer(__name__).start_as_current_span("checkout"):
    logs.get_logger(__name__).emit(event_name="order.created", body="Order created", attributes={"order.id": 42})
