# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from collections import Counter
from unittest import TestCase
from unittest.mock import patch

from opentelemetry.sdk.util import ComponentId
from opentelemetry.semconv._incubating.attributes.otel_attributes import (
    OtelComponentTypeValues,
)


class TestComponentId(TestCase):
    @patch("opentelemetry.sdk.util._component_id._component_counter", new_callable=Counter)
    def test_each_type_counts_from_zero(self, _):
        class CustomReader:
            pass

        custom_type = CustomReader.__qualname__
        cases = [
            (OtelComponentTypeValues.BATCHING_SPAN_PROCESSOR, "batching_span_processor", 0),
            (OtelComponentTypeValues.BATCHING_SPAN_PROCESSOR, "batching_span_processor", 1),
            (OtelComponentTypeValues.PERIODIC_METRIC_READER, "periodic_metric_reader", 0),
            (CustomReader, custom_type, 0),
            (CustomReader, custom_type, 1),
        ]
        for component_type, expected_type, expected_count in cases:
            with self.subTest(expected_type=expected_type, expected_count=expected_count):
                self.assertEqual(
                    ComponentId.create(component_type),
                    ComponentId(type=expected_type, name=f"{expected_type}/{expected_count}"),
                )
