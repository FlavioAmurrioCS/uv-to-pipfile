"""Compare the output with the lock file that pipenv writes."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from tests.utils_test import PYTHON
from tests.utils_test import extract_deps
from tests.utils_test import load_lock
from tests.utils_test import run
from tests.utils_test import work_in_directory
from uv_to_pipfile.uv_to_pipfile2 import main

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="pipenv is slow on Windows")


@pytest.fixture(autouse=True)
def _own_virtualenvs(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("WORKON_HOME", str(tmp_path_factory.mktemp("virtualenvs")))
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)


def test_matches_pipenv(tmp_path: Path) -> None:
    source = Path(__file__).parent / "test_files" / "variation1" / "pyproject.toml"
    text = source.read_text(encoding="utf-8").replace(">=3.12", f"=={PYTHON}.*")
    (tmp_path / "pyproject.toml").write_text(text, encoding="utf-8")
    with work_in_directory(str(tmp_path)):
        original = extract_deps("pyproject.toml")
        run("uv", "lock", f"--python={sys.executable}")
        assert main([f"--python={PYTHON}"]) == 0
        generated = load_lock("Pipfile.lock")
        # This fails when the hash is wrong. Then `pipenv install` would empty the lock file.
        run("pipenv", "verify")

    # develop leaves out the packages that default has. pipenv lists them in both.
    develop = {k: v for k, v in original["develop"].items() if k not in original["default"]}
    # uv lists colorama, which only Windows needs.
    generated["develop"].pop("colorama", None)
    for expected, actual in (
        (original["default"], generated["default"]),
        (develop, generated["develop"]),
    ):
        assert expected.keys() == actual.keys()
        for key, package in expected.items():
            assert set(actual[key].pop("hashes", [])) <= set(package.pop("hashes", []))
            for entry in (package, actual[key]):
                entry.pop("markers", None)
                entry.pop("index", None)
            assert package == actual[key]
