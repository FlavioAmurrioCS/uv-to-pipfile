"""Test the console script, which is `uv_to_pipfile2.main`."""

from __future__ import annotations

import subprocess
import sys
from importlib.metadata import version
from typing import TYPE_CHECKING

import pytest

from tests.utils_test import PYTHON
from tests.utils_test import load_lock
from tests.utils_test import run
from uv_to_pipfile.uv_to_pipfile2 import main
from uv_to_pipfile.uv_to_pipfile2 import parse_requirements_lines

if TYPE_CHECKING:
    from pathlib import Path

PYPROJECT = """
[project]
name = "demo"
version = "1.0.0"
requires-python = ">=3.11"
dependencies = []

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"
"""


def test_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as error:
        main(["--version"])
    assert error.value.code == 0
    assert capsys.readouterr().out.split()[-1] == version("uv-to-pipfile")


def test_python_m() -> None:
    cmd = (sys.executable, "-m", "uv_to_pipfile", "--help")
    result = subprocess.run(cmd, check=True, capture_output=True, text=True)  # noqa: S603
    assert "--uv-lock" in result.stdout


def test_requirements() -> None:
    lines = [
        "-i https://example.com/simple\n",
        "# a comment\n",
        "\n",
        "certifi==2026.1.4 ; python_version >= '3.11' \\\n",
        "    --hash=sha256:aa \\\n",
        "    --hash=sha256:bb\n",
        "requests @ git+https://github.com/psf/requests@abc123\n",
        "idna==3.11 \\\n",
        "    --hash=sha256:cc\n",
    ]
    packages, index = parse_requirements_lines(lines)
    assert index == "https://example.com/simple"
    assert {name.strip(): package for name, package in packages.items()} == {
        "certifi": {
            "hashes": ["sha256:aa", "sha256:bb"],
            "version": "==2026.1.4",
            "markers": "python_version >= '3.11'",
        },
        "requests": {"git": "https://github.com/psf/requests", "ref": "abc123"},
        "idna": {"hashes": ["sha256:cc"], "version": "==3.11"},
    }


def test_requirements_with_extras() -> None:
    lines = [
        "requests[security]==2.32.0 \\\n",
        "    --hash=sha256:aa \\\n",
        "    --hash=sha256:bb\n",
        "pytest[dev] @ https://example.com/pytest-8.3.3-py3-none-any.whl \\\n",
        "    --hash=sha256:cc\n",
        "foo[bar,baz] @ git+https://github.com/example/foo@abc123\n",
    ]
    packages, _index = parse_requirements_lines(lines)
    assert packages["requests"] == {
        "hashes": ["sha256:aa", "sha256:bb"],
        "version": "==2.32.0",
        "extras": ["security"],
    }
    assert packages["pytest"] == {
        "file": "https://example.com/pytest-8.3.3-py3-none-any.whl",
        "hashes": ["sha256:cc"],
        "extras": ["dev"],
    }
    assert packages["foo"] == {
        "git": "https://github.com/example/foo",
        "ref": "abc123",
        "extras": ["bar", "baz"],
    }


def test_writes_the_files(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(PYPROJECT, encoding="utf-8")
    run("uv", "lock", f"--python={PYTHON}", cwd=str(tmp_path))
    args = [f"--uv-lock={tmp_path / 'uv.lock'}", f"--python={PYTHON}"]
    assert main([*args, "--index-url=https://example.com/simple"]) == 0
    lock = load_lock(str(tmp_path / "Pipfile.lock"))
    assert lock["_meta"]["requires"] == {"python_version": PYTHON}
    assert lock["_meta"]["sources"][0]["url"] == "https://example.com/simple"
    assert [package.get("editable") for package in lock["default"].values()] == [True]
    assert lock["develop"] == {}
    assert PYTHON in (tmp_path / "Pipfile").read_text(encoding="utf-8")


def test_project_name_comes_from_the_lock_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "project"
    elsewhere = tmp_path / "elsewhere"
    for folder, name in ((project, "demo"), (elsewhere, "other")):
        folder.mkdir()
        text = PYPROJECT.replace('"demo"', f'"{name}"')
        (folder / "pyproject.toml").write_text(text, encoding="utf-8")
    run("uv", "lock", f"--python={PYTHON}", cwd=str(project))
    monkeypatch.chdir(elsewhere)
    assert main([f"--uv-lock={project / 'uv.lock'}", f"--python={PYTHON}"]) == 0
    assert list(load_lock(str(project / "Pipfile.lock"))["default"]) == ["demo"]
