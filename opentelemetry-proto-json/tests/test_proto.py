# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0
# type: ignore

from importlib.util import find_spec
from unittest import TestCase

from opentelemetry.proto_json.trace.v1.trace import Span


class TestInstrumentor(TestCase):
    def test_proto(self):
        if find_spec("opentelemetry.proto_json") is None:
            self.fail("opentelemetry-proto-json not installed")

    def test_json_round_trip(self):
        span = Span(name="span")
        self.assertEqual(Span.from_json(span.to_json()), span)
