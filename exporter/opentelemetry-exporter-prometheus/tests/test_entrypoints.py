# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

# pylint: disable=no-self-use

import os
from unittest import TestCase
from unittest.mock import ANY, Mock, patch

from prometheus_client import REGISTRY

from opentelemetry.exporter.prometheus import _AutoPrometheusMetricReader
from opentelemetry.sdk._configuration import _import_exporters
from opentelemetry.sdk.environment_variables import (
    OTEL_EXPORTER_PROMETHEUS_HOST,
    OTEL_EXPORTER_PROMETHEUS_PORT,
)


class TestEntrypoints(TestCase):
    def test_import_exporters(self) -> None:
        """
        Tests that the entrypoint can be loaded and doesn't have a typo in the name
        """
        (
            _trace_exporters,
            metric_exporters,
            _logs_exporters,
        ) = _import_exporters(
            trace_exporter_names=[],
            metric_exporter_names=["prometheus"],
            log_exporter_names=[],
        )

        self.assertIs(
            metric_exporters["prometheus"],
            _AutoPrometheusMetricReader,
        )

    @patch("opentelemetry.exporter.prometheus.start_http_server", return_value=(Mock(), Mock()))
    @patch.dict(os.environ)
    def test_starts_http_server_defaults(self, mock_start_http_server: Mock) -> None:
        _AutoPrometheusMetricReader()
        mock_start_http_server.assert_called_once_with(port=9464, addr="localhost", registry=REGISTRY)

    @patch("opentelemetry.exporter.prometheus.start_http_server", return_value=(Mock(), Mock()))
    @patch.dict(os.environ, {OTEL_EXPORTER_PROMETHEUS_HOST: "1.2.3.4"})
    def test_starts_http_server_host_envvar(self, mock_start_http_server: Mock) -> None:
        _AutoPrometheusMetricReader()
        mock_start_http_server.assert_called_once_with(port=ANY, addr="1.2.3.4", registry=ANY)

    @patch("opentelemetry.exporter.prometheus.start_http_server", return_value=(Mock(), Mock()))
    def test_starts_http_server_port_envvar(self, mock_start_http_server: Mock) -> None:
        for port in (0, 9999, 65535):
            with self.subTest(port=port), patch.dict(os.environ, {OTEL_EXPORTER_PROMETHEUS_PORT: str(port)}):
                mock_start_http_server.reset_mock()
                _AutoPrometheusMetricReader()
                mock_start_http_server.assert_called_once_with(port=port, addr=ANY, registry=ANY)

    @patch("opentelemetry.exporter.prometheus.start_http_server", return_value=(Mock(), Mock()))
    @patch.dict(os.environ, {OTEL_EXPORTER_PROMETHEUS_PORT: "9464abc"}, clear=False)
    def test_starts_http_server_invalid_port_envvar_falls_back(self, mock_start_http_server: Mock) -> None:
        with self.assertLogs("opentelemetry.sdk.environment_variables._internal", level="WARNING") as cm:
            _AutoPrometheusMetricReader()

        mock_start_http_server.assert_called_once_with(port=9464, addr=ANY, registry=ANY)
        self.assertTrue(
            any("Invalid value" in message for message in cm.output),
            cm.output,
        )

    @patch("opentelemetry.exporter.prometheus.start_http_server", return_value=(Mock(), Mock()))
    @patch.dict(os.environ, {OTEL_EXPORTER_PROMETHEUS_PORT: ""}, clear=False)
    def test_starts_http_server_empty_port_envvar_falls_back(self, mock_start_http_server: Mock) -> None:
        _AutoPrometheusMetricReader()
        mock_start_http_server.assert_called_once_with(port=9464, addr=ANY, registry=ANY)

    @patch("opentelemetry.exporter.prometheus.start_http_server", return_value=(Mock(), Mock()))
    def test_starts_http_server_out_of_range_port_envvar_falls_back(self, mock_start_http_server: Mock) -> None:
        for port in ("-1", "65536"):
            with self.subTest(port=port), patch.dict(os.environ, {OTEL_EXPORTER_PROMETHEUS_PORT: port}):
                mock_start_http_server.reset_mock()
                with self.assertLogs("opentelemetry.sdk.environment_variables._internal", level="WARNING"):
                    _AutoPrometheusMetricReader()
                mock_start_http_server.assert_called_once_with(port=9464, addr=ANY, registry=ANY)

    @patch("opentelemetry.exporter.prometheus.start_http_server", return_value=(Mock(), Mock()))
    @patch.dict(os.environ, {OTEL_EXPORTER_PROMETHEUS_HOST: " "})
    def test_starts_http_server_blank_host_envvar_falls_back(self, mock_start_http_server: Mock) -> None:
        _AutoPrometheusMetricReader()
        mock_start_http_server.assert_called_once_with(port=ANY, addr="localhost", registry=ANY)
