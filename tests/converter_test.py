"""Test what the console script's converter does beyond the cases from Pipenv."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING
from typing import cast

import pytest

from tests.utils_test import PYTHON
from tests.utils_test import run
from tests.vendor.pipenv.parity.sources import Index
from tests.vendor.pipenv.parity.sources import digest
from tests.vendor.pipenv.parity.sources import project
from tests.vendor.pipenv.parity.sources import serve
from uv_to_pipfile.uv_to_pipfile2 import _marker_environments
from uv_to_pipfile.uv_to_pipfile2 import _warn_about_platforms
from uv_to_pipfile.uv_to_pipfile2 import get_python_version
from uv_to_pipfile.uv_to_pipfile2 import main
from uv_to_pipfile.uv_to_pipfile2 import parse_requirements_lines

if TYPE_CHECKING:
    from pathlib import Path

    from uv_to_pipfile.uv_to_pipfile2 import PipfileLock

FORKS = [
    "demo==1.0 ; python_full_version < '3.12'\n",
    "demo==2.0 ; python_full_version == '3.12.*'\n",
    "demo==3.0 ; python_full_version >= '3.13'\n",
]


@pytest.fixture
def index(tmp_path: Path, offline: None) -> Index:  # noqa: ARG001
    return Index(tmp_path)


def convert(folder: Path, index: Index, text: str) -> PipfileLock:
    folder.mkdir(exist_ok=True)
    text = f"""
[project]
name = "demo"
version = "1.0"
requires-python = ">=3.11"
{text}
[[tool.uv.index]]
name = "local"
url = "{index.url}"
default = true
"""
    (folder / "pyproject.toml").write_text(text, encoding="utf-8")
    run("uv", "lock", "--quiet", f"--python={PYTHON}", cwd=str(folder))
    assert main([f"--uv-lock={folder / 'uv.lock'}", f"--python={PYTHON}"]) == 0
    return cast("PipfileLock", json.loads((folder / "Pipfile.lock").read_text(encoding="utf-8")))


def test_extras_stay_in_the_section_that_asks_for_them(tmp_path: Path, index: Index) -> None:
    index.wheel("client", "1.0", requires=["proxy; extra == 'socks'"], extras=["socks"])
    index.wheel("proxy", "1.0")
    index.wheel("tool", "1.0", requires=["leaf; extra == 'fast'"], extras=["fast"])
    index.wheel("leaf", "1.0")
    lock = convert(
        tmp_path / "project",
        index,
        """
dependencies = ["client"]
[dependency-groups]
dev = ["client[socks]", "tool[fast]"]
""",
    )
    assert "extras" not in lock["default"]["client"]
    assert lock["develop"].keys() == {"proxy", "tool", "leaf"}
    assert lock["develop"]["tool"].get("extras") == ["fast"]


def test_extras_that_another_package_asks_for(tmp_path: Path, index: Index) -> None:
    index.wheel("server", "1.0", requires=["loop; extra == 'fast'"], extras=["fast"])
    index.wheel("loop", "1.0")
    index.wheel(
        "framework", "1.0", requires=["server[fast]; extra == 'standard'"], extras=["standard"]
    )
    text = 'dependencies = ["server", "framework[standard]"]'
    default = convert(tmp_path / "project", index, text)["default"]
    assert {name: package.get("extras") for name, package in default.items()} == {
        "server": ["fast"],
        "framework": ["standard"],
        "loop": None,
    }


def test_extras_of_a_package_from_a_url(tmp_path: Path, index: Index) -> None:
    wheel = index.wheel("tool", "1.0", requires=["leaf; extra == 'fast'"], extras=["fast"])
    index.wheel("leaf", "1.0")
    with serve(index.path) as server:
        url = f"{server}/tool/{wheel.name}"
        lock = convert(
            tmp_path / "project",
            index,
            f"""
dependencies = ["tool[fast]"]
[tool.uv.sources]
tool = {{ url = "{url}" }}
""",
        )
    assert lock["default"].keys() == {"tool", "leaf"}
    assert lock["default"]["tool"] == {"file": url, "hashes": [digest(wheel)], "extras": ["fast"]}


def test_workspace_without_a_project_at_its_root(tmp_path: Path, index: Index) -> None:
    index.wheel("tool", "1.0", requires=["leaf; extra == 'fast'"], extras=["fast"])
    index.wheel("leaf", "1.0")
    root = tmp_path / "workspace"
    member = root / "member"
    member.mkdir(parents=True)
    (root / "pyproject.toml").write_text(
        '[tool.uv.workspace]\nmembers = ["member"]\n'
        f'[[tool.uv.index]]\nname = "local"\nurl = "{index.url}"\ndefault = true\n',
        encoding="utf-8",
    )
    (member / "pyproject.toml").write_text(
        '[project]\nname = "member"\nversion = "1.0"\nrequires-python = ">=3.11"\n'
        'dependencies = ["tool[fast]"]\n',
        encoding="utf-8",
    )
    run("uv", "lock", "--quiet", f"--python={PYTHON}", cwd=str(root))
    assert main([f"--uv-lock={root / 'uv.lock'}", f"--python={PYTHON}"]) == 0
    lock = cast("PipfileLock", json.loads((root / "Pipfile.lock").read_text(encoding="utf-8")))
    assert lock["default"]["tool"].get("extras") == ["fast"]


def test_local_packages(tmp_path: Path, index: Index) -> None:
    folder = tmp_path / "project"
    project(folder / "libs" / "folder", "local-folder")
    wheel = index.wheel("local-wheel", "1.0")
    wheel = wheel.rename(folder / wheel.name)
    lock = convert(
        folder,
        index,
        f"""
dependencies = ["local-folder", "local-wheel"]
[tool.uv.sources]
local-folder = {{ path = "libs/folder" }}
local-wheel = {{ path = "{wheel.name}" }}
""",
    )
    assert lock["default"] == {
        "local-folder": {"file": "./libs/folder"},
        "local-wheel": {"file": f"./{wheel.name}", "hashes": [digest(wheel)]},
    }


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('[[tool.uv.index]]\nname = "internal"\n[project]\nname = "lib"\n', "lib"),
        ('[tool.poetry]\nname = "lib"\n', "lib"),
        ("[tool.poetry]\npackages = []\n", "folder"),
        ("[build-system]\nrequires = []\n", "folder"),
    ],
    ids=["index-first", "poetry", "poetry-without-name", "no-name"],
)
def test_name_of_a_local_folder(text: str, expected: str, tmp_path: Path) -> None:
    folder = tmp_path / "folder"
    folder.mkdir()
    (folder / "pyproject.toml").write_text(text, encoding="utf-8")
    for line in ("./folder\n", "-e ./folder\n"):
        assert list(parse_requirements_lines([line], str(tmp_path))[0]) == [expected]


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (
            "git+ssh://git@github.com/owner/demo@abc123",
            {"git": "ssh://git@github.com/owner/demo", "ref": "abc123"},
        ),
        (
            "git+https://github.com/owner/demo@abc123#subdirectory=libs/demo",
            {"git": "https://github.com/owner/demo", "ref": "abc123", "subdirectory": "libs/demo"},
        ),
        (
            "git+ssh://git@github.com/owner/demo",
            {"git": "ssh://git@github.com/owner/demo", "ref": ""},
        ),
    ],
    ids=["ssh", "subdirectory", "no-ref"],
)
def test_git(url: str, expected: dict[str, str]) -> None:
    packages, _ = parse_requirements_lines([f"demo @ {url}\n"])
    assert packages == {"demo": expected}


@pytest.mark.parametrize(
    ("python", "expected"),
    [("3.11", "==1.0"), ("3.12", "==2.0"), ("3.12.4", "==2.0"), ("3.13", "==3.0")],
)
def test_version_for_the_python(python: str, expected: str) -> None:
    packages, _ = parse_requirements_lines(FORKS, python_version=python)
    assert packages["demo"].get("version") == expected


def test_version_for_another_platform() -> None:
    """Choose by the Python version even when this platform doesn't need the package."""
    lines = [
        "demo==1.0 ; python_full_version < '3.13' and sys_platform == 'win32'\n",
        "demo==2.0 ; python_full_version >= '3.13' and sys_platform == 'win32'\n",
    ]
    packages, _ = parse_requirements_lines(lines, python_version="3.12")
    assert packages["demo"].get("version") == "==1.0"


def test_warns_about_versions_for_different_platforms(caplog: pytest.LogCaptureFixture) -> None:
    _warn_about_platforms.cache_clear()
    lines = ["demo==1.0 ; sys_platform == 'win32'\n", "demo==2.0 ; sys_platform != 'win32'\n"]
    for _ in range(2):
        parse_requirements_lines(lines)
    assert len(caplog.records) == 1
    assert "several versions of demo" in caplog.text


@pytest.mark.parametrize("python", [None, "unknown"], ids=["none", "unknown"])
def test_marker_environment_falls_back_to_this_python(python: str | None) -> None:
    assert _marker_environments(python)[0]["python_version"] == PYTHON


def test_index_without_credentials() -> None:
    lines = [
        "--index-url https://user:secret@example.com:8080/simple\n",
        "--extra-index-url https://other.example.com/simple\n",
        "\n",
        "demo==1.0\n",
    ]
    packages, index = parse_requirements_lines(lines)
    assert index == "https://example.com:8080/simple"
    assert packages == {"demo": {"hashes": [], "version": "==1.0"}}


@pytest.mark.usefixtures("offline")
@pytest.mark.parametrize(
    ("locked", "expected"),
    [
        (
            "https://${USER}:${PASS}@example.com/simple/",
            "https://${USER}:${PASS}@example.com/simple/",
        ),
        ("https://${USER}:${PASS}@old.example.com/simple", "https://example.com/simple"),
    ],
    ids=["same-index", "another-index"],
)
def test_credentials_in_the_lock_file(locked: str, expected: str, tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "demo"\nversion = "1.0"\nrequires-python = ">=3.11"\n'
        '[[tool.uv.index]]\nurl = "https://me:secret@example.com/simple"\ndefault = true\n',
        encoding="utf-8",
    )
    path = tmp_path / "Pipfile.lock"
    path.write_text(json.dumps({"_meta": {"sources": [{"url": locked}]}}), encoding="utf-8")
    run("uv", "lock", "--quiet", f"--python={PYTHON}", cwd=str(tmp_path))
    assert main([f"--uv-lock={tmp_path / 'uv.lock'}", f"--python={PYTHON}"]) == 0
    lock = cast("PipfileLock", json.loads(path.read_text(encoding="utf-8")))
    assert lock["_meta"]["sources"][0]["url"] == expected


@pytest.mark.usefixtures("offline")
def test_default_index_does_not_override_the_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PIP_INDEX_URL", "https://mirror.example.com/simple")
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "demo"\nversion = "1.0"\nrequires-python = ">=3.11"\n',
        encoding="utf-8",
    )
    run("uv", "lock", "--quiet", f"--python={PYTHON}", cwd=str(tmp_path))
    assert main([f"--uv-lock={tmp_path / 'uv.lock'}", f"--python={PYTHON}"]) == 0
    lock = cast("PipfileLock", json.loads((tmp_path / "Pipfile.lock").read_text(encoding="utf-8")))
    assert lock["_meta"]["sources"][0]["url"] == "https://mirror.example.com/simple"


@pytest.mark.parametrize(
    ("names", "expected"),
    [
        (["Pipfile.lock", "Pipfile", ".python-version"], "3.11"),
        (["Pipfile", ".python-version"], "3.12"),
        ([".python-version"], "3.13"),
        ([], None),
    ],
    ids=["lock", "pipfile", "python-version", "none"],
)
def test_python_version_from_files(names: list[str], expected: str | None, tmp_path: Path) -> None:
    """Use the first of the files that is there, in the order that the README gives."""
    texts = {
        "Pipfile.lock": json.dumps({"_meta": {"requires": {"python_version": "3.11"}}}),
        "Pipfile": '[requires]\npython_version = "3.12"\n',
        ".python-version": "3.13\n",
    }
    for name in names:
        (tmp_path / name).write_text(texts[name], encoding="utf-8")
    assert get_python_version(str(tmp_path)) == expected
