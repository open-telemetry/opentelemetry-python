# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Literal

from opentelemetry.exporter.http.transport._requests import (
    RequestsHTTPTransport,
)
from opentelemetry.exporter.otlp.common import http as _http
from opentelemetry.exporter.otlp.proto.http import (
    _OTLP_HTTP_HEADERS,
    Compression,
)
from opentelemetry.sdk.environment_variables import (
    _OTEL_PYTHON_EXPORTER_OTLP_HTTP_CREDENTIAL_PROVIDER,
    OTEL_EXPORTER_OTLP_CERTIFICATE,
    OTEL_EXPORTER_OTLP_CLIENT_CERTIFICATE,
    OTEL_EXPORTER_OTLP_CLIENT_KEY,
    OTEL_EXPORTER_OTLP_COMPRESSION,
    OTEL_EXPORTER_OTLP_ENDPOINT,
    OTEL_EXPORTER_OTLP_HEADERS,
    OTEL_EXPORTER_OTLP_TIMEOUT,
    parse_enum_env_var,
    parse_float_env_var,
    parse_string_env_var,
)
from opentelemetry.util._importlib_metadata import entry_points
from opentelemetry.util.re import parse_env_headers

if TYPE_CHECKING:
    import requests

    from opentelemetry.exporter.http.transport._base import BaseHTTPTransport

    _CredentialEnvVar = Literal[
        "OTEL_PYTHON_EXPORTER_OTLP_HTTP_LOGS_CREDENTIAL_PROVIDER",
        "OTEL_PYTHON_EXPORTER_OTLP_HTTP_TRACES_CREDENTIAL_PROVIDER",
        "OTEL_PYTHON_EXPORTER_OTLP_HTTP_METRICS_CREDENTIAL_PROVIDER",
    ]

_DEFAULT_ENDPOINT = "http://localhost:4318"
_DEFAULT_TIMEOUT = 10

# 64 MiB, in bytes.
_DEFAULT_MAX_REQUEST_SIZE = 64 * 1024 * 1024


class RequestPayloadTooLargeError(Exception):
    """A serialized OTLP request exceeded the configured ``max_request_size``.

    The class name is emitted as the ``error.type`` attribute on the exporter's
    failed-export metric, so renaming it changes observable telemetry.
    """


def _is_request_too_large(serialized_data: bytes, max_request_size: int) -> bool:
    """Return True if the serialized request exceeds a positive size limit.

    The size is measured on the uncompressed serialized request, matching the
    OTLP specification's "before compression" request-size limit. A
    ``max_request_size`` of ``0`` (or any non-positive value) disables the
    check.
    """
    return 0 < max_request_size < len(serialized_data)


def _load_session_from_envvar(
    cred_envvar: _CredentialEnvVar,
) -> requests.Session | None:
    _credential_env = parse_string_env_var(cred_envvar, _OTEL_PYTHON_EXPORTER_OTLP_HTTP_CREDENTIAL_PROVIDER)
    if _credential_env:
        try:
            # pylint: disable-next=import-outside-toplevel
            import requests  # noqa: PLC0415
        except ImportError as exc:
            raise ImportError(
                "The 'requests' package is required to load a credential "
                "provider session but is not installed. Install it with "
                "`pip install requests`."
            ) from exc

        try:
            maybe_session = next(
                iter(
                    entry_points(
                        group="opentelemetry_otlp_credential_provider",
                        name=_credential_env,
                    )
                )
            ).load()()
        except StopIteration:
            raise RuntimeError(
                f"Requested component '{_credential_env}' not found in "
                f"entry point 'opentelemetry_otlp_credential_provider'"
            )
        if isinstance(maybe_session, requests.Session):
            return maybe_session
        else:
            raise RuntimeError(
                f"Requested component '{_credential_env}' is of type {type(maybe_session)}"
                f" must be of type `requests.Session`."
            )
    return None


def _normalize_compression(
    compression: Compression | _http.Compression | None,
) -> _http.Compression | None:
    match compression:
        case Compression.NoCompression:
            return _http.Compression.NONE
        case Compression.Deflate:
            return _http.Compression.DEFLATE
        case Compression.Gzip:
            return _http.Compression.GZIP
        case _:
            return compression


def _resolve_endpoint(
    endpoint_env_var: str,
    default_path: Literal["v1/traces", "v1/metrics", "v1/logs"],
) -> str:
    if endpoint := parse_string_env_var(endpoint_env_var):
        return endpoint

    base_endpoint = parse_string_env_var(OTEL_EXPORTER_OTLP_ENDPOINT, default=_DEFAULT_ENDPOINT)

    return f"{base_endpoint.removesuffix('/')}/{default_path}"


def _resolve_headers(
    headers: Mapping[str, str] | None,
    headers_env_var: str,
) -> dict[str, str]:
    headers_ = {k.lower(): v for k, v in _OTLP_HTTP_HEADERS.items()}
    env_headers = parse_env_headers(
        parse_string_env_var(headers_env_var, OTEL_EXPORTER_OTLP_HEADERS, default=""),
        liberal=True,
    )
    headers_.update(env_headers)
    if headers:
        headers_.update({key.lower(): value for key, value in headers.items()})
    return headers_


def _resolve_timeout(
    timeout_env_var: str,
) -> float:
    return parse_float_env_var(timeout_env_var, OTEL_EXPORTER_OTLP_TIMEOUT, default=float(_DEFAULT_TIMEOUT))


def _resolve_compression(compression_env_var: str) -> _http.Compression:
    return _http.Compression(
        parse_enum_env_var(
            compression_env_var,
            OTEL_EXPORTER_OTLP_COMPRESSION,
            choices=tuple(compression.value for compression in _http.Compression),
            default=_http.Compression.NONE.value,
        )
    )


def _build_transport(
    certificate_file: str | None,
    client_key_file: str | None,
    client_certificate_file: str | None,
    certificate_env_var: str,
    client_key_env_var: str,
    client_certificate_env_var: str,
    session: requests.Session | None,
    max_response_size: int | None = None,
) -> BaseHTTPTransport:
    verify: bool | str = (
        certificate_file or parse_string_env_var(certificate_env_var, OTEL_EXPORTER_OTLP_CERTIFICATE) or True
    )
    client_key_file = client_key_file or parse_string_env_var(client_key_env_var, OTEL_EXPORTER_OTLP_CLIENT_KEY)
    client_certificate_file = client_certificate_file or parse_string_env_var(
        client_certificate_env_var, OTEL_EXPORTER_OTLP_CLIENT_CERTIFICATE
    )
    cert = (
        (client_certificate_file, client_key_file)
        if client_certificate_file and client_key_file
        else client_certificate_file
    )

    return RequestsHTTPTransport(verify=verify, cert=cert, session=session, max_response_size=max_response_size)
