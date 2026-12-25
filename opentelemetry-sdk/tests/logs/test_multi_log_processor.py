# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

# pylint:disable=protected-access,no-self-use,no-member

import subprocess
import sys
import textwrap
import threading
import time
import unittest
from abc import ABC, abstractmethod
from unittest.mock import Mock, patch

from opentelemetry.logs import LogRecord, SeverityNumber
from opentelemetry.sdk.logs._internal import (
    ConcurrentMultiLogRecordProcessor,
    LoggerProvider,
    LogRecordProcessor,
    ReadWriteLogRecord,
    SynchronousMultiLogRecordProcessor,
)


class AnotherLogRecordProcessor(LogRecordProcessor):
    def __init__(self, exporter, logs_list):
        self._exporter = exporter
        self._log_list = logs_list
        self._closed = False

    def on_emit(self, log_record: ReadWriteLogRecord):
        if self._closed:
            return
        self._log_list.append(
            (
                log_record.log_record.body,
                log_record.log_record.severity_text,
            )
        )

    def shutdown(self, timeout_millis: float = 30_000, **kwargs):
        self._closed = True
        self._exporter.shutdown()

    def force_flush(self, timeout_millis=30000):
        self._log_list.clear()
        return True


class TestLogRecordProcessor(unittest.TestCase):
    def test_log_record_processor(self):
        provider = LoggerProvider()

        logs_list_1 = []
        processor1 = AnotherLogRecordProcessor(Mock(), logs_list_1)
        logs_list_2 = []
        processor2 = AnotherLogRecordProcessor(Mock(), logs_list_2)

        logger = provider.get_logger("test.span.processor")

        # Test no proessor added
        logger.emit(
            body="Odisha, we have another major cyclone",
            severity_number=SeverityNumber.FATAL,
            severity_text="FATAL",
        )

        self.assertEqual(len(logs_list_1), 0)
        self.assertEqual(len(logs_list_2), 0)

        # Add one processor
        provider.add_log_record_processor(processor1)
        logger.emit(
            body="Brace yourself",
            severity_number=SeverityNumber.WARN,
            severity_text="WARN",
        )
        logger.emit(
            body="Some error message",
            severity_number=SeverityNumber.ERROR,
            severity_text="ERROR",
        )

        expected_list_1 = [
            ("Brace yourself", "WARN"),
            ("Some error message", "ERROR"),
        ]
        self.assertEqual(logs_list_1, expected_list_1)

        # Add another processor
        provider.add_log_record_processor(processor2)
        logger.emit(
            body="Something disastrous",
            severity_number=SeverityNumber.FATAL,
            severity_text="FATAL",
        )
        expected_list_1.append(("Something disastrous", "FATAL"))

        expected_list_2 = [("Something disastrous", "FATAL")]

        self.assertEqual(logs_list_1, expected_list_1)
        self.assertEqual(logs_list_2, expected_list_2)

    def test_logger_provider_shutdown_forwards_timeout(self):
        multi_log_record_processor = Mock(spec=SynchronousMultiLogRecordProcessor)
        provider = LoggerProvider(
            shutdown_on_exit=False,
            multi_log_record_processor=multi_log_record_processor,
        )
        provider.shutdown(timeout_millis=1234)
        multi_log_record_processor.shutdown.assert_called_once_with(timeout_millis=1234)

    def test_logger_provider_shutdown_default_timeout(self):
        multi_log_record_processor = Mock(spec=SynchronousMultiLogRecordProcessor)
        provider = LoggerProvider(
            shutdown_on_exit=False,
            multi_log_record_processor=multi_log_record_processor,
        )
        provider.shutdown()
        multi_log_record_processor.shutdown.assert_called_once_with(timeout_millis=30_000)


class MultiLogRecordProcessorTestBase(ABC):
    @abstractmethod
    def _get_multi_log_record_processor(self):
        pass

    def make_record(self):
        return ReadWriteLogRecord(
            LogRecord(
                timestamp=1622300111608942000,
                severity_text="WARN",
                severity_number=SeverityNumber.WARN,
                body="Warning message",
            )
        )

    def test_on_emit(self):
        multi_log_record_processor = self._get_multi_log_record_processor()
        mocks = [Mock(spec=LogRecordProcessor) for _ in range(5)]
        for mock in mocks:
            multi_log_record_processor.add_log_record_processor(mock)
        record = self.make_record()
        multi_log_record_processor.on_emit(record)
        for mock in mocks:
            mock.on_emit.assert_called_with(record)
        multi_log_record_processor.shutdown()

    def test_on_shutdown(self):
        multi_log_record_processor = self._get_multi_log_record_processor()
        mocks = [Mock(spec=LogRecordProcessor) for _ in range(5)]
        for mock in mocks:
            multi_log_record_processor.add_log_record_processor(mock)
        multi_log_record_processor.shutdown()
        for mock in mocks:
            mock.shutdown.assert_called_once()
            timeout_millis = mock.shutdown.call_args.kwargs["timeout_millis"]
            self.assertGreater(timeout_millis, 0)
            self.assertLessEqual(timeout_millis, 30_000)

    def test_on_shutdown_with_timeout(self):
        multi_log_record_processor = self._get_multi_log_record_processor()
        mocks = [Mock(spec=LogRecordProcessor) for _ in range(5)]
        for mock in mocks:
            multi_log_record_processor.add_log_record_processor(mock)
        multi_log_record_processor.shutdown(timeout_millis=1000)
        for mock in mocks:
            mock.shutdown.assert_called_once()
            timeout_millis = mock.shutdown.call_args.kwargs["timeout_millis"]
            self.assertGreater(timeout_millis, 0)
            self.assertLessEqual(timeout_millis, 1000)

    def test_on_shutdown_with_frozen_clock(self):
        # On platforms with a coarse clock (e.g. Windows), time_ns() can return
        # the same value at the start and end of shutdown. The remaining time
        # must then be exactly the timeout, without float rounding error.
        multi_log_record_processor = self._get_multi_log_record_processor()
        mock = Mock(spec=LogRecordProcessor)
        multi_log_record_processor.add_log_record_processor(mock)
        # A long timeout so the concurrent processor's wait() doesn't return
        # (and the patch exit) before its worker thread has run.
        with patch(
            "opentelemetry.sdk.logs._internal.time_ns",
            return_value=1_764_800_000_123_456_789,
        ):
            multi_log_record_processor.shutdown(timeout_millis=10_000)
        mock.shutdown.assert_called_once_with(timeout_millis=10_000)

    def test_on_force_flush(self):
        multi_log_record_processor = self._get_multi_log_record_processor()
        mocks = [Mock(spec=LogRecordProcessor) for _ in range(5)]
        for mock in mocks:
            multi_log_record_processor.add_log_record_processor(mock)
        ret_value = multi_log_record_processor.force_flush(100)

        self.assertTrue(ret_value)
        for mock_processor in mocks:
            self.assertEqual(1, mock_processor.force_flush.call_count)


class TestSynchronousMultiLogRecordProcessor(MultiLogRecordProcessorTestBase, unittest.TestCase):
    def _get_multi_log_record_processor(self):
        return SynchronousMultiLogRecordProcessor()

    def test_force_flush_delayed(self):
        multi_log_record_processor = SynchronousMultiLogRecordProcessor()

        def delay(_):
            time.sleep(0.09)

        mock_processor1 = Mock(spec=LogRecordProcessor)
        mock_processor1.force_flush = Mock(side_effect=delay)
        multi_log_record_processor.add_log_record_processor(mock_processor1)
        mock_processor2 = Mock(spec=LogRecordProcessor)
        multi_log_record_processor.add_log_record_processor(mock_processor2)

        ret_value = multi_log_record_processor.force_flush(50)
        self.assertFalse(ret_value)
        self.assertEqual(mock_processor1.force_flush.call_count, 1)
        self.assertEqual(mock_processor2.force_flush.call_count, 0)

    def test_shutdown_delayed(self):
        multi_log_record_processor = SynchronousMultiLogRecordProcessor()

        def delay(**_kwargs):
            time.sleep(0.09)

        mock_processor1 = Mock(spec=LogRecordProcessor)
        mock_processor1.shutdown = Mock(side_effect=delay)
        multi_log_record_processor.add_log_record_processor(mock_processor1)
        mock_processor2 = Mock(spec=LogRecordProcessor)
        multi_log_record_processor.add_log_record_processor(mock_processor2)

        multi_log_record_processor.shutdown(timeout_millis=50)

        timeout_millis_1 = mock_processor1.shutdown.call_args.kwargs["timeout_millis"]
        self.assertGreater(timeout_millis_1, 0)
        self.assertLessEqual(timeout_millis_1, 50)
        # The deadline has passed, but the processor is still shut down so it
        # can release its resources.
        mock_processor2.shutdown.assert_called_once_with(timeout_millis=0)

    def test_force_flush_processor_returns_false(self):
        multi_log_record_processor = SynchronousMultiLogRecordProcessor()

        mock_processor1 = Mock(spec=LogRecordProcessor)
        mock_processor1.force_flush = Mock(return_value=False)
        multi_log_record_processor.add_log_record_processor(mock_processor1)
        mock_processor2 = Mock(spec=LogRecordProcessor)
        mock_processor2.force_flush = Mock(return_value=True)
        multi_log_record_processor.add_log_record_processor(mock_processor2)

        ret_value = multi_log_record_processor.force_flush(50)
        self.assertFalse(ret_value)
        self.assertEqual(mock_processor1.force_flush.call_count, 1)
        self.assertEqual(mock_processor2.force_flush.call_count, 1)

    def test_force_flush_processor_returns_none(self):
        multi_log_record_processor = SynchronousMultiLogRecordProcessor()

        mock_processor1 = Mock(spec=LogRecordProcessor)
        mock_processor1.force_flush = Mock(return_value=None)
        multi_log_record_processor.add_log_record_processor(mock_processor1)
        mock_processor2 = Mock(spec=LogRecordProcessor)
        mock_processor2.force_flush = Mock(return_value=True)
        multi_log_record_processor.add_log_record_processor(mock_processor2)

        ret_value = multi_log_record_processor.force_flush(50)
        self.assertTrue(ret_value)
        self.assertEqual(mock_processor1.force_flush.call_count, 1)
        self.assertEqual(mock_processor2.force_flush.call_count, 1)


class TestConcurrentMultiLogRecordProcessor(MultiLogRecordProcessorTestBase, unittest.TestCase):
    def _get_multi_log_record_processor(self):
        return ConcurrentMultiLogRecordProcessor()

    def test_force_flush_delayed(self):
        multi_log_record_processor = ConcurrentMultiLogRecordProcessor()
        wait_event = threading.Event()

        def delay(_):
            wait_event.wait()

        mock1 = Mock(spec=LogRecordProcessor)
        mock1.force_flush = Mock(side_effect=delay)
        mocks = [Mock(LogRecordProcessor) for _ in range(5)]
        mocks = [mock1] + mocks
        for mock_processor in mocks:
            multi_log_record_processor.add_log_record_processor(mock_processor)

        ret_value = multi_log_record_processor.force_flush(50)
        wait_event.set()

        self.assertFalse(ret_value)
        for mock in mocks:
            self.assertEqual(1, mock.force_flush.call_count)
        multi_log_record_processor.shutdown()

    def test_force_flush_processor_returns_false(self):
        multi_log_record_processor = ConcurrentMultiLogRecordProcessor()

        false_mock = Mock(spec=LogRecordProcessor)
        false_mock.force_flush = Mock(return_value=False)
        mocks = [Mock(spec=LogRecordProcessor) for _ in range(4)]
        mocks.insert(0, false_mock)

        for mock_processor in mocks:
            multi_log_record_processor.add_log_record_processor(mock_processor)

        ret_value = multi_log_record_processor.force_flush()

        self.assertFalse(ret_value)
        for mock in mocks:
            self.assertEqual(1, mock.force_flush.call_count)
        multi_log_record_processor.shutdown()

    def test_force_flush_processor_returns_none(self):
        multi_log_record_processor = ConcurrentMultiLogRecordProcessor()

        none_mock = Mock(spec=LogRecordProcessor)
        none_mock.force_flush = Mock(return_value=None)
        mocks = [Mock(spec=LogRecordProcessor) for _ in range(4)]
        mocks.insert(0, none_mock)

        for mock_processor in mocks:
            multi_log_record_processor.add_log_record_processor(mock_processor)

        ret_value = multi_log_record_processor.force_flush()

        self.assertTrue(ret_value)
        for mock in mocks:
            self.assertEqual(1, mock.force_flush.call_count)
        multi_log_record_processor.shutdown()

    def test_shutdown_shuts_down_executor(self):
        multi_log_record_processor = ConcurrentMultiLogRecordProcessor()
        mock_processor = Mock(spec=LogRecordProcessor)
        multi_log_record_processor.add_log_record_processor(mock_processor)

        multi_log_record_processor.shutdown()
        self.assertEqual(mock_processor.shutdown.call_count, 1)
        with self.assertRaises(RuntimeError):
            multi_log_record_processor._executor.submit(lambda: None)

        # Calls after shutdown do not submit to the closed executor
        multi_log_record_processor.on_emit(Mock(spec=ReadWriteLogRecord))
        self.assertFalse(multi_log_record_processor.force_flush())
        self.assertFalse(multi_log_record_processor.enabled())
        multi_log_record_processor.shutdown()
        self.assertEqual(mock_processor.on_emit.call_count, 0)
        self.assertEqual(mock_processor.force_flush.call_count, 0)
        self.assertEqual(mock_processor.shutdown.call_count, 1)

    def test_shutdown_shuts_down_executor_when_processor_raises(self):
        multi_log_record_processor = ConcurrentMultiLogRecordProcessor()
        failing_processor = Mock(spec=LogRecordProcessor)
        failing_processor.shutdown.side_effect = RuntimeError("shutdown boom")
        multi_log_record_processor.add_log_record_processor(failing_processor)

        with self.assertRaises(RuntimeError):
            multi_log_record_processor.shutdown()

        with self.assertRaises(RuntimeError):
            multi_log_record_processor._executor.submit(lambda: None)

    def test_shutdown_timeout(self):
        multi_log_record_processor = ConcurrentMultiLogRecordProcessor()
        wait_event = threading.Event()
        fast_done = threading.Event()

        def delay(**_kwargs):
            wait_event.wait()

        slow_processor = Mock(spec=LogRecordProcessor)
        slow_processor.shutdown = Mock(side_effect=delay)
        fast_processor = Mock(spec=LogRecordProcessor)
        fast_processor.shutdown = Mock(side_effect=lambda **_kwargs: fast_done.set())
        mocks = [slow_processor, fast_processor]
        for mock_processor in mocks:
            multi_log_record_processor.add_log_record_processor(mock_processor)

        try:
            start = time.monotonic()
            multi_log_record_processor.shutdown(timeout_millis=50)
            # Returns at the deadline without waiting on the slow processor.
            self.assertLess(time.monotonic() - start, 5)
            self.assertFalse(wait_event.is_set())
        finally:
            wait_event.set()

        # The fast processor's worker may start after shutdown() has returned.
        self.assertTrue(fast_done.wait(5))
        for mock in mocks:
            mock.shutdown.assert_called_once()
            timeout_millis = mock.shutdown.call_args.kwargs["timeout_millis"]
            self.assertGreaterEqual(timeout_millis, 0)
            self.assertLessEqual(timeout_millis, 50)
        with self.assertRaises(RuntimeError):
            multi_log_record_processor._executor.submit(lambda: None)

    def test_shutdown_more_processors_than_workers(self):
        multi_log_record_processor = ConcurrentMultiLogRecordProcessor(max_workers=1)
        release_slow = threading.Event()
        queued_done = threading.Event()

        slow_processor = Mock(spec=LogRecordProcessor)
        slow_processor.shutdown = Mock(side_effect=lambda **_kwargs: release_slow.wait())
        queued_processor = Mock(spec=LogRecordProcessor)
        queued_processor.shutdown = Mock(side_effect=lambda **_kwargs: queued_done.set())
        multi_log_record_processor.add_log_record_processor(slow_processor)
        multi_log_record_processor.add_log_record_processor(queued_processor)

        try:
            multi_log_record_processor.shutdown(timeout_millis=50)
            # wait() uses a monotonic clock but the deadline uses time_ns(); on a
            # coarse clock time_ns() can lag, so make sure the deadline has passed.
            time.sleep(0.05)
        finally:
            release_slow.set()

        # The queued processor only starts once the worker is free, after the
        # deadline, so it is still shut down but with no time remaining.
        self.assertTrue(queued_done.wait(5))
        queued_processor.shutdown.assert_called_once_with(timeout_millis=0)

    def test_shutdown_does_not_wait_for_inflight_on_emit(self):
        multi_log_record_processor = ConcurrentMultiLogRecordProcessor(max_workers=2)
        emit_started = threading.Event()
        release_emit = threading.Event()

        processor = Mock(spec=LogRecordProcessor)

        def slow_on_emit(_log_record):
            emit_started.set()
            release_emit.wait()

        processor.on_emit = Mock(side_effect=slow_on_emit)
        multi_log_record_processor.add_log_record_processor(processor)

        emit_thread = threading.Thread(
            target=multi_log_record_processor.on_emit,
            args=(self.make_record(),),
            daemon=True,
        )
        emit_thread.start()
        self.assertTrue(emit_started.wait(5))

        try:
            start = time.monotonic()
            multi_log_record_processor.shutdown(timeout_millis=50)
            # Even though processor.shutdown() completed on the second worker,
            # shutdown() must not block waiting on the in-flight on_emit().
            self.assertLess(time.monotonic() - start, 5)
            self.assertFalse(release_emit.is_set())
        finally:
            release_emit.set()
            emit_thread.join(5)

        processor.shutdown.assert_called_once()

    def test_shutdown_falls_back_when_executor_shutdown(self):
        multi_log_record_processor = ConcurrentMultiLogRecordProcessor(max_workers=2)
        failing_processor = Mock(spec=LogRecordProcessor)
        failing_processor.shutdown.side_effect = RuntimeError("shutdown boom")
        ok_processor = Mock(spec=LogRecordProcessor)
        multi_log_record_processor.add_log_record_processor(failing_processor)
        multi_log_record_processor.add_log_record_processor(ok_processor)

        multi_log_record_processor._executor.shutdown(wait=True)

        with self.assertRaises(RuntimeError):
            multi_log_record_processor.shutdown(timeout_millis=5000)

        failing_processor.shutdown.assert_called_once()
        ok_processor.shutdown.assert_called_once()
        self.assertGreaterEqual(ok_processor.shutdown.call_args.kwargs["timeout_millis"], 0)

    def test_shutdown_flushes_batch_processor_at_interpreter_exit(self):
        script = textwrap.dedent(
            """
            from opentelemetry.sdk.logs import ConcurrentMultiLogRecordProcessor, LoggerProvider
            from opentelemetry.sdk.logs.export import (
                BatchLogRecordProcessor,
                LogRecordExporter,
                LogRecordExportResult,
            )

            class Exporter(LogRecordExporter):
                def export(self, batch):
                    for record in batch:
                        print(f"EXPORTED:{record.log_record.body}")
                    return LogRecordExportResult.SUCCESS

                def shutdown(self):
                    print("EXPORTER_SHUTDOWN")

                def force_flush(self, timeout_millis=30000):
                    return True

            provider = LoggerProvider(
                multi_log_record_processor=ConcurrentMultiLogRecordProcessor(2)
            )
            provider.add_log_record_processor(
                BatchLogRecordProcessor(Exporter(), schedule_delay_millis=600000)
            )
            logger = provider.get_logger(__name__)
            logger.emit(body="test-log")
            """
        )
        proc = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
        self.assertEqual(proc.stderr, "")
        self.assertIn("EXPORTED:test-log", proc.stdout)
        self.assertIn("EXPORTER_SHUTDOWN", proc.stdout)

    def test_shutdown_runs_fallback_before_wait_and_collects_exceptions(self):
        multi_log_record_processor = ConcurrentMultiLogRecordProcessor(max_workers=2)
        submitted_started = threading.Event()
        fallback_done = threading.Event()

        def submitted_shutdown(**_kwargs):
            submitted_started.set()
            self.assertTrue(fallback_done.wait(timeout=2.0))
            raise RuntimeError("future boom")

        def fallback_shutdown(**_kwargs):
            self.assertTrue(submitted_started.wait(timeout=2.0))
            fallback_done.set()

        submitted_proc = Mock(spec=LogRecordProcessor)
        submitted_proc.shutdown = Mock(side_effect=submitted_shutdown)
        fallback_proc = Mock(spec=LogRecordProcessor)
        fallback_proc.shutdown = Mock(side_effect=fallback_shutdown)
        multi_log_record_processor.add_log_record_processor(submitted_proc)
        multi_log_record_processor.add_log_record_processor(fallback_proc)

        real_submit = multi_log_record_processor._executor.submit
        calls = 0

        def submit_with_mid_shutdown(fn, *args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                return real_submit(fn, *args, **kwargs)
            raise RuntimeError("cannot schedule new futures after shutdown")

        with patch.object(
            multi_log_record_processor._executor,
            "submit",
            side_effect=submit_with_mid_shutdown,
        ):
            with self.assertRaisesRegex(RuntimeError, "future boom"):
                multi_log_record_processor.shutdown(timeout_millis=5000)

        submitted_proc.shutdown.assert_called_once()
        fallback_proc.shutdown.assert_called_once()

    def test_shutdown_logs_secondary_exception_across_fallback_and_futures(self):
        multi_log_record_processor = ConcurrentMultiLogRecordProcessor(max_workers=1)
        submitted_proc = Mock(spec=LogRecordProcessor)
        submitted_proc.shutdown.side_effect = RuntimeError("future boom")
        fallback_proc = Mock(spec=LogRecordProcessor)
        fallback_proc.shutdown.side_effect = ValueError("fallback boom")
        multi_log_record_processor.add_log_record_processor(submitted_proc)
        multi_log_record_processor.add_log_record_processor(fallback_proc)

        real_submit = multi_log_record_processor._executor.submit
        calls = 0

        def submit_with_mid_shutdown(fn, *args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                return real_submit(fn, *args, **kwargs)
            raise RuntimeError("cannot schedule new futures after shutdown")

        with patch.object(
            multi_log_record_processor._executor,
            "submit",
            side_effect=submit_with_mid_shutdown,
        ):
            with self.assertLogs("opentelemetry.sdk.logs._internal", level="ERROR") as cm:
                with self.assertRaisesRegex(ValueError, "fallback boom"):
                    multi_log_record_processor.shutdown(timeout_millis=5000)

        submitted_proc.shutdown.assert_called_once()
        fallback_proc.shutdown.assert_called_once()
        self.assertTrue(any("Exception while calling LogRecordProcessor.shutdown." in msg for msg in cm.output))
