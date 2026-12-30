# Files copied from other projects

`pipenv/` has the lock file cases from
[Pipenv](https://github.com/pypa/pipenv/tree/6b82950a28ff002e8599703ebb079fe2503c3315/tests/parity),
copied at commit `6b82950a28ff002e8599703ebb079fe2503c3315` under the MIT license
in `pipenv/LICENSE`. `tests/pipenv_parity_test.py` runs them.

Only the imports differ from upstream. The linters, type checkers, coverage and
pytest skip the folder, so don't fix or format anything in it.

To update the files, run this from the root of this repository with the new
commit, then change the commit in this file:

```sh
commit=6b82950a28ff002e8599703ebb079fe2503c3315
pipenv=../../pypa/pipenv # a clone of Pipenv
cd tests/vendor/pipenv
git -C "$OLDPWD/$pipenv" show "$commit:LICENSE" > LICENSE
for file in parity/*.py integration/*.py; do
  git -C "$OLDPWD/$pipenv" show "$commit:tests/$file" | sed \
    -e 's/pipenv\.patched\.pip\._vendor\.packaging/packaging/' \
    -e 's/^from tests\./from tests.vendor.pipenv./' > "$file"
done
```
