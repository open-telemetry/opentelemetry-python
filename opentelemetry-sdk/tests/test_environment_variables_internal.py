# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

from functools import partial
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
    # (kind, parse, default, raw value, expected parsed value)
    _PARSERS = (
        ("boolean", partial(parse_boolean_env_var, default=True), True, "false", False),
        ("integer", partial(parse_integer_env_var, default=7), 7, "3", 3),
        ("float", partial(parse_float_env_var, default=7.5), 7.5, "3.5", 3.5),
        ("enum", partial(parse_enum_env_var, choices=("gzip", "none"), default="none"), "none", "gzip", "gzip"),
        ("string", partial(parse_string_env_var, default="fallback"), "fallback", "value", "value"),
    )

    def test_unset_empty_and_blank_return_default_without_warning(self):
        for kind, parse, default, _, _ in self._PARSERS:
            for env in ({}, {"FIRST": ""}, {"FIRST": "   "}):
                with self.subTest(kind=kind, env=env):
                    with patch.dict("os.environ", env, clear=True):
                        with self.assertNoLogs(_LOGGER_NAME, level="WARNING"):
                            self.assertEqual(parse("FIRST"), default)

    @patch.dict("os.environ", {}, clear=True)
    def test_no_names_raises_without_warning(self):
        for kind, parse, _, _, _ in self._PARSERS:
            with self.subTest(kind=kind):
                with self.assertNoLogs(_LOGGER_NAME, level="WARNING"):
                    with self.assertRaises(ValueError):
                        parse()

    def test_first_set_name_wins(self):
        for kind, parse, _, raw_value, expected in self._PARSERS:
            with self.subTest(kind=kind):
                with patch.dict("os.environ", {"FIRST": raw_value, "SECOND": "garbage"}, clear=True):
                    with self.assertNoLogs(_LOGGER_NAME, level="WARNING"):
                        self.assertEqual(parse("FIRST", "SECOND"), expected)

    @patch.dict("os.environ", {}, clear=True)
    def test_optional_default_is_passed_through(self):
        optional_defaults = (
            ("integer", partial(parse_integer_env_var, "UNSET"), 3),
            ("float", partial(parse_float_env_var, "UNSET"), 3.5),
            ("enum", partial(parse_enum_env_var, "UNSET", choices=("gzip", "none")), "gzip"),
            ("string", partial(parse_string_env_var, "UNSET"), "value"),
        )
        for kind, parse, value in optional_defaults:
            for default in (value, None):
                with self.subTest(kind=kind, default=default):
                    self.assertEqual(parse(default=default), default)

    def test_empty_first_name_falls_through(self):
        for kind, parse, _, raw_value, expected in self._PARSERS:
            for first in ("", "  "):
                with self.subTest(kind=kind, first=first):
                    with patch.dict("os.environ", {"FIRST": first, "SECOND": raw_value}, clear=True):
                        self.assertEqual(parse("FIRST", "SECOND"), expected)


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
        for value, bounds, expected in (
            ("5", {}, 5),
            (" 5 ", {}, 5),
            ("0", {}, 0),
            ("2147483647", {}, 2147483647),
            ("-1", {"min_value": None}, -1),
            ("1", {"min_value": 1}, 1),
            ("10", {"max_value": 10}, 10),
            ("0", {"max_value": 10}, 0),
            ("-1", {"min_value": -1}, -1),
        ):
            with self.subTest(value=value, bounds=bounds):
                with patch.dict("os.environ", {"TEST_INT": value}, clear=True):
                    with self.assertNoLogs(_LOGGER_NAME, level="WARNING"):
                        self.assertEqual(parse_integer_env_var("TEST_INT", **bounds), expected)

    def test_invalid_value_warns_and_falls_through(self):
        for value, bounds in (
            ("-1", {}),
            ("1.5", {}),
            ("abc", {}),
            ("abc", {"min_value": None}),
            ("0", {"min_value": 1}),
            ("11", {"max_value": 10}),
            ("-1", {"max_value": 10}),
            ("-2", {"min_value": -1}),
        ):
            with self.subTest(value=value, bounds=bounds):
                with patch.dict("os.environ", {"SIGNAL": value, "GENERIC": "9"}, clear=True):
                    with self.assertLogs(_LOGGER_NAME, level="WARNING") as logs:
                        self.assertEqual(parse_integer_env_var("SIGNAL", "GENERIC", **bounds), 9)
                    self.assertIn("SIGNAL", logs.records[0].getMessage())

                with patch.dict("os.environ", {"SIGNAL": value}, clear=True):
                    with self.assertLogs(_LOGGER_NAME, level="WARNING"):
                        self.assertEqual(parse_integer_env_var("SIGNAL", default=4, **bounds), 4)
                        self.assertIsNone(parse_integer_env_var("SIGNAL", **bounds))


class TestParseFloatEnvVar(TestCase):
    def test_valid_values(self):
        for value, bounds, expected in (
            ("0.5", {}, 0.5),
            (" 10 ", {}, 10.0),
            ("1e3", {}, 1000.0),
            ("0", {}, 0.0),
            ("-0.5", {"min_value": None}, -0.5),
            ("1.0", {"max_value": 1.0}, 1.0),
            ("-0.5", {"min_value": -1.0}, -0.5),
            ("-1.0", {"min_value": -1.0}, -1.0),
        ):
            with self.subTest(value=value, bounds=bounds):
                with patch.dict("os.environ", {"TEST_FLOAT": value}, clear=True):
                    with self.assertNoLogs(_LOGGER_NAME, level="WARNING"):
                        self.assertEqual(parse_float_env_var("TEST_FLOAT", **bounds), expected)

    def test_invalid_value_warns_and_falls_through(self):
        for value, bounds in (
            ("-1", {}),
            ("nan", {}),
            ("inf", {}),
            ("x", {}),
            ("nan", {"min_value": None}),
            ("-inf", {"min_value": None}),
            ("x", {"min_value": None}),
            ("1.5", {"max_value": 1.0}),
            ("-0.5", {"max_value": 1.0}),
            ("-1.5", {"min_value": -1.0}),
        ):
            with self.subTest(value=value, bounds=bounds):
                with patch.dict("os.environ", {"SIGNAL": value, "GENERIC": "0.25"}, clear=True):
                    with self.assertLogs(_LOGGER_NAME, level="WARNING") as logs:
                        self.assertEqual(parse_float_env_var("SIGNAL", "GENERIC", **bounds), 0.25)
                    self.assertIn("SIGNAL", logs.records[0].getMessage())

                with patch.dict("os.environ", {"SIGNAL": value}, clear=True):
                    with self.assertLogs(_LOGGER_NAME, level="WARNING"):
                        self.assertEqual(parse_float_env_var("SIGNAL", default=0.75, **bounds), 0.75)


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
    def test_returns_unstripped_value_in_priority_order(self):
        self.assertEqual(parse_string_env_var("SIGNAL", "GENERIC"), "  /path/to/ca.pem  ")
        self.assertEqual(parse_string_env_var("MISSING", "GENERIC"), "/other.pem")
        self.assertIsNone(parse_string_env_var("MISSING"))

    def test_whitespace_only_value_is_treated_as_unset(self):
        for blank in (" ", "\t\n"):
            with self.subTest(blank=blank):
                with patch.dict("os.environ", {"SIGNAL": blank, "GENERIC": " /other.pem "}, clear=True):
                    with self.assertNoLogs(_LOGGER_NAME, level="WARNING"):
                        self.assertEqual(parse_string_env_var("SIGNAL", "GENERIC"), " /other.pem ")
                        self.assertEqual(parse_string_env_var("SIGNAL", default="fallback"), "fallback")
                        self.assertIsNone(parse_string_env_var("SIGNAL"))
