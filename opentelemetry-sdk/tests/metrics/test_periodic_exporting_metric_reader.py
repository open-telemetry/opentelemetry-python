# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

# pylint: disable=protected-access,invalid-name,no-self-use

import gc
import math
import os
import sys
import weakref
from logging import WARNING
from time import sleep, time_ns
from typing import cast
from unittest import TestCase
from unittest.mock import Mock, patch

import pytest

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
        for bad_value in ("abc", "-100", "nan", "0", "1.5"):
            env = {OTEL_METRIC_EXPORT_INTERVAL: bad_value, OTEL_METRIC_EXPORT_TIMEOUT: bad_value}
            with self.subTest(bad_value=bad_value), patch.dict("os.environ", env, clear=True):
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

    def test_timeout_value_exception_on_zero(self):
        exporter = FakeMetricsExporter()
        exporter.export = Mock()
        with self.assertRaisesRegex(ValueError, r"timeout value 0.* is invalid and needs to be larger than zero\."):
            PeriodicExportingMetricReader(
                exporter,
                export_timeout_millis=0,
            )

    def test_timeout_value_exception_on_negative(self):
        exporter = FakeMetricsExporter()
        exporter.export = Mock()
        with self.assertRaisesRegex(ValueError, r"timeout value -100.* is invalid and needs to be larger than zero\."):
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


class TestPeriodicExportingMetricReaderShutdownTimeout(TestCase):
    """The reader must hand the remaining budget to the exporter.

    Every MetricExporter.shutdown signature is
    ``shutdown(self, timeout_millis=30_000, **kwargs)``, so passing the budget
    under any other keyword silently lands in **kwargs and the exporter falls
    back to its own 30s default.
    """

    class _RecordingExporter(MetricExporter):
        def __init__(self):
            super().__init__(
                preferred_temporality={Counter: AggregationTemporality.CUMULATIVE},
            )
            self.shutdown_timeout_millis = None
            self.shutdown_kwargs = None

        def export(self, metrics_data, timeout_millis=10_000, **kwargs):
            return MetricExportResult.SUCCESS

        def force_flush(self, timeout_millis=10_000):
            return True

        def shutdown(self, timeout_millis: float = 30_000, **kwargs) -> None:
            self.shutdown_timeout_millis = timeout_millis
            self.shutdown_kwargs = kwargs

    def _shutdown_with(self, timeout_millis):
        exporter = self._RecordingExporter()
        reader = PeriodicExportingMetricReader(exporter, export_interval_millis=600_000)
        MeterProvider(metric_readers=[reader]).shutdown(timeout_millis=timeout_millis)
        return exporter

    def test_exporter_receives_remaining_budget_as_timeout_millis(self):
        exporter = self._shutdown_with(500)
        self.assertIsNotNone(exporter.shutdown_timeout_millis)
        # some of the budget is consumed joining the ticker thread
        self.assertLessEqual(exporter.shutdown_timeout_millis, 500)
        self.assertGreater(exporter.shutdown_timeout_millis, 0)

    def test_exporter_does_not_receive_the_budget_as_an_unknown_kwarg(self):
        exporter = self._shutdown_with(500)
        self.assertEqual(exporter.shutdown_kwargs, {})

    def test_exporter_does_not_fall_back_to_its_own_default(self):
        exporter = self._shutdown_with(500)
        self.assertNotEqual(exporter.shutdown_timeout_millis, 30_000)

    def test_budget_is_never_negative(self):
        """An already-exhausted budget must clamp, not go negative.

        Driven through the reader directly: MeterProvider.shutdown enforces its
        own deadline and would refuse to call the reader at all.
        """
        exporter = self._RecordingExporter()
        reader = PeriodicExportingMetricReader(exporter, export_interval_millis=600_000)
        MeterProvider(metric_readers=[reader])
        reader.shutdown(timeout_millis=0)
        self.assertGreaterEqual(exporter.shutdown_timeout_millis, 0)
