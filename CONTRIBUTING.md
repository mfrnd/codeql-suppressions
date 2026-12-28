# Contributing

## Checks

With [uv](https://docs.astral.sh/uv/) and `git`:

```bash
uv sync --locked
uv run --locked ruff check
uv run --locked ruff format --check
uv run --locked mypy
uv run --locked suppression-review lint
uv run --locked pytest
bash .github/scripts/check-commit-messages.sh
```

`uvx --from actionlint-py actionlint` checks the workflows, but not the two `action.yml`.

The CI runs the same on the oldest and the newest supported Python. No test reaches the network:
`tests/standin.py` stands in for GitHub.

## Code

- Python 3.12, `from __future__ import annotations`, lines of at most 100 characters, docstrings in
  Google style.
- Little code that is easy to check comes before options nobody asked for.
- Dead code is removed, not switched off or kept for later, also where other code has to change for
  it.
- The name of a test describes the behavior it checks. The tests call `git` itself.

## Wording

These rules hold for documentation, comments, docstrings, descriptions of inputs, help texts,
messages, commits and pull requests. Quotations and names that belong to somebody else keep their
own spelling.

- **American English**: behavior, color, recognize, license. The file name
  `docs/github-behaviour.md` stays, since the pages of released versions on PyPI link to it.
- **ASCII punctuation, and no dash as punctuation**, neither a long one nor `--` or ` - `. Rewrite
  the sentence, or use a colon, a comma or parentheses. Hyphenated words and options are unaffected.
- **File names, commands and identifiers in backticks**, but not product names.
- **No second person**: no "you", "your" or "yourself". Name whoever is meant, or give the
  instruction in the imperative.
- **No "say" for a thing without a voice.** A rule requires, a name identifies, an error names the
  file.
- **No statement or heading opens with "what", "which", "where", "who", "why" or "how"**, because
  such an opening holds back the subject. "The reply lists the entries left out", not "What was left
  out is in the reply". A question may open that way.
- **A title names the actual change or subject.** Verbs such as "Make", "Give", "Have", "Let" and
  "Tell" hide it, and so does a verb followed by a question word: "Refuse an
  analysis of partial code", not "Make the judge stricter".
- **The noun, not "one"**, where a reader would have to look for the noun.
- **A count fits every number there can be**, unless the code allows only that number.
- **A set of cases is listed in one place.** Other places point to the list and give no count.
- **One thing has one name**, in the code, the messages and the documentation.
- **The files describe the present state.** A tool or a setting that was dropped leaves no trace in
  them. The steps for moving to a new version are in `CHANGELOG.md` alone.

## Pull requests

- **One concern, and complete**: a pull request also changes every test, document, comment and
  setting that it makes untrue.
- **The template is filled in**, also where the text is sent from a command line, which applies no
  template. The text starts with the problem and its effect, for a reader who has to decide on the
  merge.
- **The text has no wrapped lines.** GitHub shows every line break in the text of a pull request, an
  issue or a comment, so each paragraph and each bullet is a single line. The files of the
  repository and commit messages stay wrapped.
- **Title and text match the content at the merge.** A pull request that gained a commit or changed
  its scope has both corrected before it is merged.
- **Changelog**: an entry in `CHANGELOG.md` under `Unreleased` for anything a user or a contributor
  would notice, at the end of its section. A change to something that is itself new since the last
  release updates that entry instead.
- **Merging**: with a merge commit, on a branch rebased onto `main`. GitHub's "Update branch" button
  is not used, as it merges `main` into the branch.

### Commits

- One logical change to a commit, each passing the checks on its own.
- Subject: imperative mood, at most 72 characters. Body: wrapped at 72 characters, with the change
  and its reason. The rules under [Wording](#wording) apply to both.
- A file is added by its name, never with `git add -A`, which takes everything in the working tree.
- No link to a session and no footer of a tool, in a commit or in a pull request: no
  `Claude-Session:` line, no link to a session on `claude.ai` and no "Generated with" line, also
  where the tool asks for them. Only one person can open such a link. `Co-Authored-By` stays,
  because it names the author. The CI refuses the common forms in a commit message.

## The CodeQL cases

`tests/vectors.json` holds real answers of CodeQL. After a new CodeQL version, or for a new case,
`tests/make_vectors.py` writes it anew; its first lines give the command. A new minor version of a
tree-sitter grammar is taken by raising its bound in `pyproject.toml` and running the tests.

## Releases

1. A pull request sets the version, with `uv run --only-group ci uv version --bump minor`, and turns
   `Unreleased` in `CHANGELOG.md` into `## [X.Y.Z] - YYYY-MM-DD`.
2. After the merge, once `ci passed` is green on `main`, tag that commit and push the one tag:

   ```bash
   git fetch origin
   git tag -a vX.Y.Z -m "suppression-review X.Y.Z" origin/main
   git push origin vX.Y.Z
   ```

3. Approve the job `pypi` of the `release` run.
4. Create the GitHub release for the tag, with the section of the changelog as its text. With
   immutable releases switched on, the tag can never move again.

Users pin the commit of the tag. A release needs, set up once: a trusted publisher on PyPI for this
repository, the workflow `release.yml` and the environment `pypi`; that environment on GitHub, for
tags `v*` only and with a required reviewer; and a ruleset that lets only administrators create,
move or delete tags `v*`.
