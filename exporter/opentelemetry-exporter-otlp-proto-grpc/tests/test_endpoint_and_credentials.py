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
    _get_credentials,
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
    _OTEL_PYTHON_EXPORTER_OTLP_GRPC_CREDENTIAL_PROVIDER,
    OTEL_EXPORTER_OTLP_CERTIFICATE,
    OTEL_EXPORTER_OTLP_CLIENT_CERTIFICATE,
    OTEL_EXPORTER_OTLP_CLIENT_KEY,
    OTEL_EXPORTER_OTLP_ENDPOINT,
    OTEL_EXPORTER_OTLP_INSECURE,
    OTEL_EXPORTER_OTLP_TRACES_CERTIFICATE,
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
            endpoint_env_var=OTEL_EXPORTER_OTLP_TRACES_ENDPOINT,
            insecure_env_var=OTEL_EXPORTER_OTLP_TRACES_INSECURE,
        )

    @patch.dict(
        os.environ,
        {
            OTEL_EXPORTER_OTLP_ENDPOINT: "generic:4317",
            OTEL_EXPORTER_OTLP_INSECURE: "true",
            OTEL_EXPORTER_OTLP_TRACES_ENDPOINT: "traces:4317",
            OTEL_EXPORTER_OTLP_TRACES_INSECURE: "false",
        },
        clear=True,
    )
    def test_without_signal_uses_only_generic_settings(self):
        self.assertEqual(_resolve_endpoint_and_insecure(None, None), ("generic:4317", True))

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
        # An explicit http:// endpoint wins over OTEL_EXPORTER_*_INSECURE env vars when insecure=None,
        # while an explicit insecure=False argument still overrides it.
        cases += [
            ("http://collector:4317", None, {OTEL_EXPORTER_OTLP_INSECURE: "false"}, ("http://collector:4317", True)),
            ("http://collector:4317", None, {OTEL_EXPORTER_OTLP_TRACES_INSECURE: "false"}, ("http://collector:4317", True)),
            (
                None,
                None,
                {OTEL_EXPORTER_OTLP_ENDPOINT: "http://collector:4317", OTEL_EXPORTER_OTLP_INSECURE: "false"},
                ("http://collector:4317", True),
            ),
            (
                None,
                None,
                {OTEL_EXPORTER_OTLP_TRACES_ENDPOINT: "http://traces:4317", OTEL_EXPORTER_OTLP_TRACES_INSECURE: "false"},
                ("http://traces:4317", True),
            ),
            ("http://collector:4317", False, {}, ("http://collector:4317", False)),
            (None, None, {OTEL_EXPORTER_OTLP_INSECURE: "false"}, ("http://localhost:4317", False)),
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

    @patch.dict(
        os.environ,
        {
            OTEL_EXPORTER_OTLP_CERTIFICATE: "generic-ca.pem",
            OTEL_EXPORTER_OTLP_TRACES_CERTIFICATE: "signal-ca.pem",
        },
        clear=True,
    )
    def test_without_signal_uses_only_generic_credentials(self, mock_read_file, mock_credentials, *_):
        self.assertIs(_get_credentials(None), mock_credentials.return_value)
        mock_read_file.assert_called_once_with("generic-ca.pem")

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

    @staticmethod
    def _provider_precedence_cases(signal: str):
        """Yield ``(name, env, expected)``, ``expected`` is the provider name used, or the (CA, key, cert) paths read."""
        prefix = f"OTEL_EXPORTER_OTLP_{signal}"
        signal_provider = f"OTEL_PYTHON_EXPORTER_OTLP_GRPC_{signal}_CREDENTIAL_PROVIDER"
        secure = {OTEL_EXPORTER_OTLP_ENDPOINT: "https://collector:4317"}
        yield (
            "signal CA over generic provider",
            {
                **secure,
                _OTEL_PYTHON_EXPORTER_OTLP_GRPC_CREDENTIAL_PROVIDER: "generic-provider",
                f"{prefix}_CERTIFICATE": "signal-ca.pem",
            },
            ("signal-ca.pem", None, None),
        )
        yield (
            "signal client files over generic provider",
            {
                **secure,
                _OTEL_PYTHON_EXPORTER_OTLP_GRPC_CREDENTIAL_PROVIDER: "generic-provider",
                OTEL_EXPORTER_OTLP_CERTIFICATE: "generic-ca.pem",
                f"{prefix}_CLIENT_KEY": "signal-key.pem",
                f"{prefix}_CLIENT_CERTIFICATE": "signal-cert.pem",
            },
            ("generic-ca.pem", "signal-key.pem", "signal-cert.pem"),
        )
        yield (
            "signal provider over signal files",
            {**secure, signal_provider: "signal-provider", f"{prefix}_CERTIFICATE": "signal-ca.pem"},
            "signal-provider",
        )
        yield (
            "signal provider over generic provider",
            {
                **secure,
                signal_provider: "signal-provider",
                _OTEL_PYTHON_EXPORTER_OTLP_GRPC_CREDENTIAL_PROVIDER: "generic-provider",
            },
            "signal-provider",
        )
        yield (
            "generic provider over generic files",
            {
                **secure,
                _OTEL_PYTHON_EXPORTER_OTLP_GRPC_CREDENTIAL_PROVIDER: "generic-provider",
                OTEL_EXPORTER_OTLP_CERTIFICATE: "generic-ca.pem",
            },
            "generic-provider",
        )
        for blank in ("", " "):
            yield (
                f"blank signal files {blank!r} do not override generic provider",
                {
                    **secure,
                    _OTEL_PYTHON_EXPORTER_OTLP_GRPC_CREDENTIAL_PROVIDER: "generic-provider",
                    f"{prefix}_CERTIFICATE": blank,
                    f"{prefix}_CLIENT_KEY": blank,
                    f"{prefix}_CLIENT_CERTIFICATE": blank,
                },
                "generic-provider",
            )

    @patch(f"{_EXPORTER_MODULE}.entry_points")
    def test_signal_settings_take_precedence_over_generic_provider(
        self, mock_entry_points, mock_read_file, mock_credentials, mock_secure, mock_insecure
    ):
        providers = {name: Mock(spec=ChannelCredentials) for name in ("signal-provider", "generic-provider")}
        mock_entry_points.side_effect = lambda group, name: [Mock(**{"load.return_value": lambda: providers[name]})]
        for signal, exporter in self.exporters:
            for name, env, expected in self._provider_precedence_cases(signal):
                with self.subTest(signal=signal, case=name), patch.dict(os.environ, env, clear=True):
                    exporter()
                    if isinstance(expected, str):
                        mock_read_file.assert_not_called()
                        mock_credentials.assert_not_called()
                        self.assertEqual(mock_secure.call_args.args, ("collector:4317", providers[expected]))
                    else:
                        self.assertEqual(
                            mock_read_file.call_args_list, [call(path) for path in expected if path is not None]
                        )
                        mock_credentials.assert_called_once_with(
                            root_certificates=_file_contents(expected[0]),
                            private_key=_file_contents(expected[1]),
                            certificate_chain=_file_contents(expected[2]),
                        )
                        self.assertEqual(mock_secure.call_args.args, ("collector:4317", mock_credentials.return_value))
                    mock_insecure.assert_not_called()
                for mock in (mock_read_file, mock_credentials, mock_secure):
                    mock.reset_mock()

    def test_incomplete_client_key_pair_raises(self, mock_read_file, mock_credentials, mock_secure, mock_insecure):
        for signal, exporter in self.exporters:
            prefix = f"OTEL_EXPORTER_OTLP_{signal}"
            cases = [
                # (name, env, env var named in the error)
                ("signal key only", {f"{prefix}_CLIENT_KEY": "key.pem"}, f"{prefix}_CLIENT_CERTIFICATE"),
                ("generic key only", {OTEL_EXPORTER_OTLP_CLIENT_KEY: "key.pem"}, OTEL_EXPORTER_OTLP_CLIENT_CERTIFICATE),
                ("signal cert only", {f"{prefix}_CLIENT_CERTIFICATE": "cert.pem"}, f"{prefix}_CLIENT_KEY"),
                (
                    "generic cert only",
                    {OTEL_EXPORTER_OTLP_CLIENT_CERTIFICATE: "cert.pem"},
                    OTEL_EXPORTER_OTLP_CLIENT_KEY,
                ),
                (
                    "signal key with CA",
                    {f"{prefix}_CERTIFICATE": "ca.pem", f"{prefix}_CLIENT_KEY": "key.pem"},
                    OTEL_EXPORTER_OTLP_CLIENT_CERTIFICATE,
                ),
            ]
            for name, env, missing_env_var in cases:
                env = {**env, OTEL_EXPORTER_OTLP_ENDPOINT: "https://collector:4317"}
                with (
                    self.subTest(signal=signal, case=name),
                    patch.dict(os.environ, env, clear=True),
                    self.assertRaises(ValueError) as error,
                ):
                    exporter()
                self.assertIn(missing_env_var, str(error.exception))
                mock_read_file.assert_not_called()
                mock_credentials.assert_not_called()
                mock_secure.assert_not_called()
                mock_insecure.assert_not_called()
