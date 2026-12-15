# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

from collections.abc import Sequence
from unittest import TestCase

from opentelemetry.context import Context
from opentelemetry.sdk.trace._sampling_experimental import (
    ComposableSampler,
    SamplingIntent,
    composable_always_off,
    composable_always_on,
    composable_annotating,
    composable_parent_threshold,
    composable_probability,
    composite_sampler,
)
from opentelemetry.sdk.trace.id_generator import RandomIdGenerator
from opentelemetry.sdk.trace.sampling import Decision
from opentelemetry.trace import Link, SpanKind, TraceState
from opentelemetry.util.types import Attributes


def _add_vendor_key(trace_state: TraceState, _decision: Decision) -> TraceState:
    return trace_state.add("vendor", "value")


class _AttributesSampler(ComposableSampler):
    def __init__(self, attributes: Attributes):
        self._intent = SamplingIntent(threshold=0, attributes=attributes, trace_state_provider=_add_vendor_key)

    def sampling_intent(
        self,
        parent_ctx: Context | None,
        name: str,
        span_kind: SpanKind | None,
        attributes: Attributes,
        links: Sequence[Link] | None,
        trace_state: TraceState | None = None,
    ) -> SamplingIntent:
        return self._intent

    def get_description(self) -> str:
        return "AttributesSampler"


class TestComposableAnnotating(TestCase):
    def test_description(self):
        sampler = composable_annotating({"foo": "bar"}, composable_always_on())
        self.assertEqual(
            sampler.get_description(), "ComposableAnnotating{delegate=ComposableAlwaysOn,attributes={'foo': 'bar'}}"
        )

    def test_keeps_delegate_threshold(self):
        for delegate in (
            composable_always_on(),
            composable_always_off(),
            composable_probability(0.5),
            composable_parent_threshold(composable_probability(0.25)),
        ):
            with self.subTest(delegate=delegate.get_description()):
                expected = delegate.sampling_intent(None, "test", None, {}, None, None)
                intent = composable_annotating({"foo": "bar"}, delegate).sampling_intent(
                    None, "test", None, {}, None, None
                )
                self.assertEqual(intent.threshold, expected.threshold)
                self.assertEqual(intent.adjusted_count_reliable, expected.adjusted_count_reliable)
                self.assertEqual(intent.attributes, {"foo": "bar"})

    def test_merges_delegate_attributes(self):
        delegate = _AttributesSampler({"shared": "delegate", "delegate_only": 1})
        intent = composable_annotating({"shared": "annotating", "annotating_only": True}, delegate).sampling_intent(
            None, "test", None, {}, None, None
        )
        self.assertEqual(
            intent.attributes,
            {"shared": "annotating", "delegate_only": 1, "annotating_only": True},
        )

    def test_keeps_delegate_trace_state_update(self):
        intent = composable_annotating({"foo": "bar"}, _AttributesSampler(None)).sampling_intent(
            None, "test", None, {}, None, None
        )
        self.assertEqual(intent.trace_state_provider(TraceState(), Decision.RECORD_AND_SAMPLE).get("vendor"), "value")

    def test_copies_attributes(self):
        attributes = {"foo": "bar"}
        sampler = composable_annotating(attributes, composable_always_on())
        attributes["foo"] = "changed"
        intent = sampler.sampling_intent(None, "test", None, {}, None, None)
        self.assertEqual(intent.attributes, {"foo": "bar"})

    def test_composite_sampler(self):
        sampler = composite_sampler(composable_annotating({"foo": "bar"}, composable_always_on()))
        result = sampler.should_sample(None, RandomIdGenerator().generate_trace_id(), "span")
        self.assertEqual(result.decision, Decision.RECORD_AND_SAMPLE)
        self.assertEqual(dict(result.attributes), {"foo": "bar"})
        self.assertIsNotNone(result.trace_state)
        self.assertEqual(result.trace_state.get("ot"), "th:0")
