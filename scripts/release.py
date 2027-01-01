# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

"""Build and version the distributions listed in the root pyproject.toml."""

import argparse
import re
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import tomlkit
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name


def read_project(directory: Path) -> tomlkit.TOMLDocument:
    return tomlkit.parse((directory / "pyproject.toml").read_text(encoding="utf-8"))


def project_dirs(root: Path) -> list[Path]:
    # The OpenCensus exporter matches a member glob but is excluded from the
    # shared lock. It still participates in releases and API checks.
    patterns = read_project(root)["tool"]["uv"]["workspace"]["members"]
    return sorted({file.parent for pattern in patterns for file in root.glob(f"{pattern}/pyproject.toml")})


@dataclass(frozen=True)
class Package:
    directory: Path
    metadata: tomlkit.TOMLDocument
    version_file: Path
    version: str


def release_packages(root: Path) -> dict[str, Package]:
    packages = {}
    for directory in project_dirs(root):
        metadata = read_project(directory)
        project = metadata["project"]
        if "Private :: Do Not Upload" in project.get("classifiers", ()):
            continue
        name = canonicalize_name(project["name"])
        if name in packages:
            sys.exit(f"Duplicate project: {name}")
        path = directory / metadata["tool"]["hatch"]["version"]["path"]
        versions = re.findall(r'^__version__ = "([^"]+)"$', path.read_text(encoding="utf-8"), re.MULTILINE)
        if len(versions) != 1:
            sys.exit(f"Expected one __version__ in {path}")
        packages[name] = Package(directory, metadata, path, versions[0])
    return packages


def prepare_dependencies(packages: dict[str, Package], versions: dict[str, str]) -> None:
    """Validate internal pins and prepare any edits in memory before writing files."""
    for name, package in packages.items():
        project = package.metadata["project"]
        extras = project.get("optional-dependencies", {})
        for dependencies in (project.get("dependencies", ()), *extras.values()):
            for index, text in enumerate(dependencies):
                requirement = Requirement(text)
                target = canonicalize_name(requirement.name)
                if target not in packages:
                    continue
                previous = packages[target].version
                for spec in requirement.specifier:
                    if ".dev" in spec.version.lower() and spec.version != previous:
                        sys.exit(f"{name} requires {text}, expected {previous} for {target}")
                if target in versions and any(spec.version == previous for spec in requirement.specifier):
                    dependencies[index] = replace_version(text, requirement, previous, versions[target])


def replace_version(text: str, requirement: Requirement, previous: str, version: str) -> str:
    # Preserve the original name, extras, spacing and marker. Only edit specifiers.
    body, separator, marker = text.partition(";")
    pattern = rf"([<>=!~]+\s*){re.escape(previous)}(?=\s*[,)]|\s*$)"
    updated = re.sub(pattern, rf"\g<1>{version}", body) + separator + marker
    expected = {
        (spec.operator, version if spec.version == previous else spec.version) for spec in requirement.specifier
    }
    if {(spec.operator, spec.version) for spec in Requirement(updated).specifier} != expected:
        sys.exit(f"Could not update {text} to {version}")
    return updated


def update_versions(packages: dict[str, Package], versions: dict[str, str]) -> None:
    for name, package in packages.items():
        path = package.version_file
        text = path.read_text(encoding="utf-8")
        path.write_text(
            text.replace(f'__version__ = "{package.version}"', f'__version__ = "{versions[name]}"'), encoding="utf-8"
        )
        manifest = package.directory / "pyproject.toml"
        manifest.write_text(package.metadata.as_string(), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("version").add_argument("group", choices=("stable", "prerelease"))
    commands.add_parser("build").add_argument("out_dir")
    update = commands.add_parser("update")
    update.add_argument("stable")
    update.add_argument("prerelease")
    args = parser.parse_args()

    root = Path.cwd()
    packages = release_packages(root)
    groups = read_project(root)["tool"]["opentelemetry"]["release"]
    configured = Counter(groups["stable"] + groups["prerelease"])
    public = Counter(packages.keys())
    if configured != public:
        sys.exit(
            "Invalid release groups in pyproject.toml: "
            f"missing {sorted(public - configured)}, extra or duplicate {sorted(configured - public)}"
        )
    for group, names in groups.items():
        versions = {packages[name].version for name in names}
        if len(versions) != 1:
            sys.exit(f"Expected one {group} version, found {sorted(versions)}")

    targets = {}
    if args.command == "update":
        targets = {name: getattr(args, group) for group, names in groups.items() for name in names}
    prepare_dependencies(packages, targets)

    if args.command == "version":
        print(packages[groups[args.group][0]].version)
    elif args.command == "update":
        update_versions(packages, targets)
    else:
        for package in packages.values():
            subprocess.run(
                ["uv", "build", "--no-build-isolation", "--out-dir", args.out_dir, package.directory], check=True
            )


if __name__ == "__main__":
    main()
