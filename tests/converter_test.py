"""Test what the console script's converter does beyond the cases from Pipenv."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING
from typing import cast

import pytest
from packaging.markers import default_environment
from pipenv.project import Project

from tests.utils_test import PYTHON
from tests.utils_test import run
from tests.vendor.pipenv.parity.sources import Index
from tests.vendor.pipenv.parity.sources import digest
from tests.vendor.pipenv.parity.sources import project
from tests.vendor.pipenv.parity.sources import serve
from uv_to_pipfile.uv_to_pipfile2 import PLATFORMS
from uv_to_pipfile.uv_to_pipfile2 import _add_login
from uv_to_pipfile.uv_to_pipfile2 import _marker_environments
from uv_to_pipfile.uv_to_pipfile2 import _pipfile_hash
from uv_to_pipfile.uv_to_pipfile2 import _warn_about_passwords
from uv_to_pipfile.uv_to_pipfile2 import _warn_about_platforms
from uv_to_pipfile.uv_to_pipfile2 import _without_secrets
from uv_to_pipfile.uv_to_pipfile2 import get_index_url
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


@pytest.mark.parametrize(
    "dependencies", ["shared; sys_platform == 'win32'", "tool"], ids=["direct", "indirect"]
)
def test_dev_package_that_default_needs_on_another_platform(
    dependencies: str, tmp_path: Path, index: Index
) -> None:
    """Pipenv would skip the package on the other platforms if only `default` had it."""
    index.wheel("shared", "1.0")
    index.wheel("tool", "1.0", requires=["shared; sys_platform == 'win32'"])
    index.wheel("both", "1.0")
    lock = convert(
        tmp_path / "project",
        index,
        f"""
dependencies = ["{dependencies}", "both"]
[dependency-groups]
dev = ["shared", "both"]
""",
    )
    assert lock["default"]["shared"].get("markers") == "sys_platform == 'win32'"
    assert lock["develop"].keys() == {"shared"}
    assert "markers" not in lock["develop"]["shared"]


@pytest.mark.parametrize(
    ("args", "editable"),
    [
        ([], {"demo", "helper"}),
        (["--no-editable"], set[str]()),
        (["--no-editable-package=demo"], {"helper"}),
        (["--no-editable-package", "demo", "--no-editable-package", "helper"], set[str]()),
    ],
    ids=["none", "all", "one", "two"],
)
def test_no_editable(args: list[str], editable: set[str], tmp_path: Path, index: Index) -> None:
    """The project is in both exports, so the option has to change both."""
    folder = tmp_path / "project"
    (folder / "helper").mkdir(parents=True)
    build = '[build-system]\nrequires = ["setuptools"]\nbuild-backend = "setuptools.build_meta"\n'
    (folder / "helper" / "pyproject.toml").write_text(
        f'[project]\nname = "helper"\nversion = "1.0"\n{build}', encoding="utf-8"
    )
    index.wheel("tool", "1.0")
    convert(
        folder,
        index,
        f"""
dependencies = ["helper"]
[dependency-groups]
dev = ["tool"]
[tool.uv.sources]
helper = {{ path = "helper", editable = true }}
{build}""",
    )
    assert main([f"--uv-lock={folder / 'uv.lock'}", f"--python={PYTHON}", *args]) == 0
    lock = cast("PipfileLock", json.loads((folder / "Pipfile.lock").read_text(encoding="utf-8")))
    assert lock["default"].keys() == {"demo", "helper"}
    assert {
        name for name, package in lock["default"].items() if package.get("editable")
    } == editable
    assert lock["develop"].keys() == {"tool"}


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


@pytest.mark.parametrize("host", ["linux", "darwin", "win32"])
@pytest.mark.parametrize(
    ("target", "expected"),
    [("linux", ["==1.0", "==4.0"]), ("darwin", ["==2.0", "==5.0"]), ("win32", ["==3.0", "==4.0"])],
)
def test_platform_gives_the_same_result_on_every_computer(
    host: str,
    target: str,
    expected: list[str],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(
        "packaging.markers.default_environment",
        lambda: {**default_environment(), **PLATFORMS[host], "platform_machine": "riscv64"},
    )
    lines = [
        "system==1.0 ; sys_platform == 'linux'\n",
        "system==2.0 ; sys_platform == 'darwin'\n",
        "system==3.0 ; sys_platform == 'win32'\n",
        "processor==4.0 ; platform_machine == 'x86_64' or platform_machine == 'AMD64'\n",
        "processor==5.0 ; platform_machine == 'arm64'\n",
        "processor==6.0 ; platform_machine == 'riscv64'\n",
    ]
    packages, _ = parse_requirements_lines(lines, target=target)
    assert [package.get("version") for package in packages.values()] == expected
    assert not caplog.records


def test_platform_option(tmp_path: Path, index: Index) -> None:
    for number in ("1.0", "2.0", "3.0"):
        index.wheel("forked", number)
    text = """
dependencies = [
  "forked==1.0; sys_platform == 'linux'",
  "forked==2.0; sys_platform == 'darwin'",
  "forked==3.0; sys_platform == 'win32'",
]
"""
    folder = tmp_path / "project"
    convert(folder, index, text)
    for name, expected in (("linux", "==1.0"), ("darwin", "==2.0"), ("win32", "==3.0")):
        args = [f"--uv-lock={folder / 'uv.lock'}", f"--python={PYTHON}", f"--platform={name}"]
        assert main(args) == 0
        lock = cast(
            "PipfileLock", json.loads((folder / "Pipfile.lock").read_text(encoding="utf-8"))
        )
        assert lock["default"]["forked"].get("version") == expected


def test_warns_about_versions_for_different_platforms(caplog: pytest.LogCaptureFixture) -> None:
    _warn_about_platforms.cache_clear()
    lines = ["demo==1.0 ; sys_platform == 'win32'\n", "demo==2.0 ; sys_platform != 'win32'\n"]
    for _ in range(2):
        parse_requirements_lines(lines)
    assert len(caplog.records) == 1
    assert "several versions of demo" in caplog.text
    assert "--platform" in caplog.text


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
    monkeypatch.setenv("PIP_INDEX_URL", "https://bob:hunter2@mirror.example.com/simple")
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "demo"\nversion = "1.0"\nrequires-python = ">=3.11"\n',
        encoding="utf-8",
    )
    run("uv", "lock", "--quiet", f"--python={PYTHON}", cwd=str(tmp_path))
    assert main([f"--uv-lock={tmp_path / 'uv.lock'}", f"--python={PYTHON}"]) == 0
    lock = cast("PipfileLock", json.loads((tmp_path / "Pipfile.lock").read_text(encoding="utf-8")))
    assert lock["_meta"]["sources"][0]["url"] == "https://mirror.example.com/simple"
    assert "hunter2" not in (tmp_path / "Pipfile").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("names", "expected"),
    [
        (["Pipfile", "Pipfile.lock", ".python-version"], "3.12"),
        (["Pipfile.lock", ".python-version"], "3.11"),
        ([".python-version"], "3.13"),
        ([], None),
    ],
    ids=["pipfile", "lock", "python-version", "none"],
)
def test_python_version_from_files(names: list[str], expected: str | None, tmp_path: Path) -> None:
    """Use the first of the files that is there, in the order that the README gives."""
    texts = {
        "Pipfile.lock": json.dumps({"_meta": {"requires": {"python_version": "3.11"}}}),
        "Pipfile": '[requires]\npython_version = "3.12"  # a comment\n',
        ".python-version": "3.13\n",
    }
    for name in names:
        (tmp_path / name).write_text(texts[name], encoding="utf-8")
    assert get_python_version(str(tmp_path)) == expected


EDITABLE = """\
# Our packages
[[source]]
name = "artifactory"
url = "https://${USER}:${PASS}@example.com/simple"
verify_ssl = false

[packages]
Demo_App = {path = ".", editable = true}

[dev-packages]
Demo_App = {path = ".", editable = true, extras = ["dev"]}

[docs]
Sphinx = "*"

[scripts]
test = "pytest"

[requires]
python_version = '3.0'  # Jenkins has this one
"""


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (None, f'{{source}}[requires]\npython_version = "{PYTHON}"\n'),
        (
            '[requires]\npython_version = "3.0"\n',
            f'{{source}}[requires]\npython_version = "{PYTHON}"\n',
        ),
        (
            '[requires]\r\npython_full_version = "3.0.1"\r\n',
            '{source}[requires]\r\npython_full_version = "3.0.1"\r\n',
        ),
        ("", "{source}"),
        (EDITABLE, EDITABLE.replace("3.0", PYTHON)),
    ],
    ids=["missing", "python-only", "full-version", "empty", "editable"],
)
def test_pipfile(
    before: str | None, after: str, tmp_path: Path, index: Index, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep what is in the Pipfile, and write the hash that Pipenv calculates for it."""
    folder = tmp_path / "project"
    folder.mkdir()
    pipfile = folder / "Pipfile"
    if before is not None:
        pipfile.write_text(before, encoding="utf-8", newline="")
    lock = convert(folder, index, "dependencies = []")
    source = f'[[source]]\nname = "pypi"\nurl = "{index.url}"\nverify_ssl = true\n\n'
    if "{source}" in after:
        after = after.replace("{source}", source)
    assert pipfile.read_bytes().decode() == after

    monkeypatch.setenv("PIPENV_PIPFILE", str(pipfile))
    # The index in the settings of a computer must not change the hash.
    for setting in ("", "https://mirror.example.com/simple"):
        monkeypatch.setenv("PIPENV_TEST_INDEX", setting)
        assert Project().pipfile.calculate_hash() == lock["_meta"]["hash"]["sha256"]


@pytest.mark.parametrize(
    ("uv_url", "expected"),
    [
        ("https://me:secret@example.com/simple", "https://${USER}:${PASS}@example.com/simple"),
        ("https://other.example.com/simple", "https://other.example.com/simple"),
        (None, "https://${USER}:${PASS}@example.com/simple"),
    ],
    ids=["same-index", "another-index", "not-set"],
)
@pytest.mark.usefixtures("offline")
def test_credentials_in_the_pipfile(uv_url: str | None, expected: str, tmp_path: Path) -> None:
    """CI logs in with the URL in Pipfile.lock, so it has to survive deleting that file."""
    text = '[project]\nname = "demo"\nversion = "1.0"\nrequires-python = ">=3.11"\n'
    if uv_url is not None:
        text += f'[[tool.uv.index]]\nurl = "{uv_url}"\ndefault = true\n'
    (tmp_path / "pyproject.toml").write_text(text, encoding="utf-8")
    (tmp_path / "Pipfile").write_text(EDITABLE, encoding="utf-8")
    run("uv", "lock", "--quiet", f"--python={PYTHON}", cwd=str(tmp_path))
    assert main([f"--uv-lock={tmp_path / 'uv.lock'}", f"--python={PYTHON}"]) == 0
    lock = cast("PipfileLock", json.loads((tmp_path / "Pipfile.lock").read_text(encoding="utf-8")))
    assert lock["_meta"]["sources"][0]["url"] == expected


def test_edited_pipfile_wins_over_the_lock_file(tmp_path: Path) -> None:
    def index_and_python() -> tuple[str | None, str | None]:
        return get_index_url(str(tmp_path)), get_python_version(str(tmp_path))

    lock = {"requires": {"python_version": "3.11"}, "sources": [{"url": "https://old.example.com"}]}
    (tmp_path / "Pipfile.lock").write_text(json.dumps({"_meta": lock}), encoding="utf-8")
    pipfile = tmp_path / "Pipfile"
    # A short Pipfile from an earlier version has no index.
    pipfile.write_text('[requires]\npython_version = "3.12"\n', encoding="utf-8")
    assert index_and_python() == ("https://old.example.com", "3.12")
    pipfile.write_text('[[source]]\nurl = "https://new.example.com"\n', encoding="utf-8")
    assert index_and_python() == ("https://new.example.com", "3.11")


def test_pipfile_with_a_byte_order_mark(tmp_path: Path, index: Index) -> None:
    folder = tmp_path / "project"
    folder.mkdir()
    text = f'[requires]\npython_version = "{PYTHON}"\n'
    (folder / "Pipfile").write_text(text, encoding="utf-8-sig")
    assert get_python_version(str(folder)) == PYTHON
    convert(folder, index, "dependencies = []")


def test_warns_about_names_for_older_pipenv(caplog: pytest.LogCaptureFixture) -> None:
    _pipfile_hash('source = []\n[packages]\ndemo-app = "*"\n[docs]\nsphinx = "*"\n')
    assert not caplog.records
    _pipfile_hash('source = []\n[packages]\nDemo_App = "*"\n[docs]\nSphinx = "*"\n')
    assert "rename Demo_App to demo-app, Sphinx to sphinx" in caplog.text


@pytest.mark.parametrize(
    ("login", "kept"),
    [
        ("${USER}:${PASS}@", True),
        ("$USER:$PASS@", True),
        ("bob:${PASS}@", True),
        ("${TOKEN}@", True),
        ("", True),
        ("bob:hunter2@", False),
        ("${USER}:hunter2@", False),
        ("bob:hunter2${PASS}@", False),
        ("hunter2@", False),
        ("hunter2:@", False),
    ],
)
def test_only_variables_are_kept_in_the_index_url(login: str, *, kept: bool) -> None:
    url = f"https://{login}example.com/simple"
    assert _without_secrets(url) == (url if kept else "https://example.com/simple")


@pytest.mark.parametrize("source", ["Pipfile", "Pipfile.lock", "--index-url"])
@pytest.mark.usefixtures("offline")
def test_old_password_is_not_copied(
    source: str, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Older lock files can have a password that came from PIP_INDEX_URL."""
    url = "https://bob:hunter2@example.com/simple"
    text = '[project]\nname = "demo"\nversion = "1.0"\nrequires-python = ">=3.11"\n'
    (tmp_path / "pyproject.toml").write_text(text, encoding="utf-8")
    args = [f"--uv-lock={tmp_path / 'uv.lock'}", f"--python={PYTHON}"]
    if source == "Pipfile":
        (tmp_path / source).write_text(f'[[source]]\nurl = "{url}"\n', encoding="utf-8")
    elif source == "Pipfile.lock":
        meta = {"_meta": {"sources": [{"url": url}]}}
        (tmp_path / source).write_text(json.dumps(meta), encoding="utf-8")
    else:
        args.append(f"--index-url={url}")
    run("uv", "lock", "--quiet", f"--python={PYTHON}", cwd=str(tmp_path))
    assert main(args) == 0
    lock = (tmp_path / "Pipfile.lock").read_text(encoding="utf-8")
    assert "https://example.com/simple" in lock
    assert "hunter2" not in lock + caplog.text
    # The command doesn't change a URL that is already in the Pipfile, so it warns.
    assert ("hunter2" in (tmp_path / "Pipfile").read_text(encoding="utf-8")) == (
        source == "Pipfile"
    )
    warning = "--index-url has a password" if source == "--index-url" else "had a password"
    assert warning in caplog.text


@pytest.mark.parametrize(
    ("setting", "warns"),
    [
        ("PIP_INDEX_URL=https://bob:hunter2@example.com/simple", True),
        ("UV_INDEX_URL=https://bob:hunter2@example.com/simple/", True),
        ("UV_DEFAULT_INDEX=https://bob:hunter2@example.com/simple", True),
        ("UV_DEFAULT_INDEX=work=https://bob:hunter2@example.com/simple", True),
        ("PIP_INDEX_URL=https://example.com/simple", False),
        ("PIP_INDEX_URL=https://bob@example.com/simple", False),
        ("PIP_INDEX_URL=https://bob:${PASS}@example.com/simple", False),
    ],
)
@pytest.mark.usefixtures("offline")
def test_warns_about_a_password_in_a_variable(
    setting: str,
    *,
    warns: bool,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A new project has no Pipfile.lock, so the URL comes from the variable."""
    variable, _, value = setting.partition("=")
    monkeypatch.setenv(variable, value)
    text = '[project]\nname = "demo"\nversion = "1.0"\nrequires-python = ">=3.11"\n'
    (tmp_path / "pyproject.toml").write_text(text, encoding="utf-8")
    run("uv", "lock", "--quiet", f"--python={PYTHON}", cwd=str(tmp_path))
    assert main([f"--uv-lock={tmp_path / 'uv.lock'}", f"--python={PYTHON}"]) == 0
    files = [(tmp_path / name).read_text(encoding="utf-8") for name in ("Pipfile", "Pipfile.lock")]
    assert all("https://example.com/simple" in file for file in files)
    assert "hunter2" not in "".join([*files, caplog.text])
    assert caplog.text.count(f"{variable} has a password") == int(warns)


def test_no_warning_about_an_index_that_is_not_used(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("PIP_INDEX_URL", "https://bob:hunter2@example.com/simple")
    _warn_about_passwords(None, "https://other.example.com/simple")
    assert "PIP_INDEX_URL" not in caplog.text


LOGIN = "https://${USER}:${PASS}@example.com/simple"


@pytest.mark.parametrize(
    ("pipfile", "locked", "expected"),
    [
        (["https://pypi.org/simple", LOGIN], "https://pypi.org/simple", LOGIN),
        (["https://pypi.org/simple", LOGIN], LOGIN, LOGIN),
        (["https://example.com/simple"], LOGIN, LOGIN),
        ([LOGIN], "https://example.com/simple", LOGIN),
        (["https://bob:hunter2@example.com/simple"], LOGIN, LOGIN),
        ([LOGIN.replace("example", "other")], LOGIN.replace("example", "old"), None),
    ],
    ids=["second", "second-and-lock", "only-lock", "first", "password-first", "other-indexes"],
)
@pytest.mark.usefixtures("offline")
def test_login_from_any_source(
    pipfile: list[str], locked: str, expected: str | None, tmp_path: Path
) -> None:
    text = '[project]\nname = "demo"\nversion = "1.0"\nrequires-python = ">=3.11"\n'
    text += '[[tool.uv.index]]\nurl = "https://example.com/simple"\ndefault = true\n'
    (tmp_path / "pyproject.toml").write_text(text, encoding="utf-8")
    sources = "".join(f'[[source]]\nname = "s{i}"\nurl = "{u}"\n' for i, u in enumerate(pipfile))
    (tmp_path / "Pipfile").write_text(sources, encoding="utf-8")
    meta = {"_meta": {"sources": [{"url": locked}]}}
    (tmp_path / "Pipfile.lock").write_text(json.dumps(meta), encoding="utf-8")
    run("uv", "lock", "--quiet", f"--python={PYTHON}", cwd=str(tmp_path))
    assert main([f"--uv-lock={tmp_path / 'uv.lock'}", f"--python={PYTHON}"]) == 0
    lock = cast("PipfileLock", json.loads((tmp_path / "Pipfile.lock").read_text(encoding="utf-8")))
    assert lock["_meta"]["sources"][0]["url"] == (expected or "https://example.com/simple")


@pytest.mark.parametrize(("user", "kept"), [("oauth2accesstoken", False), ("${INDEX_USER}", True)])
def test_user_name_without_a_password(
    user: str, *, kept: bool, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    url = f"https://{user}@example.com/simple"
    (tmp_path / "Pipfile").write_text(f'[[source]]\nurl = "{url}"\n', encoding="utf-8")
    plain = "https://example.com/simple"
    assert _add_login(str(tmp_path), plain) == (url if kept else plain)
    assert ("could be a token" in caplog.text) != kept
    assert "had a password" not in caplog.text
    assert "oauth2accesstoken" not in caplog.text
