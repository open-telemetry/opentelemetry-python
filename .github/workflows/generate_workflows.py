from collections import defaultdict
from configparser import ConfigParser
from pathlib import Path
from re import compile as re_compile

from jinja2 import Environment, FileSystemLoader
from tox.config.cli.parse import get_options
from tox.config.sets import CoreConfigSet
from tox.config.source.tox_ini import ToxIni
from tox.session.state import State

_tox_test_env_regex = re_compile(
    r"(?P<python_version>py\w+)-test-"
    r"(?P<name>[-\w]+\w)-?(?P<test_requirements>\d+)?"
)
_tox_lint_env_regex = re_compile(r"lint-(?P<name>[-\w]+)")
_tox_contrib_env_regex = re_compile(r"py310-test-(?P<name>[-\w]+\w)-?(?P<contrib_requirements>\d+)?")


def get_tox_envs(tox_ini_path: Path) -> list:
    tox_ini = ToxIni(tox_ini_path)

    conf = State(get_options(), []).conf

    tox_section = next(tox_ini.sections())

    core_config_set = CoreConfigSet(conf, tox_section, tox_ini_path.parent, tox_ini_path)

    (
        core_config_set.loaders.extend(
            tox_ini.get_loaders(
                tox_section,
                base=[],
                override_map=defaultdict(list, {}),
                conf=core_config_set,
            )
        )
    )

    return core_config_set.load("env_list")


_all_python_versions_on_pr = frozenset(("opentelemetry-sdk",))


def _get_pr_tox_envs(tox_envs: list) -> set:
    """Return the test envs that run on pull requests.

    For each test variant (the tox env without its Python factor) only PyPy,
    the oldest and newest CPython versions and the newest free-threaded
    CPython version run on pull requests. The remaining CPython versions only
    run in the merge queue and on pushes to main.
    """
    variant_tox_envs = defaultdict(list)
    variant_threaded_tox_envs = defaultdict(list)
    pr_tox_envs = set()

    for tox_env in tox_envs:
        tox_test_env_match = _tox_test_env_regex.match(tox_env)
        if tox_test_env_match is None:
            continue

        python_version = tox_test_env_match.group("python_version")
        if python_version == "pypy3" or tox_test_env_match.group("name") in _all_python_versions_on_pr:
            pr_tox_envs.add(tox_env)
            continue

        variant = tox_env.split("-", 1)[1]
        if python_version.endswith("t"):
            variant_threaded_tox_envs[variant].append((int(python_version[2:-1]), tox_env))
        else:
            variant_tox_envs[variant].append((int(python_version[2:]), tox_env))

    for versioned_tox_envs in variant_tox_envs.values():
        pr_tox_envs.add(min(versioned_tox_envs)[1])
        pr_tox_envs.add(max(versioned_tox_envs)[1])

    for versioned_tox_envs in variant_threaded_tox_envs.values():
        pr_tox_envs.add(max(versioned_tox_envs)[1])

    return pr_tox_envs


def get_test_job_datas(tox_envs: list, operating_systems: list) -> list:
    os_alias = {"ubuntu-latest": "Ubuntu", "windows-latest": "Windows"}

    python_version_alias = {
        "pypy3": "pypy-3.10",
        "py310": "3.10",
        "py311": "3.11",
        "py312": "3.12",
        "py313": "3.13",
        "py314": "3.14",
        "py315": "3.15",
        "py315t": "3.15t",
    }

    pr_tox_envs = _get_pr_tox_envs(tox_envs)

    test_job_datas = []

    for operating_system in operating_systems:
        for tox_env in tox_envs:
            tox_test_env_match = _tox_test_env_regex.match(tox_env)

            if tox_test_env_match is None:
                continue

            groups = tox_test_env_match.groupdict()

            aliased_python_version = python_version_alias[groups["python_version"]]
            tox_env = tox_test_env_match.string

            test_requirements = groups["test_requirements"]

            if test_requirements is None:
                test_requirements = " "

            else:
                test_requirements = f"-{test_requirements} "

            test_job_datas.append(
                {
                    "name": f"{tox_env}_{operating_system}",
                    "ui_name": (
                        f"{groups['name']}{test_requirements}{aliased_python_version} {os_alias[operating_system]}"
                    ),
                    "python_version": aliased_python_version,
                    "tox_env": tox_env,
                    "os": operating_system,
                    "run_on_pr": tox_env in pr_tox_envs,
                }
            )

    return test_job_datas


def get_lint_job_datas(tox_envs: list) -> list:
    lint_job_datas = []

    for tox_env in tox_envs:
        tox_lint_env_match = _tox_lint_env_regex.match(tox_env)

        if tox_lint_env_match is None:
            continue

        tox_env = tox_lint_env_match.string

        lint_job_datas.append(
            {
                "name": f"{tox_env}",
                "ui_name": f"{tox_lint_env_match.groupdict()['name']}",
                "tox_env": tox_env,
            }
        )

    return lint_job_datas


def get_misc_job_datas(tox_envs: list) -> list:
    regex_patterns = [
        _tox_test_env_regex,
        _tox_lint_env_regex,
        _tox_contrib_env_regex,
        re_compile(r"benchmark.+"),
    ]

    return [tox_env for tox_env in tox_envs if not any(pattern.match(tox_env) for pattern in regex_patterns)]


def get_contrib_job_datas(tox_ini_path: Path, job_datas: list) -> list:
    """Return the jobs whose tox env installs packages from a contrib repo checkout."""
    tox_ini = ConfigParser(interpolation=None, strict=False)
    tox_ini.read(tox_ini_path)

    return [
        job_data
        for job_data in job_datas
        if any(
            "{env:CONTRIB_REPO_" in tox_ini.get(f"testenv:{job_data}", option, fallback="")
            for option in ("deps", "commands_pre")
        )
    ]


def _generate_workflow(
    job_datas: list,
    template_name: str,
    output_dir: Path,
    **template_kwargs,
) -> None:
    env = Environment(loader=FileSystemLoader(Path(__file__).parent.joinpath("templates")))
    with open(output_dir.joinpath(f"{template_name}.yml"), "w") as yml_file:
        yml_file.write(
            env.get_template(f"{template_name}.yml.j2").render(
                job_datas=job_datas,
                **template_kwargs,
            )
        )
        yml_file.write("\n")


def generate_test_workflow(tox_ini_path: Path, workflow_directory_path: Path, operating_systems) -> None:
    _generate_workflow(
        get_test_job_datas(get_tox_envs(tox_ini_path), operating_systems),
        "test",
        workflow_directory_path,
    )


def generate_lint_workflow(
    tox_ini_path: Path,
    workflow_directory_path: Path,
) -> None:
    _generate_workflow(
        get_lint_job_datas(get_tox_envs(tox_ini_path)),
        "lint",
        workflow_directory_path,
    )


def generate_misc_workflow(
    tox_ini_path: Path,
    workflow_directory_path: Path,
) -> None:
    misc_job_datas = get_misc_job_datas(get_tox_envs(tox_ini_path))
    _generate_workflow(
        misc_job_datas,
        "misc",
        workflow_directory_path,
        contrib_job_datas=get_contrib_job_datas(tox_ini_path, misc_job_datas),
    )


def generate_ci_workflow(
    output_dir: Path,
) -> None:
    with open(output_dir.joinpath("ci.yml"), "w") as ci_yml_file:
        ci_yml_file.write(
            Environment(loader=FileSystemLoader(Path(__file__).parent.joinpath("templates")))
            .get_template("ci.yml.j2")
            .render()
        )
        ci_yml_file.write("\n")


if __name__ == "__main__":
    tox_ini_path = Path(__file__).parent.parent.parent.joinpath("tox.ini")
    output_dir = Path(__file__).parent
    generate_test_workflow(tox_ini_path, output_dir, ["ubuntu-latest", "windows-latest"])
    generate_lint_workflow(tox_ini_path, output_dir)
    generate_misc_workflow(tox_ini_path, output_dir)
    generate_ci_workflow(output_dir)
