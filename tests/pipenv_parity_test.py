"""Run the lock file cases from Pipenv against the console script's converter.

`tests/vendor/README.md` says where the cases come from. Each one builds a small package index
and lists the entries it expects in `Pipfile.lock`, so nothing here needs the network.
"""

from __future__ import annotations

import json
import tomllib
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING
from typing import NamedTuple
from typing import TypedDict
from typing import cast
from urllib.parse import urlsplit
from urllib.request import url2pathname

import pytest
from packaging.markers import Marker

from tests.utils_test import PYTHON
from tests.utils_test import run
from tests.vendor.pipenv.parity import cases_artifacts
from tests.vendor.pipenv.parity import cases_markers
from tests.vendor.pipenv.parity import cases_policy
from tests.vendor.pipenv.parity import cases_search
from tests.vendor.pipenv.parity.contract import select
from tests.vendor.pipenv.parity.sources import serve
from tests.vendor.pipenv.parity.targets import HOST
from tests.vendor.pipenv.parity.targets import TARGETS
from uv_to_pipfile.uv_to_pipfile2 import main
from uv_to_pipfile.uv_to_pipfile2 import parse_requirements_lines

if TYPE_CHECKING:
    from collections.abc import Iterator

    from tests.vendor.pipenv.parity.contract import Builder
    from tests.vendor.pipenv.parity.contract import Case
    from tests.vendor.pipenv.parity.contract import Pin

ISSUES = "https://github.com/FlavioAmurrioCS/uv-to-pipfile/issues"
BUILDERS = {
    builder.id: builder
    for builder in select(
        (
            *cases_search.CASES,
            *cases_markers.CASES,
            *cases_artifacts.CASES,
            *cases_policy.CASES,
        ),
        "extended",
    )
}
# Pipfile.lock is for one Python version, so other versions don't matter in it.
LOCK_TARGETS = [t for t in TARGETS if t.env["python_version"] == HOST.env["python_version"]]


class Gap(NamedTuple):
    """A field that the converter gets wrong in a case."""

    case: str
    field: str
    reason: str


KNOWN_GAPS = (
    Gap("direct_git", "name", f"the name ends with a space: {ISSUES}/29"),
    Gap("direct_git", "ref", f"ref includes the subdirectory: {ISSUES}/29"),
    Gap("direct_git", "subdirectory", f"subdirectory isn't a key: {ISSUES}/29"),
    Gap("extras_groups", "extras", f"extras are missing: {ISSUES}/25"),
    Gap("private_index", "index", f"packages have no index key: {ISSUES}/29"),
    Gap("private_index", "sources", f"only one index is listed: {ISSUES}/29"),
    Gap("backtracking", "sources", f"the index in uv.lock is ignored: {ISSUES}/29"),
)


class Entry(TypedDict, total=False):
    """A package in a Pipfile or a Pipfile.lock."""

    version: str
    hashes: list[str]
    index: str
    markers: str
    extras: list[str]
    git: str
    ref: str
    subdirectory: str
    path: str
    file: str
    editable: bool


class Source(TypedDict):
    name: str
    url: str


class Result(NamedTuple):
    case: Case
    project: Path
    declared: list[Source]
    sources: list[Source]
    packages: dict[str, dict[str, Entry]]


@pytest.fixture(autouse=True)
def _offline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the user's indexes and cache out, and let uv reach only this machine."""
    for name in ("PIP_INDEX_URL", "UV_INDEX_URL", "UV_DEFAULT_INDEX", "UV_INDEX"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("UV_EXTRA_INDEX_URL", raising=False)
    monkeypatch.setenv("UV_CACHE_DIR", str(tmp_path / "cache"))
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        for variable in (name, name.lower()):
            monkeypatch.setenv(variable, "http://127.0.0.1:1")
    for variable in ("NO_PROXY", "no_proxy"):
        monkeypatch.setenv(variable, "127.0.0.1")


def _requirement(name: str, entry: Entry) -> str:
    extras = f"[{','.join(entry['extras'])}]" if "extras" in entry else ""
    markers = f"; {entry['markers']}" if "markers" in entry else ""
    return f"{name}{extras}{entry.get('version', '').removeprefix('*')}{markers}"


def _uv_source(entry: Entry) -> dict[str, str | bool]:
    if "git" in entry:
        return {
            "git": entry["git"],
            "rev": entry["ref"],
            "subdirectory": entry["subdirectory"],
        }
    if "file" in entry:
        return {"url": entry["file"]}
    if "path" in entry:
        return {"path": entry["path"], "editable": entry.get("editable", False)}
    if "index" in entry:
        return {"index": entry["index"]}
    return {}


def _pyproject(case: Case, requires_python: str) -> str:
    """Write the case's Pipfile as a pyproject.toml. JSON strings and lists are valid TOML."""
    manifest = tomllib.loads(case.manifest)
    declared = cast("list[Source]", manifest.pop("source"))
    groups: dict[str, list[str]] = {}
    uv_sources: dict[str, dict[str, str | bool]] = {}
    for section, packages in cast("dict[str, dict[str, str | Entry]]", manifest).items():
        groups[section] = []
        for name, value in packages.items():
            entry: Entry = {"version": value} if isinstance(value, str) else value
            groups[section].append(_requirement(name, entry))
            if uv_source := _uv_source(entry):
                uv_sources[name] = uv_source

    lines = [
        "[project]",
        'name = "demo"',
        'version = "1.0"',
        f"requires-python = {json.dumps(requires_python)}",
        f"dependencies = {json.dumps(groups.pop('packages'))}",
        "[dependency-groups]",
        *(
            f"{section.removesuffix('-packages')} = {json.dumps(requirements)}"
            for section, requirements in groups.items()
        ),
        "[tool.uv]",
        f'prerelease = "{"allow" if "--pre" in case.args else "if-necessary-or-explicit"}"',
    ]
    for name, uv_source in uv_sources.items():
        lines.append(f"[tool.uv.sources.{name}]")
        lines.extend(f"{key} = {json.dumps(value)}" for key, value in uv_source.items())
    for number, source in enumerate(declared):
        lines += [
            "[[tool.uv.index]]",
            f"name = {json.dumps(source['name'])}",
            f"url = {json.dumps(source['url'])}",
            # Pipenv takes a package from the first source unless the package names another.
            "default = true" if number == 0 else "explicit = true",
        ]
    return "\n".join(lines) + "\n"


def _serve_wheels(case: Case, files: str, url: str) -> Case:
    """Point direct wheels at the server, because uv refuses `file://` URLs for them."""
    manifest = case.manifest
    pins: list[Pin] = []
    for pin in case.pins:
        if pin.file is None:
            pins.append(pin)
            continue
        served = pin.file.replace(files, url)
        manifest = manifest.replace(pin.file, served)
        pins.append(replace(pin, file=served))
    return replace(case, manifest=manifest, pins=tuple(pins))


def _convert(builder: Builder, tmp_path: Path, requires_python: str) -> Result:
    """Lock a case with uv, and convert the result."""
    root = tmp_path / "sources"
    project = tmp_path / "project"
    project.mkdir()
    case = builder(root)
    if case.failure is not None:
        pytest.skip("expects locking to fail, which tests the resolver")
    with serve(root) as url:
        case = _serve_wheels(case, root.as_uri(), url)
        text = _pyproject(case, requires_python)
        (project / "pyproject.toml").write_text(text, encoding="utf-8")
        run("uv", "lock", "--quiet", f"--python={PYTHON}", cwd=str(project))
        assert main([f"--uv-lock={project / 'uv.lock'}", f"--python={PYTHON}"]) == 0
    lock = json.loads((project / "Pipfile.lock").read_text(encoding="utf-8"))
    meta = cast("dict[str, list[Source]]", lock.pop("_meta"))
    declared = cast("list[Source]", tomllib.loads(case.manifest)["source"])
    return Result(
        case, project, declared, meta["sources"], cast("dict[str, dict[str, Entry]]", lock)
    )


def _active(markers: str | None) -> list[bool]:
    """Say where a marker holds. The first target is the host."""
    return [
        markers is None or Marker(markers).evaluate(dict(target.env)) for target in LOCK_TARGETS
    ]


def _find(result: Result, category: str, name: str) -> tuple[str, Entry] | None:
    """Find a package that the lock file installs on the host.

    uv locks for every platform, so packages for other platforms are in there too.
    """
    # Every group ends up in develop, without the packages that default already has.
    sections = ("default",) if category == "default" else ("develop", "default")
    for section in sections:
        for key, entry in result.packages[section].items():
            if key.strip() == name and _active(entry.get("markers"))[0]:
                return key, entry
    return None


def _location(value: str, project: Path) -> Path:
    if value.startswith("file:"):
        value = url2pathname(urlsplit(value).path)
    return (project / value).resolve()


def _compare(result: Result, pin: Pin, key: str, entry: Entry) -> Iterator[tuple[str, object]]:
    """Yield the fields that differ from the pin, with what the lock file has."""
    if key != pin.name:
        yield "name", key
    if pin.hashes is not None and sorted(pin.hashes) != sorted(entry.get("hashes", [])):
        yield "hashes", entry.get("hashes")
    # Unlike the other fields, extras are wrong when the pin has none.
    if sorted(pin.extras or ()) != sorted(entry.get("extras", [])):
        yield "extras", entry.get("extras")
    if pin.markers is not None and _active(pin.markers) != _active(entry.get("markers")):
        yield "markers", entry.get("markers")
    if pin.editable is not None and pin.editable != entry.get("editable", False):
        yield "editable", entry.get("editable")
    if pin.path is not None:
        path = entry.get("path") or entry.get("file")
        if path is None or _location(path, result.project) != Path(pin.path).resolve():
            yield "path", path
    # With one source, a package doesn't have to name it.
    only_source = result.declared[0]["name"] if len(result.declared) == 1 else None
    exact = (
        ("version", pin.version and f"=={pin.version}", entry.get("version")),
        ("index", pin.index, entry.get("index", only_source)),
        ("git", pin.git, entry.get("git")),
        ("ref", pin.ref, entry.get("ref")),
        ("subdirectory", pin.subdirectory, entry.get("subdirectory")),
        ("file", pin.file, entry.get("file")),
    )
    for field, expected, actual in exact:
        if expected is not None and expected != actual:
            yield field, actual


def _differences(result: Result) -> dict[str, list[str]]:
    """List what differs from the case, by field."""
    found: dict[str, list[str]] = {}
    for pin in result.case.pins:
        match = _find(result, pin.category, pin.name)
        if match is None:
            found.setdefault("missing", []).append(f"{pin.category}/{pin.name}")
            continue
        for field, actual in _compare(result, pin, *match):
            found.setdefault(field, []).append(f"{actual!r} instead of {pin}")
    for category, name in result.case.forbidden:
        if _find(result, category, name):
            found.setdefault("forbidden", []).append(f"{category}/{name}")
    names = {pin.name for pin in result.case.pins}
    for section, packages in result.packages.items():
        for key, entry in packages.items():
            if key.strip() not in names and _active(entry.get("markers"))[0]:
                found.setdefault("unexpected", []).append(f"{section}/{key}")
    urls = [source["url"].rstrip("/") for source in result.sources]
    if urls != [source["url"].rstrip("/") for source in result.declared]:
        found["sources"] = urls
    return found


@pytest.mark.parametrize("case", BUILDERS)
def test_lock(case: str, tmp_path: Path) -> None:
    """Check everything except the known gaps, so that they don't hide other differences."""
    differences = _differences(_convert(BUILDERS[case], tmp_path, f"=={PYTHON}.*"))
    # The index is wrong in every case, so KNOWN_GAPS has it for one of them.
    known = {"sources"} | {gap.field for gap in KNOWN_GAPS if gap.case == case}
    assert {k: v for k, v in differences.items() if k not in known} == {}


@pytest.mark.parametrize(
    ("case", "field"),
    [
        pytest.param(
            gap.case,
            gap.field,
            id=f"{gap.case}-{gap.field}",
            marks=pytest.mark.xfail(raises=AssertionError, reason=gap.reason),
        )
        for gap in KNOWN_GAPS
    ],
)
def test_known_gap(case: str, field: str, tmp_path: Path) -> None:
    """Fail when a gap is fixed, so that its line in KNOWN_GAPS goes away."""
    differences = _differences(_convert(BUILDERS[case], tmp_path, f"=={PYTHON}.*"))
    assert differences.get(field, []) == []


@pytest.mark.xfail(
    # Newer versions need the last package that uv lists, which is the one that is kept.
    tuple(map(int, PYTHON.split("."))) < (3, 13),
    raises=AssertionError,
    reason=f"only the last of several versions is kept: {ISSUES}/29",
)
def test_several_versions(tmp_path: Path) -> None:
    """Lock for a range of Python versions, which need different versions of a package."""
    differences = _differences(_convert(BUILDERS["python_platform"], tmp_path, ">=3.11"))
    differences.pop("sources", None)
    assert differences == {}


@pytest.mark.xfail(raises=AssertionError, reason=f"the URL is cut at the first @: {ISSUES}/29")
def test_git_over_ssh() -> None:
    packages, _ = parse_requirements_lines(["demo @ git+ssh://git@github.com/owner/demo@abc123\n"])
    assert list(packages.values()) == [{"git": "ssh://git@github.com/owner/demo", "ref": "abc123"}]
