# uv-to-pipfile Change Log

## v0.1.1 - 2026-12-26

### Fixed

- The package includes the `LICENSE` file. It was missing from the wheel before.

## v0.1.0 - 2026-12-26

### Added

- `uv-to-pipfile --version` prints the installed version, and `python -m uv_to_pipfile` runs the same command as `uv-to-pipfile`.

### Changed

- `uv-to-pipfile` now requires Python 3.11 or newer. Users on Python 3.9 and 3.10 can stay on v0.0.7.

### Fixed

- `uv-to-pipfile` works on Windows. It failed there because `uv` could not write to a file that was still open.
- Packages installed from a URL get a `file` entry with the URL in `Pipfile.lock`. They got a broken version before.
- With `--uv-lock`, the project's name comes from the folder of that lock file. It could come from the current folder before.

## v0.0.7 - 2025-09-10

Releases up to v0.0.7 came before this changelog. Their notes are on the
[GitHub releases page](https://github.com/FlavioAmurrioCS/uv-to-pipfile/releases).
