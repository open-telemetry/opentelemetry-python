# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from opentelemetry import metrics

meter = metrics.get_meter("declconfig.view_matching_mode")
meter.create_counter("requests").add(1, {"route": "/a", "method": "GET"})
