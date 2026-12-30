from __future__ import annotations

import contextlib
import functools
import hashlib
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
# What tells the platforms apart in markers, with the usual processor of each one.
PLATFORMS = {
    "linux": {
        "sys_platform": "linux",
        "platform_system": "Linux",
        "os_name": "posix",
        "platform_machine": "x86_64",
    },
    "darwin": {
        "sys_platform": "darwin",
        "platform_system": "Darwin",
        "os_name": "posix",
        "platform_machine": "arm64",
    },
    "win32": {
        "sys_platform": "win32",
        "platform_system": "Windows",
        "os_name": "nt",
        "platform_machine": "AMD64",
    },
}


class Args(NamedTuple):
    uv_lock: str
    python: str | None
    index_url: str | None
    platform: str | None
    no_editable: bool
    no_editable_package: list[str]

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
        parser.add_argument(
            "--platform",
            choices=tuple(PLATFORMS),
            help="the platform to choose versions for, when uv.lock has different ones "
            "(default: the one this runs on)",
        )
        parser.add_argument(
            "--no-editable",
            action="store_true",
            help="list the project and other local packages as non-editable",
        )
        parser.add_argument(
            "--no-editable-package",
            action="append",
            default=[],
            metavar="NAME",
            help="list this local package as non-editable, can be used more than once",
        )
        return parser

    @classmethod
    def _namespace_to_self(cls, namespace: Namespace) -> Self:
        return cls(**vars(namespace))

    @classmethod
    def parse_known_args(
        cls, argv: list[str] | tuple[str, ...] | None = None
    ) -> tuple[Self, list[str]]:
        parser = Args.parser()
        known_args, rest = parser.parse_known_args(argv)
        return cls._namespace_to_self(known_args), rest


class _Pipfile(NamedTuple):
    """The parts of a Pipfile or a Pipfile.lock that say how to convert."""

    python_version: str | None
    index_urls: list[str]


def _read_settings(cwd: str) -> Iterable[_Pipfile]:
    """Read the Pipfile, then the Pipfile.lock.

    People edit the Pipfile, and the command writes the other one. So the Pipfile goes first.
    """
    tables: list[dict[str, object]] = []
    path = os.path.join(cwd, "Pipfile")
    if os.path.exists(path):
        # Some editors on Windows start the file with a byte order mark.
        with open(path, encoding="utf-8-sig") as f:
            tables.append(tomllib.loads(f.read()))
    path = os.path.join(cwd, "Pipfile.lock")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            meta = cast("PipfileLock", json.load(f))["_meta"]
            tables.append({"requires": meta.get("requires", {}), "source": meta.get("sources", [])})
    for table in tables:
        requires = cast("dict[str, str]", table.get("requires", {}))
        sources = cast("list[_PipfileLockSource]", table.get("source", []))
        yield _Pipfile(requires.get("python_version"), [source["url"] for source in sources])


def get_python_version(cwd: str) -> str | None:
    for settings in _read_settings(cwd):
        if settings.python_version is not None:
            return settings.python_version
    path = os.path.join(cwd, ".python-version")
    if os.path.exists(path):
        with open(path) as f:
            return f.read().strip()
    return None


def get_index_url(cwd: str) -> str | None:
    for settings in _read_settings(cwd):
        for url in settings.index_urls:
            return _without_secrets(url)
    return None


def _add_login(cwd: str, index_url: str) -> str:
    """Use the login that the Pipfile or the Pipfile.lock has for this index.

    Only logins with a variable, such as ${PASS}, are safe to write to a file.
    """
    urls = [url for settings in _read_settings(cwd) for url in settings.index_urls]
    unsafe = [urlsplit(url).password or "" for url in urls if _without_secrets(url) != url]
    if any(unsafe):
        logger.warning(
            "An index URL in the Pipfile or Pipfile.lock had a password. The new Pipfile.lock "
            "doesn't have it. Remove it from the Pipfile too, and replace it if it was ever "
            "committed."
        )
    if not all(unsafe):
        logger.warning(
            "An index URL in the Pipfile or Pipfile.lock had a user name without a password. The "
            "new Pipfile.lock doesn't have it, because it could be a token. If a keyring needs "
            "the user name, put it in a variable, such as https://${INDEX_USER}@host/simple."
        )
    for url in urls:
        has_login = "@" in urlsplit(url).netloc
        if has_login and _without_secrets(url) == url and _same_index(url, index_url):
            return url
    return index_url


def parse_requirements(
    requirements_txt: str,
    cwd: str,
    python_version: str | None = None,
    target: str | None = None,
) -> tuple[dict[str, PipenvPackage], str]:
    with open(requirements_txt) as f:
        return parse_requirements_lines(f, cwd, python_version, target)


def _without_credentials(url: str) -> str:
    """Drop the user and password, which uv keeps out of `uv.lock` too."""
    parts = urlsplit(url)
    return parts._replace(netloc=parts.netloc.rpartition("@")[-1]).geturl()


def _without_secrets(url: str) -> str:
    """Drop the user and password, unless the secret is a variable that Pipenv fills in."""
    user, _, password = urlsplit(url).netloc.rpartition("@")[0].partition(":")
    # Without a password, the user can be a token.
    if re.fullmatch(r"\$\{\w+\}|\$\w+", password or user):
        return url
    return _without_credentials(url)


def _same_index(url: str, other: str) -> bool:
    return _without_credentials(url).rstrip("/") == _without_credentials(other).rstrip("/")


def _warn_about_passwords(option: str | None, index_url: str) -> None:
    """Name the settings that have a password for the index that is used."""
    variables = ("PIP_INDEX_URL", "UV_INDEX_URL", "UV_DEFAULT_INDEX")
    settings = {"--index-url": option or "", **{name: os.getenv(name, "") for name in variables}}
    for name, value in settings.items():
        # uv also takes `name=url`.
        url = re.sub(r"^[\w.-]+=(?=\w+://)", "", value)
        # Only a user isn't a secret, and some keyring setups need it.
        if (
            urlsplit(url).password is not None
            and _without_secrets(url) != url
            and _same_index(url, index_url)
        ):
            logger.warning(
                "%s has a password. The command leaves it out of Pipfile.lock, but other tools "
                "can write it to a file. Use ~/.netrc or a keyring instead.",
                name,
            )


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


def _marker_environments(
    python_version: str | None, target: str | None = None
) -> list[dict[str, str]]:
    """List the environments that the lock file is for, with the target platform first.

    Without a target, that is the platform this runs on.
    """
    host = platform.python_version()
    match = re.search(r"\d+\.\d+(\.\d+)?", python_version or "")
    full = match.group() if match else host
    minor = ".".join(full.split(".")[:2])
    if full == minor:
        full = host if host.startswith(f"{minor}.") else f"{minor}.0"
    python = {"python_version": minor, "python_full_version": full}
    # Markers use this computer's value for anything that isn't set.
    first = PLATFORMS[target] if target is not None else {}
    return [{**python, **values} for values in (first, *PLATFORMS.values())]


@functools.cache  # The command exports most packages twice.
def _warn_about_platforms(name: str, chosen: str) -> None:
    logger.warning(
        "uv.lock has several versions of %s for different platforms, but Pipfile.lock can only "
        "have one, so it has %s. Use --platform to choose the platform.",
        name,
        chosen,
    )


def _choose(
    name: str,
    versions: list[PipenvPackage],
    python_version: str | None,
    target: str | None,
) -> PipenvPackage:
    """Choose one of the versions that uv locked for different environments.

    A Pipfile.lock has one entry for each package.
    """
    if len(versions) == 1:
        return versions[0]
    usable: list[PipenvPackage] = []
    for environment in _marker_environments(python_version, target):
        for pkg in versions:
            markers = pkg.get("markers")
            if pkg not in usable and (markers is None or Marker(markers).evaluate(environment)):
                usable.append(pkg)
    if len(usable) > 1 and target is None:
        _warn_about_platforms(name, str(usable[0].get("version") or usable[0]))
    return usable[0] if usable else versions[-1]


def parse_requirements_lines(
    f: Iterable[str],
    cwd: str = ".",
    python_version: str | None = None,
    target: str | None = None,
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
    return {k: _choose(k, v, python_version, target) for k, v in versions.items()}, index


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


def _update_pipfile(path: str, source: _PipfileLockSource, python_version: str) -> str:
    """Create the Pipfile, or complete the one that is there, and return its text.

    An existing Pipfile keeps its packages, scripts and comments.
    """
    old = None
    text = f"[requires]\npython_version = {json.dumps(python_version)}\n"
    if os.path.exists(path):
        with open(path, encoding="utf-8-sig", newline="") as f:
            old = f.read()
        pattern = r"""^([ \t]*python_version[ \t]*=[ \t]*)(["'])[^"'\r\n]*\2"""
        text = re.sub(pattern, rf"\g<1>\g<2>{python_version}\g<2>", old, flags=re.MULTILINE)
    if "source" not in tomllib.loads(text):
        # Pipenv would take one from the settings of each computer, which changes the hash.
        lines = (f"{key} = {json.dumps(value)}\n" for key, value in source.items())
        text = f"[[source]]\n{''.join(lines)}\n{text}"
    if text != old:
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(text)
    return text


def _warn_about_names(sections: Iterable[Iterable[str]]) -> None:
    names = sorted({name for section in sections for name in section})
    renames = [
        f"{name} to {canonicalize_name(name)}" for name in names if name != canonicalize_name(name)
    ]
    if renames:
        logger.warning(
            "Pipenv before 2026.4.0 takes Pipfile.lock for out of date because of names in the "
            "Pipfile. `pipenv sync` still works. To fix the rest, rename %s.",
            ", ".join(renames),
        )


def _pipfile_hash(text: str) -> str:
    """Calculate the hash that Pipenv expects in the lock file.

    Pipenv locks again when the hash is wrong, which replaces what is in the lock file.
    """
    pipfile = tomllib.loads(text)
    data = {
        "_meta": {"sources": pipfile.pop("source"), "requires": pipfile.pop("requires", {})},
        "default": pipfile.pop("packages", {}),
        "develop": pipfile.pop("dev-packages", {}),
    }
    # The other sections are the user's own categories, except for these.
    ignored = ("default", "develop", "pipenv", "pipfile", "scripts")
    data.update({k: v for k, v in pipfile.items() if k not in ignored})
    _warn_about_names(packages for section, packages in data.items() if section != "_meta")
    for section, packages in data.items():
        if section != "_meta":
            data[section] = {canonicalize_name(k): v for k, v in packages.items()}
    content = json.dumps(data, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(content.encode()).hexdigest()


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
            # Both runs need these, or the sections would have different entries for a package.
            *(("--no-editable",) if args.no_editable else ()),
            *(f"--no-editable-package={name}" for name in args.no_editable_package),
        )

        _result = subprocess.run((*cmd, "--no-dev"), check=True, cwd=cwd, text=True)  # noqa: S603
        default_packages, index = parse_requirements(
            requirements_txt, cwd, python_version, args.platform
        )

        index_url = (
            _without_secrets(args.index_url or "")
            # uv names PyPI when nothing sets an index, so that doesn't override the others.
            or (index if index.rstrip("/") != PYPI else "")
            or get_index_url(cwd)
            or _without_credentials(os.getenv("PIP_INDEX_URL") or os.getenv("UV_INDEX_URL") or "")
            or PYPI
        )
        _warn_about_passwords(args.index_url, index_url)
        file_index_url = _add_login(cwd, index_url)
        if args.index_url is None:
            index_url = file_index_url

        dev_flags = ("--all-extras", "--all-groups")
        _result = subprocess.run((*cmd, *dev_flags, *rest), check=True, cwd=cwd, text=True)  # noqa: S603
        all_packages, _ = parse_requirements(requirements_txt, cwd, python_version, args.platform)
        # The main dependencies can need a package on fewer platforms, so compare the markers too.
        dev_packages = {k: v for k, v in all_packages.items() if default_packages.get(k) != v}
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

    source: _PipfileLockSource = {"name": "pypi", "url": index_url, "verify_ssl": True}
    pipfile = _update_pipfile(os.path.join(cwd, "Pipfile"), source, python_version)

    data: PipfileLock = {
        "_meta": {
            "hash": {"sha256": _pipfile_hash(pipfile)},
            "pipfile-spec": 6,
            "requires": {"python_version": python_version},
            "sources": [source],
        },
        "default": default_packages,
        "develop": dev_packages,
    }

    with open(os.path.join(cwd, "Pipfile.lock"), "w") as f:
        json.dump(data, f, indent=2)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
