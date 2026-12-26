"""Compare the first version's output with the lock file that pipenv writes."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from tests.utils_test import PYTHON
from tests.utils_test import extract_deps
from tests.utils_test import load_lock
from tests.utils_test import run
from tests.utils_test import work_in_directory
from uv_to_pipfile.uv_to_pipfile import main

if TYPE_CHECKING:
    from tests._types_test import PipfileLock

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="pipenv is slow on Windows")


@pytest.fixture(autouse=True)
def _own_virtualenvs(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("WORKON_HOME", str(tmp_path_factory.mktemp("virtualenvs")))
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)


def compare_pipfile_locks(
    original: PipfileLock, generated: PipfileLock, ignore: frozenset[str] = frozenset()
) -> None:
    sections = [
        (original["default"], generated["default"], ignore),
        # uv lists colorama, which only Windows needs. How requests is listed in develop
        # depends on which section asks for it from Git.
        (original["develop"], generated["develop"], ignore | {"colorama", "requests"}),
    ]
    for expected, actual, skip in sections:
        assert expected.keys() - skip == actual.keys() - skip
        for key in expected.keys() - skip:
            assert set(actual[key].pop("hashes", [])) <= set(expected[key].pop("hashes", []))
            expected[key].pop("markers", None)
            expected[key].pop("index", None)
            assert expected[key] == actual[key]


@pytest.mark.parametrize("test_dir", ["variation1", "variation2"])
def test_matches_pipenv(test_dir: str, tmp_path: Path) -> None:
    source = Path(__file__).parent / "test_files" / test_dir / "pyproject.toml"
    text = source.read_text(encoding="utf-8").replace(">=3.12", f"=={PYTHON}.*")
    (tmp_path / "pyproject.toml").write_text(text, encoding="utf-8")
    with work_in_directory(str(tmp_path)):
        original = extract_deps("pyproject.toml")
        run("uv", "lock", f"--python={sys.executable}")
        main(["--pipfile-lock", "Generate.Pipfile.lock"])
        # pipenv doesn't list the project itself, and uv does when it has a build system.
        compare_pipfile_locks(original, load_lock("Generate.Pipfile.lock"), frozenset({"foo"}))


def test_editable(tmp_path: Path) -> None:
    project = tmp_path / "main-project"
    dependency = tmp_path / "sub-project"
    for path in (project, dependency):
        run(
            "uv", "init", "--build-backend=hatch", f"--python={PYTHON}", "--no-workspace", str(path)
        )
    for path in (project, dependency):
        run("pipenv", "install", "--editable", str(path), cwd=str(project))
    run("uv", "add", "--editable", str(dependency), cwd=str(project))
    with work_in_directory(str(project)):
        main(["--pipfile-lock=Generate.Pipfile.lock"])
        compare_pipfile_locks(load_lock("Pipfile.lock"), load_lock("Generate.Pipfile.lock"))
