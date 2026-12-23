# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from collections import OrderedDict
from typing import Any

from requests import PreparedRequest, Response, Session
from requests.adapters import BaseAdapter

_MAX_RESPONSE_SIZE = 4 * 1024 * 1024
# urllib3 < 2.6 decompresses each chunk in full, so keep chunks small.
_READ_CHUNK_SIZE = 4096


class _TruncatingAdapter(BaseAdapter):
    """Truncates response bodies to a maximum size, before requests itself can read them."""

    def __init__(self, adapter: BaseAdapter) -> None:
        super().__init__()
        self._adapter = adapter

    def send(
        self,
        request: PreparedRequest,
        stream: bool = False,
        timeout: Any = None,
        verify: Any = True,
        cert: Any = None,
        proxies: Any = None,
    ) -> Response:
        response = self._adapter.send(request, stream=True, timeout=timeout, verify=verify, cert=cert, proxies=proxies)
        # Authentication handlers resend requests through this attribute.
        response.connection = self
        body = bytearray()
        for chunk in response.iter_content(_READ_CHUNK_SIZE):
            body += chunk
            if len(body) > _MAX_RESPONSE_SIZE:
                response.close()
                break
        # pylint: disable-next=protected-access
        response._content = bytes(body[:_MAX_RESPONSE_SIZE])
        return response

    def close(self) -> None:
        self._adapter.close()


def _truncate_responses(session: Session) -> Session:
    """Return a shallow copy of *session* that truncates responses, so other uses of *session* are unaffected."""
    # copy.copy() would drop attributes defined by Session subclasses.
    limited = object.__new__(type(session))
    limited.__dict__.update(session.__dict__)
    limited.adapters = OrderedDict(
        (prefix, _TruncatingAdapter(adapter)) for prefix, adapter in session.adapters.items()
    )
    return limited
