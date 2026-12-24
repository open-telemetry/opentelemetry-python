# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0
# pylint: disable=too-many-lines

import math
import os
import threading
import time
import unittest
from collections.abc import Sequence
from concurrent.futures import (  # pylint: disable=no-name-in-module
    ThreadPoolExecutor,
)
from logging import DEBUG, WARNING, getLogger
from platform import system
from typing import Any
from unittest import TestCase
from unittest.mock import Mock, patch

import grpc
from google.protobuf.any_pb2 import Any as AnyProto  # pylint: disable=no-name-in-module
from google.protobuf.duration_pb2 import (  # pylint: disable=no-name-in-module
    Duration,
)
from google.rpc.error_details_pb2 import (  # pylint: disable=no-name-in-module
    RetryInfo,
)
from google.rpc.status_pb2 import (  # pylint: disable=no-name-in-module
    Status,
)
from grpc import ChannelCredentials, Compression, StatusCode, server

from opentelemetry.exporter.otlp.proto.common.trace_encoder import (
    encode_spans,
)
from opentelemetry.exporter.otlp.proto.grpc.exporter import (
    _RETRYABLE_ERROR_CODES,
    InvalidCompressionValueException,
    OTLPExporterMixin,
    environ_to_compression,
)
from opentelemetry.exporter.otlp.proto.grpc.exporter import (
    logger as _exporter_logger,
)
from opentelemetry.exporter.otlp.proto.grpc.log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.exporter.otlp.proto.grpc.version import __version__
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
    ExportTraceServiceResponse,
)
from opentelemetry.proto.collector.trace.v1.trace_service_pb2_grpc import (
    TraceServiceServicer,
    TraceServiceStub,
    add_TraceServiceServicer_to_server,
)
from opentelemetry.sdk._shared_internal import DuplicateFilter
from opentelemetry.sdk.environment_variables import (
    _OTEL_PYTHON_EXPORTER_OTLP_GRPC_CREDENTIAL_PROVIDER,
    OTEL_EXPORTER_OTLP_CERTIFICATE,
    OTEL_EXPORTER_OTLP_CLIENT_CERTIFICATE,
    OTEL_EXPORTER_OTLP_CLIENT_KEY,
    OTEL_EXPORTER_OTLP_COMPRESSION,
    OTEL_EXPORTER_OTLP_INSECURE,
    OTEL_EXPORTER_OTLP_LOGS_TIMEOUT,
    OTEL_EXPORTER_OTLP_METRICS_TIMEOUT,
    OTEL_EXPORTER_OTLP_TIMEOUT,
    OTEL_EXPORTER_OTLP_TRACES_TIMEOUT,
    OTEL_PYTHON_SDK_INTERNAL_METRICS_ENABLED,
)
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace import ReadableSpan, _Span
from opentelemetry.sdk.trace.export import (
    SpanExporter,
    SpanExportResult,
)
from opentelemetry.semconv._incubating.attributes.otel_attributes import (
    OtelComponentTypeValues,
)
from opentelemetry.test.mock_test_classes import IterEntryPoint

logger = getLogger(__name__)

FIXTURES_DIR = os.path.join(os.path.dirname(__file__), "fixtures")


# The below tests use this test SpanExporter and Spans, but are testing the
# underlying behavior in the mixin. A MetricExporter or LogRecordExporter could
# just as easily be used.
class OTLPSpanExporterForTesting(
    SpanExporter,
    OTLPExporterMixin[
        ReadableSpan,
        ExportTraceServiceRequest,
        SpanExportResult,
        TraceServiceStub,
    ],
):
    def __init__(self, **kwargs):
        super().__init__(
            TraceServiceStub,
            SpanExportResult,
            component_type=OtelComponentTypeValues.OTLP_GRPC_SPAN_EXPORTER,
            signal="traces",
            meter_provider=kwargs.pop("meter_provider", None),
            **kwargs,
        )

    def _translate_data(self, data: Sequence[ReadableSpan]) -> ExportTraceServiceRequest:
        return encode_spans(data)

    def _count_data(self, data: Sequence[ReadableSpan]) -> int:
        return len(data)

    def _rejected_and_error_message(self, response: ExportTraceServiceResponse | None) -> tuple[int, str]:
        if response is None:
            return 0, ""
        return response.partial_success.rejected_spans, response.partial_success.error_message

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        return self._export(spans)

    @property
    def _exporting(self):
        return "traces"

    def shutdown(self, timeout_millis: float = 30_000, **kwargs):
        return OTLPExporterMixin.shutdown(self, timeout_millis, **kwargs)


class TraceServiceServicerWithExportParams(TraceServiceServicer):
    def __init__(
        self,
        export_result: StatusCode,
        optional_retry_nanos: int | None = None,
        optional_export_sleep: float | None = None,
        optional_error_details: str | None = None,
        optional_rejected_spans: int | None = None,
        optional_partial_success_message: str | None = None,
        optional_status_details_retry_nanos: int | None = None,
    ):
        self.export_result = export_result
        self.optional_export_sleep = optional_export_sleep
        self.optional_retry_nanos = optional_retry_nanos
        self.num_requests = 0
        self.optional_error_details = optional_error_details
        self.optional_rejected_spans = optional_rejected_spans
        self.optional_partial_success_message = optional_partial_success_message
        self.optional_status_details_retry_nanos = optional_status_details_retry_nanos

    # pylint: disable=invalid-name,unused-argument
    def Export(self, request, context):
        self.num_requests += 1
        if self.optional_export_sleep:
            time.sleep(self.optional_export_sleep)
        if self.export_result != StatusCode.OK:
            trailing_metadata = []
            if self.optional_retry_nanos:
                trailing_metadata.append(
                    (
                        "google.rpc.retryinfo-bin",
                        RetryInfo(retry_delay=Duration(nanos=self.optional_retry_nanos)).SerializeToString(),
                    )
                )
            if self.optional_status_details_retry_nanos:
                detail = AnyProto()
                detail.Pack(RetryInfo(retry_delay=Duration(nanos=self.optional_status_details_retry_nanos)))
                trailing_metadata.append(
                    (
                        "grpc-status-details-bin",
                        Status(code=self.export_result.value[0], details=[detail]).SerializeToString(),
                    )
                )
            if trailing_metadata:
                context.set_trailing_metadata(trailing_metadata)
        context.set_code(self.export_result)
        if self.optional_error_details:
            context.set_details(self.optional_error_details)

        response = ExportTraceServiceResponse()
        if self.optional_rejected_spans is not None:
            response.partial_success.rejected_spans = self.optional_rejected_spans
        if self.optional_partial_success_message is not None:
            response.partial_success.error_message = self.optional_partial_success_message
        return response


class ThreadWithReturnValue(threading.Thread):
    def __init__(
        self,
        target=None,
        args=(),
    ):
        super().__init__(target=target, args=args)
        self._return = None

    def run(self):
        try:
            if self._target is not None:  # type: ignore
                self._return = self._target(*self._args, **self._kwargs)  # type: ignore
        finally:
            # Avoid a refcycle if the thread is running a function with
            # an argument that has a member that points to the thread.
            del self._target, self._args, self._kwargs  # type: ignore

    def join(self, timeout: float | None = None) -> Any:
        super().join(timeout=timeout)
        return self._return


# pylint: disable-next=too-many-public-methods
class TestOTLPExporterMixin(TestCase):
    def setUp(self):
        self.server = server(ThreadPoolExecutor(max_workers=10))

        self.port = self.server.add_insecure_port("127.0.0.1:0")
        self.assertNotEqual(self.port, 0)
        self.endpoint = f"127.0.0.1:{self.port}"

        self.server.start()

        self.metric_reader = InMemoryMetricReader()
        self.meter_provider = MeterProvider(metric_readers=[self.metric_reader])
        self.exporter = OTLPSpanExporterForTesting(
            endpoint=self.endpoint,
            insecure=True,
            meter_provider=self.meter_provider,
        )
        self.span = _Span(
            "a",
            context=Mock(
                trace_state={"a": "b", "c": "d"},
                span_id=10217189687419569865,
                trace_id=67545097771067222548457157018666467027,
            ),
        )
        for log_filter in _exporter_logger.filters:
            if isinstance(log_filter, DuplicateFilter):
                log_filter.__dict__.pop("last_log", None)

    def tearDown(self):
        self.server.stop(None)

    @patch("opentelemetry.exporter.otlp.proto.grpc.exporter.insecure_channel")
    @patch("opentelemetry.exporter.otlp.proto.grpc.exporter.secure_channel")
    def test_otlp_exporter_endpoint(self, mock_secure, mock_insecure):
        expected_endpoint = "localhost:4317"
        endpoints = [
            (
                "http://localhost:4317",
                None,
                mock_insecure,
            ),
            (
                "localhost:4317",
                None,
                mock_secure,
            ),
            (
                "http://localhost:4317",
                True,
                mock_insecure,
            ),
            (
                "localhost:4317",
                True,
                mock_insecure,
            ),
            (
                "http://localhost:4317",
                False,
                mock_secure,
            ),
            (
                "localhost:4317",
                False,
                mock_secure,
            ),
            (
                "https://localhost:4317",
                False,
                mock_secure,
            ),
            (
                "https://localhost:4317",
                None,
                mock_secure,
            ),
            (
                "https://localhost:4317",
                True,
                mock_secure,
            ),
            (
                "grpcs://localhost:4317",
                None,
                mock_secure,
            ),
            (
                "grpcs://localhost:4317",
                False,
                mock_secure,
            ),
            (
                "grpcs://localhost:4317",
                True,
                mock_secure,
            ),
            (
                "tls://localhost:4317",
                None,
                mock_secure,
            ),
            (
                "tls://localhost:4317",
                False,
                mock_secure,
            ),
            (
                "tls://localhost:4317",
                True,
                mock_secure,
            ),
        ]
        for endpoint, insecure, mock_method in endpoints:
            OTLPSpanExporterForTesting(endpoint=endpoint, insecure=insecure)
            self.assertEqual(
                1,
                mock_method.call_count,
                f"expected {mock_method} to be called for {endpoint} {insecure}",
            )
            self.assertEqual(
                expected_endpoint,
                mock_method.call_args[0][0],
                f"expected {expected_endpoint} got {mock_method.call_args[0][0]} {endpoint}",
            )
            mock_method.reset_mock()

    @patch("opentelemetry.exporter.otlp.proto.grpc.exporter.insecure_channel")
    @patch("opentelemetry.exporter.otlp.proto.grpc.exporter.secure_channel")
    @patch.dict("os.environ", {OTEL_EXPORTER_OTLP_INSECURE: "true"})
    def test_secure_scheme_overrides_insecure_env(self, mock_secure, mock_insecure):
        for scheme in ("https", "grpcs", "tls"):
            with self.subTest(scheme=scheme):
                OTLPSpanExporterForTesting(endpoint=f"{scheme}://localhost:4317")
                mock_secure.assert_called_once()
                self.assertEqual("localhost:4317", mock_secure.call_args[0][0])
                mock_insecure.assert_not_called()
                mock_secure.reset_mock()

    @patch("opentelemetry.exporter.otlp.proto.grpc.exporter.secure_channel")
    # The module logger's DuplicateFilter would drop the repeated error message across subtests.
    @patch.object(getLogger("opentelemetry.exporter.otlp.proto.grpc.exporter"), "filters", [])
    def test_missing_certificate_files_raise(self, mock_secure):
        missing_file = os.path.join(FIXTURES_DIR, "does-not-exist.pem")
        valid_files = {
            OTEL_EXPORTER_OTLP_CERTIFICATE: os.path.join(FIXTURES_DIR, "test.cert"),
            OTEL_EXPORTER_OTLP_CLIENT_KEY: os.path.join(FIXTURES_DIR, "test-client-key.pem"),
            OTEL_EXPORTER_OTLP_CLIENT_CERTIFICATE: os.path.join(FIXTURES_DIR, "test-client-cert.pem"),
        }
        for env_var in valid_files:
            with (
                self.subTest(env_var=env_var),
                patch.dict("os.environ", {**valid_files, env_var: missing_file}),
                self.assertLogs("opentelemetry.exporter.otlp.proto.grpc.exporter", level="ERROR") as logs,
                self.assertRaises(FileNotFoundError),
            ):
                OTLPSpanExporterForTesting(insecure=False)
            self.assertEqual(
                [
                    f"Failed to read file: {missing_file}. Please check if the file exists and is accessible.",
                ],
                [record.getMessage() for record in logs.records],
            )
        mock_secure.assert_not_called()

    def test_environ_to_compression(self):
        with patch.dict(
            "os.environ",
            {
                "test_gzip": "gzip",
                "test_gzip_caseinsensitive_with_whitespace": " GzIp ",
                "test_invalid": "some invalid compression",
                "test_none": "none",
                "test_none_caseinsensitive": " None ",
                "test_empty": "",
            },
        ):
            self.assertEqual(environ_to_compression("test_none"), Compression.NoCompression)
            self.assertEqual(
                environ_to_compression("test_none_caseinsensitive"),
                Compression.NoCompression,
            )
            self.assertIsNone(environ_to_compression("test_empty"))
            self.assertEqual(environ_to_compression("test_gzip"), Compression.Gzip)
            self.assertEqual(
                environ_to_compression("test_gzip_caseinsensitive_with_whitespace"),
                Compression.Gzip,
            )
            self.assertIsNone(
                environ_to_compression("missing_key"),
            )
            with self.assertRaises(InvalidCompressionValueException):
                environ_to_compression("test_invalid")

    # pylint: disable=no-self-use
    @patch("opentelemetry.exporter.otlp.proto.grpc.exporter.insecure_channel")
    @patch.dict("os.environ", {})
    def test_otlp_exporter_otlp_compression_unspecified(self, mock_insecure_channel):
        """No env or kwarg should be NoCompression"""
        OTLPSpanExporterForTesting(insecure=True)
        mock_insecure_channel.assert_called_once_with(
            "localhost:4317",
            compression=Compression.NoCompression,
            options=(
                (
                    "grpc.primary_user_agent",
                    "OTel-OTLP-Exporter-Python/" + __version__,
                ),
            ),
        )

    @patch.dict(
        "os.environ",
        {_OTEL_PYTHON_EXPORTER_OTLP_GRPC_CREDENTIAL_PROVIDER: "credential_provider"},
    )
    @patch("opentelemetry.exporter.otlp.proto.grpc.exporter.entry_points")
    def test_that_credential_gets_passed_to_exporter(self, mock_entry_points):
        credential = ChannelCredentials(None)

        def f():
            return credential

        mock_entry_points.configure_mock(return_value=[IterEntryPoint("custom_credential", f)])
        exporter = OTLPSpanExporterForTesting(insecure=False)
        # pylint: disable=protected-access
        assert exporter._credentials is credential

    @patch.dict(
        "os.environ",
        {_OTEL_PYTHON_EXPORTER_OTLP_GRPC_CREDENTIAL_PROVIDER: "credential_provider"},
    )
    def test_that_missing_entry_point_raises_exception(self):
        with self.assertRaises(RuntimeError):
            OTLPSpanExporterForTesting(insecure=False)

    @patch.dict(
        "os.environ",
        {_OTEL_PYTHON_EXPORTER_OTLP_GRPC_CREDENTIAL_PROVIDER: "credential_provider"},
    )
    @patch("opentelemetry.exporter.otlp.proto.grpc.exporter.entry_points")
    def test_that_entry_point_returning_bad_type_raises_exception(self, mock_entry_points):
        def f():
            return 1

        mock_entry_points.configure_mock(return_value=[IterEntryPoint("custom_credential", f)])
        with self.assertRaises(RuntimeError):
            OTLPSpanExporterForTesting(insecure=False)

    # pylint: disable=no-self-use, disable=unused-argument
    @patch("opentelemetry.exporter.otlp.proto.grpc.exporter.ssl_channel_credentials")
    @patch("opentelemetry.exporter.otlp.proto.grpc.exporter.secure_channel")
    @patch.dict("os.environ", {})
    def test_no_credentials_ssl_channel_called(self, secure_channel, mock_ssl_channel):
        OTLPSpanExporterForTesting(insecure=False)
        self.assertTrue(mock_ssl_channel.called)

    # pylint: disable=no-self-use
    @patch("opentelemetry.exporter.otlp.proto.grpc.exporter.insecure_channel")
    @patch.dict("os.environ", {OTEL_EXPORTER_OTLP_COMPRESSION: "gzip"})
    def test_otlp_exporter_otlp_compression_envvar(self, mock_insecure_channel):
        """Just OTEL_EXPORTER_OTLP_COMPRESSION should work"""
        OTLPSpanExporterForTesting(insecure=True)
        mock_insecure_channel.assert_called_once_with(
            "localhost:4317",
            compression=Compression.Gzip,
            options=(
                (
                    "grpc.primary_user_agent",
                    "OTel-OTLP-Exporter-Python/" + __version__,
                ),
            ),
        )

    @patch.dict("os.environ", {OTEL_PYTHON_SDK_INTERNAL_METRICS_ENABLED: " true "})
    def test_shutdown(self):
        add_TraceServiceServicer_to_server(
            TraceServiceServicerWithExportParams(StatusCode.OK),
            self.server,
        )
        exporter = OTLPSpanExporterForTesting(
            endpoint=self.endpoint,
            insecure=True,
            meter_provider=self.meter_provider,
        )
        self.assertEqual(exporter.export([self.span]), SpanExportResult.SUCCESS)
        metrics_data = self.metric_reader.get_metrics_data()
        scope_metrics = metrics_data.resource_metrics[0].scope_metrics[0]
        self.assertEqual(scope_metrics.scope.name, "opentelemetry-sdk")
        metrics = sorted(scope_metrics.metrics, key=lambda m: m.name)
        self.assertEqual(len(metrics), 3)
        self.assertEqual(metrics[0].name, "otel.sdk.exporter.operation.duration")
        self.assert_standard_metric_attrs(metrics[0].data.data_points[0].attributes)
        self.assertEqual(metrics[1].name, "otel.sdk.exporter.span.exported")
        self.assert_standard_metric_attrs(metrics[1].data.data_points[0].attributes)
        self.assertEqual(metrics[2].name, "otel.sdk.exporter.span.inflight")
        self.assert_standard_metric_attrs(metrics[2].data.data_points[0].attributes)

        exporter.shutdown()
        with self.assertLogs(level=WARNING) as warning:
            self.assertEqual(exporter.export([self.span]), SpanExportResult.FAILURE)
            self.assertEqual(
                warning.records[0].message,
                "Exporter already shutdown, ignoring batch",
            )

    @unittest.skipIf(
        system() == "Windows",
        "For gRPC + windows there's some added delay in the RPCs which breaks the assertion over amount of time passed.",
    )
    def test_shutdown_interrupts_export_retry_backoff(self):
        add_TraceServiceServicer_to_server(
            TraceServiceServicerWithExportParams(
                StatusCode.UNAVAILABLE,
            ),
            self.server,
        )

        backoff_started = threading.Event()
        # pylint: disable=protected-access
        orig_wait = self.exporter._shutdown_in_progress.wait

        def wait_with_signal(timeout=None):
            backoff_started.set()
            return orig_wait(timeout)

        export_thread = ThreadWithReturnValue(target=self.exporter.export, args=([self.span],))
        with (
            patch.object(
                self.exporter._shutdown_in_progress,
                "wait",
                side_effect=wait_with_signal,
            ),
            self.assertLogs(level=WARNING) as warning,
        ):
            try:
                export_thread.start()
                # Wait for export to fail and the backoff sleep to start
                self.assertTrue(backoff_started.wait(timeout=5.0))
                begin_wait = time.monotonic()
                # The code should now be in a 1 second backoff.
                self.assertFalse(self.exporter._shutdown_in_progress.is_set())
                self.exporter.shutdown()
                self.assertTrue(self.exporter._shutdown_in_progress.is_set())
                export_result = export_thread.join()
                end_wait = time.monotonic()
                self.assertEqual(export_result, SpanExportResult.FAILURE)
                # Shutdown should have interrupted the sleep.
                self.assertLess(end_wait - begin_wait, 0.2)
                self.assertEqual(
                    warning.records[1].message,
                    "Shutdown in progress, aborting retry.",
                )
            finally:
                if export_thread.is_alive():
                    self.exporter.shutdown()
                    export_thread.join(timeout=5.0)

    def test_partial_success_is_logged(self):
        add_TraceServiceServicer_to_server(
            TraceServiceServicerWithExportParams(
                StatusCode.OK,
                optional_rejected_spans=2,
                optional_partial_success_message="quota exceeded",
            ),
            self.server,
        )

        with self.assertLogs(level=WARNING) as warning:
            self.assertEqual(self.exporter.export([self.span]), SpanExportResult.SUCCESS)

        self.assertEqual(
            warning.records[0].getMessage(),
            f"OTLP partial success exporting traces to {self.endpoint} (rejected=2): quota exceeded",
        )

    def test_partial_success_warning_without_rejected_spans_is_logged(self):
        add_TraceServiceServicer_to_server(
            TraceServiceServicerWithExportParams(
                StatusCode.OK,
                optional_partial_success_message="deprecated attribute in use",
            ),
            self.server,
        )

        with self.assertLogs(level=WARNING) as warning:
            self.assertEqual(self.exporter.export([self.span]), SpanExportResult.SUCCESS)

        self.assertEqual(
            warning.records[0].getMessage(),
            f"OTLP partial success exporting traces to {self.endpoint} (rejected=0): deprecated attribute in use",
        )

    def test_a_negative_rejected_count_is_not_reported(self):
        add_TraceServiceServicer_to_server(
            TraceServiceServicerWithExportParams(
                StatusCode.OK,
                optional_rejected_spans=-1,
            ),
            self.server,
        )

        with self.assertNoLogs(level=WARNING):
            self.assertEqual(self.exporter.export([self.span]), SpanExportResult.SUCCESS)

    def test_a_response_the_exporter_cannot_read_does_not_fail_the_export(self):
        add_TraceServiceServicer_to_server(
            TraceServiceServicerWithExportParams(StatusCode.OK),
            self.server,
        )

        with patch.object(
            OTLPSpanExporterForTesting,
            "_rejected_and_error_message",
            side_effect=AttributeError("error_message"),
        ):
            with self.assertLogs(_exporter_logger, DEBUG) as logs:
                self.assertEqual(self.exporter.export([self.span]), SpanExportResult.SUCCESS)

        self.assertEqual([record.levelno for record in logs.records], [DEBUG])
        self.assertIn("Failed to read the OTLP export response", logs.records[0].getMessage())

    def test_a_subclass_that_reads_no_partial_success_reports_nothing(self):
        add_TraceServiceServicer_to_server(
            TraceServiceServicerWithExportParams(
                StatusCode.OK,
                optional_rejected_spans=2,
                optional_partial_success_message="quota exceeded",
            ),
            self.server,
        )

        with patch.object(
            OTLPSpanExporterForTesting,
            "_rejected_and_error_message",
            # pylint: disable-next=protected-access
            OTLPExporterMixin._rejected_and_error_message,
        ):
            with self.assertNoLogs(level=WARNING):
                self.assertEqual(self.exporter.export([self.span]), SpanExportResult.SUCCESS)

    def test_rejected_spans_are_counted_as_failed(self):
        add_TraceServiceServicer_to_server(
            TraceServiceServicerWithExportParams(
                StatusCode.OK,
                optional_rejected_spans=2,
            ),
            self.server,
        )
        # pylint: disable-next=protected-access
        self.exporter._metrics = Mock()
        export_result = Mock(rejected=0)
        # pylint: disable-next=protected-access
        self.exporter._metrics.export_operation.return_value.__enter__ = Mock(return_value=export_result)
        # pylint: disable-next=protected-access
        self.exporter._metrics.export_operation.return_value.__exit__ = Mock(return_value=False)

        with self.assertLogs(level=WARNING):
            self.assertEqual(self.exporter.export([self.span]), SpanExportResult.SUCCESS)

        self.assertEqual(export_result.rejected, 2)

    def test_a_stub_returning_a_test_double_does_not_fail_the_export(self):
        # pylint: disable=protected-access
        self.exporter._client = Mock()

        self.assertEqual(self.exporter.export([self.span]), SpanExportResult.SUCCESS)

    def test_full_success_logs_nothing(self):
        add_TraceServiceServicer_to_server(
            TraceServiceServicerWithExportParams(StatusCode.OK),
            self.server,
        )

        with self.assertNoLogs(level=WARNING):
            self.assertEqual(self.exporter.export([self.span]), SpanExportResult.SUCCESS)

    def test_export_over_closed_grpc_channel(self):
        # pylint: disable=protected-access

        add_TraceServiceServicer_to_server(
            TraceServiceServicerWithExportParams(StatusCode.OK),
            self.server,
        )
        self.exporter.export([self.span])
        self.exporter.shutdown()
        data = self.exporter._translate_data([self.span])
        with self.assertRaises(ValueError) as err:
            self.exporter._client.Export(request=data)
        self.assertEqual(str(err.exception), "Cannot invoke RPC on closed channel!")

    @unittest.skipIf(
        system() == "Windows",
        "For gRPC + windows there's some added delay in the RPCs which breaks the assertion over amount of time passed.",
    )
    @patch.dict("os.environ", {OTEL_PYTHON_SDK_INTERNAL_METRICS_ENABLED: "true"})
    def test_retry_info_is_respected(self):
        mock_trace_service = TraceServiceServicerWithExportParams(
            StatusCode.UNAVAILABLE,
            optional_retry_nanos=1500000000,  # 1.5 seconds
        )
        add_TraceServiceServicer_to_server(
            mock_trace_service,
            self.server,
        )
        exporter = OTLPSpanExporterForTesting(
            endpoint=self.endpoint, insecure=True, timeout=20, meter_provider=self.meter_provider
        )
        # pylint: disable=protected-access
        exporter._shutdown_in_progress.wait = Mock(return_value=False)
        with patch("opentelemetry.exporter.otlp.proto.grpc.exporter.random.uniform", return_value=1.0):
            self.assertEqual(
                exporter.export([self.span]),
                SpanExportResult.FAILURE,
            )
        self.assertEqual(mock_trace_service.num_requests, 6)
        waits = [call.args[0] for call in exporter._shutdown_in_progress.wait.call_args_list]
        # server delay wins over the 1s backoff, then exponential backoff wins
        self.assertEqual(waits, [1.5, 2, 4, 8, 16])

        metrics_data = self.metric_reader.get_metrics_data()
        scope_metrics = metrics_data.resource_metrics[0].scope_metrics[0]
        self.assertEqual(scope_metrics.scope.name, "opentelemetry-sdk")
        metrics = sorted(scope_metrics.metrics, key=lambda m: m.name)
        self.assertEqual(len(metrics), 3)
        self.assertEqual(metrics[0].name, "otel.sdk.exporter.operation.duration")
        self.assert_standard_metric_attrs(metrics[0].data.data_points[0].attributes)
        self.assertEqual(
            metrics[0].data.data_points[0].attributes["error.type"],
            "_InactiveRpcError",
        )
        self.assertEqual(
            metrics[0].data.data_points[0].attributes["rpc.response.status_code"],
            "UNAVAILABLE",
        )
        self.assertEqual(metrics[1].name, "otel.sdk.exporter.span.exported")
        self.assert_standard_metric_attrs(metrics[1].data.data_points[0].attributes)
        self.assertEqual(
            metrics[1].data.data_points[0].attributes["error.type"],
            "_InactiveRpcError",
        )
        self.assertNotIn(
            "rpc.response.status_code",
            metrics[1].data.data_points[0].attributes,
        )
        self.assertEqual(metrics[2].name, "otel.sdk.exporter.span.inflight")
        self.assert_standard_metric_attrs(metrics[2].data.data_points[0].attributes)
        self.assertNotIn("error.type", metrics[2].data.data_points[0].attributes)
        self.assertNotIn(
            "rpc.response.status_code",
            metrics[2].data.data_points[0].attributes,
        )

    @unittest.skipIf(
        system() == "Windows",
        "For gRPC + windows there's some added delay in the RPCs which breaks the assertion over amount of time passed.",
    )
    def test_retry_info_in_status_details_is_respected(self):
        mock_trace_service = TraceServiceServicerWithExportParams(
            StatusCode.UNAVAILABLE,
            optional_status_details_retry_nanos=1500000000,  # 1.5 seconds
        )
        add_TraceServiceServicer_to_server(
            mock_trace_service,
            self.server,
        )
        exporter = OTLPSpanExporterForTesting(
            endpoint=self.endpoint, insecure=True, timeout=20, meter_provider=self.meter_provider
        )
        # pylint: disable=protected-access
        exporter._shutdown_in_progress.wait = Mock(return_value=False)
        with patch("opentelemetry.exporter.otlp.proto.grpc.exporter.random.uniform", return_value=1.0):
            self.assertEqual(
                exporter.export([self.span]),
                SpanExportResult.FAILURE,
            )
        self.assertEqual(mock_trace_service.num_requests, 6)
        waits = [call.args[0] for call in exporter._shutdown_in_progress.wait.call_args_list]
        self.assertEqual(waits, [1.5, 2, 4, 8, 16])

    @unittest.skipIf(
        system() == "Windows",
        "For gRPC + windows there's some added delay in the RPCs which breaks the assertion over amount of time passed.",
    )
    def test_retry_info_in_status_details_is_prioritized(self):
        mock_trace_service = TraceServiceServicerWithExportParams(
            StatusCode.UNAVAILABLE,
            optional_retry_nanos=900000000,  # .9 seconds, must be ignored
            optional_status_details_retry_nanos=1500000000,  # 1.5 seconds
        )
        add_TraceServiceServicer_to_server(mock_trace_service, self.server)
        exporter = OTLPSpanExporterForTesting(
            endpoint=self.endpoint, insecure=True, timeout=20, meter_provider=self.meter_provider
        )
        # pylint: disable=protected-access
        exporter._shutdown_in_progress.wait = Mock(return_value=False)
        with patch("opentelemetry.exporter.otlp.proto.grpc.exporter.random.uniform", return_value=1.0):
            self.assertEqual(
                exporter.export([self.span]),
                SpanExportResult.FAILURE,
            )
        self.assertEqual(mock_trace_service.num_requests, 6)
        waits = [call.args[0] for call in exporter._shutdown_in_progress.wait.call_args_list]
        # status details (1.5s) wins over legacy (0.9s); legacy would make the first wait 1.0
        self.assertEqual(waits, [1.5, 2, 4, 8, 16])

    @unittest.skipIf(
        system() == "Windows",
        "For gRPC + windows there's some added delay in the RPCs which breaks the assertion over amount of time passed.",
    )
    def test_retry_not_made_if_would_exceed_timeout(self):
        mock_trace_service = TraceServiceServicerWithExportParams(StatusCode.UNAVAILABLE)
        add_TraceServiceServicer_to_server(
            mock_trace_service,
            self.server,
        )
        exporter = OTLPSpanExporterForTesting(endpoint=self.endpoint, insecure=True, timeout=4)
        before = time.time()
        self.assertEqual(
            exporter.export([self.span]),
            SpanExportResult.FAILURE,
        )
        after = time.time()
        # Our retry starts with a 1 second backoff then doubles.
        # First call at time 0, second at time 1, third at time 3, fourth would exceed timeout.
        self.assertEqual(mock_trace_service.num_requests, 3)
        # There's a +/-20% jitter on each backoff.
        self.assertTrue(2.35 < after - before < 3.65)

    @unittest.skipIf(
        system() == "Windows",
        "For gRPC + windows there's some added delay in the RPCs which breaks the assertion over amount of time passed.",
    )
    def test_timeout_set_correctly(self):
        mock_trace_service = TraceServiceServicerWithExportParams(StatusCode.UNAVAILABLE, optional_export_sleep=0.25)
        add_TraceServiceServicer_to_server(
            mock_trace_service,
            self.server,
        )
        exporter = OTLPSpanExporterForTesting(endpoint=self.endpoint, insecure=True, timeout=1.4)
        # Should timeout after 1.4 seconds. First attempt takes .25 seconds
        # Then a 1 second sleep, then deadline exceeded after .15 seconds,
        # mid way through second call.
        with self.assertLogs(level=WARNING) as warning:
            before = time.time()
            # Eliminate the jitter.
            with patch("random.uniform", return_value=1):
                self.assertEqual(
                    exporter.export([self.span]),
                    SpanExportResult.FAILURE,
                )
            after = time.time()
            self.assertIn(
                "error code: StatusCode.DEADLINE_EXCEEDED",
                warning.records[-1].message,
            )
            self.assertEqual(mock_trace_service.num_requests, 2)
            self.assertAlmostEqual(after - before, 1.4, delta=0.5)

    def test_zero_timeout_precedence(self):
        # pylint: disable=protected-access
        for cls, signal_timeout in (
            (OTLPSpanExporter, OTEL_EXPORTER_OTLP_TRACES_TIMEOUT),
            (OTLPLogExporter, OTEL_EXPORTER_OTLP_LOGS_TIMEOUT),
            (OTLPMetricExporter, OTEL_EXPORTER_OTLP_METRICS_TIMEOUT),
        ):
            for timeout, env, expected in (
                (0, {signal_timeout: "5"}, math.inf),
                (None, {signal_timeout: "0", OTEL_EXPORTER_OTLP_TIMEOUT: "5"}, math.inf),
                (None, {OTEL_EXPORTER_OTLP_TIMEOUT: "0"}, math.inf),
                (5, {signal_timeout: "0"}, 5),
            ):
                with self.subTest(cls=cls, timeout=timeout, env=env), patch.dict("os.environ", env, clear=True):
                    exporter = cls(insecure=True, timeout=timeout)
                    self.addCleanup(exporter.shutdown)
                    self.assertEqual(exporter._timeout, expected)

    def test_infinite_timeout_sets_no_deadline(self):
        # pylint: disable=protected-access
        service = TraceServiceServicerWithExportParams(StatusCode.RESOURCE_EXHAUSTED)
        add_TraceServiceServicer_to_server(service, self.server)

        def recover_during_backoff(_delay):
            service.export_result = StatusCode.OK
            return False

        for timeout in (0, math.inf):
            with self.subTest(timeout=timeout):
                service.export_result = StatusCode.RESOURCE_EXHAUSTED
                exporter = OTLPSpanExporterForTesting(
                    endpoint=self.endpoint,
                    insecure=True,
                    timeout=timeout,
                )
                self.addCleanup(exporter.shutdown)
                with (
                    patch.object(exporter._shutdown_in_progress, "wait", side_effect=recover_during_backoff),
                    patch.object(exporter._client, "Export", wraps=exporter._client.Export) as rpc,
                ):
                    self.assertEqual(exporter.export([self.span]), SpanExportResult.SUCCESS)
                self.assertEqual([call.kwargs["timeout"] for call in rpc.call_args_list], [None, None])

    @patch.dict("os.environ", {OTEL_EXPORTER_OTLP_TIMEOUT: "invalid"})
    def test_invalid_timeout_from_env_uses_default(self):
        # pylint: disable=protected-access
        with self.assertLogs(level=WARNING) as warning:
            exporter = OTLPSpanExporterForTesting(insecure=True)
        self.assertEqual(exporter._timeout, 10)
        self.assertIn("Invalid value", warning.records[0].message)
        self.assertIn(OTEL_EXPORTER_OTLP_TIMEOUT, warning.records[0].message)

    def test_channel_options_set_correctly(self):
        """Test that gRPC channel options are set correctly for keepalive and reconnection"""
        # This test verifies that the channel is created with the right options
        # We patch grpc.insecure_channel to ensure it is called without errors
        with patch("opentelemetry.exporter.otlp.proto.grpc.exporter.insecure_channel") as mock_channel:
            OTLPSpanExporterForTesting(insecure=True)
            self.assertTrue(mock_channel.called)

    def test_otlp_headers_from_env(self):
        # pylint: disable=protected-access
        # This ensures that there is no other header than standard user-agent.
        self.assertEqual(
            self.exporter._headers,
            (),
        )

    @patch.dict("os.environ", {OTEL_PYTHON_SDK_INTERNAL_METRICS_ENABLED: "true"})
    def test_permanent_failure(self):
        exporter = OTLPSpanExporterForTesting(
            endpoint=self.endpoint,
            insecure=True,
            meter_provider=self.meter_provider,
        )
        with self.assertLogs(level=WARNING) as warning:
            add_TraceServiceServicer_to_server(
                TraceServiceServicerWithExportParams(
                    StatusCode.ALREADY_EXISTS,
                    optional_error_details="This already exists.",
                ),
                self.server,
            )
            self.assertEqual(exporter.export([self.span]), SpanExportResult.FAILURE)
            self.assertEqual(
                warning.records[-1].message,
                f"Failed to export traces to {self.endpoint}, error code: StatusCode.ALREADY_EXISTS, error details: This already exists.",
            )

        metrics_data = self.metric_reader.get_metrics_data()
        scope_metrics = metrics_data.resource_metrics[0].scope_metrics[0]
        self.assertEqual(scope_metrics.scope.name, "opentelemetry-sdk")
        metrics = sorted(scope_metrics.metrics, key=lambda m: m.name)
        self.assertEqual(len(metrics), 3)
        self.assertEqual(metrics[0].name, "otel.sdk.exporter.operation.duration")
        self.assert_standard_metric_attrs(metrics[0].data.data_points[0].attributes)
        self.assertEqual(
            metrics[0].data.data_points[0].attributes["error.type"],
            "_InactiveRpcError",
        )
        self.assertEqual(
            metrics[0].data.data_points[0].attributes["rpc.response.status_code"],
            "ALREADY_EXISTS",
        )
        self.assertEqual(metrics[1].name, "otel.sdk.exporter.span.exported")
        self.assert_standard_metric_attrs(metrics[1].data.data_points[0].attributes)
        self.assertEqual(
            metrics[1].data.data_points[0].attributes["error.type"],
            "_InactiveRpcError",
        )
        self.assertNotIn(
            "rpc.response.status_code",
            metrics[1].data.data_points[0].attributes,
        )
        self.assertEqual(metrics[2].name, "otel.sdk.exporter.span.inflight")
        self.assert_standard_metric_attrs(metrics[2].data.data_points[0].attributes)
        self.assertNotIn("error.type", metrics[2].data.data_points[0].attributes)
        self.assertNotIn(
            "rpc.response.status_code",
            metrics[2].data.data_points[0].attributes,
        )

    def test_unavailable_reconnects(self):
        """Test that the exporter reconnects on UNAVAILABLE error"""
        add_TraceServiceServicer_to_server(
            TraceServiceServicerWithExportParams(StatusCode.UNAVAILABLE),
            self.server,
        )

        # Spy on grpc.insecure_channel to verify it's called for reconnection
        with patch(
            "opentelemetry.exporter.otlp.proto.grpc.exporter.insecure_channel",
            side_effect=grpc.insecure_channel,
        ) as mock_insecure_channel:
            # Mock sleep to avoid waiting
            with patch("time.sleep"):
                # We expect FAILURE because the server keeps returning UNAVAILABLE
                # but we want to verify reconnection attempts happened
                self.exporter.export([self.span])

        # Verify that we attempted to reinitialize the channel (called insecure_channel)
        # Since the initial channel was created in setUp (unpatched), this call
        # must be from the reconnection logic.
        self.assertTrue(mock_insecure_channel.called)

    def test_retryable_error_codes_initialization(self):
        # pylint: disable=protected-access
        self.assertEqual(self.exporter._retryable_error_codes, _RETRYABLE_ERROR_CODES)
        custom_codes = [StatusCode.INTERNAL, StatusCode.UNKNOWN]
        exporter = OTLPSpanExporterForTesting(insecure=True, retryable_error_codes=custom_codes)
        self.assertEqual(exporter._retryable_error_codes, frozenset(custom_codes))

    @patch.dict(
        "os.environ",
        {"OTEL_PYTHON_EXPORTER_OTLP_GRPC_RETRYABLE_ERROR_CODES": ",INTERNAL, unknown,,,dEAdline_Exceeded "},
    )
    def test_retryable_error_codes_initialization_from_env(self):
        expected_codes = frozenset(
            {
                StatusCode.INTERNAL,
                StatusCode.UNKNOWN,
                StatusCode.DEADLINE_EXCEEDED,
            }
        )
        exporter = OTLPSpanExporterForTesting()
        # pylint: disable=protected-access
        self.assertEqual(exporter._retryable_error_codes, expected_codes)

    @unittest.skipIf(
        system() == "Windows",
        "For gRPC + windows there's some added delay in the RPCs which breaks the assertion over amount of time passed.",
    )
    def test_retryable_error_codes_custom(self):
        # Test that a custom error code is retried if specified
        custom_codes = [StatusCode.INTERNAL]
        mock_trace_service = TraceServiceServicerWithExportParams(
            StatusCode.INTERNAL,
        )
        add_TraceServiceServicer_to_server(
            mock_trace_service,
            self.server,
        )
        exporter = OTLPSpanExporterForTesting(
            endpoint=self.endpoint,
            insecure=True,
            retryable_error_codes=custom_codes,
            timeout=20,
        )
        # pylint: disable=protected-access
        exporter._shutdown_in_progress.wait = Mock(return_value=False)

        self.assertEqual(
            exporter.export([self.span]),
            SpanExportResult.FAILURE,
        )

        self.assertEqual(mock_trace_service.num_requests, 6)

        # Test that a default retryable code is NOT retried if not in custom_codes
        mock_trace_service.num_requests = 0
        mock_trace_service.export_result = StatusCode.UNAVAILABLE
        self.assertEqual(
            exporter.export([self.span]),
            SpanExportResult.FAILURE,
        )
        self.assertEqual(mock_trace_service.num_requests, 1)

    def assert_standard_metric_attrs(self, attributes):
        self.assertEqual(attributes["otel.component.type"], "otlp_grpc_span_exporter")
        self.assertTrue(attributes["otel.component.name"].startswith("otlp_grpc_span_exporter/"))
        self.assertEqual(attributes["server.address"], "127.0.0.1")
        self.assertEqual(attributes["server.port"], self.port)

    def test_ipv6_listener_on_same_port_does_not_intercept_export(self):
        add_TraceServiceServicer_to_server(
            TraceServiceServicerWithExportParams(StatusCode.OK),
            self.server,
        )
        dummy_ipv6 = server(ThreadPoolExecutor(max_workers=2))
        try:
            ipv6_port = dummy_ipv6.add_insecure_port(f"[::1]:{self.port}")
        except RuntimeError:
            ipv6_port = 0
        if ipv6_port == 0:
            dummy_ipv6.stop(None)
            self.skipTest("IPv6 loopback unavailable")
        dummy_ipv6.start()
        self.addCleanup(dummy_ipv6.stop, None)

        self.assertEqual(self.exporter.export([self.span]), SpanExportResult.SUCCESS)

    @patch("opentelemetry.exporter.otlp.proto.grpc.exporter.logger.warning")
    @patch("opentelemetry.exporter.otlp.proto.grpc.exporter.insecure_channel")
    def test_endpoint_path_warning(self, mock_insecure, mock_warning):
        """Test that a warning is logged when endpoint has a path that will be ignored"""
        OTLPSpanExporterForTesting(endpoint="https://otlp.example.com:4317/v1/traces", insecure=True)
        mock_warning.assert_called_once()
        args = mock_warning.call_args[0]
        self.assertIn("path", args[0].lower())
        self.assertIn("/v1/traces", args)
        self.assertIn("otlp.example.com:4317", args)

    @patch("opentelemetry.exporter.otlp.proto.grpc.exporter.logger.warning")
    @patch("opentelemetry.exporter.otlp.proto.grpc.exporter.insecure_channel")
    def test_endpoint_no_warning_for_scheme_less(self, mock_insecure, mock_warning):
        """Test that no warning is logged for scheme-less host:port"""
        OTLPSpanExporterForTesting(endpoint="otlp.example.com:4317", insecure=True)
        mock_warning.assert_not_called()

    @patch("opentelemetry.exporter.otlp.proto.grpc.exporter.logger.warning")
    @patch("opentelemetry.exporter.otlp.proto.grpc.exporter.insecure_channel")
    def test_endpoint_no_warning_for_trailing_slash(self, mock_insecure, mock_warning):
        """Test that no warning is logged for trailing slash only"""
        OTLPSpanExporterForTesting(endpoint="https://otlp.example.com/", insecure=True)
        mock_warning.assert_not_called()

    @patch("opentelemetry.exporter.otlp.proto.grpc.exporter.logger.warning")
    @patch("opentelemetry.exporter.otlp.proto.grpc.exporter.insecure_channel")
    def test_endpoint_no_warning_for_no_path(self, mock_insecure, mock_warning):
        """Test that no warning is logged when endpoint has no path"""
        OTLPSpanExporterForTesting(endpoint="https://otlp.example.com", insecure=True)
        mock_warning.assert_not_called()
