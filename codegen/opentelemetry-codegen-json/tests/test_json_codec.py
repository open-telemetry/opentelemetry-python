# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

import enum
import math
from typing import Any

import pytest  # type: ignore

from opentelemetry.codegen.json.runtime.json_codec import (
    decode_base64,
    decode_enum,
    decode_float,
    decode_hex,
    decode_int64,
    decode_repeated,
    encode_base64,
    encode_float,
    encode_hex,
    encode_int64,
    encode_repeated,
    _validate_int_type,
    validate_type,
)


class _Color(enum.IntEnum):
    RED = 0
    GREEN = 1
    BLUE = 2


@pytest.mark.parametrize(
    "value, expected",
    [
        (b"\x01\x02\x03", "010203"),
        (b"", ""),
        (None, ""),
    ],
)
def test_encode_hex(value: bytes | None, expected: str) -> None:
    assert encode_hex(value) == expected


@pytest.mark.parametrize(
    "value, expected",
    [
        ("010203", b"\x01\x02\x03"),
        ("", b""),
        (None, b""),
    ],
)
def test_decode_hex(value: str | None, expected: bytes) -> None:
    assert decode_hex(value, "field") == expected


def test_decode_hex_errors() -> None:
    with pytest.raises(TypeError):
        decode_hex(123, "field")  # type: ignore
    with pytest.raises(ValueError, match="Invalid hex string"):
        decode_hex("not hex", "field")


@pytest.mark.parametrize(
    "value, expected",
    [
        (b"hello", "aGVsbG8="),
        (b"", ""),
        (None, ""),
    ],
)
def test_encode_base64(value: bytes | None, expected: str) -> None:
    assert encode_base64(value) == expected


@pytest.mark.parametrize(
    "value, expected",
    [
        ("aGVsbG8=", b"hello"),
        ("", b""),
        (None, b""),
    ],
)
def test_decode_base64(value: str | None, expected: bytes) -> None:
    assert decode_base64(value, "field") == expected


def test_decode_base64_errors() -> None:
    with pytest.raises(TypeError):
        decode_base64(123, "field")  # type: ignore


@pytest.mark.parametrize(
    "value, expected",
    [
        (123, "123"),
        (0, "0"),
        (-1, "-1"),
    ],
)
def test_encode_int64(value: int, expected: str) -> None:
    assert encode_int64(value) == expected


@pytest.mark.parametrize(
    "value, expected",
    [
        ("123", 123),
        (123, 123),
        (None, 0),
    ],
)
def test_decode_int64(value: int | str | None, expected: int) -> None:
    assert decode_int64(value, "field") == expected


def test_decode_int64_errors() -> None:
    bad_list: Any = []
    bad_true: Any = True
    bad_false: Any = False
    with pytest.raises(TypeError):
        decode_int64(bad_list, "field")
    with pytest.raises(TypeError, match="got bool"):
        decode_int64(bad_true, "field")
    with pytest.raises(TypeError, match="got bool"):
        decode_int64(bad_false, "field")
    with pytest.raises(ValueError, match="Invalid int64 value"):
        decode_int64("abc", "field")


@pytest.mark.parametrize(
    "value, expected",
    [
        (1.5, 1.5),
        (float("nan"), "NaN"),
        (float("inf"), "Infinity"),
        (float("-inf"), "-Infinity"),
    ],
)
def test_encode_float(value: float, expected: float | str) -> None:
    result = encode_float(value)
    if isinstance(expected, float) and math.isnan(expected):
        assert math.isnan(result)  # type: ignore
    else:
        assert result == expected


@pytest.mark.parametrize(
    "value, expected",
    [
        (1.5, 1.5),
        ("1.5", 1.5),
        (1, 1.0),
        ("NaN", math.nan),
        ("Infinity", math.inf),
        ("-Infinity", -math.inf),
        (None, 0.0),
    ],
)
def test_decode_float(value: float | str | None, expected: float) -> None:
    result = decode_float(value, "field")
    if math.isnan(expected):
        assert math.isnan(result)
    else:
        assert result == expected


def test_decode_float_errors() -> None:
    bad_list: Any = []
    bad_true: Any = True
    bad_false: Any = False
    with pytest.raises(TypeError):
        decode_float(bad_list, "field")
    with pytest.raises(TypeError, match="got bool"):
        decode_float(bad_true, "field")
    with pytest.raises(TypeError, match="got bool"):
        decode_float(bad_false, "field")
    with pytest.raises(ValueError, match="Invalid float value"):
        decode_float("abc", "field")


def test_repeated_fields() -> None:
    values = [1, 2, 3]
    assert encode_repeated(values, str) == ["1", "2", "3"]
    assert not encode_repeated([], str)
    assert not encode_repeated(None, str)

    assert decode_repeated(["1", "2"], int, "field") == [1, 2]
    assert not decode_repeated([], int, "field")
    assert not decode_repeated(None, int, "field")


def test_decode_repeated_errors() -> None:
    with pytest.raises(TypeError):
        decode_repeated("not a list", lambda x: x, "field")  # type: ignore


def test_validate_type() -> None:
    validate_type("s", str, "field")
    validate_type(1, int, "field")
    validate_type(True, bool, "field")
    validate_type(1, (int, str), "field")
    validate_type("s", (int, str), "field")

    with pytest.raises(TypeError, match="Field 'field' expected <class 'int'>, got str"):
        validate_type("s", int, "field")

    with pytest.raises(
        TypeError,
        match=r"Field 'field' expected \(<class 'int'>, <class 'float'>\), got str",
    ):
        validate_type("s", (int, float), "field")


def test_validate_int_type() -> None:
    assert _validate_int_type(0, "field") == 0
    assert _validate_int_type(1, "field") == 1
    assert _validate_int_type(_Color.GREEN, "field") == _Color.GREEN

    with pytest.raises(TypeError, match="Field 'field' expected <class 'int'>, got bool"):
        _validate_int_type(True, "field")

    with pytest.raises(TypeError, match="Field 'field' expected <class 'int'>, got bool"):
        _validate_int_type(False, "field")

    with pytest.raises(TypeError, match="Field 'field' expected <class 'int'>, got str"):
        _validate_int_type("1", "field")

    with pytest.raises(TypeError, match="Field 'field' expected <class 'int'>, got float"):
        _validate_int_type(1.0, "field")


@pytest.mark.parametrize(
    "value, expected",
    [
        (1, _Color.GREEN),
        ("GREEN", _Color.GREEN),
        (0, _Color.RED),
        ("RED", _Color.RED),
    ],
)
def test_decode_enum(value: int | str, expected: _Color) -> None:
    assert decode_enum(value, _Color, "field") is expected


@pytest.mark.parametrize(
    "value, expected_error",
    [
        ([], TypeError),
        (True, TypeError),
        (False, TypeError),
        (99, ValueError),
        ("NOT_A_COLOR", ValueError),
    ],
)
def test_decode_enum_errors(value: Any, expected_error: type[Exception]) -> None:
    with pytest.raises(expected_error):
        decode_enum(value, _Color, "field")


def test_decode_enum_error_messages_include_field_name() -> None:
    with pytest.raises(ValueError, match="field"):
        decode_enum(99, _Color, "field")

    with pytest.raises(ValueError, match="field"):
        decode_enum("NOT_A_COLOR", _Color, "field")
