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
        agent = ContextKey[str | None]("gen_ai.agent.name")
        nullable_with_default = ContextKey[str | None]("opt", default="fallback")

        # Default values when absent (explicitly typed via overloads)
        flag_val: bool = context.get_value(flag)
        agent_val: str | None = context.get_value(agent)
        opt_val: str | None = context.get_value(nullable_with_default)
        self.assertIs(flag_val, False)
        self.assertIsNone(agent_val)
        self.assertEqual(opt_val, "fallback")
        self.assertEqual(flag.name, "include_content")
        self.assertIs(flag.default, False)

        # Explicit set on snapshot without mutating ambient context
        ctx = flag.set(True)
        self.assertIs(flag.get(ctx), True)
        self.assertIs(context.get_value(flag, ctx), True)
        self.assertIs(flag.get(), False)

        # Setting an explicit falsy / None value does not fall back to default
        ctx_false = context.set_value(flag, False, ctx)
        self.assertIs(flag.get(ctx_false), False)
        ctx_none = nullable_with_default.set(None)
        self.assertIsNone(nullable_with_default.get(ctx_none))

    def test_context_key_uniqueness_and_interop(self) -> None:
        key_a = ContextKey[str | None]("token")
        key_b = ContextKey[str | None]("token")
        self.assertNotEqual(key_a.key, key_b.key)
        self.assertNotEqual(key_a, key_b)
        self.assertEqual(key_a, key_a)
        self.assertEqual(hash(key_a), hash(key_a))
        self.assertIn("token", repr(key_a))

        ctx = context.set_value(key_a, "secret")
        self.assertEqual(context.get_value(key_a, ctx), "secret")
        self.assertIsNone(context.get_value(key_b, ctx))
        # Interoperates with raw string get_value / set_value via .key
        self.assertEqual(context.get_value(key_a.key, ctx), "secret")

    def test_context_key_raw_string_unique_false(self) -> None:
        shared_a = ContextKey[str | None]("shared.key", unique=False)
        shared_b = ContextKey[str | None]("shared.key", unique=False)
        shared_flag = ContextKey("shared.flag", default=False, unique=False)

        self.assertEqual(shared_a.name, "shared.key")
        self.assertEqual(shared_a.key, "shared.key")
        self.assertEqual(shared_a, shared_b)
        self.assertEqual(hash(shared_a), hash(shared_b))
        self.assertIs(context.get_value(shared_flag), False)

        # Two instances with unique=False share the same Context slot
        ctx = context.set_value(shared_a, "from-a")
        self.assertEqual(context.get_value(shared_b, ctx), "from-a")
        self.assertEqual(context.get_value("shared.key", ctx), "from-a")

        # Interoperates with raw string set_value / set_values
        raw_ctx = context.set_value("shared.key", "from-raw")
        self.assertEqual(context.get_value(shared_a, raw_ctx), "from-raw")
        batch_ctx = set_values({"shared.flag": True}, context=raw_ctx)
        self.assertIs(context.get_value(shared_flag, batch_ctx), True)

        # Can wrap an existing key created with create_key()
        existing = context.create_key("legacy_flag")
        wrapped = ContextKey(existing, default=False, unique=False)
        self.assertEqual(wrapped.key, existing)
        with use_context(context.set_value(wrapped, True)):
            self.assertIs(context.get_value(existing), True)
            self.assertIs(context.get_value(wrapped), True)
        self.assertIs(context.get_value(wrapped), False)

    def test_use_context_block_and_exception(self) -> None:
        agent = ContextKey[str | None]("agent")
        outer_ctx = context.set_value(agent, "outer")
        self.assertIsNone(context.get_value(agent))

        with use_context(outer_ctx) as active:
            self.assertIs(active, outer_ctx)
            self.assertEqual(context.get_value(agent), "outer")
            with self.assertRaises(RuntimeError):
                with use_context(context.set_value(agent, "inner")):
                    self.assertEqual(context.get_value(agent), "inner")
                    raise RuntimeError("boom")
            self.assertEqual(context.get_value(agent), "outer")
        self.assertIsNone(context.get_value(agent))

    def test_use_context_decorator_sync_and_async(self) -> None:
        agent = ContextKey[str | None]("agent")

        @use_context(context.set_value(agent, "sync-dec"))
        def sync_fn() -> str | None:
            return context.get_value(agent)

        @use_context(context.set_value(agent, "async-dec"))
        async def async_fn() -> str | None:
            await asyncio.sleep(0)
            return context.get_value(agent)

        # Call twice to confirm decorator recreates CM per invocation
        self.assertEqual(sync_fn(), "sync-dec")
        self.assertEqual(sync_fn(), "sync-dec")
        self.assertIsNone(context.get_value(agent))

        self.assertEqual(asyncio.run(async_fn()), "async-dec")
        self.assertEqual(asyncio.run(async_fn()), "async-dec")
        self.assertIsNone(context.get_value(agent))

    def test_context_key_use_block_and_decorators_preserve_call_time_context(
        self,
    ) -> None:
        agent = ContextKey[str | None]("agent")
        tenant = ContextKey[str | None]("tenant")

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
        agent = ContextKey[str | None]("gen_ai.agent.name")
        include_content = ContextKey("include_content", default=False)
        raw_key = context.create_key("raw")

        # Empty mapping returns base context unchanged
        base = Context()
        self.assertIs(set_values({}, context=base), base)

        # Single-copy batch update mixing ContextKey and str keys
        ctx = set_values(
            {
                agent: "researcher",
                include_content: True,
                raw_key: 42,
            },
            context=base,
        )
        self.assertEqual(context.get_value(agent, ctx), "researcher")
        self.assertIs(context.get_value(include_content, ctx), True)
        self.assertEqual(context.get_value(raw_key, ctx), 42)
        self.assertIsNone(context.get_value(agent))

        # Propagates automatically with use_context() and copy_context()
        with use_context(ctx):
            py_ctx = contextvars.copy_context()

        with ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(
                py_ctx.run,
                lambda: (
                    context.get_value(agent),
                    context.get_value(include_content),
                ),
            ).result()
        self.assertEqual(result, ("researcher", True))
