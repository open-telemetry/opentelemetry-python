# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

# pylint: disable=protected-access

import os
import sys
import tempfile
import unittest
from unittest.mock import patch

from opentelemetry.sdk.resources import (
    SERVICE_NAME,
    SERVICE_VERSION,
    Resource,
    ResourceDetector,
    _app_meta,
    _AppMetaResourceDetector,
    _build_resource_detectors,
)
from opentelemetry.sdk.resources._app_meta import find_project_metadata

_requires_tomllib = unittest.skipIf(sys.version_info < (3, 11), "requires tomllib")


class _ProjectTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(self._tmp.cleanup)
        self.root = os.path.realpath(self._tmp.name)

    def write(self, relative_path: str, content: str) -> str:
        path = os.path.join(self.root, relative_path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as file:
            file.write(content)
        return path


class TestFindProjectMetadata(_ProjectTestCase):
    @_requires_tomllib
    def test_pyproject_project_table(self):
        self.write("pyproject.toml", '[project]\nname = "billing-api"\nversion = "3.1.0"\n')
        self.assertEqual(find_project_metadata(self.root), ("billing-api", "3.1.0"))

    @_requires_tomllib
    def test_dynamic_version_is_not_reported(self):
        self.write("pyproject.toml", '[project]\nname = "billing-api"\ndynamic = ["version"]\n')
        self.assertEqual(find_project_metadata(self.root), ("billing-api", ""))

    @_requires_tomllib
    def test_poetry_table(self):
        self.write("pyproject.toml", '[tool.poetry]\nname = "orders"\nversion = "1.2.0"\n')
        self.assertEqual(find_project_metadata(self.root), ("orders", "1.2.0"))

    @_requires_tomllib
    def test_project_table_wins_over_poetry(self):
        self.write(
            "pyproject.toml",
            '[project]\nname = "pep621"\n\n[tool.poetry]\nname = "poetry"\n',
        )
        self.assertEqual(find_project_metadata(self.root), ("pep621", ""))

    def test_setup_cfg(self):
        self.write("setup.cfg", "[metadata]\nname = legacy-app\nversion = 0.9\n")
        self.assertEqual(find_project_metadata(self.root), ("legacy-app", "0.9"))

    def test_setup_cfg_build_time_version_is_not_reported(self):
        for version in ("attr: app.__version__", "file: VERSION"):
            with self.subTest(version=version):
                self.write("setup.cfg", f"[metadata]\nname = legacy-app\nversion = {version}\n")
                self.assertEqual(find_project_metadata(self.root), ("legacy-app", ""))

    def test_pyproject_without_project_falls_back_to_setup_cfg(self):
        self.write("pyproject.toml", "[tool.black]\nline-length = 100\n")
        self.write("setup.cfg", "[metadata]\nname = legacy-app\n")
        self.assertEqual(find_project_metadata(self.root), ("legacy-app", ""))

    @_requires_tomllib
    def test_searches_parent_directories(self):
        self.write("pyproject.toml", '[project]\nname = "billing-api"\n')
        nested = os.path.join(self.root, "src", "billing")
        os.makedirs(nested)
        self.assertEqual(find_project_metadata(nested), ("billing-api", ""))

    @_requires_tomllib
    def test_stops_at_nearest_project_file(self):
        self.write("pyproject.toml", '[project]\nname = "monorepo"\n')
        self.write("services/worker/pyproject.toml", "[tool.ruff]\n")
        worker = os.path.join(self.root, "services", "worker")
        self.assertEqual(find_project_metadata(worker), ("", ""))

    @_requires_tomllib
    def test_invalid_name_is_not_reported(self):
        for name in ("-leading", "trailing.", "has space", "naïve", ""):
            with self.subTest(name=name):
                self.write("pyproject.toml", f'[project]\nname = "{name}"\nversion = "1.0"\n')
                self.assertEqual(find_project_metadata(self.root), ("", "1.0"))

    def test_unreadable_files_report_nothing(self):
        cases = {
            "malformed cfg": ("setup.cfg", "name = no-section\n"),
            "not utf-8": ("setup.cfg", None),
            "too large": ("setup.cfg", "[metadata]\nname = big\n" + "#" * _app_meta._MAX_FILE_BYTES),
        }
        for case, (filename, content) in cases.items():
            with self.subTest(case=case), tempfile.TemporaryDirectory() as root:
                path = os.path.join(root, filename)
                if content is None:
                    with open(path, "wb") as file:
                        file.write(b"[metadata]\nname = \xff\n")
                else:
                    with open(path, "w", encoding="utf-8") as file:
                        file.write(content)
                with self.assertLogs(_app_meta.logger, "DEBUG"):
                    self.assertEqual(find_project_metadata(root), ("", ""))

    @_requires_tomllib
    def test_unreadable_pyproject_reports_nothing(self):
        cases = {
            "malformed": "[project\nname = ",
            "deeply nested": "a = " + "[" * 100_000 + "]" * 100_000,
        }
        for case, content in cases.items():
            with self.subTest(case=case), tempfile.TemporaryDirectory() as root:
                with open(os.path.join(root, "pyproject.toml"), "w", encoding="utf-8") as file:
                    file.write(content)
                with self.assertLogs(_app_meta.logger, "DEBUG") as logs:
                    self.assertEqual(find_project_metadata(root), ("", ""))
                self.assertIn("Could not read project metadata", logs.output[0])

    def test_pyproject_skipped_without_tomllib(self):
        self.write("pyproject.toml", '[project]\nname = "billing-api"\n')
        self.write("setup.cfg", "[metadata]\nname = legacy-app\n")
        with patch.object(_app_meta, "tomllib", None):
            self.assertEqual(find_project_metadata(self.root), ("legacy-app", ""))


class TestSearchStart(_ProjectTestCase):
    def test_script_directory(self):
        # Also covers python -m app, which sets argv[0] to the module's file once it runs.
        script = self.write("svc/server.py", "")
        with patch.object(sys, "argv", [script]):
            self.assertEqual(_app_meta._search_start(), os.path.dirname(script))

    def test_working_directory_when_not_a_script(self):
        for argv0 in ("-m", "-c", ""):
            with (
                self.subTest(argv0=argv0),
                patch.object(sys, "argv", [argv0]),
                patch("os.getcwd", return_value=self.root),
            ):
                self.assertEqual(_app_meta._search_start(), self.root)

    def test_working_directory_for_installed_launchers(self):
        cases = {
            "console script": ("venv/bin", "venv/bin/gunicorn"),
            "installed module run with -m": (
                "venv/lib/site-packages",
                "venv/lib/site-packages/uvicorn/__main__.py",
            ),
        }
        for case, (installed, launcher) in cases.items():
            launcher_path = self.write(launcher, "")
            with (
                self.subTest(case=case),
                patch.object(sys, "argv", [launcher_path]),
                patch.object(
                    _app_meta,
                    "_install_directories",
                    return_value={os.path.join(self.root, installed)},
                ),
                patch("os.getcwd", return_value=self.root),
            ):
                self.assertEqual(_app_meta._search_start(), self.root)

    @unittest.skipUnless(sys.platform == "win32", "Windows paths are case-insensitive")
    def test_install_directory_case_is_ignored_on_windows(self):
        launcher_path = self.write("venv/Scripts/gunicorn.exe", "")
        with (
            patch.object(sys, "argv", [launcher_path.lower()]),
            patch.object(
                _app_meta,
                "_install_directories",
                return_value={os.path.join(self.root, "venv", "Scripts").upper()},
            ),
            patch("os.getcwd", return_value=self.root),
        ):
            self.assertEqual(_app_meta._search_start(), self.root)

    def test_real_install_directories(self):
        # Without mocks: a module of the running interpreter's stdlib.
        with (
            patch.object(sys, "argv", [os.__file__]),
            patch("os.getcwd", return_value=self.root),
        ):
            self.assertEqual(_app_meta._search_start(), self.root)


class TestAppMetaResourceDetector(_ProjectTestCase):
    def setUp(self):
        super().setUp()
        self.write("setup.cfg", "[metadata]\nname = billing-api\nversion = 3.1.0\n")
        script = self.write("app.py", "")
        argv = patch.object(sys, "argv", [script])
        argv.start()
        self.addCleanup(argv.stop)

    def test_empty_configured_name_does_not_count(self):
        for env in (
            {"OTEL_SERVICE_NAME": ""},
            {"OTEL_RESOURCE_ATTRIBUTES": "service.name="},
            {"OTEL_RESOURCE_ATTRIBUTES": "service.version=9.9.9"},
        ):
            env["OTEL_EXPERIMENTAL_RESOURCE_DETECTORS"] = "app_meta"
            with self.subTest(env=env), patch.dict(os.environ, env, clear=True):
                self.assertEqual(Resource.create().attributes[SERVICE_NAME], "billing-api")

    def test_another_detectors_name_wins_in_either_order(self):
        class _NamingDetector(ResourceDetector):
            def detect(self) -> Resource:
                return Resource({SERVICE_NAME: "azure-site"})

        other, app_meta = _NamingDetector(), _AppMetaResourceDetector()
        for detectors in ([other, app_meta], [app_meta, other]):
            with (
                self.subTest(detectors=[type(d).__name__ for d in detectors]),
                patch.dict(os.environ, {}, clear=True),
                patch("opentelemetry.sdk.resources._build_resource_detectors", return_value=detectors),
            ):
                resource = Resource.create()
            self.assertEqual(resource.attributes[SERVICE_NAME], "azure-site")
            self.assertNotIn(SERVICE_VERSION, resource.attributes)

    def test_detects_name_and_version(self):
        with patch.dict(os.environ, {"OTEL_EXPERIMENTAL_RESOURCE_DETECTORS": "app_meta"}, clear=True):
            resource = Resource.create()
        self.assertEqual(resource.attributes[SERVICE_NAME], "billing-api")
        self.assertEqual(resource.attributes[SERVICE_VERSION], "3.1.0")

    def test_configured_name_wins_and_version_is_not_paired(self):
        for configured in (
            {"OTEL_SERVICE_NAME": "checkout"},
            {"OTEL_RESOURCE_ATTRIBUTES": "team=a,service.name=checkout"},
            {"OTEL_RESOURCE_ATTRIBUTES": "service%2Ename=checkout"},
        ):
            env = {"OTEL_EXPERIMENTAL_RESOURCE_DETECTORS": "app_meta", **configured}
            with self.subTest(env=configured), patch.dict(os.environ, env, clear=True):
                resource = Resource.create()
            self.assertEqual(resource.attributes[SERVICE_NAME], "checkout")
            self.assertNotIn(SERVICE_VERSION, resource.attributes)

    def test_name_set_in_code_wins_and_version_is_not_paired(self):
        with patch.dict(os.environ, {"OTEL_EXPERIMENTAL_RESOURCE_DETECTORS": "app_meta"}, clear=True):
            resource = Resource.create({SERVICE_NAME: "checkout"})
        self.assertEqual(resource.attributes[SERVICE_NAME], "checkout")
        self.assertNotIn(SERVICE_VERSION, resource.attributes)

    def test_without_project_metadata_default_applies(self):
        os.remove(os.path.join(self.root, "setup.cfg"))
        with patch.dict(os.environ, {"OTEL_EXPERIMENTAL_RESOURCE_DETECTORS": "app_meta"}, clear=True):
            resource = Resource.create()
        self.assertTrue(resource.attributes[SERVICE_NAME].startswith("unknown_service"))

    def test_not_enabled_by_wildcard(self):
        for detectors, enabled in (("*", False), ("*,app_meta", True), ("app_meta,*", True)):
            with (
                self.subTest(detectors=detectors),
                patch.dict(os.environ, {"OTEL_EXPERIMENTAL_RESOURCE_DETECTORS": detectors}, clear=True),
            ):
                built = _build_resource_detectors()
                self.assertEqual(any(isinstance(d, _AppMetaResourceDetector) for d in built), enabled)
