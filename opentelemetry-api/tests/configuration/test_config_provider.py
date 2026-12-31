# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import unittest
from unittest.mock import patch

from opentelemetry._configuration import (
    ConfigProperties,
    ConfigProvider,
    NoOpConfigProvider,
    get_config_provider,
    set_config_provider,
)
from opentelemetry._configuration import _internal as config_provider_module
from opentelemetry.util._once import Once


class TestConfigPropertiesScalars(unittest.TestCase):
    def setUp(self):
        self.props = ConfigProperties(
            {
                "name": "service",
                "flag": True,
                "count": 5,
                "ratio": 0.25,
                "whole": 3,
            }
        )

    def test_get_string(self):
        self.assertEqual(self.props.get_string("name"), "service")

    def test_get_string_missing_returns_none(self):
        self.assertIsNone(self.props.get_string("nope"))

    def test_get_string_wrong_type_returns_none(self):
        self.assertIsNone(self.props.get_string("count"))

    def test_get_bool(self):
        self.assertIs(self.props.get_bool("flag"), True)

    def test_get_bool_wrong_type_returns_none(self):
        self.assertIsNone(self.props.get_bool("count"))

    def test_get_int(self):
        self.assertEqual(self.props.get_int("count"), 5)

    def test_get_int_rejects_bool(self):
        self.assertIsNone(self.props.get_int("flag"))

    def test_get_int_wrong_type_returns_none(self):
        self.assertIsNone(self.props.get_int("name"))

    def test_get_float(self):
        self.assertEqual(self.props.get_float("ratio"), 0.25)

    def test_get_float_widens_int(self):
        result = self.props.get_float("whole")
        self.assertIsInstance(result, float)
        self.assertEqual(result, 3.0)

    def test_get_float_rejects_bool(self):
        self.assertIsNone(self.props.get_float("flag"))

    def test_keys(self):
        self.assertEqual(
            self.props.keys(),
            {"name", "flag", "count", "ratio", "whole"},
        )

    def test_keys_returns_set(self):
        self.assertIsInstance(self.props.keys(), set)

    def test_contains(self):
        self.assertIn("name", self.props)
        self.assertNotIn("nope", self.props)

    def test_present_null_distinguishable_from_absent(self):
        props = ConfigProperties({"endpoint": None})
        # Both getters return None, so the caller uses membership or keys() to
        # tell "present with a null value" from "not set".
        self.assertIsNone(props.get_string("endpoint"))
        self.assertIsNone(props.get_string("absent"))
        self.assertIn("endpoint", props)
        self.assertNotIn("absent", props)
        self.assertEqual(props.keys(), {"endpoint"})


class TestConfigPropertiesTypeMismatch(unittest.TestCase):
    @patch("opentelemetry._configuration._internal._logger")
    def test_present_wrong_type_logs_warning(self, mock_logger):
        props = ConfigProperties({"count": "not-a-number"})
        self.assertIsNone(props.get_int("count"))
        mock_logger.warning.assert_called_once()

    @patch("opentelemetry._configuration._internal._logger")
    def test_missing_key_does_not_log(self, mock_logger):
        props = ConfigProperties({})
        self.assertIsNone(props.get_int("count"))
        mock_logger.warning.assert_not_called()

    @patch("opentelemetry._configuration._internal._logger")
    def test_get_int_rejecting_bool_logs(self, mock_logger):
        props = ConfigProperties({"count": True})
        self.assertIsNone(props.get_int("count"))
        mock_logger.warning.assert_called_once()


class TestConfigPropertiesStructured(unittest.TestCase):
    def test_get_config_returns_sub_view(self):
        props = ConfigProperties({"peer": {"host": "localhost", "port": 8080}})
        sub = props.get_config("peer")
        assert sub is not None
        self.assertIsInstance(sub, ConfigProperties)
        self.assertEqual(sub.get_string("host"), "localhost")
        self.assertEqual(sub.get_int("port"), 8080)

    def test_get_config_missing_returns_none(self):
        self.assertIsNone(ConfigProperties({}).get_config("peer"))

    def test_get_config_non_mapping_returns_none(self):
        self.assertIsNone(ConfigProperties({"peer": 5}).get_config("peer"))

    def test_get_config_list(self):
        props = ConfigProperties({"servers": [{"host": "a"}, {"host": "b"}]})
        result = props.get_config_list("servers")
        assert result is not None
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0].get_string("host"), "a")
        self.assertEqual(result[1].get_string("host"), "b")

    def test_get_config_list_missing_returns_none(self):
        self.assertIsNone(ConfigProperties({}).get_config_list("servers"))

    def test_get_config_list_accepts_empty_mapping_element(self):
        props = ConfigProperties({"servers": [{}, {"host": "a"}]})
        result = props.get_config_list("servers")
        assert result is not None
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0].keys(), set())
        self.assertEqual(result[1].get_string("host"), "a")

    @patch("opentelemetry._configuration._internal._logger")
    def test_get_config_list_null_element_logs_and_returns_none(self, mock_logger):
        props = ConfigProperties({"servers": [{"host": "a"}, None]})
        self.assertIsNone(props.get_config_list("servers"))
        mock_logger.warning.assert_called_once()
        # The warning names the offending element, not the whole list.
        self.assertIn("servers[1]", mock_logger.warning.call_args.args)

    @patch("opentelemetry._configuration._internal._logger")
    def test_get_config_list_scalar_element_logs_and_returns_none(self, mock_logger):
        props = ConfigProperties({"servers": [5]})
        self.assertIsNone(props.get_config_list("servers"))
        mock_logger.warning.assert_called_once()
        self.assertIn("servers[0]", mock_logger.warning.call_args.args)

    def test_scalar_lists_distinguish_empty_from_incompatible(self):
        props = ConfigProperties({"empty": [], "incompatible": [{"key": "value"}]})
        for getter in (props.get_string_list, props.get_bool_list, props.get_int_list, props.get_float_list):
            with self.subTest(getter=getter.__name__):
                self.assertEqual(getter("empty"), [])
                self.assertIsNone(getter("incompatible"))

    def test_get_int_list_without_matching_scalars_returns_none(self):
        props = ConfigProperties({"nums": [True, "1", 2.5]})
        self.assertIsNone(props.get_int_list("nums"))

    def test_get_string_list_drops_non_matching(self):
        props = ConfigProperties({"names": ["a", "b", 3]})
        # Non-matching element (3) dropped.
        self.assertEqual(props.get_string_list("names"), ["a", "b"])

    def test_get_int_list_drops_bool(self):
        props = ConfigProperties({"nums": [1, 2, True]})
        self.assertEqual(props.get_int_list("nums"), [1, 2])

    def test_get_float_list_widens_int(self):
        props = ConfigProperties({"nums": [1, "x", 2.5]})
        self.assertEqual(props.get_float_list("nums"), [1.0, 2.5])

    def test_get_bool_list(self):
        props = ConfigProperties({"flags": [True, False, "x"]})
        self.assertEqual(props.get_bool_list("flags"), [True, False])

    def test_get_string_list_missing_returns_none(self):
        self.assertIsNone(ConfigProperties({}).get_string_list("x"))

    @patch("opentelemetry._configuration._internal._logger")
    def test_get_string_list_non_sequence_logs_and_returns_none(self, mock_logger):
        props = ConfigProperties({"names": "not-a-list"})
        self.assertIsNone(props.get_string_list("names"))
        mock_logger.warning.assert_called_once()


class TestConfigProvider(unittest.TestCase):
    def test_instrumentation_sections(self):
        root = ConfigProperties(
            {
                "python": {"example": {"enabled": False}},
                "general": {"stability_opt_in_list": "http"},
            }
        )
        provider = ConfigProvider(root)

        self.assertIs(provider.get_instrumentation_config(), root)
        self.assertIs(provider.get_instrumentation_config("example").get_bool("enabled"), False)
        self.assertEqual(provider.get_general_instrumentation_config().get_string("stability_opt_in_list"), "http")
        self.assertEqual(provider.get_instrumentation_config("missing").keys(), set())

    def test_missing_sections_return_empty_properties(self):
        provider = NoOpConfigProvider()
        self.assertEqual(provider.get_instrumentation_config("example").keys(), set())
        self.assertEqual(provider.get_general_instrumentation_config().keys(), set())


class TestGlobalConfigProvider(unittest.TestCase):
    def setUp(self):
        # Reset the module global and its set-once guard before each test.
        # pylint: disable=protected-access
        config_provider_module._CONFIG_PROVIDER = NoOpConfigProvider()
        config_provider_module._CONFIG_PROVIDER_SET_ONCE = Once()

    def test_get_returns_noop_when_unset(self):
        provider = get_config_provider()
        self.assertIsInstance(provider, NoOpConfigProvider)
        self.assertEqual(provider.get_instrumentation_config().keys(), set())

    def test_early_provider_stays_empty_after_registration(self):
        early = get_config_provider()
        provider = ConfigProvider(ConfigProperties({"k": "v"}))
        set_config_provider(provider)

        self.assertEqual(early.get_instrumentation_config().keys(), set())
        self.assertIs(get_config_provider(), provider)

    def test_registering_default_provider_is_safe(self):
        set_config_provider(get_config_provider())
        self.assertEqual(get_config_provider().get_instrumentation_config().keys(), set())

    def test_set_and_get(self):
        provider = ConfigProvider(ConfigProperties({"k": "v"}))
        set_config_provider(provider)
        self.assertIs(get_config_provider(), provider)
        self.assertEqual(
            get_config_provider().get_instrumentation_config().get_string("k"),
            "v",
        )

    @patch("opentelemetry._configuration._internal._logger")
    def test_set_is_once_only(self, mock_logger):
        first = ConfigProvider(ConfigProperties({"k": "first"}))
        second = ConfigProvider(ConfigProperties({"k": "second"}))
        set_config_provider(first)
        set_config_provider(second)
        # The second set is ignored and a warning is logged, matching
        # set_tracer_provider semantics.
        self.assertIs(get_config_provider(), first)
        mock_logger.warning.assert_called_once_with("Overriding of current ConfigProvider is not allowed")
