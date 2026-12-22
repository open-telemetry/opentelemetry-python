# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

import pytest

from opentelemetry.sdk.metrics import Counter, MeterProvider
from opentelemetry.sdk.metrics._internal._view_instrument_match import (
    _hash_attributes,
)
from opentelemetry.sdk.metrics.export import (
    AggregationTemporality,
    InMemoryMetricReader,
)
from opentelemetry.sdk.metrics.view import View

if TYPE_CHECKING:
    from pytest_benchmark.fixture import BenchmarkFixture


@pytest.mark.parametrize("num_labels", [0, 1, 5, 10])
def test_hash_attributes_flat_dict(
    benchmark: BenchmarkFixture,
    record_alloc_and_gc_stats: Callable[[Callable[[], object]], None],
    num_labels: int,
) -> None:
    types_cycle = ("str_val", 42, True, 3.14)
    labels = {f"Key{i}": types_cycle[i % len(types_cycle)] for i in range(num_labels)}

    def benchmark_hash_attributes() -> None:
        _hash_attributes(labels)

    record_alloc_and_gc_stats(benchmark_hash_attributes)
    benchmark(benchmark_hash_attributes)


def test_hash_attributes_nested(
    benchmark: BenchmarkFixture,
    record_alloc_and_gc_stats: Callable[[Callable[[], object]], None],
) -> None:
    nested_labels = {
        "service.name": "checkout-service",
        "http.status_code": 200,
        "tags": ["prod", "us-east-1", 1, True],
        "metadata": {
            "region": "us-east-1",
            "attempt": 2,
            "flags": [True, False, None],
            "scores": (1.5, 2.5),
        },
    }

    def benchmark_hash_attributes_nested() -> None:
        _hash_attributes(nested_labels)

    record_alloc_and_gc_stats(benchmark_hash_attributes_nested)
    benchmark(benchmark_hash_attributes_nested)


def test_view_instrument_match_consume_measurement_multi_reader(
    benchmark: BenchmarkFixture,
    record_alloc_and_gc_stats: Callable[[Callable[[], object]], None],
) -> None:
    multi_reader_cumulative = InMemoryMetricReader()
    multi_reader_delta = InMemoryMetricReader(
        preferred_temporality={
            Counter: AggregationTemporality.DELTA,
        },
    )
    provider = MeterProvider(
        metric_readers=[multi_reader_cumulative, multi_reader_delta],
        views=[
            View(instrument_name="test_counter_multi"),
            View(
                instrument_name="test_counter_multi",
                name="test_counter_multi_filtered",
                attribute_keys={"Key0", "Key1"},
            ),
        ],
        shutdown_on_exit=False,
    )
    counter = provider.get_meter("sdk_meter_provider_multi").create_counter("test_counter_multi")
    labels = {f"Key{i}": f"Value{i}" for i in range(5)}

    def benchmark_consume_measurement() -> None:
        counter.add(1, labels)

    record_alloc_and_gc_stats(benchmark_consume_measurement)
    benchmark(benchmark_consume_measurement)
