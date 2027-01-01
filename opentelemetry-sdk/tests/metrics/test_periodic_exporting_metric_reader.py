# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

# pylint: disable=protected-access,invalid-name,no-self-use

import gc
import math
import os
import sys
import weakref
from logging import WARNING
from threading import Event
from time import sleep, time_ns
from typing import cast
from unittest import TestCase
from unittest.mock import Mock, patch

import pytest

from opentelemetry.metrics import Observation
from opentelemetry.sdk.environment_variables import (
    OTEL_METRIC_EXPORT_INTERVAL,
    OTEL_METRIC_EXPORT_TIMEOUT,
    OTEL_PYTHON_SDK_INTERNAL_METRICS_ENABLED,
)
from opentelemetry.sdk.metrics import (
    Counter,
    MeterProvider,
    MetricsTimeoutError,
)
from opentelemetry.sdk.metrics._internal import _Counter
from opentelemetry.sdk.metrics._internal.point import (
    HistogramDataPoint,
    MetricsData,
    ResourceMetrics,
    ScopeMetrics,
)
from opentelemetry.sdk.metrics.export import (
    AggregationTemporality,
    Gauge,
    Metric,
    MetricExporter,
    MetricExportResult,
    NumberDataPoint,
    PeriodicExportingMetricReader,
    Sum,
)
from opentelemetry.sdk.metrics.view import (
    DefaultAggregation,
    LastValueAggregation,
)
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.util.instrumentation import InstrumentationScope
from opentelemetry.test.concurrency_test import ConcurrencyTestBase


class FakeMetricsExporter(MetricExporter):
    def __init__(self, wait=0, preferred_temporality=None, preferred_aggregation=None):
        self.wait = wait
        self.metrics: list[MetricsData] = []
        self._shutdown = False
        super().__init__(
            preferred_temporality=preferred_temporality,
            preferred_aggregation=preferred_aggregation,
        )

    def export(
        self,
        metrics_data: MetricsData,
        timeout_millis: float = 10_000,
        **kwargs,
    ) -> MetricExportResult:
        sleep(self.wait)
        self.metrics.append(metrics_data)
        return MetricExportResult.SUCCESS

    def shutdown(self, timeout_millis: float = 30_000, **kwargs) -> None:
        self._shutdown = True

    def force_flush(self, timeout_millis: float = 10_000) -> bool:
        return True


class ExceptionAtCollectionPeriodicExportingMetricReader(PeriodicExportingMetricReader):
    def __init__(
        self,
        exporter: MetricExporter,
        exception: Exception,
        export_interval_millis: float | None = None,
        export_timeout_millis: float | None = None,
    ) -> None:
        super().__init__(exporter, export_interval_millis, export_timeout_millis)
        self._collect_exception = exception

    # pylint: disable=overridden-final-method
    def collect(self, timeout_millis: float = 10_000) -> None:
        raise self._collect_exception


metrics_list = [
    Metric(
        name="sum_name",
        description="",
        unit="",
        data=Sum(
            data_points=[
                NumberDataPoint(
                    attributes={},
                    start_time_unix_nano=time_ns(),
                    time_unix_nano=time_ns(),
                    value=2,
                )
            ],
            aggregation_temporality=1,
            is_monotonic=True,
        ),
    ),
    Metric(
        name="gauge_name",
        description="",
        unit="",
        data=Gauge(
            data_points=[
                NumberDataPoint(
                    attributes={},
                    start_time_unix_nano=time_ns(),
                    time_unix_nano=time_ns(),
                    value=2,
                )
            ]
        ),
    ),
]
metrics = MetricsData(
    resource_metrics=[
        ResourceMetrics(
            scope_metrics=[
                ScopeMetrics(
                    metrics=metrics_list,
                    scope=InstrumentationScope(name="test"),
                    schema_url="",
                )
            ],
            resource=Resource.create(),
            schema_url="",
        )
    ]
)


class TestPeriodicExportingMetricReader(ConcurrencyTestBase):
    def test_defaults(self):
        pmr = PeriodicExportingMetricReader(FakeMetricsExporter())
        self.assertEqual(pmr._export_interval_millis, 60000)
        self.assertEqual(pmr._export_timeout_millis, 30000)
        with self.assertLogs(level=WARNING):
            pmr.shutdown()

    def test_env_vars(self):
        for env, expected_interval, expected_timeout in (
            ({OTEL_METRIC_EXPORT_INTERVAL: "1000", OTEL_METRIC_EXPORT_TIMEOUT: " 500 "}, 1000, 500),
            ({OTEL_METRIC_EXPORT_INTERVAL: "", OTEL_METRIC_EXPORT_TIMEOUT: "  "}, 60000, 30000),
        ):
            with self.subTest(env=env), patch.dict("os.environ", env, clear=True):
                with self.assertNoLogs("opentelemetry.sdk.environment_variables._internal", level=WARNING):
                    pmr = PeriodicExportingMetricReader(FakeMetricsExporter())
                self.assertEqual(pmr._export_interval_millis, expected_interval)
                self.assertEqual(pmr._export_timeout_millis, expected_timeout)
                pmr.shutdown()

    def test_invalid_env_vars_warn_and_use_defaults(self):
        for interval, timeout in (("abc", "abc"), ("-100", "-100"), ("nan", "nan"), ("0", "-1"), ("1.5", "1.5")):
            env = {OTEL_METRIC_EXPORT_INTERVAL: interval, OTEL_METRIC_EXPORT_TIMEOUT: timeout}
            with self.subTest(env=env), patch.dict("os.environ", env, clear=True):
                with self.assertLogs("opentelemetry.sdk.environment_variables._internal", level=WARNING) as logs:
                    pmr = PeriodicExportingMetricReader(FakeMetricsExporter())
                self.assertEqual(len(logs.records), 2)
                self.assertEqual(pmr._export_interval_millis, 60000)
                self.assertEqual(pmr._export_timeout_millis, 30000)
                pmr.shutdown()

    def _create_periodic_reader(
        self,
        metrics_data: MetricsData,
        exporter,
        collect_wait=0,
        interval=60000,
        timeout=30000,
    ):
        pmr = PeriodicExportingMetricReader(
            exporter,
            export_interval_millis=interval,
            export_timeout_millis=timeout,
        )

        def _collect(reader, timeout_millis):
            sleep(collect_wait)
            return metrics_data

        pmr._set_collect_callback(_collect)
        return pmr

    def test_ticker_called(self):
        collect_mock = Mock()
        exporter = FakeMetricsExporter()
        exporter.export = Mock()
        pmr = PeriodicExportingMetricReader(exporter, export_interval_millis=1)
        pmr._set_collect_callback(collect_mock)
        sleep(0.1)
        self.assertTrue(collect_mock.assert_called_once)
        pmr.shutdown()

    def test_ticker_not_called_on_infinity(self):
        collect_mock = Mock()
        exporter = FakeMetricsExporter()
        exporter.export = Mock()
        pmr = PeriodicExportingMetricReader(exporter, export_interval_millis=math.inf)
        pmr._set_collect_callback(collect_mock)
        sleep(0.1)
        self.assertTrue(collect_mock.assert_not_called)
        pmr.shutdown()

    def test_ticker_value_exception_on_zero(self):
        exporter = FakeMetricsExporter()
        exporter.export = Mock()
        with self.assertRaisesRegex(ValueError, r"interval value 0.* is invalid and needs to be larger than zero\."):
            PeriodicExportingMetricReader(
                exporter,
                export_interval_millis=0,
            )

    def test_ticker_value_exception_on_negative(self):
        exporter = FakeMetricsExporter()
        exporter.export = Mock()
        with self.assertRaisesRegex(ValueError, r"interval value -100.* is invalid and needs to be larger than zero\."):
            PeriodicExportingMetricReader(
                exporter,
                export_interval_millis=-100,
            )

    def test_zero_export_timeout_millis(self):
        for argument, env, expected in ((0, "5000", math.inf), (None, "0", math.inf), (5000, "0", 5000)):
            with self.subTest(argument=argument, env=env), patch.dict(os.environ, {OTEL_METRIC_EXPORT_TIMEOUT: env}):
                pmr = PeriodicExportingMetricReader(
                    FakeMetricsExporter(), export_interval_millis=math.inf, export_timeout_millis=argument
                )
                self.addCleanup(pmr.shutdown)
                self.assertEqual(pmr._export_timeout_millis, expected)

    def test_zero_export_timeout_collects_metrics(self):
        exporter = FakeMetricsExporter()
        exporter.export = Mock()
        # An infinite interval starts no ticker thread, so the only export is the collect() call below.
        pmr = PeriodicExportingMetricReader(exporter, export_interval_millis=math.inf, export_timeout_millis=0)
        provider = MeterProvider(metric_readers=[pmr])
        self.addCleanup(provider.shutdown)
        # The reader exports nothing without an instrument. Unlike a counter, a gauge has a callback, and only
        # callbacks are checked against the collection deadline, which is infinite here.
        provider.get_meter("test").create_observable_gauge("gauge", callbacks=[lambda options: [Observation(1)]])

        pmr.collect(timeout_millis=pmr._export_timeout_millis)

        exporter.export.assert_called_once()
        self.assertEqual(exporter.export.call_args.kwargs["timeout_millis"], math.inf)

    def test_timeout_value_exception_on_negative(self):
        exporter = FakeMetricsExporter()
        exporter.export = Mock()
        with self.assertRaisesRegex(ValueError, r"timeout value -100.* is invalid and needs to be non-negative\."):
            PeriodicExportingMetricReader(
                exporter,
                export_timeout_millis=-100,
            )

    @pytest.mark.flaky(max_runs=3, min_passes=1)
    def test_ticker_collects_metrics(self):
        exporter = FakeMetricsExporter()

        pmr = self._create_periodic_reader(metrics, exporter, interval=100)
        sleep(0.15)
        self.assertEqual(exporter.metrics[0], metrics)
        pmr.shutdown()

    def test_shutdown(self):
        exporter = FakeMetricsExporter()

        pmr = self._create_periodic_reader(MetricsData(resource_metrics=[]), exporter)
        pmr.shutdown()
        self.assertEqual(exporter.metrics[0], MetricsData(resource_metrics=[]))
        self.assertTrue(pmr._shutdown)
        self.assertTrue(exporter._shutdown)

    def test_shutdown_forwards_remaining_timeout_millis(self):
        class RecordingExporter(FakeMetricsExporter):
            def __init__(self):
                super().__init__()
                self.received_timeouts: list[float] = []
                self.kwargs: dict[str, object] = {}

            def shutdown(self, timeout_millis: float = 30_000, **kwargs) -> None:
                self.kwargs = kwargs
                self.received_timeouts.append(timeout_millis)
                super().shutdown(timeout_millis=timeout_millis, **kwargs)

        cases = [
            (
                "remaining_budget",
                [1_000_000_000, 1_050_000_000, 1_125_000_000],
                0.15,
                75.0,
            ),
            (
                "expired_budget_clamped_to_zero",
                [2_000_000_000, 2_050_000_000, 2_300_000_000],
                0.15,
                0.0,
            ),
        ]

        for name, timestamps, expected_join_timeout, expected_exporter_timeout in cases:
            with self.subTest(name=name):
                exporter = RecordingExporter()
                pmr = self._create_periodic_reader(
                    MetricsData(resource_metrics=[]),
                    exporter,
                    interval=600_000,
                )
                daemon_thread = pmr._daemon_thread
                self.assertIsNotNone(daemon_thread)
                assert daemon_thread is not None
                try:
                    with (
                        patch(
                            "opentelemetry.sdk.metrics._internal.export.time_ns",
                            side_effect=timestamps,
                        ),
                        patch.object(daemon_thread, "join") as mock_join,
                    ):
                        pmr.shutdown(timeout_millis=200)
                finally:
                    daemon_thread.join(timeout=5)

                mock_join.assert_called_once()
                self.assertAlmostEqual(
                    mock_join.call_args.kwargs["timeout"],
                    expected_join_timeout,
                )
                self.assertTrue(exporter._shutdown)
                self.assertEqual(exporter.kwargs, {})
                self.assertEqual(
                    exporter.received_timeouts,
                    [expected_exporter_timeout],
                )

    def test_shutdown_multiple_times(self):
        pmr = self._create_periodic_reader(MetricsData(resource_metrics=[]), FakeMetricsExporter())
        with self.assertLogs(level="WARNING") as w:
            self.run_with_many_threads(pmr.shutdown)
        self.assertTrue("Can't shutdown multiple times" in w.output[0])
        with self.assertLogs(level="WARNING") as w:
            pmr.shutdown()

    def test_exporter_temporality_preference(self):
        exporter = FakeMetricsExporter(
            preferred_temporality={
                Counter: AggregationTemporality.DELTA,
            },
        )
        pmr = PeriodicExportingMetricReader(exporter)
        self.addCleanup(pmr.shutdown)
        for key, value in pmr._instrument_class_temporality.items():
            if key is not _Counter:
                self.assertEqual(value, AggregationTemporality.CUMULATIVE)
            else:
                self.assertEqual(value, AggregationTemporality.DELTA)

    def test_exporter_aggregation_preference(self):
        exporter = FakeMetricsExporter(
            preferred_aggregation={
                Counter: LastValueAggregation(),
            },
        )
        pmr = PeriodicExportingMetricReader(exporter)
        self.addCleanup(pmr.shutdown)
        for key, value in pmr._instrument_class_aggregation.items():
            if key is not _Counter:
                self.assertTrue(isinstance(value, DefaultAggregation))
            else:
                self.assertTrue(isinstance(value, LastValueAggregation))

    def test_metric_timeout_does_not_kill_worker_thread(self):
        exporter = FakeMetricsExporter()
        pmr = ExceptionAtCollectionPeriodicExportingMetricReader(
            exporter,
            MetricsTimeoutError("test timeout"),
            export_timeout_millis=1,
        )

        sleep(0.1)
        self.assertTrue(pmr._daemon_thread.is_alive())
        pmr.shutdown()

    def test_metric_exporer_gc(self):
        # Given a PeriodicExportingMetricReader
        exporter = FakeMetricsExporter(
            preferred_aggregation={
                Counter: LastValueAggregation(),
            },
        )
        processor = PeriodicExportingMetricReader(exporter)
        weak_ref = weakref.ref(processor)
        processor.shutdown()

        # When we garbage collect the reader
        del processor
        gc.collect()

        # Then the reference to the reader should no longer exist
        self.assertIsNone(
            weak_ref(),
            "The PeriodicExportingMetricReader object created by this test wasn't garbage collected",
        )

    @pytest.mark.skipif(
        not hasattr(os, "fork") or not hasattr(os, "register_at_fork"),
        reason="needs fork and register_at_fork",
    )
    def test_garbage_collected_processor_does_not_crash_on_fork(self):
        exporter = FakeMetricsExporter(
            preferred_aggregation={
                Counter: LastValueAggregation(),
            },
        )
        processor = PeriodicExportingMetricReader(exporter)
        weak_ref = weakref.ref(processor)
        processor.shutdown()
        del processor
        gc.collect()

        self.assertIsNone(weak_ref())

        # The bug causes an unraisable exception to be printed to stderr.
        # We redirect stderr to a pipe before fork to capture it.
        r_fd, w_fd = os.pipe()

        # Save original stderr and redirect it to the pipe
        # We also temporarily restore the default sys.unraisablehook. Pytest overrides
        # it to capture exceptions in memory, which would be lost on os._exit(0).
        old_fd = os.dup(sys.stderr.fileno())
        old_hook = sys.unraisablehook

        try:
            os.dup2(w_fd, sys.stderr.fileno())
            sys.unraisablehook = sys.__unraisablehook__

            pid = os.fork()
            if pid == 0:
                os.close(r_fd)
                # os.fork() has already run the at_fork hooks.
                os._exit(0)

            _, status = os.waitpid(pid, 0)
            self.assertEqual(status, 0)
        finally:
            # Restore original stderr and hook in parent
            sys.unraisablehook = old_hook
            os.dup2(old_fd, sys.stderr.fileno())
            os.close(old_fd)
            os.close(w_fd)

        os.set_blocking(r_fd, False)
        child_stderr = b""
        while True:
            try:
                chunk = os.read(r_fd, 4096)
                if not chunk:
                    break
                child_stderr += chunk
            except BlockingIOError:
                break
        child_stderr = child_stderr.decode("utf-8")
        os.close(r_fd)

        self.assertNotIn("TypeError", child_stderr)

    @patch.dict("os.environ", {OTEL_PYTHON_SDK_INTERNAL_METRICS_ENABLED: "true"})
    def test_metric_reader_metrics(self):
        exporter = FakeMetricsExporter()
        pmr = PeriodicExportingMetricReader(exporter, export_interval_millis=100000)
        mp = MeterProvider(metric_readers=[pmr])

        counter = mp.get_meter("test").create_counter("test_counter")
        counter.add(1)

        mp.force_flush()
        self.assertEqual(len(exporter.metrics), 1)
        # Need a second collection to get the metric we recorded during first collection
        exporter.metrics.clear()
        mp.force_flush()
        self.assertEqual(len(exporter.metrics), 1)
        metric_data = exporter.metrics[0]

        scope_metrics = [
            sm for sm in metric_data.resource_metrics[0].scope_metrics if sm.scope.name == "opentelemetry-sdk"
        ]
        self.assertEqual(len(scope_metrics), 1)
        reader_metrics = [m for m in scope_metrics[0].metrics if m.name == "otel.sdk.metric_reader.collection.duration"]
        self.assertEqual(len(reader_metrics), 1)
        metric = reader_metrics[0]

        point = metric.data.data_points[0]
        histogram = cast(HistogramDataPoint, point)
        self.assertEqual(histogram.count, 1)
        self.assertEqual(histogram.explicit_bounds, ())
        attrs = histogram.attributes
        assert attrs is not None
        self.assertEqual(attrs["otel.component.type"], "periodic_metric_reader")
        name = attrs["otel.component.name"]
        assert isinstance(name, str)
        self.assertTrue(name.startswith("periodic_metric_reader/"))

        mp.shutdown()


class TestPeriodicExportingMetricReaderTimeout(TestCase):
    def test_observable_counter_does_not_double_count_after_ticker_timeout(self):
        exported_values: list[float] = []
        second_export_done = Event()

        class _SignalExporter(MetricExporter):
            def export(
                self,
                metrics_data: MetricsData,
                timeout_millis: float = 10_000,
                **kwargs,
            ) -> MetricExportResult:
                for rm in metrics_data.resource_metrics:
                    for sm in rm.scope_metrics:
                        for metric in sm.metrics:
                            if metric.name == "periodic_total":
                                for dp in metric.data.data_points:
                                    exported_values.append(dp.value)
                if len(exported_values) >= 2:
                    second_export_done.set()
                return MetricExportResult.SUCCESS

            def shutdown(self, timeout_millis: float = 30_000, **kwargs) -> None:
                pass

            def force_flush(self, timeout_millis: float = 10_000) -> bool:
                return True

        exporter = _SignalExporter()
        now_ns = 0
        calls = 0

        def callback(_options):
            nonlocal calls, now_ns
            calls += 1
            if calls == 1:
                now_ns += int(20 * 1e6)
            return [Observation(100)]

        with (
            patch(
                "opentelemetry.sdk.metrics._internal.measurement_consumer.time_ns",
                side_effect=lambda: now_ns,
            ),
            self.assertLogs(level=WARNING) as logs,
        ):
            pmr = PeriodicExportingMetricReader(
                exporter,
                export_interval_millis=10,
                export_timeout_millis=15,
            )
            mp = MeterProvider(metric_readers=[pmr], shutdown_on_exit=False)
            try:
                mp.get_meter("test.periodic.timeout").create_observable_counter(
                    "periodic_total",
                    callbacks=[callback],
                )
                self.assertTrue(second_export_done.wait(timeout=5.0))
            finally:
                mp.shutdown()

        self.assertTrue(any("Metric collection timed out" in msg for msg in logs.output))
        self.assertGreaterEqual(len(exported_values), 2)
        self.assertTrue(all(value == 100 for value in exported_values), exported_values)
