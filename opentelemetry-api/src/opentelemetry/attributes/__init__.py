# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

# pyright: reportUnnecessaryIsInstance=false

import copy
import logging
import threading
from collections.abc import Mapping, MutableMapping, Sequence
from types import NoneType
from typing import TYPE_CHECKING, Any, overload

from typing_extensions import assert_never, deprecated

from opentelemetry.util import types

_logger = logging.getLogger(__name__)

_PASSTHROUGH_TYPES = (int, float, bool)
_DICT_FULL_MESSAGE = "Attributes dict is full. Dropping new key-value pairs."
_MAX_NESTING_DEPTH = 20


class _AttributeCleaningState:
    __slots__ = ("max_value_length", "ancestors", "depth")

    def __init__(self, max_value_length: int | None):
        self.max_value_length = max_value_length
        self.ancestors: set[int] = set()
        self.depth = 0


class _AttributeValueTooDeepError(Exception):
    """Raised when an attribute value exceeds the supported nesting depth."""


class _CyclicAttributeValueError(Exception):
    """Raised when an attribute value contains an active ancestor container."""


# Calling str(x) will use an object's `__str__` method if it exists, otherwise it will use it's `__repr__` method.
# If neither is defined it uses the base class's `object.__repr__` method, which returns a string that is hard to understand.
# So in that case we drop the key/value pair.
def _is_non_custom_str(key: Any) -> bool:
    return type(key).__str__ is not object.__str__ or type(key).__repr__ is not object.__repr__


# pylint: disable-next=too-many-branches,too-many-return-statements,too-many-statements
def _clean_attribute_value(
    value: types.AnyValue,
    max_value_length: int | None | _AttributeCleaningState,
) -> types.AnyValue:
    """Recursively checks if an attribute value is valid and cleans it if required.

    String and byte array values are truncated to max_value_length if provided.
    Anything that isn't of `types.AnyValue`, we attempt to cast to `str`.
    If this fails, the value is replaced with None. Sequence's are converted to tuples and mappings
    are copied into new dicts.

    Returns:
        The recursively cleaned AnyValue.
    """
    # Keep main's scalar ordering; only inspect internal state when it exists.
    # pylint: disable=unidiomatic-typecheck
    if type(value) in (str, bytes):
        if max_value_length is None or (
            isinstance(max_value_length, _AttributeCleaningState) and max_value_length.max_value_length is None
        ):
            return value
    elif type(value) in _PASSTHROUGH_TYPES:
        return value
    if value is None or isinstance(value, (NoneType, bool, int, float)):
        return value

    max_length = (
        max_value_length.max_value_length if isinstance(max_value_length, _AttributeCleaningState) else max_value_length
    )

    if isinstance(value, (str, bytes, bytearray)):
        if max_length is not None and len(value) > max_length:
            _logger.warning(
                "%s attribute value exceeds max length of %d, truncating.",
                "Byte array" if isinstance(value, (bytes, bytearray)) else "String",
                max_length,
            )
            value = value[:max_length]
        return bytes(value) if isinstance(value, bytearray) else value
    if isinstance(value, (Sequence, Mapping)):
        root = not isinstance(max_value_length, _AttributeCleaningState)
        state = (
            max_value_length
            if isinstance(max_value_length, _AttributeCleaningState)
            else _AttributeCleaningState(max_length)
        )
        depth = state.depth
        value_id = id(value)
        added = False
        try:
            if depth >= _MAX_NESTING_DEPTH:
                raise _AttributeValueTooDeepError
            if value_id in state.ancestors:
                raise _CyclicAttributeValueError
            state.ancestors.add(value_id)
            state.depth = depth + 1
            added = True
            if isinstance(value, Sequence):
                return tuple(_clean_attribute_value(v, state) for v in value)
            cleaned_mapping: dict[str, types.AnyValue] = {}
            for key, val in value.items():
                cleaned_key = _clean_attribute_key(key)
                if cleaned_key is not None:
                    cleaned_mapping[cleaned_key] = _clean_attribute_value(val, state)
            return cleaned_mapping
        except _CyclicAttributeValueError:
            if not root:
                raise
            _logger.warning("Cyclic attribute value detected. Replacing value with None.")
            return None
        except _AttributeValueTooDeepError:
            if not root:
                raise
            _logger.warning(
                "Attribute value exceeds the maximum nesting depth of %d. Replacing value with None.",
                _MAX_NESTING_DEPTH,
            )
            return None
        finally:
            if added:
                state.depth = depth
                state.ancestors.remove(value_id)
    if TYPE_CHECKING:
        assert_never(value)
    _logger.warning(
        "Invalid type `%s` for attribute value. Expected one of bool, str, None, bytes, int, float or a "
        "Mapping or Sequence of those types. Value's __str__ method will be called if it exists, otherwise the value will be replaced with None.",
        type(value),
    )
    if _is_non_custom_str(value):
        return str(value)
    return None


def _clean_attribute_key(key: object) -> str | None:
    if not key:
        _logger.warning(
            "invalid attribute key `%s`. must be non-empty string. Dropping key from attributes.",
            key,
        )
        return None
    if not isinstance(key, str):
        _logger.warning(
            "Invalid type `%s` for attribute key `%s`, must be a str. Key's `__str__/__repr__` method will be called if it exists, otherwise the key/value pair will be dropped.",
            type(key),
            key,
        )
        if _is_non_custom_str(key):
            return str(key)
        return None
    return key


class BoundedAttributes(MutableMapping[str, types.AnyValue]):
    """A dict with a fixed max capacity which cleans and potentially drops values to ensure they are valid attribute values.

    Args:
        maxlen: The maximum number of attributes to store, use None for no limit.
        attributes: The initial attributes to store.
        immutable: Defaults to true. Whether to allow adding/removing of attributes after the initialisation of the instance.
        max_value_len: The maximum length of string and byte array values, use None for no limit.
        extended_attributes: Deprecated. Kept for backwards compatibility. Extended attributes are now always used for attributes everywhere.

    When the dict is full, a new key is dropped; existing keys can still be updated. Attributes are made to be immutable when set in this container.
    So passing a mutable list as an attribute value, and then mutating it after will not change it's value in this container.
    """

    @overload
    def __init__(
        self,
        maxlen: int | None = None,
        attributes: types.Attributes = None,
        immutable: bool = True,
        max_value_len: int | None = None,
    ) -> None: ...

    @overload
    @deprecated(
        "Creating BoundedAttributes with `extended_attributes` set is deprecated. "
        "The `extended_attributes` param is no longer used and will be removed "
        "in a future release. Extended attributes are now always used for attributes everywhere."
    )
    def __init__(
        self,
        maxlen: int | None = None,
        attributes: types.Attributes = None,
        immutable: bool = True,
        max_value_len: int | None = None,
        extended_attributes: bool = False,
    ) -> None: ...

    def __init__(
        self,
        maxlen: int | None = None,
        attributes: types.Attributes = None,
        immutable: bool = True,
        max_value_len: int | None = None,
        extended_attributes: bool = False,
    ) -> None:
        if maxlen is not None and maxlen < 0:
            raise ValueError("maxlen must be valid int greater or equal to 0")
        if max_value_len is not None and max_value_len < 0:
            raise ValueError("max_value_len must be valid int greater or equal to 0")
        self._dict: dict[str, types.AnyValue] = {}
        self.maxlen = maxlen
        self.dropped = 0
        self.max_value_len = max_value_len
        self._lock = threading.Lock()
        # The spec allows the limit log to be emitted at most once per record, so track
        # it separately from ``dropped``, which also counts other kinds of drops.
        self._dropped_logged = False
        # setting False before adding items
        self._immutable = False
        if attributes:
            self._set_items(attributes)
        self._immutable = immutable

    def __repr__(self) -> str:
        return f"{dict(self._dict)}"

    def __getitem__(self, key: str) -> types.AnyValue:
        return self._dict[key]

    def __setitem__(self, key: str, value: types.AnyValue) -> None:
        if self._immutable:
            raise TypeError("Cannot mutate immutable BoundedAttributes")
        if self.maxlen == 0:
            with self._lock:
                self.dropped += 1
                return
        if not key or not isinstance(key, str):
            _logger.warning(
                "invalid key `%s`. must be non-empty string. Dropping key from attributes.",
                key,
            )
            with self._lock:
                self.dropped += 1
            return
        cleaned = _clean_attribute_value(value, self.max_value_len)
        with self._lock:
            log_full = self._setitem_locked(key, cleaned)
        if log_full:
            _logger.warning(_DICT_FULL_MESSAGE)

    def _set_items(self, attributes: Mapping[str, types.AnyValue]) -> None:
        if self._immutable:
            raise TypeError("Cannot mutate immutable BoundedAttributes")
        if self.maxlen == 0:
            with self._lock:
                self.dropped += len(attributes)
            return
        # Iterate, clean and log outside the lock
        cleaned_attributes: dict[str, types.AnyValue] = {}
        for key, value in attributes.items():
            if not key:
                _logger.warning(
                    "invalid attribute key `%s`. must be non-empty string. Dropping key from attributes.",
                    key,
                )
                continue
            # Spec says to convert unknown types to strings if possible.
            if not isinstance(key, str):
                _logger.warning(
                    "Invalid type `%s` for attribute key `%s`, must be a str. Key's `__str__/__repr__` method will be called if it exists, otherwise the key/value pair will be dropped.",
                    type(key),
                    key,
                )
                if not _is_non_custom_str(key):
                    continue
                key = str(key)
            cleaned_attributes[key] = _clean_attribute_value(value, self.max_value_len)
        log_full = False
        with self._lock:
            self.dropped += len(attributes) - len(cleaned_attributes)
            for key, value in cleaned_attributes.items():
                if self._setitem_locked(key, value):
                    log_full = True
        if log_full:
            _logger.warning(_DICT_FULL_MESSAGE)

    def _setitem_locked(self, key: str, value: types.AnyValue) -> bool:
        """Sets the item, returning whether the caller should log that the dict is full."""
        if key in self._dict:
            del self._dict[key]
        elif self.maxlen is not None and len(self._dict) >= self.maxlen:
            self.dropped += 1
            should_log = not self._dropped_logged
            self._dropped_logged = True
            return should_log

        self._dict[key] = value
        return False

    def __delitem__(self, key: str) -> None:
        if self._immutable:
            raise TypeError("Cannot mutate immutable BoundedAttributes")
        del self._dict[key]

    def __iter__(self):
        if self._immutable:
            return iter(self._dict)
        with self._lock:
            return iter(list(self._dict))

    def __len__(self) -> int:
        return len(self._dict)

    def __deepcopy__(self, memo: dict[int, Any]) -> "BoundedAttributes":
        copy_ = BoundedAttributes(
            maxlen=self.maxlen,
            immutable=self._immutable,
            max_value_len=self.max_value_len,
        )
        memo[id(self)] = copy_
        with self._lock:
            # Assign _dict directly to avoid re-cleaning already clean values
            # and to bypass the immutability guard in __setitem__
            copy_._dict = copy.deepcopy(self._dict, memo)
            copy_.dropped = self.dropped
        return copy_

    def copy(self) -> MutableMapping[str, types.AnyValue]:
        return self._dict.copy()
