# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

"""Report public API objects that are not properly documented.

With ``--against <ref>``, only report the gaps that ``<ref>`` does not have.
"""

from __future__ import annotations

from argparse import ArgumentDefaultsHelpFormatter, ArgumentParser
from collections import Counter
from dataclasses import dataclass
from logging import ERROR, getLogger
from sys import exit as sys_exit
from sys import stderr

from eachdist import find_projectroot, find_targets
from griffe import (
    Alias,
    Class,
    DocstringSectionKind,
    Function,
    Kind,
    Module,
    Object,
    Parser,
    load,
    load_git,
)

DIRECTORIES_NOT_SEARCHED: tuple[str, ...] = (
    "docs",
    "scripts",
    "opentelemetry-docker-tests",
    "examples",
    "_template",
)

MODULES_NOT_CHECKED: tuple[str, ...] = (
    "opentelemetry.configuration.models",
    "opentelemetry.exporter.zipkin.proto.http.v2.gen",
    "opentelemetry.proto",
    "opentelemetry.proto_json",
    "opentelemetry.semconv",
)

PARAMETERS_NEVER_DOCUMENTED: frozenset[str] = frozenset({"self", "cls"})

ROOT_MODULE: str = "opentelemetry"


@dataclass(frozen=True, order=True)
class Gap:
    """One documentation gap at one public API object.

    Attributes:
        path: The fully qualified name of the object, as griffe reports it.
        rule: The check the object failed.
        detail: What is missing, for example a parameter name, or an empty
            string.
    """

    path: str
    rule: str
    detail: str = ""

    def __str__(self) -> str:
        """Render the gap as one line of the report.

        Returns:
            The qualified name, a colon, the rule, and the detail in
            parentheses when there is one.
        """
        suffix: str = f" ({self.detail})" if self.detail else ""
        return f"{self.path}: {self.rule}{suffix}"


def documented_parameter_names(obj: Object) -> set[str]:
    """Collect the parameter names a Google-style docstring documents.

    Args:
        obj: Any griffe object.

    Returns:
        The names in the ``Args:`` and ``Attributes:`` sections of the docstring.
    """
    if obj.docstring is None:
        return set()
    names: set[str] = set()
    for section in obj.docstring.parsed:
        if section.kind in (DocstringSectionKind.parameters, DocstringSectionKind.attributes):
            names.update(parameter.name.lstrip("*") for parameter in section.value)
    return names


def has_returns_section(obj: Object) -> bool:
    """Say whether a docstring documents a return value.

    Args:
        obj: Any griffe object.

    Returns:
        ``True`` when the docstring carries a ``Returns:`` or ``Yields:``
        section.
    """
    if obj.docstring is None:
        return False
    return any(
        section.kind in (DocstringSectionKind.returns, DocstringSectionKind.yields) for section in obj.docstring.parsed
    )


def returns_a_value(function: Function) -> bool:
    """Say whether a function is annotated as returning a value.

    Args:
        function: The function to inspect.

    Returns:
        ``True`` when the return annotation is present and is not ``None``.
    """
    annotation = function.returns
    if annotation is None:
        return False
    return str(annotation) not in ("None", "NoneType")


def gaps_of_function(function: Function, parameters_documented_elsewhere: set[str]) -> list[Gap]:
    """Collect the gaps of one public function or method.

    Args:
        function: The function to inspect.
        parameters_documented_elsewhere: Parameter names already documented
            in the class docstring.

    Returns:
        Every gap found.
    """
    gaps: list[Gap] = []
    if function.docstring is None and function.name != "__init__":
        gaps.append(Gap(function.path, "missing-docstring"))

    documented: set[str] = documented_parameter_names(function) | parameters_documented_elsewhere
    for parameter in function.parameters:
        if parameter.name in PARAMETERS_NEVER_DOCUMENTED or parameter.name.startswith("_"):
            continue
        if parameter.name not in documented:
            gaps.append(Gap(function.path, "undocumented-parameter", parameter.name))

    if returns_a_value(function) and not has_returns_section(function):
        gaps.append(Gap(function.path, "missing-returns"))
    return gaps


def gaps_of_object(obj: Object) -> list[Gap]:
    """Walk one public object and its public functions and classes.

    Args:
        obj: The module or class to walk.

    Returns:
        Every gap found.
    """
    gaps: list[Gap] = []
    exempt_module: bool = isinstance(obj, Module) and (
        any(part.startswith("_") for part in obj.path.split("."))
        or obj.is_namespace_package
        or obj.is_namespace_subpackage
    )
    if obj.docstring is None and not exempt_module:
        gaps.append(Gap(obj.path, "missing-docstring"))

    constructor_parameters: set[str] = set()
    documented_in_bases: dict[str, list[Object]] = {}
    if isinstance(obj, Class):
        bases: list[Class] = obj.mro()
        for cls in (obj, *bases):
            constructor_parameters |= documented_parameter_names(cls) | {
                member.name
                for member in cls.members.values()
                if member.kind is Kind.ATTRIBUTE and member.docstring is not None
            }
        for base in bases:
            for name, member in base.members.items():
                if not isinstance(member, Alias) and member.docstring is not None:
                    documented_in_bases.setdefault(name, []).append(member)

    for member in obj.members.values():
        if isinstance(member, Alias):
            continue
        if not member.is_public:
            continue
        if member.kind is Kind.ATTRIBUTE:
            if "property" in member.labels and member.docstring is None and member.name not in documented_in_bases:
                gaps.append(Gap(member.path, "missing-docstring"))
            continue
        if isinstance(member, Function):
            if member.name.startswith("__") and member.name != "__init__":
                continue
            if member.name == "__init__":
                gaps.extend(gaps_of_function(member, constructor_parameters))
                continue
            overridden: list[Object] = documented_in_bases.get(member.name, [])
            covered: set[str] = set()
            if overridden:
                covered.add("missing-docstring")
                if any(
                    has_returns_section(base_member)
                    or (isinstance(base_member, Function) and returns_a_value(base_member))
                    for base_member in overridden
                ):
                    covered.add("missing-returns")
            inherited_parameters: set[str] = set()
            for base_member in overridden:
                inherited_parameters |= documented_parameter_names(base_member)
                if isinstance(base_member, Function):
                    inherited_parameters |= {parameter.name for parameter in base_member.parameters}
            gaps.extend(gap for gap in gaps_of_function(member, inherited_parameters) if gap.rule not in covered)
        elif isinstance(member, Class):
            gaps.extend(gaps_of_object(member))
    return gaps


def collect_gaps(root: Module) -> set[Gap]:
    """Collect every documentation gap reachable from a loaded root module.

    Args:
        root: The module griffe loaded, normally ``opentelemetry``.

    Returns:
        The set of gaps.
    """
    gaps: set[Gap] = set()
    for module in walk_modules(root):
        gaps.update(gaps_of_object(module))
    return gaps


def walk_modules(root: Module) -> list[Module]:
    """List the modules to check, skipping the generated trees.

    Args:
        root: The module griffe loaded.

    Returns:
        Every module at or below the root not under ``MODULES_NOT_CHECKED``,
        sorted by path.
    """
    found: list[Module] = []
    pending: list[Module] = [root]
    while pending:
        module = pending.pop()
        if module.path.startswith(MODULES_NOT_CHECKED):
            continue
        found.append(module)
        for member in module.members.values():
            if isinstance(member, Module) and not isinstance(member, Alias):
                pending.append(member)
    return sorted(found, key=lambda module: module.path)


def search_paths() -> list[str]:
    """Build the list of source directories griffe searches.

    Returns:
        One ``src`` directory per distribution in the repository, excluding
        the directories in ``DIRECTORIES_NOT_SEARCHED``.
    """
    rootpath = find_projectroot()
    paths: list[str] = []
    for target in find_targets("DEFAULT", rootpath):
        relative = target.relative_to(rootpath)
        if not any(excluded in str(relative) for excluded in DIRECTORIES_NOT_SEARCHED):
            paths.append(str(relative / "src"))
    return paths


RULE_EXPLANATIONS: dict[str, str] = {
    "missing-docstring": "Add a docstring.",
    "undocumented-parameter": (
        "Add the parameter to the Args: section, with a blank line above the section. "
        "Document constructor parameters in the class docstring."
    ),
    "missing-returns": "Add a Returns: section, or a Yields: section for a generator, with a blank line above it.",
}


def main() -> int:
    """Run the check and report.

    Returns:
        ``0`` when no gap is reported, ``1`` when at least one is.
    """
    parser = ArgumentParser(
        description="Fail when a public API object is not properly documented",
        formatter_class=ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "--module",
        default=ROOT_MODULE,
        help="Name of the module to check",
    )
    parser.add_argument(
        "--against",
        default=None,
        help="Only report the gaps that this git ref does not have",
    )
    arguments = parser.parse_args()

    getLogger("griffe").setLevel(ERROR)

    paths: list[str] = search_paths()
    found: set[Gap] = collect_gaps(load(arguments.module, search_paths=paths, docstring_parser=Parser.google))

    if arguments.against is not None:
        base: set[Gap] = collect_gaps(
            load_git(
                arguments.module,
                ref=arguments.against,
                search_paths=paths,
                docstring_parser=Parser.google,
            )
        )
        closed: int = len(base - found)
        found -= base
        if closed:
            print(f"This working tree closes {closed} documentation gaps that {arguments.against} has.")
            print()

    if not found:
        print("Every public API object checked is properly documented.")
        return 0

    counts: Counter = Counter(gap.rule for gap in found)
    for gap in sorted(found):
        print(gap, file=stderr)
    print(file=stderr)

    for rule, count in sorted(counts.items()):
        print(f"{count} {rule}", file=stderr)
    print(f"{len(found)} documentation gaps in total.", file=stderr)
    print(file=stderr)

    for rule in sorted(counts):
        print(f"{rule}: {RULE_EXPLANATIONS[rule]}", file=stderr)
    return 1


if __name__ == "__main__":
    sys_exit(main())
