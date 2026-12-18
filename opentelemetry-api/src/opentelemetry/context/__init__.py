# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import logging
import os
from collections.abc import Iterator, Mapping
from contextvars import Token
from typing import Any, Generic, TypeVar, overload
from uuid import uuid4

# pylint: disable=wrong-import-position
from opentelemetry.context.context import Context, _RuntimeContext
from opentelemetry.context.contextvars_context import ContextVarsRuntimeContext
from opentelemetry.environment_variables import OTEL_PYTHON_CONTEXT
from opentelemetry.util._decorator import _agnosticcontextmanager

logger = logging.getLogger(__name__)

_T = TypeVar("_T")


def _load_runtime_context() -> _RuntimeContext:
    """Initialize the RuntimeContext

    Returns:
        An instance of RuntimeContext.
    """
    configured_context = os.environ.get(OTEL_PYTHON_CONTEXT)
    if not configured_context:
        return ContextVarsRuntimeContext()

    # pylint: disable=import-outside-toplevel,no-name-in-module
    from opentelemetry.util._importlib_metadata import (  # noqa: PLC0415
        entry_points,
    )

    try:
        return next(iter(entry_points(group="opentelemetry_context", name=configured_context))).load()()
    except Exception:  # pylint: disable=broad-exception-caught
        logger.exception(
            "Failed to load context: %s, falling back to contextvars_context",
            configured_context,
        )
        return ContextVarsRuntimeContext()


_RUNTIME_CONTEXT = _load_runtime_context()


def create_key(keyname: str) -> str:
    """To allow cross-cutting concern to control access to their local state,
    the RuntimeContext API provides a function which takes a keyname as input,
    and returns a unique key.
    Args:
        keyname: The key name is for debugging purposes and is not required to be unique.
    Returns:
        A unique string representing the newly created key.
    """
    return keyname + "-" + str(uuid4())


class ContextKey(Generic[_T]):
    """A typed key for storing and retrieving values in an OpenTelemetry ``Context``.

    Supports both method-style access (``.get()``, ``.set()``, ``.use()``) and
    passing directly to :func:`get_value`, :func:`set_value`, or
    :func:`set_values`, providing static type safety, default values, and clear
    absent-vs-``None`` semantics while keeping state inside OpenTelemetry's
    immutable ``Context`` so it propagates automatically with
    :func:`get_current`, explicit ``context=...`` APIs (such as ``start_span``
    and ``SpanProcessor.on_start``), and ``contextvars.copy_context()``.

    By default (``unique=True``), each instance allocates a unique underlying
    key via :func:`create_key` to prevent accidental collisions. Pass
    ``unique=False`` to use ``name`` verbatim as the underlying ``Context``
    string key (for example, to share a well-known string key across decoupled
    packages or to wrap an existing key created with :func:`create_key`).

    When to use ``ContextKey`` vs. :class:`contextvars.ContextVar`:
        OpenTelemetry's ``Context`` is a single immutable snapshot restored as
        a whole when a scoped block exits, whereas each ``ContextVar`` is an
        independent mutable slot.

        * Use ``ContextKey`` for lexically scoped telemetry or cross-cutting
          state that should travel with OTel ``Context`` snapshots.
        * Use :class:`contextvars.ContextVar` for non-telemetry application or
          framework state, or when code inside a nested ``with`` block (such as
          ``start_as_current_span``) needs to imperatively set a value that
          must outlive that block (since exiting an OTel ``with`` block rolls
          back the entire ``Context`` snapshot).
    """

    __slots__ = ("_default", "_key", "_name")

    def __init__(
        self,
        name: str,
        *,
        default: _T = None,  # type: ignore[assignment]
        unique: bool = True,
    ) -> None:
        self._name = name
        self._key = create_key(name) if unique else name
        self._default: _T = default

    @property
    def name(self) -> str:
        """The human-readable name of this key."""
        return self._name

    @property
    def key(self) -> str:
        """The underlying string key stored in ``Context``."""
        return self._key

    @property
    def default(self) -> _T:
        """The default value returned when this key is absent from a ``Context``."""
        return self._default

    def get(self, context: Context | None = None) -> _T:
        """Retrieve this key's value from ``context`` (or the current Context).

        Args:
            context: Context to read from; if None, reads :func:`get_current`.

        Returns:
            The stored value if present, otherwise :attr:`default`.
        """
        return get_value(self, context=context)

    def set(self, value: _T, context: Context | None = None) -> Context:
        """Return a new ``Context`` with this key set to ``value``.

        Does not attach the returned ``Context``; pass it to :func:`use_context`
        or :func:`attach`, or use :meth:`use` for scoped activation.

        Args:
            value: The value to associate with this key.
            context: Context to copy; if None, copies :func:`get_current`.

        Returns:
            A new immutable ``Context`` containing ``value``.
        """
        return set_value(self, value, context=context)

    @_agnosticcontextmanager
    def use(self, value: _T, context: Context | None = None) -> Iterator[Context]:
        """Activate a ``Context`` with this key set to ``value`` for a ``with`` block or decorated function.

        Supports both synchronous and ``async def`` functions when used as a
        decorator. Do not hold this context manager open across a ``yield`` in
        a generator or async generator.

        Args:
            value: The value to associate with this key while active.
            context: Base context to copy; if None, copies :func:`get_current`.

        Yields:
            The newly activated ``Context``.
        """
        with use_context(set_value(self, value, context=context)) as ctx:
            yield ctx

    def __eq__(self, other: object) -> bool:
        if isinstance(other, ContextKey):
            return self._key == other._key
        return NotImplemented

    def __hash__(self) -> int:
        return hash(self._key)

    def __repr__(self) -> str:
        return f"ContextKey(name={self._name!r}, key={self._key!r})"


@overload
def get_value(key: ContextKey[_T], context: Context | None = None) -> _T: ...


@overload
def get_value(key: str, context: Context | None = None) -> object: ...


def get_value(
    key: str | ContextKey[Any],
    context: Context | None = None,
) -> object:
    """To access the local state of a concern, the RuntimeContext API
    provides a function which takes a context and a key as input,
    and returns a value.

    When ``key`` is a :class:`ContextKey`, returns the stored value if present
    (preserving explicit ``None`` values) or ``key.default`` if absent.

    Args:
        key: The key of the value to retrieve (a string key or :class:`ContextKey`).
        context: The context from which to retrieve the value, if None, the current context is used.

    Returns:
        The value associated with the key.
    """
    target = get_current() if context is None else context
    if isinstance(key, ContextKey):
        if key.key in target:
            return target[key.key]
        return key.default
    return target.get(key)


@overload
def set_value(
    key: ContextKey[_T],
    value: _T,
    context: Context | None = None,
) -> Context: ...


@overload
def set_value(
    key: str,
    value: object,
    context: Context | None = None,
) -> Context: ...


def set_value(
    key: str | ContextKey[Any],
    value: object,
    context: Context | None = None,
) -> Context:
    """To record the local state of a cross-cutting concern, the
    RuntimeContext API provides a function which takes a context, a
    key, and a value as input, and returns an updated context
    which contains the new value.

    Args:
        key: The key of the entry to set (a string key or :class:`ContextKey`).
        value: The value of the entry to set.
        context: The context to copy, if None, the current context is used.

    Returns:
        A new `Context` containing the value set.
    """
    if context is None:
        context = get_current()
    new_values = context.copy()
    raw_key = key.key if isinstance(key, ContextKey) else key
    new_values[raw_key] = value
    return Context(new_values)


def set_values(
    values: Mapping[str | ContextKey[Any], object],
    context: Context | None = None,
) -> Context:
    """Return a new ``Context`` with multiple entries set in a single copy.

    Accepts both plain string keys (such as those from :func:`create_key`) and
    :class:`ContextKey` instances.

    Args:
        values: Mapping of keys to values to set.
        context: The context to copy; if None, the current context is used.

    Returns:
        A new ``Context`` containing all entries from ``values`` (or ``context``
        unchanged when ``values`` is empty).
    """
    target = get_current() if context is None else context
    if not values:
        return target
    new_values = target.copy()
    for key, value in values.items():
        raw_key = key.key if isinstance(key, ContextKey) else key
        new_values[raw_key] = value
    return Context(new_values)


def get_current() -> Context:
    """To access the context associated with program execution,
    the Context API provides a function which takes no arguments
    and returns a Context.

    Returns:
        The current `Context` object.
    """
    return _RUNTIME_CONTEXT.get_current()


def attach(context: Context) -> Token[Context]:
    """Associates a Context with the caller's current execution unit. Returns
    a token that can be used to restore the previous Context.

    When multiple contexts are attached in the same execution unit, their
    tokens must be detached in reverse (LIFO) order; see `detach`.

    Args:
        context: The Context to set as current.

    Returns:
        A token that can be used with `detach` to reset the context.
    """
    return _RUNTIME_CONTEXT.attach(context)


def detach(token: Token[Context]) -> None:
    """Resets the Context associated with the caller's current execution unit
    to the value it had before attaching a specified Context.

    Tokens must be detached in the reverse (LIFO) order in which they were
    attached. Under the default ``contextvars`` runtime context, detaching
    out of order within the same execution unit silently restores a stale
    context without raising or logging an error (for example, attaching
    ``A`` then ``B`` and detaching ``A`` then ``B`` leaves ``A`` active),
    unlike detaching a token created in a different ``contextvars.Context``,
    which logs an error and leaves the current context unchanged.

    Args:
        token: The Token that was returned by a previous call to attach a Context.
    """
    try:
        _RUNTIME_CONTEXT.detach(token)
    except Exception:  # pylint: disable=broad-exception-caught
        logger.exception("Failed to detach context")


@_agnosticcontextmanager
def use_context(context: Context) -> Iterator[Context]:
    """Activate ``context`` for the duration of a ``with`` block or decorated function.

    Supports both synchronous and ``async def`` functions when used as a
    decorator. Do not hold this context manager open across a ``yield`` in a
    generator or async generator, as detaching after ``yield`` can leak context
    to the consumer or fail when finalized in another task.

    Args:
        context: The Context to activate.

    Yields:
        The activated ``context``.
    """
    token = attach(context)
    try:
        yield context
    finally:
        detach(token)


# FIXME This is a temporary location for the suppress instrumentation key.
# Once the decision around how to suppress instrumentation is made in the
# spec, this key should be moved accordingly.
_ON_EMIT_RECURSION_COUNT_KEY = create_key("on_emit_recursion_count")
_SUPPRESS_INSTRUMENTATION_KEY = create_key("suppress_instrumentation")
_SUPPRESS_HTTP_INSTRUMENTATION_KEY = create_key("suppress_http_instrumentation")

__all__ = [
    "Context",
    "ContextKey",
    "attach",
    "create_key",
    "detach",
    "get_current",
    "get_value",
    "set_value",
    "set_values",
    "use_context",
]
