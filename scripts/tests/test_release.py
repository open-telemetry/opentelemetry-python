# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

import runpy
import subprocess
import sys
from pathlib import Path
from textwrap import dedent
from unittest.mock import Mock, call

import pytest
import tomlkit

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def release(monkeypatch, capsys):
    def run(*args):
        monkeypatch.setattr(sys, "argv", ["release.py", *args])
        runpy.run_path(str(ROOT / "scripts/release.py"), run_name="__main__")
        return capsys.readouterr().out.strip()

    return run


def public_distributions(root):
    # Keep this independent of both workspace membership and release groups.
    for directory in ("", "exporter", "propagator", "shim", "tests", "codegen"):
        for path in (root / directory).glob("opentelemetry-*/pyproject.toml"):
            metadata = tomlkit.parse(path.read_text(encoding="utf-8"))
            if metadata.get("tool", {}).get("uv", {}).get("package") is False:
                continue
            if "Private :: Do Not Upload" not in metadata["project"].get("classifiers", []):
                yield path.parent


def test_build_all_public_packages(release, monkeypatch):
    monkeypatch.chdir(ROOT)
    build = Mock()
    monkeypatch.setattr(subprocess, "run", build)
    release("build", "dist")

    built = [invocation.args[0][-1] for invocation in build.call_args_list]
    assert sorted(built) == sorted(public_distributions(ROOT))


def write_package(directory, name, version):
    directory.mkdir(parents=True)
    (directory / "pyproject.toml").write_text(
        dedent(
            f"""
            [project]
            name = "{name}"
            dependencies = [
              "proto == 1.44.0.dev",
              "other-proto == 1.44.0.dev",
              "proto >= 1.3",
            ]

            [project.optional-dependencies]
            http = [
              "proto-json[http] ~= 0.65b0.dev; python_version >= '3.10'",
            ]

            [tool.hatch.version]
            path = "version.py"
            """
        ),
        encoding="utf-8",
    )
    (directory / "version.py").write_text(f'__version__ = "{version}"\n', encoding="utf-8")


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "pyproject.toml").write_text(
        dedent(
            """
            [tool.uv.workspace]
            members = ["packages/*"]
            exclude = ["packages/json"]

            [tool.opentelemetry.release]
            stable = ["proto"]
            prerelease = ["proto-json"]
            """
        ),
        encoding="utf-8",
    )
    write_package(tmp_path / "packages/base", "proto", "1.44.0.dev")
    write_package(tmp_path / "packages/json", "proto-json", "0.65b0.dev")
    return tmp_path


def test_coverage_finds_unregistered_package_but_ignores_nested_workspace(tmp_path):
    unlisted = tmp_path / "opentelemetry-unlisted"
    write_package(unlisted, "opentelemetry-unlisted", "1.44.0.dev")
    contrib = tmp_path / "opentelemetry-python-contrib"
    write_package(contrib / "opentelemetry-distro", "opentelemetry-distro", "0.65b0.dev")
    (contrib / "pyproject.toml").write_text(
        '[project]\nname = "opentelemetry-python-contrib"\n[tool.uv]\npackage = false\n', encoding="utf-8"
    )
    assert list(public_distributions(tmp_path)) == [unlisted]


def test_build_ignores_nested_checkout_and_private_tools(workspace, release, monkeypatch):
    write_package(workspace / "opentelemetry-python-contrib/opentelemetry-distro", "opentelemetry-distro", "0.65b0.dev")
    private = workspace / "packages/tool"
    private.mkdir()
    (private / "pyproject.toml").write_text(
        '[project]\nname = "tool"\nclassifiers = ["Private :: Do Not Upload"]\n', encoding="utf-8"
    )
    build = Mock()
    monkeypatch.setattr(subprocess, "run", build)
    release("build", "dist")

    # The JSON package is excluded from the uv lock but still ships.
    assert build.call_args_list == [
        call(["uv", "build", "--no-build-isolation", "--out-dir", "dist", workspace / "packages" / name], check=True)
        for name in ("base", "json")
    ]


@pytest.mark.parametrize(
    ("dependency", "current", "stale"),
    [("proto", "1.44.0.dev", "1.43.0.dev"), ("proto-json", "0.65b0.dev", "0.64b0.dev")],
)
def test_reject_stale_internal_dependency_before_writing(workspace, release, dependency, current, stale):
    path = workspace / "packages/json/pyproject.toml"
    path.write_text(path.read_text().replace(current, stale))
    before = {file: file.read_bytes() for file in workspace.rglob("*") if file.is_file()}

    with pytest.raises(SystemExit) as error:
        release("update", "1.44.0", "0.65b0")

    assert all(value in str(error.value) for value in ("proto-json", dependency, stale, current))
    assert {file: file.read_bytes() for file in before} == before


def test_release_and_patch_versions(workspace, release):
    assert release("version", "stable") == "1.44.0.dev"
    assert release("version", "prerelease") == "0.65b0.dev"
    for stable, prerelease in [("1.44.0", "0.65b0"), ("1.44.1", "0.65b1")]:
        release("update", stable, prerelease)
        assert release("version", "stable") == stable
        assert release("version", "prerelease") == prerelease
        for path in workspace.glob("packages/*/pyproject.toml"):
            text = path.read_text(encoding="utf-8")
            assert f'"proto == {stable}"' in text
            assert f'''"proto-json[http] ~= {prerelease}; python_version >= '3.10'"''' in text
            assert '"other-proto == 1.44.0.dev"' in text
            assert '"proto >= 1.3"' in text


def test_update_normalized_requirements(workspace, release):
    path = workspace / "packages/base/pyproject.toml"
    text = (
        path.read_text()
        .replace('"proto ==', '"  proto ==')
        .replace("proto-json[http] ~= 0.65b0.dev", "Proto_JSON[http] >= 0.60b0, != 0.61b0, == 0.65b0.dev")
    )
    path.write_text(text + '# "proto == 1.44.0.dev"\n')

    for stable, prerelease in [("1.44.0", "0.65b0"), ("1.44.1", "0.65b1")]:
        release("update", stable, prerelease)
        updated = path.read_text()
        assert f'"  proto == {stable}"' in updated
        assert f"Proto_JSON[http] >= 0.60b0, != 0.61b0, == {prerelease}; python_version >= '3.10'" in updated
        assert '# "proto == 1.44.0.dev"' in updated


@pytest.mark.parametrize("name", ["proto", "unknown"])
def test_reject_duplicate_or_unknown_package(workspace, release, name):
    config = workspace / "pyproject.toml"
    config.write_text(config.read_text().replace('["proto"]', f'["proto", "{name}"]'))
    with pytest.raises(SystemExit, match=f"extra or duplicate .*{name}"):
        release("version", "stable")


def test_reject_unassigned_package(workspace, release):
    write_package(workspace / "packages/new", "new-package", "1.44.0.dev")
    with pytest.raises(SystemExit, match="missing .*new-package"):
        release("version", "stable")


def test_reject_inconsistent_group_versions(workspace, release):
    config = workspace / "pyproject.toml"
    config.write_text(config.read_text().replace('["proto"]', '["proto", "new-package"]'))
    write_package(workspace / "packages/new", "new-package", "1.43.0")
    with pytest.raises(SystemExit, match="Expected one stable version"):
        release("version", "stable")
