# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

# pylint: disable=protected-access,invalid-name

import math
import os
import signal
from time import sleep

import pytest

from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import (
    MetricExporter,
    MetricExportResult,
    PeriodicExportingMetricReader,
)


class _ShutdownTrackingExporter(MetricExporter):
    def __init__(self, *, delay_s: float = 0.0, fail: bool = False, on_shutdown=None):
        super().__init__()
        self.shutdown_calls = 0
        self.delay_s = delay_s
        self.fail = fail
        self.on_shutdown = on_shutdown
        self._shutdown = False

    def export(self, metrics_data, timeout_millis: float = 10_000, **kwargs):
        return MetricExportResult.SUCCESS

    def force_flush(self, timeout_millis: float = 10_000) -> bool:
        return True

    def shutdown(self, timeout_millis: float = 30_000, **kwargs):
        self.shutdown_calls += 1
        if self.on_shutdown is not None:
            self.on_shutdown()
        if self.delay_s > 0:
            sleep(self.delay_s)
        if self.fail:
            raise RuntimeError("exporter shutdown failed")
        self._shutdown = True


@pytest.mark.skipif(
    not hasattr(os, "fork") or not hasattr(os, "register_at_fork"),
    reason="requires fork and register_at_fork",
)
@pytest.mark.parametrize("interval", [math.inf, 60_000], ids=["manual", "periodic"])
def test_fork_while_acquiring_reader_shutdown_lock(interval):
    exporter = _ShutdownTrackingExporter()
    reader = PeriodicExportingMetricReader(exporter, export_interval_millis=interval)
    provider = MeterProvider(metric_readers=[reader], shutdown_on_exit=False)
    try:
        with reader._shutdown_lock:
            pid = os.fork()
            if pid == 0:
                signal.signal(signal.SIGALRM, signal.SIG_DFL)
                signal.alarm(5)
                try:
                    reader.shutdown(timeout_millis=1000)
                    reader.shutdown(timeout_millis=1000)
                    ticker = reader._daemon_thread
                    stopped = ticker is None if interval == math.inf else ticker is not None and not ticker.is_alive()
                    os._exit(0 if exporter.shutdown_calls == 1 and stopped and reader._shutdown else 1)
                except BaseException:  # pylint: disable=broad-exception-caught
                    os._exit(2)

        _, status = os.waitpid(pid, 0)
        assert os.waitstatus_to_exitcode(status) == 0
        # Parent remains intact and shuts down its own reader once.
        provider.shutdown()
        assert exporter.shutdown_calls == 1
    finally:
        provider.shutdown()


@pytest.mark.skipif(
    not hasattr(os, "fork") or not hasattr(os, "register_at_fork"),
    reason="requires fork and register_at_fork",
)
def test_fork_during_exporter_shutdown_does_not_duplicate():
    child_pid = -1
    child_ok_fd, child_w_fd = os.pipe()

    def _fork_inside_exporter_shutdown():
        nonlocal child_pid
        child_pid = os.fork()
        if child_pid == 0:
            signal.signal(signal.SIGALRM, signal.SIG_DFL)
            signal.alarm(5)
            os.close(child_ok_fd)
            try:
                calls_before = exporter.shutdown_calls
                reader.shutdown(timeout_millis=1000)
                reader.shutdown(timeout_millis=1000)
                ok = exporter.shutdown_calls == calls_before and reader._shutdown_complete
                os.write(child_w_fd, b"1" if ok else b"0")
                os.close(child_w_fd)
                os._exit(0 if ok else 1)
            except BaseException:  # pylint: disable=broad-exception-caught
                os._exit(2)

    exporter = _ShutdownTrackingExporter(on_shutdown=_fork_inside_exporter_shutdown)
    reader = PeriodicExportingMetricReader(exporter, export_interval_millis=60_000)
    provider = MeterProvider(metric_readers=[reader], shutdown_on_exit=False)
    provider.shutdown(timeout_millis=2000)
    os.close(child_w_fd)
    child_byte = os.read(child_ok_fd, 1)
    os.close(child_ok_fd)
    _, status = os.waitpid(child_pid, 0)
    assert os.waitstatus_to_exitcode(status) == 0
    assert child_byte == b"1"
    assert exporter.shutdown_calls == 1


@pytest.mark.skipif(
    not hasattr(os, "fork") or not hasattr(os, "register_at_fork"),
    reason="requires fork and register_at_fork",
)
def test_fork_during_reader_event_set_completes_exporter_shutdown_once():
    exporter = _ShutdownTrackingExporter()
    reader = PeriodicExportingMetricReader(exporter, export_interval_millis=60_000)
    provider = MeterProvider(metric_readers=[reader], shutdown_on_exit=False)
    try:
        with reader._shutdown_event._cond:
            reader._shutdown = True
            pid = os.fork()
            if pid == 0:
                signal.signal(signal.SIGALRM, signal.SIG_DFL)
                signal.alarm(5)
                try:
                    reader.shutdown(timeout_millis=1000)
                    reader.shutdown(timeout_millis=1000)
                    os._exit(0 if exporter.shutdown_calls == 1 and reader._shutdown_event.is_set() else 1)
                except BaseException:  # pylint: disable=broad-exception-caught
                    os._exit(2)
        _, status = os.waitpid(pid, 0)
        assert os.waitstatus_to_exitcode(status) == 0
    finally:
        reader.shutdown()
        provider.shutdown()


@pytest.mark.skipif(
    not hasattr(os, "fork") or not hasattr(os, "register_at_fork"),
    reason="requires fork and register_at_fork",
)
@pytest.mark.parametrize("reader_count", [1, 2, 8])
def test_fork_while_acquiring_provider_shutdown_lock(reader_count):
    exporters = [_ShutdownTrackingExporter() for _ in range(reader_count)]
    readers = [PeriodicExportingMetricReader(exp, export_interval_millis=60_000) for exp in exporters]
    provider = MeterProvider(metric_readers=readers, shutdown_on_exit=False)
    try:
        with provider._shutdown_lock:
            pid = os.fork()
            if pid == 0:
                signal.signal(signal.SIGALRM, signal.SIG_DFL)
                signal.alarm(5)
                try:
                    provider.shutdown(timeout_millis=2000)
                    provider.shutdown(timeout_millis=2000)
                    ok = all(exp.shutdown_calls == 1 for exp in exporters)
                    os._exit(0 if ok else 1)
                except BaseException:  # pylint: disable=broad-exception-caught
                    os._exit(2)
        _, status = os.waitpid(pid, 0)
        assert os.waitstatus_to_exitcode(status) == 0
        provider.shutdown(timeout_millis=2000)
        assert all(exp.shutdown_calls == 1 for exp in exporters)
    finally:
        provider.shutdown()


@pytest.mark.skipif(
    not hasattr(os, "fork") or not hasattr(os, "register_at_fork"),
    reason="requires fork and register_at_fork",
)
def test_fork_between_multiple_readers_in_provider_shutdown():
    e1, e2 = _ShutdownTrackingExporter(), _ShutdownTrackingExporter()
    r1 = PeriodicExportingMetricReader(e1, export_interval_millis=60_000)
    r2 = PeriodicExportingMetricReader(e2, export_interval_millis=60_000)
    provider = MeterProvider(metric_readers=[r1, r2], shutdown_on_exit=False)
    r1_orig_shutdown = r1.shutdown
    r_fd, w_fd = os.pipe()
    child_pid = -1

    def _r1_shutdown_then_fork(*args, **kwargs):
        nonlocal child_pid
        r1_orig_shutdown(*args, **kwargs)
        child_pid = os.fork()
        if child_pid == 0:
            signal.signal(signal.SIGALRM, signal.SIG_DFL)
            signal.alarm(5)
            os.close(r_fd)
            try:
                provider.shutdown(timeout_millis=2000)
                provider.shutdown(timeout_millis=2000)
                ok = e1.shutdown_calls == 1 and e2.shutdown_calls == 1
                os.write(w_fd, b"1" if ok else b"0")
                os.close(w_fd)
                os._exit(0 if ok else 1)
            except BaseException:  # pylint: disable=broad-exception-caught
                os._exit(2)

    r1.shutdown = _r1_shutdown_then_fork
    provider.shutdown(timeout_millis=2000)
    os.close(w_fd)
    child_byte = os.read(r_fd, 1)
    os.close(r_fd)
    _, status = os.waitpid(child_pid, 0)
    assert os.waitstatus_to_exitcode(status) == 0
    assert child_byte == b"1"
    assert e1.shutdown_calls == 1 and e2.shutdown_calls == 1


@pytest.mark.skipif(
    not hasattr(os, "fork") or not hasattr(os, "register_at_fork"),
    reason="requires fork and register_at_fork",
)
def test_shutdown_reader_stays_stopped_after_fork():
    exporter = _ShutdownTrackingExporter()
    reader = PeriodicExportingMetricReader(exporter, export_interval_millis=60_000)
    provider = MeterProvider(metric_readers=[reader], shutdown_on_exit=False)
    provider.shutdown(timeout_millis=2000)
    pid = os.fork()
    if pid == 0:
        signal.signal(signal.SIGALRM, signal.SIG_DFL)
        signal.alarm(5)
        try:
            ticker = reader._daemon_thread
            provider.shutdown(timeout_millis=1000)
            reader.shutdown(timeout_millis=1000)
            ok = (
                exporter.shutdown_calls == 1
                and ticker is not None
                and not ticker.is_alive()
                and reader._shutdown_event.is_set()
            )
            os._exit(0 if ok else 1)
        except BaseException:  # pylint: disable=broad-exception-caught
            os._exit(2)
    _, status = os.waitpid(pid, 0)
    assert os.waitstatus_to_exitcode(status) == 0
