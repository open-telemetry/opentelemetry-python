# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from collections import Counter
from unittest import TestCase
from unittest.mock import patch

from opentelemetry.sdk._component import ComponentId


@patch("opentelemetry.sdk._component._component_counter", new_callable=Counter)
class TestComponentId(TestCase):
    def test_each_type_counts_from_zero(self, _):
        class CustomReader:
            pass

        custom_type = f"{__name__}.{CustomReader.__qualname__}"
        cases = [
            ("batching_span_processor", "batching_span_processor", 0),
            ("batching_span_processor", "batching_span_processor", 1),
            ("periodic_metric_reader", "periodic_metric_reader", 0),
            (CustomReader, custom_type, 0),
            (custom_type, custom_type, 1),
        ]
        for component_type, expected_type, expected_count in cases:
            with self.subTest(expected_type=expected_type, expected_count=expected_count):
                self.assertEqual(
                    ComponentId.create(component_type),
                    ComponentId(type=expected_type, name=f"{expected_type}/{expected_count}"),
                )

    def test_same_class_name_in_different_modules(self, _):
        for module in ("first", "second"):
            reader = type("Reader", (), {"__module__": module})
            self.assertEqual(
                ComponentId.create(reader),
                ComponentId(type=f"{module}.Reader", name=f"{module}.Reader/0"),
            )

    def test_configured_name_does_not_consume_a_number(self, _):
        for name in ("primary", "", "  "):
            with self.subTest(name=name):
                self.assertEqual(
                    ComponentId.create("custom_reader", name=name),
                    ComponentId(type="custom_reader", name=name),
                )
        self.assertEqual(ComponentId.create("custom_reader", name=None).name, "custom_reader/0")
