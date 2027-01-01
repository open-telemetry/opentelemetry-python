# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

# type: ignore

import copy
import enum
import logging
import threading
import unittest
import unittest.mock
from enum import Enum
from types import MappingProxyType

from opentelemetry.attributes import (
    BoundedAttributes,
    _clean_attribute_value,
)


class _NoStrNoReprObject:
    def __init__(self):
        pass


class _StrEnum(str, enum.Enum):
    VALUE = "hello"


class _IntEnum(enum.IntEnum):
    VALUE = 1


class _Bytes(bytes):
    pass


class TestBoundedAttributes(unittest.TestCase):
    # pylint: disable=consider-using-dict-items,too-many-public-methods
    base = {
        "name": "Firulais",
        "age": 7,
        "weight": 13,
        "vaccinated": True,
    }

    def test_clean_attribute_value_with_various_params(self):
        # A python object that isn't a primitive and has no string/repr method is converted to None.
        with self.assertLogs("opentelemetry", level="WARNING") as cm:
            self.assertEqual(
                _clean_attribute_value(_NoStrNoReprObject(), None),
                None,
            )
        self.assertEqual(len(cm.output), 1)
        self.assertIn("Expected one of bool, str, None, bytes, int, float", cm.output[0])

        valid_primitive_sequence = [1, 2.2, None, "cookie"]
        self.assertEqual(
            _clean_attribute_value(valid_primitive_sequence, None),
            tuple(valid_primitive_sequence),
        )
        for valid_primitive in valid_primitive_sequence:
            self.assertEqual(_clean_attribute_value(valid_primitive, None), valid_primitive)

        # Byte array is not truncated when length <= limit.
        self.assertEqual(_clean_attribute_value(b"hello", 5), b"hello")
        self.assertEqual(_clean_attribute_value(b"hello", None), b"hello")

        with self.assertLogs("opentelemetry", level="WARNING") as cm:
            # Byte array is truncated.
            self.assertEqual(_clean_attribute_value(b"hello", 4), b"hell")
        self.assertEqual(len(cm.output), 1)
        self.assertIn("Byte array attribute value exceeds max length", cm.output[0])

        with self.assertLogs("opentelemetry", level="WARNING") as cm:
            # Mutable bytearray is truncated and converted to immutable bytes.
            cleaned_bytearray = _clean_attribute_value(bytearray(b"hello"), 4)
            self.assertEqual(cleaned_bytearray, b"hell")
            self.assertIsInstance(cleaned_bytearray, bytes)
        self.assertEqual(len(cm.output), 1)
        self.assertIn("Byte array attribute value exceeds max length", cm.output[0])

        with self.assertLogs("opentelemetry", level="WARNING") as cm:
            # String is truncated.
            self.assertEqual(_clean_attribute_value("a" * 1000, 5), "aaaaa")
        self.assertEqual(len(cm.output), 1)
        self.assertIn("String attribute value exceeds max length", cm.output[0])

        # Sequence of different types of values. List converted to tuple.
        self.assertEqual(
            _clean_attribute_value(["a", 2, _NoStrNoReprObject(), None, b"\xff"], None),
            ("a", 2, None, None, b"\xff"),
        )

        # non-str key in map... will be converted to string
        with self.assertLogs("opentelemetry", level="WARNING") as cm:
            self.assertEqual(_clean_attribute_value({2.2: 4.4}, None), {"2.2": 4.4})
        self.assertEqual(len(cm.output), 1)
        self.assertIn(
            "Invalid type",
            cm.output[0],
        )

        # Mapping of values..
        # Non string key without a string conversion method is dropped.
        self.assertEqual(
            _clean_attribute_value(
                {
                    "a": 1,
                    _NoStrNoReprObject(): 2,
                    "c": 3,
                    "d": [2, 3],
                    "bytes": b"\xff",
                },
                None,
            ),
            {"a": 1, "c": 3, "d": (2, 3), "bytes": b"\xff"},
        )

    def test_clean_attribute_value_subclasses(self):
        for value in (_StrEnum.VALUE, _IntEnum.VALUE, _Bytes(b"hello")):
            with self.subTest(value=value):
                self.assertIs(_clean_attribute_value(value, 5), value)

        for value, expected in (
            (_StrEnum.VALUE, "hell"),
            (_Bytes(b"hello"), b"hell"),
            (bytearray(b"hello"), b"hell"),
        ):
            with self.subTest(value=value, truncated=True):
                with self.assertLogs("opentelemetry", level="WARNING") as cm:
                    cleaned = _clean_attribute_value(value, 4)
                self.assertEqual(cleaned, expected)
                self.assertIs(type(cleaned), type(expected))
                self.assertEqual(len(cm.output), 1)

    def test_same_key_value_overwritten(self):
        bdict = BoundedAttributes(1, {"name": "Firulais"}, immutable=False)
        self.assertEqual(bdict["name"], "Firulais")
        self.assertEqual(bdict.dropped, 0)
        bdict["name"] = "Bruno"
        self.assertEqual(bdict["name"], "Bruno")
        self.assertEqual(bdict.dropped, 0)

    def test_invalid_key_not_used(self):
        bdict = BoundedAttributes(50, {}, immutable=False)
        with self.assertLogs("opentelemetry", level="WARNING") as cm:
            bdict[1] = 2
        self.assertEqual(len(cm.output), 1)
        self.assertIn("invalid key", cm.output[0])
        self.assertNotIn(1, bdict)
        self.assertEqual(bdict.dropped, 1)

    def test_initial_attribute_keys_validated(self):
        with self.assertLogs("opentelemetry", level="WARNING"):
            bdict = BoundedAttributes(attributes={"": 1, _NoStrNoReprObject(): 2, 3: 4, "3": 5, "key": 6})

        self.assertEqual(dict(bdict), {"3": 5, "key": 6})
        # The empty key, the key without a string representation and the overwritten "3".
        self.assertEqual(bdict.dropped, 3)

    def test_maxlen_reached(self):
        bdict = BoundedAttributes(1, {"first": "value"}, immutable=False)
        with self.assertLogs("opentelemetry", level="WARNING") as cm:
            bdict["second"] = "another"
        self.assertIn("Attributes dict is full. Dropping new", cm.output[0])
        self.assertEqual(bdict["first"], "value")
        self.assertNotIn("second", bdict)
        self.assertEqual(bdict.dropped, 1)

    def test_maxlen_reached_logs_warning_once(self):
        bdict = BoundedAttributes(2, immutable=False)
        with self.assertLogs("opentelemetry", level="WARNING") as cm:
            for idx in range(5):
                bdict[f"key-{idx}"] = idx

        full_warnings = [warning for warning in cm.output if "Attributes dict is full" in warning]
        self.assertEqual(len(full_warnings), 1)
        self.assertEqual(len(bdict), 2)
        self.assertEqual(bdict.dropped, 3)

    def test_maxlen_reached_logs_warning_after_invalid_key_drop(self):
        bdict = BoundedAttributes(2, immutable=False)
        with self.assertLogs("opentelemetry", level="WARNING") as cm:
            bdict[1] = 2
            bdict["first"] = 1
            bdict["second"] = 2
            bdict["third"] = 3

        full_warnings = [warning for warning in cm.output if "Attributes dict is full" in warning]
        self.assertEqual(len(full_warnings), 1)
        self.assertEqual(bdict.dropped, 2)

    def test_negative_maxlen_not_allowed(self):
        with self.assertRaises(ValueError):
            BoundedAttributes(-1)

    def test_negative_max_value_len_not_allowed(self):
        with self.assertRaises(ValueError):
            BoundedAttributes(1, {"first": "value"}, immutable=False, max_value_len=-1)

    def test_base_copy_isolated_and_len_works(self):
        dic_len = len(self.base)
        base_copy = self.base.copy()
        bdict = BoundedAttributes(dic_len, base_copy)

        self.assertEqual(len(bdict), dic_len)

        # modify base_copy and test that bdict is not changed
        base_copy["name"] = "Bruno"
        base_copy["age"] = 3

        for key in self.base:
            self.assertEqual(bdict[key], self.base[key])

        # test that iter yields the correct number of elements
        self.assertEqual(len(tuple(bdict)), dic_len)

    def test_basic_insertion_update_iteration_and_deletion(self):
        # create empty dict
        dic_len = len(self.base)
        bdict = BoundedAttributes(dic_len, immutable=False)
        self.assertEqual(len(bdict), 0)

        # fill dict
        for key in self.base:
            bdict[key] = self.base[key]

        self.assertEqual(len(bdict), dic_len)
        self.assertEqual(bdict.dropped, 0)

        for key in self.base:
            self.assertEqual(bdict[key], self.base[key])

        # test __iter__ in BoundedAttributes
        for key in bdict:
            self.assertEqual(bdict[key], self.base[key])

        # updating an existing element should not drop
        bdict["name"] = "Bruno"
        self.assertEqual(bdict.dropped, 0)

        # try to append more elements, new elements should be dropped
        for key in self.base:
            bdict["new-" + key] = self.base[key]

        self.assertEqual(len(bdict), dic_len)
        self.assertEqual(bdict.dropped, dic_len)

        # test that elements in the dict are the old ones
        for key in self.base:
            self.assertIn(key, bdict)
            self.assertNotIn("new-" + key, bdict)

        # delete an element
        del bdict["name"]
        self.assertEqual(len(bdict), dic_len - 1)

        with self.assertRaises(KeyError):
            _ = bdict["name"]

    def test_immutable(self):
        bdict = BoundedAttributes()
        with self.assertRaises(TypeError):
            bdict["should-not-work"] = "dict immutable"

    def test_no_deadlock_setting_items_from_own_view(self):
        bdict = BoundedAttributes(attributes={"key": "value"}, immutable=False)
        completed = threading.Event()

        def run():
            bdict._set_items(MappingProxyType(bdict))  # pylint: disable=protected-access
            completed.set()

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        thread.join(timeout=5)

        self.assertTrue(completed.is_set())
        self.assertEqual(dict(bdict), {"key": "value"})

    def test_no_deadlock_logging_dict_full(self):
        bdict = BoundedAttributes(1, {"first": "value"}, immutable=False)
        # Simulates a logging handler reading the attributes, which acquires the lock.
        with unittest.mock.patch(
            "opentelemetry.attributes._logger.warning", side_effect=lambda *_: list(bdict)
        ) as mock_warning:
            thread = threading.Thread(target=bdict.__setitem__, args=("second", "value"), daemon=True)
            thread.start()
            thread.join(timeout=5)

        self.assertFalse(thread.is_alive())
        mock_warning.assert_called_once()
        self.assertEqual(bdict.dropped, 1)

    def test_no_deadlock_on_reentrant_logging(self):
        """Regression test for #3858.

        The deadlock scenario: a logging handler intercepts the warning
        emitted by _clean_attribute for an invalid value and calls __setitem__
        on the same BoundedAttributes instance from the same thread.
        With _clean_attribute called inside the lock this caused a deadlock.
        With _clean_attribute called before the lock is acquired, no deadlock
        occurs.
        """
        bdict = BoundedAttributes(immutable=False, max_value_len=20)

        class ReentrantHandler(logging.Handler):
            def emit(self, _record):
                # Simulates Sentry intercepting the OTel warning and writing
                # back into the same BoundedAttributes on the same thread.
                bdict["reentrant.key"] = "set_by_handler"

        otel_logger = logging.getLogger("opentelemetry.attributes")
        handler = ReentrantHandler()
        otel_logger.addHandler(handler)
        try:
            completed = threading.Event()

            def run():
                # A string value > 20 triggers a warning log in _clean_attribute, which fires the ReentrantHandler above.
                bdict["trigger.key"] = "a" * 21
                completed.set()

            thread = threading.Thread(target=run, daemon=True)
            thread.start()
            thread.join(timeout=2.0)

            self.assertTrue(
                completed.is_set(),
                "Deadlock detected: __setitem__ did not complete within 2s",
            )
            self.assertEqual(bdict.get("reentrant.key"), "set_by_handler")
        finally:
            otel_logger.removeHandler(handler)

    def test_wsgi_request_conversion_to_string(self):
        """Test that WSGI request objects are converted to strings when _clean_attribute_value is called."""

        class DummyWSGIRequest:
            def __str__(self):
                return "<DummyWSGIRequest method=GET path=/example/>"

        self.assertEqual(
            "<DummyWSGIRequest method=GET path=/example/>",
            _clean_attribute_value(DummyWSGIRequest(), None),
        )

    def test_deepcopy(self):
        bdict = BoundedAttributes(4, self.base, immutable=False)
        bdict.dropped = 10
        bdict_copy = copy.deepcopy(bdict)

        for key in bdict_copy:
            self.assertEqual(bdict_copy[key], bdict[key])

        self.assertEqual(bdict_copy.dropped, bdict.dropped)
        self.assertEqual(bdict_copy.maxlen, bdict.maxlen)
        self.assertEqual(bdict_copy.max_value_len, bdict.max_value_len)

        bdict_copy["name"] = "Bob"
        self.assertNotEqual(bdict_copy["name"], bdict["name"])

        bdict["age"] = 99
        self.assertNotEqual(bdict["age"], bdict_copy["age"])

    def test_deepcopy_preserves_immutability(self):
        bdict = BoundedAttributes(maxlen=4, attributes=self.base, immutable=True)
        bdict_copy = copy.deepcopy(bdict)

        with self.assertRaises(TypeError):
            bdict_copy["invalid"] = "invalid"

    def test_byte_array_truncation_in_bounded_attributes(self):
        bdict = BoundedAttributes(immutable=False, max_value_len=4)
        with self.assertLogs("opentelemetry", level="WARNING") as cm:
            bdict["bytes_val"] = b"1234567"
        self.assertEqual(bdict["bytes_val"], b"1234")
        self.assertEqual(len(cm.output), 1)
        self.assertIn("Byte array attribute value exceeds max length of 4, truncating.", cm.output[0])

        with self.assertLogs("opentelemetry", level="WARNING") as cm:
            bdict["bytearray_val"] = bytearray(b"abcdefg")
        self.assertEqual(bdict["bytearray_val"], b"abcd")
        self.assertIsInstance(bdict["bytearray_val"], bytes)

    def test_byte_array_in_nested_structures_truncated(self):
        # In sequences
        with self.assertLogs("opentelemetry", level="WARNING") as cm:
            cleaned_seq = _clean_attribute_value([b"abcdef", b"xy", bytearray(b"123456")], 3)
            self.assertEqual(cleaned_seq, (b"abc", b"xy", b"123"))
            self.assertIsInstance(cleaned_seq[2], bytes)
        self.assertEqual(len(cm.output), 2)

        # In mappings
        with self.assertLogs("opentelemetry", level="WARNING") as cm:
            cleaned_map = _clean_attribute_value({"payload": b"abcdef", "ok": b"12"}, 3)
            self.assertEqual(cleaned_map, {"payload": b"abc", "ok": b"12"})
        self.assertEqual(len(cm.output), 1)

    def test_str_and_bytes_subclasses_not_split_as_sequences(self):
        class _StrMethodEnum(str, Enum):
            GET = "GET"

        class _IntStatusEnum(int, Enum):
            OK = 200

        class _CustomBytes(bytes):
            pass

        cleaned = _clean_attribute_value(
            {
                "http.request.method": _StrMethodEnum.GET,
                "http.response.status_code": _IntStatusEnum.OK,
                "raw.payload": _CustomBytes(b"abc"),
                "nested": [_StrMethodEnum.GET, _CustomBytes(b"xyz")],
            },
            None,
        )
        self.assertEqual(cleaned["http.request.method"], "GET")
        self.assertIsInstance(cleaned["http.request.method"], str)
        self.assertEqual(cleaned["http.response.status_code"], 200)
        self.assertEqual(cleaned["raw.payload"], b"abc")
        self.assertIsInstance(cleaned["raw.payload"], bytes)
        self.assertEqual(cleaned["nested"], ("GET", b"xyz"))

    def test_bytearray_converted_to_bytes_when_max_value_length_is_none(self):
        raw_map = bytearray(b"abc")
        raw_seq = bytearray(b"xyz")
        cleaned = _clean_attribute_value({"buf": raw_map, "seq": [raw_seq, b"ok"]}, None)
        raw_map[:] = b"!!!"
        raw_seq[:] = b"???"
        self.assertEqual(cleaned["buf"], b"abc")
        self.assertIsInstance(cleaned["buf"], bytes)
        self.assertEqual(cleaned["seq"], (b"xyz", b"ok"))
        self.assertIsInstance(cleaned["seq"][0], bytes)
