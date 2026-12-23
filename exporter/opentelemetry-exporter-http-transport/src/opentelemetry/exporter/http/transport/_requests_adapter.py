# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

from collections import OrderedDict
from typing import TYPE_CHECKING, Any, cast

from requests import PreparedRequest, Response, Session
from requests.adapters import BaseAdapter

# pylint: disable-next=import-error
from opentelemetry.exporter.http.transport._base import _READ_CHUNK_SIZE, _read_body_with_limit

if TYPE_CHECKING:
    from requests.adapters import HTTPAdapter


class _LimitedAdapter(BaseAdapter):
    """Reads response bodies up to a maximum size, before requests itself can read them."""

    def __init__(self, adapter: BaseAdapter, max_response_size: int) -> None:
        super().__init__()
        self._adapter = adapter
        self._max_response_size = max_response_size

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
        response.connection = cast("HTTPAdapter", self)
        # pylint: disable-next=protected-access
        response._content = _read_body_with_limit(
            response, response.iter_content(_READ_CHUNK_SIZE), self._max_response_size
        )
        return response

    def close(self) -> None:
        self._adapter.close()


def _limit_session(session: Session, max_response_size: int) -> Session:
    """Return a shallow copy of *session* that limits response sizes, so other uses of *session* are unaffected."""
    # copy.copy() would drop attributes defined by Session subclasses.
    limited = object.__new__(type(session))
    limited.__dict__.update(session.__dict__)
    limited.adapters = OrderedDict(
        (prefix, _LimitedAdapter(adapter, max_response_size)) for prefix, adapter in session.adapters.items()
    )
    return limited
