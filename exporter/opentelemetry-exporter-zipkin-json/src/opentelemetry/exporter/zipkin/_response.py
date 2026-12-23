# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from collections.abc import Callable
from typing import Any

import requests

_MAX_RESPONSE_SIZE = 4 * 1024 * 1024
# urllib3 < 2.6 decompresses each chunk in full, so keep chunks small.
_READ_CHUNK_SIZE = 4096


def _truncate_body(response: requests.Response, **_kwargs: Any) -> None:
    body = bytearray()
    for chunk in response.iter_content(_READ_CHUNK_SIZE):
        body += chunk
        if len(body) > _MAX_RESPONSE_SIZE:
            response.close()
            break
    # pylint: disable-next=protected-access
    response._content = bytes(body[:_MAX_RESPONSE_SIZE])


def _truncating_hooks(session: requests.Session) -> dict[str, list[Callable[..., Any]]]:
    """Return request hooks that truncate response bodies, followed by the hooks of *session*.

    A hook also covers redirect bodies, which requests reads in full even when streaming.
    """
    session_hooks = session.hooks.get("response") or []
    if callable(session_hooks):
        session_hooks = [session_hooks]
    return {"response": [_truncate_body, *session_hooks]}
