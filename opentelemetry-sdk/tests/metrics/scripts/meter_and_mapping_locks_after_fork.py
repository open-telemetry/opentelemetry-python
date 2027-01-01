# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0
# pylint: disable=protected-access

import json
import os
import signal
import sys
import threading

from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics._internal.exponential_histogram.mapping.exponent_mapping import (
    ExponentMapping,
)
from opentelemetry.sdk.metrics._internal.exponential_histogram.mapping.logarithm_mapping import (
    LogarithmMapping,
)
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.metrics.view import (
    ExponentialBucketHistogramAggregation,
    View,
)


def main() -> None:
    case = sys.argv[1]
    scale = 0 if case == "exponent" else 4
    view = View(
        instrument_name="sizes",
        aggregation=ExponentialBucketHistogramAggregation(max_scale=scale),
    )
    provider = MeterProvider(
        metric_readers=[InMemoryMetricReader()],
        views=[view],
        shutdown_on_exit=False,
    )
    meter = provider.get_meter("example")
    histogram = meter.create_histogram("sizes")
    lock = {
        "registration": meter._instrument_registration_lock,
        "api_ids": meter._instrument_ids_lock,
        "exponent": ExponentMapping._mappings_lock,
        "logarithm": LogarithmMapping._mappings_lock,
    }[case]
    ready = threading.Event()
    release = threading.Event()

    def hold() -> None:
        with lock:
            ready.set()
            release.wait(10)

    parent = os.getpid()
    worker = threading.Thread(target=hold)
    worker.start()
    try:
        assert ready.wait(3)
        pid = os.fork()
    finally:
        if os.getpid() == parent:
            release.set()
            worker.join()

    if pid == 0:
        signal.alarm(2)
        if case in ("registration", "api_ids"):
            meter.create_counter("requests")
        else:
            histogram.record(3.5)
        os._exit(0)

    _, status = os.waitpid(pid, 0)
    code = os.waitstatus_to_exitcode(status)
    provider.shutdown()
    print(json.dumps({"case": case, "exit_code": code}))
    if code != 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
