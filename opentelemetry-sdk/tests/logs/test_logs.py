# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

# pylint: disable=protected-access,too-many-public-methods

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from opentelemetry.attributes import BoundedAttributes
from opentelemetry.context import Context, attach, detach, get_current, set_value
from opentelemetry.logs import LogRecord, SeverityNumber
from opentelemetry.sdk.environment_variables import (
    OTEL_EXPERIMENTAL_RESOURCE_DETECTORS,
    OTEL_SDK_DISABLED,
)
from opentelemetry.sdk.logs import (
    Logger,
    LoggerProvider,
    ReadableLogRecord,
    ReadWriteLogRecord,
)
from opentelemetry.sdk.logs._internal import (
    NoOpLogger,
    SynchronousMultiLogRecordProcessor,
    _disable_logger_configurator,
    _LoggerConfig,
    _RuleBasedLoggerConfigurator,
    create_logger_metrics,
)
from opentelemetry.sdk.logs._processors_experimental import (
    EventToSpanEventBridgeLogRecordProcessor,
)
from opentelemetry.sdk.logs.export import (
    InMemoryLogRecordExporter,
    SimpleLogRecordProcessor,
)
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.sampling import ALWAYS_OFF, AlwaysRecordSampler
from opentelemetry.sdk.util.instrumentation import (
    InstrumentationScope,
    _scope_name_matches_glob,
)
from opentelemetry.semconv.attributes import exception_attributes
from opentelemetry.trace import (
    NonRecordingSpan,
    Span,
    SpanContext,
    TraceFlags,
    get_current_span,
    set_span_in_context,
)


class TestLoggerProvider(unittest.TestCase):
    def test_resource(self):
        """
        `LoggerProvider` provides a way to allow a `Resource` to be specified.
        """

        logger_provider_0 = LoggerProvider()
        logger_provider_1 = LoggerProvider()

        self.assertEqual(
            logger_provider_0.resource,
            logger_provider_1.resource,
        )
        self.assertIsInstance(logger_provider_0.resource, Resource)
        self.assertIsInstance(logger_provider_1.resource, Resource)

        resource = Resource({"key": "value"})
        self.assertIs(LoggerProvider(resource=resource).resource, resource)

    def test_update_resource(self):
        initial_resource = Resource({"one": "one", "two": "old"})
        updating_resource = Resource({"two": "new", "three": "three"})
        logger_provider = LoggerProvider(resource=initial_resource)
        logger = logger_provider.get_logger("name")
        other_logger = logger_provider.get_logger("other", attributes={"key": "value"})
        processor_mock = Mock()
        logger_provider.add_log_record_processor(processor_mock)

        logger_provider._update_resource(updating_resource)

        self.assertEqual(
            logger_provider.resource.attributes,
            {"one": "one", "two": "new", "three": "three"},
        )
        self.assertIs(logger.resource, logger_provider.resource)
        self.assertIs(other_logger.resource, logger_provider.resource)

        logger.emit(LogRecord(observed_timestamp=0, body="a log line"))
        log_data = processor_mock.on_emit.call_args.args[0]
        self.assertIs(log_data.resource, logger_provider.resource)

        new_logger = logger_provider.get_logger("new")
        self.assertIs(new_logger.resource, logger_provider.resource)

    @unittest.skipUnless(
        hasattr(os, "fork") and hasattr(os, "register_at_fork"),
        "requires os.fork and os.register_at_fork",
    )
    def test_logger_provider_updates_process_dependent_resource_after_fork(
        self,
    ):
        script_path = Path(__file__).parent / "scripts" / "logger_provider_resource_after_fork.py"

        result = subprocess.run(
            [sys.executable, str(script_path)],
            capture_output=True,
            check=False,
            text=True,
            env={
                **os.environ,
                OTEL_EXPERIMENTAL_RESOURCE_DETECTORS: "process",
            },
        )
        self.assertEqual(
            result.returncode,
            0,
            f"stdout: {result.stdout}\nstderr: {result.stderr}",
        )
        lines = result.stdout.strip().splitlines()
        child_payload = json.loads(lines[0])
        parent_payload = json.loads(lines[1])

        self.assertEqual(parent_payload["parent_resource_pid"], parent_payload["parent_pid"])
        self.assertEqual(parent_payload["parent_logger_pid"], parent_payload["parent_pid"])
        self.assertEqual(
            parent_payload["parent_resource_pid_after_fork"],
            parent_payload["parent_pid"],
        )
        self.assertEqual(
            parent_payload["parent_logger_pid_after_fork"],
            parent_payload["parent_pid"],
        )

        self.assertNotEqual(child_payload["child_pid"], parent_payload["parent_pid"])
        self.assertEqual(child_payload["provider_pid"], child_payload["child_pid"])
        self.assertEqual(child_payload["cached_logger_pid"], child_payload["child_pid"])
        self.assertEqual(child_payload["new_logger_pid"], child_payload["child_pid"])
        self.assertEqual(
            child_payload["exported_resource_pids"],
            [child_payload["child_pid"], child_payload["child_pid"]],
        )
        self.assertEqual(child_payload["log_bodies"], ["cached", "new"])

    def test_get_logger(self):
        """
        `LoggerProvider.get_logger` arguments are used to create an
        `InstrumentationScope` object on the created `Logger`.
        """

        logger = LoggerProvider().get_logger(
            "name",
            version="version",
            schema_url="schema_url",
            attributes={"key": "value"},
        )

        self.assertEqual(logger._instrumentation_scope.name, "name")
        self.assertEqual(logger._instrumentation_scope.version, "version")
        self.assertEqual(logger._instrumentation_scope.schema_url, "schema_url")
        self.assertEqual(logger._instrumentation_scope.attributes, {"key": "value"})

    @patch.dict("os.environ", {OTEL_SDK_DISABLED: "true"})
    def test_get_logger_with_sdk_disabled(self):
        logger = LoggerProvider().get_logger(Mock())

        self.assertIsInstance(logger, NoOpLogger)

    @patch.object(Resource, "create")
    def test_logger_provider_init(self, resource_patch):
        logger_provider = LoggerProvider()
        resource_patch.assert_called_once()
        self.assertIsNotNone(logger_provider._resource)
        self.assertTrue(
            isinstance(
                logger_provider._multi_log_record_processor,
                SynchronousMultiLogRecordProcessor,
            )
        )
        self.assertIsNotNone(logger_provider._at_exit_handler)

    def test_default_logger_configurator(self):
        provider = LoggerProvider()
        logger = provider.get_logger("module_name", version="1.0", schema_url="schema_url")
        other_logger = provider.get_logger("other_module_name", version="1.0", schema_url="schema_url")
        self.assertTrue(logger._logger_config.is_enabled)
        self.assertTrue(other_logger._logger_config.is_enabled)

    def test_logger_provider_with_disabled_configurator(self):
        provider = LoggerProvider(_logger_configurator=_disable_logger_configurator)
        logger = provider.get_logger("test")
        self.assertFalse(logger._logger_config.is_enabled)

    def test_logger_provider_with_custom_configurator(self):
        def configurator(scope):
            if scope.name == "disabled_logger":
                return _LoggerConfig(is_enabled=False)
            return _LoggerConfig.default()

        provider = LoggerProvider(_logger_configurator=configurator)
        enabled = provider.get_logger("enabled_logger")
        disabled = provider.get_logger("disabled_logger")
        self.assertTrue(enabled._logger_config.is_enabled)
        self.assertFalse(disabled._logger_config.is_enabled)

    def test_set_logger_configurator_updates_existing_loggers(self):
        provider = LoggerProvider()
        logger = provider.get_logger("test")
        self.assertTrue(logger._logger_config.is_enabled)

        provider._set_logger_configurator(logger_configurator=_disable_logger_configurator)
        self.assertFalse(logger._logger_config.is_enabled)

    def test_set_logger_configurator_affects_new_loggers(self):
        provider = LoggerProvider()
        provider._set_logger_configurator(logger_configurator=_disable_logger_configurator)
        logger = provider.get_logger("new_logger")
        self.assertFalse(logger._logger_config.is_enabled)

    # pylint: disable-next=no-self-use
    def test_disabled_logger_skips_emit(self):
        provider = LoggerProvider(_logger_configurator=_disable_logger_configurator)
        logger = provider.get_logger("test")
        processor_mock = Mock()
        provider.add_log_record_processor(processor_mock)

        logger.emit(LogRecord(observed_timestamp=0, body="should not be emitted"))
        processor_mock.on_emit.assert_not_called()

    def test_rule_based_logger_configurator(self):
        rules = [
            (
                _scope_name_matches_glob(glob_pattern="module_name"),
                _LoggerConfig(is_enabled=True),
            ),
            (
                _scope_name_matches_glob(glob_pattern="other_module_name"),
                _LoggerConfig(is_enabled=False),
            ),
        ]
        configurator = _RuleBasedLoggerConfigurator(rules=rules, default_config=_LoggerConfig(is_enabled=True))

        provider = LoggerProvider()
        logger = provider.get_logger("module_name", version="1.0", schema_url="schema_url")
        other_logger = provider.get_logger("other_module_name", version="1.0", schema_url="schema_url")

        self.assertTrue(logger._logger_config.is_enabled)
        self.assertTrue(other_logger._logger_config.is_enabled)

        provider._set_logger_configurator(logger_configurator=configurator)

        self.assertTrue(logger._logger_config.is_enabled)
        self.assertFalse(other_logger._logger_config.is_enabled)

    def test_rule_based_logger_configurator_default_when_rules_dont_match(
        self,
    ):
        rules = [
            (
                _scope_name_matches_glob(glob_pattern="module_name"),
                _LoggerConfig(is_enabled=False),
            ),
        ]
        configurator = _RuleBasedLoggerConfigurator(rules=rules, default_config=_LoggerConfig(is_enabled=True))

        provider = LoggerProvider()
        logger = provider.get_logger("module_name", version="1.0", schema_url="schema_url")
        other_logger = provider.get_logger("other_module_name", version="1.0", schema_url="schema_url")

        self.assertTrue(logger._logger_config.is_enabled)
        self.assertTrue(other_logger._logger_config.is_enabled)

        provider._set_logger_configurator(logger_configurator=configurator)

        self.assertFalse(logger._logger_config.is_enabled)
        self.assertTrue(other_logger._logger_config.is_enabled)

    def test_rule_based_configurator_first_match_wins(self):
        disabled_config = _LoggerConfig(is_enabled=False)
        enabled_config = _LoggerConfig(is_enabled=True)
        configurator = _RuleBasedLoggerConfigurator(
            rules=[
                (lambda s: s.name == "foo", disabled_config),
                (lambda s: s.name == "foo", enabled_config),
            ],
            default_config=enabled_config,
        )
        scope = InstrumentationScope("foo", "1.0")
        result = configurator(scope)
        self.assertFalse(result.is_enabled)


class TestEventToSpanEventBridgeLogRecordProcessor(unittest.TestCase):
    def setUp(self):
        tracer_provider = TracerProvider()
        self.addCleanup(tracer_provider.shutdown)
        self.tracer = tracer_provider.get_tracer(__name__)
        provider = LoggerProvider()
        self.addCleanup(provider.shutdown)
        self.bridge = EventToSpanEventBridgeLogRecordProcessor()
        self.exporter = InMemoryLogRecordExporter()
        provider.add_log_record_processor(self.bridge)
        provider.add_log_record_processor(SimpleLogRecordProcessor(self.exporter))
        self.logger = provider.get_logger(__name__)

    def test_enabled_requires_event_name(self):
        self.assertFalse(self.bridge.enabled())
        self.assertFalse(self.bridge.enabled(event_name=""))
        self.assertTrue(self.bridge.enabled(event_name="order.created"))

    def test_event_and_original_log(self):
        attributes = {"order.id": 42, "items": ("a", "b")}
        with self.tracer.start_as_current_span("checkout") as span:
            record = LogRecord(
                event_name="order.created",
                timestamp=123,
                observed_timestamp=456,
                attributes=attributes,
                body="Order created",
                severity_number=SeverityNumber.INFO,
            )
            self.logger.emit(record)

        (event,) = span.events
        self.assertEqual(event.name, "order.created")
        self.assertEqual(event.timestamp, 123)
        self.assertEqual(event.attributes, attributes)
        logs = self.exporter.get_finished_logs()
        self.assertEqual(len(logs), 1)
        self.assertIs(logs[0].log_record, record)
        self.assertEqual(record.body, "Order created")
        self.assertEqual(record.attributes, attributes)
        self.assertEqual(record.event_name, "order.created")

    def test_timestamp_fallback(self):
        for timestamp, expected in ((None, 456), (0, 0)):
            with self.subTest(timestamp=timestamp), self.tracer.start_as_current_span("test") as span:
                self.logger.emit(event_name="event", timestamp=timestamp, observed_timestamp=456)
                self.assertEqual(span.events[0].timestamp, expected)

    def test_explicit_context_with_unsampled_recording_span(self):
        provider = TracerProvider(sampler=AlwaysRecordSampler(ALWAYS_OFF))
        self.addCleanup(provider.shutdown)
        with (
            provider.get_tracer(__name__).start_as_current_span("target") as target,
            self.tracer.start_as_current_span("ambient", context=Context()) as ambient,
        ):
            self.logger.emit(event_name="event", context=set_span_in_context(target))
        self.assertFalse(target.get_span_context().trace_flags.sampled)
        self.assertEqual([event.name for event in target.events], ["event"])
        self.assertFalse(ambient.events)

    def test_missing_event_name(self):
        with self.tracer.start_as_current_span("test") as span:
            for name in (None, ""):
                self.logger.emit(event_name=name, body="ordinary log")
        self.assertFalse(span.events)
        self.assertEqual(len(self.exporter.get_finished_logs()), 2)

    def test_missing_or_non_recording_span(self):
        self.logger.emit(event_name="no.span")
        with self.tracer.start_as_current_span("test") as span:
            non_recording = NonRecordingSpan(span.get_span_context())
            with patch.object(non_recording, "add_event") as add_event:
                self.logger.emit(event_name="non.recording", context=set_span_in_context(non_recording))
                add_event.assert_not_called()
        self.assertFalse(span.events)
        self.assertEqual(len(self.exporter.get_finished_logs()), 2)

    def test_span_ends_before_log_is_emitted(self):
        with self.tracer.start_as_current_span("test") as span:
            record = LogRecord(event_name="ended")

        self.assertIs(get_current_span(record.context), span)
        with patch.object(span, "add_event") as add_event:
            self.logger.emit(record)
            add_event.assert_not_called()
        self.assertFalse(span.events)
        self.assertEqual(len(self.exporter.get_finished_logs()), 1)

    def test_mismatched_ids(self):
        with self.tracer.start_as_current_span("test") as span:
            for field in ("trace_id", "span_id"):
                with self.subTest(field=field):
                    record = LogRecord(event_name="event")
                    setattr(record, field, 2 if getattr(record, field) == 1 else 1)
                    self.logger.emit(record)
                    self.assertFalse(span.events)

    def test_matching_invalid_ids(self):
        span = Mock(spec=Span)
        span.is_recording.return_value = True
        for trace_id, span_id in ((0, 1), (1, 0)):
            with self.subTest(trace_id=trace_id, span_id=span_id):
                span.get_span_context.return_value = SpanContext(trace_id, span_id, is_remote=False)
                self.logger.emit(event_name="event", context=set_span_in_context(span))
                span.add_event.assert_not_called()

    def test_span_error_does_not_interrupt_log_processing(self):
        with (
            self.tracer.start_as_current_span("test") as span,
            patch.object(span, "add_event", side_effect=RuntimeError("failed")),
            self.assertLogs("opentelemetry.sdk.logs._processors_experimental", level="ERROR"),
        ):
            self.logger.emit(event_name="event")
        self.assertEqual([log.log_record.event_name for log in self.exporter.get_finished_logs()], ["event"])

    def test_lifecycle(self):
        self.assertTrue(self.bridge.force_flush())
        self.bridge.shutdown()
        self.bridge.shutdown()
        self.assertFalse(self.bridge.enabled(event_name="event"))
        with self.tracer.start_as_current_span("test") as span:
            self.logger.emit(event_name="event")
        self.assertFalse(span.events)
        self.assertEqual(len(self.exporter.get_finished_logs()), 1)


class TestReadableLogRecord(unittest.TestCase):
    def setUp(self):
        self.log_record = LogRecord(
            timestamp=1234567890,
            observed_timestamp=1234567891,
            body="Test log message",
            attributes={"key": "value"},
            severity_number=SeverityNumber.INFO,
            severity_text="INFO",
        )
        self.resource = Resource({"service.name": "test-service"})
        self.readable_log_record = ReadableLogRecord(
            log_record=self.log_record,
            resource=self.resource,
            instrumentation_scope=None,
        )

    def test_readable_log_record_is_frozen(self):
        """Test that ReadableLogRecord is frozen and cannot be modified."""
        with self.assertRaises((AttributeError, TypeError)):
            self.readable_log_record.log_record = LogRecord(timestamp=999, body="Modified")

    def test_readable_log_record_can_read_attributes(self):
        """Test that ReadableLogRecord provides read access to all fields."""
        self.assertEqual(self.readable_log_record.log_record.timestamp, 1234567890)
        self.assertEqual(self.readable_log_record.log_record.body, "Test log message")
        self.assertEqual(self.readable_log_record.log_record.attributes["key"], "value")
        self.assertEqual(
            self.readable_log_record.resource.attributes["service.name"],
            "test-service",
        )


class TestLogger(unittest.TestCase):
    @staticmethod
    def _get_logger():
        log_record_processor_mock = Mock()
        logger = Logger(
            resource=Resource.create({}),
            multi_log_record_processor=log_record_processor_mock,
            instrumentation_scope=InstrumentationScope(
                "name",
                "version",
                "schema_url",
                {"an": "attribute"},
            ),
            logger_metrics=create_logger_metrics(Mock(), False),
            _logger_config=_LoggerConfig.default(),
        )
        return logger, log_record_processor_mock

    def test_can_emit_logrecord(self):
        logger, log_record_processor_mock = self._get_logger()
        log_record = LogRecord(
            observed_timestamp=0,
            body="a log line",
        )

        logger.emit(log_record)
        log_record_processor_mock.on_emit.assert_called_once()
        log_data = log_record_processor_mock.on_emit.call_args.args[0]
        self.assertTrue(isinstance(log_data.log_record, LogRecord))
        self.assertTrue(log_data.log_record is log_record)

    def test_can_emit_api_logrecord(self):
        logger, log_record_processor_mock = self._get_logger()
        api_log_record = LogRecord(
            observed_timestamp=0,
            body="a log line",
        )
        logger.emit(api_log_record)
        log_record_processor_mock.on_emit.assert_called_once()
        log_data = log_record_processor_mock.on_emit.call_args.args[0]
        log_record = log_data.log_record
        self.assertTrue(isinstance(log_record, LogRecord))
        self.assertEqual(log_record.timestamp, None)
        self.assertEqual(log_record.observed_timestamp, 0)
        self.assertIsNotNone(log_record.context)
        self.assertEqual(log_record.severity_number, None)
        self.assertEqual(log_record.severity_text, None)
        self.assertEqual(log_record.body, "a log line")
        self.assertEqual(log_record.attributes, {})
        self.assertEqual(log_record.event_name, None)
        self.assertEqual(log_data.resource, logger.resource)

    def test_can_emit_with_keywords_arguments(self):
        logger, log_record_processor_mock = self._get_logger()

        log_record = LogRecord(
            timestamp=100,
            observed_timestamp=101,
            context=get_current(),
            severity_number=SeverityNumber.WARN,
            severity_text="warn",
            body="a body",
            attributes={"some": "attributes"},
            event_name="event_name",
        )
        logger.emit(log_record)
        log_record_processor_mock.on_emit.assert_called_once()
        log_data = log_record_processor_mock.on_emit.call_args.args[0]
        result_log_record = log_data.log_record
        self.assertTrue(isinstance(result_log_record, LogRecord))
        self.assertEqual(result_log_record.timestamp, 100)
        self.assertEqual(result_log_record.observed_timestamp, 101)
        self.assertIsNotNone(result_log_record.context)
        self.assertEqual(result_log_record.severity_number, SeverityNumber.WARN)
        self.assertEqual(result_log_record.severity_text, "warn")
        self.assertEqual(result_log_record.body, "a body")
        self.assertEqual(result_log_record.attributes, {"some": "attributes"})
        self.assertEqual(result_log_record.event_name, "event_name")
        self.assertEqual(log_data.resource, logger.resource)

    def test_emit_with_exception_adds_attributes(self):
        logger, log_record_processor_mock = self._get_logger()
        exc = ValueError("boom")

        logger.emit(body="a log line", exception=exc)
        log_record_processor_mock.on_emit.assert_called_once()
        log_data = log_record_processor_mock.on_emit.call_args.args[0]
        attributes = dict(log_data.log_record.attributes)
        self.assertEqual(attributes[exception_attributes.EXCEPTION_TYPE], "ValueError")
        self.assertEqual(attributes[exception_attributes.EXCEPTION_MESSAGE], "boom")
        self.assertIn(
            "ValueError: boom",
            attributes[exception_attributes.EXCEPTION_STACKTRACE],
        )

    def test_emit_with_raised_exception_has_stacktrace(self):
        logger, log_record_processor_mock = self._get_logger()

        try:
            raise ValueError("boom")
        except ValueError as exc:
            logger.emit(body="error", exception=exc)

        log_record_processor_mock.on_emit.assert_called_once()
        log_data = log_record_processor_mock.on_emit.call_args.args[0]
        stacktrace = dict(log_data.log_record.attributes)[exception_attributes.EXCEPTION_STACKTRACE]
        self.assertIn("Traceback (most recent call last)", stacktrace)
        self.assertIn("raise ValueError", stacktrace)

    def test_emit_logrecord_exception_preserves_user_attributes(self):
        logger, log_record_processor_mock = self._get_logger()
        exc = ValueError("boom")
        log_record = LogRecord(
            observed_timestamp=0,
            body="a log line",
            attributes={exception_attributes.EXCEPTION_TYPE: "custom"},
            exception=exc,
        )

        logger.emit(log_record)
        log_record_processor_mock.on_emit.assert_called_once()
        log_data = log_record_processor_mock.on_emit.call_args.args[0]
        attributes = dict(log_data.log_record.attributes)
        self.assertEqual(attributes[exception_attributes.EXCEPTION_TYPE], "custom")
        self.assertEqual(attributes[exception_attributes.EXCEPTION_MESSAGE], "boom")

    def test_emit_logrecord_exception_with_immutable_attributes(self):
        logger, log_record_processor_mock = self._get_logger()
        exc = ValueError("boom")
        original_attributes = BoundedAttributes(
            attributes={"custom": "value"},
            immutable=True,
        )
        log_record = LogRecord(
            observed_timestamp=0,
            body="a log line",
            attributes=original_attributes,
            exception=exc,
        )

        logger.emit(log_record)

        self.assertNotIn(exception_attributes.EXCEPTION_TYPE, log_record.attributes)
        log_record_processor_mock.on_emit.assert_called_once()
        log_data = log_record_processor_mock.on_emit.call_args.args[0]
        attributes = dict(log_data.log_record.attributes)
        self.assertEqual(attributes["custom"], "value")
        self.assertEqual(attributes[exception_attributes.EXCEPTION_TYPE], "ValueError")

    def test_emit_readwrite_logrecord_uses_exception(self):
        logger, log_record_processor_mock = self._get_logger()
        exc = RuntimeError("kaput")
        log_record = LogRecord(
            observed_timestamp=0,
            body="a log line",
            exception=exc,
        )
        readwrite = ReadWriteLogRecord(
            log_record=log_record,
            resource=Resource.create({}),
            instrumentation_scope=logger._instrumentation_scope,
        )

        logger.emit(readwrite)
        log_record_processor_mock.on_emit.assert_called_once()
        log_data = log_record_processor_mock.on_emit.call_args.args[0]
        attributes = dict(log_data.log_record.attributes)
        self.assertEqual(attributes[exception_attributes.EXCEPTION_TYPE], "RuntimeError")

    def test_enabled_with_no_processors_returns_false(self):
        provider = LoggerProvider()
        logger = provider.get_logger("test")
        self.assertFalse(logger.enabled())

    def test_enabled_with_processor_returns_true(self):
        provider = LoggerProvider()
        processor = Mock()
        processor.enabled.return_value = True
        provider.add_log_record_processor(processor)
        logger = provider.get_logger("test")
        self.assertTrue(logger.enabled())
        processor.enabled.assert_called_once()

    def test_enabled_disabled_logger_returns_false(self):
        provider = LoggerProvider(_logger_configurator=_disable_logger_configurator)
        provider.add_log_record_processor(Mock())
        logger = provider.get_logger("test")
        self.assertFalse(logger.enabled())

    def test_enabled_below_minimum_severity_returns_false(self):
        logger, processor = self._get_logger()
        logger._set_logger_config(_LoggerConfig(minimum_severity=SeverityNumber.WARN))

        self.assertFalse(logger.enabled(severity_number=SeverityNumber.INFO4))
        processor.enabled.assert_not_called()

    def test_enabled_at_or_above_minimum_severity_returns_true(self):
        logger, processor = self._get_logger()
        logger._set_logger_config(_LoggerConfig(minimum_severity=SeverityNumber.WARN))
        processor.enabled.return_value = True

        self.assertTrue(logger.enabled(severity_number=SeverityNumber.WARN))
        self.assertTrue(logger.enabled(severity_number=SeverityNumber.ERROR))

    def test_enabled_unspecified_severity_bypasses_minimum_severity(self):
        logger, processor = self._get_logger()
        logger._set_logger_config(_LoggerConfig(minimum_severity=SeverityNumber.WARN))
        processor.enabled.return_value = True

        self.assertTrue(logger.enabled())
        self.assertTrue(logger.enabled(severity_number=SeverityNumber.UNSPECIFIED))

    def test_enabled_trace_based_unsampled_trace_returns_false(self):
        logger, processor = self._get_logger()
        logger._set_logger_config(_LoggerConfig(trace_based=True))
        context = set_span_in_context(
            NonRecordingSpan(
                SpanContext(
                    trace_id=1,
                    span_id=1,
                    is_remote=False,
                    trace_flags=TraceFlags.get_default(),
                )
            )
        )

        self.assertFalse(logger.enabled(context=context))
        processor.enabled.assert_not_called()

    def test_enabled_trace_based_sampled_trace_returns_true(self):
        logger, processor = self._get_logger()
        logger._set_logger_config(_LoggerConfig(trace_based=True))
        processor.enabled.return_value = True
        context = set_span_in_context(
            NonRecordingSpan(
                SpanContext(
                    trace_id=1,
                    span_id=1,
                    is_remote=False,
                    trace_flags=TraceFlags(TraceFlags.SAMPLED),
                )
            )
        )

        self.assertTrue(logger.enabled(context=context))

    def test_enabled_trace_based_without_trace_returns_true(self):
        logger, processor = self._get_logger()
        logger._set_logger_config(_LoggerConfig(trace_based=True))
        processor.enabled.return_value = True

        self.assertTrue(logger.enabled(context=get_current()))

    def test_enabled_passes_args_to_processor(self):  # pylint: disable=no-self-use
        provider = LoggerProvider()
        processor_mock = Mock()
        processor_mock.enabled.return_value = True
        provider.add_log_record_processor(processor_mock)
        logger = provider.get_logger("test")

        logger.enabled(severity_number=SeverityNumber.INFO, event_name="my.event")

        processor_mock.enabled.assert_called_once_with(
            context=None,
            instrumentation_scope=logger._instrumentation_scope,
            severity_number=SeverityNumber.INFO,
            event_name="my.event",
        )

    def test_enabled_all_processors_disabled_returns_false(self):
        provider = LoggerProvider()
        p1 = Mock()
        p1.enabled.return_value = False
        p2 = Mock()
        p2.enabled.return_value = False
        provider.add_log_record_processor(p1)
        provider.add_log_record_processor(p2)
        logger = provider.get_logger("test")
        self.assertFalse(logger.enabled())

    def test_enabled_one_processor_enabled_returns_true(self):
        provider = LoggerProvider()
        p1 = Mock()
        p1.enabled.return_value = False
        p2 = Mock()
        p2.enabled.return_value = True
        provider.add_log_record_processor(p1)
        provider.add_log_record_processor(p2)
        logger = provider.get_logger("test")
        self.assertTrue(logger.enabled())

    def test_emit_minimum_severity_filtering(self):
        cases = (
            (None, True),
            (SeverityNumber.UNSPECIFIED, True),
            (SeverityNumber.INFO4, False),
            (SeverityNumber.WARN, True),
            (SeverityNumber.ERROR, True),
        )
        for minimum_severity in (SeverityNumber.UNSPECIFIED, SeverityNumber.WARN):
            for severity_number, expected in cases:
                for input_kind in ("kwargs", "log_record", "read_write_log_record"):
                    with self.subTest(
                        minimum_severity=minimum_severity,
                        severity_number=severity_number,
                        input_kind=input_kind,
                    ):
                        logger, processor = self._get_logger()
                        logger._set_logger_config(_LoggerConfig(minimum_severity=minimum_severity))
                        if input_kind == "kwargs":
                            logger.emit(body="a log line", severity_number=severity_number)
                        else:
                            record = LogRecord(body="a log line", severity_number=severity_number)
                            logger.emit(ReadWriteLogRecord(record) if input_kind == "read_write_log_record" else record)

                        if expected or minimum_severity == SeverityNumber.UNSPECIFIED:
                            processor.on_emit.assert_called_once()
                        else:
                            processor.enabled.assert_not_called()
                            processor.on_emit.assert_not_called()

    def test_emit_minimum_severity_and_trace_based_filtering(self):
        cases = (
            (SeverityNumber.INFO4, TraceFlags(TraceFlags.SAMPLED), False),
            (SeverityNumber.WARN, TraceFlags.get_default(), False),
            (SeverityNumber.WARN, TraceFlags(TraceFlags.SAMPLED), True),
            (SeverityNumber.UNSPECIFIED, TraceFlags.get_default(), False),
            (SeverityNumber.UNSPECIFIED, TraceFlags(TraceFlags.SAMPLED), True),
        )
        for severity_number, trace_flags, expected in cases:
            with self.subTest(severity_number=severity_number, trace_flags=trace_flags):
                logger, processor = self._get_logger()
                logger._set_logger_config(_LoggerConfig(minimum_severity=SeverityNumber.WARN, trace_based=True))
                context = set_span_in_context(
                    NonRecordingSpan(SpanContext(1, 1, is_remote=False, trace_flags=trace_flags))
                )

                logger.emit(LogRecord(body="a log line", severity_number=severity_number, context=context))

                if expected:
                    processor.on_emit.assert_called_once()
                else:
                    processor.on_emit.assert_not_called()

    def test_emit_trace_based_filtering(self):
        cases = (
            ("unsampled", 1, 1, TraceFlags.get_default(), False),
            ("sampled", 1, 1, TraceFlags(TraceFlags.SAMPLED), True),
            ("without_span", 1, 0, TraceFlags.get_default(), True),
            ("span_without_valid_trace", 0, 1, TraceFlags.get_default(), True),
            ("other_flags_unsampled", 1, 1, TraceFlags(2), False),
            ("other_flags_sampled", 1, 1, TraceFlags(3), True),
            ("negative_span_id", 1, -1, TraceFlags.get_default(), True),
            ("oversized_span_id", 1, 2**64, TraceFlags.get_default(), True),
            ("maximum_span_id", 1, 2**64 - 1, TraceFlags.get_default(), False),
        )
        for trace_based in (False, True):
            for name, trace_id, span_id, trace_flags, expected in cases:
                context = set_span_in_context(
                    NonRecordingSpan(SpanContext(trace_id, span_id, is_remote=False, trace_flags=trace_flags))
                )
                for input_kind in ("kwargs", "log_record", "read_write_log_record"):
                    with self.subTest(trace_based=trace_based, context=name, input_kind=input_kind):
                        logger, processor = self._get_logger()
                        processor.enabled.return_value = True
                        logger._set_logger_config(_LoggerConfig(trace_based=trace_based))
                        if input_kind == "kwargs":
                            logger.emit(body="a log line", context=context)
                        else:
                            record = LogRecord(body="a log line", context=context)
                            if input_kind == "read_write_log_record":
                                logger.emit(ReadWriteLogRecord(record))
                            else:
                                logger.emit(record)

                        self.assertEqual(logger.enabled(context=context), expected or not trace_based)
                        if expected or not trace_based:
                            processor.on_emit.assert_called_once()
                        else:
                            processor.enabled.assert_not_called()
                            processor.on_emit.assert_not_called()

    def test_emit_trace_based_uses_current_context(self):
        logger, processor = self._get_logger()
        logger._set_logger_config(_LoggerConfig(trace_based=True))
        token = attach(
            set_span_in_context(
                NonRecordingSpan(SpanContext(1, 1, is_remote=False, trace_flags=TraceFlags.get_default()))
            )
        )
        try:
            logger.emit(body="a log line")
        finally:
            detach(token)

        processor.on_emit.assert_not_called()

    def test_emit_trace_based_preserves_explicit_empty_context(self):
        logger, processor = self._get_logger()
        logger._set_logger_config(_LoggerConfig(trace_based=True))
        context = Context()
        token = attach(
            set_span_in_context(
                NonRecordingSpan(SpanContext(1, 1, is_remote=False, trace_flags=TraceFlags.get_default()))
            )
        )
        try:
            logger.emit(body="a log line", context=context)
        finally:
            detach(token)

        processor.on_emit.assert_called_once()
        self.assertIs(processor.on_emit.call_args.args[0].log_record.context, context)

    def test_emit_skipped_when_all_processors_disabled(self):  # pylint: disable=no-self-use
        provider = LoggerProvider()
        p1 = Mock()
        p1.enabled.return_value = False
        p2 = Mock()
        p2.enabled.return_value = False
        provider.add_log_record_processor(p1)
        provider.add_log_record_processor(p2)
        logger = provider.get_logger("test")

        logger.emit(body="a log line")
        logger.emit(LogRecord(body="a log line"))

        p1.on_emit.assert_not_called()
        p2.on_emit.assert_not_called()

    def test_emit_forwarded_when_one_processor_enabled(self):  # pylint: disable=no-self-use
        provider = LoggerProvider()
        p1 = Mock()
        p1.enabled.return_value = False
        p2 = Mock()
        p2.enabled.return_value = True
        provider.add_log_record_processor(p1)
        provider.add_log_record_processor(p2)
        logger = provider.get_logger("test")

        logger.emit(body="a log line")

        p1.on_emit.assert_called_once()
        p2.on_emit.assert_called_once()

    def test_emit_passes_args_to_processor_enabled(self):
        provider = LoggerProvider()
        processor_mock = Mock()
        processor_mock.enabled.return_value = False
        provider.add_log_record_processor(processor_mock)
        logger = provider.get_logger("test")
        context = get_current()
        log_record = LogRecord(
            context=context,
            severity_number=SeverityNumber.WARN,
            event_name="my.event",
        )

        other_scope = InstrumentationScope("other")

        cases = {
            "kwargs": (
                lambda: logger.emit(
                    context=context,
                    severity_number=SeverityNumber.WARN,
                    event_name="my.event",
                ),
                logger._instrumentation_scope,
            ),
            "log_record": (lambda: logger.emit(log_record), logger._instrumentation_scope),
            "read_write_log_record": (
                lambda: logger.emit(
                    ReadWriteLogRecord(
                        log_record=log_record,
                        instrumentation_scope=logger._instrumentation_scope,
                    )
                ),
                logger._instrumentation_scope,
            ),
            "read_write_log_record_other_scope": (
                lambda: logger.emit(ReadWriteLogRecord(log_record=log_record, instrumentation_scope=other_scope)),
                other_scope,
            ),
        }
        for name, (emit, expected_scope) in cases.items():
            with self.subTest(name):
                processor_mock.reset_mock()
                emit()
                processor_mock.enabled.assert_called_once_with(
                    context=context,
                    instrumentation_scope=expected_scope,
                    severity_number=SeverityNumber.WARN,
                    event_name="my.event",
                )

    def test_emit_kwargs_passes_current_context_to_processor_enabled(self):  # pylint: disable=no-self-use
        provider = LoggerProvider()
        processor_mock = Mock()
        processor_mock.enabled.return_value = False
        provider.add_log_record_processor(processor_mock)
        logger = provider.get_logger("test")

        token = attach(set_value("key", "value"))
        try:
            logger.emit(body="a log line")
            expected_context = get_current()
        finally:
            detach(token)

        processor_mock.enabled.assert_called_once_with(
            context=expected_context,
            instrumentation_scope=logger._instrumentation_scope,
            severity_number=None,
            event_name=None,
        )
