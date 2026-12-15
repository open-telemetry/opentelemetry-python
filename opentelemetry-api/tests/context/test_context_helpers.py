# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import asyncio
import functools
import unittest
from concurrent.futures import ThreadPoolExecutor

from opentelemetry import context
from opentelemetry.context import (
    Context,
    bind_callable,
    use_context,
    wrap_async_generator,
    wrap_coroutine,
    wrap_generator,
)


class TestContextHelpers(unittest.TestCase):
    def setUp(self) -> None:
        self._base_token = context.attach(Context())

    def tearDown(self) -> None:
        context.detach(self._base_token)

    def test_use_context_block_and_exception(self) -> None:
        key = context.create_key("k")
        ctx = context.set_value(key, "v1")
        self.assertIsNone(context.get_value(key))

        with use_context(ctx) as active:
            self.assertIs(active, ctx)
            self.assertEqual(context.get_value(key), "v1")
        self.assertIsNone(context.get_value(key))

        with self.assertRaises(RuntimeError):
            with use_context(ctx):
                self.assertEqual(context.get_value(key), "v1")
                raise RuntimeError("boom")
        self.assertIsNone(context.get_value(key))

    def test_use_context_decorator_sync_and_async(self) -> None:
        key = context.create_key("k")
        ctx = context.set_value(key, "dec")

        @use_context(ctx)
        def sync_fn() -> object:
            return context.get_value(key)

        @use_context(ctx)
        async def async_fn() -> object:
            await asyncio.sleep(0)
            return context.get_value(key)

        self.assertEqual(sync_fn(), "dec")
        self.assertIsNone(context.get_value(key))
        self.assertEqual(asyncio.run(async_fn()), "dec")
        self.assertIsNone(context.get_value(key))

    def test_wrap_coroutine_lifecycle_and_cancellation(self) -> None:
        key = context.create_key("k")
        ctx = context.set_value(key, "coro-val")
        seen_on_cancel: list[object] = []

        async def ok_coro() -> object:
            await asyncio.sleep(0)
            return context.get_value(key)

        async def slow_coro() -> None:
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                seen_on_cancel.append(context.get_value(key))
                raise

        async def run() -> object:
            wrapped = wrap_coroutine(ok_coro(), ctx)
            # Context is not active until awaited.
            self.assertIsNone(context.get_value(key))
            res = await wrapped
            self.assertIsNone(context.get_value(key))

            task = asyncio.create_task(wrap_coroutine(slow_coro(), ctx))
            await asyncio.sleep(0.01)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.assertIsNone(context.get_value(key))
            return res

        self.assertEqual(asyncio.run(run()), "coro-val")
        self.assertEqual(seen_on_cancel, ["coro-val"])

    def test_wrap_generator_yield_isolation_send_throw_close_return(self) -> None:
        key = context.create_key("k")
        ctx = context.set_value(key, "gen-val")
        seen_in_gen: list[object] = []
        seen_in_caller: list[object] = []
        handled_err: list[tuple[str, object]] = []

        def raw_gen():
            seen_in_gen.append(context.get_value(key))
            try:
                received = yield "chunk-1"
                seen_in_gen.append(context.get_value(key))
                yield f"chunk-2:{received}"
            except ValueError as exc:
                handled_err.append((str(exc), context.get_value(key)))
                yield "recovered"
            return "final-return"

        wrapped = wrap_generator(raw_gen(), ctx)
        self.assertEqual(next(wrapped), "chunk-1")
        seen_in_caller.append(context.get_value(key))

        self.assertEqual(wrapped.send("ack"), "chunk-2:ack")
        seen_in_caller.append(context.get_value(key))

        self.assertEqual(wrapped.throw(ValueError("oops")), "recovered")
        seen_in_caller.append(context.get_value(key))

        with self.assertRaises(StopIteration) as stop:
            next(wrapped)
        self.assertEqual(stop.exception.value, "final-return")
        self.assertEqual(seen_in_gen, ["gen-val", "gen-val"])
        self.assertEqual(seen_in_caller, [None, None, None])
        self.assertEqual(handled_err, [("oops", "gen-val")])

    def test_wrap_generator_interleaved_and_early_close(self) -> None:
        key = context.create_key("k")
        cleanup_seen: list[object] = []

        def make_gen():
            try:
                yield context.get_value(key)
                yield context.get_value(key)
            finally:
                cleanup_seen.append(context.get_value(key))

        g1 = wrap_generator(make_gen(), context.set_value(key, "g1"))
        g2 = wrap_generator(make_gen(), context.set_value(key, "g2"))

        self.assertEqual(next(g1), "g1")
        self.assertIsNone(context.get_value(key))
        self.assertEqual(next(g2), "g2")
        self.assertIsNone(context.get_value(key))

        g1.close()
        g2.close()
        self.assertEqual(cleanup_seen, ["g1", "g2"])
        self.assertIsNone(context.get_value(key))

    def test_wrap_generator_plain_iterator(self) -> None:
        key = context.create_key("k")
        ctx = context.set_value(key, "iter-val")

        class PlainIter:
            def __init__(self) -> None:
                self.i = 0

            def __iter__(self):
                return self

            def __next__(self):
                if self.i >= 2:
                    raise StopIteration
                self.i += 1
                return (self.i, context.get_value(key))

        self.assertEqual(
            list(wrap_generator(PlainIter(), ctx)),
            [(1, "iter-val"), (2, "iter-val")],
        )

    def test_wrap_async_generator_interleaved_cross_task_and_cancel(self) -> None:
        key = context.create_key("k")
        seen_on_cancel: list[object] = []
        cleanup_seen: list[object] = []

        async def make_agen():
            try:
                val = yield context.get_value(key)
                yield (val, context.get_value(key))
            except ValueError as exc:
                yield (f"err:{exc}", context.get_value(key))
            finally:
                cleanup_seen.append(context.get_value(key))

        async def slow_agen():
            try:
                yield context.get_value(key)
                await asyncio.sleep(10)
                yield context.get_value(key)
            except asyncio.CancelledError:
                seen_on_cancel.append(context.get_value(key))
                raise

        async def run():
            g1 = wrap_async_generator(make_agen(), context.set_value(key, "a1"))
            g2 = wrap_async_generator(make_agen(), context.set_value(key, "a2"))

            r1 = await anext(g1)
            self.assertIsNone(context.get_value(key))
            r2 = await anext(g2)
            self.assertIsNone(context.get_value(key))
            r1_send = await g1.asend("ping")
            r2_throw = await g2.athrow(ValueError("bad"))
            await g1.aclose()
            await g2.aclose()

            slow = wrap_async_generator(slow_agen(), context.set_value(key, "cross"))
            first = await asyncio.create_task(anext(slow))
            task_b = asyncio.create_task(anext(slow))
            await asyncio.sleep(0.01)
            task_b.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task_b
            await asyncio.create_task(slow.aclose())
            return r1, r2, r1_send, r2_throw, first

        with self.assertNoLogs("opentelemetry.context", level="ERROR"):
            r1, r2, r1_send, r2_throw, first = asyncio.run(run())
        self.assertEqual(r1, "a1")
        self.assertEqual(r2, "a2")
        self.assertEqual(r1_send, ("ping", "a1"))
        self.assertEqual(r2_throw, ("err:bad", "a2"))
        self.assertEqual(cleanup_seen, ["a1", "a2"])
        self.assertEqual(first, "cross")
        self.assertEqual(seen_on_cancel, ["cross"])

    def test_wrap_async_generator_plain_async_iterator(self) -> None:
        key = context.create_key("k")
        ctx = context.set_value(key, "aiter-val")

        class PlainAsyncIter:
            def __init__(self) -> None:
                self.i = 0

            def __aiter__(self):
                return self

            async def __anext__(self):
                if self.i >= 2:
                    raise StopAsyncIteration
                self.i += 1
                return (self.i, context.get_value(key))

        async def drain():
            return [x async for x in wrap_async_generator(PlainAsyncIter(), ctx)]

        self.assertEqual(asyncio.run(drain()), [(1, "aiter-val"), (2, "aiter-val")])

    def test_bind_callable_sync_async_gen_and_thread_pool(self) -> None:
        key = context.create_key("k")

        def sync_worker() -> object:
            return context.get_value(key)

        async def async_worker() -> object:
            await asyncio.sleep(0)
            return context.get_value(key)

        def gen_worker():
            yield context.get_value(key)

        async def agen_worker():
            yield context.get_value(key)

        with use_context(context.set_value(key, "bound")):
            b_sync = bind_callable(sync_worker)
            b_async = bind_callable(async_worker)
            b_gen = bind_callable(gen_worker)
            b_agen = bind_callable(agen_worker)

        # Outside scope, context is empty
        self.assertIsNone(context.get_value(key))

        with ThreadPoolExecutor(max_workers=1) as pool:
            self.assertIsNone(pool.submit(sync_worker).result())
            self.assertEqual(pool.submit(b_sync).result(), "bound")

        self.assertEqual(asyncio.run(b_async()), "bound")
        self.assertEqual(list(b_gen()), ["bound"])

        async def drain_agen():
            return [x async for x in b_agen()]

        self.assertEqual(asyncio.run(drain_agen()), ["bound"])
        self.assertIsNone(context.get_value(key))

    def test_wrap_generator_and_async_generator_iterables(self) -> None:
        key = context.create_key("k")
        ctx = context.set_value(key, "iterable-ctx")
        iter_seen: list[object] = []
        aiter_seen: list[object] = []

        # Plain list (WSGI response style Iterable, not an Iterator)
        self.assertEqual(list(wrap_generator([b"a", b"b"], ctx)), [b"a", b"b"])

        # Custom Iterable whose __iter__ reads active context
        class CustomIterable:
            def __iter__(self):
                iter_seen.append(context.get_value(key))
                yield context.get_value(key)

        self.assertEqual(list(wrap_generator(CustomIterable(), ctx)), ["iterable-ctx"])
        self.assertEqual(iter_seen, ["iterable-ctx"])

        # Custom AsyncIterable whose __aiter__ reads active context
        class CustomAsyncIterable:
            def __aiter__(self):
                aiter_seen.append(context.get_value(key))

                async def _gen():
                    yield context.get_value(key)

                return _gen()

        async def drain():
            return [x async for x in wrap_async_generator(CustomAsyncIterable(), ctx)]

        self.assertEqual(asyncio.run(drain()), ["iterable-ctx"])
        self.assertEqual(aiter_seen, ["iterable-ctx"])
        self.assertIsNone(context.get_value(key))

    def test_bind_callable_instances_and_partials(self) -> None:
        key = context.create_key("k")

        class SyncCallable:
            def __call__(self, prefix: str) -> tuple[str, object]:
                return (prefix, context.get_value(key))

        class AsyncCallable:
            async def __call__(self, prefix: str) -> tuple[str, object]:
                await asyncio.sleep(0)
                return (prefix, context.get_value(key))

        class GenCallable:
            def __call__(self, prefix: str):
                yield (prefix, context.get_value(key))

        class AsyncGenCallable:
            async def __call__(self, prefix: str):
                yield (prefix, context.get_value(key))

        with use_context(context.set_value(key, "inst-ctx")):
            b_sync = bind_callable(SyncCallable())
            b_async = bind_callable(AsyncCallable())
            b_gen = bind_callable(GenCallable())
            b_agen = bind_callable(AsyncGenCallable())
            b_partial_async = bind_callable(functools.partial(AsyncCallable(), "p"))
            b_partial_gen = bind_callable(functools.partial(GenCallable(), "pg"))

        self.assertIsNone(context.get_value(key))
        self.assertEqual(b_sync("s"), ("s", "inst-ctx"))
        self.assertEqual(asyncio.run(b_async("a")), ("a", "inst-ctx"))
        self.assertEqual(list(b_gen("g")), [("g", "inst-ctx")])
        self.assertEqual(asyncio.run(b_partial_async()), ("p", "inst-ctx"))
        self.assertEqual(list(b_partial_gen()), [("pg", "inst-ctx")])

        async def drain_agen():
            items = []
            async for item in b_agen("ag"):
                # Caller sees clean context between yields!
                self.assertIsNone(context.get_value(key))
                items.append(item)
            return items

        self.assertEqual(asyncio.run(drain_agen()), [("ag", "inst-ctx")])
        self.assertIsNone(context.get_value(key))

    def test_wrap_generator_preserves_inner_context_mutations_across_yields(self) -> None:
        outer_key = context.create_key("outer")
        inner_key = context.create_key("inner")
        outer_ctx = context.set_value(outer_key, "outer-val")
        cleanup_seen: list[tuple[object, object]] = []

        def gen():
            yield (context.get_value(outer_key), context.get_value(inner_key))
            with use_context(context.set_value(inner_key, "inner-val")):
                try:
                    yield (context.get_value(outer_key), context.get_value(inner_key))
                    yield (context.get_value(outer_key), context.get_value(inner_key))
                finally:
                    cleanup_seen.append((context.get_value(outer_key), context.get_value(inner_key)))
            yield (context.get_value(outer_key), context.get_value(inner_key))

        # Full run: inner mutation persists across yields and rolls back on exit
        seen: list[tuple[object, object]] = []
        for item in wrap_generator(gen(), outer_ctx):
            self.assertIsNone(context.get_value(outer_key))
            self.assertIsNone(context.get_value(inner_key))
            seen.append(item)

        self.assertEqual(
            seen,
            [
                ("outer-val", None),
                ("outer-val", "inner-val"),
                ("outer-val", "inner-val"),
                ("outer-val", None),
            ],
        )
        self.assertEqual(cleanup_seen, [("outer-val", "inner-val")])

        # Early close while inner scope is active: close() sees the rolled context
        cleanup_seen.clear()
        wrapped = wrap_generator(gen(), outer_ctx)
        self.assertEqual(next(wrapped), ("outer-val", None))
        self.assertEqual(next(wrapped), ("outer-val", "inner-val"))
        self.assertIsNone(context.get_value(inner_key))
        wrapped.close()
        self.assertEqual(cleanup_seen, [("outer-val", "inner-val")])
        self.assertIsNone(context.get_value(outer_key))
        self.assertIsNone(context.get_value(inner_key))

    def test_wrap_async_generator_preserves_inner_context_mutations_across_yields(self) -> None:
        outer_key = context.create_key("outer")
        inner_key = context.create_key("inner")
        outer_ctx = context.set_value(outer_key, "outer-val")
        cleanup_seen: list[tuple[object, object]] = []

        async def agen():
            yield (context.get_value(outer_key), context.get_value(inner_key))
            with use_context(context.set_value(inner_key, "inner-val")):
                try:
                    yield (context.get_value(outer_key), context.get_value(inner_key))
                    yield (context.get_value(outer_key), context.get_value(inner_key))
                finally:
                    cleanup_seen.append((context.get_value(outer_key), context.get_value(inner_key)))
            yield (context.get_value(outer_key), context.get_value(inner_key))

        async def run():
            # Full run: inner mutation persists across yields and rolls back on exit
            seen: list[tuple[object, object]] = []
            async for item in wrap_async_generator(agen(), outer_ctx):
                self.assertIsNone(context.get_value(outer_key))
                self.assertIsNone(context.get_value(inner_key))
                seen.append(item)

            # Early aclose while inner scope is active: aclose() sees rolled context
            early_cleanup_before = list(cleanup_seen)
            cleanup_seen.clear()
            wrapped = wrap_async_generator(agen(), outer_ctx)
            first = await anext(wrapped)
            second = await anext(wrapped)
            self.assertIsNone(context.get_value(inner_key))
            await wrapped.aclose()
            return seen, early_cleanup_before, first, second, list(cleanup_seen)

        with self.assertNoLogs("opentelemetry.context", level="ERROR"):
            seen, full_cleanup, first, second, early_cleanup = asyncio.run(run())

        self.assertEqual(
            seen,
            [
                ("outer-val", None),
                ("outer-val", "inner-val"),
                ("outer-val", "inner-val"),
                ("outer-val", None),
            ],
        )
        self.assertEqual(full_cleanup, [("outer-val", "inner-val")])
        self.assertEqual(first, ("outer-val", None))
        self.assertEqual(second, ("outer-val", "inner-val"))
        self.assertEqual(early_cleanup, [("outer-val", "inner-val")])
        self.assertIsNone(context.get_value(outer_key))
        self.assertIsNone(context.get_value(inner_key))
