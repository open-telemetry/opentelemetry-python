# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

import pytest

from opentelemetry.sdk.trace._sampling_experimental._trace_state import (
    OtelTraceState,
)
from opentelemetry.trace import TraceState


@pytest.mark.parametrize(
    "input_str,output_str",
    (
        ("a", "a"),
        ("#", "#"),
        ("rv:1234567890abcd", "rv:1234567890abcd"),
        ("rv:01020304050607", "rv:01020304050607"),
        ("rv:1234567890abcde", ""),
        ("th:1234567890abcd", "th:1234567890abcd"),
        ("th:1234567890abcd", "th:1234567890abcd"),
        ("th:10000000000000", "th:1"),
        ("th:1234500000000", "th:12345"),
        ("th:0", "th:0"),
        ("th:100000000000000", ""),
        ("th:1234567890abcde", ""),
        pytest.param(
            f"a:{'X' * 214};rv:1234567890abcd;th:1234567890abcd;x:3",
            f"th:1234567890abcd;rv:1234567890abcd;a:{'X' * 214};x:3",
            id="long",
        ),
        ("th:x", ""),
        ("th:100000000000000", ""),
        ("th:10000000000000", "th:1"),
        ("th:1000000000000", "th:1"),
        ("th:100000000000", "th:1"),
        ("th:10000000000", "th:1"),
        ("th:1000000000", "th:1"),
        ("th:100000000", "th:1"),
        ("th:10000000", "th:1"),
        ("th:1000000", "th:1"),
        ("th:100000", "th:1"),
        ("th:10000", "th:1"),
        ("th:1000", "th:1"),
        ("th:100", "th:1"),
        ("th:10", "th:1"),
        ("th:1", "th:1"),
        ("th:10000000000001", "th:10000000000001"),
        ("th:10000000000010", "th:1000000000001"),
        ("rv:x", ""),
        ("rv:100000000000000", ""),
        ("rv:10000000000000", "rv:10000000000000"),
        ("rv:1000000000000", ""),
        ("th:ABCDEF", ""),
        ("th:+c", ""),
        ("th:-c", ""),
        ("th:0xc", ""),
        ("th:0Xc", ""),
        ("th:c_0", ""),
        ("th: c", ""),
        ("rv:AAAAAAAAAAAAAA", ""),
        ("rv:+0000000000001", ""),
        ("rv:-0000000000001", ""),
        ("rv:0x000000000001", ""),
        ("rv:0X000000000001", ""),
        ("rv:0000000_000001", ""),
        ("rv: 0000000000001", ""),
        ("rv:AAAAAAAAAAAAAA;th:c", "th:c"),
        ("th:ABC;rv:1234567890abcd", "rv:1234567890abcd"),
    ),
)
def test_marshal(input_str: str, output_str: str):
    state = OtelTraceState.parse(TraceState((("ot", input_str),))).serialize()
    assert state == output_str


@pytest.mark.parametrize(
    "value_length,expected_threshold",
    (
        pytest.param(227, "fd70a", id="exact-fit"),
        pytest.param(231, None, id="overflow"),
    ),
)
def test_serialize_threshold_update_at_size_limit(value_length: int, expected_threshold: str | None) -> None:
    random_value = "ffffffffffffff"
    other_value = "X" * value_length
    incoming = f"th:8;rv:{random_value};x:{other_value}"
    state = OtelTraceState.parse(TraceState((("ot", incoming),)))
    state.threshold = 0xFD70A000000000

    serialized = state.serialize()

    assert len(serialized) <= 256
    expected = {"rv": random_value, "x": other_value}
    if expected_threshold is not None:
        expected["th"] = expected_threshold
    assert dict(member.split(":", 1) for member in serialized.split(";")) == expected
