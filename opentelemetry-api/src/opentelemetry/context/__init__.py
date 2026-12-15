# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import functools
import inspect
import logging
import os
from collections.abc import (
    AsyncGenerator,
    AsyncIterable,
    AsyncIterator,
    Awaitable,
    Callable,
    Generator,
    Iterable,
    Iterator,
)
from contextvars import Token
from typing import Any, ParamSpec, TypeVar, cast, overload
from uuid import uuid4

# pylint: disable=wrong-import-position
from opentelemetry.context.context import Context, _RuntimeContext
from opentelemetry.context.contextvars_context import ContextVarsRuntimeContext
from opentelemetry.environment_variables import OTEL_PYTHON_CONTEXT
from opentelemetry.util._decorator import _agnosticcontextmanager

logger = logging.getLogger(__name__)

_T = TypeVar("_T")
_S = TypeVar("_S")
_R = TypeVar("_R")
_P = ParamSpec("_P")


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


def get_value(key: str, context: Context | None = None) -> object:
    """To access the local state of a concern, the RuntimeContext API
    provides a function which takes a context and a key as input,
    and returns a value.

    Args:
        key: The key of the value to retrieve.
        context: The context from which to retrieve the value, if None, the current context is used.

    Returns:
        The value associated with the key.
    """
    return context.get(key) if context is not None else get_current().get(key)


def set_value(key: str, value: object, context: Context | None = None) -> Context:
    """To record the local state of a cross-cutting concern, the
    RuntimeContext API provides a function which takes a context, a
    key, and a value as input, and returns an updated context
    which contains the new value.

    Args:
        key: The key of the entry to set.
        value: The value of the entry to set.
        context: The context to copy, if None, the current context is used.

    Returns:
        A new `Context` containing the value set.
    """
    if context is None:
        context = get_current()
    new_values = context.copy()
    new_values[key] = value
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
    generator or async generator; use :func:`wrap_generator` or
    :func:`wrap_async_generator` instead so context is detached before yielding
    control back to the caller.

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


async def wrap_coroutine(coro: Awaitable[_T], context: Context) -> _T:
    """Await ``coro`` with ``context`` attached for the duration of the coroutine.

    Useful in wrappers that intercept a coroutine-returning call synchronously
    and need ``context`` to remain active when the returned coroutine is
    awaited later.

    Args:
        coro: The awaitable / coroutine to wrap.
        context: The Context to activate while ``coro`` runs.

    Returns:
        The awaited result of ``coro``.
    """
    token = attach(context)
    try:
        return await coro
    finally:
        detach(token)


@overload
def wrap_generator(gen: Generator[_T, _S, _R], context: Context) -> Generator[_T, _S, _R]: ...


@overload
def wrap_generator(gen: Iterable[_T], context: Context) -> Iterator[_T]: ...


def wrap_generator(gen: Iterable[_T], context: Context) -> Iterator[_T]:
    """Wrap a synchronous generator or iterable so ``context`` is active only while stepping it.

    Attaches ``context`` before each step (including calling ``iter(gen)`` on
    the first step) and detaches it before yielding each item back to the
    caller, preventing context leaks into the consumer's loop and avoiding
    out-of-order ``detach`` errors when generators are interleaved or closed
    early. Any context changes left current by ``gen`` when it yields are
    carried into its next step (and ``close()``) rather than being reset to
    the initial ``context``, while remaining isolated from the consumer.
    Forwards ``send()``, ``throw()``, ``close()``, and the generator's return
    value when ``gen`` is a full generator.

    Args:
        gen: The generator, iterator, or iterable to wrap.
        context: The Context to activate while advancing or closing ``gen``.

    Returns:
        A generator yielding the items from ``gen``.
    """
    return _drive_generator(gen, context)


def _step_generator(
    iterator: Iterator[_T],
    send_value: Any,
    pending_exc: BaseException | None,
) -> _T:
    if pending_exc is not None:
        throw_fn = getattr(iterator, "throw", None)
        if throw_fn is None:
            raise pending_exc
        return throw_fn(pending_exc)
    if send_value is None:
        return next(iterator)
    send_fn = getattr(iterator, "send", None)
    if send_fn is None:
        raise TypeError(f"{type(iterator).__name__!r} object does not support send()")
    return send_fn(send_value)


def _drive_generator(gen: Iterable[_T], context: Context) -> Generator[_T, Any, Any]:
    active_ctx = context
    send_value: Any = None
    pending_exc: BaseException | None = None
    iterator: Iterator[_T] | None = None
    while True:
        token = attach(active_ctx)
        try:
            if iterator is None:
                iterator = iter(gen)
            exc, pending_exc = pending_exc, None
            item = _step_generator(iterator, send_value, exc)
        except StopIteration as stop:
            return stop.value
        finally:
            active_ctx = get_current()
            detach(token)

        try:
            send_value = yield item
        except GeneratorExit:
            close_fn = getattr(iterator, "close", None)
            if close_fn is not None:
                token = attach(active_ctx)
                try:
                    close_fn()
                finally:
                    detach(token)
            raise
        except BaseException as exc:
            pending_exc = exc


@overload
def wrap_async_generator(agen: AsyncGenerator[_T, _S], context: Context) -> AsyncGenerator[_T, _S]: ...


@overload
def wrap_async_generator(agen: AsyncIterable[_T], context: Context) -> AsyncIterator[_T]: ...


def wrap_async_generator(agen: AsyncIterable[_T], context: Context) -> AsyncIterator[_T]:
    """Wrap an async generator or async iterable so ``context`` is active only while stepping it.

    Attaches ``context`` before each ``__aiter__`` / ``__anext__`` / ``asend`` /
    ``athrow`` / ``aclose`` step and detaches it before yielding each item back
    to the caller, preventing cross-task ``Failed to detach context`` errors and
    avoiding context leaks into the consumer's ``async for`` body. Any context
    changes left current by ``agen`` when it yields are carried into its next
    step (and ``aclose()``) rather than being reset to the initial ``context``,
    while remaining isolated from the consumer.

    Args:
        agen: The async generator, async iterator, or async iterable to wrap.
        context: The Context to activate while advancing or closing ``agen``.

    Returns:
        An async generator yielding the items from ``agen``.
    """
    return _drive_async_generator(agen, context)


async def _astep_async_generator(
    aiterator: AsyncIterator[_T],
    send_value: Any,
    pending_exc: BaseException | None,
) -> _T:
    if pending_exc is not None:
        athrow_fn = getattr(aiterator, "athrow", None)
        if athrow_fn is None:
            raise pending_exc
        return await athrow_fn(pending_exc)
    if send_value is None:
        return await anext(aiterator)
    asend_fn = getattr(aiterator, "asend", None)
    if asend_fn is None:
        raise TypeError(f"{type(aiterator).__name__!r} object does not support asend()")
    return await asend_fn(send_value)


async def _drive_async_generator(agen: AsyncIterable[_T], context: Context) -> AsyncGenerator[_T, Any]:
    active_ctx = context
    send_value: Any = None
    pending_exc: BaseException | None = None
    aiterator: AsyncIterator[_T] | None = None
    while True:
        token = attach(active_ctx)
        try:
            if aiterator is None:
                aiterator = aiter(agen)
            exc, pending_exc = pending_exc, None
            item = await _astep_async_generator(aiterator, send_value, exc)
        except StopAsyncIteration:
            return
        finally:
            active_ctx = get_current()
            detach(token)

        try:
            send_value = yield item
        except GeneratorExit:
            aclose_fn = getattr(aiterator, "aclose", None)
            if aclose_fn is not None:
                token = attach(active_ctx)
                try:
                    await aclose_fn()
                finally:
                    detach(token)
            raise
        except BaseException as exc:
            pending_exc = exc


def _callable_target(fn: Callable[..., Any]) -> Any:
    """Resolve ``functools.partial`` and callable class instances for ``inspect.is*function``."""
    target: Any = fn
    while True:
        if isinstance(target, functools.partial):
            target = target.func
            continue
        if (
            callable(target)
            and not inspect.isfunction(target)
            and not inspect.ismethod(target)
            and not inspect.isbuiltin(target)
            and not inspect.isclass(target)
        ):
            call = type(target).__call__
            if call is not target:
                target = call
                continue
        return target


def bind_callable(fn: Callable[_P, _R], context: Context | None = None) -> Callable[_P, _R]:
    """Bind ``context`` (defaulting to the current Context) to a callable.

    Useful for propagating OpenTelemetry Context across thread pools
    (``ThreadPoolExecutor``, ``loop.run_in_executor``), deferred callbacks,
    and scheduled jobs. Supports synchronous functions, ``async def``
    coroutines, synchronous generators, async generators, ``functools.partial``,
    and callable class instances.

    Args:
        fn: The callable to bind.
        context: The Context to attach on invocation; if None, captures
            :func:`get_current` at the time ``bind_callable`` is called.

    Returns:
        A wrapped callable that runs ``fn`` under the captured ``Context``.
    """
    captured = get_current() if context is None else context
    target = _callable_target(fn)

    if inspect.iscoroutinefunction(target):
        async_fn = cast("Callable[_P, Awaitable[Any]]", fn)

        @functools.wraps(fn)
        async def _async_wrapped(*args: _P.args, **kwargs: _P.kwargs) -> Any:
            token = attach(captured)
            try:
                return await async_fn(*args, **kwargs)
            finally:
                detach(token)

        return cast("Callable[_P, _R]", _async_wrapped)

    if inspect.isasyncgenfunction(target):
        asyncgen_fn = cast("Callable[_P, AsyncIterable[Any]]", fn)

        @functools.wraps(fn)
        def _asyncgen_wrapped(*args: _P.args, **kwargs: _P.kwargs) -> Any:
            return wrap_async_generator(asyncgen_fn(*args, **kwargs), captured)

        return cast("Callable[_P, _R]", _asyncgen_wrapped)

    if inspect.isgeneratorfunction(target):
        gen_fn = cast("Callable[_P, Iterable[Any]]", fn)

        @functools.wraps(fn)
        def _gen_wrapped(*args: _P.args, **kwargs: _P.kwargs) -> Any:
            return wrap_generator(gen_fn(*args, **kwargs), captured)

        return cast("Callable[_P, _R]", _gen_wrapped)

    @functools.wraps(fn)
    def _wrapped(*args: _P.args, **kwargs: _P.kwargs) -> _R:
        token = attach(captured)
        try:
            return fn(*args, **kwargs)
        finally:
            detach(token)

    return _wrapped


# FIXME This is a temporary location for the suppress instrumentation key.
# Once the decision around how to suppress instrumentation is made in the
# spec, this key should be moved accordingly.
_ON_EMIT_RECURSION_COUNT_KEY = create_key("on_emit_recursion_count")
_SUPPRESS_INSTRUMENTATION_KEY = create_key("suppress_instrumentation")
_SUPPRESS_HTTP_INSTRUMENTATION_KEY = create_key("suppress_http_instrumentation")

__all__ = [
    "Context",
    "attach",
    "bind_callable",
    "create_key",
    "detach",
    "get_current",
    "get_value",
    "set_value",
    "use_context",
    "wrap_async_generator",
    "wrap_coroutine",
    "wrap_generator",
]
