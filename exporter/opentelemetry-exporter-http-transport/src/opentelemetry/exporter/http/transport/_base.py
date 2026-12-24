# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from typing import Any

    from urllib3 import BaseHTTPResponse

_DEFAULT_MAX_RESPONSE_SIZE: Final[int] = 4 * 1024 * 1024
# urllib3 < 2.6 decompresses each chunk in full, so keep chunks small.
_READ_CHUNK_SIZE: Final[int] = 4096


class ResponseTooLargeError(Exception):
    """A response body exceeded the configured ``max_response_size``."""


def _resolve_max_response_size(max_response_size: int | None) -> int:
    if max_response_size is None:
        return _DEFAULT_MAX_RESPONSE_SIZE
    if max_response_size < 1:
        raise ValueError(f"max_response_size must be positive, got {max_response_size}.")
    return max_response_size


def _read_body_with_limit(close_on_overflow: BaseHTTPResponse | None, chunks: Iterable[bytes], max_size: int) -> bytes:
    """Join decoded chunks, closing the optional response if the limit is exceeded."""
    body = bytearray()
    for chunk in chunks:
        if len(body) + len(chunk) > max_size:
            if close_on_overflow is not None:
                close_on_overflow.close()
            raise ResponseTooLargeError(f"Response body exceeds max_response_size of {max_size} bytes.")
        body += chunk
    return bytes(body)


@dataclass(frozen=True, slots=True)
class BaseHTTPResult(ABC):
    """Outcome of a single HTTP request made by a :class:`BaseHTTPTransport`.

    Either ``status_code`` and ``reason`` are populated (server responded),
    or ``error`` is set (request failed before a response was received).
    """

    status_code: int | None = None
    reason: str | None = None
    error: Exception | None = None

    @abstractmethod
    def content(self) -> bytes:
        """Return the raw response body.

        Implementations may raise an exception if the returned content is malformed.
        """

    @abstractmethod
    def headers(self) -> Mapping[str, str]:
        """Return the response headers.

        The returned mapping MUST be case-insensitive with respect to header
        keys. Headers with multiple values are represented as a single string
        of comma separated values.

        Implementations may raise an exception if the returned headers are malformed.
        """

    def text(self) -> str:
        """Return the response body decoded as UTF-8.

        Implementations may raise an exception if the returned string is malformed.
        """
        return self.content().decode("utf-8")

    def json(self) -> Any:
        """Return the response body parsed as JSON.

        Implementations may raise an exception if no response content
        is available or the returned JSON is malformed.
        """
        return json.loads(self.text())


class BaseHTTPTransport(ABC):
    """Abstract HTTP transport interface used by HTTP exporters."""

    @abstractmethod
    def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
        data: bytes | None = None,
    ) -> BaseHTTPResult:
        """Send an HTTP request and return the result.

        :param method: HTTP method (e.g. ``"POST"``).
        :param url: Target URL.
        :param headers: Optional HTTP headers to include in the request.
        :param timeout: Optional request timeout in seconds.
        :param data: Optional request body.
        :returns: A :class:`BaseHTTPResult` describing the outcome.
        """

    @abstractmethod
    def close(self) -> None:
        """Release any resources held by the transport."""

    @abstractmethod
    def is_connection_error(self, exception: Exception | None) -> bool:
        """Return ``True`` if the exception is a transport-level connection error."""
