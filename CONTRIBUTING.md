# Contributing

## Checks

With [uv](https://docs.astral.sh/uv/) and `git`:

```bash
uv sync --locked
uv run --locked ruff check
uv run --locked ruff format --check
uv run --locked mypy
uv run --locked codeql-suppressions lint
uv run --locked pytest
```

`uvx --from actionlint-py actionlint` checks the workflows, but not the two `action.yml`.

The CI runs the same on the oldest and the newest supported Python. No test reaches the network:
`tests/standin.py` stands in for GitHub.

## Pull requests

- One logical change to a commit, each passing the checks on its own. The subject is in the
  imperative and has at most 72 characters; the body says what and why.
- A change also updates every test and document that it makes untrue, and adds an entry to
  `CHANGELOG.md` under `Unreleased`.
- Merging is done with a merge commit.

## The CodeQL cases

`tests/vectors.json` holds real answers of CodeQL. After a new CodeQL version, or for a new case,
`tests/make_vectors.py` writes it anew; its first lines say how. A new minor version of a
tree-sitter grammar is taken by raising its bound in `pyproject.toml` and running the tests.

uv is pinned to a version whose checksum the pinned `setup-uv` holds, and the CI fails with any
other. After an update of `setup-uv`, raise it in `pyproject.toml` and run
`uvx uv@<version> lock`.

## Releases

1. A pull request sets the version, with `uv run --only-group ci uv version --bump minor`, and turns
   `Unreleased` in `CHANGELOG.md` into `## [X.Y.Z] - YYYY-MM-DD`.
2. After the merge, once `ci passed` is green on `main`, tag that commit and push the one tag:

   ```bash
   git fetch origin
   git tag -a vX.Y.Z -m "codeql-suppressions X.Y.Z" origin/main
   git push origin vX.Y.Z
   ```

3. Approve the job `pypi` of the `release` run.
4. Create the GitHub release for the tag, with the section of the changelog as its text. With
   immutable releases switched on, the tag can never move again.

Users pin the commit of the tag. What has to be set up once: a trusted publisher on PyPI for this
repository, the workflow `release.yml` and the environment `pypi`; that environment on GitHub, for
tags `v*` only and with a required reviewer; and a ruleset that lets only administrators create,
move or delete tags `v*`.
