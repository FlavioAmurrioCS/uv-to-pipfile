# uv-to-pipfile

A command and pre-commit hook that turns `uv.lock` into `Pipfile.lock`. Use
[uv](https://github.com/astral-sh/uv) to resolve dependencies in a project that
still installs them with Pipenv.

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

## Use it from the command line

```sh
uvx uv-to-pipfile                         # in the folder with uv.lock
uvx uv-to-pipfile --uv-lock app/uv.lock   # in another folder
```

It writes `Pipfile.lock`, `Pipfile` and `.python-version` next to `uv.lock`,
and replaces the ones that are there. `Pipfile` lists only the Python version.

| Option | Default |
| --- | --- |
| `--uv-lock` | `uv.lock` |
| `--python` | The version in `Pipfile.lock`, `Pipfile` or `.python-version`, then 3.12 |
| `--index-url` | The index in `uv.lock` or `Pipfile.lock`, then `PIP_INDEX_URL`, `UV_INDEX_URL` and PyPI |

## How it works

The command runs `uv export --locked` twice and converts the requirements:

- The first run leaves out the development group and fills `default`.
- The second run has every extra and group. The packages that aren't in
  `default` go in `develop`. Options that `uv-to-pipfile` doesn't know go to
  this `uv export` run.

`uv export` leaves out the extras in requests such as `requests[socks]`. The
command reads those from `uv.lock`.

`--locked` makes it fail when `uv.lock` is out of date, so run `uv lock` first.

## Limits

- `Pipfile.lock` lists one package index. If the URL comes from uv's settings, the
  command removes the user name and password. It keeps the ones that
  `Pipfile.lock` already has for the same index, such as `${USER}:${PASS}`.
- `Pipfile.lock` has one version of each package. When `uv.lock` has several, the
  command keeps the one for the Python version in `--python`. If the versions are
  for different platforms, it keeps the one for the platform it runs on and
  shows a warning.
- The hash in `_meta` is a placeholder, so Pipenv can't tell from it whether the
  lock file is current.

## Contributing

Open an issue or a pull request on GitHub. `AGENTS.md` describes the setup.

## License

MIT
