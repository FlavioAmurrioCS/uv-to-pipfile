# flake8: noqa: S603
from __future__ import annotations

import json
import os
import subprocess
import tempfile

from tests.utils_test import work_in_directory
from uv_to_pipfile.uv_to_pipfile import main

URL = "https://files.pythonhosted.org/packages/6b/77/7440a06a8ead44c7757a64362dd22df5760f9b12dc5f11b6188cd2fc27a0/pytest-8.3.3-py3-none-any.whl"

PYPROJECT = f'''
[project]
name = "foo"
version = "0.1.0"
description = "test"
readme = "README.md"
requires-python = ">=3.12"
dependencies = [
  "pytest",
]

[tool.uv.sources]
pytest = {{ url = "{URL}" }}

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"
'''

PYPROJECT_EXTRAS = f'''
[project]
name = "foo"
version = "0.1.0"
description = "test"
readme = "README.md"
requires-python = ">=3.12"
dependencies = [
  "pytest[dev]",
]

[tool.uv.sources]
pytest = {{ url = "{URL}" }}

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"
'''


def _generate_lock(tmp: str, pyproject: str) -> dict:
    with open(os.path.join(tmp, "pyproject.toml"), "w") as f:
        f.write(pyproject)
    with open(os.path.join(tmp, ".python-version"), "w") as f:
        f.write("3.12\n")
    with work_in_directory(tmp):
        subprocess.run(("uv", "lock"), check=True)
        main(["--uv-lock", "uv.lock"])
        with open("Pipfile.lock") as f:
            return json.load(f)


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
