# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

from opentelemetry.context import Context
from opentelemetry.trace import Link, SpanKind, TraceState
from opentelemetry.util.types import Attributes

from ._composable import ComposableSampler, SamplingIntent


class _ComposableAnnotating(ComposableSampler):
    def __init__(self, attributes: Attributes, delegate: ComposableSampler):
        self._attributes = dict(attributes or {})
        self._delegate = delegate
        self._description = (
            f"ComposableAnnotating{{delegate={delegate.get_description()},attributes={self._attributes}}}"
        )

    def sampling_intent(
        self,
        parent_ctx: Context | None,
        name: str,
        span_kind: SpanKind | None,
        attributes: Attributes,
        links: Sequence[Link] | None,
        trace_state: TraceState | None = None,
    ) -> SamplingIntent:
        intent = self._delegate.sampling_intent(parent_ctx, name, span_kind, attributes, links, trace_state)
        return replace(intent, attributes={**(intent.attributes or {}), **self._attributes})

    def get_description(self) -> str:
        return self._description


def composable_annotating(
    attributes: Attributes,
    delegate: ComposableSampler,
) -> ComposableSampler:
    """Returns a composable sampler that delegates the sampling decision to
    another sampler but adds attributes to sampled spans.

    - Returns a SamplingIntent that combines the delegate's threshold with additional attributes
    - The given attributes take precedence over attributes with the same key from the delegate's intent

    Args:
        attributes: Attributes to add to sampled spans.
        delegate: The underlying sampler that makes the actual sampling decision.
    """
    return _ComposableAnnotating(attributes, delegate)
