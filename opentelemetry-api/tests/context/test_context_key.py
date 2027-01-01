# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import asyncio
import contextvars
import unittest
from concurrent.futures import ThreadPoolExecutor

from opentelemetry import context
from opentelemetry.context import Context, ContextKey, set_values, use_context


class TestContextKeyAndHelpers(unittest.TestCase):
    def setUp(self) -> None:
        self._base_token = context.attach(Context())

    def tearDown(self) -> None:
        context.detach(self._base_token)

    def test_context_key_defaults_and_typing(self) -> None:
        flag = ContextKey("include_content", default=False)
        agent = ContextKey[str | None]("gen_ai.agent.name", default=None)
        nullable_with_default = ContextKey[str | None]("opt", default="fallback")

        # default is a required keyword-only argument
        with self.assertRaises(TypeError):
            ContextKey("missing_default")  # type: ignore[call-arg]  # pylint: disable=missing-kwoa

        # Default values when absent (typed via ContextKey[T])
        flag_val: bool = flag.get()
        agent_val: str | None = agent.get()
        opt_val: str | None = nullable_with_default.get()
        self.assertIs(flag_val, False)
        self.assertIsNone(agent_val)
        self.assertEqual(opt_val, "fallback")
        self.assertEqual(flag.name, "include_content")
        self.assertIs(flag.default, False)

        # Explicit set on snapshot without mutating ambient context
        ctx = flag.set(True)
        self.assertIs(flag.get(ctx), True)
        self.assertIs(flag.get(), False)

        # Setting an explicit falsy / None value does not fall back to default
        ctx_false = flag.set(False, ctx)
        self.assertIs(flag.get(ctx_false), False)
        ctx_none = nullable_with_default.set(None)
        self.assertIsNone(nullable_with_default.get(ctx_none))

    def test_context_key_uniqueness_and_interop(self) -> None:
        key_a = ContextKey[str | None]("token", default=None)
        key_b = ContextKey[str | None]("token", default=None)
        self.assertNotEqual(key_a.key, key_b.key)
        self.assertNotEqual(key_a, key_b)
        self.assertEqual(key_a, key_a)
        self.assertEqual(hash(key_a), hash(key_a))
        self.assertIn("token", repr(key_a))

        ctx = key_a.set("secret")
        self.assertEqual(key_a.get(ctx), "secret")
        self.assertIsNone(key_b.get(ctx))
        # Interoperates with raw string get_value / set_value via .key
        self.assertEqual(context.get_value(key_a.key, ctx), "secret")
        raw_ctx = context.set_value(key_a.key, "from-raw")
        self.assertEqual(key_a.get(raw_ctx), "from-raw")

    def test_use_context_block_and_exception(self) -> None:
        agent = ContextKey[str | None]("agent", default=None)
        outer_ctx = agent.set("outer")
        self.assertIsNone(agent.get())

        with use_context(outer_ctx) as active:
            self.assertIs(active, outer_ctx)
            self.assertEqual(agent.get(), "outer")
            with self.assertRaises(RuntimeError):
                with use_context(agent.set("inner")):
                    self.assertEqual(agent.get(), "inner")
                    raise RuntimeError("boom")
            self.assertEqual(agent.get(), "outer")
        self.assertIsNone(agent.get())

    def test_use_context_decorator_sync_and_async(self) -> None:
        agent = ContextKey[str | None]("agent", default=None)

        @use_context(agent.set("sync-dec"))
        def sync_fn() -> str | None:
            return agent.get()

        @use_context(agent.set("async-dec"))
        async def async_fn() -> str | None:
            await asyncio.sleep(0)
            return agent.get()

        # Call twice to confirm decorator recreates CM per invocation
        self.assertEqual(sync_fn(), "sync-dec")
        self.assertEqual(sync_fn(), "sync-dec")
        self.assertIsNone(agent.get())

        self.assertEqual(asyncio.run(async_fn()), "async-dec")
        self.assertEqual(asyncio.run(async_fn()), "async-dec")
        self.assertIsNone(agent.get())

    def test_context_key_use_block_and_decorators_preserve_call_time_context(
        self,
    ) -> None:
        agent = ContextKey[str | None]("agent", default=None)
        tenant = ContextKey[str | None]("tenant", default=None)

        with agent.use("outer") as outer_ctx:
            self.assertEqual(agent.get(), "outer")
            self.assertEqual(agent.get(outer_ctx), "outer")
            with self.assertRaises(RuntimeError):
                with agent.use("inner"):
                    self.assertEqual(agent.get(), "inner")
                    raise RuntimeError("boom")
            self.assertEqual(agent.get(), "outer")
        self.assertIsNone(agent.get())

        @agent.use("sync-dec")
        def sync_fn() -> tuple[str | None, str | None]:
            return (agent.get(), tenant.get())

        @agent.use("async-dec")
        async def async_fn() -> tuple[str | None, str | None]:
            await asyncio.sleep(0)
            return (agent.get(), tenant.get())

        # Decorators snapshot call-time ambient context (preserving outer keys)
        with tenant.use("t1"):
            self.assertEqual(sync_fn(), ("sync-dec", "t1"))
        with tenant.use("t2"):
            self.assertEqual(sync_fn(), ("sync-dec", "t2"))
            self.assertEqual(asyncio.run(async_fn()), ("async-dec", "t2"))
        self.assertIsNone(agent.get())
        self.assertIsNone(tenant.get())

    def test_set_values_batch_and_propagation(self) -> None:
        agent = ContextKey[str | None]("gen_ai.agent.name", default=None)
        include_content = ContextKey("include_content", default=False)
        raw_key = context.create_key("raw")

        # Empty mapping returns base context unchanged
        base = Context()
        self.assertIs(set_values({}, context=base), base)

        # Typed dict variables with narrower key types (Mapping key invariance check)
        str_values = {"a": 1, "b": 2}
        ctx_str = set_values(str_values, context=base)
        self.assertEqual(context.get_value("a", ctx_str), 1)
        self.assertEqual(context.get_value("b", ctx_str), 2)

        typed_values = {include_content: True}
        ctx_typed = set_values(typed_values, context=base)
        self.assertIs(include_content.get(ctx_typed), True)

        # Single-copy batch update mixing ContextKey and str keys
        ctx = set_values(
            {
                agent: "researcher",
                include_content: True,
                raw_key: 42,
            },
            context=base,
        )
        self.assertEqual(agent.get(ctx), "researcher")
        self.assertIs(include_content.get(ctx), True)
        self.assertEqual(context.get_value(raw_key, ctx), 42)
        self.assertIsNone(agent.get())

        # Propagates automatically with use_context() and copy_context()
        with use_context(ctx):
            py_ctx = contextvars.copy_context()

        with ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(
                py_ctx.run,
                lambda: (
                    agent.get(),
                    include_content.get(),
                ),
            ).result()
        self.assertEqual(result, ("researcher", True))
