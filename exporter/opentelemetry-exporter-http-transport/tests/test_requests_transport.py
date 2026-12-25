# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

import gzip
import io
import unittest
from json import JSONDecodeError
from unittest.mock import patch

import requests
import requests.auth
import requests.exceptions
import requests.structures
from mocket import Mocket, Mocketizer, mocketize
from mocket.mocks.mockhttp import Entry, Response

# pylint: disable-next=import-error
from opentelemetry.exporter.http.transport._base import ResponseTooLargeError

# pylint: disable-next=import-error
from opentelemetry.exporter.http.transport._requests import (
    RequestsHTTPResult,
    RequestsHTTPTransport,
)

_TEST_URL = "http://example.test/v1/traces"


class TestRequestsHTTPResult(unittest.TestCase):
    @mocketize
    def test_content_returns_body(self):
        Entry.single_register(Entry.POST, _TEST_URL, status=200, body="hello")
        result = RequestsHTTPTransport().request("POST", _TEST_URL)
        self.assertEqual(result.content(), b"hello")

    def test_content_returns_empty_bytes_when_no_response(self):
        result = RequestsHTTPResult(status_code=200, reason="OK")
        self.assertEqual(result.content(), b"")

    @mocketize
    def test_content_returns_empty_bytes_for_empty_body(self):
        Entry.single_register(Entry.POST, _TEST_URL, status=204)
        result = RequestsHTTPTransport().request("POST", _TEST_URL)
        self.assertEqual(result.content(), b"")

    @mocketize
    def test_text_uses_response_text(self):
        Entry.single_register(
            Entry.POST,
            _TEST_URL,
            status=200,
            body="hello",
        )
        result = RequestsHTTPTransport().request("POST", _TEST_URL)
        self.assertEqual(result.text(), "hello")

    def test_text_returns_empty_string_when_no_response(self):
        result = RequestsHTTPResult(status_code=200, reason="OK")
        self.assertEqual(result.text(), "")

    @mocketize
    def test_text_returns_empty_string_for_empty_body(self):
        Entry.single_register(Entry.POST, _TEST_URL, status=204)
        result = RequestsHTTPTransport().request("POST", _TEST_URL)
        self.assertEqual(result.text(), "")

    @mocketize
    def test_json_uses_response_json(self):
        Entry.single_register(
            Entry.POST,
            _TEST_URL,
            status=200,
            body='{"key": "val"}',
            headers={"Content-Type": "application/json"},
        )
        result = RequestsHTTPTransport().request("POST", _TEST_URL)
        self.assertEqual(result.json(), {"key": "val"})

    def test_json_raises_when_no_response(self):
        result = RequestsHTTPResult(status_code=200, reason="OK")
        self.assertRaises(ValueError, result.json)

    @mocketize
    def test_json_raises_for_malformed_json(self):
        Entry.single_register(
            Entry.POST,
            _TEST_URL,
            status=200,
            body="not json",
            headers={"Content-Type": "application/json"},
        )
        result = RequestsHTTPTransport().request("POST", _TEST_URL)
        self.assertRaises(JSONDecodeError, result.json)

    @mocketize
    def test_headers_returns_response_headers(self):
        Entry.single_register(
            Entry.POST,
            _TEST_URL,
            status=200,
            headers={"X-Custom": "value"},
        )
        result = RequestsHTTPTransport().request("POST", _TEST_URL)
        self.assertEqual(result.headers()["X-Custom"], "value")

    def test_headers_returns_empty_dict_when_no_response(self):
        result = RequestsHTTPResult(status_code=200, reason="OK")
        self.assertEqual(result.headers(), {})

    @mocketize
    def test_headers_are_case_insensitive(self):
        Entry.single_register(
            Entry.POST,
            _TEST_URL,
            status=200,
            headers={"X-Custom": "value"},
        )
        result = RequestsHTTPTransport().request("POST", _TEST_URL)
        headers = result.headers()
        self.assertEqual(headers["x-custom"], "value")
        self.assertEqual(headers["X-CUSTOM"], "value")
        self.assertEqual(headers["X-Custom"], "value")


# pylint: disable=protected-access,no-self-use
class TestRequestsHTTPTransport(unittest.TestCase):
    def test_request_returns_status_code_and_reason(self):
        cases = [
            (200, "OK"),
            (400, "Bad Request"),
            (503, "Service Unavailable"),
        ]
        for status_code, reason in cases:
            with self.subTest(status_code=status_code):
                with Mocketizer():
                    Entry.single_register(Entry.POST, _TEST_URL, status=status_code)
                    transport = RequestsHTTPTransport()
                    result = transport.request("POST", _TEST_URL)
                    self.assertEqual(result.status_code, status_code)
                    self.assertEqual(result.reason, reason)
                    self.assertIsNone(result.error)

    @mocketize
    def test_request_forwards_headers(self):
        headers = {
            "content-type": "application/x-protobuf",
            "x-custom": "value",
        }
        Entry.single_register(Entry.POST, _TEST_URL, status=200)
        transport = RequestsHTTPTransport()
        result = transport.request("POST", _TEST_URL, headers=headers)
        self.assertEqual(result.status_code, 200)
        req = Mocket.last_request()
        for key, value in headers.items():
            self.assertEqual(req.headers[key], value)

    @mocketize
    def test_request_forwards_data(self):
        Entry.single_register(Entry.POST, _TEST_URL, status=200)
        transport = RequestsHTTPTransport()
        result = transport.request("POST", _TEST_URL, data=b"payload")
        self.assertEqual(result.status_code, 200)
        self.assertEqual(Mocket.last_request().body, "payload")

    def test_request_passes_timeout(self):
        cases = [
            3.5,
            None,
        ]
        for timeout in cases:
            with self.subTest(timeout=timeout):
                with patch("requests.Session.request") as mock_request:
                    RequestsHTTPTransport().request("POST", _TEST_URL, timeout=timeout)
                timeout_kwarg = mock_request.call_args.kwargs["timeout"]
                self.assertEqual(timeout_kwarg, timeout)

    def test_request_catches_exception(self):
        cases = [
            (RuntimeError("unexpected"), False),
            (requests.exceptions.ConnectionError("failed"), True),
        ]
        for error, expected_is_connection_error in cases:
            with self.subTest(error_type=type(error).__name__):
                with patch("requests.Session.request", side_effect=error):
                    transport = RequestsHTTPTransport()
                    result = transport.request("POST", _TEST_URL)
                self.assertIsNone(result.status_code)
                self.assertIsNone(result.reason)
                self.assertIs(result.error, error)
                self.assertEqual(
                    transport.is_connection_error(result.error),
                    expected_is_connection_error,
                )

    def test_is_connection_error(self):
        cases = [
            (requests.exceptions.ConnectionError("error"), True),
            (requests.exceptions.ConnectTimeout("error"), True),
            (requests.exceptions.ReadTimeout("error"), True),
            (requests.exceptions.Timeout("error"), True),
            (requests.exceptions.SSLError("error"), True),
            (requests.exceptions.ProxyError("error"), True),
            (requests.exceptions.HTTPError("error"), False),
            (requests.exceptions.RequestException("error"), False),
            (RuntimeError("error"), False),
            (ValueError("error"), False),
            (None, False),
        ]
        transport = RequestsHTTPTransport()
        for exception, expected in cases:
            with self.subTest(error_type=type(exception).__name__):
                self.assertEqual(transport.is_connection_error(exception), expected)

    def test_response_size_limit(self):
        limit = 10_000
        gzipped = {"Content-Encoding": "gzip"}
        for size in (limit - 1, limit, limit + 1):
            body = b"a" * size
            compressed = gzip.compress(body)
            chunked_body = b"%x\r\n%b\r\n0\r\n\r\n" % (len(compressed), compressed)
            cases = [
                ("plain", 200, {}, body),
                ("gzip", 200, gzipped, compressed),
                ("chunked gzip", 200, {**gzipped, "Transfer-Encoding": "chunked"}, chunked_body),
                ("redirect", 302, {**gzipped, "Location": "/next"}, compressed),
            ]
            for name, status, headers, payload in cases:
                with self.subTest(name, size=size), Mocketizer():
                    Entry.single_register(Entry.POST, _TEST_URL, status=status, headers=headers, body=payload)
                    transport = RequestsHTTPTransport(max_response_size=limit)
                    result = transport.request("POST", _TEST_URL)
                    self.assertEqual(len(Mocket.request_list()), 1)
                    if size > limit:
                        self.assertIsInstance(result.error, ResponseTooLargeError)
                        self.assertIsNone(result.status_code)
                        self.assertFalse(transport.is_connection_error(result.error))
                    else:
                        self.assertIsNone(result.error)
                        self.assertEqual(result.content(), body)

    @patch("requests.adapters.HTTPAdapter.send")
    def test_stream_stops_and_closes_response(self, send):
        for error in (None, requests.exceptions.ConnectionError("read failed"), ResponseTooLargeError()):
            with self.subTest(error=error):
                response = requests.Response()
                response.status_code = 200
                response.raw = io.BytesIO()
                send.return_value = response

                def chunks(error=error):
                    yield b"abc"
                    if isinstance(error, ResponseTooLargeError):
                        yield b"d"
                        self.fail("Read past the limit")
                    if error:
                        raise error

                with (
                    patch.object(response, "iter_content", return_value=chunks()),
                    patch.object(response, "close", wraps=response.close) as close,
                ):
                    result = RequestsHTTPTransport(max_response_size=3).request("POST", _TEST_URL)
                close.assert_called_once()
                if error:
                    self.assertIsInstance(result.error, type(error))
                else:
                    self.assertEqual(result.content(), b"abc")

    def test_digest_retry_response_is_limited_before_session_hooks(self):
        for body in (b"123", b"1234"):
            with self.subTest(body=body), Mocketizer():
                Entry.register(
                    Entry.POST,
                    _TEST_URL,
                    Response(
                        status=401,
                        headers={"WWW-Authenticate": 'Digest realm="test", nonce="abc", qop="auth"'},
                        body=b"ok",
                    ),
                    Response(status=200, body=body),
                )
                session = requests.Session()
                session.auth = requests.auth.HTTPDigestAuth("user", "password")
                seen = []
                hooks = [
                    lambda r, seen=seen, **kw: seen.append(b"".join(r.iter_content(1))),
                    lambda r, seen=seen, **kw: seen.append(r.text),
                ]
                session.hooks["response"] = hooks.copy()
                result = RequestsHTTPTransport(session=session, max_response_size=3).request("POST", _TEST_URL)
                self.assertEqual(len(Mocket.request_list()), 2)
                self.assertEqual(session.hooks["response"], hooks)
                if len(body) > 3:
                    self.assertIsInstance(result.error, ResponseTooLargeError)
                    self.assertEqual(seen, [])
                else:
                    self.assertEqual(seen, [b"123", "123"])
                    self.assertEqual(result.json(), 123)
                    self.assertEqual(result.content(), body)

    def test_max_response_size_validation(self):
        self.assertEqual(RequestsHTTPTransport()._max_response_size, 4 * 1024 * 1024)
        for value in (0, -1):
            with self.subTest(value=value), self.assertRaises(ValueError):
                RequestsHTTPTransport(max_response_size=value)

    @mocketize
    def test_oversized_digest_challenge_is_not_answered(self):
        Entry.single_register(
            Entry.POST,
            _TEST_URL,
            status=401,
            headers={"WWW-Authenticate": 'Digest realm="test", nonce="abc", qop="auth"'},
            body=b"too large",
        )
        session = requests.Session()
        session.auth = requests.auth.HTTPDigestAuth("user", "password")
        result = RequestsHTTPTransport(session=session, max_response_size=1).request("POST", _TEST_URL)
        self.assertIsInstance(result.error, ResponseTooLargeError)
        self.assertEqual(len(Mocket.request_list()), 1)

    def test_verify_sets_session_verify(self):
        cases = [
            (True, True),
            (False, False),
            ("/path/to/ca.pem", "/path/to/ca.pem"),
        ]
        for verify, expected in cases:
            with self.subTest(verify=verify):
                transport = RequestsHTTPTransport(verify=verify)
                self.assertEqual(transport._session.verify, expected)

    def test_cert_none_does_not_set_session_cert(self):
        session = requests.Session()
        session.cert = "/path/to/session-cert.pem"
        transport = RequestsHTTPTransport(cert=None, session=session)
        self.assertEqual(transport._session.cert, "/path/to/session-cert.pem")

    def test_cert_sets_session_cert(self):
        cases = [
            "/path/to/cert.pem",
            ("/path/to/cert.pem", "/path/to/key.pem"),
        ]
        for cert in cases:
            with self.subTest(cert=cert):
                transport = RequestsHTTPTransport(cert=cert)
                self.assertEqual(transport._session.cert, cert)

    @mocketize
    def test_custom_session_preserves_slots_and_adapters(self):
        class TokenSession(requests.Session):
            __slots__ = ("token",)

            def __init__(self, token):
                super().__init__()
                self.token = token

            def request(self, *args, **kwargs):
                kwargs["headers"] = {"x-token": self.token}
                return super().request(*args, **kwargs)

        Entry.single_register(Entry.POST, _TEST_URL, status=200)
        session = TokenSession("secret")
        adapters = dict(session.adapters)
        result = RequestsHTTPTransport(verify=False, session=session).request("POST", _TEST_URL)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(Mocket.last_request().headers["x-token"], "secret")
        self.assertEqual(session.adapters, adapters)
        self.assertFalse(session.verify)

    def test_close_closes_session(self):
        with patch("requests.Session.close") as mock_close:
            RequestsHTTPTransport().close()
        mock_close.assert_called_once()
