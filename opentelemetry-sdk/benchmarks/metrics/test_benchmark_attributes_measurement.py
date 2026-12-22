# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

import pytest

from opentelemetry.attributes import _clean_attribute_value
from opentelemetry.context import Context
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics._internal.instrument import _Instrument
from opentelemetry.sdk.metrics._internal.measurement import Measurement
from opentelemetry.sdk.metrics.export import InMemoryMetricReader

if TYPE_CHECKING:
    from pytest_benchmark.fixture import BenchmarkFixture


@pytest.mark.parametrize("num_labels", [1, 5, 10])
def test_clean_attribute_value_flat_dict(
    benchmark: BenchmarkFixture,
    record_alloc_and_gc_stats: Callable[[Callable[[], object]], None],
    num_labels: int,
) -> None:
    attrs = {f"Key{i}": f"Value{i}" for i in range(num_labels)}

    def benchmark_clean_flat() -> None:
        _clean_attribute_value(attrs, None)

    record_alloc_and_gc_stats(benchmark_clean_flat)
    benchmark(benchmark_clean_flat)


def test_clean_attribute_value_sequence_and_nested(
    benchmark: BenchmarkFixture,
    record_alloc_and_gc_stats: Callable[[Callable[[], object]], None],
) -> None:
    attrs = {
        "seq": ["a", "b", "c", 1, 2, 3],
        "nested": {"k1": "v1", "k2": ("x", "y", "z")},
        "scalar": 42,
    }

    def benchmark_clean_nested() -> None:
        _clean_attribute_value(attrs, None)

    record_alloc_and_gc_stats(benchmark_clean_nested)
    benchmark(benchmark_clean_nested)


@pytest.mark.parametrize("num_labels", [0, 1, 5, 10])
def test_measurement_creation(
    benchmark: BenchmarkFixture,
    record_alloc_and_gc_stats: Callable[[Callable[[], object]], None],
    num_labels: int,
) -> None:
    provider = MeterProvider(metric_readers=[InMemoryMetricReader()], shutdown_on_exit=False)
    instrument = provider.get_meter("bench_meter").create_counter("bench_counter")
    assert isinstance(instrument, _Instrument)
    context = Context()
    labels = {f"Key{i}": f"Value{i}" for i in range(num_labels)} if num_labels > 0 else None

    def benchmark_measurement() -> None:
        Measurement(1, 123456, instrument, context, labels)

    record_alloc_and_gc_stats(benchmark_measurement)
    benchmark(benchmark_measurement)


def test_measurement_creation_unclean_attributes(
    benchmark: BenchmarkFixture,
    record_alloc_and_gc_stats: Callable[[Callable[[], object]], None],
) -> None:
    """Attributes that need cleaning (a list value) take the copying slow path."""
    provider = MeterProvider(metric_readers=[InMemoryMetricReader()], shutdown_on_exit=False)
    instrument = provider.get_meter("bench_meter").create_counter("bench_counter")
    assert isinstance(instrument, _Instrument)
    context = Context()
    labels = {"Key0": "Value0", "Key1": ["a", "b"], "Key2": 3}

    def benchmark_measurement() -> None:
        Measurement(1, 123456, instrument, context, labels)

    record_alloc_and_gc_stats(benchmark_measurement)
    benchmark(benchmark_measurement)


@pytest.mark.parametrize("num_labels", [0, 1, 5, 10])
def test_counter_add_with_attributes_end_to_end(
    benchmark: BenchmarkFixture,
    record_alloc_and_gc_stats: Callable[[Callable[[], object]], None],
    num_labels: int,
) -> None:
    """End-to-end ``Counter.add`` benchmark complementing ``test_counter_add`` with per-call
    ``mean_alloc_bytes`` / ``gc_gen0_collections_per_10k`` tracking and ``None`` attributes
    when ``num_labels == 0``."""
    provider = MeterProvider(metric_readers=[InMemoryMetricReader()], shutdown_on_exit=False)
    counter = provider.get_meter("bench_meter").create_counter("bench_counter")
    labels = {f"Key{i}": f"Value{i}" for i in range(num_labels)} if num_labels > 0 else None

    def benchmark_add() -> None:
        counter.add(1, labels)

    record_alloc_and_gc_stats(benchmark_add)
    benchmark(benchmark_add)
