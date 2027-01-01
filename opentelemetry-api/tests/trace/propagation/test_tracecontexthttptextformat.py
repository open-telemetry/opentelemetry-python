# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

# type: ignore

import unittest
from unittest.mock import Mock, patch

from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.trace.propagation import tracecontext
from opentelemetry.trace.span import TraceState

FORMAT = tracecontext.TraceContextTextMapPropagator()


# pylint: disable-next=too-many-public-methods
class TestTraceContextFormat(unittest.TestCase):
    TRACE_ID = int("12345678901234567890123456789012", 16)  # type:int
    SPAN_ID = int("1234567890123456", 16)  # type:int

    def test_no_traceparent_header(self):
        """When tracecontext headers are not present, a new SpanContext
        should be created.

        RFC 4.2.2:

        If no traceparent header is received, the vendor creates a new
        trace-id and parent-id that represents the current request.
        """
        output: dict[str, list[str]] = {}
        span = trace.get_current_span(FORMAT.extract(output))
        self.assertIsInstance(span.get_span_context(), trace.SpanContext)

    def test_headers_with_tracestate(self):
        """When there is a traceparent and tracestate header, data from
        both should be added to the SpanContext.
        """
        traceparent_value = f"00-{format(self.TRACE_ID, '032x')}-{format(self.SPAN_ID, '016x')}-00"
        tracestate_value = "foo=1,bar=2,baz=3"
        span_context = trace.get_current_span(
            FORMAT.extract(
                {
                    "traceparent": [traceparent_value],
                    "tracestate": [tracestate_value],
                },
            )
        ).get_span_context()
        self.assertEqual(span_context.trace_id, self.TRACE_ID)
        self.assertEqual(span_context.span_id, self.SPAN_ID)
        self.assertEqual(span_context.trace_state, {"foo": "1", "bar": "2", "baz": "3"})
        self.assertTrue(span_context.is_remote)
        output: dict[str, str] = {}
        span = trace.NonRecordingSpan(span_context)

        ctx = trace.set_span_in_context(span)
        FORMAT.inject(output, context=ctx)
        self.assertEqual(output["traceparent"], traceparent_value)
        for pair in ["foo=1", "bar=2", "baz=3"]:
            self.assertIn(pair, output["tracestate"])
        self.assertEqual(output["tracestate"].count(","), 2)

    def test_invalid_trace_id(self):
        """If the trace id is invalid, we must ignore the full traceparent header,
        and return a random, valid trace.

        Also ignore any tracestate.

        RFC 3.2.2.3

        If the trace-id value is invalid (for example if it contains
        non-allowed characters or all zeros), vendors MUST ignore the
        traceparent.

        RFC 3.3

        If the vendor failed to parse traceparent, it MUST NOT attempt to
        parse tracestate.
        Note that the opposite is not true: failure to parse tracestate MUST
        NOT affect the parsing of traceparent.
        """
        span = trace.get_current_span(
            FORMAT.extract(
                {
                    "traceparent": ["00-00000000000000000000000000000000-1234567890123456-00"],
                    "tracestate": ["foo=1,bar=2,foo=3"],
                },
            )
        )
        self.assertEqual(span.get_span_context(), trace.INVALID_SPAN_CONTEXT)

    def test_invalid_parent_id(self):
        """If the parent id is invalid, we must ignore the full traceparent
        header.

        Also ignore any tracestate.

        RFC 3.2.2.3

        Vendors MUST ignore the traceparent when the parent-id is invalid (for
        example, if it contains non-lowercase hex characters).

        RFC 3.3

        If the vendor failed to parse traceparent, it MUST NOT attempt to parse
        tracestate.
        Note that the opposite is not true: failure to parse tracestate MUST
        NOT affect the parsing of traceparent.
        """
        span = trace.get_current_span(
            FORMAT.extract(
                {
                    "traceparent": ["00-00000000000000000000000000000000-0000000000000000-00"],
                    "tracestate": ["foo=1,bar=2,foo=3"],
                },
            )
        )
        self.assertEqual(span.get_span_context(), trace.INVALID_SPAN_CONTEXT)

    def test_no_send_empty_tracestate(self):
        """If the tracestate is empty, do not set the header.

        RFC 3.3.1.1

        Empty and whitespace-only list members are allowed. Vendors MUST accept
        empty tracestate headers but SHOULD avoid sending them.
        """
        output: dict[str, str] = {}
        span = trace.NonRecordingSpan(trace.SpanContext(self.TRACE_ID, self.SPAN_ID, is_remote=False))
        ctx = trace.set_span_in_context(span)
        FORMAT.inject(output, context=ctx)
        self.assertTrue("traceparent" in output)
        self.assertFalse("tracestate" in output)

    def test_format_not_supported(self):
        """If the traceparent does not adhere to the supported format, discard it and
        create a new tracecontext.

        RFC 4.3

        If the version cannot be parsed, return an invalid trace header.
        """
        span = trace.get_current_span(
            FORMAT.extract(
                {
                    "traceparent": ["00-12345678901234567890123456789012-1234567890123456-00-residue"],
                    "tracestate": ["foo=1,bar=2,foo=3"],
                },
            )
        )
        self.assertEqual(span.get_span_context(), trace.INVALID_SPAN_CONTEXT)

    def test_propagate_invalid_context(self):
        """Do not propagate invalid trace context."""
        output: dict[str, str] = {}
        ctx = trace.set_span_in_context(trace.INVALID_SPAN)
        FORMAT.inject(output, context=ctx)
        self.assertFalse("traceparent" in output)

    def test_tracestate_empty_header(self):
        """Test tracestate with an additional empty header (should be ignored)"""
        span = trace.get_current_span(
            FORMAT.extract(
                {
                    "traceparent": ["00-12345678901234567890123456789012-1234567890123456-00"],
                    "tracestate": ["foo=1", ""],
                },
            )
        )
        self.assertEqual(span.get_span_context().trace_state["foo"], "1")

    def test_tracestate_header_with_trailing_comma(self):
        """Do not propagate invalid trace context."""
        span = trace.get_current_span(
            FORMAT.extract(
                {
                    "traceparent": ["00-12345678901234567890123456789012-1234567890123456-00"],
                    "tracestate": ["foo=1,"],
                },
            )
        )
        self.assertEqual(span.get_span_context().trace_state["foo"], "1")

    def test_tracestate_header_exceeds_maximum_length(self):
        """Discard tracestate exceeding the maximum combined length, but keep traceparent."""
        cases = {
            "single header": ["foo=1" + " " * 8188],
            "combined headers": ["foo=1" + " " * 4091, "bar=2" + " " * 4091],
        }
        for name, tracestate in cases.items():
            with self.subTest(name):
                with self.assertLogs(tracecontext.__name__, level="WARNING"):
                    span = trace.get_current_span(
                        FORMAT.extract(
                            {
                                "traceparent": ["00-12345678901234567890123456789012-1234567890123456-00"],
                                "tracestate": tracestate,
                            },
                        )
                    )
                span_context = span.get_span_context()
                self.assertEqual(span_context.trace_id, self.TRACE_ID)
                self.assertEqual(span_context.span_id, self.SPAN_ID)
                self.assertEqual(len(span_context.trace_state), 0)

    def test_tracestate_header_at_maximum_length(self):
        """Accept tracestate with a combined length equal to the maximum."""
        cases = {
            "single header": ["foo=1" + " " * 8187],
            "combined headers": ["foo=1" + " " * 4090, "bar=2" + " " * 4091],
        }
        for name, tracestate in cases.items():
            with self.subTest(name):
                span = trace.get_current_span(
                    FORMAT.extract(
                        {
                            "traceparent": ["00-12345678901234567890123456789012-1234567890123456-00"],
                            "tracestate": tracestate,
                        },
                    )
                )
                self.assertEqual(span.get_span_context().trace_state["foo"], "1")

    def test_traceparent_header_exceeds_maximum_length(self):
        """Discard a traceparent longer than the maximum length."""
        prefix = "01-12345678901234567890123456789012-1234567890123456-00-"
        traceparent = prefix + "a" * (513 - len(prefix))
        with self.assertLogs(tracecontext.__name__, level="WARNING"):
            span = trace.get_current_span(FORMAT.extract({"traceparent": [traceparent]}))
        self.assertEqual(span.get_span_context(), trace.INVALID_SPAN_CONTEXT)

    def test_traceparent_header_at_maximum_length(self):
        """Accept a future-version traceparent with a length equal to the maximum."""
        prefix = "01-12345678901234567890123456789012-1234567890123456-00-"
        traceparent = prefix + "a" * (512 - len(prefix))
        span = trace.get_current_span(FORMAT.extract({"traceparent": [traceparent]}))
        span_context = span.get_span_context()
        self.assertEqual(span_context.trace_id, self.TRACE_ID)
        self.assertEqual(span_context.span_id, self.SPAN_ID)

    def test_traceparent_whitespace_and_suffix(self):
        base = "-12345678901234567890123456789012-1234567890123456-01"
        cases = [
            ("00" + base, True),
            ("00" + base + " \t ", True),
            ("00" + base + "-x", False),
            ("00" + base + "-" + " " * 100, False),
            ("01" + base + "-x", True),
            ("01" + base + "-" + " " * 100, True),
            ("01" + base + " -x", False),
            ("01" + base + "-" + " " * 100 + "\nx", False),
        ]
        for traceparent, valid in cases:
            with self.subTest(traceparent=traceparent):
                span = trace.get_current_span(FORMAT.extract({"traceparent": [traceparent]}))
                span_context = span.get_span_context()
                self.assertEqual(span_context.is_valid, valid)
                if valid:
                    self.assertEqual(span_context.trace_id, self.TRACE_ID)
                    self.assertEqual(span_context.span_id, self.SPAN_ID)
                    self.assertEqual(span_context.trace_flags, trace.TraceFlags.SAMPLED)

    def test_traceparent_trailing_newline_rejected(self):
        """A traceparent with a trailing newline is malformed and must be ignored."""
        traceparent_headers = [
            "00-12345678901234567890123456789012-1234567890123456-01\n",
            "00-12345678901234567890123456789012-1234567890123456-01 \t\n",
            "01-12345678901234567890123456789012-1234567890123456-01-future\n",
        ]
        for traceparent in traceparent_headers:
            with self.subTest(traceparent=traceparent):
                span = trace.get_current_span(FORMAT.extract({"traceparent": [traceparent]}))
                self.assertFalse(span.get_span_context().is_valid)

    def test_traceparent_valid_headers_accepted(self):
        """Valid traceparent headers with surrounding whitespace or a suffix are accepted."""
        base = "-12345678901234567890123456789012-1234567890123456-01"
        traceparent_headers = [
            "00" + base,
            " \t00" + base + " \t",
            "01" + base + "-future",
        ]
        for traceparent in traceparent_headers:
            with self.subTest(traceparent=traceparent):
                span = trace.get_current_span(FORMAT.extract({"traceparent": [traceparent]}))
                span_context = span.get_span_context()
                self.assertTrue(span_context.is_valid)
                self.assertEqual(span_context.trace_id, self.TRACE_ID)
                self.assertEqual(span_context.span_id, self.SPAN_ID)
                self.assertEqual(span_context.trace_flags, trace.TraceFlags.SAMPLED)

    def test_tracestate_keys(self):
        """Test for valid key patterns in the tracestate"""
        tracestate_value = ",".join(
            [
                "1a-2f@foo=bar1",
                "1a-_*/2b@foo=bar2",
                "foo=bar3",
                "foo-_*/bar=bar4",
            ]
        )
        span = trace.get_current_span(
            FORMAT.extract(
                {
                    "traceparent": ["00-12345678901234567890123456789012-1234567890123456-00"],
                    "tracestate": [tracestate_value],
                },
            )
        )
        self.assertEqual(span.get_span_context().trace_state["1a-2f@foo"], "bar1")
        self.assertEqual(span.get_span_context().trace_state["1a-_*/2b@foo"], "bar2")
        self.assertEqual(span.get_span_context().trace_state["foo"], "bar3")
        self.assertEqual(span.get_span_context().trace_state["foo-_*/bar"], "bar4")

    @patch("opentelemetry.trace.INVALID_SPAN_CONTEXT")
    @patch("opentelemetry.trace.get_current_span")
    def test_fields(self, mock_get_current_span, mock_invalid_span_context):
        mock_get_current_span.configure_mock(
            return_value=Mock(
                **{
                    "get_span_context.return_value": Mock(
                        trace_id=1,
                        span_id=2,
                        trace_flags=3,
                        trace_state=TraceState([("a", "b")]),
                    )
                }
            )
        )

        mock_setter = Mock()

        FORMAT.inject({}, setter=mock_setter)

        inject_fields = set()

        for mock_call in mock_setter.mock_calls:
            inject_fields.add(mock_call[1][1])

        self.assertEqual(inject_fields, FORMAT.fields)

    def test_extract_no_trace_parent_to_explicit_ctx(self):
        carrier = {"tracestate": ["foo=1"]}
        orig_ctx = Context({"k1": "v1"})

        ctx = FORMAT.extract(carrier, orig_ctx)
        self.assertDictEqual(orig_ctx, ctx)

    def test_extract_no_trace_parent_to_implicit_ctx(self):
        carrier = {"tracestate": ["foo=1"]}

        ctx = FORMAT.extract(carrier)
        self.assertDictEqual(Context(), ctx)

    def test_extract_invalid_trace_parent_to_explicit_ctx(self):
        trace_parent_headers = [
            "invalid",
            "00-00000000000000000000000000000000-1234567890123456-00",
            "00-12345678901234567890123456789012-0000000000000000-00",
            "00-12345678901234567890123456789012-1234567890123456-00-residue",
        ]
        for trace_parent in trace_parent_headers:
            with self.subTest(trace_parent=trace_parent):
                carrier = {
                    "traceparent": [trace_parent],
                    "tracestate": ["foo=1"],
                }
                orig_ctx = Context({"k1": "v1"})

                ctx = FORMAT.extract(carrier, orig_ctx)
                self.assertDictEqual(orig_ctx, ctx)

    def test_extract_invalid_trace_parent_to_implicit_ctx(self):
        trace_parent_headers = [
            "invalid",
            "00-00000000000000000000000000000000-1234567890123456-00",
            "00-12345678901234567890123456789012-0000000000000000-00",
            "00-12345678901234567890123456789012-1234567890123456-00-residue",
        ]
        for trace_parent in trace_parent_headers:
            with self.subTest(trace_parent=trace_parent):
                carrier = {
                    "traceparent": [trace_parent],
                    "tracestate": ["foo=1"],
                }

                ctx = FORMAT.extract(carrier)
                self.assertDictEqual(Context(), ctx)

    def test_inject_invalid_span_context(self):
        """Do not inject when SpanContext is invalid even if not equal to INVALID_SPAN_CONTEXT."""
        invalid_contexts = [
            trace.SpanContext(trace_id=0, span_id=0, is_remote=True),
            trace.SpanContext(trace_id=0, span_id=123, is_remote=False),
            trace.SpanContext(trace_id=123, span_id=0, is_remote=False),
            trace.SpanContext(trace_id=0, span_id=0, is_remote=True, trace_flags=trace.TraceFlags(1)),
        ]
        for span_context in invalid_contexts:
            with self.subTest(span_context=span_context):
                carrier: dict[str, str] = {}
                span = trace.NonRecordingSpan(span_context)
                ctx = trace.set_span_in_context(span)
                FORMAT.inject(carrier, context=ctx)
                self.assertEqual(carrier, {})
