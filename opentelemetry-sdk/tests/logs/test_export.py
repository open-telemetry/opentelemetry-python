# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

# pylint: disable=protected-access,too-many-lines
import logging
import math
import os
import threading
import time
import unittest
from collections.abc import Sequence
from concurrent.futures import (  # pylint: disable=no-name-in-module
    ThreadPoolExecutor,
)
from unittest import mock
from unittest.mock import Mock, patch

from opentelemetry import metrics as metrics_api
from opentelemetry.logs import LogRecord, SeverityNumber
from opentelemetry.metrics import NoOpMeterProvider
from opentelemetry.sdk import trace
from opentelemetry.sdk.environment_variables import (
    OTEL_BLRP_EXPORT_TIMEOUT,
    OTEL_BLRP_MAX_EXPORT_BATCH_SIZE,
    OTEL_BLRP_MAX_QUEUE_SIZE,
    OTEL_BLRP_SCHEDULE_DELAY,
    OTEL_PYTHON_SDK_INTERNAL_METRICS_ENABLED,
)
from opentelemetry.sdk.logs import (
    LoggerProvider,
    ReadableLogRecord,
    ReadWriteLogRecord,
)
from opentelemetry.sdk.logs.export import (
    BatchLogRecordProcessor,
    ConsoleLogRecordExporter,
    InMemoryLogRecordExporter,
    LogRecordExporter,
    LogRecordExportResult,
    SimpleLogRecordProcessor,
)
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics._internal.instrument import (
    ObservableUpDownCounter,
    UpDownCounter,
)
from opentelemetry.sdk.metrics.export import (
    AggregationTemporality,
    InMemoryMetricReader,
)
from opentelemetry.sdk.resources import Resource as SDKResource
from opentelemetry.sdk.util.instrumentation import InstrumentationScope
from opentelemetry.test.test_base import reset_metrics_globals
from opentelemetry.trace import (
    NonRecordingSpan,
    SpanContext,
    TraceFlags,
    set_span_in_context,
)
from opentelemetry.trace.span import INVALID_SPAN_CONTEXT

EMPTY_LOG = ReadWriteLogRecord(
    log_record=LogRecord(),
    instrumentation_scope=InstrumentationScope("example", "example"),
)


class TestSimpleLogRecordProcessor(unittest.TestCase):
    def test_simple_log_record_processor_doesnt_enter_recursive_loop(self):
        logger_provider = LoggerProvider()

        class Exporter(LogRecordExporter):
            def shutdown(self, timeout_millis: float = 30_000, **kwargs) -> None:
                pass

            def force_flush(self, timeout_millis: int = 10_000) -> bool:
                return True

            def export(self, batch: Sequence[ReadableLogRecord]):
                # Emitting from within the exporter sends the record back to
                # SimpleLogRecordProcessor.on_emit.
                logger_provider.get_logger("any logger..").emit(body="Something happened.")

        exporter = Exporter()
        logger_provider.add_log_record_processor(SimpleLogRecordProcessor(exporter))
        propagate_false_logger = logging.getLogger("opentelemetry.sdk.logs._internal.export.propagate.false")
        # This would cause a max recursion depth exceeded error..
        with self.assertLogs(propagate_false_logger) as cm:
            logger_provider.get_logger("root").emit(body="hello!")
        assert "SimpleLogRecordProcessor.on_emit has entered a recursive loop" in cm.output[0]

    @patch.dict("os.environ", {OTEL_PYTHON_SDK_INTERNAL_METRICS_ENABLED: "true"})
    def test_metrics_recursive_loop(self):
        metric_reader = InMemoryMetricReader()
        meter_provider = MeterProvider(metric_readers=[metric_reader])

        logger_provider = LoggerProvider()

        class Exporter(LogRecordExporter):
            def shutdown(self, timeout_millis: float = 30_000, **kwargs) -> None:
                pass

            def force_flush(self, timeout_millis: int = 10_000) -> bool:
                return True

            def export(self, batch: Sequence[ReadableLogRecord]):
                logger_provider.get_logger("any logger..").emit(body="Something happened.")

        exporter = Exporter()
        logger_provider.add_log_record_processor(SimpleLogRecordProcessor(exporter, meter_provider=meter_provider))
        propagate_false_logger = logging.getLogger("opentelemetry.sdk.logs._internal.export.propagate.false")
        with self.assertLogs(propagate_false_logger) as cm:
            logger_provider.get_logger("root").emit(body="hello!")
        assert "SimpleLogRecordProcessor.on_emit has entered a recursive loop" in cm.output[0]

        metrics_data = metric_reader.get_metrics_data()
        scope_metrics = metrics_data.resource_metrics[0].scope_metrics[0]
        metrics = scope_metrics.metrics
        self.assertEqual(len(metrics), 1)
        self.assertEqual(metrics[0].name, "otel.sdk.processor.log.processed")
        data_points = sorted(
            metrics[0].data.data_points,
            key=lambda dp: dp.attributes.get("error.type", ""),
        )
        # The record the recursion guard discards is counted as processed with
        # error.type=recursion, so the total stays reconcilable with the number
        # of records the processor accepted.
        recursion_points = [dp for dp in data_points if dp.attributes.get("error.type") == "recursion"]
        self.assertEqual(
            len(recursion_points),
            1,
            "the log dropped by the recursion guard was not counted",
        )
        self.assertEqual(recursion_points[0].value, 1)

    def test_simple_log_record_processor_default_level(self):
        exporter = InMemoryLogRecordExporter()
        logger_provider = LoggerProvider()

        logger_provider.add_log_record_processor(SimpleLogRecordProcessor(exporter))

        logger = logger_provider.get_logger("default_level")

        logger.emit(
            body="Something is wrong",
            severity_text="WARN",
            severity_number=SeverityNumber.WARN,
        )
        finished_logs = exporter.get_finished_logs()
        self.assertEqual(len(finished_logs), 1)
        warning_log_record = finished_logs[0]
        self.assertEqual(warning_log_record.log_record.body, "Something is wrong")
        self.assertEqual(warning_log_record.log_record.severity_text, "WARN")
        self.assertEqual(warning_log_record.log_record.severity_number, SeverityNumber.WARN)
        self.assertEqual(finished_logs[0].instrumentation_scope.name, "default_level")

    def test_simple_log_record_processor_trace_correlation(self):
        exporter = InMemoryLogRecordExporter()
        logger_provider = LoggerProvider()

        logger_provider.add_log_record_processor(SimpleLogRecordProcessor(exporter))

        logger = logger_provider.get_logger("trace_correlation")

        logger.emit(
            body="Warning message",
            severity_text="WARN",
            severity_number=SeverityNumber.WARN,
        )
        finished_logs = exporter.get_finished_logs()
        self.assertEqual(len(finished_logs), 1)
        sdk_record = finished_logs[0]
        self.assertEqual(sdk_record.log_record.body, "Warning message")
        self.assertEqual(sdk_record.log_record.severity_text, "WARN")
        self.assertEqual(sdk_record.log_record.severity_number, SeverityNumber.WARN)
        self.assertEqual(sdk_record.log_record.trace_id, INVALID_SPAN_CONTEXT.trace_id)
        self.assertEqual(sdk_record.log_record.span_id, INVALID_SPAN_CONTEXT.span_id)
        self.assertEqual(sdk_record.log_record.trace_flags, INVALID_SPAN_CONTEXT.trace_flags)
        self.assertEqual(finished_logs[0].instrumentation_scope.name, "trace_correlation")
        exporter.clear()

        tracer = trace.TracerProvider().get_tracer(__name__)
        with tracer.start_as_current_span("test") as span:
            logger.emit(
                body="Critical message within span",
                severity_text="FATAL",
                severity_number=SeverityNumber.FATAL,
            )

            finished_logs = exporter.get_finished_logs()
            sdk_record = finished_logs[0]
            self.assertEqual(sdk_record.log_record.body, "Critical message within span")
            self.assertEqual(sdk_record.log_record.severity_text, "FATAL")
            self.assertEqual(sdk_record.log_record.severity_number, SeverityNumber.FATAL)
            self.assertEqual(
                finished_logs[0].instrumentation_scope.name,
                "trace_correlation",
            )
            span_context = span.get_span_context()
            self.assertEqual(sdk_record.log_record.trace_id, span_context.trace_id)
            self.assertEqual(sdk_record.log_record.span_id, span_context.span_id)
            self.assertEqual(sdk_record.log_record.trace_flags, span_context.trace_flags)

    def test_simple_log_record_processor_shutdown(self):
        exporter = InMemoryLogRecordExporter()
        logger_provider = LoggerProvider()

        logger_provider.add_log_record_processor(SimpleLogRecordProcessor(exporter))

        logger = logger_provider.get_logger("shutdown")

        logger.emit(
            body="Something is wrong",
            severity_text="WARN",
            severity_number=SeverityNumber.WARN,
        )
        finished_logs = exporter.get_finished_logs()
        self.assertEqual(len(finished_logs), 1)
        warning_log_record = finished_logs[0]
        self.assertEqual(warning_log_record.log_record.body, "Something is wrong")
        self.assertEqual(warning_log_record.log_record.severity_text, "WARN")
        self.assertEqual(warning_log_record.log_record.severity_number, SeverityNumber.WARN)
        self.assertEqual(finished_logs[0].instrumentation_scope.name, "shutdown")
        exporter.clear()
        logger_provider.shutdown()
        logger.emit(body="Log after shutdown", severity_number=SeverityNumber.WARN)
        finished_logs = exporter.get_finished_logs()
        self.assertEqual(len(finished_logs), 0)

    def test_shutdown_forwards_timeout_to_exporter(self):  # pylint: disable=no-self-use
        exporter = Mock(spec=LogRecordExporter)
        SimpleLogRecordProcessor(exporter).shutdown(timeout_millis=1234)
        exporter.shutdown.assert_called_once_with(timeout_millis=1234)

    def test_shutdown_default_timeout(self):  # pylint: disable=no-self-use
        exporter = Mock(spec=LogRecordExporter)
        SimpleLogRecordProcessor(exporter).shutdown()
        exporter.shutdown.assert_called_once_with(timeout_millis=30_000)

    @patch.dict("os.environ", {OTEL_PYTHON_SDK_INTERNAL_METRICS_ENABLED: "true"})
    def test_metrics(self):  # pylint: disable=too-many-locals
        metric_reader = InMemoryMetricReader()
        meter_provider = MeterProvider(metric_readers=[metric_reader])
        num_exports = 0

        def export_logs(_logs):
            nonlocal num_exports
            num_exports += 1
            if num_exports == 3:
                raise RuntimeError("Export failed")
            return LogRecordExportResult.SUCCESS

        exporter = mock.MagicMock()
        exporter.export.side_effect = export_logs
        processor = SimpleLogRecordProcessor(exporter, meter_provider=meter_provider)
        provider = LoggerProvider()
        provider.add_log_record_processor(processor)
        logger = provider.get_logger("test_simple_metrics")

        logger.emit(LogRecord(body="foo", severity_number=SeverityNumber.WARN))
        logger.emit(LogRecord(body="bar", severity_number=SeverityNumber.WARN))
        logger.emit(LogRecord(body="baz", severity_number=SeverityNumber.WARN))

        metrics_data = metric_reader.get_metrics_data()
        scope_metrics = metrics_data.resource_metrics[0].scope_metrics[0]
        self.assertEqual(scope_metrics.scope.name, "opentelemetry-sdk")
        metrics = sorted(scope_metrics.metrics, key=lambda m: m.name)
        self.assertEqual(len(metrics), 1)
        self.assertEqual(metrics[0].name, "otel.sdk.processor.log.processed")
        processed_data_points = metrics[0].data.data_points
        self.assertEqual(len(processed_data_points), 1)
        processed_data_point0 = processed_data_points[0]
        # All 3 logs are counted as processed when submitted to the exporter,
        # independent of the export outcome (the 3rd export fails).
        self.assertEqual(processed_data_point0.value, 3)
        self.assertEqual(
            processed_data_point0.attributes["otel.component.type"],
            "simple_log_processor",
        )
        self.assertTrue(processed_data_point0.attributes["otel.component.name"].startswith("simple_log_processor/"))
        self.assertIsNone(processed_data_point0.attributes.get("error.type"))

    @patch.dict("os.environ", {OTEL_PYTHON_SDK_INTERNAL_METRICS_ENABLED: "true"})
    def test_metrics_already_shutdown(self):
        metric_reader = InMemoryMetricReader()
        meter_provider = MeterProvider(metric_readers=[metric_reader])

        exporter = mock.MagicMock()
        exporter.export.return_value = LogRecordExportResult.SUCCESS
        processor = SimpleLogRecordProcessor(exporter, meter_provider=meter_provider)

        processor.on_emit(EMPTY_LOG)

        # Shut only the processor down; the record emitted afterwards hits the
        # already-shutdown early return and is counted as processed with
        # error.type=already_shutdown (never handed to the exporter).
        processor.shutdown()
        processor.on_emit(EMPTY_LOG)

        metrics_data = metric_reader.get_metrics_data()
        scope_metrics = metrics_data.resource_metrics[0].scope_metrics[0]
        metrics = scope_metrics.metrics
        self.assertEqual(len(metrics), 1)
        self.assertEqual(metrics[0].name, "otel.sdk.processor.log.processed")
        data_points = sorted(
            metrics[0].data.data_points,
            key=lambda dp: dp.attributes.get("error.type", ""),
        )
        self.assertEqual(len(data_points), 2)
        # Successful submission (before shutdown), no error.type.
        self.assertEqual(data_points[0].value, 1)
        self.assertIsNone(data_points[0].attributes.get("error.type"))
        # Dropped after shutdown.
        self.assertEqual(data_points[1].value, 1)
        self.assertEqual(data_points[1].attributes.get("error.type"), "already_shutdown")
        self.assertEqual(exporter.export.call_count, 1)


# Many more test cases for the BatchLogRecordProcessor exist under
# opentelemetry-sdk/tests/shared_internal/test_batch_processor.py.
# Important: make sure to call .shutdown() on the BatchLogRecordProcessor
# before the end of the test, otherwise the worker thread will continue
# to run after the end of the test.
class TestBatchLogRecordProcessor(unittest.TestCase):
    def test_zero_export_timeout_millis(self):
        for argument, env, expected in ((0, "5000", math.inf), (None, "0", math.inf), (5000, "0", 5000)):
            with self.subTest(argument=argument, env=env), mock.patch.dict(os.environ, {OTEL_BLRP_EXPORT_TIMEOUT: env}):
                processor = BatchLogRecordProcessor(InMemoryLogRecordExporter(), export_timeout_millis=argument)
                self.addCleanup(processor.shutdown)
                self.assertEqual(processor._batch_processor._export_timeout_millis, expected)

    def test_invalid_export_timeout_millis(self):
        with self.assertRaises(ValueError):
            BatchLogRecordProcessor(InMemoryLogRecordExporter(), export_timeout_millis=-500)

    def test_emit_call_log_record(self):
        exporter = InMemoryLogRecordExporter()
        log_record_processor = Mock(wraps=BatchLogRecordProcessor(exporter))
        provider = LoggerProvider()
        provider.add_log_record_processor(log_record_processor)

        logger = provider.get_logger("emit_call")

        logger.emit(body="error", severity_number=SeverityNumber.ERROR)
        self.assertEqual(log_record_processor.on_emit.call_count, 1)
        log_record_processor.shutdown()

    def test_on_emit_clears_exception_on_copied_record(self):
        exporter = InMemoryLogRecordExporter()
        processor = BatchLogRecordProcessor(exporter)
        exc = ValueError("boom")
        original_log_record = LogRecord(body="error", exception=exc)
        rw_record = ReadWriteLogRecord(
            log_record=original_log_record,
            instrumentation_scope=InstrumentationScope("example", "example"),
        )

        processor.on_emit(rw_record)
        processor.shutdown()

        # Original record keeps its exception reference for downstream processors
        self.assertIs(original_log_record.exception, exc)
        # Exported record has its exception cleared to avoid retaining stack frames
        finished_logs = exporter.get_finished_logs()
        self.assertEqual(len(finished_logs), 1)
        self.assertIsNone(finished_logs[0].log_record.exception)

    def test_with_multiple_threads(self):  # pylint: disable=no-self-use
        exporter = InMemoryLogRecordExporter()
        batch_processor = BatchLogRecordProcessor(
            exporter,
            max_queue_size=3000,
            max_export_batch_size=50,
            schedule_delay_millis=30000,
            export_timeout_millis=500,
        )

        def bulk_emit(num_emit):
            for _ in range(num_emit):
                batch_processor.on_emit(EMPTY_LOG)

        total_expected_logs = 0
        with ThreadPoolExecutor(max_workers=69) as executor:
            for num_logs_to_emit in range(1, 70):
                executor.submit(bulk_emit, num_logs_to_emit)
                total_expected_logs += num_logs_to_emit

            executor.shutdown()

        batch_processor.shutdown()
        # Wait a bit for logs to flush.
        time.sleep(2)
        assert len(exporter.get_finished_logs()) == total_expected_logs

    def test_args(self):
        exporter = InMemoryLogRecordExporter()
        log_record_processor = BatchLogRecordProcessor(
            exporter,
            max_queue_size=1024,
            schedule_delay_millis=2500,
            max_export_batch_size=256,
            export_timeout_millis=15000,
        )
        self.assertEqual(log_record_processor._batch_processor._exporter, exporter)
        self.assertEqual(log_record_processor._batch_processor._max_queue_size, 1024)
        self.assertEqual(log_record_processor._batch_processor._schedule_delay, 2.5)
        self.assertEqual(log_record_processor._batch_processor._max_export_batch_size, 256)
        self.assertEqual(log_record_processor._batch_processor._export_timeout_millis, 15000)
        log_record_processor.shutdown()

    @patch.dict(
        "os.environ",
        {
            OTEL_BLRP_MAX_QUEUE_SIZE: "1024",
            OTEL_BLRP_SCHEDULE_DELAY: "2500",
            OTEL_BLRP_MAX_EXPORT_BATCH_SIZE: "256",
            OTEL_BLRP_EXPORT_TIMEOUT: "15000",
        },
    )
    def test_env_vars(self):
        exporter = InMemoryLogRecordExporter()
        log_record_processor = BatchLogRecordProcessor(exporter)
        self.assertEqual(log_record_processor._batch_processor._exporter, exporter)
        self.assertEqual(log_record_processor._batch_processor._max_queue_size, 1024)
        self.assertEqual(log_record_processor._batch_processor._schedule_delay, 2.5)
        self.assertEqual(log_record_processor._batch_processor._max_export_batch_size, 256)
        self.assertEqual(log_record_processor._batch_processor._export_timeout_millis, 15000)
        log_record_processor.shutdown()

    def test_args_defaults(self):
        exporter = InMemoryLogRecordExporter()
        log_record_processor = BatchLogRecordProcessor(exporter)
        self.assertEqual(log_record_processor._batch_processor._exporter, exporter)
        self.assertEqual(log_record_processor._batch_processor._max_queue_size, 2048)
        self.assertEqual(log_record_processor._batch_processor._schedule_delay, 1)
        self.assertEqual(log_record_processor._batch_processor._max_export_batch_size, 512)
        self.assertEqual(log_record_processor._batch_processor._export_timeout_millis, 30000)
        log_record_processor.shutdown()

    def test_args_env_var_value_error(self):
        for bad_values in (("a", " ", "One", "@"), ("-1", "-5", "-1", "-1"), ("0", "-1", "0", "-1")):
            env = dict(
                zip(
                    (
                        OTEL_BLRP_MAX_QUEUE_SIZE,
                        OTEL_BLRP_SCHEDULE_DELAY,
                        OTEL_BLRP_MAX_EXPORT_BATCH_SIZE,
                        OTEL_BLRP_EXPORT_TIMEOUT,
                    ),
                    bad_values,
                )
            )
            with self.subTest(env=env), patch.dict("os.environ", env, clear=True):
                processor = BatchLogRecordProcessor(InMemoryLogRecordExporter())

                self.assertEqual(processor._batch_processor._max_queue_size, 2048)
                self.assertEqual(processor._batch_processor._schedule_delay, 1)
                self.assertEqual(processor._batch_processor._max_export_batch_size, 512)
                self.assertEqual(processor._batch_processor._export_timeout_millis, 30000)
                processor.shutdown()

    def test_max_export_batch_size_env_var_bounded_by_queue_size(self):
        for env, kwargs, expected_batch_size in (
            ({OTEL_BLRP_MAX_EXPORT_BATCH_SIZE: "2048"}, {}, 2048),
            ({OTEL_BLRP_MAX_EXPORT_BATCH_SIZE: "2049"}, {}, 512),
            ({OTEL_BLRP_MAX_QUEUE_SIZE: "256"}, {}, 256),
            ({OTEL_BLRP_MAX_QUEUE_SIZE: "256", OTEL_BLRP_MAX_EXPORT_BATCH_SIZE: "-1"}, {}, 256),
            ({OTEL_BLRP_MAX_QUEUE_SIZE: "256", OTEL_BLRP_MAX_EXPORT_BATCH_SIZE: "128"}, {}, 128),
            ({}, {"max_queue_size": 256}, 256),
            ({OTEL_BLRP_MAX_EXPORT_BATCH_SIZE: "300"}, {"max_queue_size": 256}, 256),
        ):
            with self.subTest(env=env, kwargs=kwargs), patch.dict("os.environ", env, clear=True):
                processor = BatchLogRecordProcessor(InMemoryLogRecordExporter(), **kwargs)
                self.assertEqual(processor._batch_processor._max_export_batch_size, expected_batch_size)
                processor.shutdown()

    def test_args_none_defaults(self):
        exporter = InMemoryLogRecordExporter()
        log_record_processor = BatchLogRecordProcessor(
            exporter,
            max_queue_size=None,
            schedule_delay_millis=None,
            max_export_batch_size=None,
            export_timeout_millis=None,
        )
        self.assertEqual(log_record_processor._batch_processor._exporter, exporter)
        self.assertEqual(log_record_processor._batch_processor._max_queue_size, 2048)
        self.assertEqual(log_record_processor._batch_processor._schedule_delay, 1)
        self.assertEqual(log_record_processor._batch_processor._max_export_batch_size, 512)
        self.assertEqual(log_record_processor._batch_processor._export_timeout_millis, 30000)
        log_record_processor.shutdown()

    def test_validation_negative_max_queue_size(self):
        exporter = InMemoryLogRecordExporter()
        self.assertRaises(
            ValueError,
            BatchLogRecordProcessor,
            exporter,
            max_queue_size=0,
        )
        self.assertRaises(
            ValueError,
            BatchLogRecordProcessor,
            exporter,
            max_queue_size=-1,
        )
        self.assertRaises(
            ValueError,
            BatchLogRecordProcessor,
            exporter,
            schedule_delay_millis=-1,
        )
        self.assertRaises(
            ValueError,
            BatchLogRecordProcessor,
            exporter,
            max_export_batch_size=0,
        )
        self.assertRaises(
            ValueError,
            BatchLogRecordProcessor,
            exporter,
            max_export_batch_size=-1,
        )
        self.assertRaises(
            ValueError,
            BatchLogRecordProcessor,
            exporter,
            max_queue_size=100,
            max_export_batch_size=101,
        )
        BatchLogRecordProcessor(exporter, schedule_delay_millis=0).shutdown()

    def test_shutdown_forwards_timeout_to_exporter(self):
        exporter = mock.create_autospec(LogRecordExporter, instance=True)
        processor = BatchLogRecordProcessor(exporter)
        with patch.object(
            processor._batch_processor, "shutdown", wraps=processor._batch_processor.shutdown
        ) as shutdown:
            processor.shutdown(timeout_millis=5000)
        shutdown.assert_called_once_with(timeout_millis=5000)
        exporter.shutdown.assert_called_once()
        timeout_millis = exporter.shutdown.call_args.kwargs["timeout_millis"]
        self.assertGreater(timeout_millis, 0)
        self.assertLessEqual(timeout_millis, 5000)

    @patch.dict("os.environ", {OTEL_PYTHON_SDK_INTERNAL_METRICS_ENABLED: "true"})
    def test_metrics_already_shutdown(self):
        metric_reader = InMemoryMetricReader()
        meter_provider = MeterProvider(metric_readers=[metric_reader])

        exporter = mock.MagicMock()
        exporter.export.return_value = LogRecordExportResult.SUCCESS
        processor = BatchLogRecordProcessor(exporter, meter_provider=meter_provider)

        # Emitted before shutdown: drained on shutdown and counted as a
        # successful submit to the exporter.
        processor.on_emit(EMPTY_LOG)
        processor.shutdown()

        # Emitted after shutdown: dropped and counted as already_shutdown.
        processor.on_emit(EMPTY_LOG)

        metrics_data = metric_reader.get_metrics_data()
        scope_metrics = metrics_data.resource_metrics[0].scope_metrics[0]
        processed = next(m for m in scope_metrics.metrics if m.name == "otel.sdk.processor.log.processed")
        data_points = sorted(
            processed.data.data_points,
            key=lambda dp: dp.attributes.get("error.type", ""),
        )
        self.assertEqual(len(data_points), 2)
        self.assertEqual(data_points[0].value, 1)
        self.assertIsNone(data_points[0].attributes.get("error.type"))
        self.assertEqual(data_points[1].value, 1)
        self.assertEqual(data_points[1].attributes.get("error.type"), "already_shutdown")

    @patch.dict("os.environ", {OTEL_PYTHON_SDK_INTERNAL_METRICS_ENABLED: "true"})
    def test_metrics(self):  # pylint: disable=too-many-locals,too-many-statements
        metric_reader = InMemoryMetricReader()
        meter_provider = MeterProvider(metric_readers=[metric_reader])
        metric_reader._set_meter_provider(NoOpMeterProvider())
        num_exports = 0
        first_export_event = threading.Event()
        last_export_event = threading.Event()
        run_exports = threading.Event()

        def export_logs(_logs):
            first_export_event.set()
            run_exports.wait()
            nonlocal num_exports
            num_exports += 1
            if num_exports == 3:
                last_export_event.set()
                raise BrokenPipeError("Export failed")
            return LogRecordExportResult.SUCCESS

        exporter = mock.MagicMock()
        exporter.export.side_effect = export_logs
        processor = BatchLogRecordProcessor(
            exporter,
            meter_provider=meter_provider,
            max_queue_size=1,
            max_export_batch_size=1,
            schedule_delay_millis=1_000_000_000,  # Manually flush
        )
        provider = LoggerProvider()
        provider.add_log_record_processor(processor)
        logger = provider.get_logger("test_batch_metrics")

        logger.emit(LogRecord(body="foo", severity_number=SeverityNumber.WARN))
        # Wait for log to be sent to exporter
        first_export_event.wait()

        # Queue empty, export in progress, this log is queued
        logger.emit(LogRecord(body="bar", severity_number=SeverityNumber.WARN))

        # Queue full, this log is dropped
        logger.emit(LogRecord(body="baz", severity_number=SeverityNumber.WARN))

        metrics_data = metric_reader.get_metrics_data()
        scope_metrics = metrics_data.resource_metrics[0].scope_metrics[0]
        self.assertEqual(scope_metrics.scope.name, "opentelemetry-sdk")
        metrics = sorted(scope_metrics.metrics, key=lambda m: m.name)
        self.assertEqual(len(metrics), 3)
        self.assertEqual(metrics[0].name, "otel.sdk.processor.log.processed")
        processed_data_points = sorted(
            metrics[0].data.data_points,
            key=lambda dp: dp.attributes.get("error.type", ""),
        )
        # "foo" is counted as processed when submitted to the exporter (before
        # its export call blocks); "baz" is dropped due to a full queue.
        self.assertEqual(len(processed_data_points), 2)
        processed_data_point0 = processed_data_points[0]
        self.assertEqual(processed_data_point0.value, 1)
        self.assertEqual(
            processed_data_point0.attributes["otel.component.type"],
            "batching_log_processor",
        )
        self.assertTrue(processed_data_point0.attributes["otel.component.name"].startswith("batching_log_processor/"))
        self.assertIsNone(processed_data_point0.attributes.get("error.type"))
        processed_data_point_queue_full = processed_data_points[1]
        self.assertEqual(processed_data_point_queue_full.value, 1)
        self.assertEqual(
            processed_data_point_queue_full.attributes.get("error.type"),
            "queue_full",
        )
        self.assertEqual(metrics[1].name, "otel.sdk.processor.log.queue.capacity")
        queue_capacity_data_point = metrics[1].data.data_points[0]
        self.assertEqual(queue_capacity_data_point.value, 1)
        self.assertEqual(
            queue_capacity_data_point.attributes["otel.component.type"],
            "batching_log_processor",
        )
        self.assertTrue(
            queue_capacity_data_point.attributes["otel.component.name"].startswith("batching_log_processor/")
        )
        self.assertEqual(metrics[2].name, "otel.sdk.processor.log.queue.size")
        self.assertEqual(metrics[2].unit, "{log_record}")
        self.assertEqual(
            metrics[2].description,
            "The number of log records in the queue of a given instance of an SDK log processor.",
        )
        queue_size_data_point = metrics[2].data.data_points[0]
        self.assertEqual(queue_size_data_point.value, 1)
        self.assertEqual(
            queue_size_data_point.attributes["otel.component.type"],
            "batching_log_processor",
        )
        self.assertTrue(queue_size_data_point.attributes["otel.component.name"].startswith("batching_log_processor/"))

        run_exports.set()
        provider.force_flush()

        # This log is processed and exporter returns an error
        logger.emit(LogRecord(body="baz", severity_number=SeverityNumber.WARN))
        provider.force_flush()
        last_export_event.wait()

        metrics_data = metric_reader.get_metrics_data()
        scope_metrics = metrics_data.resource_metrics[0].scope_metrics[0]
        self.assertEqual(scope_metrics.scope.name, "opentelemetry-sdk")
        metrics = sorted(scope_metrics.metrics, key=lambda m: m.name)
        self.assertEqual(len(metrics), 3)
        self.assertEqual(metrics[0].name, "otel.sdk.processor.log.processed")
        processed_data_points = sorted(
            metrics[0].data.data_points,
            key=lambda dp: dp.attributes.get("error.type", ""),
        )
        # "foo", "bar" and "failed" are all counted as processed when submitted
        # to the exporter, independent of the export outcome ("failed" raises).
        # "baz" remains a queue_full drop.
        self.assertEqual(len(processed_data_points), 2)
        processed_data_point0 = processed_data_points[0]
        self.assertEqual(processed_data_point0.value, 3)
        self.assertEqual(
            processed_data_point0.attributes["otel.component.type"],
            "batching_log_processor",
        )
        self.assertTrue(processed_data_point0.attributes["otel.component.name"].startswith("batching_log_processor/"))
        self.assertIsNone(processed_data_point0.attributes.get("error.type"))
        processed_data_point1 = processed_data_points[1]
        self.assertEqual(processed_data_point1.value, 1)
        self.assertEqual(
            processed_data_point1.attributes["otel.component.type"],
            "batching_log_processor",
        )
        self.assertTrue(processed_data_point1.attributes["otel.component.name"].startswith("batching_log_processor/"))
        self.assertEqual(processed_data_point1.attributes.get("error.type"), "queue_full")
        self.assertEqual(metrics[1].name, "otel.sdk.processor.log.queue.capacity")
        queue_capacity_data_point = metrics[1].data.data_points[0]
        self.assertEqual(queue_capacity_data_point.value, 1)
        self.assertEqual(
            queue_capacity_data_point.attributes["otel.component.type"],
            "batching_log_processor",
        )
        self.assertTrue(
            queue_capacity_data_point.attributes["otel.component.name"].startswith("batching_log_processor/")
        )
        self.assertEqual(metrics[2].name, "otel.sdk.processor.log.queue.size")
        self.assertEqual(metrics[2].unit, "{log_record}")
        self.assertEqual(
            metrics[2].description,
            "The number of log records in the queue of a given instance of an SDK log processor.",
        )
        queue_size_data_point = metrics[2].data.data_points[0]
        self.assertEqual(queue_size_data_point.value, 0)
        self.assertEqual(
            queue_size_data_point.attributes["otel.component.type"],
            "batching_log_processor",
        )
        self.assertTrue(queue_size_data_point.attributes["otel.component.name"].startswith("batching_log_processor/"))

        provider.shutdown()

    @mock.patch.dict(os.environ, {OTEL_PYTHON_SDK_INTERNAL_METRICS_ENABLED: "true"})
    def test_queue_capacity_with_proxy_meter_provider(self):
        reset_metrics_globals()
        self.addCleanup(reset_metrics_globals)
        exporter = mock.MagicMock()
        log_processor = BatchLogRecordProcessor(
            exporter,
            max_queue_size=1024,
            max_export_batch_size=256,
        )
        self.addCleanup(log_processor.shutdown)

        metric_reader = InMemoryMetricReader()
        meter_provider = MeterProvider(metric_readers=[metric_reader])
        self.addCleanup(meter_provider.shutdown)
        metrics_api.set_meter_provider(meter_provider)

        metrics_data = metric_reader.get_metrics_data()
        scope_metrics = metrics_data.resource_metrics[0].scope_metrics[0]
        capacity_metric = next(
            (m for m in scope_metrics.metrics if m.name == "otel.sdk.processor.log.queue.capacity"),
            None,
        )
        self.assertIsNotNone(capacity_metric)
        data_point = capacity_metric.data.data_points[0]
        self.assertEqual(data_point.value, 1024)
        self.assertEqual(
            data_point.attributes["otel.component.type"],
            "batching_log_processor",
        )
        self.assertTrue(data_point.attributes["otel.component.name"].startswith("batching_log_processor/"))

    @mock.patch.dict(os.environ, {OTEL_PYTHON_SDK_INTERNAL_METRICS_ENABLED: "true"})
    def test_queue_metrics_with_multiple_processors(self):
        for deferred_meter_provider in (False, True):
            with self.subTest(deferred_meter_provider=deferred_meter_provider):
                reset_metrics_globals()
                self.addCleanup(reset_metrics_globals)
                metric_reader = InMemoryMetricReader()
                meter_provider = MeterProvider(metric_readers=[metric_reader])
                self.addCleanup(meter_provider.shutdown)

                expected_sizes = {}
                expected_capacities = {}
                for queue_size, capacity in ((1, 1024), (3, 2048)):
                    processor = BatchLogRecordProcessor(
                        mock.MagicMock(),
                        max_queue_size=capacity,
                        schedule_delay_millis=60_000,
                        meter_provider=None if deferred_meter_provider else meter_provider,
                    )
                    self.addCleanup(processor.shutdown)
                    for _ in range(queue_size):
                        processor.on_emit(EMPTY_LOG)
                    component_name = processor._batch_processor._metrics._standard_attrs["otel.component.name"]
                    expected_sizes[component_name] = queue_size
                    expected_capacities[component_name] = capacity
                if deferred_meter_provider:
                    metrics_api.set_meter_provider(meter_provider)

                values = {
                    metric.name: {
                        point.attributes["otel.component.name"]: point.value for point in metric.data.data_points
                    }
                    for metric in metric_reader.get_metrics_data().resource_metrics[0].scope_metrics[0].metrics
                }
                self.assertEqual(len(expected_sizes), 2)
                self.assertEqual(values["otel.sdk.processor.log.queue.size"], expected_sizes)
                self.assertEqual(values["otel.sdk.processor.log.queue.capacity"], expected_capacities)

    @mock.patch.dict(os.environ, {OTEL_PYTHON_SDK_INTERNAL_METRICS_ENABLED: "true"})
    def test_queue_capacity_ignores_up_down_counter_delta_temporality(self):
        """Verify that setting DELTA temporality on UpDownCounter (as in #5891)
        does not apply to the capacity metric now that it is an ObservableUpDownCounter.
        The instrument ignores that setting and retains its default cumulative temporality,
        ensuring the full capacity is reported across all collection cycles.
        """
        # When MetricReader sets DELTA temporality only for UpDownCounter (#5891),
        # that setting does not apply to ObservableUpDownCounter. The capacity instrument
        # therefore ignores the UpDownCounter DELTA setting and uses default CUMULATIVE
        # temporality, ensuring the capacity value is not dropped on subsequent collections.
        metric_reader = InMemoryMetricReader(
            preferred_temporality={
                UpDownCounter: AggregationTemporality.DELTA,
            }
        )
        meter_provider = MeterProvider(metric_readers=[metric_reader])
        self.addCleanup(meter_provider.shutdown)
        exporter = mock.MagicMock()
        log_processor = BatchLogRecordProcessor(
            exporter,
            meter_provider=meter_provider,
            max_queue_size=1024,
            max_export_batch_size=512,
        )
        self.addCleanup(log_processor.shutdown)

        # First collection
        metrics_data_1 = metric_reader.get_metrics_data()
        scope_metrics_1 = metrics_data_1.resource_metrics[0].scope_metrics[0]
        capacity_metric_1 = next(
            (m for m in scope_metrics_1.metrics if m.name == "otel.sdk.processor.log.queue.capacity"),
            None,
        )
        self.assertIsNotNone(capacity_metric_1)
        self.assertEqual(capacity_metric_1.data.data_points[0].value, 1024)

        # Second collection - verify capacity metric is still reported with full capacity
        metrics_data_2 = metric_reader.get_metrics_data()
        scope_metrics_2 = metrics_data_2.resource_metrics[0].scope_metrics[0]
        capacity_metric_2 = next(
            (m for m in scope_metrics_2.metrics if m.name == "otel.sdk.processor.log.queue.capacity"),
            None,
        )
        self.assertIsNotNone(capacity_metric_2)
        self.assertEqual(capacity_metric_2.data.data_points[0].value, 1024)

    @mock.patch.dict(os.environ, {OTEL_PYTHON_SDK_INTERNAL_METRICS_ENABLED: "true"})
    def test_queue_capacity_observable_delta_temporality(self):
        """When MetricReader explicitly configures ObservableUpDownCounter to DELTA,
        _SumAggregation converts cumulative observations to deltas (value - previous).
        Cycle 1 delta: 1024 - 0 = 1024.
        Cycle 2 delta: 1024 - 1024 = 0 (capacity unchanged between collections).
        """
        metric_reader = InMemoryMetricReader(
            preferred_temporality={
                ObservableUpDownCounter: AggregationTemporality.DELTA,
            }
        )
        meter_provider = MeterProvider(metric_readers=[metric_reader])
        self.addCleanup(meter_provider.shutdown)
        exporter = mock.MagicMock()
        log_processor = BatchLogRecordProcessor(
            exporter,
            meter_provider=meter_provider,
            max_queue_size=1024,
            max_export_batch_size=512,
        )
        self.addCleanup(log_processor.shutdown)

        # First collection
        metrics_data_1 = metric_reader.get_metrics_data()
        scope_metrics_1 = metrics_data_1.resource_metrics[0].scope_metrics[0]
        capacity_metric_1 = next(
            (m for m in scope_metrics_1.metrics if m.name == "otel.sdk.processor.log.queue.capacity"),
            None,
        )
        self.assertIsNotNone(capacity_metric_1)
        self.assertEqual(capacity_metric_1.data.data_points[0].value, 1024)

        # Second collection - delta of unchanged capacity is 0
        metrics_data_2 = metric_reader.get_metrics_data()
        scope_metrics_2 = metrics_data_2.resource_metrics[0].scope_metrics[0]
        capacity_metric_2 = next(
            (m for m in scope_metrics_2.metrics if m.name == "otel.sdk.processor.log.queue.capacity"),
            None,
        )
        self.assertIsNotNone(capacity_metric_2)
        self.assertEqual(capacity_metric_2.data.data_points[0].value, 0)


class TestConsoleLogExporter(unittest.TestCase):
    def test_export(self):  # pylint: disable=no-self-use
        """Check that the console exporter prints log records."""
        ctx = set_span_in_context(
            NonRecordingSpan(
                SpanContext(
                    2604504634922341076776623263868986797,
                    5213367945872657620,
                    False,
                    TraceFlags(0x01),
                )
            )
        )
        log_record = ReadableLogRecord(
            LogRecord(
                timestamp=int(time.time() * 1e9),
                context=ctx,
                severity_text="WARN",
                severity_number=SeverityNumber.WARN,
                body="Zhengzhou, We have a heaviest rains in 1000 years",
                attributes={"a": 1, "b": "c"},
            ),
            resource=SDKResource({"key": "value"}),
            instrumentation_scope=InstrumentationScope("first_name", "first_version"),
        )
        exporter = ConsoleLogRecordExporter()
        # Mocking stdout interferes with debugging and test reporting, mock on
        # the exporter instance instead.

        with patch.object(exporter, "out") as mock_stdout:
            exporter.export([log_record])
        mock_stdout.write.assert_called_once_with(log_record.to_json() + os.linesep)

        self.assertEqual(mock_stdout.write.call_count, 1)
        self.assertEqual(mock_stdout.flush.call_count, 1)

    def test_export_custom(self):  # pylint: disable=no-self-use
        """Check that console exporter uses custom io, formatter."""
        mock_record_str = Mock(str)

        def formatter(record):  # pylint: disable=unused-argument
            return mock_record_str

        mock_stdout = Mock()
        exporter = ConsoleLogRecordExporter(out=mock_stdout, formatter=formatter)
        exporter.export([EMPTY_LOG])

        mock_stdout.write.assert_called_once_with(mock_record_str)

    def test_force_flush(self):
        exporter = ConsoleLogRecordExporter()
        self.assertTrue(exporter.force_flush())


class TestInMemoryLogRecordExporter(unittest.TestCase):
    def test_force_flush(self):
        exporter = InMemoryLogRecordExporter()
        self.assertTrue(exporter.force_flush())
