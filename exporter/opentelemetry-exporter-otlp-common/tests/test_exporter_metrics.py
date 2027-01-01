# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import unittest
from unittest.mock import Mock, patch

from opentelemetry.exporter.otlp.common._exporter_metrics import (
    ExporterMetrics,
    NoOpExporterMetrics,
    create_exporter_metrics,
)
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.semconv._incubating.attributes.otel_attributes import (
    OtelComponentTypeValues,
)
from opentelemetry.semconv.attributes.error_attributes import ERROR_TYPE
from opentelemetry.semconv.attributes.http_attributes import (
    HTTP_RESPONSE_STATUS_CODE,
)
from opentelemetry.semconv.attributes.server_attributes import (
    SERVER_ADDRESS,
    SERVER_PORT,
)


class TestExporterMetrics(unittest.TestCase):
    def test_factory_returns_noop_when_disabled(self):
        meter_provider = Mock()

        with patch("opentelemetry.exporter.otlp.common._exporter_metrics.get_meter_provider") as get_meter_provider:
            metrics = create_exporter_metrics(
                OtelComponentTypeValues.OTLP_HTTP_SPAN_EXPORTER,
                "traces",
                "http://localhost:4318/v1/traces",
                meter_provider,
                False,
            )

        self.assertIsInstance(metrics, NoOpExporterMetrics)
        meter_provider.get_meter.assert_not_called()
        get_meter_provider.assert_not_called()

    def test_factory_returns_exporter_metrics_when_enabled(self):
        meter_provider = Mock()
        meter_provider.get_meter.return_value = Mock()

        metrics = create_exporter_metrics(
            OtelComponentTypeValues.OTLP_HTTP_SPAN_EXPORTER,
            "traces",
            "http://localhost:4318/v1/traces",
            meter_provider,
            True,
        )

        self.assertIsInstance(metrics, ExporterMetrics)
        meter_provider.get_meter.assert_called_once_with("opentelemetry-sdk")
        meter = meter_provider.get_meter.return_value
        meter.create_histogram.assert_called_once_with(
            name="otel.sdk.exporter.operation.duration",
            description="The duration of exporting a batch of telemetry records.",
            unit="s",
            explicit_bucket_boundaries_advisory=[],
        )

    def test_noop_export_operation_yields_result(self):
        metrics = NoOpExporterMetrics()

        with metrics.export_operation(1) as result:
            result.error = RuntimeError("error")

        self.assertIsInstance(result.error, RuntimeError)

    def test_grpc_uses_static_port(self):
        meter_provider = Mock()
        meter_provider.get_meter.return_value = Mock()

        cases: list[tuple[OtelComponentTypeValues, str, str, int]] = [
            (
                OtelComponentTypeValues.OTLP_GRPC_SPAN_EXPORTER,
                "http://otlp.example.com",
                "otlp.example.com",
                443,
            ),
            (
                OtelComponentTypeValues.OTLP_GRPC_LOG_EXPORTER,
                "https://otlp.example.com",
                "otlp.example.com",
                443,
            ),
            (
                OtelComponentTypeValues.OTLP_GRPC_METRIC_EXPORTER,
                "otlp.example.com:4317",
                "otlp.example.com",
                4317,
            ),
            (
                OtelComponentTypeValues.OTLP_GRPC_SPAN_EXPORTER,
                "http://localhost:4317",
                "localhost",
                4317,
            ),
        ]

        for component_type, endpoint, expected_address, expected_port in cases:
            with self.subTest(component_type=component_type, endpoint=endpoint):
                metrics = ExporterMetrics(component_type, "traces", endpoint, meter_provider)
                # pylint: disable-next=protected-access
                self.assertEqual(metrics._standard_attrs[SERVER_ADDRESS], expected_address)
                # pylint: disable-next=protected-access
                self.assertEqual(metrics._standard_attrs[SERVER_PORT], expected_port)

    def test_http_port_defaults_by_scheme(self):
        meter_provider = Mock()
        meter_provider.get_meter.return_value = Mock()

        cases: list[tuple[str, int]] = [
            ("http://otlp.example.com", 80),
            ("https://otlp.example.com", 443),
        ]

        for endpoint, expected_port in cases:
            with self.subTest(endpoint=endpoint):
                metrics = ExporterMetrics(
                    OtelComponentTypeValues.OTLP_HTTP_SPAN_EXPORTER,
                    "traces",
                    endpoint,
                    meter_provider,
                )
                # pylint: disable-next=protected-access
                self.assertEqual(metrics._standard_attrs[SERVER_ADDRESS], "otlp.example.com")
                # pylint: disable-next=protected-access
                self.assertEqual(metrics._standard_attrs[SERVER_PORT], expected_port)


class TestExportOperation(unittest.TestCase):
    def setUp(self):
        self.metric_reader = InMemoryMetricReader()
        self.metrics = ExporterMetrics(
            OtelComponentTypeValues.OTLP_HTTP_SPAN_EXPORTER,
            "traces",
            "http://localhost:4318/v1/traces",
            MeterProvider(metric_readers=[self.metric_reader]),
        )

    def _attrs(self):
        scope_metrics = self.metric_reader.get_metrics_data().resource_metrics[0].scope_metrics[0]
        attrs = {m.name: m.data.data_points[0].attributes for m in scope_metrics.metrics}
        return (
            attrs["otel.sdk.exporter.span.exported"],
            attrs["otel.sdk.exporter.operation.duration"],
        )

    def test_success_records_response_attrs_on_duration_only(self):
        with self.metrics.export_operation(2) as result:
            result.response_attrs = {HTTP_RESPONSE_STATUS_CODE: 200}

        exported, duration = self._attrs()
        self.assertNotIn(ERROR_TYPE, exported)
        self.assertNotIn(HTTP_RESPONSE_STATUS_CODE, exported)
        self.assertNotIn(ERROR_TYPE, duration)
        self.assertEqual(duration[HTTP_RESPONSE_STATUS_CODE], 200)

    def test_error_type_without_exception(self):
        with self.metrics.export_operation(2) as result:
            result.error_type = "503"
            result.response_attrs = {HTTP_RESPONSE_STATUS_CODE: 503}

        exported, duration = self._attrs()
        self.assertEqual(exported[ERROR_TYPE], "503")
        self.assertNotIn(HTTP_RESPONSE_STATUS_CODE, exported)
        self.assertEqual(duration[ERROR_TYPE], "503")
        self.assertEqual(duration[HTTP_RESPONSE_STATUS_CODE], 503)

    def test_exception_takes_precedence_over_error_type(self):
        with self.metrics.export_operation(2) as result:
            result.error = ConnectionError("boom")
            result.error_type = "503"

        exported, duration = self._attrs()
        self.assertEqual(exported[ERROR_TYPE], "ConnectionError")
        self.assertEqual(duration[ERROR_TYPE], "ConnectionError")
