from __future__ import annotations

import contextlib
import functools
import json
import logging
import os
import platform
import re
import subprocess
import tempfile
import tomllib
from collections import defaultdict
from importlib.metadata import version
from typing import TYPE_CHECKING
from typing import NamedTuple
from typing import cast
from urllib.parse import parse_qs
from urllib.parse import urlsplit

from packaging.markers import Marker
from packaging.requirements import InvalidRequirement
from packaging.requirements import Requirement
from packaging.utils import InvalidWheelFilename
from packaging.utils import canonicalize_name
from packaging.utils import parse_wheel_filename

if TYPE_CHECKING:
    from argparse import ArgumentParser
    from argparse import Namespace
    from collections.abc import Generator
    from collections.abc import Iterable
    from typing import Literal
    from typing import NotRequired
    from typing import Self
    from typing import TypeAlias

    from typing_extensions import TypedDict

    class _PipenvPackage(TypedDict):
        extras: NotRequired[list[str]]
        hashes: list[str]
        markers: NotRequired[str]
        version: str

    class _PipenvEditablePackage(TypedDict):
        editable: Literal[True]
        extras: NotRequired[list[str]]
        file: str
        markers: NotRequired[str]

    class _PipenvGitPackage(TypedDict):
        extras: NotRequired[list[str]]
        git: str
        markers: NotRequired[str]
        ref: str
        subdirectory: NotRequired[str]

    class _PipenvUrlPackage(TypedDict):
        extras: NotRequired[list[str]]
        file: str
        hashes: NotRequired[list[str]]
        markers: NotRequired[str]

    PipenvPackage: TypeAlias = (
        "_PipenvPackage | _PipenvEditablePackage | _PipenvGitPackage | _PipenvUrlPackage"
    )

    class _PipfileLockSource(TypedDict):
        name: str
        url: str
        verify_ssl: bool

    _PipfileLockMeta = TypedDict(
        "_PipfileLockMeta",
        {
            "hash": dict[Literal["sha256"], str],
            "pipfile-spec": Literal[6],
            "requires": dict[Literal["python_version"], str],
            "sources": list[_PipfileLockSource],
        },
    )

    class PipfileLock(TypedDict):
        _meta: _PipfileLockMeta
        default: dict[str, PipenvPackage]
        develop: dict[str, PipenvPackage]

    class _Named(TypedDict):
        name: NotRequired[str]

    class _Tool(TypedDict):
        poetry: NotRequired[_Named]

    class _PyProject(TypedDict):
        project: NotRequired[_Named]
        tool: NotRequired[_Tool]

    class _LockDependency(TypedDict):
        name: str
        version: NotRequired[str]
        extra: NotRequired[list[str]]

    _LockPackage = TypedDict(
        "_LockPackage",
        {
            "name": str,
            "version": NotRequired[str],
            "source": dict[str, str],
            "dependencies": NotRequired[list[_LockDependency]],
            "optional-dependencies": NotRequired[dict[str, list[_LockDependency]]],
            "dev-dependencies": NotRequired[dict[str, list[_LockDependency]]],
        },
    )


logger = logging.getLogger(__name__)

PYPI = "https://pypi.org/simple"
# What tells the platforms apart in markers.
PLATFORMS = (
    {"sys_platform": "linux", "platform_system": "Linux", "os_name": "posix"},
    {"sys_platform": "darwin", "platform_system": "Darwin", "os_name": "posix"},
    {"sys_platform": "win32", "platform_system": "Windows", "os_name": "nt"},
)


class Args(NamedTuple):
    uv_lock: str
    python: str | None
    index_url: str | None

    @staticmethod
    def parser() -> ArgumentParser:
        import argparse

        parser = argparse.ArgumentParser()
        parser.add_argument(
            "--version", action="version", version=f"%(prog)s {version('uv-to-pipfile')}"
        )
        parser.add_argument("--uv-lock", default="uv.lock")
        parser.add_argument("--python", default=None)
        parser.add_argument("--index-url", default=None)
        return parser

    @classmethod
    def _namespace_to_self(cls, namespace: Namespace) -> Self:
        return cls(**vars(namespace))

    @classmethod
    def parse_args(cls, argv: list[str] | tuple[str, ...] | None = None) -> Self:
        parser = Args.parser()
        known_args = parser.parse_args(argv)
        return cls._namespace_to_self(known_args)

    @classmethod
    def parse_known_args(
        cls, argv: list[str] | tuple[str, ...] | None = None
    ) -> tuple[Self, list[str]]:
        parser = Args.parser()
        known_args, rest = parser.parse_known_args(argv)
        return cls._namespace_to_self(known_args), rest


@contextlib.contextmanager
def chdir(path: str) -> Generator[None]:
    original = os.getcwd()
    try:
        os.chdir(path)
        yield
    finally:
        os.chdir(original)


def get_python_version(cwd: str) -> str | None:
    with chdir(cwd):
        if os.path.exists("Pipfile.lock"):
            with open("Pipfile.lock") as f:
                data = cast("PipfileLock", json.load(f))
                return data["_meta"]["requires"]["python_version"]
        if os.path.exists("Pipfile"):
            with open("Pipfile") as f:
                for line in f:
                    if line.startswith("python_version"):
                        _, _, version = line.partition("=")
                        return version.strip().strip("\"'")
        if os.path.exists(".python-version"):
            with open(".python-version") as f:
                return f.read().strip()
    return None


def get_index_url(cwd: str) -> str | None:
    with chdir(cwd):
        if os.path.exists("Pipfile.lock"):
            with open("Pipfile.lock") as f:
                data = cast("PipfileLock", json.load(f))
                sources = data["_meta"]["sources"]
                if sources:
                    return sources[0]["url"]
    return None


def parse_requirements(
    requirements_txt: str, cwd: str, python_version: str | None = None
) -> tuple[dict[str, PipenvPackage], str]:
    with open(requirements_txt) as f:
        return parse_requirements_lines(f, cwd, python_version)


def _without_credentials(url: str) -> str:
    """Drop the user and password, which uv keeps out of `uv.lock` too."""
    parts = urlsplit(url)
    return parts._replace(netloc=parts.netloc.rpartition("@")[-1]).geturl()


def _local_name(path: str, cwd: str) -> str:
    """Find the name of a local package, which `uv export` lists by its path."""
    full_path = os.path.abspath(os.path.join(cwd, path))
    name = os.path.basename(full_path)
    with contextlib.suppress(InvalidWheelFilename):
        return parse_wheel_filename(name)[0]
    pyproject_path = os.path.join(full_path, "pyproject.toml")
    if os.path.exists(pyproject_path):
        with open(pyproject_path, "rb") as f:
            pyproject = cast("_PyProject", tomllib.load(f))
        # Poetry projects can have their name in their own table.
        for table in (pyproject.get("project"), pyproject.get("tool", {}).get("poetry")):
            if table is not None and "name" in table:
                return table["name"]
    return name


def _git_package(url: str) -> _PipenvGitPackage:
    """Split `git+ssh://git@host/repo@ref#subdirectory=src`."""
    parts = urlsplit(url.removeprefix("git+"))
    # Only an @ in the path starts the ref. One before the host ends the user name.
    path, at, ref = parts.path.rpartition("@")
    if not at:
        path, ref = ref, ""
    pkg: _PipenvGitPackage = {"git": parts._replace(path=path, fragment="").geturl(), "ref": ref}
    for subdirectory in parse_qs(parts.fragment).get("subdirectory", []):
        pkg["subdirectory"] = subdirectory
    return pkg


def _parse_package(package: str, hashes: list[str], cwd: str) -> tuple[str, PipenvPackage]:
    """Convert a requirement without its markers.

    The hashes come on the lines after it, so the caller fills that list later.
    """
    if package.startswith("-e "):
        path = package.removeprefix("-e ").strip()
        return _local_name(path, cwd), {"editable": True, "file": path}
    try:
        requirement = Requirement(package)
    except InvalidRequirement:
        # The only lines without a name are paths, such as ./libs/demo.
        local: _PipenvUrlPackage = {"file": package}
        if not os.path.isdir(os.path.join(cwd, package)):
            local["hashes"] = hashes
        return _local_name(package, cwd), local

    pkg: PipenvPackage
    if requirement.url is None:
        pkg = {"hashes": hashes, "version": str(requirement.specifier)}
    elif requirement.url.startswith("git+"):
        pkg = _git_package(requirement.url)
    else:
        pkg = {"file": requirement.url, "hashes": hashes}
    if requirement.extras:
        pkg["extras"] = sorted(requirement.extras)
    return requirement.name, pkg


def _marker_environments(python_version: str | None) -> list[dict[str, str]]:
    """List the environments that the lock file is for, and this platform first."""
    host = platform.python_version()
    match = re.search(r"\d+\.\d+(\.\d+)?", python_version or "")
    full = match.group() if match else host
    minor = ".".join(full.split(".")[:2])
    if full == minor:
        full = host if host.startswith(f"{minor}.") else f"{minor}.0"
    python = {"python_version": minor, "python_full_version": full}
    return [python, *({**python, **values} for values in PLATFORMS)]


@functools.cache  # The command exports most packages twice.
def _warn_about_platforms(name: str, chosen: str) -> None:
    logger.warning(
        "uv.lock has several versions of %s for different platforms, but Pipfile.lock can only "
        "have one, so it has %s",
        name,
        chosen,
    )


def _choose(name: str, versions: list[PipenvPackage], python_version: str | None) -> PipenvPackage:
    """Choose one of the versions that uv locked for different environments.

    A Pipfile.lock has one entry for each package.
    """
    if len(versions) == 1:
        return versions[0]
    usable: list[PipenvPackage] = []
    for environment in _marker_environments(python_version):
        for pkg in versions:
            markers = pkg.get("markers")
            if pkg not in usable and (markers is None or Marker(markers).evaluate(environment)):
                usable.append(pkg)
    if len(usable) > 1:
        _warn_about_platforms(name, str(usable[0].get("version") or usable[0]))
    return usable[0] if usable else versions[-1]


def parse_requirements_lines(
    f: Iterable[str], cwd: str = ".", python_version: str | None = None
) -> tuple[dict[str, PipenvPackage], str]:
    """Parse the output of `uv export`, whose paths are relative to `cwd`."""
    versions: defaultdict[str, list[PipenvPackage]] = defaultdict(list)
    index = ""
    hashes: list[str] = []
    for _line in f:
        line = _line.strip("\n \\")
        if line.startswith("--hash="):
            hashes.append(line.removeprefix("--hash="))
            hashes.sort()
            continue
        if line.startswith(("-i ", "--index-url ")):
            index = _without_credentials(line.split(maxsplit=1)[1])
            continue
        # The other options are extra indexes, which don't fit in a Pipfile.lock.
        if not line or line.startswith(("#", "--")):
            continue

        hashes = []
        package, _, markers = line.partition(";")
        name, pkg = _parse_package(package.strip(), hashes, cwd)
        if markers:
            pkg["markers"] = markers.strip()
        versions[name].append(pkg)
    return {k: _choose(k, v, python_version) for k, v in versions.items()}, index


def _project_dependencies(
    lock: dict[str, object], packages: list[_LockPackage], *, dev: bool
) -> Iterable[_LockDependency]:
    """List what the project itself depends on."""
    roots = [
        p for p in packages if "." in (p["source"].get("virtual"), p["source"].get("editable"))
    ]
    if not roots:
        # A workspace doesn't need a project at its root. Then uv exports its members.
        members = cast("dict[str, list[str]]", lock.get("manifest", {})).get("members", [])
        roots = [p for p in packages if p["name"] in members]
    for root in roots:
        yield from root.get("dependencies", [])
        if dev:
            for table in (root.get("optional-dependencies", {}), root.get("dev-dependencies", {})):
                for dependencies in table.values():
                    yield from dependencies


def _next_dependencies(package: _LockPackage, extra: str | None) -> list[_LockDependency]:
    if extra is None:
        return package.get("dependencies", [])
    return package.get("optional-dependencies", {}).get(extra, [])


def requested_extras(uv_lock: str, *, dev: bool) -> dict[str, list[str]]:
    """Find the extras that `uv export` leaves out, by following the dependencies in `uv.lock`.

    With `dev`, this includes the ones that the project's own extras and groups ask for.
    """
    with open(uv_lock, "rb") as f:
        lock = tomllib.load(f)
    packages = cast("list[_LockPackage]", lock.get("package", []))
    by_name: defaultdict[str, list[_LockPackage]] = defaultdict(list)
    for package in packages:
        by_name[package["name"]].append(package)

    extras: defaultdict[str, set[str]] = defaultdict(set)
    seen: set[tuple[str, str | None, str | None]] = set()
    queue = list(_project_dependencies(lock, packages, dev=dev))
    while queue:
        dependency = queue.pop()
        name = dependency["name"]
        # uv only gives the version when the lock file has several.
        version = dependency.get("version")
        wanted = dependency.get("extra", [])
        extras[name].update(wanted)
        new = {(name, version, extra) for extra in (None, *wanted)} - seen
        seen.update(new)
        for package in by_name[name]:
            if version in (None, package.get("version")):
                for _, _, extra in new:
                    queue += _next_dependencies(package, extra)
    return {name: sorted(values) for name, values in extras.items() if values}


def _add_extras(packages: dict[str, PipenvPackage], extras: dict[str, list[str]]) -> None:
    for name, pkg in packages.items():
        found = extras.get(canonicalize_name(name))
        if found is not None:
            pkg["extras"] = found


def uv_approach(
    python_version: str, args: Args, rest: list[str]
) -> tuple[dict[str, PipenvPackage], dict[str, PipenvPackage], str]:
    cwd = os.path.abspath(os.path.dirname(args.uv_lock))
    # Windows doesn't let uv write to a file that is open here, so give it a folder.
    with tempfile.TemporaryDirectory() as tmp:
        requirements_txt = os.path.join(tmp, "requirements.txt")
        cmd = (
            "uv",
            "export",
            f"--python={python_version}",
            "--format=requirements.txt",
            "--no-annotate",
            "--no-header",
            "--quiet",
            "--locked",
            "--emit-index-url",
            f"--output-file={requirements_txt}",
        )

        _result = subprocess.run((*cmd, "--no-dev"), check=True, cwd=cwd, text=True)  # noqa: S603
        default_packages, index = parse_requirements(requirements_txt, cwd, python_version)

        # Pipenv can fill in credentials such as ${USER}, so keep them for the same index.
        locked_index = get_index_url(cwd)
        if locked_index is not None and (
            _without_credentials(locked_index).rstrip("/") == index.rstrip("/")
        ):
            index = locked_index

        index_url = (
            args.index_url
            # uv names PyPI when nothing sets an index, so that doesn't override the others.
            or (index if index.rstrip("/") != PYPI else "")
            or locked_index
            or os.getenv("PIP_INDEX_URL")
            or os.getenv("UV_INDEX_URL")
            or PYPI
        )

        dev_flags = ("--all-extras", "--all-groups")
        _result = subprocess.run((*cmd, *dev_flags, *rest), check=True, cwd=cwd, text=True)  # noqa: S603
        dev_packages = {
            k: v
            for k, v in parse_requirements(requirements_txt, cwd, python_version)[0].items()
            if k not in default_packages
        }
    uv_lock = os.path.join(cwd, "uv.lock")
    _add_extras(default_packages, requested_extras(uv_lock, dev=False))
    _add_extras(dev_packages, requested_extras(uv_lock, dev=True))
    return default_packages, dev_packages, index_url


def main(argv: list[str] | tuple[str, ...] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO, format="[%(asctime)s] [%(levelname)-7s] [%(name)s] %(message)s"
    )
    args, rest = Args.parse_known_args(argv)
    cwd = os.path.abspath(os.path.dirname(args.uv_lock))

    python_version = args.python or get_python_version(cwd) or "3.12"

    with open(os.path.join(cwd, ".python-version"), "w") as f:
        f.write(python_version + "\n")

    default_packages, dev_packages, index_url = uv_approach(python_version, args, rest)

    data: PipfileLock = {
        "_meta": {
            "hash": {"sha256": "UVLOCK"},
            "pipfile-spec": 6,
            "requires": {"python_version": python_version},
            "sources": [{"name": "pypi", "url": index_url, "verify_ssl": True}],
        },
        "default": default_packages,
        "develop": dev_packages,
    }

    with open(os.path.join(cwd, "Pipfile.lock"), "w") as f:
        json.dump(data, f, indent=2)

    with open(os.path.join(cwd, "Pipfile"), "w") as f:
        f.write("[requires]\n")
        f.write(f'python_version = "{python_version}"\n')

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
