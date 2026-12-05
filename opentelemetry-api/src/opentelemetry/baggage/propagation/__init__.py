# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0
#
from collections.abc import Iterable, Iterator, Mapping
from logging import getLogger
from urllib.parse import quote, unquote

from opentelemetry.baggage import (
    _is_valid_key,
    _is_valid_pair,
    get_all,
    set_baggage,
)
from opentelemetry.context import get_current
from opentelemetry.context.context import Context
from opentelemetry.propagators import textmap

_logger = getLogger(__name__)
_MAX_LOG_ENTRY_LENGTH = 64


def _truncate_for_log(value: str, max_length: int = _MAX_LOG_ENTRY_LENGTH) -> str:
    """Truncate a string for safe diagnostic logging."""
    if len(value) <= max_length:
        return value
    return value[:max_length] + "..."


def _extract_truncated_key(entry: str, max_length: int = _MAX_LOG_ENTRY_LENGTH) -> str:
    """Extract and truncate a baggage entry key for diagnostic logging."""
    eq_idx = entry.find("=", 0, max_length + 1)
    if eq_idx != -1:
        return entry[:eq_idx]
    return _truncate_for_log(entry, max_length)


def _warn_once(
    warned: set[str] | None,
    category: str,
    message: str,
    *args: object,
) -> None:
    """Log a warning at most once per category when a dedup set is provided."""
    if warned is not None:
        if category in warned:
            return
        warned.add(category)
    _logger.warning(message, *args)


def _filter_valid_entries(
    entries: Iterable[str],
    max_pair_length: int,
    warned: set[str] | None = None,
) -> Iterator[str]:
    for entry in entries:
        if not entry:
            continue
        if not entry.isascii():
            _warn_once(
                warned,
                "non_ascii",
                "Baggage entry with key `%s` contains non-ASCII characters",
                _extract_truncated_key(entry),
            )
            continue
        if len(entry) > max_pair_length:
            _warn_once(
                warned,
                "pair_length",
                "Baggage entry with key `%s` exceeded the maximum number of bytes per list-member with length %d",
                _extract_truncated_key(entry),
                len(entry),
            )
            continue
        yield entry


def _apply_baggage_limits(
    entries: Iterable[str],
    max_pairs: int,
    max_pair_length: int,
    max_header_length: int,
    warned: set[str] | None = None,
) -> Iterator[str]:
    """Apply W3C Baggage size limits to a sequence of baggage entries.

    Yields entries that fit within the W3C specification limits.
    Logs warnings when entries are dropped.
    """
    length = 0
    for index, entry in enumerate(_filter_valid_entries(entries, max_pair_length, warned=warned)):
        if index >= max_pairs:
            _logger.warning("Baggage exceeded the maximum number of list-members")
            return

        length += (1 if index > 0 else 0) + len(entry)
        if length > max_header_length:
            _logger.warning("Baggage exceeded the maximum number of bytes per baggage-string")
            return
        yield entry


class W3CBaggagePropagator(textmap.TextMapPropagator):
    """Extracts and injects Baggage which is used to annotate telemetry."""

    _MAX_HEADER_LENGTH = 8192
    _MAX_PAIR_LENGTH = 4096
    _MAX_PAIRS = 180
    # Defensive pre-filter scan caps on untrusted headers, sized above the W3C
    # post-filter limits so skipped empty, non-ASCII, or oversized members do
    # not crowd out valid pairs within normal request sizes.
    _MAX_RAW_HEADER_LENGTH = 65536
    _MAX_RAW_ENTRIES = 720
    _BAGGAGE_HEADER_NAME = "baggage"

    def extract(
        self,
        carrier: textmap.CarrierT,
        context: Context | None = None,
        getter: textmap.Getter[textmap.CarrierT] = textmap.default_getter,
    ) -> Context:
        """Extract Baggage from the carrier.

        See
        `opentelemetry.propagators.textmap.TextMapPropagator.extract`
        """

        if context is None:
            context = get_current()

        headers = getter.get(carrier, self._BAGGAGE_HEADER_NAME)

        if not headers:
            return context

        warned: set[str] = set()
        for entry in _apply_baggage_limits(
            _split_baggage_entries(
                headers,
                max_raw_length=self._MAX_RAW_HEADER_LENGTH,
                max_raw_entries=self._MAX_RAW_ENTRIES,
            ),
            max_pairs=self._MAX_PAIRS,
            max_pair_length=self._MAX_PAIR_LENGTH,
            max_header_length=self._MAX_HEADER_LENGTH,
            warned=warned,
        ):
            try:
                name, value = entry.split("=", 1)
            except Exception:  # pylint: disable=broad-exception-caught
                _warn_once(
                    warned,
                    "malformed",
                    "Baggage list-member `%s` doesn't match the format",
                    _truncate_for_log(entry),
                )
                continue

            # W3C Baggage allows optional whitespace around "="
            name = name.strip(" \t")
            value = value.strip(" \t")

            if not _is_valid_pair(name, value):
                _warn_once(
                    warned,
                    "invalid_pair",
                    "Invalid baggage entry: `%s`",
                    _truncate_for_log(entry),
                )
                continue

            # Properties are validated but not stored, as the API has no metadata support
            value = value.split(";", 1)[0].rstrip(" \t")

            context = set_baggage(
                name,
                unquote(value),
                context=context,
            )

        return context

    def inject(
        self,
        carrier: textmap.CarrierT,
        context: Context | None = None,
        setter: textmap.Setter[textmap.CarrierT] = textmap.default_setter,
    ) -> None:
        """Injects Baggage into the carrier.

        See
        `opentelemetry.propagators.textmap.TextMapPropagator.inject`
        """
        baggage_entries = get_all(context=context)
        if not baggage_entries:
            return

        warned: set[str] = set()
        baggage_string = ",".join(
            _apply_baggage_limits(
                _encode_baggage_pairs(baggage_entries, warned=warned),
                max_pairs=self._MAX_PAIRS,
                max_pair_length=self._MAX_PAIR_LENGTH,
                max_header_length=self._MAX_HEADER_LENGTH,
                warned=warned,
            )
        )

        if baggage_string:
            setter.set(carrier, self._BAGGAGE_HEADER_NAME, baggage_string)

    @property
    def fields(self) -> set[str]:
        """Returns a set with the fields set in `inject`."""
        return {self._BAGGAGE_HEADER_NAME}


def _split_baggage_entries(
    headers: Iterable[str],
    max_raw_length: int,
    max_raw_entries: int,
) -> Iterator[str]:
    """Yield the list-members of all baggage headers, combined as a single baggage string.

    Stops scanning early and logs a warning if ``max_raw_length`` or
    ``max_raw_entries`` is exceeded.
    """
    total_chars = 0
    total_entries = 0
    for header_index, header in enumerate(headers):
        if header_index > 0:
            total_chars += 1
        start = 0
        header_len = len(header)
        while True:
            remaining = max_raw_length - total_chars
            if total_entries >= max_raw_entries:
                _logger.warning(
                    "Baggage header exceeded the maximum number of scanned list-members (%d)",
                    max_raw_entries,
                )
                return
            end = header.find(",", start, min(header_len, start + remaining + 1)) if remaining >= 0 else -1
            if end == -1:
                segment_len = header_len - start
                if segment_len > remaining:
                    _logger.warning(
                        "Baggage header exceeded the maximum number of scanned characters (%d)",
                        max_raw_length,
                    )
                    return
                total_chars += segment_len
                total_entries += 1
                yield header[start:].strip(" \t")
                break
            total_chars += end - start + 1
            total_entries += 1
            yield header[start:end].strip(" \t")
            start = end + 1


def _encode_baggage_pairs(
    baggage_entries: Mapping[str, object],
    warned: set[str] | None = None,
) -> Iterator[str]:
    """Yield 'key=value' pairs with percent-encoded values from baggage entries."""
    for key, value in baggage_entries.items():
        if not _is_valid_key(key):
            _warn_once(
                warned,
                "invalid_key",
                "Baggage key `%s` is not a valid token",
                _truncate_for_log(str(key)),
            )
            continue
        yield str(key) + "=" + quote(str(value), safe="")
