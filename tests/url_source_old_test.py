from __future__ import annotations

import os
import tempfile
from typing import TYPE_CHECKING

from tests.utils_test import PYTHON
from tests.utils_test import load_lock
from tests.utils_test import run
from tests.utils_test import work_in_directory
from uv_to_pipfile.uv_to_pipfile import main
from uv_to_pipfile.uv_to_pipfile import registry_package_to_dict
from uv_to_pipfile.uv_to_pipfile import url_package_to_dict

if TYPE_CHECKING:
    from tests._types_test import PipfileLock

URL = "https://files.pythonhosted.org/packages/6b/77/7440a06a8ead44c7757a64362dd22df5760f9b12dc5f11b6188cd2fc27a0/pytest-8.3.3-py3-none-any.whl"

PYPROJECT = f"""
[project]
name = "foo"
version = "0.1.0"
description = "test"
readme = "README.md"
requires-python = ">=3.11"
dependencies = [
  "pytest",
]

[tool.uv.sources]
pytest = {{ url = "{URL}" }}

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"
"""

PYPROJECT_EXTRAS = f"""
[project]
name = "foo"
version = "0.1.0"
description = "test"
readme = "README.md"
requires-python = ">=3.11"
dependencies = [
  "pytest[dev]",
]

[tool.uv.sources]
pytest = {{ url = "{URL}" }}

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"
"""


def _generate_lock(tmp: str, pyproject: str) -> PipfileLock:
    with open(os.path.join(tmp, "pyproject.toml"), "w") as f:
        f.write(pyproject)
    with open(os.path.join(tmp, ".python-version"), "w") as f:
        f.write(f"{PYTHON}\n")
    with work_in_directory(tmp):
        run("uv", "lock", f"--python={PYTHON}")
        main(["--uv-lock", "uv.lock"])
        return load_lock("Pipfile.lock")


def test_url_sourced_package_in_old_implementation() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        generated = _generate_lock(tmp, PYPROJECT)

        default = generated["default"]
        assert "pytest" in default, f"Expected 'pytest' entry, got keys: {sorted(default)}"
        pytest_entry = default["pytest"]
        assert pytest_entry.get("file") == URL, (
            f"Expected file to be {URL!r}, got: {pytest_entry!r}"
        )
        assert pytest_entry.get("hashes"), "Expected non-empty hashes for URL-sourced package"
        assert "version" not in pytest_entry, (
            f"URL-sourced package should not have a version, got: {pytest_entry!r}"
        )


def test_url_sourced_package_with_extras() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        generated = _generate_lock(tmp, PYPROJECT_EXTRAS)

        default = generated["default"]
        pytest_entry = default["pytest"]
        assert pytest_entry.get("file") == URL, (
            f"Expected file to be {URL!r}, got: {pytest_entry!r}"
        )
        assert pytest_entry.get("extras") == ["dev"], (
            f"Expected extras ['dev'], got: {pytest_entry!r}"
        )


def test_url_package_to_dict_includes_sdist_hash() -> None:
    package = {
        "name": "foo",
        "version": "1.0",
        "source": {"url": "https://example.com/foo-1.0.tar.gz"},
        "sdist": {"hash": "sha256:aaa", "url": "https://example.com/foo-1.0.tar.gz", "size": 100},
        "wheels": [],
    }
    assert url_package_to_dict(package) == {
        "file": "https://example.com/foo-1.0.tar.gz",
        "hashes": ["sha256:aaa"],
    }


def test_url_package_to_dict_uses_requested_extras() -> None:
    package = {
        "name": "foo",
        "version": "1.0",
        "source": {"url": "https://example.com/foo-1.0.whl"},
        "wheels": [{"hash": "sha256:bbb"}],
        "optional-dependencies": {"dev": [], "docs": []},
    }
    assert url_package_to_dict(package, ["dev"]) == {
        "extras": ["dev"],
        "file": "https://example.com/foo-1.0.whl",
        "hashes": ["sha256:bbb"],
    }
    assert url_package_to_dict(package, []) == {
        "file": "https://example.com/foo-1.0.whl",
        "hashes": ["sha256:bbb"],
    }


def test_registry_package_to_dict_uses_requested_extras() -> None:
    package = {
        "name": "foo",
        "version": "1.0",
        "source": {"registry": "https://pypi.org/simple"},
        "sdist": {"hash": "sha256:ccc", "url": "https://example.com/foo-1.0.tar.gz", "size": 100},
        "wheels": [],
        "optional-dependencies": {"dev": [], "docs": []},
    }
    assert registry_package_to_dict(package, ["dev"]) == {
        "extras": ["dev"],
        "hashes": ["sha256:ccc"],
        "version": "==1.0",
    }


def test_normal_package_with_single_extra() -> None:
    pyproject = """
[project]
name = "foo"
version = "0.1.0"
description = "test"
readme = "README.md"
requires-python = ">=3.11"
dependencies = [
  "boto3-stubs[ec2]",
]

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"
"""
    with tempfile.TemporaryDirectory() as tmp:
        generated = _generate_lock(tmp, pyproject)
        entry = generated["default"]["boto3-stubs"]
        assert entry.get("extras") == ["ec2"], f"Expected extras ['ec2'], got: {entry!r}"
        assert "mypy-boto3-ec2" in generated["default"]
        assert "mypy-boto3-ecs" not in generated["default"]
