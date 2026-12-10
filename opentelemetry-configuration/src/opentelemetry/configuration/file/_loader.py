# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

"""Configuration file loading and parsing."""

import importlib.resources
import json
import logging
import os
import re
from pathlib import Path
from typing import Any, Literal, TextIO, get_args

from opentelemetry.configuration._conversion import _dict_to_dataclass
from opentelemetry.configuration._exceptions import (
    ConfigurationError,
    MissingDependencyError,
)
from opentelemetry.configuration.file._env_substitution import (
    substitute_env_vars,
)
from opentelemetry.configuration.models import OpenTelemetryConfiguration

try:
    import yaml
except ImportError as exc:
    raise MissingDependencyError(
        package="pyyaml",
        feature="File configuration",
        install_name="opentelemetry-sdk",
        extras="file-configuration",
    ) from exc

try:
    import jsonschema
except ImportError as exc:
    raise MissingDependencyError(
        package="jsonschema",
        feature="File configuration",
        install_name="opentelemetry-sdk",
        extras="file-configuration",
    ) from exc

# Schema version vendored in schema.json. ``file_format`` values are accepted
# per the configuration spec's versioning rules: the major version must match,
# and a minor version newer than the one this SDK targets is accepted with a
# warning. See
# https://github.com/open-telemetry/opentelemetry-configuration/blob/main/VERSIONING.md
_SUPPORTED_SCHEMA_MAJOR = 1
_SUPPORTED_SCHEMA_MINOR = 2

ConfigFileFormat = Literal["yaml", "json"]

_FILE_FORMATS: tuple[str, ...] = get_args(ConfigFileFormat)

_SUFFIX_TO_FILE_FORMAT: dict[str, ConfigFileFormat] = {
    ".yaml": "yaml",
    ".yml": "yaml",
    ".json": "json",
}

_schema_cache: list[dict] = []


def _get_schema() -> dict:
    if not _schema_cache:
        schema_path = importlib.resources.files("opentelemetry.configuration") / "schema.json"
        _schema_cache.append(json.loads(schema_path.read_text(encoding="utf-8")))
    return _schema_cache[0]


_logger = logging.getLogger(__name__)

_YAML_STR_TAG = "tag:yaml.org,2002:str"

# A configuration value whose entire content is a single ``${VAR}`` /
# ``${VAR:-default}`` reference, optionally with the ``env:`` prefix. Only such
# standalone references (when unquoted) have their type re-interpreted after
# substitution; embedded or multiple references resolve to a string per the
# configuration spec. A leading ``$$`` escape does not match, so ``$${VAR}`` is
# treated as an embedded (string) value.
_STANDALONE_ENV_REF = re.compile(r"\A\$\{(?:env:)?[A-Za-z_][A-Za-z0-9_]*(?::-[^}]*)?\}\Z")


def _substitute_env_in_yaml_node(
    node: yaml.Node,
    loader: yaml.SafeLoader,
    visited: set[int] | None = None,
):
    """Apply env-var substitution to string configuration values in a node tree.

    Substitution runs after parsing on configuration values only, so comments
    and mapping keys are never candidates (per the configuration spec). For an
    unquoted standalone ``${VAR}`` reference the node's type tag is re-resolved
    from the substituted value so YAML type coercion still applies (e.g.
    ``${LIMIT}`` -> int); quoted or embedded references stay strings.

    Args:
        node: Root of the node tree to walk. Substitution happens in place.
        loader: The loader that composed ``node``; used to re-resolve tags.
        visited: Ids of nodes already processed in this traversal. Callers pass
            nothing; the walker creates and threads one set through the whole
            tree.
    """
    # Every anchor/alias pair shares one composed node, so the same node is
    # reached once per reference to it. Each node must be substituted exactly
    # once for two reasons:
    #
    #   1. Substituting twice re-reads the output of the first pass. An
    #      anchored ``$${TOKEN}`` becomes the escaped literal ``${TOKEN}`` on
    #      the first visit, which the second visit then resolves as a real
    #      variable -- silently defeating the ``$$`` escape.
    #   2. A cyclic alias (``a: &anchor {self: *anchor}``) makes the node tree
    #      a graph with a loop, so an unguarded walk recurses until it raises
    #      ``RecursionError``.
    #
    # Tracking ``id(node)`` is safe here because ``root_node`` keeps every node
    # in the tree alive for the whole traversal, so no id can be reused.
    if visited is None:
        visited = set()
    if id(node) in visited:
        return
    visited.add(id(node))
    # Worked example: a node value that makes all three checks below true.
    #
    # YAML (with environment LIMIT=100):
    #     attribute_limits:
    #       attribute_count_limit: ${LIMIT}
    #
    # The parser hands this function the value node of attribute_count_limit,
    # which has value="${LIMIT}", tag=str, style=None (plain/unquoted). Then:
    #
    #   1. isinstance(node, yaml.ScalarNode) -> True: it is a leaf value.
    #   2. node.tag == _YAML_STR_TAG -> True: "${LIMIT}" is not a number or
    #      bool, so the parser tagged it str. We substitute in place, giving
    #      node.value = "100".
    #   3. node.style is None and _STANDALONE_ENV_REF.match(raw) -> True:
    #      it was unquoted and the whole value is a single reference. We
    #      re-resolve the tag: resolve("100") -> int, and construct_document()
    #      later builds the integer 100 (not the string "100").
    #
    # Counter-cases that reach check 3 but stop there: "${LIMIT}" quoted fails
    # the style test; x${LIMIT} fails the regex. Both keep the str tag.
    if isinstance(node, yaml.ScalarNode):
        # A ``ScalarNode`` is a leaf -- one configuration value. Only a
        # ``str``-tagged one can hold a ``${VAR}`` reference (nodes the parser
        # already typed as int, float, bool or null cannot), so those are the
        # only substitution candidates.
        if node.tag == _YAML_STR_TAG:
            # ``node.value`` is the raw text of this one value (never a key or
            # comment). Replace any ${VAR} / ${VAR:-default} / $$ in it.
            raw = node.value
            node.value = substitute_env_vars(raw)
            # The spec says node types are interpreted *after* substitution,
            # but only for a value that is exactly one reference and written
            # unquoted (``style is None``). Example: ``count: ${N}`` with
            # ``N=42`` must yield the int 42, not the string "42". In that case
            # re-run YAML's implicit type resolution on the substituted text
            # and retag the node. A quoted (``"${N}"``) or embedded
            # (``foo-${N}``) value keeps its ``str`` tag and stays a string.
            if node.style is None and _STANDALONE_ENV_REF.match(raw):
                # ``resolve`` returns the implicit tag (int/float/bool/null/
                # str) YAML would assign to ``node.value``; the ``(True, False)``
                # implicit-flag pair marks it as a plain scalar so that
                # type-guessing applies, exactly as during normal parsing.
                node.tag = loader.resolve(yaml.ScalarNode, node.value, (True, False))
    elif isinstance(node, yaml.SequenceNode):
        # A sequence (list): each item is itself a value node -- recurse.
        for item in node.value:
            _substitute_env_in_yaml_node(item, loader, visited)
    elif isinstance(node, yaml.MappingNode):
        # A mapping (dict): recurse into values only; keys are not
        # substitution candidates per the spec. A merge key (``<<: *base``)
        # appears here as an ordinary pair whose value node is the anchored
        # mapping itself, so ``visited`` also covers the merged-in values.
        for _key_node, value_node in node.value:
            _substitute_env_in_yaml_node(value_node, loader, visited)


def _substitute_env_in_json_value(value: Any) -> Any:
    """Recursively apply env-var substitution to string values in JSON data.

    JSON has explicit types and no comments, so substitution applies only to
    string values (the result stays a string) and mapping keys are left as-is.
    """
    if isinstance(value, str):
        return substitute_env_vars(value)
    if isinstance(value, list):
        return [_substitute_env_in_json_value(item) for item in value]
    if isinstance(value, dict):
        return {key: _substitute_env_in_json_value(val) for key, val in value.items()}
    return value


def _parse_config_content(content: str, file_format: ConfigFileFormat, source_name: str) -> Any:
    """Parse configuration text and substitute environment variables.

    Parsing happens first, so ``${VAR}`` references in comments and mapping
    keys are never substitution candidates; substitution then runs on
    configuration values, with YAML node types re-resolved for standalone
    references.

    Raises:
        ConfigurationError: If the content cannot be parsed or substitution of
            a required environment variable fails.
    """
    try:
        if file_format == "json":
            return _substitute_env_in_json_value(json.loads(content))
        yaml_loader = yaml.SafeLoader(content)
        try:
            root_node = yaml_loader.get_single_node()
            if root_node is None:
                return None
            _substitute_env_in_yaml_node(root_node, yaml_loader)
            return yaml_loader.construct_document(root_node)
        finally:
            yaml_loader.dispose()
    except yaml.YAMLError as exc:
        _logger.exception("Failed to parse YAML from %s", source_name)
        raise ConfigurationError(f"Failed to parse YAML: {exc}") from exc
    except json.JSONDecodeError as exc:
        _logger.exception("Failed to parse JSON from %s", source_name)
        raise ConfigurationError(f"Failed to parse JSON: {exc}") from exc


def _read_config_path(
    file_path: str | os.PathLike[str],
    file_format: ConfigFileFormat | None,
) -> tuple[str, ConfigFileFormat]:
    """Read a configuration file, inferring its format from the extension.

    Raises:
        ConfigurationError: If the file is missing, unreadable, or has an
            unsupported extension while ``file_format`` is not given.
    """
    path = Path(file_path)

    if not path.exists():
        _logger.error("Configuration file not found: %s", file_path)
        raise ConfigurationError(f"Configuration file not found: {file_path}")

    if not path.is_file():
        _logger.error("Configuration path is not a file: %s", file_path)
        raise ConfigurationError(f"Configuration path is not a file: {file_path}")

    if file_format is None:
        suffix = path.suffix.lower()
        if suffix not in _SUFFIX_TO_FILE_FORMAT:
            _logger.error("Unsupported file format: %s", suffix)
            raise ConfigurationError(f"Unsupported file format: {suffix}. Use .yaml, .yml, or .json")
        file_format = _SUFFIX_TO_FILE_FORMAT[suffix]

    try:
        with open(path, encoding="utf-8") as config_file:
            return config_file.read(), file_format
    except (OSError, UnicodeDecodeError) as exc:
        _logger.exception("Failed to read configuration file: %s", file_path)
        raise ConfigurationError(f"Failed to read configuration file: {file_path}") from exc


def load_config(
    source: str | os.PathLike[str] | TextIO,
    file_format: ConfigFileFormat | None = None,
) -> OpenTelemetryConfiguration:
    """Parse and validate an OpenTelemetry configuration file.

    Implements the configuration spec's Parse operation. Environment variable
    substitution is performed after parsing, on configuration values only, so
    ``${VAR}`` references in comments or mapping keys are left untouched. The
    parsed content is validated against the configuration JSON schema.

    Args:
        source: Path to the configuration file, or a text stream of its
            content.
        file_format: ``"yaml"`` or ``"json"``. Inferred from the extension
            (``.yaml``, ``.yml``, ``.json``) when ``source`` is a path;
            required when ``source`` is a stream.

    Returns:
        Parsed OpenTelemetryConfiguration object.

    Raises:
        ConfigurationError: If the file cannot be read, parsed, or validated.
        ValueError: If ``file_format`` is invalid, or missing for a stream.

    Examples:
        >>> config = load_config("otel-config.yaml")
        >>> with open("otel-config.txt", encoding="utf-8") as stream:
        ...     config = load_config(stream, file_format="yaml")
    """
    if file_format is not None and file_format not in _FILE_FORMATS:
        raise ValueError(f"Invalid file_format {file_format!r}: expected one of {list(_FILE_FORMATS)}")

    if isinstance(source, (str, os.PathLike)):
        source_name = os.fspath(source)
        content, file_format = _read_config_path(source, file_format)
    else:
        if file_format is None:
            raise ValueError("file_format is required when parsing configuration from a stream")
        source_name = getattr(source, "name", "<stream>")
        try:
            content = source.read()
        except Exception as exc:
            _logger.exception("Failed to read configuration stream: %s", source_name)
            raise ConfigurationError(f"Failed to read configuration stream: {source_name}") from exc

    data = _parse_config_content(content, file_format, source_name)

    if data is None:
        _logger.error("Configuration file is empty: %s", source_name)
        raise ConfigurationError("Configuration file is empty")

    if not isinstance(data, dict):
        _logger.error(
            "Configuration must be a mapping/object, got %s",
            type(data).__name__,
        )
        raise ConfigurationError(f"Configuration must be a mapping/object, got {type(data).__name__}")

    _validate_schema(data)
    _validate_file_format(data.get("file_format"))

    # Convert to OpenTelemetryConfiguration model
    try:
        config = _dict_to_model(data)
    except Exception as exc:
        _logger.exception("Failed to validate configuration from %s", source_name)
        raise ConfigurationError(f"Failed to validate configuration: {exc}") from exc

    return config


def _validate_schema(data: dict) -> None:
    """Validate configuration dict against the OTel configuration JSON schema.

    Raises:
        ConfigurationError: If the data does not conform to the schema.
    """
    try:
        jsonschema.validate(
            instance=data,
            schema=_get_schema(),
            cls=jsonschema.Draft202012Validator,
        )
    except jsonschema.ValidationError as exc:
        raise ConfigurationError(
            f"Configuration does not match schema: {exc.message} (at {' -> '.join(str(p) for p in exc.absolute_path)})"
            if exc.absolute_path
            else f"Configuration does not match schema: {exc.message}"
        ) from exc
    except jsonschema.SchemaError as exc:
        raise ConfigurationError(f"Invalid configuration schema: {exc.message}") from exc


def _validate_file_format(file_format: Any) -> None:
    """Validate the ``file_format`` version per the configuration spec.

    The spec requires implementations to fail on an unsupported major version
    (a breaking-change boundary) and to accept, with a warning, a minor version
    newer than the one this SDK targets. See
    https://github.com/open-telemetry/opentelemetry-configuration/blob/main/VERSIONING.md

    Raises:
        ConfigurationError: If ``file_format`` is malformed or its major
            version is not supported.
    """
    # file_format is required and typed as a string by the schema. Parsed
    # files are schema-validated before this runs, but models built directly
    # in code are not, so guard regardless.
    if not isinstance(file_format, str):
        raise ConfigurationError(f"Invalid file_format: expected a version string, got {file_format!r}")

    # Drop any pre-release / meta tag, e.g. "1.0-rc.2" -> "1.0".
    version = file_format.split("-", 1)[0]
    parts = version.split(".")
    try:
        major = int(parts[0])
        minor = int(parts[1]) if len(parts) > 1 else 0
    except ValueError as exc:
        raise ConfigurationError(f"Invalid file_format '{file_format}': expected MAJOR.MINOR version numbers") from exc

    if major != _SUPPORTED_SCHEMA_MAJOR:
        raise ConfigurationError(
            f"Unsupported file_format '{file_format}': this SDK supports schema version {_SUPPORTED_SCHEMA_MAJOR}.x"
        )

    if minor > _SUPPORTED_SCHEMA_MINOR:
        _logger.warning(
            "Configuration file_format '%s' has a newer minor version than "
            "this SDK supports (%d.%d); some settings may be ignored.",
            file_format,
            _SUPPORTED_SCHEMA_MAJOR,
            _SUPPORTED_SCHEMA_MINOR,
        )


def _dict_to_model(data: dict[str, Any]) -> OpenTelemetryConfiguration:
    """Convert a parsed config dictionary to the full typed model tree.

    Walks each field's type annotation, recursively converting nested
    dicts to their corresponding dataclass types. The resulting
    ``OpenTelemetryConfiguration`` is fully typed end-to-end, so factory
    functions can rely on typed attribute access (e.g. ``config.sampler``,
    ``config.processors[0].batch.exporter``).

    Args:
        data: Parsed configuration dictionary.

    Returns:
        OpenTelemetryConfiguration instance.

    Raises:
        TypeError: If data doesn't match expected structure.
        ValueError: If values are invalid.
    """
    try:
        return _dict_to_dataclass(data, OpenTelemetryConfiguration)
    except TypeError as exc:
        raise TypeError(
            f"Configuration structure is invalid. Check that all required fields are present and correctly typed: {exc}"
        ) from exc
