# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

from importlib.util import module_from_spec, spec_from_file_location
from io import StringIO
from pathlib import Path
from subprocess import run
from sys import modules as sys_modules
from sys import path as sys_path
from textwrap import dedent

from griffe import Parser, load

SCRIPTS_DIRECTORY = Path(__file__).parents[1]
sys_path.insert(0, str(SCRIPTS_DIRECTORY))

_spec = spec_from_file_location("docstring_checker", SCRIPTS_DIRECTORY / "docstring_checker.py")
checker = module_from_spec(_spec)
sys_modules["docstring_checker"] = checker
_spec.loader.exec_module(checker)


def load_sample_module(tmp_path: Path, source: str, name: str = "mod"):
    """Write one throwaway module and load it with griffe.

    Args:
        tmp_path: The pytest temporary directory to write the package into.
        source: The module source. It is dedented before being written.
        name: The name of the module inside the package.

    Returns:
        The griffe module.
    """
    package = tmp_path / "sample_pkg"
    package.mkdir(exist_ok=True)
    (package / "__init__.py").write_text('"""Package docstring."""\n')
    (package / f"{name}.py").write_text(dedent(source))
    return load(
        f"sample_pkg.{name}",
        search_paths=[str(tmp_path)],
        docstring_parser=Parser.google,
    )


def gaps_for(tmp_path: Path, source: str) -> set[tuple[str, str, str]]:
    """Collect the gaps of one throwaway module built from source text.

    Args:
        tmp_path: The pytest temporary directory to write the module into.
        source: The module source. It is dedented before being written.

    Returns:
        One tuple per gap, holding the qualified name, the rule and the
        detail.
    """
    module = load_sample_module(tmp_path, source)
    return {(gap.path, gap.rule, gap.detail) for gap in checker.gaps_of_object(module)}


def test_fully_documented_module_has_no_gaps(tmp_path):
    gaps = gaps_for(
        tmp_path,
        '''
        """Module docstring."""


        def visible(value: int) -> str:
            """Summarize.

            Args:
                value: The value.

            Returns:
                The text.
            """
            return str(value)
        ''',
    )
    assert gaps == set()


def test_missing_docstrings_are_reported(tmp_path):
    gaps = gaps_for(
        tmp_path,
        """
        def visible(value):
            return value


        class Thing:
            def method(self):
                return None
        """,
    )
    assert ("sample_pkg.mod", "missing-docstring", "") in gaps
    assert ("sample_pkg.mod.visible", "missing-docstring", "") in gaps
    assert ("sample_pkg.mod.Thing", "missing-docstring", "") in gaps
    assert ("sample_pkg.mod.Thing.method", "missing-docstring", "") in gaps


def test_missing_docstring_does_not_hide_other_gaps(tmp_path):
    gaps = gaps_for(
        tmp_path,
        '''
        """Module docstring."""


        def compute(value: int) -> int:
            return value
        ''',
    )
    assert gaps == {
        ("sample_pkg.mod.compute", "missing-docstring", ""),
        ("sample_pkg.mod.compute", "undocumented-parameter", "value"),
        ("sample_pkg.mod.compute", "missing-returns", ""),
    }


def test_undocumented_parameter_is_reported(tmp_path):
    gaps = gaps_for(
        tmp_path,
        '''
        """Module docstring."""


        def visible(first: int, second: int) -> None:
            """Summarize.

            Args:
                first: The first value.
            """
        ''',
    )
    assert ("sample_pkg.mod.visible", "undocumented-parameter", "second") in gaps
    assert ("sample_pkg.mod.visible", "undocumented-parameter", "first") not in gaps


def test_missing_returns_is_reported_only_when_a_value_is_returned(tmp_path):
    gaps = gaps_for(
        tmp_path,
        '''
        """Module docstring."""


        def returns_value(value: int) -> str:
            """Summarize.

            Args:
                value: The value.
            """
            return str(value)


        def returns_nothing(value: int) -> None:
            """Summarize.

            Args:
                value: The value.
            """
        ''',
    )
    assert ("sample_pkg.mod.returns_value", "missing-returns", "") in gaps
    assert ("sample_pkg.mod.returns_nothing", "missing-returns", "") not in gaps


def test_a_yields_section_satisfies_the_returns_rule(tmp_path):
    gaps = gaps_for(
        tmp_path,
        '''
        """Module docstring."""

        from typing import Iterator


        def counted(value: int) -> Iterator[int]:
            """Summarize.

            Args:
                value: The value.

            Yields:
                Each number below the value.
            """
            yield from range(value)
        ''',
    )
    assert not any(rule == "missing-returns" for _, rule, _ in gaps)


def test_unannotated_return_is_not_required_to_be_documented(tmp_path):
    gaps = gaps_for(
        tmp_path,
        '''
        """Module docstring."""


        def visible(value):
            """Summarize.

            Args:
                value: The value.
            """
            return value
        ''',
    )
    assert not any(rule == "missing-returns" for _, rule, _ in gaps)


def test_constructor_parameters_may_be_documented_on_the_class(tmp_path):
    gaps = gaps_for(
        tmp_path,
        '''
        """Module docstring."""


        class Thing:
            """Hold a name.

            Args:
                name: The name to hold.
            """

            def __init__(self, name: str):
                """Initialize. Parameters are documented on the class."""
                self.name = name
        ''',
    )
    assert gaps == set()


def test_dataclass_fields_may_be_documented_as_attributes_or_attribute_docstrings(tmp_path):
    gaps = gaps_for(
        tmp_path,
        '''
        """Module docstring."""

        from dataclasses import dataclass


        @dataclass
        class Thing:
            """Hold values.

            Attributes:
                name: The name.
            """

            name: str
            size: int = 0
            shape: str = ""
            """The shape."""
        ''',
    )
    assert gaps == {("sample_pkg.mod.Thing.__init__", "undocumented-parameter", "size")}


def test_documented_base_classes_cover_subclasses(tmp_path):
    gaps = gaps_for(
        tmp_path,
        '''
        """Module docstring."""

        from dataclasses import dataclass


        @dataclass
        class Base:
            """Hold a name.

            Attributes:
                name: The name.
            """

            name: str

            def export(self, value: int) -> int:
                """Export a value.

                Args:
                    value: The value.

                Returns:
                    The exported value.
                """
                return value

            def shutdown(self) -> None:
                """Shut down."""

            def flush(self, timeout: int = 0) -> bool:
                """Flush."""
                return True

            @property
            def kind(self) -> str:
                """The kind."""
                return "base"


        @dataclass
        class Child(Base):
            """Hold a name and a size."""

            size: int = 0

            def export(self, value: int) -> int:
                return value

            def shutdown(self, timeout: float = 0) -> bool:
                return True

            def flush(self, timeout: int = 0) -> bool:
                return True

            @property
            def kind(self) -> str:
                return "child"
        ''',
    )
    assert gaps == {
        ("sample_pkg.mod.Base.flush", "undocumented-parameter", "timeout"),
        ("sample_pkg.mod.Base.flush", "missing-returns", ""),
        ("sample_pkg.mod.Child.__init__", "undocumented-parameter", "size"),
        ("sample_pkg.mod.Child.shutdown", "undocumented-parameter", "timeout"),
        ("sample_pkg.mod.Child.shutdown", "missing-returns", ""),
    }


def test_constructor_parameter_documented_nowhere_is_reported(tmp_path):
    gaps = gaps_for(
        tmp_path,
        '''
        """Module docstring."""


        class Thing:
            """Hold a name."""

            def __init__(self, name: str):
                """Initialize."""
                self.name = name
        ''',
    )
    assert ("sample_pkg.mod.Thing.__init__", "undocumented-parameter", "name") in gaps


def test_init_needs_no_docstring_but_its_parameters_are_checked(tmp_path):
    gaps = gaps_for(
        tmp_path,
        '''
        """Module docstring."""


        class Documented:
            """Hold a name.

            Args:
                name: The name to hold.
            """

            def __init__(self, name: str, size: int):
                self.name = name


        class Empty:
            """Hold nothing."""

            def __init__(self):
                pass
        ''',
    )
    assert gaps == {("sample_pkg.mod.Documented.__init__", "undocumented-parameter", "size")}


def test_star_parameters_are_documented_with_their_stars(tmp_path):
    gaps = gaps_for(
        tmp_path,
        '''
        """Module docstring."""


        def star(*args: int, **kwargs: int) -> None:
            """Summarize.

            Args:
                *args: The positional values.
                **kwargs: The keyword values.
            """
        ''',
    )
    assert gaps == set()


def test_self_cls_and_private_parameters_are_never_required(tmp_path):
    gaps = gaps_for(
        tmp_path,
        '''
        """Module docstring."""


        class Thing:
            """Hold nothing."""

            def method(self, _hidden: int = 0) -> None:
                """Do nothing."""

            @classmethod
            def build(cls) -> None:
                """Build nothing."""
        ''',
    )
    assert gaps == set()


def test_private_members_are_not_checked(tmp_path):
    gaps = gaps_for(
        tmp_path,
        '''
        """Module docstring."""


        def _private(value):
            return value


        class _Private:
            def method(self):
                return None
        ''',
    )
    assert gaps == set()


def test_properties_need_a_docstring(tmp_path):
    gaps = gaps_for(
        tmp_path,
        '''
        """Module docstring."""


        class Thing:
            """Hold values."""

            @property
            def documented(self) -> int:
                """The documented value."""
                return 1

            @property
            def undocumented(self) -> int:
                return 2
        ''',
    )
    assert gaps == {("sample_pkg.mod.Thing.undocumented", "missing-docstring", "")}


def test_dunder_methods_other_than_init_are_not_checked(tmp_path):
    gaps = gaps_for(
        tmp_path,
        '''
        """Module docstring."""


        class Thing:
            """Hold nothing."""

            def __repr__(self) -> str:
                return "Thing()"
        ''',
    )
    assert gaps == set()


def test_nested_classes_are_checked(tmp_path):
    gaps = gaps_for(
        tmp_path,
        '''
        """Module docstring."""


        class Outer:
            """Hold an inner class."""

            class Inner:
                def method(self) -> None:
                    """Do nothing."""
        ''',
    )
    assert ("sample_pkg.mod.Outer.Inner", "missing-docstring", "") in gaps


def test_generated_trees_are_not_walked_and_private_modules_need_no_docstring(tmp_path, monkeypatch):
    package = tmp_path / "sample_pkg"
    package.mkdir()
    (package / "__init__.py").write_text('"""Package docstring."""\n')
    for name in ("kept", "generated", "_private"):
        subpackage = package / name
        subpackage.mkdir()
        (subpackage / "__init__.py").write_text("")
    (package / "_private" / "__init__.py").write_text("def public(): pass\n")

    root = load(
        "sample_pkg",
        search_paths=[str(tmp_path)],
        docstring_parser=Parser.google,
    )
    monkeypatch.setattr(checker, "MODULES_NOT_CHECKED", ("sample_pkg.generated",))
    walked = {module.path for module in checker.walk_modules(root)}
    assert "sample_pkg.kept" in walked
    assert "sample_pkg.generated" not in walked
    assert {gap.path for gap in checker.collect_gaps(root)} == {"sample_pkg.kept", "sample_pkg._private.public"}


def test_against_reports_only_the_gaps_added_since_the_ref(tmp_path, monkeypatch):
    package = tmp_path / "sample_pkg"
    package.mkdir()
    module = package / "__init__.py"
    module.write_text('"""Package docstring."""\n\n\ndef old(): pass\n')
    git = ["git", "-c", "user.name=test", "-c", "user.email=test@example.com", "-c", "commit.gpgsign=false"]
    run(["git", "init", "-q"], cwd=tmp_path, check=True)
    run([*git, "add", "."], cwd=tmp_path, check=True)
    run([*git, "commit", "-q", "-m", "first"], cwd=tmp_path, check=True)
    module.write_text(module.read_text() + "\n\ndef new(): pass\n")

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(checker, "search_paths", lambda: ["."])
    output = StringIO()
    monkeypatch.setattr(checker, "stderr", output)
    monkeypatch.setattr(
        sys_modules["sys"], "argv", ["docstring_checker.py", "--module", "sample_pkg", "--against", "HEAD"]
    )
    assert checker.main() == 1
    report = output.getvalue()
    assert "sample_pkg.new: missing-docstring" in report
    assert "sample_pkg.old" not in report


def test_namespace_packages_need_no_docstring(tmp_path):
    inner = tmp_path / "namespace_pkg" / "middle" / "inner"
    inner.mkdir(parents=True)
    (inner / "__init__.py").write_text("def public(): pass\n")
    root = load(
        "namespace_pkg",
        search_paths=[str(tmp_path)],
        docstring_parser=Parser.google,
    )
    assert {gap.path for gap in checker.collect_gaps(root)} == {
        "namespace_pkg.middle.inner",
        "namespace_pkg.middle.inner.public",
    }


def test_gap_renders_with_and_without_detail():
    assert str(checker.Gap("a.b", "missing-docstring")) == "a.b: missing-docstring"
    assert str(checker.Gap("a.b", "undocumented-parameter", "x")) == "a.b: undocumented-parameter (x)"
