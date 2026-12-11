# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

import atexit
import json
import os
from pathlib import Path

from opentelemetry import metrics
from opentelemetry.configuration.file import configure_sdk, load_config_file
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.resources import PROCESS_PARENT_PID, PROCESS_PID


def _collect(reader):
    data = reader.get_metrics_data()
    return [resource_metric.resource.attributes for resource_metric in data.resource_metrics]


def main() -> None:
    # Load through the real declarative YAML parser. The detector environment
    # variable is deliberately unset by the parent test.
    config = load_config_file(str(Path(__file__).with_name("declarative_resource_after_fork.yaml")))
    configure_sdk(config)
    provider = metrics.get_meter_provider()
    # Keep this short-lived fixture's console reader from exporting during
    # process shutdown; collection is explicit in both processes below.
    atexit.unregister(provider._atexit_handler)  # pylint: disable=protected-access
    reader = InMemoryMetricReader()
    provider.add_metric_reader(reader)
    meter = provider.get_meter("cached")
    counter = meter.create_counter("fork_counter")
    parent_pid = os.getpid()
    counter.add(1)
    parent_attributes = _collect(reader)[0]

    pid = os.fork()
    if pid == 0:
        child_pid = os.getpid()
        # Reuse both the inherited provider and instrument; do not construct a
        # fresh Resource in the child.
        counter.add(1)
        attributes = _collect(reader)[0]
        print(
            json.dumps(
                {
                    "pid": child_pid,
                    "resource_pid": attributes[PROCESS_PID],
                    "explicit_parent_pid": attributes[PROCESS_PARENT_PID],
                    "has_excluded_attribute": "process.runtime.name" in attributes,
                    "has_unselected_service_attribute": "service.instance.id" in attributes,
                }
            ),
            flush=True,
        )
        os._exit(0)  # pylint: disable=protected-access

    _, status = os.waitpid(pid, 0)
    if status:
        raise RuntimeError(f"child exited with status {status}")
    counter.add(1)
    parent_after_fork_attributes = _collect(reader)[0]
    print(
        json.dumps(
            {
                "pid": parent_pid,
                "resource_pid": parent_attributes[PROCESS_PID],
                "explicit_parent_pid": parent_attributes[PROCESS_PARENT_PID],
                "resource_pid_after_fork": parent_after_fork_attributes[PROCESS_PID],
                "explicit_parent_pid_after_fork": parent_after_fork_attributes[PROCESS_PARENT_PID],
                "has_excluded_attribute": "process.runtime.name" in parent_attributes,
                "has_unselected_service_attribute": "service.instance.id" in parent_attributes,
            }
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
