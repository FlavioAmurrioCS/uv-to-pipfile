from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import tempfile
from typing import TYPE_CHECKING
from typing import cast

from uv_to_pipfile.uv_to_pipfile import load_toml

if TYPE_CHECKING:
    from collections.abc import Callable
    from collections.abc import Generator

    from tests._types_test import PipfileLock
    from tests._types_test import PyProject


@contextlib.contextmanager
def work_in_directory(tmp: str) -> Generator[None, None, None]:
    original_directory = os.getcwd()
    try:
        os.chdir(tmp)
        yield
    finally:
        os.chdir(original_directory)


@contextlib.contextmanager
def work_in_temp_directory() -> Generator[None, None, None]:
    with tempfile.TemporaryDirectory() as tmp, work_in_directory(tmp):
        yield


# uv picks its newest Python by default, and pipenv the one that runs it.
PYTHON = f"{sys.version_info.major}.{sys.version_info.minor}"


def run(*cmd: str, cwd: str | None = None) -> None:
    subprocess.run(cmd, check=True, cwd=cwd)  # noqa: S603


def extract_deps(pyproject: str) -> PipfileLock:
    """Install the dependencies of a pyproject.toml with pipenv, and return its lock file."""
    ptoml = cast("PyProject", load_toml(pyproject))
    uv_source = ptoml["tool"]["uv"]["sources"]

    def requirements(deps: list[str]) -> list[str]:
        return [f"git+{uv_source[d]['git']}#egg={d}" if d in uv_source else d for d in deps]

    run("pipenv", "install", f"--python={sys.executable}")
    run("pipenv", "install", *requirements(ptoml["project"]["dependencies"]))
    run("pipenv", "install", "--dev", *requirements(ptoml["dependency-groups"]["dev"]))
    return load_lock("Pipfile.lock")


def load_lock(path: str) -> PipfileLock:
    with open(path, encoding="utf-8") as f:
        return cast("PipfileLock", json.load(f))


def _generate_lock(tmp: str, pyproject: str, main: Callable[..., int]) -> PipfileLock:
    with open(os.path.join(tmp, "pyproject.toml"), "w") as f:
        f.write(pyproject)
    with open(os.path.join(tmp, ".python-version"), "w") as f:
        f.write(f"{PYTHON}\n")
    with work_in_directory(tmp):
        run("uv", "lock", f"--python={PYTHON}")
        main(["--uv-lock", "uv.lock"])
        return load_lock("Pipfile.lock")
