# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

# pylint: disable=protected-access
import gc
import logging
import multiprocessing
import os
import sys
import threading
import time
import unittest
import weakref
from platform import system
from typing import Any
from unittest.mock import Mock, patch

import pytest

from opentelemetry.logs import (
    LogRecord,
)
from opentelemetry.sdk._shared_internal import (
    DuplicateFilter,
)
from opentelemetry.sdk.logs import (
    ReadWriteLogRecord,
)
from opentelemetry.sdk.logs.export import (
    BatchLogRecordProcessor,
)
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.util.instrumentation import InstrumentationScope

EMPTY_LOG = ReadWriteLogRecord(
    log_record=LogRecord(),
    instrumentation_scope=InstrumentationScope("example", "example"),
)

BASIC_SPAN = ReadableSpan(
    "MySpan",
    instrumentation_scope=InstrumentationScope("example", "example"),
)

if system() != "Windows":
    multiprocessing.set_start_method("fork")


class MockExporterForTesting:
    def __init__(self, export_sleep: int):
        self.num_export_calls = 0
        self.export_sleep = export_sleep
        self._shutdown = False
        self.sleep_interrupted = False
        self.export_sleep_event = threading.Event()

    def export(self, _: list[Any]):
        self.num_export_calls += 1
        if self._shutdown:
            raise ValueError("Cannot export, already shutdown")

        sleep_interrupted = self.export_sleep_event.wait(self.export_sleep)
        if sleep_interrupted:
            self.sleep_interrupted = True
            raise ValueError("Did not get to finish !")

    def shutdown(self):
        # Force export to finish sleeping.
        self._shutdown = True
        self.export_sleep_event.set()


# BatchLogRecodProcessor/BatchSpanProcessor initialize and use BatchProcessor.
# Important: make sure to call .shutdown() before the end of the test,
# otherwise the worker thread will continue to run after the end of the test.
@pytest.mark.parametrize(
    "batch_processor_class,telemetry",
    [(BatchLogRecordProcessor, EMPTY_LOG), (BatchSpanProcessor, BASIC_SPAN)],
)
class TestBatchProcessor:
    # pylint: disable=no-self-use
    def test_telemetry_exported_once_batch_size_reached(self, batch_processor_class, telemetry):
        exporter = Mock()
        batch_processor = batch_processor_class(
            exporter,
            max_queue_size=15,
            max_export_batch_size=15,
            # Will not reach this during the test, this sleep should be interrupted when batch size is reached.
            schedule_delay_millis=30000,
            export_timeout_millis=500,
        )
        before_export = time.time_ns()
        for _ in range(15):
            batch_processor._batch_processor.emit(telemetry)
        # Wait a bit for the worker thread to wake up and call export.
        time.sleep(0.1)
        exporter.export.assert_called_once()
        after_export = time.time_ns()
        # Shows the worker's 30 second sleep was interrupted within a second.
        assert after_export - before_export < 1e9
        batch_processor.shutdown()

    # pylint: disable=no-self-use
    def test_telemetry_exported_once_schedule_delay_reached(self, batch_processor_class, telemetry):
        exporter = Mock()
        batch_processor = batch_processor_class(
            exporter,
            max_queue_size=15,
            max_export_batch_size=15,
            schedule_delay_millis=100,
            export_timeout_millis=500,
        )
        batch_processor._batch_processor.emit(telemetry)
        time.sleep(0.2)
        exporter.export.assert_called_once_with([telemetry])
        batch_processor.shutdown()

    # pylint: disable=no-self-use
    def test_zero_schedule_delay_exports_immediately(self, batch_processor_class, telemetry):
        exporter = Mock()
        batch_processor = batch_processor_class(
            exporter,
            max_queue_size=15,
            max_export_batch_size=15,
            schedule_delay_millis=0,
            export_timeout_millis=500,
        )
        batch_processor._batch_processor.emit(telemetry)
        time.sleep(0.1)
        exporter.export.assert_called_once_with([telemetry])
        batch_processor.shutdown()

    # pylint: disable=no-self-use
    def test_zero_schedule_delay_exports_during_export(self, batch_processor_class, telemetry):
        export_started = threading.Event()
        export_unblocked = threading.Event()

        def export(_):
            export_started.set()
            export_unblocked.wait(5)

        exporter = Mock()
        exporter.export.side_effect = export
        batch_processor = batch_processor_class(
            exporter,
            max_queue_size=15,
            max_export_batch_size=15,
            schedule_delay_millis=0,
            export_timeout_millis=500,
        )
        batch_processor._batch_processor.emit(telemetry)
        assert export_started.wait(5)
        # Emitted while the first export is still in progress.
        batch_processor._batch_processor.emit(telemetry)
        export_unblocked.set()
        time.sleep(0.1)
        assert exporter.export.call_count == 2
        exporter.export.assert_called_with([telemetry])
        batch_processor.shutdown()

    def test_telemetry_flushed_before_shutdown_and_dropped_after_shutdown(self, batch_processor_class, telemetry):
        exporter = Mock()
        batch_processor = batch_processor_class(
            exporter,
            # Neither of these thresholds should be hit before test ends.
            max_queue_size=15,
            max_export_batch_size=15,
            schedule_delay_millis=30000,
            export_timeout_millis=500,
        )
        # This log should be flushed because it was written before shutdown.
        batch_processor._batch_processor.emit(telemetry)
        batch_processor.shutdown()
        exporter.export.assert_called_once_with([telemetry])
        assert batch_processor._batch_processor._shutdown is True

        # This should not be flushed.
        batch_processor._batch_processor.emit(telemetry)
        exporter.export.assert_called_once()

    # pylint: disable=no-self-use
    def test_force_flush_flushes_telemetry(self, batch_processor_class, telemetry):
        exporter = Mock()
        batch_processor = batch_processor_class(
            exporter,
            # Neither of these thresholds should be hit before test ends.
            max_queue_size=15,
            max_export_batch_size=15,
            schedule_delay_millis=30000,
            export_timeout_millis=500,
        )
        for _ in range(10):
            batch_processor._batch_processor.emit(telemetry)
        result = batch_processor.force_flush()
        assert result is True
        exporter.export.assert_called_once_with([telemetry for _ in range(10)])
        batch_processor.shutdown()

    # pylint: disable=no-self-use
    def test_force_flush_returns_true_when_all_exported(self, batch_processor_class, telemetry):
        exporter = Mock()
        batch_processor = batch_processor_class(
            exporter,
            max_queue_size=15,
            max_export_batch_size=15,
            schedule_delay_millis=30000,
            export_timeout_millis=500,
        )
        for _ in range(10):
            batch_processor._batch_processor.emit(telemetry)
        result = batch_processor.force_flush(timeout_millis=5000)
        assert result is True
        exporter.export.assert_called_once()
        batch_processor.shutdown()

    # pylint: disable=no-self-use
    def test_force_flush_returns_false_when_timeout_exceeded(self, batch_processor_class, telemetry):
        exporter = Mock()
        batch_processor = batch_processor_class(
            exporter,
            max_queue_size=15,
            max_export_batch_size=1,
            schedule_delay_millis=30000,
            export_timeout_millis=500,
        )
        # Stop the worker thread first so it cannot export or interfere.
        batch_processor._batch_processor._shutdown = True
        batch_processor._batch_processor._worker_awaken.set()
        batch_processor._batch_processor._worker_thread.join()
        # Reset _shutdown so force_flush is not a no-op.
        batch_processor._batch_processor._shutdown = False
        # Emit items after worker is stopped.
        for _ in range(3):
            batch_processor._batch_processor.emit(telemetry)
        # Mock time.time(): first call computes deadline, subsequent calls during lock acquire and loop.
        start = time.time()
        with patch(
            "opentelemetry.sdk._shared_internal.time.time",
            side_effect=[start, start, start + 1000],
        ):
            result = batch_processor.force_flush(timeout_millis=100)
        assert result is False
        batch_processor._batch_processor._shutdown = True
        batch_processor._batch_processor._exporter.shutdown()

    # pylint: disable=no-self-use
    def test_force_flush_returns_false_when_lock_acquisition_times_out(self, batch_processor_class, telemetry):
        # When another thread holds _export_lock (e.g. worker running slow export),
        # force_flush must wait up to timeout_millis for the lock, not block indefinitely.
        exporter = Mock()
        batch_processor = batch_processor_class(
            exporter,
            max_queue_size=15,
            max_export_batch_size=1,
            schedule_delay_millis=30000,
            export_timeout_millis=500,
        )
        lock_held = threading.Event()
        release_lock = threading.Event()

        def slow_holder():
            with batch_processor._batch_processor._export_lock:
                lock_held.set()
                release_lock.wait(timeout=2.0)

        holder_thread = threading.Thread(target=slow_holder)
        holder_thread.start()
        try:
            assert lock_held.wait(timeout=1.0)
            start = time.time()
            result = batch_processor.force_flush(timeout_millis=100)
            duration = time.time() - start
            assert result is False
            # Should have returned around 100ms, well before the 2.0s hold
            assert duration < 1.0
        finally:
            release_lock.set()
            holder_thread.join()
            batch_processor.shutdown()

    # pylint: disable=no-self-use
    def test_force_flush_returns_false_when_shutdown(self, batch_processor_class, telemetry):
        exporter = Mock()
        batch_processor = batch_processor_class(
            exporter,
            max_queue_size=15,
            max_export_batch_size=15,
            schedule_delay_millis=30000,
            export_timeout_millis=500,
        )
        batch_processor.shutdown()
        for _ in range(10):
            batch_processor._batch_processor.emit(telemetry)
        result = batch_processor.force_flush(timeout_millis=5000)
        assert result is False
        # Nothing should have been exported after shutdown.
        exporter.export.assert_not_called()

    @unittest.skipUnless(
        hasattr(os, "fork"),
        "needs *nix",
    )
    def test_batch_telemetry_record_processor_fork(self, batch_processor_class, telemetry):
        exporter = Mock()
        batch_processor = batch_processor_class(
            exporter,
            max_queue_size=200,
            max_export_batch_size=10,
            schedule_delay_millis=30000,
            export_timeout_millis=500,
        )
        # This telemetry should be flushed only from the parent process.
        # _at_fork_reinit should be called in the child process, to
        # clear the logs/spans in the child process.
        for _ in range(9):
            batch_processor._batch_processor.emit(telemetry)

        def child(conn):
            for _ in range(100):
                batch_processor._batch_processor.emit(telemetry)
            batch_processor.force_flush()

            # Expect force flush to export 10 batches of max export batch size (10)
            conn.send(exporter.export.call_count == 10)
            conn.close()

        parent_conn, child_conn = multiprocessing.Pipe()
        process = multiprocessing.Process(target=child, args=(child_conn,))
        process.start()
        assert parent_conn.recv() is True
        process.join()
        batch_processor.force_flush()
        # Single export for the telemetry we emitted at the start of the test.
        assert exporter.export.call_count == 1
        batch_processor.shutdown()

    def test_record_processor_is_garbage_collected(self, batch_processor_class, telemetry):
        exporter = Mock()
        processor = batch_processor_class(exporter)
        weak_ref = weakref.ref(processor)
        processor.shutdown()

        # When the processor is garbage collected
        del processor
        gc.collect()

        # Then the reference to the processor should no longer exist
        assert weak_ref() is None

    @unittest.skipUnless(
        hasattr(os, "fork") and hasattr(os, "register_at_fork"),
        "needs fork and register_at_fork",
    )
    def test_garbage_collected_processor_does_not_crash_on_fork(self, batch_processor_class, telemetry):
        exporter = Mock()
        processor = batch_processor_class(exporter)
        w_ref = weakref.ref(processor)
        processor.shutdown()
        del processor
        gc.collect()

        assert w_ref() is None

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

            os.waitpid(pid, 0)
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

        assert "TypeError" not in child_stderr

    def test_shutdown_allows_1_export_to_finish(self, batch_processor_class, telemetry):
        # This exporter throws an exception if it's export sleep cannot finish.
        exporter = MockExporterForTesting(export_sleep=2)
        processor = batch_processor_class(
            exporter,
            max_queue_size=200,
            max_export_batch_size=1,
            schedule_delay_millis=30000,
        )
        # Max export batch size is 1, so 3 emit calls requires 3 separate calls (each block for 2 seconds) to Export to clear the queue.
        processor._batch_processor.emit(telemetry)
        processor._batch_processor.emit(telemetry)
        processor._batch_processor.emit(telemetry)
        before = time.monotonic()
        processor._batch_processor.shutdown(timeout_millis=3000)

        after = time.monotonic()
        assert after - before < 3.3

        # The exporter shutdown interrupts the in-progress export. Depending
        # on thread scheduling, the worker may stop before or shortly after
        # shutdown() returns.
        processor._batch_processor._worker_thread.join(timeout=1)
        assert processor._batch_processor._worker_thread.is_alive() is False
        # Expect the second call to be interrupted by shutdown, and the third call to never be made.
        assert exporter.sleep_interrupted is True
        assert 2 == exporter.num_export_calls

    def test_repeated_fork_fallback_reinitializes(self, batch_processor_class, telemetry):
        exporter = Mock()
        with unittest.mock.patch("opentelemetry.sdk._shared_internal.threading.Thread") as mock_thread:
            processor = batch_processor_class(
                exporter,
                max_queue_size=200,
                max_export_batch_size=10,
                schedule_delay_millis=30000,
                export_timeout_millis=500,
            )
            bp = processor._batch_processor
            initial_pid = bp._pid

            try:
                with unittest.mock.patch("os.getpid") as mock_getpid:
                    # First fork fallback
                    mock_getpid.return_value = initial_pid + 1
                    bp.emit(telemetry)
                    assert bp._pid == initial_pid + 1

                    # Second fork fallback
                    mock_getpid.return_value = initial_pid + 2
                    bp.emit(telemetry)
                    assert bp._pid == initial_pid + 2

                assert mock_thread.call_count == 3
            finally:
                processor.shutdown()

    def test_fork_fallback_concurrent_emit_race_does_not_duplicate_reinit(self, batch_processor_class, telemetry):
        exporter = Mock()
        with unittest.mock.patch("opentelemetry.sdk._shared_internal.threading.Thread") as mock_thread:
            processor = batch_processor_class(
                exporter,
                max_queue_size=200,
                max_export_batch_size=10,
                schedule_delay_millis=30000,
                export_timeout_millis=500,
            )
            bp = processor._batch_processor
            initial_pid = bp._pid
            new_pid = initial_pid + 1

            try:
                # Capture the guard before the PID check to simulate a thread
                # that checked the PID right before a concurrent emit completed recovery.
                guard_before_fork = bp._bsp_reset_once

                with unittest.mock.patch("os.getpid", return_value=new_pid):
                    # Concurrent thread runs emit(), triggering _at_fork_reinit and enqueuing telemetry
                    bp.emit(telemetry)
                    assert len(bp._queue) == 1
                    assert bp._pid == new_pid
                    assert bp._bsp_reset_once is not guard_before_fork
                    assert mock_thread.call_count == 2

                    # Resumed thread uses its captured guard instance:
                    guard_before_fork.do_once(bp._at_fork_reinit)

                    # Ensure recovery is not re-executed: telemetry is preserved and no extra worker is spawned
                    assert len(bp._queue) == 1
                    assert mock_thread.call_count == 2
            finally:
                processor.shutdown()


class TestCommonFuncs(unittest.TestCase):
    def test_duplicate_logs_filter_works(self):
        test_logger = logging.getLogger("testLogger")
        test_logger.addFilter(DuplicateFilter())
        with self.assertLogs("testLogger") as cm:
            test_logger.info("message")
            test_logger.info("message")
        self.assertEqual(len(cm.output), 1)
