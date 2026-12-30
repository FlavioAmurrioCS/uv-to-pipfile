# uv-to-pipfile Change Log

## v0.3.1 - 2026-12-30

### Fixed

- The `--no-editable` and `--no-editable-package` options apply to `default` too. Before, the project stayed editable there, and v0.3.0 also listed it as non-editable in `develop`.

## v0.3.0 - 2026-12-30

### Added

- The `--platform` option chooses the versions for `linux`, `darwin` or `win32` when `uv.lock` has different ones. The result is then the same on every computer.

### Changed

- An existing `Pipfile` keeps its content. The command only updates `python_version`, and adds the package index if none is set. It reads the Python version and the index URL from the `Pipfile` first, and then from `Pipfile.lock`.

### Fixed

- The lock file has the hash that Pipenv expects. Before, `pipenv install` emptied the lock file and `pipenv install --deploy` failed. Pipenv before 2026.4.0 also needs normalized names in the `Pipfile`, and the command warns about other names.
- A comment after `python_version` in the `Pipfile` no longer ends up in the Python version.
- A dev package that the main dependencies only need on another platform is in `develop` now. Before, `pipenv sync --dev` skipped it and reported success.

### Security

- A password or a token in `PIP_INDEX_URL`, `--index-url` or an older `Pipfile.lock` no longer ends up in the new `Pipfile.lock`. The command warns when it finds a password. It also removes a user name without a password, which could be a token. If a keyring needs the user name, put it in a variable, such as `https://${INDEX_USER}@host/simple`. To log in, use `~/.netrc` or variables in the `Pipfile`, such as `https://${USER}:${PASS}@host/simple`.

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
