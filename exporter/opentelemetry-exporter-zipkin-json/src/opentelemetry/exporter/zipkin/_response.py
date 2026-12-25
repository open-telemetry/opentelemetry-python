# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from collections.abc import Callable
from typing import Any

import requests

_MAX_RESPONSE_SIZE = 4 * 1024 * 1024
# urllib3 < 2.6 decompresses each chunk in full, so keep chunks small.
_READ_CHUNK_SIZE = 4096


def _streaming_options(session: requests.Session) -> dict[str, Any]:
    def read_body(response: requests.Response, **_kwargs: Any) -> None:
        # pylint: disable=protected-access
        if response._content_consumed and len(response.content) <= _MAX_RESPONSE_SIZE:
            return
        body = bytearray()
        try:
            for chunk in response.iter_content(_READ_CHUNK_SIZE):
                remaining = _MAX_RESPONSE_SIZE - len(body)
                body += chunk[:remaining]
                if len(chunk) > remaining:
                    break
        finally:
            response.close()
        response._content = bytes(body)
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
