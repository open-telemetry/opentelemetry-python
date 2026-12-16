# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

from unittest import TestCase
from unittest.mock import patch

from opentelemetry.sdk.environment_variables import (
    parse_boolean_env_var,
    parse_enum_env_var,
    parse_float_env_var,
    parse_integer_env_var,
    parse_string_env_var,
)

_LOGGER_NAME = "opentelemetry.sdk.environment_variables._internal"


class TestParseEnvVarCommon(TestCase):
    _PARSERS = (
        ("boolean", lambda *names: parse_boolean_env_var(*names, default=True), True, "false"),
        ("integer", lambda *names: parse_integer_env_var(*names, default=7), 7, "3"),
        ("float", lambda *names: parse_float_env_var(*names, default=7.5), 7.5, "3.5"),
        (
            "enum",
            lambda *names: parse_enum_env_var(*names, choices=("gzip", "none"), default="none"),
            "none",
            "gzip",
        ),
        ("string", lambda *names: parse_string_env_var(*names, default="fallback"), "fallback", "value"),
    )

    def test_unset_empty_and_blank_return_default_without_warning(self):
        for kind, parse, default, _ in self._PARSERS:
            for env in ({}, {"FIRST": ""}, {"FIRST": "   "}):
                with self.subTest(kind=kind, env=env):
                    with patch.dict("os.environ", env, clear=True):
                        with self.assertNoLogs(_LOGGER_NAME, level="WARNING"):
                            self.assertEqual(parse("FIRST"), default)

    @patch.dict("os.environ", {}, clear=True)
    def test_no_names_raises_without_warning(self):
        for kind, parse, _, _ in self._PARSERS:
            with self.subTest(kind=kind):
                with self.assertNoLogs(_LOGGER_NAME, level="WARNING"):
                    with self.assertRaises(ValueError):
                        parse()

    def test_first_set_name_wins(self):
        for kind, parse, _, valid in self._PARSERS:
            with self.subTest(kind=kind):
                with patch.dict("os.environ", {"FIRST": valid, "SECOND": "garbage"}, clear=True):
                    with self.assertNoLogs(_LOGGER_NAME, level="WARNING"):
                        self.assertEqual(parse("FIRST", "SECOND"), parse("FIRST"))

    @patch.dict("os.environ", {}, clear=True)
    def test_optional_default_is_passed_through(self):
        optional_defaults = (
            ("integer", lambda default: parse_integer_env_var("UNSET", default=default), 3),
            ("float", lambda default: parse_float_env_var("UNSET", default=default), 3.5),
            (
                "enum",
                lambda default: parse_enum_env_var("UNSET", choices=("gzip", "none"), default=default),
                "gzip",
            ),
            ("string", lambda default: parse_string_env_var("UNSET", default=default), "value"),
        )
        for kind, parse, value in optional_defaults:
            for default in (value, None):
                with self.subTest(kind=kind, default=default):
                    self.assertEqual(parse(default), default)

    def test_empty_first_name_falls_through(self):
        for kind, parse, default, valid in self._PARSERS:
            for first in ("", "  "):
                with self.subTest(kind=kind, first=first):
                    with patch.dict("os.environ", {"FIRST": first, "SECOND": valid}, clear=True):
                        result = parse("FIRST", "SECOND")
                        self.assertNotEqual(result, default)
                        self.assertEqual(result, parse("SECOND"))


class TestParseBooleanEnvVar(TestCase):
    def test_valid_values(self):
        for value, expected in (
            ("true", True),
            ("TRUE", True),
            (" TrUe ", True),
            ("false", False),
            (" FaLsE ", False),
        ):
            with self.subTest(value=value):
                with patch.dict("os.environ", {"TEST_BOOL": value}, clear=True):
                    with self.assertNoLogs(_LOGGER_NAME, level="WARNING"):
                        self.assertEqual(parse_boolean_env_var("TEST_BOOL", default=not expected), expected)

    def test_invalid_value_warns_and_returns_false(self):
        for value in ("yes", "1", "on"):
            for default in (False, True):
                with self.subTest(value=value, default=default):
                    with patch.dict("os.environ", {"TEST_BOOL": value}, clear=True):
                        with self.assertLogs(_LOGGER_NAME, level="WARNING") as logs:
                            self.assertFalse(parse_boolean_env_var("TEST_BOOL", default=default))
                        self.assertIn("TEST_BOOL", logs.records[0].getMessage())

    @patch.dict("os.environ", {"SIGNAL": "garbage", "GENERIC": "true"}, clear=True)
    def test_invalid_value_stops_lookup(self):
        with self.assertLogs(_LOGGER_NAME, level="WARNING"):
            self.assertFalse(parse_boolean_env_var("SIGNAL", "GENERIC"))

    @patch.dict("os.environ", {"SIGNAL": "false", "GENERIC": "true"}, clear=True)
    def test_explicit_false_overrides_later_name(self):
        self.assertFalse(parse_boolean_env_var("SIGNAL", "GENERIC"))


class TestParseIntegerEnvVar(TestCase):
    def test_valid_values(self):
        for value, signed, expected in (
            ("5", False, 5),
            (" 5 ", False, 5),
            ("0", False, 0),
            ("2147483647", False, 2147483647),
            ("-1", True, -1),
            ("5", True, 5),
        ):
            with self.subTest(value=value, signed=signed):
                with patch.dict("os.environ", {"TEST_INT": value}, clear=True):
                    with self.assertNoLogs(_LOGGER_NAME, level="WARNING"):
                        self.assertEqual(parse_integer_env_var("TEST_INT", signed=signed), expected)

    def test_invalid_value_warns_and_falls_through(self):
        for value, signed in (
            ("-1", False),
            ("1.5", False),
            ("abc", False),
            ("1.5", True),
            ("abc", True),
        ):
            with self.subTest(value=value, signed=signed):
                with patch.dict("os.environ", {"SIGNAL": value, "GENERIC": "9"}, clear=True):
                    with self.assertLogs(_LOGGER_NAME, level="WARNING") as logs:
                        self.assertEqual(parse_integer_env_var("SIGNAL", "GENERIC", signed=signed), 9)
                    self.assertIn("SIGNAL", logs.records[0].getMessage())

                with patch.dict("os.environ", {"SIGNAL": value}, clear=True):
                    with self.assertLogs(_LOGGER_NAME, level="WARNING"):
                        self.assertEqual(parse_integer_env_var("SIGNAL", default=4, signed=signed), 4)
                        self.assertIsNone(parse_integer_env_var("SIGNAL", signed=signed))


class TestParseFloatEnvVar(TestCase):
    def test_valid_values(self):
        for value, signed, expected in (
            ("0.5", False, 0.5),
            (" 10 ", False, 10.0),
            ("1e3", False, 1000.0),
            ("-0.5", True, -0.5),
        ):
            with self.subTest(value=value, signed=signed):
                with patch.dict("os.environ", {"TEST_FLOAT": value}, clear=True):
                    with self.assertNoLogs(_LOGGER_NAME, level="WARNING"):
                        self.assertEqual(parse_float_env_var("TEST_FLOAT", signed=signed), expected)

    def test_invalid_value_warns_and_falls_through(self):
        for value, signed in (
            ("-1", False),
            ("nan", False),
            ("inf", False),
            ("x", False),
            ("nan", True),
            ("-inf", True),
            ("x", True),
        ):
            with self.subTest(value=value, signed=signed):
                with patch.dict("os.environ", {"SIGNAL": value, "GENERIC": "2.5"}, clear=True):
                    with self.assertLogs(_LOGGER_NAME, level="WARNING") as logs:
                        self.assertEqual(parse_float_env_var("SIGNAL", "GENERIC", signed=signed), 2.5)
                    self.assertIn("SIGNAL", logs.records[0].getMessage())

                with patch.dict("os.environ", {"SIGNAL": value}, clear=True):
                    with self.assertLogs(_LOGGER_NAME, level="WARNING"):
                        self.assertEqual(parse_float_env_var("SIGNAL", default=1.0, signed=signed), 1.0)


class TestParseEnumEnvVar(TestCase):
    def test_matches_case_insensitively_and_returns_canonical_choice(self):
        for value, expected in (
            ("gzip", "gzip"),
            ("GZIP", "gzip"),
            (" GzIp ", "gzip"),
            ("http/JSON", "http/json"),
        ):
            with self.subTest(value=value):
                with patch.dict("os.environ", {"TEST_ENUM": value}, clear=True):
                    self.assertEqual(
                        parse_enum_env_var("TEST_ENUM", choices=("gzip", "none", "http/json")),
                        expected,
                    )

    @patch.dict("os.environ", {"SIGNAL": "brotli", "GENERIC": "GZIP"}, clear=True)
    def test_unknown_value_warns_and_falls_through(self):
        with self.assertLogs(_LOGGER_NAME, level="WARNING") as logs:
            self.assertEqual(
                parse_enum_env_var("SIGNAL", "GENERIC", choices=("gzip", "none"), default="none"),
                "gzip",
            )
        self.assertIn("SIGNAL", logs.records[0].getMessage())

    @patch.dict("os.environ", {"SIGNAL": "brotli"}, clear=True)
    def test_unknown_value_returns_default(self):
        with self.assertLogs(_LOGGER_NAME, level="WARNING"):
            self.assertEqual(
                parse_enum_env_var("SIGNAL", choices=("gzip", "none"), default="none"),
                "none",
            )


class TestParseStringEnvVar(TestCase):
    @patch.dict("os.environ", {"SIGNAL": "  /path/to/ca.pem  ", "GENERIC": "/other.pem"}, clear=True)
    def test_returns_stripped_value_in_priority_order(self):
        self.assertEqual(parse_string_env_var("SIGNAL", "GENERIC"), "/path/to/ca.pem")
        self.assertEqual(parse_string_env_var("MISSING", "GENERIC"), "/other.pem")
        self.assertIsNone(parse_string_env_var("MISSING"))
