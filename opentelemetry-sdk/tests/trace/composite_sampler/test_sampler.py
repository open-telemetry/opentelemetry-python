# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

from dataclasses import dataclass, field
from unittest import mock

import pytest
from pytest import param as p

from opentelemetry.sdk.trace._sampling_experimental import (
    ComposableSampler,
    SamplingIntent,
    composable_always_off,
    composable_always_on,
    composable_parent_threshold,
    composable_probability,
    composite_sampler,
)
from opentelemetry.sdk.trace._sampling_experimental._trace_state import (
    OtelTraceState,
)
from opentelemetry.sdk.trace._sampling_experimental._util import (
    INVALID_RANDOM_VALUE,
    INVALID_THRESHOLD,
)
from opentelemetry.sdk.trace.sampling import Decision
from opentelemetry.trace import (
    NonRecordingSpan,
    SpanContext,
    TraceFlags,
    TraceState,
    set_span_in_context,
)

TRACE_ID = int("00112233445566778800000000000000", 16)
SPAN_ID = int("0123456789abcdef", 16)


@dataclass
class Input:
    sampler: ComposableSampler
    sampled: bool
    threshold: int | None
    random_value: int | None


@dataclass
class Output:
    sampled: bool
    threshold: int
    random_value: int


@pytest.mark.parametrize(
    "input,output",
    (
        p(
            Input(
                sampler=composable_always_on(),
                sampled=True,
                threshold=None,
                random_value=None,
            ),
            Output(sampled=True, threshold=0, random_value=INVALID_RANDOM_VALUE),
            id="min threshold no parent random value",
        ),
        p(
            Input(
                sampler=composable_always_on(),
                sampled=True,
                threshold=None,
                random_value=0x7F99AA40C02744,
            ),
            Output(sampled=True, threshold=0, random_value=0x7F99AA40C02744),
            id="min threshold with parent random value",
        ),
        p(
            Input(
                sampler=composable_always_off(),
                sampled=True,
                threshold=None,
                random_value=None,
            ),
            Output(
                sampled=False,
                threshold=INVALID_THRESHOLD,
                random_value=INVALID_RANDOM_VALUE,
            ),
            id="max threshold",
        ),
        p(
            Input(
                sampler=composable_parent_threshold(composable_always_on()),
                sampled=True,
                threshold=0x7F99AA40C02744,
                random_value=0x7F99AA40C02744,
            ),
            Output(
                sampled=True,
                threshold=0x7F99AA40C02744,
                random_value=0x7F99AA40C02744,
            ),
            id="parent based in consistent mode",
        ),
        p(
            Input(
                sampler=composable_parent_threshold(composable_always_on()),
                sampled=True,
                threshold=None,
                random_value=None,
            ),
            Output(
                sampled=True,
                threshold=INVALID_THRESHOLD,
                random_value=INVALID_RANDOM_VALUE,
            ),
            id="parent based in legacy mode",
        ),
        p(
            Input(
                sampler=composable_probability(0.5),
                sampled=True,
                threshold=None,
                random_value=0x7FFFFFFFFFFFFF,
            ),
            Output(
                sampled=False,
                threshold=INVALID_THRESHOLD,
                random_value=0x7FFFFFFFFFFFFF,
            ),
            id="half threshold not sampled",
        ),
        p(
            Input(
                sampler=composable_probability(0.5),
                sampled=False,
                threshold=None,
                random_value=0x80000000000000,
            ),
            Output(
                sampled=True,
                threshold=0x80000000000000,
                random_value=0x80000000000000,
            ),
            id="half threshold sampled",
        ),
        p(
            Input(
                sampler=composable_probability(1.0),
                sampled=False,
                threshold=0x80000000000000,
                random_value=0x80000000000000,
            ),
            Output(sampled=True, threshold=0, random_value=0x80000000000000),
            id="parent violating invariant",
        ),
    ),
)
def test_sample(input: Input, output: Output):
    parent_state = OtelTraceState.invalid()
    if input.threshold is not None:
        parent_state.threshold = input.threshold
    if input.random_value is not None:
        parent_state.random_value = input.random_value
    parent_state_str = parent_state.serialize()
    parent_trace_state = TraceState((("ot", parent_state_str),)) if parent_state_str else None
    flags = TraceFlags(TraceFlags.SAMPLED) if input.sampled else TraceFlags.get_default()
    parent_span_context = SpanContext(TRACE_ID, SPAN_ID, False, flags, parent_trace_state)
    parent_span = NonRecordingSpan(parent_span_context)
    parent_context = set_span_in_context(parent_span)

    result = composite_sampler(input.sampler).should_sample(
        parent_context, TRACE_ID, "name", trace_state=parent_trace_state
    )

    decision = Decision.RECORD_AND_SAMPLE if output.sampled else Decision.DROP
    state = OtelTraceState.parse(result.trace_state)

    assert result.decision == decision
    assert state.threshold == output.threshold
    assert state.random_value == output.random_value


@dataclass
class _FixedIntentSampler:
    threshold: int
    adjusted_count_reliable: bool = True
    decisions: list[Decision] = field(default_factory=list)

    def _record_decision(self, trace_state: TraceState, decision: Decision) -> TraceState:
        self.decisions.append(decision)
        return trace_state.add("decision", decision.name.lower())

    def sampling_intent(self, *args: object, **kwargs: object) -> SamplingIntent:
        return SamplingIntent(
            threshold=self.threshold,
            adjusted_count_reliable=self.adjusted_count_reliable,
            trace_state_provider=self._record_decision,
        )

    def get_description(self) -> str:
        return f"FixedIntent{{threshold={self.threshold}}}"


@pytest.mark.parametrize(
    "threshold,decision",
    (
        p(0, Decision.RECORD_AND_SAMPLE, id="sampled"),
        p(INVALID_THRESHOLD, Decision.DROP, id="dropped"),
    ),
)
def test_trace_state_provider_receives_decision(threshold: int, decision: Decision):
    sampler = _FixedIntentSampler(threshold)
    result = composite_sampler(sampler).should_sample(None, TRACE_ID, "name")

    assert result.decision == decision
    assert sampler.decisions == [decision]
    assert result.trace_state is not None
    assert result.trace_state.get("decision") == decision.name.lower()


@pytest.mark.parametrize(
    "adjusted_count_reliable,generated_randomness,decision,threshold",
    (
        p(True, None, Decision.RECORD_AND_SAMPLE, 0x80000000000000, id="reliable uses rv"),
        p(False, 0, Decision.DROP, INVALID_THRESHOLD, id="unreliable dropped by fresh randomness"),
        p(
            False,
            0xFFFFFFFFFFFFFF,
            Decision.RECORD_AND_SAMPLE,
            INVALID_THRESHOLD,
            id="unreliable sampled by fresh randomness",
        ),
    ),
)
def test_unreliable_adjusted_count_uses_fresh_randomness(
    adjusted_count_reliable: bool, generated_randomness: int | None, decision: Decision, threshold: int
):
    sampler = _FixedIntentSampler(0x80000000000000, adjusted_count_reliable)
    # Both the explicit rv and the trace ID randomness would sample on their own.
    trace_state = TraceState((("ot", "rv:ffffffffffffff"),))
    with mock.patch(
        "opentelemetry.sdk.trace._sampling_experimental._sampler.random.getrandbits",
        return_value=generated_randomness,
    ) as getrandbits:
        result = composite_sampler(sampler).should_sample(
            None, TRACE_ID | 0xFFFFFFFFFFFFFF, "name", trace_state=trace_state
        )

    if adjusted_count_reliable:
        getrandbits.assert_not_called()
    else:
        getrandbits.assert_called_once_with(56)
    state = OtelTraceState.parse(result.trace_state)
    assert result.decision == decision
    assert state.threshold == threshold
    assert state.random_value == 0xFFFFFFFFFFFFFF


@dataclass
class _IntentWithAttributes:
    threshold: int

    def sampling_intent(self, *args: object, **kwargs: object) -> SamplingIntent:
        return SamplingIntent(threshold=self.threshold, attributes={"foo": "bar"})

    def get_description(self) -> str:
        return f"IntentWithAttributes{{threshold={self.threshold}}}"


@pytest.mark.parametrize(
    "threshold,decision,attributes",
    (
        p(0, Decision.RECORD_AND_SAMPLE, {"foo": "bar"}, id="sampled"),
        p(INVALID_THRESHOLD, Decision.DROP, {}, id="dropped"),
    ),
)
def test_sample_intent_attributes(threshold: int, decision: Decision, attributes: dict[str, str]):
    result = composite_sampler(_IntentWithAttributes(threshold)).should_sample(None, TRACE_ID, "name")

    assert result.decision == decision
    assert result.attributes == attributes
