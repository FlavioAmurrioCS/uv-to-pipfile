# uv-to-pipfile Change Log

## v0.2.0 - 2026-12-30

### Changed

- The command needs uv 0.11.20 or newer. It runs the first `uv` on `PATH`, so update that one if it's older.
- The `uv_to_pipfile.uv_to_pipfile` module is gone. It was the first version of the converter, and the command didn't use it.

### Fixed

- Git packages have the right name, `ref` and `subdirectory` in `Pipfile.lock`, and Git URLs over SSH are no longer cut short.
- When `uv.lock` has several versions of a package, `Pipfile.lock` gets the one for the chosen Python version instead of the last one.
- Packages keep the `extras` they were requested with. Each section of `Pipfile.lock` only lists the ones it asked for.
- The index in uv's settings is used by default, as the README says. The user name and password are left out, unless `Pipfile.lock` already has them.
- Local folders and wheels that aren't editable have their real name and path in `Pipfile.lock`.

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
