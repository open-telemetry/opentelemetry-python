# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

import json
import os
import signal
import subprocess
import sys
import unittest
from pathlib import Path

from opentelemetry.sdk.environment_variables import OTEL_EXPERIMENTAL_RESOURCE_DETECTORS


class TestDeclarativeResourceAfterFork(unittest.TestCase):
    @unittest.skipUnless(
        hasattr(os, "fork") and hasattr(os, "register_at_fork"),
        "requires os.fork and os.register_at_fork",
    )
    def test_process_resource_is_refreshed_after_fork(self):
        script_path = Path(__file__).parent / "scripts" / "declarative_resource_after_fork.py"
        env = os.environ.copy()
        env.pop(OTEL_EXPERIMENTAL_RESOURCE_DETECTORS, None)
        with subprocess.Popen(
            [sys.executable, str(script_path)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
            start_new_session=True,
        ) as process:
            try:
                stdout, stderr = process.communicate(timeout=30)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                stdout, stderr = process.communicate()
                self.fail(f"fork regression script timed out\nstdout: {stdout}\nstderr: {stderr}")
        self.assertEqual(process.returncode, 0, f"stdout: {stdout}\nstderr: {stderr}")
        payloads = [json.loads(line) for line in stdout.splitlines() if line.startswith("{")]
        child_payload, parent_payload = payloads

        # Both processes collect through the exact declaratively configured
        # provider and instrument created before fork.
        self.assertNotEqual(child_payload["pid"], parent_payload["pid"])
        self.assertEqual(child_payload["resource_pid"], child_payload["pid"])
        self.assertEqual(parent_payload["resource_pid"], parent_payload["pid"])
        self.assertEqual(parent_payload["resource_pid_after_fork"], parent_payload["pid"])
        self.assertFalse(child_payload["has_excluded_attribute"])
        self.assertFalse(parent_payload["has_excluded_attribute"])
        self.assertFalse(child_payload["has_unselected_service_attribute"])
        self.assertFalse(parent_payload["has_unselected_service_attribute"])

        # Explicit resource attributes override detector output.
        self.assertEqual(child_payload["explicit_parent_pid"], -1)
        self.assertEqual(parent_payload["explicit_parent_pid"], -1)
        self.assertEqual(parent_payload["explicit_parent_pid_after_fork"], -1)
