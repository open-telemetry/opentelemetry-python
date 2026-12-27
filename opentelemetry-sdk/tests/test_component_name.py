# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from collections import Counter
from time import sleep
from typing import get_args
from unittest.mock import patch

from opentelemetry.sdk.util._component_name import (
    _ComponentType,
    _next_component_name,
)
from opentelemetry.semconv._incubating.attributes.otel_attributes import (
    OtelComponentTypeValues,
)
from opentelemetry.test.concurrency_test import ConcurrencyTestBase


class _SlowCounter(dict):
    """Widens the gap between reading and writing a count, so that unsynchronized calls overlap"""

    def __getitem__(self, key):
        value = self.get(key, 0)
        sleep(0.001)
        return value


class TestNextComponentName(ConcurrencyTestBase):
    def test_component_types_match_semantic_conventions(self):
        self.assertCountEqual(
            get_args(_ComponentType),
            [component_type.value for component_type in OtelComponentTypeValues],
        )

    @patch("opentelemetry.sdk.util._component_name._component_counter", new_callable=Counter)
    def test_each_type_counts_from_zero(self, _):
        class CustomReader:
            pass

        custom_type_name = CustomReader.__qualname__
        self.assertEqual(_next_component_name("batching_span_processor"), "batching_span_processor/0")
        self.assertEqual(_next_component_name("batching_span_processor"), "batching_span_processor/1")
        self.assertEqual(_next_component_name("periodic_metric_reader"), "periodic_metric_reader/0")
        self.assertEqual(_next_component_name(CustomReader), f"{custom_type_name}/0")
        self.assertEqual(_next_component_name(CustomReader), f"{custom_type_name}/1")

    @patch("opentelemetry.sdk.util._component_name._component_counter", new_callable=_SlowCounter)
    def test_names_are_unique_across_threads(self, _):
        num_threads = 50
        names = self.run_with_many_threads(
            lambda: _next_component_name("batching_span_processor"),
            num_threads=num_threads,
        )
        self.assertCountEqual(names, [f"batching_span_processor/{count}" for count in range(num_threads)])
