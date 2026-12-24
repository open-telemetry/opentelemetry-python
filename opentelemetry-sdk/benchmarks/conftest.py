# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import gc
import tracemalloc
from collections.abc import Callable
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from pytest_benchmark.fixture import BenchmarkFixture

_WARMUP_ITERATIONS = 100
_ALLOC_SAMPLE_ITERATIONS = 200
_GC_SAMPLE_ITERATIONS = 10_000


@pytest.fixture
def record_alloc_and_gc_stats(
    benchmark: BenchmarkFixture,
) -> Callable[[Callable[[], object]], None]:
    """Attach allocator / cyclic-GC churn figures to a pytest-benchmark result.

    ``mean_alloc_bytes`` is the mean peak number of bytes allocated during a
    single call (including temporaries that are freed before it returns).
    ``gc_gen0_collections_per_10k`` counts young-generation collections
    triggered by 10,000 calls; it stays at 0 when everything the call allocates
    is freed by reference counting before the call returns.
    """

    def _record(fn: Callable[[], object]) -> None:
        if benchmark.disabled:
            return

        for _ in range(_WARMUP_ITERATIONS):
            fn()

        peaks: list[int] = []
        for _ in range(_ALLOC_SAMPLE_ITERATIONS):
            tracemalloc.start()
            try:
                fn()
                _, peak = tracemalloc.get_traced_memory()
            finally:
                tracemalloc.stop()
            peaks.append(peak)
        benchmark.extra_info["mean_alloc_bytes"] = sum(peaks) / len(peaks)

        gc.collect()
        collections_before = gc.get_stats()[0]["collections"]
        for _ in range(_GC_SAMPLE_ITERATIONS):
            fn()
        benchmark.extra_info["gc_gen0_collections_per_10k"] = gc.get_stats()[0]["collections"] - collections_before

    return _record
