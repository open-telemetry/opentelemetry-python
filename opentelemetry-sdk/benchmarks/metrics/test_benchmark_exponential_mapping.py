# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from opentelemetry.sdk.metrics._internal.exponential_histogram.mapping.exponent_mapping import (
    ExponentMapping,
)
from opentelemetry.sdk.metrics._internal.exponential_histogram.mapping.logarithm_mapping import (
    LogarithmMapping,
)

if TYPE_CHECKING:
    from pytest_benchmark.fixture import BenchmarkFixture

_LOG_MAPPING = LogarithmMapping(20)
_EXP_MAPPING = ExponentMapping(-3)


def test_logarithm_mapping_normal_float(
    benchmark: BenchmarkFixture,
    record_alloc_and_gc_stats: Callable[[Callable[[], object]], None],
) -> None:
    def run() -> int:
        return _LOG_MAPPING.map_to_index(42.5)

    record_alloc_and_gc_stats(run)
    benchmark(run)


def test_logarithm_mapping_power_of_two(
    benchmark: BenchmarkFixture,
    record_alloc_and_gc_stats: Callable[[Callable[[], object]], None],
) -> None:
    def run() -> int:
        return _LOG_MAPPING.map_to_index(8.0)

    record_alloc_and_gc_stats(run)
    benchmark(run)


def test_exponent_mapping_normal_float(
    benchmark: BenchmarkFixture,
    record_alloc_and_gc_stats: Callable[[Callable[[], object]], None],
) -> None:
    def run() -> int:
        return _EXP_MAPPING.map_to_index(42.5)

    record_alloc_and_gc_stats(run)
    benchmark(run)


def test_exponent_mapping_power_of_two(
    benchmark: BenchmarkFixture,
    record_alloc_and_gc_stats: Callable[[Callable[[], object]], None],
) -> None:
    def run() -> int:
        return _EXP_MAPPING.map_to_index(8.0)

    record_alloc_and_gc_stats(run)
    benchmark(run)
