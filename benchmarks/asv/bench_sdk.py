# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

"""ASV (https://asv.readthedocs.io/) benchmarks for core OpenTelemetry Python SDK CPU timing and Peak RSS."""

from __future__ import annotations

from opentelemetry import context, trace
from opentelemetry.logs import SeverityNumber
from opentelemetry.sdk.logs import LoggerProvider
from opentelemetry.sdk.logs.export import (
    BatchLogRecordProcessor,
    LogRecordExporter,
    LogRecordExportResult,
)
from opentelemetry.sdk.metrics import Counter, Histogram, MeterProvider, UpDownCounter
from opentelemetry.sdk.metrics.export import AggregationTemporality, InMemoryMetricReader
from opentelemetry.sdk.metrics.view import ExponentialBucketHistogramAggregation, View
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter, SpanExportResult
from opentelemetry.trace import NonRecordingSpan, SpanContext, TraceFlags

_SAMPLED_SPAN = NonRecordingSpan(
    SpanContext(
        trace_id=0x1234567890ABCDEF1234567890ABCDEF,
        span_id=0x1234567890ABCDEF,
        is_remote=False,
        trace_flags=TraceFlags(TraceFlags.SAMPLED),
    )
)


class _NoopSpanExporter(SpanExporter):
    def export(self, spans):
        return SpanExportResult.SUCCESS

    def shutdown(self) -> None:
        pass

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return True


class _NoopLogExporter(LogRecordExporter):
    def export(self, batch):
        return LogRecordExportResult.SUCCESS

    def shutdown(self) -> None:
        pass

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return True


class MetricsSuite:
    """Core Metrics SDK CPU hot paths and high-cardinality Peak RSS."""

    params = ([0, 5], ["no_span", "sampled_span"])
    param_names = ["num_attrs", "span"]

    def setup(self, num_attrs: int, span: str) -> None:
        # Exemplars are only offered inside a sampled span
        ctx = trace.set_span_in_context(_SAMPLED_SPAN) if span == "sampled_span" else context.Context()
        self.context_token = context.attach(ctx)
        self.attrs = {f"attr.key.{i}": f"value-{i}" for i in range(num_attrs)}
        self.cumulative_reader = InMemoryMetricReader()
        self.delta_reader = InMemoryMetricReader(
            preferred_temporality={
                Counter: AggregationTemporality.DELTA,
                Histogram: AggregationTemporality.DELTA,
                UpDownCounter: AggregationTemporality.CUMULATIVE,
            }
        )
        views = [
            View(
                instrument_name="rpc.server.duration",
                aggregation=ExponentialBucketHistogramAggregation(max_size=160, max_scale=20),
            ),
        ]
        self.provider = MeterProvider(
            metric_readers=[self.cumulative_reader, self.delta_reader],
            resource=Resource.create({"service.name": "bench-svc"}),
            views=views,
        )
        meter = self.provider.get_meter("bench.metrics", "0.1.0")
        self.counter = meter.create_counter("http.server.requests")
        self.histogram = meter.create_histogram("http.server.request.duration")
        self.exp_hist = meter.create_histogram("rpc.server.duration")
        # Warm up first stream creation
        self.counter.add(1, self.attrs)
        self.histogram.record(0.042, self.attrs)
        self.exp_hist.record(42.5, self.attrs)

    def teardown(self, _num_attrs: int, _span: str) -> None:
        context.detach(self.context_token)
        self.provider.shutdown()

    def time_counter_add(self, _num_attrs: int, _span: str) -> None:
        for _ in range(1000):
            self.counter.add(1, self.attrs)

    def time_histogram_record(self, _num_attrs: int, _span: str) -> None:
        for i in range(1000):
            self.histogram.record((i % 200) * 0.005, self.attrs)

    def time_exponential_histogram_record(self, _num_attrs: int, _span: str) -> None:
        for i in range(1000):
            self.exp_hist.record((i % 200) + 0.5, self.attrs)


class MixedMetricsSuite:
    """Mixed HTTP metrics workload with filtered View, exemplars, and dual readers."""

    def setup(self) -> None:
        self.req_attrs = {
            "http.request.method": "GET",
            "http.route": "/api/v1/orders",
            "http.response.status_code": 200,
            "url.scheme": "https",
            "cloud.region": "us-central1",
        }
        cumulative_reader = InMemoryMetricReader()
        delta_reader = InMemoryMetricReader(
            preferred_temporality={
                Counter: AggregationTemporality.DELTA,
                Histogram: AggregationTemporality.DELTA,
                UpDownCounter: AggregationTemporality.CUMULATIVE,
            }
        )
        views = [
            View(
                instrument_name="rpc.server.duration",
                aggregation=ExponentialBucketHistogramAggregation(max_size=160, max_scale=20),
            ),
            View(
                instrument_name="http.server.request.duration",
                attribute_keys={"http.request.method", "http.route", "http.response.status_code"},
            ),
        ]
        self.provider = MeterProvider(
            metric_readers=[cumulative_reader, delta_reader],
            resource=Resource.create({"service.name": "bench-svc"}),
            views=views,
        )
        meter = self.provider.get_meter("bench.metrics", "0.1.0")
        self.counter = meter.create_counter("http.server.requests")
        self.histogram = meter.create_histogram("http.server.request.duration")
        self.exp_hist = meter.create_histogram("rpc.server.duration")
        self.active = meter.create_up_down_counter("http.server.active_requests")
        # Warm up all instrument streams
        self.active.add(1, self.req_attrs)
        self.active.add(-1, self.req_attrs)
        self.counter.add(1, self.req_attrs)
        self.histogram.record(0.042, self.req_attrs)
        self.exp_hist.record(42.5, self.req_attrs)

    def teardown(self) -> None:
        self.provider.shutdown()

    def time_mixed_metrics_workload(self) -> None:
        req_attrs = self.req_attrs
        with trace.use_span(_SAMPLED_SPAN, end_on_exit=False):
            for i in range(500):
                self.active.add(1, req_attrs)
                self.counter.add(1, req_attrs)
                self.histogram.record((i % 100) * 0.002, req_attrs)
                self.exp_hist.record((i % 100) + 1.0, req_attrs)
                self.active.add(-1, req_attrs)


class HighCardinalityMetricsSuite:
    """High-cardinality (25,000 unique series) CPU and isolated-subprocess Peak RSS."""

    def setup(self) -> None:
        methods = ("GET", "POST", "PUT", "DELETE", "PATCH")
        statuses = ("200", "201", "204", "400", "404", "500")
        regions = ("us-central1", "us-east1", "europe-west1", "asia-east1")
        self.cardinality = 25_000
        self.attr_pool = [
            {
                "http.request.method": methods[i % 5],
                "http.route": f"/api/v1/resource/{i}",
                "http.response.status_code": statuses[(i // 5) % 6],
                "cloud.region": regions[(i // 30) % 4],
            }
            for i in range(self.cardinality)
        ]

    def _run_high_card(self) -> None:
        reader = InMemoryMetricReader()
        views = [View(instrument_name="*", aggregation_cardinality_limit=self.cardinality + 100)]
        provider = MeterProvider(metric_readers=[reader], views=views)
        try:
            counter = provider.get_meter("bench.highcard").create_counter("http.server.requests")
            pool = self.attr_pool
            n = self.cardinality
            for i in range(50_000):
                counter.add(1, pool[i % n])
            reader.get_metrics_data()
        finally:
            provider.shutdown()

    def time_high_cardinality(self) -> None:
        self._run_high_card()

    def peakmem_high_cardinality(self) -> None:
        self._run_high_card()


class TracesLogsSuite:
    """BatchSpanProcessor and BatchLogRecordProcessor timing and Peak RSS."""

    def setup(self) -> None:
        self.attrs = {
            "http.request.method": "GET",
            "http.route": "/api/v1/orders",
            "http.response.status_code": 200,
            "cloud.region": "us-central1",
            "service.instance.id": "pod-1",
        }
        self.tp = TracerProvider(resource=Resource.create({"service.name": "bench-svc"}))
        self.tp.add_span_processor(
            BatchSpanProcessor(_NoopSpanExporter(), max_queue_size=32768, max_export_batch_size=512)
        )
        self.tracer = self.tp.get_tracer("bench.trace")

        self.lp = LoggerProvider(resource=Resource.create({"service.name": "bench-svc"}))
        self.lp.add_log_record_processor(
            BatchLogRecordProcessor(_NoopLogExporter(), max_queue_size=32768, max_export_batch_size=512)
        )
        self.logger = self.lp.get_logger("bench.logs")

    def teardown(self) -> None:
        self.tp.shutdown()
        self.lp.shutdown()

    def time_span_batch(self) -> None:
        for _ in range(2048):
            with self.tracer.start_as_current_span("GET /api/v1/orders", attributes=self.attrs):
                pass
        self.tp.force_flush(30000)

    def time_log_batch(self) -> None:
        for _ in range(2048):
            self.logger.emit(body="order processed", severity_number=SeverityNumber.INFO, attributes=self.attrs)
        self.lp.force_flush(30000)

    def peakmem_span_batch(self) -> None:
        for _ in range(2048):
            with self.tracer.start_as_current_span("GET /api/v1/orders", attributes=self.attrs):
                pass
        self.tp.force_flush(30000)
