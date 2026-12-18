# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import asyncio
import contextvars
import unittest
from concurrent.futures import ThreadPoolExecutor

from opentelemetry import context
from opentelemetry.context import Context, ContextKey, set_values


class TestContextKeyAndSetValues(unittest.TestCase):
    def test_context_key_defaults_and_typing(self) -> None:
        flag = ContextKey("include_content", default=False)
        agent = ContextKey[str | None]("gen_ai.agent.name")
        nullable_with_default = ContextKey[str | None]("opt", default="fallback")

        # Default values when absent
        self.assertIs(flag.get(), False)
        self.assertIsNone(agent.get())
        self.assertEqual(nullable_with_default.get(), "fallback")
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

        # delete() restores fallback to default; deleting absent key is a no-op
        ctx_deleted = flag.delete(ctx)
        self.assertIs(flag.get(ctx_deleted), False)
        self.assertNotIn(flag.key, ctx_deleted)
        self.assertIs(flag.delete(ctx_deleted), ctx_deleted)

    def test_context_key_uniqueness_and_interop(self) -> None:
        key_a = ContextKey[str | None]("token")
        key_b = ContextKey[str | None]("token")
        self.assertNotEqual(key_a.key, key_b.key)
        self.assertNotEqual(key_a, key_b)
        self.assertEqual(key_a, key_a)
        self.assertEqual(hash(key_a), hash(key_a))
        self.assertIn("token", repr(key_a))

        ctx = key_a.set("secret")
        self.assertEqual(key_a.get(ctx), "secret")
        self.assertIsNone(key_b.get(ctx))
        # Interoperates with raw get_value / set_value via .key
        self.assertEqual(context.get_value(key_a.key, ctx), "secret")

    def test_context_key_raw_string_unique_false(self) -> None:
        shared_a = ContextKey[str | None]("shared.key", unique=False)
        shared_b = ContextKey[str | None]("shared.key", unique=False)
        shared_flag = ContextKey("shared.flag", default=False, unique=False)

        self.assertEqual(shared_a.name, "shared.key")
        self.assertEqual(shared_a.key, "shared.key")
        self.assertEqual(shared_a, shared_b)
        self.assertEqual(hash(shared_a), hash(shared_b))
        self.assertIs(shared_flag.get(), False)

        # Two instances with unique=False share the same Context slot
        ctx = shared_a.set("from-a")
        self.assertEqual(shared_b.get(ctx), "from-a")
        self.assertEqual(context.get_value("shared.key", ctx), "from-a")

        # Interoperates with raw string set_value / set_values
        raw_ctx = context.set_value("shared.key", "from-raw")
        self.assertEqual(shared_a.get(raw_ctx), "from-raw")
        batch_ctx = set_values({"shared.flag": True}, context=raw_ctx)
        self.assertIs(shared_flag.get(batch_ctx), True)

        # Can wrap an existing key created with create_key()
        existing = context.create_key("legacy_flag")
        wrapped = ContextKey(existing, default=False, unique=False)
        self.assertEqual(wrapped.key, existing)
        with wrapped.use(True):
            self.assertIs(context.get_value(existing), True)
            self.assertIs(wrapped.get(), True)
        self.assertIs(wrapped.get(), False)

        # delete() removes the raw key and falls back to default
        deleted = shared_flag.delete(batch_ctx)
        self.assertNotIn("shared.flag", deleted)
        self.assertIs(shared_flag.get(deleted), False)

    def test_context_key_use_block_and_decorators(self) -> None:
        agent = ContextKey[str | None]("agent")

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
        def sync_fn() -> str | None:
            return agent.get()

        @agent.use("async-dec")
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
        self.assertEqual(agent.get(ctx), "researcher")
        self.assertIs(include_content.get(ctx), True)
        self.assertEqual(context.get_value(raw_key, ctx), 42)
        self.assertIsNone(agent.get())

        # Propagates automatically with attach/detach and copy_context()
        token = context.attach(ctx)
        try:
            py_ctx = contextvars.copy_context()
        finally:
            context.detach(token)

        with ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(
                py_ctx.run,
                lambda: (agent.get(), include_content.get()),
            ).result()
        self.assertEqual(result, ("researcher", True))
