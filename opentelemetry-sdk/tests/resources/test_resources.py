# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

# pylint: disable=too-many-lines

import os
import platform
import subprocess
import sys
import threading
import time
import unittest
import uuid
from concurrent.futures import TimeoutError
from functools import partial
from logging import WARNING
from os import environ
from unittest.mock import MagicMock, Mock, call, mock_open, patch
from urllib import parse

import opentelemetry.sdk.resources as _resources_module
from opentelemetry.sdk.environment_variables import (
    OTEL_EXPERIMENTAL_RESOURCE_DETECTORS,
)
from opentelemetry.sdk.resources import (
    _BSD_KENV_COMMAND,
    _DEFAULT_RESOURCE,
    _EMPTY_RESOURCE,
    _LINUX_MACHINE_ID_PATHS,
    _OPENTELEMETRY_SDK_VERSION,
    HOST_ARCH,
    HOST_ID,
    HOST_NAME,
    OS_TYPE,
    OS_VERSION,
    OTEL_RESOURCE_ATTRIBUTES,
    OTEL_SERVICE_NAME,
    PROCESS_COMMAND,
    PROCESS_COMMAND_ARGS,
    PROCESS_COMMAND_LINE,
    PROCESS_EXECUTABLE_NAME,
    PROCESS_EXECUTABLE_PATH,
    PROCESS_OWNER,
    PROCESS_PARENT_PID,
    PROCESS_PID,
    PROCESS_RUNTIME_DESCRIPTION,
    PROCESS_RUNTIME_NAME,
    PROCESS_RUNTIME_VERSION,
    SERVICE_INSTANCE_ID,
    SERVICE_NAME,
    TELEMETRY_SDK_LANGUAGE,
    TELEMETRY_SDK_NAME,
    TELEMETRY_SDK_VERSION,
    OsResourceDetector,
    OTELResourceDetector,
    ProcessResourceDetector,
    Resource,
    ResourceDetector,
    ServiceInstanceIdResourceDetector,
    _get_process_dependent_resource,
    _HostResourceDetector,
    get_aggregated_resources,
)
from opentelemetry.util._importlib_metadata import (
    entry_points as real_entry_points,
)

try:
    import psutil
except ImportError:
    psutil = None

try:
    import winreg
except ImportError:
    winreg = None


class DefaultResourceDetector(ResourceDetector):
    def detect(self) -> Resource:
        return Resource.get_empty()


class ProcessDependentResourceDetector(ResourceDetector):
    def __init__(self, resource: Resource, process_dependent: bool = False) -> None:
        super().__init__()
        self.resource = resource
        self.process_dependent = process_dependent

    def detect(self) -> Resource:
        return self.resource

    def is_process_dependent(self) -> bool:
        return self.process_dependent


# pylint: disable-next=too-many-public-methods
class TestResources(unittest.TestCase):
    def setUp(self) -> None:
        environ[OTEL_RESOURCE_ATTRIBUTES] = ""
        self._service_instance_id = ServiceInstanceIdResourceDetector().detect().attributes[SERVICE_INSTANCE_ID]

    def tearDown(self) -> None:
        environ.pop(OTEL_RESOURCE_ATTRIBUTES)

    @patch("sys.executable", "/usr/bin/python3")
    def test_create(self):
        attributes = {
            "service": "ui",
            "version": 1,
            "has_bugs": True,
            "cost": 112.12,
        }

        expected_attributes = {
            "service": "ui",
            "version": 1,
            "has_bugs": True,
            "cost": 112.12,
            TELEMETRY_SDK_NAME: "opentelemetry",
            TELEMETRY_SDK_LANGUAGE: "python",
            TELEMETRY_SDK_VERSION: _OPENTELEMETRY_SDK_VERSION,
            SERVICE_INSTANCE_ID: self._service_instance_id,
            SERVICE_NAME: "unknown_service:python3",
        }

        resource = Resource.create(attributes)
        self.assertIsInstance(resource, Resource)
        self.assertEqual(resource.attributes, expected_attributes)
        # Detectors now set schema URL to V1_44_0 per specification
        self.assertEqual(resource.schema_url, "https://opentelemetry.io/schemas/1.44.0")

        schema_url = "https://opentelemetry.io/schemas/1.44.0"

        resource = Resource.create(attributes, schema_url)
        self.assertIsInstance(resource, Resource)
        self.assertEqual(resource.attributes, expected_attributes)
        self.assertEqual(resource.schema_url, schema_url)

        environ[OTEL_RESOURCE_ATTRIBUTES] = "key=value"
        resource = Resource.create(attributes)
        self.assertIsInstance(resource, Resource)
        expected_with_envar = expected_attributes.copy()
        expected_with_envar["key"] = "value"
        self.assertEqual(resource.attributes, expected_with_envar)
        environ[OTEL_RESOURCE_ATTRIBUTES] = ""

        resource = Resource.get_empty()
        self.assertEqual(resource, _EMPTY_RESOURCE)

        expected_default = _DEFAULT_RESOURCE.merge(
            Resource(
                {
                    SERVICE_INSTANCE_ID: self._service_instance_id,
                    SERVICE_NAME: "unknown_service:python3",
                },
                "https://opentelemetry.io/schemas/1.44.0",
            )
        )

        resource = Resource.create(None)
        self.assertEqual(resource, expected_default)
        self.assertEqual(resource.schema_url, "https://opentelemetry.io/schemas/1.44.0")

        resource = Resource.create(None, None)
        self.assertEqual(resource, expected_default)
        self.assertEqual(resource.schema_url, "https://opentelemetry.io/schemas/1.44.0")

        resource = Resource.create({})
        self.assertEqual(resource, expected_default)
        self.assertEqual(resource.schema_url, "https://opentelemetry.io/schemas/1.44.0")

        resource = Resource.create({}, None)
        self.assertEqual(resource, expected_default)
        self.assertEqual(resource.schema_url, "https://opentelemetry.io/schemas/1.44.0")

    def test_resource_merge(self):
        left = Resource({"service": "ui"})
        right = Resource({"host": "service-host"})
        self.assertEqual(
            left.merge(right),
            Resource({"service": "ui", "host": "service-host"}),
        )
        schema_urls = (
            "https://opentelemetry.io/schemas/1.2.0",
            "https://opentelemetry.io/schemas/1.3.0",
        )

        # Test merge semantics with direct Resource construction (not Resource.create)
        left = Resource({}, "")
        right = Resource({}, "")
        self.assertEqual(left.merge(right).schema_url, "")

        left = Resource({}, "")
        right = Resource({}, schema_urls[0])
        self.assertEqual(left.merge(right).schema_url, schema_urls[0])

        left = Resource({}, schema_urls[0])
        right = Resource({}, "")
        self.assertEqual(left.merge(right).schema_url, schema_urls[0])

        left = Resource({}, schema_urls[0])
        right = Resource({}, schema_urls[0])
        self.assertEqual(left.merge(right).schema_url, schema_urls[0])

        left = Resource({"a": "left", "shared": "left"}, schema_urls[0])
        right = Resource({"b": "right", "shared": "right"}, schema_urls[1])
        with self.assertLogs(level=WARNING) as log_entry:
            merged = left.merge(right)
            self.assertEqual(
                merged.attributes,
                {"a": "left", "b": "right", "shared": "right"},
            )
            self.assertEqual(merged.schema_url, "")
            self.assertIn(schema_urls[0], log_entry.output[0])
            self.assertIn(schema_urls[1], log_entry.output[0])

        # The conflict persists through further merges, even if a later
        # schema_url happens to match one of the originally conflicting ones.
        third = Resource.create({}, schema_urls[0])
        self.assertEqual(merged.merge(third).schema_url, "")

        fourth = Resource.create({}, None)
        self.assertEqual(merged.merge(fourth).schema_url, "")

    def test_conflict_eq_hash(self):
        left = Resource({"a": "1"}, "https://opentelemetry.io/schemas/1.2.0")
        right = Resource({"a": "1"}, "https://opentelemetry.io/schemas/1.3.0")
        with self.assertLogs(level=WARNING):
            cleared = left.merge(right)
            cleared_again = left.merge(right)

        cases = (
            ("cleared vs plain", cleared, Resource({"a": "1"}), False),
            ("cleared vs cleared", cleared, cleared_again, True),
        )
        for name, first, second, expected in cases:
            with self.subTest(name):
                for check, actual in (
                    ("eq", first == second),
                    ("hash", hash(first) == hash(second)),
                ):
                    with self.subTest(check):
                        self.assertEqual(actual, expected)

    def test_hash_cached(self):
        with patch("opentelemetry.sdk.resources.dumps", wraps=_resources_module.dumps) as mock_dumps:
            resource = Resource(
                {"service.name": "svc", "env": "prod", "tags": ["a", "b"]},
                "https://opentelemetry.io/schemas/1.2.0",
            )
            self.assertEqual(mock_dumps.call_count, 0)

            first_hash = hash(resource)
            self.assertEqual(mock_dumps.call_count, 1)

            lookup = {resource: "ok"}
            self.assertEqual(hash(resource), first_hash)
            self.assertEqual(lookup[resource], "ok")
            self.assertEqual(mock_dumps.call_count, 1)

            equal_resource = Resource(
                {"env": "prod", "service.name": "svc", "tags": ("a", "b")},
                "https://opentelemetry.io/schemas/1.2.0",
            )
            self.assertEqual(hash(equal_resource), first_hash)
            self.assertEqual(lookup[equal_resource], "ok")
            self.assertEqual(mock_dumps.call_count, 2)

    def test_resource_merge_empty_string(self):
        """Verify Resource.merge behavior with the empty string.

        Attributes from the source Resource take precedence, with
        the exception of the empty string.

        """
        left = Resource({"service": "ui", "host": ""})
        right = Resource({"host": "service-host", "service": "not-ui"})
        self.assertEqual(
            left.merge(right),
            Resource({"service": "not-ui", "host": "service-host"}),
        )

    @patch("sys.executable", "/usr/bin/python3")
    def test_immutability(self):
        attributes = {
            "service": "ui",
            "version": 1,
            "has_bugs": True,
            "cost": 112.12,
        }

        default_attributes = {
            TELEMETRY_SDK_NAME: "opentelemetry",
            TELEMETRY_SDK_LANGUAGE: "python",
            TELEMETRY_SDK_VERSION: _OPENTELEMETRY_SDK_VERSION,
            SERVICE_INSTANCE_ID: self._service_instance_id,
            SERVICE_NAME: "unknown_service:python3",
        }

        attributes_copy = attributes.copy()
        attributes_copy.update(default_attributes)

        resource = Resource.create(attributes)
        self.assertEqual(resource.attributes, attributes_copy)
        # Detectors now set schema URL to V1_44_0 per specification
        self.assertEqual(resource.schema_url, "https://opentelemetry.io/schemas/1.44.0")

        with self.assertRaises(TypeError):
            resource.attributes["has_bugs"] = False
        self.assertEqual(resource.attributes, attributes_copy)

        attributes["cost"] = 999.91
        self.assertEqual(resource.attributes, attributes_copy)

        with self.assertRaises(AttributeError):
            resource.schema_url = "bug"

        # Detectors now set schema URL to V1_44_0 per specification
        self.assertEqual(resource.schema_url, "https://opentelemetry.io/schemas/1.44.0")

    def test_invalid_resource_attribute_values(self):
        # This class has no __str__ or __repr__ method, so BoundedAttributes does
        # not attempt to convert it to a string and defaults to returning None.
        class NoStrNoRepr:
            def __init__(self):
                pass

        # Empty key will get dropped.
        with self.assertLogs(level=WARNING):
            resource = Resource(
                {
                    SERVICE_NAME: "test",
                    "bad-type": NoStrNoRepr(),
                    "": "empty-key-value",
                }
            )
        self.assertEqual(
            resource.attributes,
            {
                SERVICE_NAME: "test",
                "bad-type": None,
            },
        )
        self.assertEqual(len(resource.attributes), 2)

    @patch("sys.executable", "/usr/bin/python3")
    @patch("opentelemetry.sdk.resources._build_resource_detectors")
    def test_aggregated_resources_no_detectors(self, mock_build_detectors):
        mock_build_detectors.return_value = []
        aggregated_resources = get_aggregated_resources([])
        self.assertEqual(
            aggregated_resources,
            _DEFAULT_RESOURCE.merge(
                Resource(
                    {
                        SERVICE_NAME: "unknown_service:python3",
                    },
                    "",
                )
            ),
        )

    def test_aggregated_resources_with_default_destroying_static_resource(
        self,
    ):
        static_resource = Resource({"static_key": "static_value"})

        self.assertEqual(
            get_aggregated_resources([], initial_resource=static_resource),
            static_resource,
        )

        resource_detector = Mock(spec=ResourceDetector)
        resource_detector.detect.return_value = Resource(
            {"static_key": "try_to_overwrite_existing_value", "key": "value"}
        )
        self.assertEqual(
            get_aggregated_resources([resource_detector], initial_resource=static_resource),
            Resource(
                {
                    "static_key": "try_to_overwrite_existing_value",
                    "key": "value",
                }
            ),
        )

    @patch("sys.executable", "/usr/bin/python3")
    @patch("opentelemetry.sdk.resources._build_resource_detectors")
    def test_aggregated_resources_multiple_detectors(self, mock_build_detectors):
        mock_build_detectors.return_value = []
        resource_detector1 = Mock(spec=ResourceDetector)
        resource_detector1.detect.return_value = Resource({"key1": "value1"})
        resource_detector2 = Mock(spec=ResourceDetector)
        resource_detector2.detect.return_value = Resource({"key2": "value2", "key3": "value3"})
        resource_detector3 = Mock(spec=ResourceDetector)
        resource_detector3.detect.return_value = Resource(
            {
                "key2": "try_to_overwrite_existing_value",
                "key3": "try_to_overwrite_existing_value",
                "key4": "value4",
            }
        )

        self.assertEqual(
            get_aggregated_resources([resource_detector1, resource_detector2, resource_detector3]),
            _DEFAULT_RESOURCE.merge(
                Resource(
                    {
                        SERVICE_NAME: "unknown_service:python3",
                    },
                    "",
                )
            ).merge(
                Resource(
                    {
                        "key1": "value1",
                        "key2": "try_to_overwrite_existing_value",
                        "key3": "try_to_overwrite_existing_value",
                        "key4": "value4",
                    }
                )
            ),
        )

    @patch("sys.executable", "/usr/bin/python3")
    @patch("opentelemetry.sdk.resources._build_resource_detectors")
    def test_aggregated_resources_different_schema_urls(self, mock_build_detectors):
        mock_build_detectors.return_value = []
        resource_detector1 = Mock(spec=ResourceDetector)
        resource_detector1.detect.return_value = Resource({"key1": "value1"}, "")
        resource_detector2 = Mock(spec=ResourceDetector)
        resource_detector2.detect.return_value = Resource({"key2": "value2", "key3": "value3"}, "url1")
        resource_detector3 = Mock(spec=ResourceDetector)
        resource_detector3.detect.return_value = Resource(
            {
                "key2": "try_to_overwrite_existing_value",
                "key3": "try_to_overwrite_existing_value",
                "key4": "value4",
            },
            "url2",
        )
        resource_detector4 = Mock(spec=ResourceDetector)
        resource_detector4.detect.return_value = Resource(
            {
                "key2": "try_to_overwrite_existing_value",
                "key3": "try_to_overwrite_existing_value",
                "key4": "value4",
            },
            "url1",
        )
        self.assertEqual(
            get_aggregated_resources([resource_detector1, resource_detector2]),
            _DEFAULT_RESOURCE.merge(
                Resource(
                    {
                        SERVICE_NAME: "unknown_service:python3",
                    },
                    "",
                )
            ).merge(
                Resource(
                    {"key1": "value1", "key2": "value2", "key3": "value3"},
                    "url1",
                )
            ),
        )
        with self.assertLogs(level=WARNING) as log_entry:
            self.assertEqual(
                get_aggregated_resources([resource_detector2, resource_detector3]),
                _DEFAULT_RESOURCE.merge(
                    Resource(
                        {
                            SERVICE_NAME: "unknown_service:python3",
                        },
                        "",
                    )
                )
                .merge(Resource({"key2": "value2", "key3": "value3"}, "url1"))
                .merge(
                    Resource(
                        {
                            "key2": "try_to_overwrite_existing_value",
                            "key3": "try_to_overwrite_existing_value",
                            "key4": "value4",
                        },
                        "url2",
                    )
                ),
            )
            self.assertIn("url1", log_entry.output[0])
            self.assertIn("url2", log_entry.output[0])
        with self.assertLogs(level=WARNING):
            self.assertEqual(
                get_aggregated_resources(
                    [
                        resource_detector2,
                        resource_detector3,
                        resource_detector4,
                        resource_detector1,
                    ]
                ),
                _DEFAULT_RESOURCE.merge(
                    Resource(
                        {
                            SERVICE_NAME: "unknown_service:python3",
                        },
                        "",
                    )
                )
                .merge(Resource({"key2": "value2", "key3": "value3"}, "url1"))
                .merge(
                    Resource(
                        {
                            "key2": "try_to_overwrite_existing_value",
                            "key3": "try_to_overwrite_existing_value",
                            "key4": "value4",
                        },
                        "url2",
                    )
                )
                .merge(
                    Resource(
                        {
                            "key2": "try_to_overwrite_existing_value",
                            "key3": "try_to_overwrite_existing_value",
                            "key4": "value4",
                        },
                        "url1",
                    )
                )
                .merge(Resource({"key1": "value1"}, "")),
            )
            self.assertIn("url1", log_entry.output[0])
            self.assertIn("url2", log_entry.output[0])

    @patch("sys.executable", "/usr/bin/python3")
    @patch("opentelemetry.sdk.resources._build_resource_detectors")
    def test_resource_detector_ignore_error(self, mock_build_detectors):
        mock_build_detectors.return_value = []
        resource_detector = Mock(spec=ResourceDetector)
        resource_detector.detect.side_effect = Exception()
        resource_detector.raise_on_error = False
        with self.assertLogs(level=WARNING):
            self.assertEqual(
                get_aggregated_resources([resource_detector]),
                _DEFAULT_RESOURCE.merge(
                    Resource(
                        {
                            SERVICE_NAME: "unknown_service:python3",
                        },
                        "",
                    )
                ),
            )

    def test_resource_detector_raise_error(self):
        resource_detector = Mock(spec=ResourceDetector)
        resource_detector.detect.side_effect = Exception()
        resource_detector.raise_on_error = True
        self.assertRaises(Exception, get_aggregated_resources, [resource_detector])

    def test_aggregated_resources_joins_detector_threads(self):
        # A detector that takes longer than the timeout is skipped, but its
        # worker thread must be joined before the call returns so no threads
        # outlive resource creation.
        worker_threads = []

        def slow_detect():
            worker_threads.append(threading.current_thread())
            time.sleep(0.5)

        resource_detector = Mock(spec=ResourceDetector)
        resource_detector.detect.side_effect = slow_detect
        resource_detector.raise_on_error = False

        with self.assertLogs(level=WARNING) as log_entry:
            self.assertEqual(
                get_aggregated_resources(
                    [resource_detector],
                    initial_resource=_DEFAULT_RESOURCE,
                    timeout=0.1,
                ),
                _DEFAULT_RESOURCE,
            )

        self.assertIn("took longer than", log_entry.output[0])
        self.assertEqual(len(worker_threads), 1)
        self.assertFalse(worker_threads[0].is_alive())

    def test_resource_detector_is_not_process_dependent_by_default(self):
        self.assertFalse(DefaultResourceDetector().is_process_dependent())

    def test_process_resource_detector_is_process_dependent(self):
        self.assertTrue(ProcessResourceDetector().is_process_dependent())

    @patch("opentelemetry.sdk.resources._build_resource_detectors")
    def test_get_process_dependent_resource(self, build_resource_detectors_mock):
        build_resource_detectors_mock.return_value = [
            ProcessDependentResourceDetector(Resource({"ignored": "ignored"})),
            ProcessDependentResourceDetector(Resource({"one": "one", "two": "old"}), process_dependent=True),
            ProcessDependentResourceDetector(
                Resource({"two": "new", "three": "three"}),
                process_dependent=True,
            ),
        ]

        self.assertEqual(
            _get_process_dependent_resource(),
            Resource({"one": "one", "two": "new", "three": "three"}),
        )

    @patch("opentelemetry.sdk.resources._build_resource_detectors")
    def test_get_process_dependent_resource_empty(self, build_resource_detectors_mock):
        build_resource_detectors_mock.return_value = [
            ProcessDependentResourceDetector(Resource({"ignored": "ignored"})),
        ]

        self.assertEqual(_get_process_dependent_resource(), Resource.get_empty())

    @patch("sys.executable", "/usr/bin/python3")
    @patch("opentelemetry.sdk.resources.logger")
    @patch("opentelemetry.sdk.resources._build_resource_detectors")
    def test_resource_detector_timeout(self, mock_build_detectors, mock_logger):
        mock_build_detectors.return_value = []
        resource_detector = Mock(spec=ResourceDetector)
        resource_detector.detect.side_effect = TimeoutError()
        resource_detector.raise_on_error = False
        self.assertEqual(
            get_aggregated_resources([resource_detector]),
            _DEFAULT_RESOURCE.merge(
                Resource(
                    {
                        SERVICE_NAME: "unknown_service:python3",
                    },
                    "",
                )
            ),
        )
        mock_logger.warning.assert_called_with(
            "Detector %s took longer than %s seconds, skipping",
            resource_detector,
            5,
        )

    @patch.dict(
        environ,
        {"OTEL_RESOURCE_ATTRIBUTES": "key1=env_value1,key2=env_value2"},
    )
    def test_env_priority(self):
        resource_env = Resource.create()
        self.assertEqual(resource_env.attributes["key1"], "env_value1")
        self.assertEqual(resource_env.attributes["key2"], "env_value2")

        resource_env_override = Resource.create({"key1": "value1", "key2": "value2"})
        self.assertEqual(resource_env_override.attributes["key1"], "value1")
        self.assertEqual(resource_env_override.attributes["key2"], "value2")

    @patch.dict(
        environ,
        {
            OTEL_SERVICE_NAME: "test-srv-name",
            OTEL_RESOURCE_ATTRIBUTES: "service.name=svc-name-from-resource",
        },
    )
    def test_service_name_env(self):
        resource = Resource.create()
        self.assertEqual(resource.attributes["service.name"], "test-srv-name")

        resource = Resource.create({"service.name": "from-code"})
        self.assertEqual(resource.attributes["service.name"], "from-code")

    @patch("sys.executable", "")
    def test_service_name_without_sys_executable(self):
        resource = Resource.create()
        self.assertEqual(resource.attributes["service.name"], "unknown_service")


# pylint: disable=too-many-public-methods
def _make_detector_ep(resource):
    return Mock(**{"load.return_value": Mock(return_value=Mock(**{"detect.return_value": resource}))})


class TestOTELResourceDetector(unittest.TestCase):
    def setUp(self) -> None:
        environ[OTEL_RESOURCE_ATTRIBUTES] = ""

    def tearDown(self) -> None:
        environ.pop(OTEL_RESOURCE_ATTRIBUTES)

    def test_empty(self):
        detector = OTELResourceDetector()
        environ[OTEL_RESOURCE_ATTRIBUTES] = ""
        self.assertEqual(detector.detect(), Resource.get_empty())

    def test_one(self):
        detector = OTELResourceDetector()
        environ[OTEL_RESOURCE_ATTRIBUTES] = "k=v"
        self.assertEqual(detector.detect(), Resource({"k": "v"}))

    def test_one_with_whitespace(self):
        detector = OTELResourceDetector()
        environ[OTEL_RESOURCE_ATTRIBUTES] = "    k  = v   "
        self.assertEqual(detector.detect(), Resource({"k": "v"}))

    def test_multiple(self):
        detector = OTELResourceDetector()
        environ[OTEL_RESOURCE_ATTRIBUTES] = "k=v,k2=v2"
        self.assertEqual(detector.detect(), Resource({"k": "v", "k2": "v2"}))

    def test_multiple_with_whitespace(self):
        detector = OTELResourceDetector()
        environ[OTEL_RESOURCE_ATTRIBUTES] = "    k  = v  , k2   = v2 "
        self.assertEqual(detector.detect(), Resource({"k": "v", "k2": "v2"}))

    def test_invalid_key_value_pairs(self):
        detector = OTELResourceDetector()
        environ[OTEL_RESOURCE_ATTRIBUTES] = "k=v,k2=v2,invalid,,foo=bar=baz,"
        with self.assertLogs(level=WARNING):
            self.assertEqual(
                detector.detect(),
                Resource({"k": "v", "k2": "v2", "foo": "bar=baz"}),
            )

    def test_multiple_with_url_decode(self):
        detector = OTELResourceDetector()
        environ[OTEL_RESOURCE_ATTRIBUTES] = "key=value%20test%0A, key2=value+%202"
        self.assertEqual(
            detector.detect(),
            Resource({"key": "value test\n", "key2": "value+ 2"}),
        )
        self.assertEqual(
            detector.detect(),
            Resource(
                {
                    "key": parse.unquote("value%20test%0A"),
                    "key2": parse.unquote("value+%202"),
                }
            ),
        )

    def test_url_decode_keys(self):
        detector = OTELResourceDetector()
        environ[OTEL_RESOURCE_ATTRIBUTES] = "my%2Ckey=v1, k%3Dv=v2, plain%20key=v3"
        self.assertEqual(
            detector.detect(),
            Resource({"my,key": "v1", "k=v": "v2", "plain key": "v3"}),
        )

    @patch.dict(
        environ,
        {OTEL_SERVICE_NAME: "test-srv-name"},
    )
    def test_service_name_env(self):
        detector = OTELResourceDetector()
        self.assertEqual(
            detector.detect(),
            Resource({"service.name": "test-srv-name"}),
        )

    @patch.dict(
        environ,
        {
            OTEL_SERVICE_NAME: "from-service-name",
            OTEL_RESOURCE_ATTRIBUTES: "service.name=from-resource-attrs",
        },
    )
    def test_service_name_env_precedence(self):
        detector = OTELResourceDetector()
        self.assertEqual(
            detector.detect(),
            Resource({"service.name": "from-service-name"}),
        )

    @patch(
        "sys.orig_argv",
        ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"],
    )
    @patch("sys.executable", "/usr/bin/uvicorn")
    def test_process_detector(self):
        initial_resource = Resource({"foo": "bar"})
        aggregated_resource = get_aggregated_resources([ProcessResourceDetector()], initial_resource)

        self.assertIn(
            PROCESS_RUNTIME_NAME,
            aggregated_resource.attributes.keys(),
        )
        self.assertIn(
            PROCESS_RUNTIME_DESCRIPTION,
            aggregated_resource.attributes.keys(),
        )
        self.assertIn(
            PROCESS_RUNTIME_VERSION,
            aggregated_resource.attributes.keys(),
        )

        self.assertEqual(aggregated_resource.attributes[PROCESS_PID], os.getpid())
        if hasattr(os, "getppid"):
            self.assertEqual(
                aggregated_resource.attributes[PROCESS_PARENT_PID],
                os.getppid(),
            )

        if psutil is not None:
            self.assertEqual(
                aggregated_resource.attributes[PROCESS_OWNER],
                psutil.Process().username(),
            )

        self.assertEqual(
            aggregated_resource.attributes[PROCESS_EXECUTABLE_NAME],
            "uvicorn",
        )
        self.assertEqual(
            aggregated_resource.attributes[PROCESS_EXECUTABLE_PATH],
            "/usr/bin/uvicorn",
        )
        self.assertEqual(aggregated_resource.attributes[PROCESS_COMMAND], "uvicorn")
        self.assertNotIn(
            PROCESS_COMMAND_LINE,
            aggregated_resource.attributes,
        )
        self.assertNotIn(
            PROCESS_COMMAND_ARGS,
            aggregated_resource.attributes,
        )

    @patch(
        "sys.orig_argv",
        ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"],
    )
    def test_process_detector_includes_command_args_on_opt_in(self):
        initial_resource = Resource({"foo": "bar"})
        aggregated_resource = get_aggregated_resources(
            [ProcessResourceDetector(include_command_args=True)],
            initial_resource,
        )

        self.assertEqual(
            aggregated_resource.attributes[PROCESS_COMMAND_LINE],
            " ".join(sys.orig_argv),
        )
        self.assertEqual(
            aggregated_resource.attributes[PROCESS_COMMAND_ARGS],
            tuple(sys.orig_argv),
        )

    def test_process_detector_does_not_iterate_orig_argv_by_default(self):
        class SensitiveOrigArgv:
            def __getitem__(self, index):
                if index == 0:
                    return "uvicorn"
                raise AssertionError("unexpected argv access")

            def __iter__(self):
                raise AssertionError("unexpected argv iteration")

        with patch("sys.orig_argv", SensitiveOrigArgv()):
            aggregated_resource = get_aggregated_resources(
                [ProcessResourceDetector()],
                Resource({"foo": "bar"}),
            )

        self.assertEqual(
            aggregated_resource.attributes[PROCESS_COMMAND],
            "uvicorn",
        )
        self.assertNotIn(
            PROCESS_COMMAND_LINE,
            aggregated_resource.attributes,
        )
        self.assertNotIn(
            PROCESS_COMMAND_ARGS,
            aggregated_resource.attributes,
        )

    @patch("sys.orig_argv", ["/usr/bin/python", "-m", "myapp"])
    def test_process_detector_uses_orig_argv_for_python_m(self):
        """For ``python -m <module>`` invocations sys.argv[0] is rewritten to
        the resolved module path, losing the ``-m <module>`` information.
        sys.orig_argv preserves the original invocation and must be preferred.
        See https://github.com/open-telemetry/opentelemetry-python/issues/4518.
        """
        aggregated_resource = get_aggregated_resources([ProcessResourceDetector()], Resource({"foo": "bar"}))

        self.assertEqual(
            aggregated_resource.attributes[PROCESS_COMMAND],
            "/usr/bin/python",
        )
        self.assertNotIn(
            PROCESS_COMMAND_LINE,
            aggregated_resource.attributes,
        )
        self.assertNotIn(
            PROCESS_COMMAND_ARGS,
            aggregated_resource.attributes,
        )

    @patch("sys.orig_argv", ["/usr/bin/python", "-m", "myapp"])
    def test_process_detector_uses_orig_argv_for_python_m_on_opt_in(self):
        aggregated_resource = get_aggregated_resources(
            [ProcessResourceDetector(include_command_args=True)],
            Resource({"foo": "bar"}),
        )

        self.assertEqual(
            aggregated_resource.attributes[PROCESS_COMMAND],
            "/usr/bin/python",
        )
        self.assertEqual(
            aggregated_resource.attributes[PROCESS_COMMAND_LINE],
            "/usr/bin/python -m myapp",
        )
        self.assertEqual(
            aggregated_resource.attributes[PROCESS_COMMAND_ARGS],
            ("/usr/bin/python", "-m", "myapp"),
        )

    @patch("sys.executable", None)
    def test_process_detector_handles_missing_executable(self):
        initial_resource = Resource({"foo": "bar"})
        aggregated_resource = get_aggregated_resources([ProcessResourceDetector()], initial_resource)

        self.assertEqual(
            aggregated_resource.attributes[PROCESS_EXECUTABLE_NAME],
            "",
        )
        self.assertEqual(
            aggregated_resource.attributes[PROCESS_EXECUTABLE_PATH],
            "",
        )

    @patch("sys.executable", "/usr/bin/python3")
    def test_resource_detector_entry_points_default(self):
        resource = Resource({}).create()

        self.assertEqual(resource.attributes["telemetry.sdk.language"], "python")
        self.assertEqual(resource.attributes["telemetry.sdk.name"], "opentelemetry")
        self.assertEqual(resource.attributes["service.name"], "unknown_service:python3")
        self.assertEqual(resource.schema_url, "https://opentelemetry.io/schemas/1.44.0")

        resource = Resource({}).create({"a": "b", "c": "d"})

        self.assertEqual(resource.attributes["telemetry.sdk.language"], "python")
        self.assertEqual(resource.attributes["telemetry.sdk.name"], "opentelemetry")
        self.assertEqual(resource.attributes["service.name"], "unknown_service:python3")
        self.assertEqual(resource.attributes["a"], "b")
        self.assertEqual(resource.attributes["c"], "d")
        self.assertEqual(resource.schema_url, "https://opentelemetry.io/schemas/1.44.0")

    @patch.dict(environ, {OTEL_EXPERIMENTAL_RESOURCE_DETECTORS: "mock"}, clear=True)
    @patch(
        "opentelemetry.util._importlib_metadata.entry_points",
        Mock(
            return_value=[
                Mock(**{"load.return_value": Mock(return_value=Mock(**{"detect.return_value": Resource({"a": "b"}, "https://opentelemetry.io/schemas/1.44.0")}))})
            ]
        ),
    )
    @patch("sys.executable", "/usr/bin/python3")
    def test_resource_detector_entry_points_non_default(self):
        resource = Resource({}).create()
        self.assertEqual(resource.attributes["telemetry.sdk.language"], "python")
        self.assertEqual(resource.attributes["telemetry.sdk.name"], "opentelemetry")
        self.assertEqual(resource.attributes["service.name"], "unknown_service:python3")
        self.assertEqual(resource.attributes["a"], "b")
        self.assertEqual(resource.schema_url, "https://opentelemetry.io/schemas/1.44.0")

    @patch.dict(environ, {OTEL_EXPERIMENTAL_RESOURCE_DETECTORS: ""}, clear=True)
    def test_resource_detector_entry_points_empty(self):
        resource = Resource({}).create()
        self.assertEqual(resource.attributes["telemetry.sdk.language"], "python")

    @patch.dict(environ, {OTEL_EXPERIMENTAL_RESOURCE_DETECTORS: "os"}, clear=True)
    def test_resource_detector_entry_points_os(self):
        resource = Resource({}).create()

        self.assertIn(OS_TYPE, resource.attributes)
        self.assertIn(OS_VERSION, resource.attributes)

    @patch.dict(environ, {OTEL_EXPERIMENTAL_RESOURCE_DETECTORS: "*"}, clear=True)
    def test_resource_detector_entry_points_all(self):
        resource = Resource({}).create()

        self.assertIn(
            TELEMETRY_SDK_NAME,
            resource.attributes,
            "'otel' resource detector not enabled",
        )
        self.assertIn(OS_TYPE, resource.attributes, "'os' resource detector not enabled")
        self.assertIn(
            HOST_ARCH,
            resource.attributes,
            "'host' resource detector not enabled",
        )
        self.assertIn(
            PROCESS_RUNTIME_NAME,
            resource.attributes,
            "'process' resource detector not enabled",
        )

    @patch("sys.executable", "/usr/bin/python4")
    def test_resource_detector_entry_points_otel(self):
        """
        Test that OTELResourceDetector-resource-generated attributes are
        always being added.
        """
        with patch.dict(environ, {OTEL_RESOURCE_ATTRIBUTES: "a=b,c=d"}, clear=True):
            resource = Resource({}).create()
            self.assertEqual(resource.attributes["telemetry.sdk.language"], "python")
            self.assertEqual(resource.attributes["telemetry.sdk.name"], "opentelemetry")
            self.assertEqual(resource.attributes["service.name"], "unknown_service:python4")
            self.assertEqual(resource.attributes["a"], "b")
            self.assertEqual(resource.attributes["c"], "d")
            self.assertEqual(resource.schema_url, "https://opentelemetry.io/schemas/1.44.0")

        with patch.dict(
            environ,
            {
                OTEL_RESOURCE_ATTRIBUTES: "a=b,c=d",
                OTEL_EXPERIMENTAL_RESOURCE_DETECTORS: "process",
            },
            clear=True,
        ):
            resource = Resource({}).create()
            self.assertEqual(resource.attributes["telemetry.sdk.language"], "python")
            self.assertEqual(resource.attributes["telemetry.sdk.name"], "opentelemetry")
            self.assertEqual(
                resource.attributes["service.name"],
                "unknown_service:python4",
            )
            self.assertEqual(resource.attributes["a"], "b")
            self.assertEqual(resource.attributes["c"], "d")
            self.assertIn(PROCESS_RUNTIME_NAME, resource.attributes.keys())
            self.assertIn(PROCESS_RUNTIME_DESCRIPTION, resource.attributes.keys())
            self.assertIn(PROCESS_RUNTIME_VERSION, resource.attributes.keys())
            self.assertEqual(resource.schema_url, "https://opentelemetry.io/schemas/1.44.0")

    @patch.dict(
        environ,
        {OTEL_EXPERIMENTAL_RESOURCE_DETECTORS: "mock_a,mock_b"},
        clear=True,
    )
    def test_resource_detector_ordering_last_wins(self):
        """Last detector in OTEL_EXPERIMENTAL_RESOURCE_DETECTORS wins on conflict."""
        ep_a = _make_detector_ep(Resource({"conflict_key": "from_a"}))
        ep_b = _make_detector_ep(Resource({"conflict_key": "from_b"}))

        def side_effect(*args, **kwargs):
            return {"mock_a": [ep_a], "mock_b": [ep_b]}.get(kwargs.get("name", ""), [])

        with patch(
            "opentelemetry.util._importlib_metadata.entry_points",
            side_effect=side_effect,
        ):
            resource = Resource({}).create()

        self.assertEqual(resource.attributes["conflict_key"], "from_b")

    @patch.dict(
        environ,
        {
            OTEL_EXPERIMENTAL_RESOURCE_DETECTORS: "mock",
            OTEL_RESOURCE_ATTRIBUTES: "conflict_key=otel_value",
        },
        clear=True,
    )
    def test_otel_detector_appended_last(self):
        """'otel' detector is always appended last, so its attributes win over earlier detectors."""
        ep_mock = _make_detector_ep(Resource({"conflict_key": "mock_value"}))

        def side_effect(*args, **kwargs):
            if kwargs.get("name") == "mock":
                return [ep_mock]
            return real_entry_points(*args, **kwargs)

        with patch(
            "opentelemetry.util._importlib_metadata.entry_points",
            side_effect=side_effect,
        ):
            resource = Resource({}).create()

        self.assertEqual(resource.attributes["conflict_key"], "otel_value")

    @patch("platform.system", lambda: "Linux")
    @patch("platform.release", lambda: "666.5.0-35-generic")
    def test_os_detector_linux(self):
        resource = get_aggregated_resources(
            [OsResourceDetector()],
            Resource({}),
        )

        self.assertEqual(resource.attributes[OS_TYPE], "linux")
        self.assertEqual(resource.attributes[OS_VERSION], "666.5.0-35-generic")

    @patch("platform.system", lambda: "Windows")
    @patch("platform.version", lambda: "10.0.666")
    def test_os_detector_windows(self):
        resource = get_aggregated_resources(
            [OsResourceDetector()],
            Resource({}),
        )

        self.assertEqual(resource.attributes[OS_TYPE], "windows")
        self.assertEqual(resource.attributes[OS_VERSION], "10.0.666")

    @patch("platform.system", lambda: "SunOS")
    @patch("platform.version", lambda: "666.4.0.15.0")
    def test_os_detector_solaris(self):
        resource = get_aggregated_resources(
            [OsResourceDetector()],
            Resource({}),
        )

        self.assertEqual(resource.attributes[OS_TYPE], "solaris")
        self.assertEqual(resource.attributes[OS_VERSION], "666.4.0.15.0")


_IOREG_OUTPUT = """+-o IOPlatformExpertDevice  <class IOPlatformExpertDevice>
    {
      "IOPlatformUUID" = "AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE"
      "IOPlatformSerialNumber" = "C02XXXXXXXXX"
    }
"""


def _stdout(text: str):
    """A subprocess.run replacement that writes `text` to stdout."""
    return lambda *args, **kwargs: Mock(stdout=text)


def _detect() -> Resource:
    return _HostResourceDetector().detect()


class TestHostResourceDetector(unittest.TestCase):
    def _assert_host_name_and_arch_survive(self, resource: Resource) -> None:
        """A failed host.id lookup must not cost the other two attributes."""
        self.assertNotIn(HOST_ID, resource.attributes)
        self.assertIn(HOST_NAME, resource.attributes)
        self.assertIn(HOST_ARCH, resource.attributes)

    @patch("socket.gethostname", lambda: "foo")
    @patch("platform.machine", lambda: "AMD64")
    def test_host_resource_detector(self):
        resource = get_aggregated_resources(
            [_HostResourceDetector()],
            Resource({}),
        )
        self.assertEqual(resource.attributes[HOST_NAME], "foo")
        self.assertEqual(resource.attributes[HOST_ARCH], "AMD64")

    @patch.dict(environ, {OTEL_EXPERIMENTAL_RESOURCE_DETECTORS: "host"}, clear=True)
    @patch("opentelemetry.sdk.resources._get_host_id", lambda: "host-id")
    def test_resource_detector_entry_points_host(self):
        resource = Resource({}).create()
        self.assertIn(HOST_NAME, resource.attributes)
        self.assertIn(HOST_ARCH, resource.attributes)
        self.assertEqual(resource.attributes[HOST_ID], "host-id")

    @patch.dict(
        environ,
        {OTEL_EXPERIMENTAL_RESOURCE_DETECTORS: "doesnotexist,host"},
        clear=True,
    )
    def test_resource_detector_entry_points_tolerate_missing_detector(self):
        resource = Resource({}).create()
        self.assertEqual(resource.attributes["telemetry.sdk.language"], "python")
        self.assertIn(HOST_NAME, resource.attributes)

    @patch("platform.system", lambda: "Linux")
    @patch("builtins.open", new_callable=mock_open, read_data="  primary-machine-id\n")
    def test_host_id_linux_prefers_primary_machine_id(self, open_mock):
        self.assertEqual(_detect().attributes[HOST_ID], "primary-machine-id")
        open_mock.assert_called_once_with("/etc/machine-id", encoding="utf8")

    @patch("platform.system", lambda: "Linux")
    @patch("builtins.open")
    def test_host_id_linux_falls_back_to_dbus_machine_id(self, open_mock):
        open_mock.side_effect = [mock_open(read_data=" \n")(), mock_open(read_data="dbus-machine-id\n")()]
        self.assertEqual(_detect().attributes[HOST_ID], "dbus-machine-id")
        self.assertEqual(
            open_mock.call_args_list,
            [call("/etc/machine-id", encoding="utf8"), call("/var/lib/dbus/machine-id", encoding="utf8")],
        )

    @patch("platform.system", lambda: "Linux")
    @patch("builtins.open")
    def test_host_id_linux_no_machine_id(self, open_mock):
        open_mock.side_effect = [PermissionError("access denied"), mock_open(read_data="")()]
        with self.assertNoLogs(level=WARNING):
            self._assert_host_name_and_arch_survive(_detect())

    @patch("platform.system", lambda: "Darwin")
    @patch("opentelemetry.sdk.resources.subprocess.run", return_value=Mock(stdout=_IOREG_OUTPUT))
    def test_host_id_macos_parses_ioreg_platform_uuid(self, run_mock):
        self.assertEqual(
            _detect().attributes[HOST_ID],
            "AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE",
        )
        run_mock.assert_called_once_with(
            ("/usr/sbin/ioreg", "-rd1", "-c", "IOPlatformExpertDevice"),
            capture_output=True,
            text=True,
            timeout=2,
            check=True,
        )

    @patch("platform.system", lambda: "Darwin")
    @patch("opentelemetry.sdk.resources.subprocess.run", _stdout("no uuid here"))
    def test_host_id_macos_no_platform_uuid(self):
        self._assert_host_name_and_arch_survive(_detect())

    @patch("platform.system", lambda: "Windows")
    def test_host_id_windows_reads_machine_guid_from_registry(self):
        mock_winreg = MagicMock()
        mock_winreg.KEY_READ = 0x20019
        mock_winreg.KEY_WOW64_64KEY = 0x0100
        mock_winreg.QueryValueEx.return_value = ("registry-machine-guid", 1)
        with patch("opentelemetry.sdk.resources.winreg", mock_winreg):
            self.assertEqual(_detect().attributes[HOST_ID], "registry-machine-guid")
        self.assertEqual(mock_winreg.OpenKey.call_args.args[1], r"SOFTWARE\Microsoft\Cryptography")
        # The 64 bit view must be requested explicitly, or a 32 bit interpreter
        # reads the WOW6432Node copy of the key.
        self.assertEqual(mock_winreg.OpenKey.call_args.kwargs["access"], 0x20119)
        self.assertEqual(mock_winreg.QueryValueEx.call_args.args[1], "MachineGuid")

    @patch("platform.system", lambda: "Windows")
    def test_host_id_windows_registry_read_fails(self):
        mock_winreg = MagicMock()
        mock_winreg.OpenKey.side_effect = OSError("no such key")
        with patch("opentelemetry.sdk.resources.winreg", mock_winreg), self.assertLogs(level=WARNING):
            self._assert_host_name_and_arch_survive(_detect())

    @patch("platform.system", lambda: "Windows")
    @patch("opentelemetry.sdk.resources.winreg", None)
    def test_host_id_windows_without_winreg(self):
        with self.assertNoLogs(level=WARNING):
            self._assert_host_name_and_arch_survive(_detect())

    @patch("platform.system", lambda: "FreeBSD")
    @patch("opentelemetry.sdk.resources._read_machine_id_file", return_value="bsd-host-id")
    def test_host_id_bsd_reads_etc_hostid(self, mock_read):
        self.assertEqual(_detect().attributes[HOST_ID], "bsd-host-id")
        self.assertEqual(mock_read.call_args.args[0], "/etc/hostid")

    @patch("platform.system", lambda: "NetBSD")
    @patch("opentelemetry.sdk.resources._read_machine_id_file", lambda _: None)
    @patch("opentelemetry.sdk.resources.subprocess.run", return_value=Mock(stdout="bsd-kenv-uuid\n"))
    def test_host_id_bsd_falls_back_to_kenv(self, run_mock):
        self.assertEqual(_detect().attributes[HOST_ID], "bsd-kenv-uuid")
        run_mock.assert_called_once_with(
            ("/bin/kenv", "-q", "smbios.system.uuid"),
            capture_output=True,
            text=True,
            timeout=2,
            check=True,
        )

    @patch("platform.system", lambda: "FreeBSD")
    @patch("opentelemetry.sdk.resources._read_machine_id_file", lambda _: None)
    @patch(
        "opentelemetry.sdk.resources.subprocess.run",
        Mock(side_effect=subprocess.CalledProcessError(1, _BSD_KENV_COMMAND)),
    )
    def test_host_id_bsd_no_host_id(self):
        # `kenv -q` exits non-zero when the host has no SMBIOS UUID. That is an
        # ordinary outcome, so it must not warn on every detection.
        with self.assertNoLogs(level=WARNING):
            self._assert_host_name_and_arch_survive(_detect())

    @patch("platform.system", lambda: "FreeBSD")
    @patch("opentelemetry.sdk.resources._read_machine_id_file", lambda _: None)
    @patch("opentelemetry.sdk.resources.subprocess.run", Mock(side_effect=FileNotFoundError))
    def test_host_id_bsd_without_kenv(self):
        with self.assertNoLogs(level=WARNING):
            self._assert_host_name_and_arch_survive(_detect())

    @patch("platform.system", lambda: "Java")
    def test_host_id_unsupported_os(self):
        with self.assertNoLogs(level=WARNING):
            self._assert_host_name_and_arch_survive(_detect())

    @patch("platform.system", lambda: "Darwin")
    @patch(
        "opentelemetry.sdk.resources.subprocess.run",
        Mock(side_effect=subprocess.TimeoutExpired(cmd="ioreg", timeout=2)),
    )
    def test_host_id_command_timeout(self):
        with self.assertLogs(level=WARNING):
            self._assert_host_name_and_arch_survive(_detect())

    @patch("opentelemetry.sdk.resources._get_host_id", Mock(side_effect=ValueError("boom")))
    def test_host_id_error_swallowed_by_default(self):
        # detect() is called directly here, without the handling in
        # get_aggregated_resources, to prove the detector guards itself.
        with self.assertLogs(level=WARNING):
            self._assert_host_name_and_arch_survive(_detect())

    @patch("opentelemetry.sdk.resources._get_host_id", Mock(side_effect=ValueError("boom")))
    def test_host_id_raise_on_error(self):
        with self.assertRaises(ValueError), self.assertLogs(level=WARNING):
            _HostResourceDetector(raise_on_error=True).detect()


class TestHostResourceDetectorIntegration(unittest.TestCase):
    @unittest.skipUnless(platform.system() == "Linux", "requires Linux machine-id files")
    def test_host_id_matches_machine_id_file(self):
        # Check the source independently so a detector regression cannot turn
        # this test into a skip. Empty or unreadable files are valid on containers.
        for path in _LINUX_MACHINE_ID_PATHS:
            try:
                with open(path, encoding="utf8") as machine_id_file:
                    expected_id = machine_id_file.read().strip()
            except OSError:
                continue
            if expected_id:
                self.assertEqual(_detect().attributes[HOST_ID], expected_id)
                return
        self.skipTest("no readable, nonempty machine-id file on this host")

    @unittest.skipUnless(winreg is not None, "requires the Windows registry")
    def test_host_id_matches_windows_machine_guid(self):
        if winreg is None:
            self.skipTest("requires the Windows registry")
        # Read the native source independently of the detector's helpers.
        try:
            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"SOFTWARE\Microsoft\Cryptography",
                access=winreg.KEY_READ | winreg.KEY_WOW64_64KEY,
            ) as key:
                expected_id, _ = winreg.QueryValueEx(key, "MachineGuid")
        except OSError as exception:
            self.skipTest(f"MachineGuid is unavailable: {exception}")
        if not expected_id:
            self.skipTest("MachineGuid is empty")
        self.assertEqual(_detect().attributes[HOST_ID], expected_id)


# pylint: disable=protected-access
class TestServiceInstanceIdResourceDetector(unittest.TestCase):
    def setUp(self) -> None:
        self._orig_instance_id = _resources_module._service_instance_id
        self._orig_instance_pid = _resources_module._service_instance_id_pid

    def tearDown(self) -> None:
        _resources_module._service_instance_id = self._orig_instance_id
        _resources_module._service_instance_id_pid = self._orig_instance_pid

    def test_is_process_dependent(self):
        self.assertTrue(ServiceInstanceIdResourceDetector().is_process_dependent())

    @patch.dict(environ, {}, clear=True)
    def test_resource_attributes_override_service_instance_id(self):
        resource = Resource.create({SERVICE_INSTANCE_ID: "resource-instance-id"})

        self.assertEqual(resource.attributes[SERVICE_INSTANCE_ID], "resource-instance-id")

    @patch.dict(
        environ,
        {OTEL_RESOURCE_ATTRIBUTES: "service.instance.id=environment-instance-id"},
        clear=True,
    )
    def test_environment_resource_attributes_override_service_instance_id(self):
        resource = Resource.create()

        self.assertEqual(resource.attributes[SERVICE_INSTANCE_ID], "environment-instance-id")

    def test_service_instance_detector_ordering(self):
        test_cases = (
            ("", False, True),
            ("mock", True, False),
            ("mock,service_instance", True, True),
        )

        def entry_points_side_effect(entry_point, *args, **kwargs):
            if kwargs.get("name") == "mock":
                return [entry_point]
            return real_entry_points(*args, **kwargs)

        for detector_names, includes_custom_detector, expects_generated_id in test_cases:
            with self.subTest(detector_names=detector_names):
                custom_detector = Mock(spec=ResourceDetector)
                custom_detector.detect.return_value = Resource(
                    {
                        SERVICE_INSTANCE_ID: "configured-instance-id",
                        "custom.detector": "value",
                    }
                )
                entry_point = Mock(**{"load.return_value": Mock(return_value=custom_detector)})

                with patch.dict(
                    environ,
                    {OTEL_EXPERIMENTAL_RESOURCE_DETECTORS: detector_names},
                    clear=True,
                ):
                    if includes_custom_detector:
                        with patch(
                            "opentelemetry.util._importlib_metadata.entry_points",
                            side_effect=partial(entry_points_side_effect, entry_point),
                        ):
                            resource = Resource.create()
                        custom_detector.detect.assert_called_once()
                        self.assertEqual(resource.attributes["custom.detector"], "value")
                    else:
                        resource = Resource.create()

                if expects_generated_id:
                    self.assertEqual(
                        uuid.UUID(resource.attributes[SERVICE_INSTANCE_ID]).version,
                        4,
                    )
                else:
                    self.assertEqual(
                        resource.attributes[SERVICE_INSTANCE_ID],
                        "configured-instance-id",
                    )

    def test_detect_value_is_valid_uuid4(self):
        _resources_module._service_instance_id = None
        _resources_module._service_instance_id_pid = None
        detector = ServiceInstanceIdResourceDetector()
        value = detector.detect().attributes[SERVICE_INSTANCE_ID]
        parsed = uuid.UUID(value)
        self.assertEqual(parsed.version, 4)

    def test_detect_stable_within_instance(self):
        _resources_module._service_instance_id = None
        _resources_module._service_instance_id_pid = None
        detector = ServiceInstanceIdResourceDetector()
        id1 = detector.detect().attributes[SERVICE_INSTANCE_ID]
        id2 = detector.detect().attributes[SERVICE_INSTANCE_ID]
        self.assertEqual(id1, id2)

    def test_detect_shared_across_instances(self):
        _resources_module._service_instance_id = None
        _resources_module._service_instance_id_pid = None
        id1 = ServiceInstanceIdResourceDetector().detect().attributes[SERVICE_INSTANCE_ID]
        id2 = ServiceInstanceIdResourceDetector().detect().attributes[SERVICE_INSTANCE_ID]
        self.assertEqual(id1, id2)

    def test_detect_pid_change_generates_new_id(self):
        _resources_module._service_instance_id = "old-id"
        _resources_module._service_instance_id_pid = os.getpid() - 1
        new_id = ServiceInstanceIdResourceDetector().detect().attributes[SERVICE_INSTANCE_ID]
        self.assertNotEqual(new_id, "old-id")
        self.assertEqual(_resources_module._service_instance_id_pid, os.getpid())
        uuid.UUID(new_id)

    def test_detect_pid_unchanged_returns_same_id(self):
        known_id = "known-stable-id"
        _resources_module._service_instance_id = known_id
        _resources_module._service_instance_id_pid = os.getpid()
        result = ServiceInstanceIdResourceDetector().detect().attributes[SERVICE_INSTANCE_ID]
        self.assertEqual(result, known_id)

    @unittest.skipUnless(hasattr(os, "fork"), "requires os.fork")
    def test_detect_fork_generates_new_id(self):
        script = """\
import os
import sys

from opentelemetry.sdk.resources import ServiceInstanceIdResourceDetector, SERVICE_INSTANCE_ID

parent_id = ServiceInstanceIdResourceDetector().detect().attributes[SERVICE_INSTANCE_ID]

pid = os.fork()
if not pid:
    child_id = ServiceInstanceIdResourceDetector().detect().attributes[SERVICE_INSTANCE_ID]
    print(f"child:{child_id}", flush=True)
    os._exit(0)
else:
    os.waitpid(pid, 0)
    print(f"parent:{parent_id}", flush=True)
"""
        result = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            check=True,
        )
        ids = dict(line.split(":", 1) for line in result.stdout.strip().splitlines())
        parent_id, child_id = ids["parent"], ids["child"]
        self.assertNotEqual(parent_id, child_id)
        self.assertEqual(uuid.UUID(parent_id).version, 4)
        self.assertEqual(uuid.UUID(child_id).version, 4)

    @patch.dict(
        environ,
        {OTEL_EXPERIMENTAL_RESOURCE_DETECTORS: "service_instance"},
        clear=True,
    )
    def test_resource_detector_entry_points_service_instance(self):
        resource = Resource.create()
        self.assertIn(SERVICE_INSTANCE_ID, resource.attributes)
        uuid.UUID(resource.attributes[SERVICE_INSTANCE_ID])


class TestResourceSchemaURL(unittest.TestCase):
    """Test class for schema URL functionality in Resource.create()."""

    def test_user_schema_url_preserved(self):
        """Test that a user-supplied schema URL takes precedence over detector schema URLs."""
        attributes = {"service": "ui"}
        schema_url = "https://opentelemetry.io/schemas/1.3.0"

        resource = Resource.create(attributes, schema_url)
        # User's explicit schema_url should override detector schema URLs
        self.assertEqual(resource.schema_url, schema_url)

    def test_no_user_schema_url(self):
        """Test that schema URL comes from detectors when user provides none."""
        attributes = {"service": "ui"}

        resource = Resource.create(attributes)
        # When user provides no schema_url, detectors with schema URLs set it
        self.assertEqual(resource.schema_url, "https://opentelemetry.io/schemas/1.44.0")

    def test_sdk_detectors_with_schema_url(self):
        """Test that SDK detectors set schema URLs per specification."""
        process_detector = ProcessResourceDetector()
        process_resource = process_detector.detect()
        self.assertEqual(
            process_resource.schema_url, "https://opentelemetry.io/schemas/1.44.0"
        )

        os_detector = OsResourceDetector()
        os_resource = os_detector.detect()
        self.assertEqual(
            os_resource.schema_url, "https://opentelemetry.io/schemas/1.44.0"
        )

        host_detector = _HostResourceDetector()
        host_resource = host_detector.detect()
        self.assertEqual(
            host_resource.schema_url, "https://opentelemetry.io/schemas/1.44.0"
        )

        service_instance_detector = ServiceInstanceIdResourceDetector()
        service_instance_resource = service_instance_detector.detect()
        self.assertEqual(
            service_instance_resource.schema_url, "https://opentelemetry.io/schemas/1.44.0"
        )

        # OTELResourceDetector reads arbitrary environment attributes and should NOT set a schema URL
        otel_detector = OTELResourceDetector()
        otel_resource = otel_detector.detect()
        self.assertEqual(otel_resource.schema_url, "")

    def test_custom_detector_with_schema_url(self):
        """Test that custom detectors can set their own schema URLs."""
        custom_schema_url = "https://opentelemetry.io/schemas/1.25.0"

        class CustomDetector(ResourceDetector):
            def detect(self) -> Resource:
                return Resource({"custom": "attribute"}, custom_schema_url)

        custom_detector = CustomDetector()
        custom_resource = custom_detector.detect()
        self.assertEqual(custom_resource.schema_url, custom_schema_url)

    def test_user_schema_url_with_detectors(self):
        """Test that user schema URL takes precedence over detector schema URLs."""
        attributes = {"service": "ui"}
        schema_url = "https://opentelemetry.io/schemas/1.3.0"

        # User's explicit schema_url should override detector schema URLs
        resource = Resource.create(attributes, schema_url)
        self.assertEqual(resource.schema_url, schema_url)
        # Attributes from detectors should still be present
        self.assertIn("telemetry.sdk.language", resource.attributes)
        self.assertIn("service.instance.id", resource.attributes)

        # When user provides the same schema URL as detectors, it should also work
        resource = Resource.create(attributes, "https://opentelemetry.io/schemas/1.44.0")
        self.assertEqual(resource.schema_url, "https://opentelemetry.io/schemas/1.44.0")
        self.assertIn("telemetry.sdk.language", resource.attributes)
        self.assertIn("service.instance.id", resource.attributes)

    def test_resource_merge_schema_url_semantics(self):
        """Test Resource.merge() schema URL semantics per specification."""
        schema_url_v1 = "https://opentelemetry.io/schemas/1.3.0"
        schema_url_v2 = "https://opentelemetry.io/schemas/1.4.0"

        # Empty + non-empty = non-empty
        resource_without_schema = Resource({"key": "value"}, "")
        resource_with_schema = Resource({"other": "data"}, schema_url_v1)
        merged = resource_without_schema.merge(resource_with_schema)
        self.assertEqual(merged.schema_url, schema_url_v1)

        # Non-empty + empty = non-empty
        merged = resource_with_schema.merge(resource_without_schema)
        self.assertEqual(merged.schema_url, schema_url_v1)

        # Same schema URL = same schema URL
        resource_with_schema_2 = Resource({"another": "item"}, schema_url_v1)
        merged = resource_with_schema.merge(resource_with_schema_2)
        self.assertEqual(merged.schema_url, schema_url_v1)

        # Different non-empty schema URLs = warning, clears schema_url, merges attributes
        resource_with_different_schema = Resource({"conflict": "data"}, schema_url_v2)
        with self.assertLogs(level=WARNING) as log_entry:
            merged = resource_with_schema.merge(resource_with_different_schema)
            self.assertEqual(merged.schema_url, "")
            self.assertIn(schema_url_v1, log_entry.output[0])
            self.assertIn(schema_url_v2, log_entry.output[0])
            # Attributes are still merged
            self.assertEqual(merged.attributes["other"], "data")
            self.assertEqual(merged.attributes["conflict"], "data")
