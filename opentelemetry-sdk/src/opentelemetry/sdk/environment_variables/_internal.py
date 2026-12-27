# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

from collections.abc import Callable, Collection
from logging import getLogger
from math import isfinite
from os import environ
from typing import TypeVar, overload

_logger = getLogger(__name__)

_T = TypeVar("_T")
_S = TypeVar("_S", bound=str)


def _resolve_env_var(names: tuple[str, ...], parse_value: Callable[[str, str], _T], *, strip: bool = True) -> _T | None:
    """Return the first value among ``names`` that is set, non-blank and parses, else ``None``.

    ``strip`` controls whether surrounding whitespace is removed before parsing.
    """
    if not names:
        raise ValueError("At least one environment variable name is required.")

    for name in names:
        raw_value = environ.get(name, "")
        if not raw_value.strip():
            continue
        value = raw_value.strip() if strip else raw_value
        try:
            return parse_value(name, value)
        except ValueError:
            _logger.warning("Invalid value %r for environment variable %s, ignoring it.", value, name)
    return None


def parse_boolean_env_var(*names: str, default: bool = False) -> bool:
    """Return the first set boolean among ``names``, else ``default``.

    Values other than case-insensitive ``true``/``false`` log a warning and yield ``False``.
    """

    def parse_boolean(name: str, value: str) -> bool:
        match value.casefold():
            case "true":
                return True
            case "false":
                return False
            case _:
                _logger.warning(
                    "Invalid value %r for environment variable %s. Expected 'true' or 'false', using false.",
                    value,
                    name,
                )
                return False

    result = _resolve_env_var(names, parse_boolean)
    return default if result is None else result


def _check_range(value: float, min_value: float | None, max_value: float | None) -> None:
    """Raise ``ValueError`` if ``value`` is outside the inclusive ``min_value``/``max_value`` range."""
    if min_value is not None and value < min_value:
        raise ValueError(f"value must be >= {min_value}")
    if max_value is not None and value > max_value:
        raise ValueError(f"value must be <= {max_value}")


@overload
def parse_integer_env_var(
    *names: str,
    default: int,
    min_value: int | None = 0,
    max_value: int | None = None,
) -> int: ...


@overload
def parse_integer_env_var(
    *names: str,
    default: int | None = None,
    min_value: int | None = 0,
    max_value: int | None = None,
) -> int | None: ...


def parse_integer_env_var(
    *names: str,
    default: int | None = None,
    min_value: int | None = 0,
    max_value: int | None = None,
) -> int | None:
    """Return the first valid integer among ``names``, else ``default``.

    Values invalid or outside the inclusive ``min_value`` (default 0) to ``max_value`` range warn and are skipped.
    """

    def parse_integer(_name: str, value: str) -> int:
        parsed = int(value)
        _check_range(parsed, min_value, max_value)
        return parsed

    result = _resolve_env_var(names, parse_integer)
    return default if result is None else result


@overload
def parse_float_env_var(
    *names: str,
    default: float,
    min_value: float | None = 0.0,
    max_value: float | None = None,
) -> float: ...


@overload
def parse_float_env_var(
    *names: str,
    default: float | None = None,
    min_value: float | None = 0.0,
    max_value: float | None = None,
) -> float | None: ...


def parse_float_env_var(
    *names: str,
    default: float | None = None,
    min_value: float | None = 0.0,
    max_value: float | None = None,
) -> float | None:
    """Return the first valid finite float among ``names``, else ``default``.

    Values invalid or outside the inclusive ``min_value`` (default 0) to ``max_value`` range warn and are skipped.
    """

    def parse_float(_name: str, value: str) -> float:
        parsed = float(value)
        if not isfinite(parsed):
            raise ValueError("non-finite value")
        _check_range(parsed, min_value, max_value)
        return parsed

    result = _resolve_env_var(names, parse_float)
    return default if result is None else result


@overload
def parse_enum_env_var(*names: str, choices: Collection[_S], default: _S) -> _S: ...


@overload
def parse_enum_env_var(*names: str, choices: Collection[_S], default: _S | None = None) -> _S | None: ...


def parse_enum_env_var(*names: str, choices: Collection[_S], default: _S | None = None) -> _S | None:
    """Return the first value among ``names`` matching one of ``choices`` case-insensitively, else ``default``.

    Unrecognized values log a warning and are skipped.
    """
    choices_by_key = {choice.casefold(): choice for choice in choices}

    def parse_enum(_name: str, value: str) -> _S:
        try:
            return choices_by_key[value.casefold()]
        except KeyError:
            raise ValueError("unknown choice") from None

    result = _resolve_env_var(names, parse_enum)
    return default if result is None else result


@overload
def parse_string_env_var(*names: str, default: str) -> str: ...


@overload
def parse_string_env_var(*names: str, default: str | None = None) -> str | None: ...


def parse_string_env_var(*names: str, default: str | None = None) -> str | None:
    """Return the first non-blank string among ``names``, unstripped, else ``default``."""

    def parse_string(_name: str, value: str) -> str:
        return value

    result = _resolve_env_var(names, parse_string, strip=False)
    return default if result is None else result
