# uv-to-pipfile

[![Tests](https://github.com/FlavioAmurrioCS/uv-to-pipfile/actions/workflows/main.yaml/badge.svg?branch=main)](https://github.com/FlavioAmurrioCS/uv-to-pipfile/actions/workflows/main.yaml?query=branch%3Amain)
[![PyPI - Version](https://img.shields.io/pypi/v/uv-to-pipfile.svg)](https://pypi.org/project/uv-to-pipfile)
[![PyPI - Python Version](https://img.shields.io/pypi/pyversions/uv-to-pipfile.svg)](https://pypi.org/project/uv-to-pipfile)

A command and pre-commit hook that turns `uv.lock` into `Pipfile.lock`. Use
[uv](https://github.com/astral-sh/uv) to lock and install on your computer, while
CI and other tools keep using Pipenv.

It needs Python 3.11 or newer. Version 0.0.7 is the last one that runs on
Python 3.9 and 3.10.

The command runs the first `uv` on `PATH`, which must be version 0.11.20 or
newer.

## Use it with pre-commit

Add this to your `.pre-commit-config.yaml`:

```yaml
- repo: https://github.com/FlavioAmurrioCS/uv-to-pipfile
  rev: v0.1.0 # Use the ref you want to point at
  hooks:
    - id: uv-to-pipfile
```

If `uv.lock` has different versions of a package for different platforms, set the
one that you deploy to. Then the hook gives the same result on every computer:

```yaml
- id: uv-to-pipfile
  args: [--platform, linux]
```

`linux` and `win32` mean x86-64 processors, and `darwin` means Arm.

## Use it from the command line

```sh
uvx uv-to-pipfile                         # in the folder with uv.lock
uvx uv-to-pipfile --uv-lock app/uv.lock   # in another folder
```

It writes these files next to `uv.lock`:

- `Pipfile.lock` and `.python-version` replace the ones that are there.
- `Pipfile` is created if there isn't one. In an existing one, the command only
  updates `python_version`, and adds the package index if none is set.

| Option | Default |
| --- | --- |
| `--uv-lock` | `uv.lock` |
| `--python` | The version in `Pipfile`, `Pipfile.lock` or `.python-version`, then 3.12 |
| `--platform` | The platform it runs on. The choices are `linux`, `darwin` and `win32` |
| `--index-url` | The index in uv's settings, `Pipfile` or `Pipfile.lock`, then `PIP_INDEX_URL`, `UV_INDEX_URL` and PyPI |
| `--no-editable` | Local packages are editable. `UV_NO_EDITABLE=true` does the same as the option |
| `--no-editable-package` | None. Takes the name of one local package, and can be used more than once |

## Use uv while CI uses Pipenv

1. Move the packages from your `Pipfile` to `pyproject.toml`. `packages` go in
   `dependencies`, and `dev-packages` go in dependency groups or optional
   dependencies.

2. Create both lock files, and commit them with the `Pipfile`:

   ```sh
   uv lock
   uvx uv-to-pipfile
   ```

3. Install from `Pipfile.lock` in CI:

   ```sh
   pipenv sync --dev
   ```

The `Pipfile` can be a short one with only the Python version. It can also list
the project itself:

```toml
[packages]
app = { path = ".", editable = true }

[dev-packages]
app = { path = ".", editable = true, extras = ["dev"] }

[requires]
python_version = "3.12"
```

`pipenv sync --dev` installs the same packages as a `Pipfile.lock` that Pipenv
locks on the same day, but the two files don't match line by line:

- `develop` leaves out the packages that `default` has with the same markers.
- Extras and groups all go in `develop`, including your own Pipenv categories.
- Packages that only other platforms need are listed too, and Pipenv skips them.
- Some markers, hashes and `index` keys are missing.
- If your project has a build system, it's in `default` as an editable package.

Change packages with uv and run the command again, or use the pre-commit hook.
`pipenv lock` and `pipenv update` would replace the lock file with one made from
the `Pipfile`.

## How it works

The command runs `uv export --locked` twice and converts the requirements:

- The first run leaves out the development group and fills `default`.
- The second run has every extra and group. The packages that aren't in
  `default` with the same markers go in `develop`. Options that `uv-to-pipfile`
  doesn't know go to this `uv export` run.

`uv export` leaves out the extras in requests such as `requests[socks]`. The
command reads those from `uv.lock`.

`--locked` makes it fail when `uv.lock` is out of date, so run `uv lock` first.

## Limits

- `Pipfile.lock` lists one package index. The command never writes a password or
  a token from the index URL to `Pipfile.lock`. Pipenv can log in with
  `~/.netrc`, or with variables in the URL. The command keeps those if any source
  in the `Pipfile` or `Pipfile.lock` has them for the same index, such as
  `https://${USER}:${PASS}@host/simple`.
- The command also removes a user name without a password, because it could be a
  token. If a keyring needs the user name, put it in a variable, such as
  `https://${INDEX_USER}@host/simple`.
- `Pipfile.lock` has one version of each package. When `uv.lock` has several, the
  command keeps the one for the Python version in `--python`. If the versions are
  for different platforms, it keeps the one for `--platform`. Without that
  option, it uses the platform it runs on and shows a warning.
- The hash in `_meta` is the one for the `Pipfile`. `pipenv verify` can't tell
  whether `Pipfile.lock` is older than `uv.lock`.
- Pipenv before 2026.4.0 needs normalized names in the `Pipfile`, such as
  `demo-app` and not `Demo_App`. With other names, `pipenv sync` works, but
  `pipenv verify` and `pipenv install --deploy` fail, and `pipenv install`
  replaces the lock file. The command shows a warning.

## Contributing

Open an issue or a pull request on GitHub. `AGENTS.md` describes the setup.

## License

MIT
