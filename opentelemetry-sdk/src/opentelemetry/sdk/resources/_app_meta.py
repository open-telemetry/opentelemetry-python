# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

"""Read the running application's name and version from its project metadata.

Project files are parsed, never executed, and reads are capped at
``_MAX_FILE_BYTES``.
"""

from __future__ import annotations

import configparser
import logging
import os
import re
import site
import sys
import sysconfig
import unicodedata
from collections.abc import Callable
from types import ModuleType
from typing import Any, cast

tomllib: ModuleType | None
if sys.version_info >= (3, 11):
    import tomllib
else:
    tomllib = None

logger = logging.getLogger(__name__)

_MAX_FILE_BYTES = 2 * 1024 * 1024

# A valid distribution name, per the core metadata "Name" field.
_PROJECT_NAME = re.compile(r"^([A-Z0-9]|[A-Z0-9][A-Z0-9._-]*[A-Z0-9])$", re.IGNORECASE | re.ASCII)

_Metadata = tuple[str, str]


def detect_app_metadata() -> _Metadata:
    """Return the application's ``(name, version)``, or empty strings."""
    start = _search_start()
    if not start:
        return "", ""
    return find_project_metadata(start)


def find_project_metadata(start: str) -> _Metadata:
    """Return the name and version from the nearest project file at or above ``start``.

    ``pyproject.toml`` is read before ``setup.cfg``. The search stops at the
    first directory holding either file, even if neither declares a project,
    so that an enclosing project is never mistaken for this one.
    """
    parsers: tuple[tuple[str, Callable[[str], _Metadata | None]], ...] = (
        ("pyproject.toml", _parse_pyproject),
        ("setup.cfg", _parse_setup_cfg),
    )
    directory = os.path.realpath(start)
    while True:
        found = False
        for filename, parse in parsers:
            path = os.path.join(directory, filename)
            if not os.path.isfile(path):
                continue
            found = True
            try:
                metadata = parse(_read(path))
            # tomllib raises RecursionError on deeply nested arrays or tables.
            except (OSError, UnicodeError, ValueError, RecursionError, configparser.Error) as error:
                logger.debug("Could not read project metadata from %s: %s", path, error)
                return "", ""
            if metadata is not None:
                return metadata
        parent = os.path.dirname(directory)
        if found or parent == directory:
            return "", ""
        directory = parent


def _search_start() -> str:
    """Return the script's directory, or the working directory.

    ``sys.argv[0]`` is the script path for ``python app.py`` and the module's
    file for ``python -m``, but ``-c`` for ``python -c``. Console scripts such
    as ``gunicorn`` and modules run with ``-m`` from an installed package, such
    as ``python -m uvicorn``, live in the interpreter's install directories,
    not the application's. Those cases use the working directory.
    """
    script = sys.argv[0] if sys.argv else ""
    if script and os.path.isfile(script):
        paths = {os.path.abspath(script), os.path.realpath(script)}
        if not any(_is_within(path, installed) for path in paths for installed in _install_directories()):
            return os.path.dirname(os.path.realpath(script))
    try:
        return os.getcwd()
    except OSError as error:
        logger.debug("Could not read the working directory: %s", error)
        return ""


def _is_within(path: str, directory: str) -> bool:
    # On Windows, normcase lowercases and turns "/" into "\", as commonpath's result does.
    path, directory = os.path.normcase(path), os.path.normcase(directory)
    try:
        return os.path.commonpath((path, directory)) == directory
    except ValueError:
        # Paths on different drives on Windows.
        return False


def _install_directories() -> set[str]:
    """Return the directories that hold the interpreter's scripts and packages."""
    paths: set[str] = set()
    for scheme in (sysconfig.get_default_scheme(), sysconfig.get_preferred_scheme("user")):
        for name in ("scripts", "purelib", "platlib", "stdlib", "platstdlib"):
            try:
                paths.add(sysconfig.get_path(name, scheme))
            except KeyError:
                continue
    # Distribution-patched layouts, such as Debian's dist-packages, are only listed by site.
    paths.update(getattr(site, "getsitepackages", list)())
    if site.ENABLE_USER_SITE and site.USER_SITE:
        paths.add(site.USER_SITE)
    directories: set[str] = set()
    for path in paths:
        directories.add(os.path.abspath(path))
        directories.add(os.path.realpath(path))
    return directories


def _read(path: str) -> str:
    with open(path, "rb") as project_file:
        data = project_file.read(_MAX_FILE_BYTES + 1)
    if len(data) > _MAX_FILE_BYTES:
        raise ValueError(f"file exceeds {_MAX_FILE_BYTES} bytes")
    return data.decode("utf-8")


def _parse_pyproject(text: str) -> _Metadata | None:
    if tomllib is None:
        logger.debug("Skipping pyproject.toml: reading it requires Python 3.11 or later")
        return None
    data: dict[str, Any] = tomllib.loads(text)
    project = _table(data.get("project"))
    if project is not None:
        dynamic = project.get("dynamic", [])
        dynamic_version = not isinstance(dynamic, list) or "version" in dynamic
        return _clean_name(project.get("name")), "" if dynamic_version else _clean_version(project.get("version"))
    tool = _table(data.get("tool"))
    poetry = _table(tool.get("poetry")) if tool is not None else None
    if poetry is not None:
        return _clean_name(poetry.get("name")), _clean_version(poetry.get("version"))
    return None


def _table(value: object) -> dict[str, object] | None:
    return cast("dict[str, object]", value) if isinstance(value, dict) else None


def _parse_setup_cfg(text: str) -> _Metadata | None:
    parser = configparser.ConfigParser(interpolation=None)
    parser.read_string(text)
    if not parser.has_section("metadata"):
        return None
    metadata = parser["metadata"]
    version = metadata.get("version", "")
    # attr: and file: are resolved by setuptools at build time.
    if version.strip().startswith(("attr:", "file:")):
        version = ""
    return _clean_name(metadata.get("name")), _clean_version(version)


def _clean_name(value: object) -> str:
    if not isinstance(value, str):
        return ""
    value = value.strip()
    return value if _PROJECT_NAME.match(value) else ""


def _clean_version(value: object) -> str:
    if not isinstance(value, str):
        return ""
    value = value.strip()
    if any(unicodedata.category(char) == "Cc" for char in value):
        return ""
    return value
