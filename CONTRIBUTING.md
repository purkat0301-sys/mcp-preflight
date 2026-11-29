# Contributing

1. `pip install -e '.[dev]'`
2. Add the change and a test in `tests/`.
3. `pytest` must pass. Never print secret values in output.

## Dependency pins

CI installs third-party packages with `constraints-ci.txt` and uses GitHub Actions pinned to commit SHAs. To refresh the pins, run `uv pip compile pyproject.toml --extra dev --universal --python-version 3.10 -o constraints-ci.txt`, run the tests, and open a pull request.
