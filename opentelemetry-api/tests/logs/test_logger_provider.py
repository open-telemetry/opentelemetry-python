# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

# type:ignore
import unittest
from unittest.mock import Mock, patch

import opentelemetry.logs._internal as logs_internal
from opentelemetry.environment_variables import OTEL_PYTHON_LOGGER_PROVIDER
from opentelemetry.logs import (
    get_logger,
    get_logger_provider,
    set_logger_provider,
)
from opentelemetry.test.globals_test import reset_logging_globals


class TestGlobals(unittest.TestCase):
    def setUp(self):
        super().tearDown()
        reset_logging_globals()

    def tearDown(self):
        super().tearDown()
        reset_logging_globals()

    def test_set_logger_provider(self):
        lp_mock = Mock()
        # pylint: disable=protected-access
        self.assertIsNone(logs_internal._LOGGER_PROVIDER)
        set_logger_provider(lp_mock)
        self.assertIs(logs_internal._LOGGER_PROVIDER, lp_mock)
        self.assertIs(get_logger_provider(), lp_mock)

    def test_get_logger_params_and_defaults(self):
        lp_mock = Mock()
        logger = get_logger("test-logger", logger_provider=lp_mock)
        self.assertIs(logger, lp_mock.get_logger.return_value)
        lp_mock.get_logger.assert_called_once_with(
            "test-logger",
            version=None,
            schema_url=None,
            attributes=None,
        )
        lp_mock.reset_mock()
        logger = get_logger(
            name="test-logger",
            version="1.0.0",
            schema_url="https://opentelemetry.io/schemas/1.11.0",
            attributes={"key": "val"},
            logger_provider=lp_mock,
        )
        self.assertIs(logger, lp_mock.get_logger.return_value)
        lp_mock.get_logger.assert_called_once_with(
            "test-logger",
            version="1.0.0",
            schema_url="https://opentelemetry.io/schemas/1.11.0",
            attributes={"key": "val"},
        )

    def test_get_logger_legacy_kwargs(self):
        lp_mock = Mock()
        with self.assertWarns(DeprecationWarning):
            logger = get_logger(
                instrumenting_module_name="my.module",
                instrumenting_library_version="1.0.0",
                logger_provider=lp_mock,
            )
        self.assertIs(logger, lp_mock.get_logger.return_value)
        lp_mock.get_logger.assert_called_once_with(
            "my.module",
            version="1.0.0",
            schema_url=None,
            attributes=None,
        )
        with self.assertRaises(TypeError):
            get_logger(logger_provider=lp_mock)
        with self.assertRaises(TypeError):
            get_logger("a", instrumenting_module_name="b", logger_provider=lp_mock)
        with self.assertRaises(TypeError):
            get_logger("a", "1.0", instrumenting_library_version="2.0", logger_provider=lp_mock)

    def test_get_logger_provider(self):
        # pylint: disable=protected-access
        self.assertIsNone(logs_internal._LOGGER_PROVIDER)

        self.assertIsInstance(get_logger_provider(), logs_internal.ProxyLoggerProvider)

        logs_internal._LOGGER_PROVIDER = None

        with (
            patch.dict(
                "os.environ",
                {OTEL_PYTHON_LOGGER_PROVIDER: "test_logger_provider"},
            ),
            patch("opentelemetry.logs._internal._load_provider", Mock()),
        ):
            with patch(
                "opentelemetry.logs._internal.cast",
                Mock(return_value="test_logger_provider"),
            ):
                self.assertEqual(get_logger_provider(), "test_logger_provider")
