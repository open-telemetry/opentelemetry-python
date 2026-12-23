# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

"""ASV (https://asv.readthedocs.io/) integration benchmarks for an instrumented FastAPI ASGI app."""

from __future__ import annotations

import asyncio
import time
from typing import Any

from fastapi import FastAPI

from opentelemetry import metrics as metrics_api
from opentelemetry import trace as trace_api
from opentelemetry.logs import NoOpLoggerProvider, SeverityNumber
from opentelemetry.sdk.logs import LoggerProvider
from opentelemetry.sdk.logs.export import (
    BatchLogRecordProcessor,
    LogRecordExporter,
    LogRecordExportResult,
)
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.metrics.view import View
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter, SpanExportResult


class _NoopSpanExporter(SpanExporter):
    def export(self, spans: Any) -> SpanExportResult:
        return SpanExportResult.SUCCESS

    def shutdown(self) -> None:
        pass

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return True


class _NoopLogExporter(LogRecordExporter):
    def export(self, batch: Any) -> LogRecordExportResult:
        return LogRecordExportResult.SUCCESS

    def shutdown(self) -> None:
        pass

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return True


class FastApiSuite:
    """FastAPI ASGI e2e request time, p99 latency, and worker Peak RSS with real BatchProcessors."""

    params = (["noop", "sdk"],)
    param_names = ["mode"]

    def setup(self, mode: str) -> None:
        self._requests = 1500
        self._tenants = [f"tenant-{i}" for i in range(16)]
        self._tp = None
        self._mp = None
        self._lp = None
        self._reader = None

        if mode == "noop":
            tracer = trace_api.NoOpTracerProvider().get_tracer("webapp")
            meter = metrics_api.NoOpMeterProvider().get_meter("webapp")
            logger = NoOpLoggerProvider().get_logger("webapp")
        else:
            res = Resource.create({"service.name": "fastapi-bench"})
            self._tp = TracerProvider(resource=res)
            self._tp.add_span_processor(
                BatchSpanProcessor(_NoopSpanExporter(), max_queue_size=32768, max_export_batch_size=512)
            )
            tracer = self._tp.get_tracer("webapp")

            self._reader = InMemoryMetricReader()
            self._mp = MeterProvider(
                metric_readers=[self._reader],
                resource=res,
                views=[View(instrument_name="*", aggregation_cardinality_limit=5000)],
            )
            meter = self._mp.get_meter("webapp")

            self._lp = LoggerProvider(resource=res)
            self._lp.add_log_record_processor(
                BatchLogRecordProcessor(_NoopLogExporter(), max_queue_size=32768, max_export_batch_size=512)
            )
            logger = self._lp.get_logger("webapp")

        req_counter = meter.create_counter("http.server.request.count")
        req_duration = meter.create_histogram("http.server.request.duration")

        app = FastAPI()

        @app.get("/api/v1/orders/{item_id}")
        async def get_order(item_id: int, tenant: str = "t0") -> dict[str, Any]:
            t0 = time.perf_counter()
            req_attrs = {
                "http.request.method": "GET",
                "http.route": "/api/v1/orders/{item_id}",
                "http.response.status_code": "200",
                "cloud.region": "us-central1",
                "tenant.id": tenant,
            }
            with tracer.start_as_current_span("GET /api/v1/orders/{item_id}", attributes=req_attrs):
                with tracer.start_as_current_span(
                    "cache.get",
                    attributes={"db.system": "redis", "cache.hit": True, "item.id": item_id},
                ):
                    payload = {"id": item_id, "tenant": tenant, "total_cents": (item_id * 137) % 10000}
                logger.emit(
                    body="order fetched",
                    severity_number=SeverityNumber.INFO,
                    attributes={"tenant.id": tenant, "item.id": item_id},
                )
                req_counter.add(1, req_attrs)
                req_duration.record((time.perf_counter() - t0) * 1000.0, req_attrs)
                return payload

        self.app = app
        # Warm up routing, Pydantic serialization, and SDK stream creation (and verify 200 OK)
        self._run_requests(len(self._tenants), check_status=True)

    def teardown(self, _mode: str) -> None:
        if self._tp is not None:
            self._tp.shutdown()
        if self._mp is not None:
            self._mp.shutdown()
        if self._lp is not None:
            self._lp.shutdown()

    def _run_requests(
        self,
        count: int,
        *,
        record_latencies: bool = False,
        check_status: bool = False,
    ) -> list[float]:
        app = self.app
        tenants = self._tenants

        async def _drive() -> list[float]:
            lats_ms: list[float] = []

            async def receive() -> dict[str, Any]:
                return {"type": "http.request", "body": b"", "more_body": False}

            async def send(message: dict[str, Any]) -> None:
                if check_status and message["type"] == "http.response.start":
                    status = message["status"]
                    if status != 200:
                        raise AssertionError(f"Expected HTTP 200 from FastAPI benchmark route, got {status}")

            for i in range(count):
                scope = {
                    "type": "http",
                    "asgi": {"version": "3.0"},
                    "http_version": "1.1",
                    "method": "GET",
                    "scheme": "http",
                    "path": f"/api/v1/orders/{i}",
                    "raw_path": f"/api/v1/orders/{i}".encode("ascii"),
                    "query_string": f"tenant={tenants[i & 15]}".encode("ascii"),
                    "headers": [(b"host", b"bench.local")],
                    "client": ("127.0.0.1", 50000),
                    "server": ("127.0.0.1", 8000),
                }
                if record_latencies:
                    r0 = time.perf_counter()
                    await app(scope, receive, send)
                    lats_ms.append((time.perf_counter() - r0) * 1000.0)
                else:
                    await app(scope, receive, send)
            if self._tp is not None:
                self._tp.force_flush(30000)
            if self._lp is not None:
                self._lp.force_flush(30000)
            if self._reader is not None:
                self._reader.get_metrics_data()
            return lats_ms

        return asyncio.run(_drive())

    def time_requests(self, _mode: str) -> None:
        self._run_requests(self._requests)

    def track_p99_ms(self, _mode: str) -> float:
        lats = self._run_requests(self._requests, record_latencies=True)
        lats.sort()
        return lats[min(len(lats) - 1, int(len(lats) * 0.99))]

    def peakmem_worker(self, _mode: str) -> None:
        self._run_requests(self._requests)


FastApiSuite.track_p99_ms.unit = "ms"
