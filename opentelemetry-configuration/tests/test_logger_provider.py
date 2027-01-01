# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

# Tests access private members of SDK classes to assert correct configuration.
# pylint: disable=protected-access
# pylint: disable=too-many-lines

import math
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from opentelemetry.configuration._conversion import _dict_to_dataclass
from opentelemetry.configuration._logger_provider import (
    _DEFAULT_EXPORT_TIMEOUT_MILLIS,
    _DEFAULT_MAX_EXPORT_BATCH_SIZE,
    _DEFAULT_MAX_QUEUE_SIZE,
    _DEFAULT_SCHEDULE_DELAY_MILLIS,
    _create_batch_log_record_processor,
    _create_log_record_exporter,
    _create_log_record_processor,
    _create_simple_log_record_processor,
    configure_logger_provider,
    create_logger_provider,
)
from opentelemetry.configuration.file._loader import ConfigurationError
from opentelemetry.configuration.models import (
    AttributeLimits,
    NameStringValuePair,
    OtlpHttpEncoding,
    SeverityNumber,
)
from opentelemetry.configuration.models import (
    BatchLogRecordProcessor as BatchLogRecordProcessorConfig,
)
from opentelemetry.configuration.models import (
    ExperimentalLoggerConfig as LoggerConfigConfig,
)
from opentelemetry.configuration.models import (
    ExperimentalLoggerConfigurator as LoggerConfiguratorConfig,
)
from opentelemetry.configuration.models import (
    ExperimentalLoggerMatcherAndConfig as LoggerMatcherAndConfig,
)
from opentelemetry.configuration.models import (
    ExperimentalOtlpFileExporter as ExperimentalOtlpFileExporterConfig,
)
from opentelemetry.configuration.models import (
    GrpcTls as GrpcTlsConfig,
)
from opentelemetry.configuration.models import (
    HttpTls as HttpTlsConfig,
)
from opentelemetry.configuration.models import (
    LoggerProvider as LoggerProviderConfig,
)
from opentelemetry.configuration.models import (
    LogRecordExporter as LogRecordExporterConfig,
)
from opentelemetry.configuration.models import (
    LogRecordLimits as LogRecordLimitsConfig,
)
from opentelemetry.configuration.models import (
    LogRecordProcessor as LogRecordProcessorConfig,
)
from opentelemetry.configuration.models import (
    OtlpGrpcExporter as OtlpGrpcExporterConfig,
)
from opentelemetry.configuration.models import (
    OtlpHttpExporter as OtlpHttpExporterConfig,
)
from opentelemetry.configuration.models import (
    SimpleLogRecordProcessor as SimpleLogRecordProcessorConfig,
)
from opentelemetry.logs import get_logger_provider
from opentelemetry.sdk.logs import LoggerProvider, LogRecordProcessor
from opentelemetry.sdk.logs._processors_experimental import (
    EventToSpanEventBridgeLogRecordProcessor,
)
from opentelemetry.sdk.logs.export import (
    BatchLogRecordProcessor,
    ConsoleLogRecordExporter,
    SimpleLogRecordProcessor,
)
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.util.instrumentation import InstrumentationScope


class TestCreateLoggerProviderBasic(unittest.TestCase):
    def test_none_config_returns_provider(self):
        provider = create_logger_provider(None)
        self.assertIsInstance(provider, LoggerProvider)

    def test_none_config_uses_supplied_resource(self):
        resource = Resource({"service.name": "svc"})
        provider = create_logger_provider(None, resource)
        self.assertIs(provider.resource, resource)

    def test_config_with_no_processors(self):
        config = LoggerProviderConfig(processors=[])
        provider = create_logger_provider(config)
        self.assertIsInstance(provider, LoggerProvider)

    def test_configure_none_is_noop(self):
        original = get_logger_provider()
        configure_logger_provider(None)
        self.assertIs(get_logger_provider(), original)


class TestCreateLogRecordProcessors(unittest.TestCase):
    @staticmethod
    def _make_batch_config(
        exporter_config=None,
        schedule_delay=None,
        export_timeout=None,
        max_queue_size=None,
        max_export_batch_size=None,
    ):
        if exporter_config is None:
            exporter_config = LogRecordExporterConfig(console={})
        return BatchLogRecordProcessorConfig(
            exporter=exporter_config,
            schedule_delay=schedule_delay,
            export_timeout=export_timeout,
            max_queue_size=max_queue_size,
            max_export_batch_size=max_export_batch_size,
        )

    def test_batch_processor_default_schedule_delay(self):
        processor = _create_batch_log_record_processor(self._make_batch_config())
        self.assertEqual(
            processor._batch_processor._schedule_delay_millis,
            _DEFAULT_SCHEDULE_DELAY_MILLIS,
        )

    def test_batch_processor_default_export_timeout(self):
        processor = _create_batch_log_record_processor(self._make_batch_config())
        self.assertEqual(
            processor._batch_processor._export_timeout_millis,
            _DEFAULT_EXPORT_TIMEOUT_MILLIS,
        )

    def test_batch_processor_default_max_queue_size(self):
        processor = _create_batch_log_record_processor(self._make_batch_config())
        self.assertEqual(
            processor._batch_processor._max_queue_size,
            _DEFAULT_MAX_QUEUE_SIZE,
        )

    def test_batch_processor_default_max_export_batch_size(self):
        processor = _create_batch_log_record_processor(self._make_batch_config())
        self.assertEqual(
            processor._batch_processor._max_export_batch_size,
            _DEFAULT_MAX_EXPORT_BATCH_SIZE,
        )

    def test_batch_processor_explicit_schedule_delay(self):
        processor = _create_batch_log_record_processor(self._make_batch_config(schedule_delay=2000))
        self.assertEqual(processor._batch_processor._schedule_delay_millis, 2000.0)

    def test_batch_processor_zero_schedule_delay(self):
        processor = _create_batch_log_record_processor(self._make_batch_config(schedule_delay=0))
        self.assertEqual(processor._batch_processor._schedule_delay_millis, 0)
        processor.shutdown()

    def test_batch_processor_explicit_export_timeout(self):
        processor = _create_batch_log_record_processor(self._make_batch_config(export_timeout=5000))
        self.assertEqual(processor._batch_processor._export_timeout_millis, 5000.0)

    def test_batch_processor_explicit_max_queue_size(self):
        processor = _create_batch_log_record_processor(self._make_batch_config(max_queue_size=512))
        self.assertEqual(processor._batch_processor._max_queue_size, 512)

    def test_batch_processor_explicit_max_export_batch_size(self):
        processor = _create_batch_log_record_processor(self._make_batch_config(max_export_batch_size=128))
        self.assertEqual(processor._batch_processor._max_export_batch_size, 128)

    def test_batch_processor_uses_console_exporter(self):
        processor = _create_batch_log_record_processor(self._make_batch_config())
        self.assertIsInstance(processor._batch_processor._exporter, ConsoleLogRecordExporter)

    def test_simple_processor_uses_console_exporter(self):
        config = SimpleLogRecordProcessorConfig(exporter=LogRecordExporterConfig(console={}))
        processor = _create_simple_log_record_processor(config)
        self.assertIsInstance(processor, SimpleLogRecordProcessor)
        self.assertIsInstance(processor._exporter, ConsoleLogRecordExporter)

    def test_batch_processor_dispatched_from_processor_config(self):
        config = LogRecordProcessorConfig(batch=self._make_batch_config())
        processor = _create_log_record_processor(config)
        self.assertIsInstance(processor, BatchLogRecordProcessor)

    def test_simple_processor_dispatched_from_processor_config(self):
        config = LogRecordProcessorConfig(
            simple=SimpleLogRecordProcessorConfig(exporter=LogRecordExporterConfig(console={}))
        )
        processor = _create_log_record_processor(config)
        self.assertIsInstance(processor, SimpleLogRecordProcessor)

    def test_no_processor_type_raises(self):
        config = LogRecordProcessorConfig()
        with self.assertRaises(ConfigurationError):
            _create_log_record_processor(config)

    def test_batch_processor_suppresses_env_var(self):
        """schedule_delay default must not read OTEL_BLRP_SCHEDULE_DELAY."""
        with patch.dict("os.environ", {"OTEL_BLRP_SCHEDULE_DELAY": "9999"}):
            processor = _create_batch_log_record_processor(self._make_batch_config())
        self.assertEqual(
            processor._batch_processor._schedule_delay_millis,
            _DEFAULT_SCHEDULE_DELAY_MILLIS,
        )


class TestCreateLogRecordExporters(unittest.TestCase):  # pylint: disable=too-many-public-methods
    def test_console_exporter(self):
        config = LogRecordExporterConfig(console={})
        exporter = _create_log_record_exporter(config)
        self.assertIsInstance(exporter, ConsoleLogRecordExporter)

    def test_no_exporter_type_raises(self):
        config = LogRecordExporterConfig()
        with self.assertRaises(ConfigurationError):
            _create_log_record_exporter(config)

    def test_plugin_log_exporter_loaded_via_entry_point(self):
        mock_exporter = MagicMock()
        mock_class = MagicMock(return_value=mock_exporter)
        with patch(
            "opentelemetry.configuration._common.entry_points",
            return_value=[MagicMock(**{"load.return_value": mock_class})],
        ):
            # pylint: disable=unexpected-keyword-arg
            result = _create_log_record_exporter(LogRecordExporterConfig(my_custom_exporter={}))
        self.assertIs(result, mock_exporter)

    def test_unknown_log_exporter_raises_configuration_error(self):
        with (
            patch(
                "opentelemetry.configuration._common.entry_points",
                return_value=[],
            ),
            self.assertRaises(ConfigurationError),
        ):
            # pylint: disable=unexpected-keyword-arg
            _create_log_record_exporter(LogRecordExporterConfig(no_such_exporter={}))

    def test_otlp_http_missing_package_raises(self):
        config = LogRecordExporterConfig(otlp_http=OtlpHttpExporterConfig(endpoint="http://localhost:4318"))
        with (
            patch.dict(
                sys.modules,
                {
                    "opentelemetry.exporter.otlp.proto.http": None,
                    "opentelemetry.exporter.otlp.proto.http.log_exporter": None,
                },
            ),
            self.assertRaises(ConfigurationError),
        ):
            _create_log_record_exporter(config)

    def test_otlp_http_json_missing_package_raises(self):
        config = LogRecordExporterConfig(otlp_http=OtlpHttpExporterConfig(encoding=OtlpHttpEncoding.json))
        with (
            patch.dict(
                sys.modules,
                {
                    "opentelemetry.exporter.otlp.common.http": None,
                    "opentelemetry.exporter.otlp.json.http.log_exporter": None,
                },
            ),
            self.assertRaises(ConfigurationError) as ctx,
        ):
            _create_log_record_exporter(config)
        self.assertIn("opentelemetry-exporter-otlp-json-http", str(ctx.exception))

    def test_otlp_grpc_missing_package_raises(self):
        config = LogRecordExporterConfig(otlp_grpc=OtlpGrpcExporterConfig(endpoint="http://localhost:4317"))
        with (
            patch.dict(
                sys.modules,
                {
                    "grpc": None,
                    "opentelemetry.exporter.otlp.proto.grpc.log_exporter": None,
                },
            ),
            self.assertRaises(ConfigurationError),
        ):
            _create_log_record_exporter(config)

    def test_otlp_file_development_missing_package_raises(self):
        config = LogRecordExporterConfig(otlp_file_development=ExperimentalOtlpFileExporterConfig())
        with (
            patch.dict(
                sys.modules,
                {
                    "opentelemetry.exporter.otlp.json.file.log_exporter": None,
                },
            ),
            self.assertRaises(ConfigurationError) as ctx,
        ):
            _create_log_record_exporter(config)
        self.assertIn("opentelemetry-exporter-otlp-json-file", str(ctx.exception))

    def test_otlp_file_development_default_stdout(self):
        mock_exporter_cls = MagicMock()
        mock_module = MagicMock()
        mock_module.FileLogExporter = mock_exporter_cls

        with patch.dict(
            sys.modules,
            {
                "opentelemetry.exporter.otlp.json.file.log_exporter": mock_module,
            },
        ):
            config = LogRecordExporterConfig(otlp_file_development=ExperimentalOtlpFileExporterConfig())
            _create_log_record_exporter(config)

        mock_exporter_cls.assert_called_once()
        self.assertEqual(mock_exporter_cls.call_args.args, ())
        self.assertEqual(mock_exporter_cls.call_args.kwargs, {})

    def test_otlp_file_development_file_uri(self):
        mock_exporter_cls = MagicMock()
        mock_module = MagicMock()
        mock_module.FileLogExporter = mock_exporter_cls

        with patch.dict(
            sys.modules,
            {
                "opentelemetry.exporter.otlp.json.file.log_exporter": mock_module,
            },
        ):
            config = LogRecordExporterConfig(
                otlp_file_development=ExperimentalOtlpFileExporterConfig(output_stream="file:///tmp/logs.jsonl")
            )
            _create_log_record_exporter(config)

        mock_exporter_cls.assert_called_once()
        self.assertEqual(mock_exporter_cls.call_args.args, ("/tmp/logs.jsonl",))

    def test_otlp_file_development_unsupported_output_stream_raises(self):
        mock_exporter_cls = MagicMock()
        mock_module = MagicMock()
        mock_module.FileLogExporter = mock_exporter_cls

        with patch.dict(
            sys.modules,
            {
                "opentelemetry.exporter.otlp.json.file.log_exporter": mock_module,
            },
        ):
            config = LogRecordExporterConfig(
                otlp_file_development=ExperimentalOtlpFileExporterConfig(output_stream="http://example")
            )
            with self.assertRaises(ConfigurationError) as ctx:
                _create_log_record_exporter(config)
        self.assertIn("output_stream", str(ctx.exception))
        mock_exporter_cls.assert_not_called()

    def test_otlp_http_exporter_endpoint(self):
        mock_exporter_cls = MagicMock()
        mock_compression_cls = MagicMock()
        mock_compression_cls.Gzip = "gzip"

        mock_module = MagicMock()
        mock_module.Compression = mock_compression_cls
        mock_log_module = MagicMock()
        mock_log_module.OTLPLogExporter = mock_exporter_cls

        with patch.dict(
            sys.modules,
            {
                "opentelemetry.exporter.otlp.proto.http": mock_module,
                "opentelemetry.exporter.otlp.proto.http.log_exporter": mock_log_module,
            },
        ):
            config = LogRecordExporterConfig(
                otlp_http=OtlpHttpExporterConfig(
                    endpoint="http://collector:4318",
                    timeout=5000,
                    encoding=OtlpHttpEncoding.protobuf,
                )
            )
            _create_log_record_exporter(config)

        mock_exporter_cls.assert_called_once()
        call_kwargs = mock_exporter_cls.call_args.kwargs
        self.assertEqual(call_kwargs["endpoint"], "http://collector:4318")
        self.assertAlmostEqual(call_kwargs["timeout"], 5.0)

    # pylint: disable-next=no-self-use
    def test_otlp_http_json_exporter_created_with_config(self):
        mock_exporter_cls = MagicMock()
        mock_compression_cls = SimpleNamespace(DEFLATE="json_deflate")
        mock_common_module = MagicMock()
        mock_common_module.Compression = mock_compression_cls
        mock_exporter_module = MagicMock()
        mock_exporter_module.OTLPLogExporter = mock_exporter_cls

        with patch.dict(
            sys.modules,
            {
                "opentelemetry.exporter.otlp.common.http": mock_common_module,
                "opentelemetry.exporter.otlp.json.http.log_exporter": mock_exporter_module,
            },
        ):
            config = LogRecordExporterConfig(
                otlp_http=OtlpHttpExporterConfig(
                    endpoint="http://collector:4318/v1/logs",
                    headers=[NameStringValuePair(name="x-api-key", value="secret")],
                    compression="deflate",
                    timeout=5000,
                    encoding=OtlpHttpEncoding.json,
                )
            )
            _create_log_record_exporter(config)

        mock_exporter_cls.assert_called_once_with(
            endpoint="http://collector:4318/v1/logs",
            certificate_file=None,
            client_key_file=None,
            client_certificate_file=None,
            headers={"x-api-key": "secret"},
            timeout=5.0,
            compression="json_deflate",
            max_response_size=None,
        )

    def test_otlp_http_exporter_headers(self):
        mock_exporter_cls = MagicMock()
        mock_compression_cls = MagicMock()
        mock_module = MagicMock()
        mock_module.Compression = mock_compression_cls
        mock_log_module = MagicMock()
        mock_log_module.OTLPLogExporter = mock_exporter_cls

        with patch.dict(
            sys.modules,
            {
                "opentelemetry.exporter.otlp.proto.http": mock_module,
                "opentelemetry.exporter.otlp.proto.http.log_exporter": mock_log_module,
            },
        ):
            config = LogRecordExporterConfig(
                otlp_http=OtlpHttpExporterConfig(headers=[NameStringValuePair(name="x-api-key", value="secret")])
            )
            _create_log_record_exporter(config)

        call_kwargs = mock_exporter_cls.call_args.kwargs
        self.assertEqual(call_kwargs["headers"], {"x-api-key": "secret"})

    def test_otlp_http_exporter_deflate_compression(self):
        mock_exporter_cls = MagicMock()
        mock_compression_cls = MagicMock()
        mock_compression_cls.Deflate = "deflate"
        mock_module = MagicMock()
        mock_module.Compression = mock_compression_cls
        mock_log_module = MagicMock()
        mock_log_module.OTLPLogExporter = mock_exporter_cls

        with patch.dict(
            sys.modules,
            {
                "opentelemetry.exporter.otlp.proto.http": mock_module,
                "opentelemetry.exporter.otlp.proto.http.log_exporter": mock_log_module,
            },
        ):
            config = LogRecordExporterConfig(otlp_http=OtlpHttpExporterConfig(compression="deflate"))
            _create_log_record_exporter(config)

        call_kwargs = mock_exporter_cls.call_args.kwargs
        self.assertEqual(call_kwargs["compression"], "deflate")

    def test_otlp_grpc_exporter_endpoint(self):
        mock_exporter_cls = MagicMock()
        mock_grpc = MagicMock()
        mock_grpc.Compression = MagicMock()
        mock_grpc_log_module = MagicMock()
        mock_grpc_log_module.OTLPLogExporter = mock_exporter_cls

        with patch.dict(
            sys.modules,
            {
                "grpc": mock_grpc,
                "opentelemetry.exporter.otlp.proto.grpc.log_exporter": mock_grpc_log_module,
            },
        ):
            config = LogRecordExporterConfig(
                otlp_grpc=OtlpGrpcExporterConfig(
                    endpoint="http://collector:4317",
                    timeout=10000,
                )
            )
            _create_log_record_exporter(config)

        mock_exporter_cls.assert_called_once()
        call_kwargs = mock_exporter_cls.call_args.kwargs
        self.assertEqual(call_kwargs["endpoint"], "http://collector:4317")
        self.assertAlmostEqual(call_kwargs["timeout"], 10.0)

    def test_otlp_http_exporter_tls(self):
        for encoding in (None, OtlpHttpEncoding.protobuf, OtlpHttpEncoding.json):
            with self.subTest(encoding=encoding):
                protocol = "json" if encoding == OtlpHttpEncoding.json else "proto"
                mock_exporter_cls = MagicMock()
                mock_log_module = MagicMock()
                mock_log_module.OTLPLogExporter = mock_exporter_cls

                with (
                    tempfile.TemporaryDirectory() as tmp_dir,
                    patch.dict(
                        sys.modules,
                        {
                            "opentelemetry.exporter.otlp.proto.http": MagicMock(),
                            "opentelemetry.exporter.otlp.common.http": MagicMock(),
                            f"opentelemetry.exporter.otlp.{protocol}.http.log_exporter": mock_log_module,
                        },
                    ),
                ):
                    paths = {}
                    for name in ("ca", "client", "client_key"):
                        paths[name] = os.path.join(tmp_dir, f"{name}.pem")
                        with open(paths[name], "wb") as file:
                            file.write(b"data")

                    config = LogRecordExporterConfig(
                        otlp_http=OtlpHttpExporterConfig(
                            encoding=encoding,
                            tls=HttpTlsConfig(
                                ca_file=paths["ca"],
                                key_file=paths["client_key"],
                                cert_file=paths["client"],
                            ),
                        )
                    )
                    _create_log_record_exporter(config)

                call_kwargs = mock_exporter_cls.call_args.kwargs
                self.assertEqual(call_kwargs["certificate_file"], paths["ca"])
                self.assertEqual(call_kwargs["client_key_file"], paths["client_key"])
                self.assertEqual(call_kwargs["client_certificate_file"], paths["client"])

    def test_otlp_http_tls_missing_file_raises(self):
        mock_log_module = MagicMock()
        with (
            tempfile.TemporaryDirectory() as tmp_dir,
            patch.dict(
                sys.modules,
                {
                    "opentelemetry.exporter.otlp.proto.http": MagicMock(),
                    "opentelemetry.exporter.otlp.proto.http.log_exporter": mock_log_module,
                },
            ),
            self.assertRaises(ConfigurationError) as ctx,
        ):
            config = LogRecordExporterConfig(
                otlp_http=OtlpHttpExporterConfig(tls=HttpTlsConfig(ca_file=os.path.join(tmp_dir, "missing.pem")))
            )
            _create_log_record_exporter(config)
        self.assertIn("tls.ca_file", str(ctx.exception))
        mock_log_module.OTLPLogExporter.assert_not_called()

    def test_otlp_grpc_http_endpoint_overrides_tls_insecure(self):
        mock_exporter_cls = MagicMock()
        mock_grpc_log_module = MagicMock()
        mock_grpc_log_module.OTLPLogExporter = mock_exporter_cls

        with patch.dict(
            sys.modules,
            {"grpc": MagicMock(), "opentelemetry.exporter.otlp.proto.grpc.log_exporter": mock_grpc_log_module},
        ):
            config = LogRecordExporterConfig(
                otlp_grpc=OtlpGrpcExporterConfig(endpoint="http://collector:4317", tls=GrpcTlsConfig(insecure=False))
            )
            _create_log_record_exporter(config)

        self.assertTrue(mock_exporter_cls.call_args.kwargs["insecure"])

    @patch.dict(os.environ, {"OTEL_EXPORTER_OTLP_INSECURE": "true", "OTEL_EXPORTER_OTLP_LOGS_INSECURE": "true"})
    def test_otlp_grpc_secure_default_ignores_insecure_env(self):
        for tls in (None, GrpcTlsConfig()):
            mock_module = MagicMock()
            with (
                self.subTest(tls=tls),
                patch.dict(
                    sys.modules,
                    {
                        "grpc": MagicMock(),
                        "opentelemetry.exporter.otlp.proto.grpc.log_exporter": mock_module,
                    },
                ),
            ):
                mock_exporter_cls = mock_module.OTLPLogExporter
                config = LogRecordExporterConfig(otlp_grpc=OtlpGrpcExporterConfig(endpoint="collector:4317", tls=tls))
                exporter = _create_log_record_exporter(config)
                try:
                    self.assertIs(mock_exporter_cls.call_args.kwargs["insecure"], False)
                finally:
                    exporter.shutdown()

    def test_otlp_grpc_exporter_tls(self):
        mock_exporter_cls = MagicMock()
        mock_grpc = MagicMock()
        mock_grpc_log_module = MagicMock()
        mock_grpc_log_module.OTLPLogExporter = mock_exporter_cls

        with (
            tempfile.TemporaryDirectory() as tmp_dir,
            patch.dict(
                sys.modules,
                {
                    "grpc": mock_grpc,
                    "opentelemetry.exporter.otlp.proto.grpc.log_exporter": mock_grpc_log_module,
                },
            ),
        ):
            ca_file = os.path.join(tmp_dir, "ca.pem")
            with open(ca_file, "wb") as file:
                file.write(b"ca-bytes")
            config = LogRecordExporterConfig(
                otlp_grpc=OtlpGrpcExporterConfig(
                    endpoint="https://collector:4317", tls=GrpcTlsConfig(ca_file=ca_file, insecure=False)
                )
            )
            _create_log_record_exporter(config)

        mock_grpc.ssl_channel_credentials.assert_called_once_with(
            root_certificates=b"ca-bytes",
            private_key=None,
            certificate_chain=None,
        )
        call_kwargs = mock_exporter_cls.call_args.kwargs
        self.assertIs(call_kwargs["credentials"], mock_grpc.ssl_channel_credentials.return_value)
        self.assertFalse(call_kwargs["insecure"])

    def test_otlp_zero_timeout_is_unlimited(self):
        mock_exporter_cls = MagicMock()
        mock_exporter_module = MagicMock()
        mock_exporter_module.OTLPLogExporter = mock_exporter_cls
        cases = (
            (
                LogRecordExporterConfig(otlp_http=OtlpHttpExporterConfig(timeout=0)),
                {
                    "opentelemetry.exporter.otlp.proto.http": MagicMock(),
                    "opentelemetry.exporter.otlp.proto.http.log_exporter": mock_exporter_module,
                },
            ),
            (
                LogRecordExporterConfig(otlp_grpc=OtlpGrpcExporterConfig(timeout=0)),
                {
                    "grpc": MagicMock(),
                    "opentelemetry.exporter.otlp.proto.grpc.log_exporter": mock_exporter_module,
                },
            ),
        )
        for config, modules in cases:
            with self.subTest(config=config), patch.dict(sys.modules, modules):
                mock_exporter_cls.reset_mock()
                _create_log_record_exporter(config)
                self.assertEqual(mock_exporter_cls.call_args.kwargs["timeout"], math.inf)

    def test_otlp_http_size_limits_passed_through(self):
        mock_exporter_cls = MagicMock()
        mock_exporter_module = MagicMock()
        mock_exporter_module.OTLPLogExporter = mock_exporter_cls
        with patch.dict(
            sys.modules,
            {
                "opentelemetry.exporter.otlp.proto.http": MagicMock(),
                "opentelemetry.exporter.otlp.proto.http.log_exporter": mock_exporter_module,
            },
        ):
            _create_log_record_exporter(
                LogRecordExporterConfig(otlp_http=OtlpHttpExporterConfig(max_request_size=1024, max_response_size=2048))
            )
        self.assertEqual(mock_exporter_cls.call_args.kwargs["max_request_size"], 1024)
        self.assertEqual(mock_exporter_cls.call_args.kwargs["max_response_size"], 2048)

    def test_otlp_http_json_max_response_size_passed_through(self):
        mock_exporter_cls = MagicMock()
        with patch.dict(
            sys.modules,
            {
                "opentelemetry.exporter.otlp.common.http": MagicMock(),
                "opentelemetry.exporter.otlp.json.http.log_exporter": MagicMock(OTLPLogExporter=mock_exporter_cls),
            },
        ):
            _create_log_record_exporter(
                LogRecordExporterConfig(
                    otlp_http=OtlpHttpExporterConfig(max_response_size=2048, encoding=OtlpHttpEncoding.json)
                )
            )
        self.assertEqual(mock_exporter_cls.call_args.kwargs["max_response_size"], 2048)

    def test_otlp_unsupported_size_limits_warn(self):
        modules = {
            "grpc": MagicMock(),
            "opentelemetry.exporter.otlp.proto.grpc.log_exporter": MagicMock(),
            "opentelemetry.exporter.otlp.proto.http": MagicMock(),
            "opentelemetry.exporter.otlp.proto.http.log_exporter": MagicMock(),
            "opentelemetry.exporter.otlp.common.http": MagicMock(),
            "opentelemetry.exporter.otlp.json.http.log_exporter": MagicMock(),
        }
        cases = [
            (
                "grpc max_request_size",
                LogRecordExporterConfig(otlp_grpc=OtlpGrpcExporterConfig(max_request_size=1024)),
                "max_request_size is not yet supported for otlp_grpc exporter for logs",
            ),
            (
                "grpc max_response_size",
                LogRecordExporterConfig(otlp_grpc=OtlpGrpcExporterConfig(max_response_size=1024)),
                "max_response_size is not yet supported for otlp_grpc exporter for logs",
            ),
            (
                "http json max_request_size",
                LogRecordExporterConfig(
                    otlp_http=OtlpHttpExporterConfig(max_request_size=1024, encoding=OtlpHttpEncoding.json)
                ),
                "max_request_size is not yet supported for otlp_http JSON exporter for logs",
            ),
        ]
        for name, exporter_config, expected in cases:
            with (
                self.subTest(name),
                patch.dict(sys.modules, modules),
                self.assertLogs("opentelemetry.configuration._common", level="WARNING") as logs,
            ):
                _create_log_record_exporter(exporter_config)
                self.assertTrue(any(expected in message for message in logs.output), logs.output)


class TestLogRecordLimits(unittest.TestCase):
    def test_default_limits(self):
        provider = create_logger_provider(None)
        self.assertEqual(provider._log_record_limits.max_attributes, 128)
        self.assertIsNone(provider._log_record_limits.max_attribute_length)
        self.assertEqual(provider._log_record_limits.max_log_record_attributes, 128)
        self.assertIsNone(provider._log_record_limits.max_log_record_attribute_length)

    def test_default_limits_do_not_read_env_vars(self):
        with patch.dict(
            os.environ,
            {
                "OTEL_ATTRIBUTE_COUNT_LIMIT": "1",
                "OTEL_ATTRIBUTE_VALUE_LENGTH_LIMIT": "2",
            },
        ):
            provider = create_logger_provider(None)
        self.assertEqual(provider._log_record_limits.max_attributes, 128)
        self.assertIsNone(provider._log_record_limits.max_attribute_length)
        self.assertEqual(provider._log_record_limits.max_log_record_attributes, 128)
        self.assertIsNone(provider._log_record_limits.max_log_record_attribute_length)

    def test_limits_from_config(self):
        config = LoggerProviderConfig(
            processors=[],
            limits=LogRecordLimitsConfig(
                attribute_count_limit=64,
                attribute_value_length_limit=256,
            ),
        )
        provider = create_logger_provider(config)
        self.assertEqual(provider._log_record_limits.max_attributes, 64)
        self.assertEqual(provider._log_record_limits.max_attribute_length, 256)
        self.assertEqual(provider._log_record_limits.max_log_record_attributes, 64)
        self.assertEqual(provider._log_record_limits.max_log_record_attribute_length, 256)

    def test_config_limits_are_not_overridden_by_log_record_env_vars(self):
        config = LoggerProviderConfig(
            processors=[],
            limits=LogRecordLimitsConfig(
                attribute_count_limit=64,
                attribute_value_length_limit=256,
            ),
        )
        with patch.dict(
            os.environ,
            {
                "OTEL_LOGRECORD_ATTRIBUTE_COUNT_LIMIT": "5",
                "OTEL_LOGRECORD_ATTRIBUTE_VALUE_LENGTH_LIMIT": "3",
            },
        ):
            provider = create_logger_provider(config)
        self.assertEqual(provider._log_record_limits.max_log_record_attributes, 64)
        self.assertEqual(provider._log_record_limits.max_log_record_attribute_length, 256)

    def test_default_limits_are_not_overridden_by_log_record_env_vars(self):
        with patch.dict(
            os.environ,
            {
                "OTEL_LOGRECORD_ATTRIBUTE_COUNT_LIMIT": "5",
                "OTEL_LOGRECORD_ATTRIBUTE_VALUE_LENGTH_LIMIT": "3",
            },
        ):
            provider = create_logger_provider(None)
        self.assertEqual(provider._log_record_limits.max_log_record_attributes, 128)
        self.assertIsNone(provider._log_record_limits.max_log_record_attribute_length)

    @staticmethod
    def test_no_limits_no_warning():
        config = LoggerProviderConfig(processors=[])
        with patch("opentelemetry.configuration._logger_provider._logger") as mock_logger:
            create_logger_provider(config)
            mock_logger.warning.assert_not_called()

    def test_attribute_value_depth_limit_warns(self):
        for name, config, global_limits in (
            (
                "per-signal",
                LoggerProviderConfig(processors=[], limits=LogRecordLimitsConfig(attribute_value_depth_limit=3)),
                None,
            ),
            ("global", None, AttributeLimits(attribute_value_depth_limit=3)),
        ):
            with (
                self.subTest(name),
                self.assertLogs("opentelemetry.configuration._common", level="WARNING") as logs,
            ):
                create_logger_provider(config, global_attribute_limits=global_limits)
                self.assertIn("attribute_value_depth_limit is not yet supported", logs.output[0])

    def test_global_attribute_count_limit_used_when_no_per_signal_limits(self):
        global_limits = AttributeLimits(attribute_count_limit=42)
        provider = create_logger_provider(None, global_attribute_limits=global_limits)
        self.assertEqual(provider._log_record_limits.max_attributes, 42)
        self.assertEqual(provider._log_record_limits.max_log_record_attributes, 42)

    def test_global_attribute_value_length_limit_used_when_no_per_signal_limits(
        self,
    ):
        global_limits = AttributeLimits(attribute_value_length_limit=64)
        provider = create_logger_provider(None, global_attribute_limits=global_limits)
        self.assertEqual(provider._log_record_limits.max_attribute_length, 64)
        self.assertEqual(provider._log_record_limits.max_log_record_attribute_length, 64)

    def test_per_signal_limits_override_global(self):
        global_limits = AttributeLimits(attribute_count_limit=100, attribute_value_length_limit=200)
        config = LoggerProviderConfig(
            processors=[],
            limits=LogRecordLimitsConfig(
                attribute_count_limit=7,
                attribute_value_length_limit=16,
            ),
        )
        provider = create_logger_provider(config, global_attribute_limits=global_limits)
        self.assertEqual(provider._log_record_limits.max_attributes, 7)
        self.assertEqual(provider._log_record_limits.max_attribute_length, 16)
        self.assertEqual(provider._log_record_limits.max_log_record_attributes, 7)
        self.assertEqual(provider._log_record_limits.max_log_record_attribute_length, 16)


# Configurator tests access the SDK LoggerProvider private
# _apply_logger_configurator to assert the wired config takes effect.
# pylint: disable=protected-access
class TestLoggerConfigurator(unittest.TestCase):
    @staticmethod
    def _enabled(provider, name):
        return provider._apply_logger_configurator(InstrumentationScope(name)).is_enabled

    def test_no_configurator_leaves_loggers_enabled(self):
        provider = create_logger_provider(LoggerProviderConfig(processors=[]))
        self.assertTrue(self._enabled(provider, "any.scope"))

    def test_matching_glob_disables_logger(self):
        config = LoggerProviderConfig(
            processors=[],
            logger_configurator_development=LoggerConfiguratorConfig(
                default_config=LoggerConfigConfig(enabled=True),
                loggers=[
                    LoggerMatcherAndConfig(
                        name="noisy.*",
                        config=LoggerConfigConfig(enabled=False),
                    )
                ],
            ),
        )
        provider = create_logger_provider(config)
        self.assertFalse(self._enabled(provider, "noisy.http"))
        self.assertTrue(self._enabled(provider, "app.service"))

    def test_scope_patterns_treat_brackets_literally(self):
        for pattern in ("noisy.[bc]", "noisy.[bc]*"):
            with self.subTest(pattern=pattern):
                config = LoggerProviderConfig(
                    processors=[],
                    logger_configurator_development=LoggerConfiguratorConfig(
                        default_config=LoggerConfigConfig(enabled=True),
                        loggers=[
                            LoggerMatcherAndConfig(
                                name=pattern,
                                config=LoggerConfigConfig(enabled=False),
                            )
                        ],
                    ),
                )
                provider = create_logger_provider(config)
                self.assertFalse(self._enabled(provider, "noisy.[bc]"))
                self.assertTrue(self._enabled(provider, "noisy.b"))
                self.assertTrue(self._enabled(provider, "noisy.btail"))
                self.assertTrue(self._enabled(provider, "Noisy.[bc]"))
                self.assertEqual(self._enabled(provider, "noisy.[bc]tail"), pattern == "noisy.[bc]")

    def test_default_config_applies_to_unmatched_scopes(self):
        config = LoggerProviderConfig(
            processors=[],
            logger_configurator_development=LoggerConfiguratorConfig(
                default_config=LoggerConfigConfig(enabled=False),
                loggers=[
                    LoggerMatcherAndConfig(
                        name="keep.*",
                        config=LoggerConfigConfig(enabled=True),
                    )
                ],
            ),
        )
        provider = create_logger_provider(config)
        self.assertTrue(self._enabled(provider, "keep.me"))
        self.assertFalse(self._enabled(provider, "other"))

    def test_first_matching_rule_wins(self):
        config = LoggerProviderConfig(
            processors=[],
            logger_configurator_development=LoggerConfiguratorConfig(
                loggers=[
                    LoggerMatcherAndConfig(
                        name="a.*",
                        config=LoggerConfigConfig(enabled=False),
                    ),
                    LoggerMatcherAndConfig(
                        name="a.b",
                        config=LoggerConfigConfig(enabled=True),
                    ),
                ],
            ),
        )
        provider = create_logger_provider(config)
        self.assertFalse(self._enabled(provider, "a.b"))

    def test_absent_enabled_defaults_to_enabled(self):
        config = LoggerProviderConfig(
            processors=[],
            logger_configurator_development=LoggerConfiguratorConfig(
                default_config=LoggerConfigConfig(),
            ),
        )
        provider = create_logger_provider(config)
        self.assertTrue(self._enabled(provider, "any.scope"))

    def test_unsupported_minimum_severity_logs_warning(self):
        config = LoggerProviderConfig(
            processors=[],
            logger_configurator_development=LoggerConfiguratorConfig(
                default_config=LoggerConfigConfig(
                    enabled=True,
                    minimum_severity=SeverityNumber.warn,
                ),
            ),
        )
        with self.assertLogs(
            "opentelemetry.configuration._logger_provider",
            level="WARNING",
        ) as cm:
            create_logger_provider(config)
        self.assertTrue(
            any("minimum_severity" in msg for msg in cm.output),
            "Expected warning about unsupported minimum_severity",
        )
        self.assertFalse(
            any("trace_based" in msg for msg in cm.output),
            "Warning must not name trace_based when it is not set",
        )

    def test_unsupported_trace_based_logs_warning(self):
        config = LoggerProviderConfig(
            processors=[],
            logger_configurator_development=LoggerConfiguratorConfig(
                default_config=LoggerConfigConfig(
                    enabled=True,
                    trace_based=True,
                ),
            ),
        )
        with self.assertLogs(
            "opentelemetry.configuration._logger_provider",
            level="WARNING",
        ) as cm:
            create_logger_provider(config)
        self.assertTrue(
            any("trace_based" in msg for msg in cm.output),
            "Expected warning about unsupported trace_based",
        )
        self.assertFalse(
            any("minimum_severity" in msg for msg in cm.output),
            "Warning must not name minimum_severity when it is not set",
        )


class TestCreateLogRecordProcessorPlugin(unittest.TestCase):
    @staticmethod
    def _patch_entry_points(plugin_class):
        return patch(
            "opentelemetry.configuration._common.entry_points",
            return_value=[MagicMock(**{"load.return_value": plugin_class})],
        )

    @staticmethod
    def _processors(provider):
        return provider._multi_log_record_processor._log_record_processors

    def test_plugin_processor_loaded_via_entry_point(self):
        for plugin_config, expected_kwargs in (({"x": 1}, {"x": 1}), (None, {}), ({}, {})):
            with self.subTest(plugin_config=plugin_config):
                mock_processor = MagicMock(spec=LogRecordProcessor)
                mock_class = MagicMock(return_value=mock_processor)
                with self._patch_entry_points(mock_class) as mock_entry_points:
                    provider = create_logger_provider(
                        LoggerProviderConfig(
                            # pylint: disable=unexpected-keyword-arg
                            processors=[LogRecordProcessorConfig(my_processor=plugin_config)]
                        )
                    )
                mock_entry_points.assert_called_once_with(group="opentelemetry_logs_processor", name="my_processor")
                mock_class.assert_called_once_with(**expected_kwargs)
                self.assertEqual(self._processors(provider), (mock_processor,))

    def test_plugin_processor_from_parsed_dict(self):
        mock_processor = MagicMock(spec=LogRecordProcessor)
        constructors = MagicMock()
        constructors.provider.side_effect = LoggerProvider
        constructors.processor.return_value = mock_processor
        config = _dict_to_dataclass(
            {"processors": [{"my_processor": {"x": 1}}]},
            LoggerProviderConfig,
        )
        with (
            patch("opentelemetry.configuration._logger_provider.LoggerProvider", constructors.provider),
            self._patch_entry_points(constructors.processor),
        ):
            provider = create_logger_provider(config)
        self.addCleanup(provider.shutdown)
        self.assertEqual([name for name, _, _ in constructors.mock_calls], ["provider", "processor"])
        constructors.processor.assert_called_once_with(x=1)
        self.assertEqual(self._processors(provider), (mock_processor,))

    def test_event_to_span_event_bridge_is_builtin(self):
        for settings in (None, {}):
            with self.subTest(settings=settings):
                config = _dict_to_dataclass(
                    {"event_to_span_event_bridge/development": settings}, LogRecordProcessorConfig
                )
                with patch("opentelemetry.configuration._common.entry_points") as mock_entry_points:
                    processor = _create_log_record_processor(config)
                self.assertIsInstance(processor, EventToSpanEventBridgeLogRecordProcessor)
                mock_entry_points.assert_not_called()

    def test_duplicate_plugin_processor_entry_points_raise(self):
        factory = MagicMock(return_value=MagicMock(spec=LogRecordProcessor))
        entries = [
            MagicMock(value="plugin:Processor", dist=SimpleNamespace(name=package), **{"load.return_value": factory})
            for package in ("package-a", "package-b")
        ]
        config = _dict_to_dataclass({"my_processor": {}}, LogRecordProcessorConfig)
        with (
            patch("opentelemetry.configuration._common.entry_points", return_value=entries),
            self.assertRaisesRegex(
                ConfigurationError,
                "Multiple entry points.*my_processor.*opentelemetry_logs_processor.*package-a.*package-b",
            ),
        ):
            _create_log_record_processor(config)
        for entry in entries:
            entry.load.assert_not_called()

    def test_plugin_processor_order_preserved_with_builtin(self):
        mock_processor = MagicMock(spec=LogRecordProcessor)
        with self._patch_entry_points(MagicMock(return_value=mock_processor)):
            provider = create_logger_provider(
                LoggerProviderConfig(
                    processors=[
                        LogRecordProcessorConfig(
                            simple=SimpleLogRecordProcessorConfig(exporter=LogRecordExporterConfig(console={}))
                        ),
                        LogRecordProcessorConfig(event_to_span_event_bridge_development={}),
                        # pylint: disable=unexpected-keyword-arg
                        LogRecordProcessorConfig(my_processor={}),
                    ]
                )
            )
        procs = self._processors(provider)
        self.assertEqual(len(procs), 3)
        self.assertIsInstance(procs[0], SimpleLogRecordProcessor)
        self.assertIsInstance(procs[1], EventToSpanEventBridgeLogRecordProcessor)
        self.assertIs(procs[2], mock_processor)

    def test_unknown_plugin_processor_raises_configuration_error(self):
        with patch("opentelemetry.configuration._common.entry_points", return_value=[]):
            with self.assertRaises(ConfigurationError):
                _create_log_record_processor(
                    # pylint: disable=unexpected-keyword-arg
                    LogRecordProcessorConfig(no_such_processor={})
                )

    def test_plugin_returning_non_processor_raises_configuration_error(self):
        with self._patch_entry_points(MagicMock(return_value=ConsoleLogRecordExporter())):
            with self.assertRaises(ConfigurationError) as ctx:
                # pylint: disable=unexpected-keyword-arg
                _create_log_record_processor(LogRecordProcessorConfig(my_processor={}))
        self.assertIn("my_processor", str(ctx.exception))
        self.assertIn("ConsoleLogRecordExporter", str(ctx.exception))

    def test_plugin_processor_init_error_shuts_down_previous_processors(self):
        error = RuntimeError("boom")
        processor = MagicMock(spec=LogRecordProcessor)
        broken_processor = MagicMock(spec=LogRecordProcessor)
        broken_processor.shutdown.side_effect = RuntimeError("shutdown failed")
        factory = MagicMock(side_effect=[processor, broken_processor, error])
        config = _dict_to_dataclass({"processors": [{"my_processor": {}} for _ in range(3)]}, LoggerProviderConfig)
        with (
            self._patch_entry_points(factory),
            self.assertLogs("opentelemetry.configuration._common", level="ERROR") as logs,
        ):
            with self.assertRaises(RuntimeError) as ctx:
                create_logger_provider(config)
            self.assertIs(ctx.exception, error)
            processor.shutdown.assert_called_once()
            broken_processor.shutdown.assert_called_once()
        self.assertEqual(len(logs.records), 1)
        self.assertEqual(logs.records[0].getMessage(), "Cleanup callback failed.")
        self.assertIn("shutdown failed", logs.output[0])


if __name__ == "__main__":
    unittest.main()
