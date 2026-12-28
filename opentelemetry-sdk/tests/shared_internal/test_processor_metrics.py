# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from unittest import TestCase
from unittest.mock import Mock

from opentelemetry.sdk._component import ComponentId
from opentelemetry.sdk._shared_internal._processor_metrics import (
    create_processor_metrics,
)


class TestProcessorMetrics(TestCase):
    def test_uses_supplied_component_id(self):
        component_id = ComponentId.create("example.CustomProcessor", name="primary")
        for signal in ("traces", "logs"):
            with self.subTest(signal=signal):
                meter_provider = Mock()
                metrics = create_processor_metrics(component_id, signal, meter_provider, enabled=True)

                metrics.finish_items(1)

                counter = meter_provider.get_meter.return_value.create_counter.return_value
                counter.add.assert_called_once_with(
                    1,
                    {"otel.component.type": "example.CustomProcessor", "otel.component.name": "primary"},
                )
