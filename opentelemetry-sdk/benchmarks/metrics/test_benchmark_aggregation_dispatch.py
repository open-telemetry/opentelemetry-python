# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from opentelemetry.context import Context
from opentelemetry.sdk.metrics import Counter, MeterProvider
from opentelemetry.sdk.metrics._internal.aggregation import (
    AggregationTemporality,
    DropAggregation,
    _ExplicitBucketHistogramAggregation,
)
from opentelemetry.sdk.metrics._internal.exemplar import (
    AlignedHistogramBucketExemplarReservoir,
    AlwaysOffExemplarFilter,
)
from opentelemetry.sdk.metrics._internal.instrument import _Instrument, _Synchronous
from opentelemetry.sdk.metrics._internal.measurement import Measurement
from opentelemetry.sdk.metrics.export import InMemoryMetricReader

if TYPE_CHECKING:
    from pytest_benchmark.fixture import BenchmarkFixture


# pylint: disable=protected-access
def test_proxy_meter_config_is_enabled_check(
    benchmark: BenchmarkFixture,
    record_alloc_and_gc_stats: Callable[[Callable[[], object]], None],
) -> None:
    reader = InMemoryMetricReader()
    provider = MeterProvider(metric_readers=[reader], shutdown_on_exit=False)
    meter = provider.get_meter("bench_meter")
    counter = meter.create_counter("bench_counter")
    assert isinstance(counter, _Synchronous)

    record_alloc_and_gc_stats(counter._is_enabled)
    benchmark(counter._is_enabled)


# pylint: disable=protected-access
def test_metric_reader_storage_multi_reader_dispatch(
    benchmark: BenchmarkFixture,
    record_alloc_and_gc_stats: Callable[[Callable[[], object]], None],
) -> None:
    reader1 = InMemoryMetricReader(preferred_aggregation={Counter: DropAggregation()})
    reader2 = InMemoryMetricReader(preferred_aggregation={Counter: DropAggregation()})
    provider = MeterProvider(
        metric_readers=[reader1, reader2],
        exemplar_filter=AlwaysOffExemplarFilter(),
        shutdown_on_exit=False,
    )
    meter = provider.get_meter("bench_meter")
    counter = meter.create_counter("bench_counter")
    assert isinstance(counter, _Instrument)
    counter.add(1)

    consumer = provider._measurement_consumer
    measurement = Measurement(1, 1000, counter, Context(), None)

    def run() -> None:
        consumer.consume_measurement(measurement)

    record_alloc_and_gc_stats(run)
    benchmark(run)


def test_explicit_bucket_histogram_aggregate(
    benchmark: BenchmarkFixture,
    record_alloc_and_gc_stats: Callable[[Callable[[], object]], None],
) -> None:
    reader = InMemoryMetricReader()
    provider = MeterProvider(metric_readers=[reader], shutdown_on_exit=False)
    meter = provider.get_meter("bench_meter")
    histogram = meter.create_histogram("bench_hist")
    assert isinstance(histogram, _Instrument)

    agg = _ExplicitBucketHistogramAggregation(
        attributes=None,
        instrument_aggregation_temporality=AggregationTemporality.DELTA,
        start_time_unix_nano=0,
        reservoir_builder=AlignedHistogramBucketExemplarReservoir,
    )
    ctx = Context()
    agg.aggregate(Measurement(1.0, 100, histogram, ctx, None), should_sample_exemplar=False)
    agg.aggregate(Measurement(1000.0, 200, histogram, ctx, None), should_sample_exemplar=False)
    measurement = Measurement(50.0, 1000, histogram, ctx, None)

    def run() -> None:
        agg.aggregate(measurement, should_sample_exemplar=False)

    record_alloc_and_gc_stats(run)
    benchmark(run)
