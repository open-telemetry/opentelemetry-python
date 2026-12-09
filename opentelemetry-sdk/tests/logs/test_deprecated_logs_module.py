# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import importlib
import pickle
import sys
import unittest
import warnings

import opentelemetry.sdk.logs
import opentelemetry.sdk.logs.export

_DEPRECATED_MODULES = (
    "opentelemetry.sdk._logs",
    "opentelemetry.sdk._logs.export",
)


def _unload_deprecated_modules() -> None:
    for name in _DEPRECATED_MODULES:
        sys.modules.pop(name, None)
    sys.modules["opentelemetry.sdk"].__dict__.pop("_logs", None)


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
                self.assertIn("opentelemetry.sdk.logs", message)
                self.assertIn("will be removed in a future release", message)

    def test_deprecation_warning_points_at_importer(self) -> None:
        # pylint: disable=import-outside-toplevel,unused-import,redefined-outer-name,import-error
        # Literal import statements are required here since importlib.import_module
        # would attribute the warning to importlib itself.
        with self.subTest(statement="import opentelemetry.sdk._logs"):
            _unload_deprecated_modules()
            with self.assertWarns(DeprecationWarning) as context:
                import opentelemetry.sdk._logs  # noqa: F401, PLC0415
            self.assertEqual(context.filename, __file__)

        with self.subTest(statement="from opentelemetry.sdk._logs import ..."):
            _unload_deprecated_modules()
            with self.assertWarns(DeprecationWarning) as context:
                from opentelemetry.sdk._logs import LoggerProvider  # noqa: F401, PLC0415
            self.assertEqual(context.filename, __file__)

        with self.subTest(statement="from opentelemetry.sdk._logs.export import ..."):
            _unload_deprecated_modules()
            with self.assertWarns(DeprecationWarning) as context:
                from opentelemetry.sdk._logs.export import (  # noqa: F401, PLC0415
                    BatchLogRecordProcessor,
                )
            self.assertEqual(context.filename, __file__)

    def test_new_module_does_not_emit_deprecation_warning(self) -> None:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            importlib.reload(opentelemetry.sdk.logs)
            importlib.reload(opentelemetry.sdk.logs.export)
        self.assertEqual(
            [w for w in caught if issubclass(w.category, DeprecationWarning)],
            [],
        )
        self.assertNotIn("opentelemetry.sdk._logs", sys.modules)

    def test_reexports_are_identical(self) -> None:
        with self.assertWarns(DeprecationWarning):
            deprecated = importlib.import_module("opentelemetry.sdk._logs")

        self.assertEqual(deprecated.__all__, opentelemetry.sdk.logs.__all__)
        for name in opentelemetry.sdk.logs.__all__:
            with self.subTest(name=name):
                self.assertIs(getattr(deprecated, name), getattr(opentelemetry.sdk.logs, name))

    def test_public_symbols_use_public_module(self) -> None:
        for module in (opentelemetry.sdk.logs, opentelemetry.sdk.logs.export):
            for name in module.__all__:
                with self.subTest(module=module.__name__, name=name):
                    symbol = getattr(module, name)
                    self.assertEqual(symbol.__module__, module.__name__)
                    self.assertIs(pickle.loads(pickle.dumps(symbol)), symbol)

        result = opentelemetry.sdk.logs.export.LogRecordExportResult.SUCCESS
        self.assertIs(pickle.loads(pickle.dumps(result)), result)

    def test_export_reexports_are_identical(self) -> None:
        with self.assertWarns(DeprecationWarning):
            deprecated = importlib.import_module("opentelemetry.sdk._logs.export")

        self.assertEqual(deprecated.__all__, opentelemetry.sdk.logs.export.__all__)
        for name in opentelemetry.sdk.logs.export.__all__:
            with self.subTest(name=name):
                self.assertIs(getattr(deprecated, name), getattr(opentelemetry.sdk.logs.export, name))
