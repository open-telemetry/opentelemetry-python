# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

"""Size-limited containers and small helpers shared across the SDK."""

import copy
import datetime
import threading
from collections import deque
from collections.abc import (
    Iterable,
    Iterator,
    Mapping,
    MutableMapping,
    Sequence,
)
from typing import Any, TypeVar, overload

from typing_extensions import Self, deprecated

_T = TypeVar("_T")
_KT = TypeVar("_KT")
_VT = TypeVar("_VT")


def ns_to_iso_str(nanoseconds: int) -> str:
    """Get an ISO 8601 string from time_ns value.

    Args:
        nanoseconds: A timestamp as a count of nanoseconds since the Unix
            epoch, of the kind ``time.time_ns`` returns.

    Returns:
        The same instant in UTC, formatted as
        ``YYYY-MM-DDTHH:MM:SS.ffffffZ``.
    """
    ts = datetime.datetime.fromtimestamp(nanoseconds / 1e9, tz=datetime.timezone.utc)
    return ts.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def get_dict_as_key(labels: Mapping[str, Any]) -> tuple[tuple[str, Any], ...]:
    """Converts a dict to be used as a unique key

    Args:
        labels: The mapping to convert. A value that is a ``list`` is turned
            into a ``tuple`` so that it hashes. Any other value is stored as
            it is and has to be hashable already.

    Returns:
        A ``tuple`` of key and value pairs, sorted by key, so that two
        mappings holding the same pairs produce equal keys whatever order
        they were built in.
    """
    items: list[tuple[str, Any]] = []
    for key, value in labels.items():
        raw_value: Any = value
        if isinstance(value, list):
            items.append((key, tuple(raw_value)))
        else:
            items.append((key, value))
    return tuple(sorted(items))


class BoundedList(Sequence[_T]):
    """An append only list with a fixed max size.

    Calls to `append` and `extend` will drop the oldest elements if there is
    not enough room.

    Args:
        maxlen: The number of elements to keep. Pass ``None`` to keep every
            element, in which case ``dropped`` stays at zero.
    """

    def __init__(self, maxlen: int | None):
        self.dropped: int = 0
        self._dq: deque[_T] = deque(maxlen=maxlen)
        self._lock = threading.Lock()

    def __deepcopy__(self, memo: dict[int, Any]) -> "BoundedList[_T]":
        copy_: BoundedList[_T] = BoundedList(0)
        memo[id(self)] = copy_
        with self._lock:
            copy_.dropped = self.dropped
            copy_._dq = copy.deepcopy(self._dq, memo)
        return copy_

    def __repr__(self) -> str:
        return f"{type(self).__name__}({list(self._dq)}, maxlen={self._dq.maxlen})"

    @overload
    def __getitem__(self, index: int) -> _T: ...

    @overload
    def __getitem__(self, index: slice) -> Sequence[_T]: ...

    def __getitem__(self, index: int | slice) -> _T | Sequence[_T]:
        if isinstance(index, slice):
            return list(self._dq)[index]
        return self._dq[index]

    def __len__(self) -> int:
        return len(self._dq)

    def __iter__(self) -> Iterator[_T]:
        with self._lock:
            return iter(list(self._dq))

    def append(self, item: _T) -> None:
        """Add one element, dropping the oldest when the list is full.

        Args:
            item: The element to add. It is stored as it is, without
                validation or copying.
        """
        with self._lock:
            if self._dq.maxlen is not None and len(self._dq) == self._dq.maxlen:
                self.dropped += 1
            self._dq.append(item)

    def extend(self, seq: Sequence[_T]) -> None:
        """Add several elements, dropping the oldest ones that no longer fit.

        Args:
            seq: The elements to add, in order. On a bounded list it has to
                support ``len``, so a one-shot iterator is accepted only when
                the list was built with ``maxlen=None``. When the whole
                sequence is longer than the maximum length, the earlier
                elements of ``seq`` itself are the ones dropped.
        """
        with self._lock:
            if self._dq.maxlen is not None:
                to_drop = len(seq) + len(self._dq) - self._dq.maxlen
                if to_drop > 0:
                    self.dropped += to_drop
            self._dq.extend(seq)

    @classmethod
    def from_seq(cls: type["BoundedList[_T]"], maxlen: int | None, seq: Iterable[_T]) -> "BoundedList[_T]":
        """Build a bounded list already holding ``seq``.

        Args:
            maxlen: The number of elements to keep, or ``None`` to keep every
                element.
            seq: The initial elements, in order. Any iterable is accepted, it
                is materialised as a ``tuple`` first, so a generator works
                here even though ``extend`` alone would reject it on a
                bounded list.

        Returns:
            A new instance holding the last ``maxlen`` elements of ``seq``,
            with ``dropped`` set to the number that did not fit.
        """
        seq = tuple(seq)
        bounded_list = cls(maxlen)
        bounded_list.extend(seq)
        return bounded_list


@deprecated("Deprecated since version 1.4.0.")
class BoundedDict(MutableMapping[_KT, _VT]):
    """An ordered dict with a fixed max capacity.

    Oldest elements are dropped when the dict is full and a new element is
    added.

    Args:
        maxlen: The number of entries to keep. Pass ``None`` to keep every
            entry. Pass 0 to drop every entry, counting each one in
            ``dropped``.
    """

    def __init__(self, maxlen: int | None):
        if not isinstance(maxlen, int):
            if maxlen is not None:
                raise ValueError
        elif maxlen < 0:
            raise ValueError
        self.maxlen: int | None = maxlen
        self.dropped: int = 0
        self._dict: dict[_KT, _VT] = {}
        self._lock = threading.Lock()

    def __repr__(self) -> str:
        return f"{type(self).__name__}({dict(self._dict)}, maxlen={self.maxlen})"

    def __getitem__(self, key: _KT) -> _VT:
        return self._dict[key]

    def __setitem__(self, key: _KT, value: _VT) -> None:
        with self._lock:
            if self.maxlen is not None and self.maxlen == 0:
                self.dropped += 1
                return

            if key in self._dict:
                del self._dict[key]
            elif self.maxlen is not None and len(self._dict) == self.maxlen:
                del self._dict[next(iter(self._dict.keys()))]
                self.dropped += 1
            self._dict[key] = value

    def __delitem__(self, key: _KT) -> None:
        del self._dict[key]

    def __iter__(self) -> Iterator[_KT]:
        with self._lock:
            return iter(self._dict.copy())

    def __len__(self) -> int:
        return len(self._dict)

    @classmethod
    def from_map(
        cls,
        maxlen: int | None,
        mapping: Mapping[_KT, _VT],
    ) -> Self:
        """Build a bounded mapping already holding the entries of ``mapping``.

        Args:
            maxlen: The number of entries to keep, or ``None`` to keep every
                entry.
            mapping: The initial entries. They are inserted one at a time in
                iteration order, so when there are more of them than
                ``maxlen`` the earliest ones are evicted and counted in
                ``dropped``.

        Returns:
            A new instance holding the last ``maxlen`` entries of ``mapping``.

        Raises:
            ValueError: If ``maxlen`` is not an ``int``, or is negative.
        """
        mapping = dict(mapping)
        bounded_dict = cls(maxlen)
        for key, value in mapping.items():
            bounded_dict[key] = value
        return bounded_dict
