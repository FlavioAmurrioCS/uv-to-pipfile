from __future__ import annotations

import os
import tempfile

from tests.utils_test import PYTHON
from tests.utils_test import load_lock
from tests.utils_test import run
from tests.utils_test import work_in_directory
from uv_to_pipfile.uv_to_pipfile2 import main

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

PYPROJECT_NORMAL_EXTRAS = """
[project]
name = "foo"
version = "0.1.0"
description = "test"
readme = "README.md"
requires-python = ">=3.11"
dependencies = [
  "boto3-stubs[ec2,ecs]",
]

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"
"""


def _generate_lock(tmp: str, pyproject: str) -> dict:
    with open(os.path.join(tmp, "pyproject.toml"), "w") as f:
        f.write(pyproject)
    with open(os.path.join(tmp, ".python-version"), "w") as f:
        f.write(f"{PYTHON}\n")
    with work_in_directory(tmp):
        run("uv", "lock", f"--python={PYTHON}")
        main(["--uv-lock", "uv.lock"])
        return load_lock("Pipfile.lock")


def test_url_sourced_package_with_extras() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        generated = _generate_lock(tmp, PYPROJECT_EXTRAS)
        pytest_entry = generated["default"]["pytest"]
        assert pytest_entry.get("file") == URL, f"Expected file {URL!r}, got: {pytest_entry!r}"
        assert pytest_entry.get("hashes"), "Expected non-empty hashes"
        assert "version" not in pytest_entry, f"URL package should not have version, got: {pytest_entry!r}"
        assert pytest_entry.get("extras") == ["dev"], f"Expected extras ['dev'], got: {pytest_entry!r}"


def test_normal_package_with_extras() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        generated = _generate_lock(tmp, PYPROJECT_NORMAL_EXTRAS)
        entry = generated["default"]["boto3-stubs"]
        assert entry.get("extras") == ["ec2", "ecs"], f"Expected extras ['ec2', 'ecs'], got: {entry!r}"
        assert entry.get("hashes"), "Expected non-empty hashes"


def test_url_sourced_package_in_uv_lock() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        with open(os.path.join(tmp, "pyproject.toml"), "w") as f:
            f.write(PYPROJECT)
        with open(os.path.join(tmp, ".python-version"), "w") as f:
            f.write(f"{PYTHON}\n")
        with work_in_directory(tmp):
            run("uv", "lock", f"--python={PYTHON}")
            main(["--uv-lock", "uv.lock"])
            generated = load_lock("Pipfile.lock")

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
