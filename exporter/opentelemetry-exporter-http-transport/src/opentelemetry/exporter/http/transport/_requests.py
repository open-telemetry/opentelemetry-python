# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import functools
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

# pylint: disable-next=import-error
from opentelemetry.exporter.http.transport._base import (
    _READ_CHUNK_SIZE,
    BaseHTTPResult,
    BaseHTTPTransport,
    _read_body_with_limit,
    _resolve_max_response_size,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from typing import Any

    import requests
    from requests import Response


@functools.cache
def _get_connection_error_types() -> tuple[type[Exception], ...]:
    # pylint: disable-next=import-outside-toplevel
    import requests.exceptions  # noqa: PLC0415

    return (
        requests.exceptions.ConnectionError,
        requests.exceptions.ConnectTimeout,
        requests.exceptions.ReadTimeout,
        requests.exceptions.Timeout,
        requests.exceptions.SSLError,
        requests.exceptions.ProxyError,
    )


def _streaming_options(session: requests.Session, max_size: int) -> dict[str, Any]:
    def read_body(response: Response, **_kwargs: Any) -> None:
        # pylint: disable=protected-access
        if response._content_consumed and len(response.content) <= max_size:
            return
        try:
            response._content = _read_body_with_limit(None, response.iter_content(_READ_CHUNK_SIZE), max_size)
        finally:
            response.close()
        response._content_consumed = True

    # Requests installs auth hooks before request hooks. Digest reads the
    # challenge and may return a new response, so bound both responses.
    auth = session.auth
    options: dict[str, Any] = {}
    if callable(auth):

        def guarded_auth(request: requests.PreparedRequest) -> requests.PreparedRequest:
            request.register_hook("response", read_body)
            return auth(request)

        options["auth"] = guarded_auth

    # Request hooks replace session hooks and run before redirect handling,
    # which can consume a body even with allow_redirects=False.
    session_hooks = session.hooks.get("response") or []
    if callable(session_hooks):
        session_hooks = [session_hooks]
    hooks: list[Callable[..., Any]] = [read_body]
    for hook in session_hooks:
        hooks.extend((hook, read_body))
    options["hooks"] = {"response": hooks}
    return options


@dataclass(frozen=True, slots=True)
class RequestsHTTPResult(BaseHTTPResult):
    response: Response | None = field(default=None, hash=False, compare=False)

    def content(self) -> bytes:
        if self.response is None:
            return b""
        return self.response.content or b""

    def text(self) -> str:
        if self.response is None:
            return ""
        return self.response.text or ""

    def json(self) -> Any:
        if self.response is None:
            raise ValueError("No response available.")
        return self.response.json()

    def headers(self) -> Mapping[str, str]:
        if self.response is None:
            return {}
        return self.response.headers


class RequestsHTTPTransport(BaseHTTPTransport):
    def __init__(
        self,
        *,
        verify: bool | str = True,
        cert: str | tuple[str, str] | None = None,
        session: requests.Session | None = None,
        max_response_size: int | None = None,
        **kwargs: Any,
    ) -> None:
        # pylint: disable-next=import-outside-toplevel
        import requests  # noqa: PLC0415

        self._max_response_size = _resolve_max_response_size(max_response_size)
        self._session = session if session is not None else requests.Session()
        self._session.verify = verify
        if cert is not None:
            self._session.cert = cert

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
        data: bytes | None = None,
    ) -> BaseHTTPResult:
        try:
            response = self._session.request(
                method=method,
                url=url,
                headers=headers,
                data=data,
                timeout=timeout,
                allow_redirects=False,
                stream=True,
                **_streaming_options(self._session, self._max_response_size),
            )
        # pylint: disable-next=broad-exception-caught
        except Exception as error:
            # pylint: disable-next=unexpected-keyword-arg
            return RequestsHTTPResult(error=error)

        # pylint: disable-next=unexpected-keyword-arg
        return RequestsHTTPResult(
            status_code=response.status_code,
            reason=response.reason,
            response=response,
        )

    # pylint: disable-next=no-self-use
    def is_connection_error(self, exception: Exception | None) -> bool:
        return isinstance(exception, _get_connection_error_types())

    def close(self) -> None:
        self._session.close()
