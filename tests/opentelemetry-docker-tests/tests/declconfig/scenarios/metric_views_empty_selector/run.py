# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from opentelemetry import metrics

attributes = {"route": "/a", "user": "u1"}

meter_a = metrics.get_meter("declconfig.empty_selector.a", version="1.0")
meter_a.create_counter("requests").add(1, attributes)
meter_a.create_up_down_counter("active").add(1, attributes)

meter_b = metrics.get_meter("declconfig.empty_selector.b")
meter_b.create_histogram("latency").record(1, attributes)
meter_b.create_gauge("temperature").set(1, attributes)
