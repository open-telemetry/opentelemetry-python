# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

# pylint: disable=invalid-name
import itertools

import pytest

from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.metrics.view import (
    ExplicitBucketHistogramAggregation,
    ExponentialBucketHistogramAggregation,
    View,
)

MAX_BOUND_VALUE = 10000


def _generate_bounds(bound_count):
    bounds = []
    for i in range(bound_count):
        bounds.append(i * MAX_BOUND_VALUE / bound_count)
    return bounds


hist_view_10 = View(
    instrument_name="test_histogram_10_bound",
    aggregation=ExplicitBucketHistogramAggregation(_generate_bounds(10)),
)
hist_view_49 = View(
    instrument_name="test_histogram_49_bound",
    aggregation=ExplicitBucketHistogramAggregation(_generate_bounds(49)),
)
hist_view_50 = View(
    instrument_name="test_histogram_50_bound",
    aggregation=ExplicitBucketHistogramAggregation(_generate_bounds(50)),
)
hist_view_1000 = View(
    instrument_name="test_histogram_1000_bound",
    aggregation=ExplicitBucketHistogramAggregation(_generate_bounds(1000)),
)
reader = InMemoryMetricReader()
provider = MeterProvider(
    metric_readers=[reader],
    views=[
        hist_view_10,
        hist_view_49,
        hist_view_50,
        hist_view_1000,
    ],
)
meter = provider.get_meter("sdk_meter_provider")
hist = meter.create_histogram("test_histogram_default")
hist10 = meter.create_histogram("test_histogram_10_bound")
hist49 = meter.create_histogram("test_histogram_49_bound")
hist50 = meter.create_histogram("test_histogram_50_bound")
hist1000 = meter.create_histogram("test_histogram_1000_bound")


def test_histogram_record(benchmark):
    values = itertools.cycle(_generate_bounds(10))

    def benchmark_histogram_record():
        hist.record(next(values))

    benchmark(benchmark_histogram_record)


def test_histogram_record_10(benchmark):
    values = itertools.cycle(_generate_bounds(10))

    def benchmark_histogram_record_10():
        hist10.record(next(values))

    benchmark(benchmark_histogram_record_10)


def test_histogram_record_49(benchmark):
    values = itertools.cycle(_generate_bounds(49))

    def benchmark_histogram_record_49():
        hist49.record(next(values))

    benchmark(benchmark_histogram_record_49)


def test_histogram_record_50(benchmark):
    values = itertools.cycle(_generate_bounds(50))

    def benchmark_histogram_record_50():
        hist50.record(next(values))

    benchmark(benchmark_histogram_record_50)


def test_histogram_record_1000(benchmark):
    values = itertools.cycle(_generate_bounds(1000))

    def benchmark_histogram_record_1000():
        hist1000.record(next(values))

    benchmark(benchmark_histogram_record_1000)


@pytest.mark.parametrize(
    "values",
    [
        pytest.param([i * 12.3 for i in range(1, 11)], id="floats"),
        # Common for integer measurements such as byte sizes, lengths, and counts.
        pytest.param([2**i for i in range(10)], id="powers_of_two"),
    ],
)
@pytest.mark.parametrize(
    "max_scale",
    [
        pytest.param(20, id="logarithm_mapping"),
        pytest.param(0, id="exponent_mapping"),
    ],
)
def test_histogram_record_exponential(benchmark, record_alloc_and_gc_stats, max_scale, values):
    exponential_provider = MeterProvider(
        metric_readers=[InMemoryMetricReader()],
        views=[
            View(
                instrument_name="test_histogram_exponential",
                aggregation=ExponentialBucketHistogramAggregation(max_scale=max_scale),
            )
        ],
        shutdown_on_exit=False,
    )
    hist_exponential = exponential_provider.get_meter("sdk_meter_provider").create_histogram(
        "test_histogram_exponential"
    )

    def benchmark_histogram_record_exponential():
        for value in values:
            hist_exponential.record(value)

    record_alloc_and_gc_stats(benchmark_histogram_record_exponential)
    benchmark(benchmark_histogram_record_exponential)
