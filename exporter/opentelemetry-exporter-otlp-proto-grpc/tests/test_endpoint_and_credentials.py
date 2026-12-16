# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import os
from itertools import product
from logging import WARNING
from unittest import TestCase
from unittest.mock import Mock, call, patch

from grpc import ChannelCredentials

from opentelemetry.exporter.otlp.proto.grpc.exporter import (
    _resolve_endpoint_and_insecure,
)
from opentelemetry.exporter.otlp.proto.grpc.log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import (
    OTLPMetricExporter,
)
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import (
    OTLPSpanExporter,
)
from opentelemetry.sdk.environment_variables import (
    OTEL_EXPORTER_OTLP_CERTIFICATE,
    OTEL_EXPORTER_OTLP_CLIENT_CERTIFICATE,
    OTEL_EXPORTER_OTLP_CLIENT_KEY,
    OTEL_EXPORTER_OTLP_ENDPOINT,
    OTEL_EXPORTER_OTLP_INSECURE,
    OTEL_EXPORTER_OTLP_TRACES_ENDPOINT,
    OTEL_EXPORTER_OTLP_TRACES_INSECURE,
)

_EXPORTER_MODULE = "opentelemetry.exporter.otlp.proto.grpc.exporter"
_SECURE_SCHEMES = ("https", "grpcs", "tls")


class TestResolveEndpointAndInsecure(TestCase):
    @staticmethod
    def _resolve(endpoint=None, insecure=None):
        return _resolve_endpoint_and_insecure(
            endpoint,
            insecure,
            endpoint_env_vars=(OTEL_EXPORTER_OTLP_TRACES_ENDPOINT, OTEL_EXPORTER_OTLP_ENDPOINT),
            insecure_env_vars=(OTEL_EXPORTER_OTLP_TRACES_INSECURE, OTEL_EXPORTER_OTLP_INSECURE),
        )

    def test_resolution(self):
        scheme_less = "collector:4317"
        cases = [
            # (endpoint, insecure, env, expected)
            (None, None, {}, ("http://localhost:4317", True)),
            (None, None, {OTEL_EXPORTER_OTLP_ENDPOINT: "https://generic:4317"}, ("https://generic:4317", False)),
            (
                None,
                None,
                {
                    OTEL_EXPORTER_OTLP_TRACES_ENDPOINT: "http://traces:4317",
                    OTEL_EXPORTER_OTLP_ENDPOINT: "https://generic:4317",
                },
                ("http://traces:4317", True),
            ),
            (
                None,
                None,
                {OTEL_EXPORTER_OTLP_TRACES_ENDPOINT: " ", OTEL_EXPORTER_OTLP_ENDPOINT: "https://generic:4317"},
                ("https://generic:4317", False),
            ),
            (scheme_less, None, {}, (scheme_less, False)),
            (scheme_less, None, {OTEL_EXPORTER_OTLP_TRACES_INSECURE: "true"}, (scheme_less, True)),
            (scheme_less, None, {OTEL_EXPORTER_OTLP_TRACES_INSECURE: "TRUE"}, (scheme_less, True)),
            (scheme_less, None, {OTEL_EXPORTER_OTLP_TRACES_INSECURE: " TrUe "}, (scheme_less, True)),
            (scheme_less, None, {OTEL_EXPORTER_OTLP_TRACES_INSECURE: "false"}, (scheme_less, False)),
            (scheme_less, None, {OTEL_EXPORTER_OTLP_INSECURE: "true"}, (scheme_less, True)),
            (
                scheme_less,
                None,
                {OTEL_EXPORTER_OTLP_TRACES_INSECURE: "", OTEL_EXPORTER_OTLP_INSECURE: "true"},
                (scheme_less, True),
            ),
            (
                scheme_less,
                None,
                {OTEL_EXPORTER_OTLP_TRACES_INSECURE: "false", OTEL_EXPORTER_OTLP_INSECURE: "true"},
                (scheme_less, False),
            ),
        ]
        # A secure scheme always wins over the insecure argument and env vars.
        cases += [
            (
                f"{scheme}://collector:4317",
                insecure,
                {OTEL_EXPORTER_OTLP_TRACES_INSECURE: "true"},
                (f"{scheme}://collector:4317", False),
            )
            for scheme, insecure in product(_SECURE_SCHEMES, (None, True, False))
        ]
        for endpoint, insecure, env, expected in cases:
            with (
                self.subTest(endpoint=endpoint, insecure=insecure, env=env),
                patch.dict(os.environ, env, clear=True),
                self.assertNoLogs(level=WARNING),
            ):
                self.assertEqual(self._resolve(endpoint, insecure), expected)

    @patch.dict(
        os.environ,
        {OTEL_EXPORTER_OTLP_TRACES_INSECURE: "yes", OTEL_EXPORTER_OTLP_INSECURE: "true"},
        clear=True,
    )
    def test_invalid_insecure_env_var_warns_and_is_false(self):
        with self.assertLogs(level=WARNING) as logs:
            self.assertEqual(self._resolve("collector:4317"), ("collector:4317", False))
        self.assertIn(OTEL_EXPORTER_OTLP_TRACES_INSECURE, logs.records[0].getMessage())


def _file_contents(path: str | None) -> bytes | None:
    return None if path is None else f"contents of {path}".encode()


@patch(f"{_EXPORTER_MODULE}.insecure_channel")
@patch(f"{_EXPORTER_MODULE}.secure_channel")
@patch(f"{_EXPORTER_MODULE}.ssl_channel_credentials")
@patch(f"{_EXPORTER_MODULE}._read_file", side_effect=_file_contents)
class TestSignalCredentials(TestCase):
    exporters = (
        ("TRACES", OTLPSpanExporter),
        ("METRICS", OTLPMetricExporter),
        ("LOGS", OTLPLogExporter),
    )

    @staticmethod
    def _cases(signal: str):
        """Yield ``(name, env, kwargs, expected)``; ``expected`` is the (CA, key, cert) paths read, or None for plaintext."""
        prefix = f"OTEL_EXPORTER_OTLP_{signal}"
        signal_files = {
            f"{prefix}_CERTIFICATE": "signal-ca.pem",
            f"{prefix}_CLIENT_KEY": "signal-key.pem",
            f"{prefix}_CLIENT_CERTIFICATE": "signal-cert.pem",
        }
        all_signal_files = ("signal-ca.pem", "signal-key.pem", "signal-cert.pem")
        for scheme in _SECURE_SCHEMES:
            endpoint = f"{scheme}://collector:4317"
            insecure_env = {**signal_files, f"{prefix}_INSECURE": "true"}
            yield (
                f"{scheme} constructor endpoint",
                insecure_env,
                {"endpoint": endpoint, "insecure": True},
                all_signal_files,
            )
            yield f"{scheme} signal endpoint", {**insecure_env, f"{prefix}_ENDPOINT": endpoint}, {}, all_signal_files
            yield (
                f"{scheme} generic endpoint",
                {**insecure_env, OTEL_EXPORTER_OTLP_ENDPOINT: endpoint},
                {},
                all_signal_files,
            )

        generic_insecure = {
            OTEL_EXPORTER_OTLP_ENDPOINT: "collector:4317",
            OTEL_EXPORTER_OTLP_INSECURE: "true",
            f"{prefix}_CERTIFICATE": "signal-ca.pem",
        }
        yield "generic insecure reads no files", generic_insecure, {}, None
        yield "insecure=False reads signal CA", generic_insecure, {"insecure": False}, ("signal-ca.pem", None, None)
        yield (
            "secure endpoint argument reads signal CA",
            generic_insecure,
            {"endpoint": "https://collector:4317"},
            ("signal-ca.pem", None, None),
        )

        yield (
            "signal client files without CA",
            {
                OTEL_EXPORTER_OTLP_ENDPOINT: "https://collector:4317",
                f"{prefix}_CLIENT_KEY": "signal-key.pem",
                f"{prefix}_CLIENT_CERTIFICATE": "signal-cert.pem",
            },
            {},
            (None, "signal-key.pem", "signal-cert.pem"),
        )
        yield (
            "generic client files without CA",
            {
                OTEL_EXPORTER_OTLP_ENDPOINT: "https://collector:4317",
                OTEL_EXPORTER_OTLP_CLIENT_KEY: "generic-key.pem",
                OTEL_EXPORTER_OTLP_CLIENT_CERTIFICATE: "generic-cert.pem",
            },
            {},
            (None, "generic-key.pem", "generic-cert.pem"),
        )
        yield (
            "each file falls back to generic",
            {
                OTEL_EXPORTER_OTLP_ENDPOINT: "https://collector:4317",
                OTEL_EXPORTER_OTLP_CERTIFICATE: "generic-ca.pem",
                OTEL_EXPORTER_OTLP_CLIENT_KEY: "generic-key.pem",
                OTEL_EXPORTER_OTLP_CLIENT_CERTIFICATE: "generic-cert.pem",
                f"{prefix}_CLIENT_KEY": "signal-key.pem",
                f"{prefix}_CLIENT_CERTIFICATE": "signal-cert.pem",
            },
            {},
            ("generic-ca.pem", "signal-key.pem", "signal-cert.pem"),
        )

    def test_credentials_resolution(self, mock_read_file, mock_credentials, mock_secure, mock_insecure):
        for signal, exporter in self.exporters:
            for name, env, kwargs, expected in self._cases(signal):
                with self.subTest(signal=signal, case=name), patch.dict(os.environ, env, clear=True):
                    exporter(**kwargs)
                    if expected is None:
                        mock_read_file.assert_not_called()
                        mock_credentials.assert_not_called()
                        mock_secure.assert_not_called()
                        mock_insecure.assert_called_once()
                    else:
                        ca, key, cert = expected
                        self.assertEqual(
                            mock_read_file.call_args_list, [call(path) for path in expected if path is not None]
                        )
                        mock_credentials.assert_called_once_with(
                            root_certificates=_file_contents(ca),
                            private_key=_file_contents(key),
                            certificate_chain=_file_contents(cert),
                        )
                        self.assertEqual(mock_secure.call_args.args, ("collector:4317", mock_credentials.return_value))
                        mock_insecure.assert_not_called()
                for mock in (mock_read_file, mock_credentials, mock_secure, mock_insecure):
                    mock.reset_mock()

    def test_explicit_credentials_take_precedence(self, mock_read_file, mock_credentials, mock_secure, mock_insecure):
        credentials = Mock(spec=ChannelCredentials)
        for signal, exporter in self.exporters:
            prefix = f"OTEL_EXPORTER_OTLP_{signal}"
            env = {
                OTEL_EXPORTER_OTLP_ENDPOINT: "https://collector:4317",
                f"{prefix}_CERTIFICATE": "signal-ca.pem",
                f"{prefix}_CLIENT_KEY": "signal-key.pem",
                f"{prefix}_CLIENT_CERTIFICATE": "signal-cert.pem",
            }
            with self.subTest(signal=signal), patch.dict(os.environ, env, clear=True):
                exporter(credentials=credentials)
                mock_read_file.assert_not_called()
                mock_credentials.assert_not_called()
                self.assertEqual(mock_secure.call_args.args, ("collector:4317", credentials))
                mock_insecure.assert_not_called()
            mock_secure.reset_mock()
