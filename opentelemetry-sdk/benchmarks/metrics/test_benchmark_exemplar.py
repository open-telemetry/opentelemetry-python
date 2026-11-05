# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING

import pytest

from opentelemetry.context import Context
from opentelemetry.sdk.metrics._internal.aggregation import (
    _DEFAULT_EXPLICIT_BUCKET_HISTOGRAM_AGGREGATION_BOUNDARIES,
)
from opentelemetry.sdk.metrics._internal.exemplar import (
    AlignedHistogramBucketExemplarReservoir,
    SimpleFixedSizeExemplarReservoir,
)

if TYPE_CHECKING:
    from pytest_benchmark.fixture import BenchmarkFixture

_FIFTY_BOUNDARIES = tuple(float(i * 10) for i in range(50))


def test_simple_fixed_size_exemplar_reservoir_offer(
    benchmark: BenchmarkFixture,
    record_alloc_and_gc_stats: Callable[[Callable[[], object]], None],
) -> None:
    reservoir = SimpleFixedSizeExemplarReservoir(size=1)
    ctx = Context()
    for idx in range(1000):
        reservoir.offer(1.0, idx, None, ctx)

    def run() -> None:
        reservoir.offer(1.0, 1000, None, ctx)

    record_alloc_and_gc_stats(run)
    benchmark(run)


@pytest.mark.parametrize(
    ("boundaries", "value"),
    [
        (_DEFAULT_EXPLICIT_BUCKET_HISTOGRAM_AGGREGATION_BOUNDARIES, 7500.0),
        (_FIFTY_BOUNDARIES, 450.0),
    ],
    ids=["15_default_boundaries", "50_boundaries"],
)
def test_aligned_histogram_bucket_exemplar_reservoir_offer(
    benchmark: BenchmarkFixture,
    record_alloc_and_gc_stats: Callable[[Callable[[], object]], None],
    boundaries: Sequence[float],
    value: float,
) -> None:
    reservoir = AlignedHistogramBucketExemplarReservoir(boundaries)
    ctx = Context()
    for bound in boundaries:
        reservoir.offer(bound, 0, None, ctx)

    def run() -> None:
        reservoir.offer(value, 1000, None, ctx)

    record_alloc_and_gc_stats(run)
    benchmark(run)
