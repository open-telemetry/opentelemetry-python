# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

import unittest
from abc import abstractmethod
from unittest.mock import Mock

import opentelemetry.trace as trace_api
from opentelemetry.context import Context, attach, detach, get_current, get_value
from opentelemetry.propagators.b3 import (  # pylint: disable=no-name-in-module,import-error
    _DEBUG_FLAG_KEY,
    B3MultiFormat,
    B3SingleFormat,
)
from opentelemetry.propagators.textmap import DefaultGetter
from opentelemetry.sdk import trace
from opentelemetry.sdk.trace import id_generator
from opentelemetry.trace.propagation import _SPAN_KEY


def get_child_parent_new_carrier(old_carrier, propagator):
    ctx = propagator.extract(old_carrier)
    parent_span_context = trace_api.get_current_span(ctx).get_span_context()

    parent = trace._Span("parent", parent_span_context)
    child = trace._Span(
        "child",
        trace_api.SpanContext(
            parent_span_context.trace_id,
            id_generator.RandomIdGenerator().generate_span_id(),
            is_remote=False,
            trace_flags=parent_span_context.trace_flags,
            trace_state=parent_span_context.trace_state,
        ),
        parent=parent.get_span_context(),
    )

    new_carrier = {}
    ctx = trace_api.set_span_in_context(child, ctx)
    propagator.inject(new_carrier, context=ctx)

    return child, parent, new_carrier


class AbstractB3FormatTestCase:
    # pylint: disable=too-many-public-methods,no-member,invalid-name

    @classmethod
    def setUpClass(cls):
        generator = id_generator.RandomIdGenerator()
        cls.serialized_trace_id = trace_api.format_trace_id(generator.generate_trace_id())
        cls.serialized_span_id = trace_api.format_span_id(generator.generate_span_id())

    def setUp(self) -> None:
        tracer_provider = trace.TracerProvider()
        patcher = unittest.mock.patch.object(trace_api, "get_tracer_provider", return_value=tracer_provider)
        patcher.start()
        self.addCleanup(patcher.stop)

    @classmethod
    def get_child_parent_new_carrier(cls, old_carrier):
        return get_child_parent_new_carrier(old_carrier, cls.get_propagator())

    @classmethod
    @abstractmethod
    def get_propagator(cls):
        pass

    @classmethod
    @abstractmethod
    def get_trace_id(cls, carrier):
        pass

    def assertSampled(self, carrier):
        pass

    def assertNotSampled(self, carrier):
        pass

    def assertDebug(self, carrier):
        pass

    def assertNotDebug(self, carrier):
        pass

    def test_extract_multi_header(self):
        """Test the extraction of B3 headers."""
        propagator = self.get_propagator()
        context = {
            propagator.TRACE_ID_KEY: self.serialized_trace_id,
            propagator.SPAN_ID_KEY: self.serialized_span_id,
            propagator.SAMPLED_KEY: "1",
        }
        child, parent, _ = self.get_child_parent_new_carrier(context)

        self.assertEqual(
            context[propagator.TRACE_ID_KEY],
            trace_api.format_trace_id(child.context.trace_id),
        )

        self.assertEqual(
            context[propagator.SPAN_ID_KEY],
            trace_api.format_span_id(child.parent.span_id),
        )
        self.assertTrue(parent.context.is_remote)
        self.assertTrue(parent.context.trace_flags.sampled)

    def test_extract_single_header(self):
        """Test the extraction from a single b3 header."""
        propagator = self.get_propagator()
        child, parent, _ = self.get_child_parent_new_carrier(
            {propagator.SINGLE_HEADER_KEY: f"{self.serialized_trace_id}-{self.serialized_span_id}"}
        )

        self.assertEqual(
            self.serialized_trace_id,
            trace_api.format_trace_id(child.context.trace_id),
        )
        self.assertEqual(
            self.serialized_span_id,
            trace_api.format_span_id(child.parent.span_id),
        )
        self.assertTrue(parent.context.is_remote)
        self.assertTrue(parent.context.trace_flags.sampled)

        child, parent, _ = self.get_child_parent_new_carrier(
            {propagator.SINGLE_HEADER_KEY: f"{self.serialized_trace_id}-{self.serialized_span_id}-1"}
        )

        self.assertEqual(
            self.serialized_trace_id,
            trace_api.format_trace_id(child.context.trace_id),
        )
        self.assertEqual(
            self.serialized_span_id,
            trace_api.format_span_id(child.parent.span_id),
        )

        self.assertTrue(parent.context.is_remote)
        self.assertTrue(parent.context.trace_flags.sampled)

    def test_extract_header_precedence(self):
        """A single b3 header should take precedence over multiple
        headers.
        """
        propagator = self.get_propagator()
        single_header_trace_id = self.serialized_trace_id[:-3] + "123"

        _, _, new_carrier = self.get_child_parent_new_carrier(
            {
                propagator.SINGLE_HEADER_KEY: f"{single_header_trace_id}-{self.serialized_span_id}",
                propagator.TRACE_ID_KEY: self.serialized_trace_id,
                propagator.SPAN_ID_KEY: self.serialized_span_id,
                propagator.SAMPLED_KEY: "1",
            }
        )

        self.assertEqual(self.get_trace_id(new_carrier), single_header_trace_id)

    def test_enabled_sampling(self):
        """Test b3 sample key variants that turn on sampling."""
        propagator = self.get_propagator()
        for variant in ["1", "True", "true", "d"]:
            _, _, new_carrier = self.get_child_parent_new_carrier(
                {
                    propagator.TRACE_ID_KEY: self.serialized_trace_id,
                    propagator.SPAN_ID_KEY: self.serialized_span_id,
                    propagator.SAMPLED_KEY: variant,
                }
            )
            self.assertSampled(new_carrier)

    def test_disabled_sampling(self):
        """Test b3 sample key variants that turn off sampling."""
        propagator = self.get_propagator()
        for variant in ["0", "False", "false", None]:
            _, _, new_carrier = self.get_child_parent_new_carrier(
                {
                    propagator.TRACE_ID_KEY: self.serialized_trace_id,
                    propagator.SPAN_ID_KEY: self.serialized_span_id,
                    propagator.SAMPLED_KEY: variant,
                }
            )
            self.assertNotSampled(new_carrier)

    def test_flags(self):
        """x-b3-flags set to "1" should result in propagation of the debug flag."""
        propagator = self.get_propagator()
        _, parent, new_carrier = self.get_child_parent_new_carrier(
            {
                propagator.TRACE_ID_KEY: self.serialized_trace_id,
                propagator.SPAN_ID_KEY: self.serialized_span_id,
                propagator.FLAGS_KEY: "1",
            }
        )

        self.assertTrue(parent.context.trace_flags.sampled)
        self.assertDebug(new_carrier)

    def test_flags_and_sampling(self):
        """x-b3-flags set to "1" wins over x-b3-sampled set to "0"."""
        propagator = self.get_propagator()
        _, parent, new_carrier = self.get_child_parent_new_carrier(
            {
                propagator.TRACE_ID_KEY: self.serialized_trace_id,
                propagator.SPAN_ID_KEY: self.serialized_span_id,
                propagator.FLAGS_KEY: "1",
                propagator.SAMPLED_KEY: "0",
            }
        )

        self.assertTrue(parent.context.trace_flags.sampled)
        self.assertDebug(new_carrier)

    def test_extract_debug_flag_from_multi_header(self):
        """A received x-b3-flags of "1" is stored in the extracted context."""
        propagator = self.get_propagator()
        new_ctx = propagator.extract(
            {
                propagator.TRACE_ID_KEY: self.serialized_trace_id,
                propagator.SPAN_ID_KEY: self.serialized_span_id,
                propagator.FLAGS_KEY: "1",
            }
        )

        self.assertTrue(get_value(_DEBUG_FLAG_KEY, new_ctx))

    def test_extract_debug_flag_from_single_header(self):
        """A received sampling state of "d" is stored in the extracted context."""
        propagator = self.get_propagator()
        new_ctx = propagator.extract(
            {propagator.SINGLE_HEADER_KEY: f"{self.serialized_trace_id}-{self.serialized_span_id}-d"}
        )

        self.assertTrue(get_value(_DEBUG_FLAG_KEY, new_ctx))

    def test_extract_without_debug_flag(self):
        """A sampled trace carrying no debug flag leaves none in the extracted context."""
        propagator = self.get_propagator()
        new_ctx = propagator.extract(
            {
                propagator.TRACE_ID_KEY: self.serialized_trace_id,
                propagator.SPAN_ID_KEY: self.serialized_span_id,
                propagator.SAMPLED_KEY: "1",
            }
        )

        self.assertFalse(get_value(_DEBUG_FLAG_KEY, new_ctx))

    def test_extract_without_debug_flag_for_an_explicit_zero(self):
        """An x-b3-flags of "0" is not a debug flag."""
        propagator = self.get_propagator()
        new_ctx = propagator.extract(
            {
                propagator.TRACE_ID_KEY: self.serialized_trace_id,
                propagator.SPAN_ID_KEY: self.serialized_span_id,
                propagator.FLAGS_KEY: "0",
            }
        )

        self.assertFalse(get_value(_DEBUG_FLAG_KEY, new_ctx))

    def test_extract_without_debug_flag_for_a_single_header_accept(self):
        """A single header sampling state of "1" is not a debug flag."""
        propagator = self.get_propagator()
        new_ctx = propagator.extract(
            {propagator.SINGLE_HEADER_KEY: f"{self.serialized_trace_id}-{self.serialized_span_id}-1"}
        )

        self.assertFalse(get_value(_DEBUG_FLAG_KEY, new_ctx))

    def test_extract_multi_header_sampled_d_is_not_debug(self):
        """In the multi header form only x-b3-flags carries the debug flag."""
        propagator = self.get_propagator()
        new_ctx = propagator.extract(
            {
                propagator.TRACE_ID_KEY: self.serialized_trace_id,
                propagator.SPAN_ID_KEY: self.serialized_span_id,
                propagator.SAMPLED_KEY: "d",
            }
        )

        self.assertFalse(get_value(_DEBUG_FLAG_KEY, new_ctx))
        self.assertTrue(trace_api.get_current_span(new_ctx).get_span_context().trace_flags.sampled)

    def test_inject_debug_flag_received_in_single_header(self):
        """A debug flag received as the sampling state "d" is re-propagated on inject."""
        propagator = self.get_propagator()
        _, _, new_carrier = self.get_child_parent_new_carrier(
            {propagator.SINGLE_HEADER_KEY: f"{self.serialized_trace_id}-{self.serialized_span_id}-d"}
        )

        self.assertDebug(new_carrier)

    def test_inject_without_debug_flag(self):
        """A sampled trace with no received debug flag is injected without one."""
        propagator = self.get_propagator()
        _, _, new_carrier = self.get_child_parent_new_carrier(
            {
                propagator.TRACE_ID_KEY: self.serialized_trace_id,
                propagator.SPAN_ID_KEY: self.serialized_span_id,
                propagator.SAMPLED_KEY: "1",
            }
        )

        self.assertNotDebug(new_carrier)
        self.assertSampled(new_carrier)

    def test_inject_debug_flag_for_unsampled_span(self):
        """A received debug flag is injected in place of the span's unsampled decision."""
        propagator = self.get_propagator()
        ctx = propagator.extract(
            {
                propagator.TRACE_ID_KEY: self.serialized_trace_id,
                propagator.SPAN_ID_KEY: self.serialized_span_id,
                propagator.FLAGS_KEY: "1",
            }
        )
        child = trace._Span(
            "child",
            trace_api.SpanContext(
                int(self.serialized_trace_id, 16),
                id_generator.RandomIdGenerator().generate_span_id(),
                is_remote=False,
                trace_flags=trace_api.TraceFlags(trace_api.TraceFlags.DEFAULT),
            ),
        )

        new_carrier = {}
        propagator.inject(new_carrier, context=trace_api.set_span_in_context(child, ctx))

        self.assertDebug(new_carrier)

    def test_extract_debug_flag_from_single_header_without_ids(self):
        """A sampling state of "d" sent on its own still carries the debug flag."""
        propagator = self.get_propagator()
        new_ctx = propagator.extract({propagator.SINGLE_HEADER_KEY: "d"})

        self.assertTrue(get_value(_DEBUG_FLAG_KEY, new_ctx))

    def test_extract_debug_flag_from_multi_header_without_ids(self):
        """An x-b3-flags of "1" sent on its own still carries the debug flag."""
        propagator = self.get_propagator()
        new_ctx = propagator.extract({propagator.FLAGS_KEY: "1"})

        self.assertTrue(get_value(_DEBUG_FLAG_KEY, new_ctx))

    def test_extract_clears_a_debug_flag_left_by_an_earlier_carrier(self):
        """The debug flag in the returned context comes from the carrier being extracted."""
        propagator = self.get_propagator()
        debug_ctx = propagator.extract(
            {
                propagator.TRACE_ID_KEY: self.serialized_trace_id,
                propagator.SPAN_ID_KEY: self.serialized_span_id,
                propagator.FLAGS_KEY: "1",
            }
        )
        new_ctx = propagator.extract(
            {
                propagator.TRACE_ID_KEY: self.serialized_trace_id,
                propagator.SPAN_ID_KEY: self.serialized_span_id,
                propagator.SAMPLED_KEY: "1",
            },
            debug_ctx,
        )

        self.assertFalse(get_value(_DEBUG_FLAG_KEY, new_ctx))

        new_carrier = {}
        propagator.inject(new_carrier, context=new_ctx)

        self.assertNotDebug(new_carrier)

    def test_extract_clears_a_debug_flag_for_a_single_header_sampling_state_sent_alone(self):
        """A sampling state of "0" sent on its own clears a debug flag left by an earlier carrier."""
        propagator = self.get_propagator()
        debug_ctx = propagator.extract({propagator.SINGLE_HEADER_KEY: "d"})
        new_ctx = propagator.extract({propagator.SINGLE_HEADER_KEY: "0"}, debug_ctx)

        self.assertFalse(get_value(_DEBUG_FLAG_KEY, new_ctx))

    def test_extract_clears_a_debug_flag_for_a_multi_header_sampling_state_sent_alone(self):
        """An x-b3-sampled sent on its own clears a debug flag left by an earlier carrier."""
        propagator = self.get_propagator()
        debug_ctx = propagator.extract({propagator.FLAGS_KEY: "1"})
        new_ctx = propagator.extract({propagator.SAMPLED_KEY: "1"}, debug_ctx)

        self.assertFalse(get_value(_DEBUG_FLAG_KEY, new_ctx))

    def test_extract_keeps_a_debug_flag_for_an_invalid_single_header_sampling_state_sent_alone(self):
        """An invalid sampling state sent on its own leaves a debug flag from an earlier carrier."""
        propagator = self.get_propagator()
        debug_ctx = propagator.extract({propagator.SINGLE_HEADER_KEY: "d"})
        new_ctx = propagator.extract({propagator.SINGLE_HEADER_KEY: "x"}, debug_ctx)

        self.assertTrue(get_value(_DEBUG_FLAG_KEY, new_ctx))

    def test_extract_keeps_a_debug_flag_for_an_invalid_multi_header_sampling_state_sent_alone(self):
        """An invalid x-b3-flags or x-b3-sampled sent on its own leaves a debug flag from an earlier carrier."""
        propagator = self.get_propagator()
        debug_ctx = propagator.extract({propagator.FLAGS_KEY: "1"})

        for key in (propagator.FLAGS_KEY, propagator.SAMPLED_KEY):
            with self.subTest(key=key):
                new_ctx = propagator.extract({key: "x"}, debug_ctx)

                self.assertTrue(get_value(_DEBUG_FLAG_KEY, new_ctx))

    def test_inject_debug_flag_received_without_ids(self):
        """A debug flag received with no ids is re-propagated onto the span that follows it."""
        propagator = self.get_propagator()
        tracer = trace.TracerProvider().get_tracer("sdk_tracer_provider")
        token = attach(propagator.extract({propagator.SINGLE_HEADER_KEY: "d"}))
        try:
            new_carrier = {}
            with tracer.start_as_current_span("server"):
                propagator.inject(new_carrier)
        finally:
            detach(token)

        self.assertDebug(new_carrier)

    def test_inject_debug_flag_from_attached_context(self):
        """The debug flag survives the extracted context being attached rather than passed."""
        propagator = self.get_propagator()
        token = attach(
            propagator.extract(
                {
                    propagator.TRACE_ID_KEY: self.serialized_trace_id,
                    propagator.SPAN_ID_KEY: self.serialized_span_id,
                    propagator.FLAGS_KEY: "1",
                }
            )
        )
        try:
            new_carrier = {}
            propagator.inject(new_carrier)
        finally:
            detach(token)

        self.assertDebug(new_carrier)

    def test_derived_ctx_is_returned_for_success(self):
        """Ensure returned context is derived from the given context."""
        old_ctx = Context({"k1": "v1"})
        propagator = self.get_propagator()
        new_ctx = propagator.extract(
            {
                propagator.TRACE_ID_KEY: self.serialized_trace_id,
                propagator.SPAN_ID_KEY: self.serialized_span_id,
                propagator.FLAGS_KEY: "1",
            },
            old_ctx,
        )
        self.assertIn(_SPAN_KEY, new_ctx)
        for key, value in old_ctx.items():  # pylint:disable=no-member
            self.assertIn(key, new_ctx)
            # pylint:disable=unsubscriptable-object
            self.assertEqual(new_ctx[key], value)

    def test_derived_ctx_is_returned_for_failure(self):
        """Ensure returned context is derived from the given context."""
        old_ctx = Context({"k2": "v2"})
        new_ctx = self.get_propagator().extract({}, old_ctx)
        self.assertNotIn(_SPAN_KEY, new_ctx)
        for key, value in old_ctx.items():  # pylint:disable=no-member
            self.assertIn(key, new_ctx)
            # pylint:disable=unsubscriptable-object
            self.assertEqual(new_ctx[key], value)

    def test_64bit_trace_id(self):
        """64 bit trace ids should be padded to 128 bit trace ids."""
        propagator = self.get_propagator()
        trace_id_64_bit = self.serialized_trace_id[:16]

        _, _, new_carrier = self.get_child_parent_new_carrier(
            {
                propagator.TRACE_ID_KEY: trace_id_64_bit,
                propagator.SPAN_ID_KEY: self.serialized_span_id,
                propagator.FLAGS_KEY: "1",
            },
        )

        self.assertEqual(self.get_trace_id(new_carrier), "0" * 16 + trace_id_64_bit)

    def test_extract_invalid_single_header_to_explicit_ctx(self):
        """Given unparsable header, do not modify context"""
        old_ctx = Context({"k1": "v1"})
        propagator = self.get_propagator()

        carrier = {propagator.SINGLE_HEADER_KEY: "0-1-2-3-4-5-6-7"}
        new_ctx = propagator.extract(carrier, old_ctx)

        self.assertDictEqual(new_ctx, old_ctx)

    def test_extract_invalid_single_header_to_implicit_ctx(self):
        propagator = self.get_propagator()
        carrier = {propagator.SINGLE_HEADER_KEY: "0-1-2-3-4-5-6-7"}
        new_ctx = propagator.extract(carrier)

        self.assertDictEqual(Context(), new_ctx)

    def test_extract_invalid_single_header_ids_to_explicit_ctx(self):
        """Given a single header whose IDs are unparsable, do not modify context"""
        old_ctx = Context({"k1": "v1"})
        propagator = self.get_propagator()

        carrier = {propagator.SINGLE_HEADER_KEY: "abc123-def456"}
        new_ctx = propagator.extract(carrier, old_ctx)

        self.assertDictEqual(new_ctx, old_ctx)

    def test_extract_invalid_single_header_ids_to_implicit_ctx(self):
        propagator = self.get_propagator()
        carrier = {propagator.SINGLE_HEADER_KEY: "abc123-def456"}
        new_ctx = propagator.extract(carrier)

        self.assertDictEqual(Context(), new_ctx)

    def test_extract_missing_trace_id_to_explicit_ctx(self):
        """Given no trace ID, do not modify context"""
        old_ctx = Context({"k1": "v1"})
        propagator = self.get_propagator()

        carrier = {
            propagator.SPAN_ID_KEY: self.serialized_span_id,
            propagator.FLAGS_KEY: "1",
        }
        new_ctx = propagator.extract(carrier, old_ctx)

        self.assertDictEqual(new_ctx, old_ctx)

    def test_extract_missing_trace_id_to_implicit_ctx(self):
        propagator = self.get_propagator()
        carrier = {
            propagator.SPAN_ID_KEY: self.serialized_span_id,
            propagator.FLAGS_KEY: "1",
        }
        new_ctx = propagator.extract(carrier)

        self.assertDictEqual(Context(), new_ctx)

    def test_extract_invalid_trace_id_to_explicit_ctx(self):
        """Given invalid trace ID, do not modify context"""
        old_ctx = Context({"k1": "v1"})
        propagator = self.get_propagator()

        carrier = {
            propagator.TRACE_ID_KEY: "abc123",
            propagator.SPAN_ID_KEY: self.serialized_span_id,
            propagator.FLAGS_KEY: "1",
        }
        new_ctx = propagator.extract(carrier, old_ctx)

        self.assertDictEqual(new_ctx, old_ctx)

    def test_extract_invalid_trace_id_to_implicit_ctx(self):
        propagator = self.get_propagator()
        carrier = {
            propagator.TRACE_ID_KEY: "abc123",
            propagator.SPAN_ID_KEY: self.serialized_span_id,
            propagator.FLAGS_KEY: "1",
        }
        new_ctx = propagator.extract(carrier)

        self.assertDictEqual(Context(), new_ctx)

    def test_extract_invalid_span_id_to_explicit_ctx(self):
        """Given invalid span ID, do not modify context"""
        old_ctx = Context({"k1": "v1"})
        propagator = self.get_propagator()

        carrier = {
            propagator.TRACE_ID_KEY: self.serialized_trace_id,
            propagator.SPAN_ID_KEY: "abc123",
            propagator.FLAGS_KEY: "1",
        }
        new_ctx = propagator.extract(carrier, old_ctx)

        self.assertDictEqual(new_ctx, old_ctx)

    def test_extract_invalid_span_id_to_implicit_ctx(self):
        propagator = self.get_propagator()
        carrier = {
            propagator.TRACE_ID_KEY: self.serialized_trace_id,
            propagator.SPAN_ID_KEY: "abc123",
            propagator.FLAGS_KEY: "1",
        }
        new_ctx = propagator.extract(carrier)

        self.assertDictEqual(Context(), new_ctx)

    def test_extract_missing_span_id_to_explicit_ctx(self):
        """Given no span ID, do not modify context"""
        old_ctx = Context({"k1": "v1"})
        propagator = self.get_propagator()

        carrier = {
            propagator.TRACE_ID_KEY: self.serialized_trace_id,
            propagator.FLAGS_KEY: "1",
        }
        new_ctx = propagator.extract(carrier, old_ctx)

        self.assertDictEqual(new_ctx, old_ctx)

    def test_extract_missing_span_id_to_implicit_ctx(self):
        propagator = self.get_propagator()
        carrier = {
            propagator.TRACE_ID_KEY: self.serialized_trace_id,
            propagator.FLAGS_KEY: "1",
        }
        new_ctx = propagator.extract(carrier)

        self.assertDictEqual(Context(), new_ctx)

    def test_extract_empty_ids_to_explicit_ctx(self):
        """Given empty trace and span IDs, do not modify context"""
        old_ctx = Context({"k1": "v1"})
        propagator = self.get_propagator()

        carrier = {
            propagator.TRACE_ID_KEY: "",
            propagator.SPAN_ID_KEY: "",
            propagator.FLAGS_KEY: "1",
        }
        new_ctx = propagator.extract(carrier, old_ctx)

        self.assertDictEqual(new_ctx, old_ctx)

    def test_extract_empty_ids_to_implicit_ctx(self):
        propagator = self.get_propagator()
        carrier = {
            propagator.TRACE_ID_KEY: "",
            propagator.SPAN_ID_KEY: "",
            propagator.FLAGS_KEY: "1",
        }
        new_ctx = propagator.extract(carrier)

        self.assertDictEqual(Context(), new_ctx)

    def test_extract_empty_carrier_to_explicit_ctx(self):
        """Given no headers at all, do not modify context"""
        old_ctx = Context({"k1": "v1"})

        carrier = {}
        new_ctx = self.get_propagator().extract(carrier, old_ctx)

        self.assertDictEqual(new_ctx, old_ctx)

    def test_extract_empty_carrier_to_implicit_ctx(self):
        new_ctx = self.get_propagator().extract({})
        self.assertDictEqual(Context(), new_ctx)

    def test_inject_empty_context(self):
        """If the current context has no span, don't add headers"""
        new_carrier = {}
        self.get_propagator().inject(new_carrier, get_current())
        assert len(new_carrier) == 0

    def test_default_span(self):
        """Make sure propagator does not crash when working with NonRecordingSpan"""

        class CarrierGetter(DefaultGetter):
            def get(self, carrier, key):
                return carrier.get(key, None)

        propagator = self.get_propagator()
        ctx = propagator.extract({}, getter=CarrierGetter())
        propagator.inject({}, context=ctx)

    def test_fields(self):
        """Make sure the fields attribute returns the fields used in inject"""

        propagator = self.get_propagator()
        tracer = trace.TracerProvider().get_tracer("sdk_tracer_provider")

        mock_setter = Mock()

        with tracer.start_as_current_span("parent"):
            with tracer.start_as_current_span("child"):
                propagator.inject({}, setter=mock_setter)

        propagator.inject(
            {},
            context=propagator.extract(
                {
                    propagator.TRACE_ID_KEY: self.serialized_trace_id,
                    propagator.SPAN_ID_KEY: self.serialized_span_id,
                    propagator.FLAGS_KEY: "1",
                }
            ),
            setter=mock_setter,
        )

        inject_fields = set()

        for call in mock_setter.mock_calls:
            inject_fields.add(call[1][1])

        self.assertEqual(propagator.fields, inject_fields)

    def test_extract_none_context(self):
        """Given no trace ID, do not modify context"""
        old_ctx = None

        carrier = {}
        new_ctx = self.get_propagator().extract(carrier, old_ctx)
        self.assertDictEqual(Context(), new_ctx)

    def test_inject_invalid_span_context(self):
        """Do not inject when SpanContext is invalid even if not equal to INVALID_SPAN_CONTEXT."""
        invalid_contexts = [
            trace_api.SpanContext(trace_id=0, span_id=0, is_remote=True),
            trace_api.SpanContext(trace_id=0, span_id=123, is_remote=False),
            trace_api.SpanContext(trace_id=123, span_id=0, is_remote=False),
            trace_api.SpanContext(trace_id=0, span_id=0, is_remote=True, trace_flags=trace_api.TraceFlags(1)),
        ]
        propagator = self.get_propagator()
        for span_context in invalid_contexts:
            with self.subTest(span_context=span_context):
                carrier: dict[str, str] = {}
                span = trace_api.NonRecordingSpan(span_context)
                ctx = trace_api.set_span_in_context(span)
                propagator.inject(carrier, context=ctx)
                self.assertEqual(carrier, {})


class TestB3MultiFormat(AbstractB3FormatTestCase, unittest.TestCase):
    @classmethod
    def get_propagator(cls):
        return B3MultiFormat()

    @classmethod
    def get_trace_id(cls, carrier):
        return carrier[cls.get_propagator().TRACE_ID_KEY]

    def assertSampled(self, carrier):
        self.assertEqual(carrier[self.get_propagator().SAMPLED_KEY], "1")

    def assertNotSampled(self, carrier):
        self.assertEqual(carrier[self.get_propagator().SAMPLED_KEY], "0")

    def assertDebug(self, carrier):
        propagator = self.get_propagator()
        self.assertEqual(carrier[propagator.FLAGS_KEY], "1")
        self.assertNotIn(propagator.SAMPLED_KEY, carrier)

    def assertNotDebug(self, carrier):
        self.assertNotIn(self.get_propagator().FLAGS_KEY, carrier)


class TestB3SingleFormat(AbstractB3FormatTestCase, unittest.TestCase):
    @classmethod
    def get_propagator(cls):
        return B3SingleFormat()

    @classmethod
    def get_trace_id(cls, carrier):
        return carrier[cls.get_propagator().SINGLE_HEADER_KEY].split("-")[0]

    def assertSampled(self, carrier):
        self.assertEqual(carrier[self.get_propagator().SINGLE_HEADER_KEY].split("-")[2], "1")

    def assertNotSampled(self, carrier):
        self.assertEqual(carrier[self.get_propagator().SINGLE_HEADER_KEY].split("-")[2], "0")

    def assertDebug(self, carrier):
        self.assertEqual(carrier[self.get_propagator().SINGLE_HEADER_KEY].split("-")[2], "d")

    def assertNotDebug(self, carrier):
        self.assertNotEqual(carrier[self.get_propagator().SINGLE_HEADER_KEY].split("-")[2], "d")
