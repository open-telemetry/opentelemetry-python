# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import importlib
import pickle
import sys
import unittest
import warnings
from unittest.mock import Mock

import opentelemetry.logs

_DEPRECATED_MODULES = (
    "opentelemetry._logs",
    "opentelemetry._logs.severity",
)


def _unload_deprecated_modules() -> None:
    for name in _DEPRECATED_MODULES:
        sys.modules.pop(name, None)
    sys.modules["opentelemetry"].__dict__.pop("_logs", None)


class TestDeprecatedLogsModule(unittest.TestCase):
    def setUp(self) -> None:
        _unload_deprecated_modules()

    def test_import_emits_deprecation_warning(self) -> None:
        for name in _DEPRECATED_MODULES:
            with self.subTest(module=name):
                _unload_deprecated_modules()
                with self.assertWarns(DeprecationWarning) as context:
                    importlib.import_module(name)
                message = str(context.warning)
                self.assertIn("opentelemetry.logs", message)
                self.assertIn("will be removed in a future release", message)

    def test_deprecation_warning_points_at_importer(self) -> None:
        # pylint: disable=import-outside-toplevel,unused-import,redefined-outer-name,import-error
        # Literal import statements are required here since importlib.import_module
        # would attribute the warning to importlib itself.
        with self.subTest(statement="import opentelemetry._logs"):
            _unload_deprecated_modules()
            with self.assertWarns(DeprecationWarning) as context:
                import opentelemetry._logs  # noqa: F401, PLC0415
            self.assertEqual(context.filename, __file__)

        with self.subTest(statement="from opentelemetry._logs import ..."):
            _unload_deprecated_modules()
            with self.assertWarns(DeprecationWarning) as context:
                from opentelemetry._logs import get_logger  # noqa: F401, PLC0415
            self.assertEqual(context.filename, __file__)

        with self.subTest(statement="from opentelemetry._logs.severity import ..."):
            _unload_deprecated_modules()
            with self.assertWarns(DeprecationWarning) as context:
                from opentelemetry._logs.severity import (  # noqa: F401, PLC0415
                    SeverityNumber,
                )
            self.assertEqual(context.filename, __file__)

    def test_new_module_does_not_emit_deprecation_warning(self) -> None:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            importlib.reload(opentelemetry.logs)
        self.assertEqual(
            [w for w in caught if issubclass(w.category, DeprecationWarning)],
            [],
        )
        self.assertNotIn("opentelemetry._logs", sys.modules)

    def test_reexports_are_identical(self) -> None:
        with self.assertWarns(DeprecationWarning):
            deprecated = importlib.import_module("opentelemetry._logs")

        self.assertEqual(deprecated.__all__, opentelemetry.logs.__all__)
        for name in opentelemetry.logs.__all__:
            if name == "get_logger":
                continue
            with self.subTest(name=name):
                self.assertIs(getattr(deprecated, name), getattr(opentelemetry.logs, name))

    def test_get_logger_accepts_legacy_arguments(self) -> None:
        with self.assertWarns(DeprecationWarning):
            deprecated = importlib.import_module("opentelemetry._logs")

        attributes = {"key": "value"}

        def assert_forwarded(provider: Mock, logger: object, version: str | None) -> None:
            provider.get_logger.assert_called_once_with(
                "my.module",
                version=version,
                schema_url="https://schema",
                attributes=attributes,
            )
            self.assertIs(logger, provider.get_logger.return_value)

        with self.subTest(case="keywords"):
            provider = Mock(spec=opentelemetry.logs.LoggerProvider)
            logger = deprecated.get_logger(
                instrumenting_module_name="my.module",
                instrumenting_library_version="1.0.0",
                logger_provider=provider,
                schema_url="https://schema",
                attributes=attributes,
            )
            assert_forwarded(provider, logger, "1.0.0")

        with self.subTest(case="positional"):
            provider = Mock(spec=opentelemetry.logs.LoggerProvider)
            logger = deprecated.get_logger(
                "my.module",
                "1.0.0",
                provider,
                "https://schema",
                attributes,
            )
            assert_forwarded(provider, logger, "1.0.0")

        with self.subTest(case="omitted version"):
            provider = Mock(spec=opentelemetry.logs.LoggerProvider)
            logger = deprecated.get_logger(
                instrumenting_module_name="my.module",
                logger_provider=provider,
                schema_url="https://schema",
                attributes=attributes,
            )
            assert_forwarded(provider, logger, None)

    def test_legacy_severity_reexports_public_enum(self) -> None:
        with self.assertWarns(DeprecationWarning):
            deprecated = importlib.import_module("opentelemetry._logs")

        severity = importlib.import_module("opentelemetry._logs.severity")
        self.assertIs(deprecated.severity, severity)
        self.assertIs(
            severity.SeverityNumber,
            opentelemetry.logs.SeverityNumber,
        )

    def test_loads_legacy_severity_pickle(self) -> None:
        # Protocol 0 pickle of SeverityNumber.INFO from before the move.
        legacy = b"copentelemetry._logs.severity\nSeverityNumber\n(I9\ntR."
        with self.assertWarns(DeprecationWarning):
            severity = pickle.loads(legacy)
        self.assertIs(severity, opentelemetry.logs.SeverityNumber.INFO)
