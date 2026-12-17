# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0
import os
from unittest import TestCase, mock

from opentelemetry import trace as trace_api
from opentelemetry.sdk.metrics import Exemplar, MeterProvider
from opentelemetry.sdk.metrics.export import (
    AggregationTemporality,
    InMemoryMetricReader,
    Metric,
    NumberDataPoint,
    Sum,
)
from opentelemetry.sdk.metrics.view import (
    ExponentialBucketHistogramAggregation,
    View,
)
from opentelemetry.trace import SpanContext, TraceFlags


class TestExemplars(TestCase):
    TRACE_ID = int("d4cda95b652f4a1592b449d5929fda1b", 16)
    SPAN_ID = int("6e0c63257de34c92", 16)

    @mock.patch.dict(os.environ, {"OTEL_METRICS_EXEMPLAR_FILTER": "always_on"})
    def test_always_on_exemplars(self):
        reader = InMemoryMetricReader()
        meter_provider = MeterProvider(
            metric_readers=[reader],
        )
        meter = meter_provider.get_meter("testmeter")
        counter = meter.create_counter("testcounter")
        counter.add(10, {"label": "value1"})
        data = reader.get_metrics_data()
        metrics = data.resource_metrics[0].scope_metrics[0].metrics
        self.assertEqual(
            metrics,
            [
                Metric(
                    name="testcounter",
                    description="",
                    unit="",
                    data=Sum(
                        data_points=[
                            NumberDataPoint(
                                attributes={"label": "value1"},
                                start_time_unix_nano=mock.ANY,
                                time_unix_nano=mock.ANY,
                                value=10,
                                exemplars=[
                                    Exemplar(
                                        filtered_attributes={},
                                        value=10,
                                        time_unix_nano=mock.ANY,
                                        span_id=None,
                                        trace_id=None,
                                    ),
                                ],
                            )
                        ],
                        aggregation_temporality=AggregationTemporality.CUMULATIVE,
                        is_monotonic=True,
                    ),
                )
            ],
        )

    @mock.patch.dict(os.environ, {"OTEL_METRICS_EXEMPLAR_FILTER": "trace_based"})
    def test_trace_based_exemplars(self):
        span_context = SpanContext(
            trace_id=self.TRACE_ID,
            span_id=self.SPAN_ID,
            is_remote=False,
            trace_flags=TraceFlags(TraceFlags.SAMPLED),
            trace_state={},
        )
        span = trace_api.NonRecordingSpan(span_context)
        trace_api.set_span_in_context(span)
        reader = InMemoryMetricReader()
        meter_provider = MeterProvider(
            metric_readers=[reader],
        )

        meter = meter_provider.get_meter("testmeter")
        counter = meter.create_counter("testcounter")
        with trace_api.use_span(span):
            counter.add(10, {"label": "value1"})
        data = reader.get_metrics_data()
        metrics = data.resource_metrics[0].scope_metrics[0].metrics
        self.assertEqual(
            metrics,
            [
                Metric(
                    name="testcounter",
                    description="",
                    unit="",
                    data=Sum(
                        data_points=[
                            NumberDataPoint(
                                attributes={"label": "value1"},
                                start_time_unix_nano=mock.ANY,
                                time_unix_nano=mock.ANY,
                                value=10,
                                exemplars=[
                                    Exemplar(
                                        filtered_attributes={},
                                        value=10,
                                        time_unix_nano=mock.ANY,
                                        span_id=self.SPAN_ID,
                                        trace_id=self.TRACE_ID,
                                    ),
                                ],
                            )
                        ],
                        aggregation_temporality=AggregationTemporality.CUMULATIVE,
                        is_monotonic=True,
                    ),
                )
            ],
        )

    def test_default_exemplar_filter_no_span(self):
        reader = InMemoryMetricReader()
        meter_provider = MeterProvider(
            metric_readers=[reader],
        )

        meter = meter_provider.get_meter("testmeter")
        counter = meter.create_counter("testcounter")
        counter.add(10, {"label": "value1"})
        data = reader.get_metrics_data()
        metrics = data.resource_metrics[0].scope_metrics[0].metrics
        self.assertEqual(
            metrics,
            [
                Metric(
                    name="testcounter",
                    description="",
                    unit="",
                    data=Sum(
                        data_points=[
                            NumberDataPoint(
                                attributes={"label": "value1"},
                                start_time_unix_nano=mock.ANY,
                                time_unix_nano=mock.ANY,
                                value=10,
                                exemplars=[],
                            )
                        ],
                        aggregation_temporality=AggregationTemporality.CUMULATIVE,
                        is_monotonic=True,
                    ),
                )
            ],
        )

    def test_default_exemplar_filter(self):
        span_context = SpanContext(
            trace_id=self.TRACE_ID,
            span_id=self.SPAN_ID,
            is_remote=False,
            trace_flags=TraceFlags(TraceFlags.SAMPLED),
            trace_state={},
        )
        span = trace_api.NonRecordingSpan(span_context)
        trace_api.set_span_in_context(span)
        reader = InMemoryMetricReader()
        meter_provider = MeterProvider(
            metric_readers=[reader],
        )

        meter = meter_provider.get_meter("testmeter")
        counter = meter.create_counter("testcounter")
        with trace_api.use_span(span):
            counter.add(10, {"label": "value1"})
        data = reader.get_metrics_data()
        metrics = data.resource_metrics[0].scope_metrics[0].metrics
        self.assertEqual(
            metrics,
            [
                Metric(
                    name="testcounter",
                    description="",
                    unit="",
                    data=Sum(
                        data_points=[
                            NumberDataPoint(
                                attributes={"label": "value1"},
                                start_time_unix_nano=mock.ANY,
                                time_unix_nano=mock.ANY,
                                value=10,
                                exemplars=[
                                    Exemplar(
                                        filtered_attributes={},
                                        value=10,
                                        time_unix_nano=mock.ANY,
                                        span_id=self.SPAN_ID,
                                        trace_id=self.TRACE_ID,
                                    ),
                                ],
                            )
                        ],
                        aggregation_temporality=AggregationTemporality.CUMULATIVE,
                        is_monotonic=True,
                    ),
                )
            ],
        )

    def test_exemplar_trace_based_manual_context(self):
        span_context = SpanContext(
            trace_id=self.TRACE_ID,
            span_id=self.SPAN_ID,
            is_remote=False,
            trace_flags=TraceFlags(TraceFlags.SAMPLED),
            trace_state={},
        )
        span = trace_api.NonRecordingSpan(span_context)
        ctx = trace_api.set_span_in_context(span)
        reader = InMemoryMetricReader()
        meter_provider = MeterProvider(
            metric_readers=[reader],
        )

        meter = meter_provider.get_meter("testmeter")
        counter = meter.create_counter("testcounter")
        counter.add(10, {"label": "value1"}, context=ctx)
        data = reader.get_metrics_data()
        metrics = data.resource_metrics[0].scope_metrics[0].metrics
        self.assertEqual(
            metrics,
            [
                Metric(
                    name="testcounter",
                    description="",
                    unit="",
                    data=Sum(
                        data_points=[
                            NumberDataPoint(
                                attributes={"label": "value1"},
                                start_time_unix_nano=mock.ANY,
                                time_unix_nano=mock.ANY,
                                value=10,
                                exemplars=[
                                    Exemplar(
                                        filtered_attributes={},
                                        value=10,
                                        time_unix_nano=mock.ANY,
                                        span_id=self.SPAN_ID,
                                        trace_id=self.TRACE_ID,
                                    ),
                                ],
                            )
                        ],
                        aggregation_temporality=AggregationTemporality.CUMULATIVE,
                        is_monotonic=True,
                    ),
                )
            ],
        )

    @mock.patch.dict(os.environ, {"OTEL_METRICS_EXEMPLAR_FILTER": "always_off"})
    def test_always_off_exemplars(self):
        span_context = SpanContext(
            trace_id=self.TRACE_ID,
            span_id=self.SPAN_ID,
            is_remote=False,
            trace_flags=TraceFlags(TraceFlags.SAMPLED),
            trace_state={},
        )
        span = trace_api.NonRecordingSpan(span_context)
        trace_api.set_span_in_context(span)
        reader = InMemoryMetricReader()
        meter_provider = MeterProvider(
            metric_readers=[reader],
        )
        meter = meter_provider.get_meter("testmeter")
        counter = meter.create_counter("testcounter")
        with trace_api.use_span(span):
            counter.add(10, {"label": "value1"})
        data = reader.get_metrics_data()
        metrics = data.resource_metrics[0].scope_metrics[0].metrics
        self.assertEqual(
            metrics,
            [
                Metric(
                    name="testcounter",
                    description="",
                    unit="",
                    data=Sum(
                        data_points=[
                            NumberDataPoint(
                                attributes={"label": "value1"},
                                start_time_unix_nano=mock.ANY,
                                time_unix_nano=mock.ANY,
                                value=10,
                                exemplars=[],
                            )
                        ],
                        aggregation_temporality=AggregationTemporality.CUMULATIVE,
                        is_monotonic=True,
                    ),
                )
            ],
        )

    def _record_zero_exponential_histogram(self, *, use_sampled_span: bool):
        reader = InMemoryMetricReader()
        meter_provider = MeterProvider(
            metric_readers=[reader],
            views=[
                View(
                    instrument_name="testhistogram",
                    aggregation=ExponentialBucketHistogramAggregation(),
                )
            ],
            shutdown_on_exit=False,
        )
        meter = meter_provider.get_meter("testmeter")
        histogram = meter.create_histogram("testhistogram")
        if use_sampled_span:
            span_context = SpanContext(
                trace_id=self.TRACE_ID,
                span_id=self.SPAN_ID,
                is_remote=False,
                trace_flags=TraceFlags(TraceFlags.SAMPLED),
                trace_state={},
            )
            span = trace_api.NonRecordingSpan(span_context)
            with trace_api.use_span(span):
                histogram.record(0, {"label": "value1"})
        else:
            histogram.record(0, {"label": "value1"})
        data = reader.get_metrics_data()
        meter_provider.shutdown()
        metrics = data.resource_metrics[0].scope_metrics[0].metrics
        self.assertEqual(len(metrics), 1)
        data_point = metrics[0].data.data_points[0]
        self.assertEqual(data_point.count, 1)
        self.assertEqual(data_point.zero_count, 1)
        return data_point.exemplars

    @mock.patch.dict(os.environ, {"OTEL_METRICS_EXEMPLAR_FILTER": "always_on"})
    def test_exponential_histogram_zero_always_on_exemplar(self):
        exemplars = self._record_zero_exponential_histogram(use_sampled_span=False)
        self.assertEqual(
            exemplars,
            [
                Exemplar(
                    filtered_attributes={},
                    value=0,
                    time_unix_nano=mock.ANY,
                    span_id=None,
                    trace_id=None,
                )
            ],
        )

    @mock.patch.dict(os.environ, {"OTEL_METRICS_EXEMPLAR_FILTER": "trace_based"})
    def test_exponential_histogram_zero_trace_based_exemplar(self):
        exemplars = self._record_zero_exponential_histogram(use_sampled_span=True)
        self.assertEqual(
            exemplars,
            [
                Exemplar(
                    filtered_attributes={},
                    value=0,
                    time_unix_nano=mock.ANY,
                    span_id=self.SPAN_ID,
                    trace_id=self.TRACE_ID,
                )
            ],
        )
