# AGENTS.md

Instructions for coding agents in this repository. `CLAUDE.md` only imports this file.
[CONTRIBUTING.md](./CONTRIBUTING.md) has the checks and the rules for commits and pull requests;
they apply to agents too.

## What this is

Two composite GitHub actions, `judge` and `review`, and the command `codeql-suppressions lint`.
Together they make sure that nobody merges a comment suppressing a CodeQL finding unseen.
[README.md](./README.md) says what each does.

| File | What it holds |
| --- | --- |
| `judge/action.yml`, `review/action.yml` | The steps; each calls the package beside it |
| `src/codeql_suppressions/reader.py` | Finds suppressions in Python and C# with tree-sitter, and refuses the wrong spellings |
| `src/codeql_suppressions/objects.py` | Fetches a commit and reads it as Git objects, with nothing checked out |
| `src/codeql_suppressions/review.py` | What a pull request adds and removes, its threads and its summary comment |
| `src/codeql_suppressions/judge.py` | What is uploaded, the verdict, the dismissed alerts |
| `src/codeql_suppressions/github.py` | The API: gaps between writes, waiting, reading back |
| `src/codeql_suppressions/text.py` | Makes text of a pull request harmless in Markdown and in the log |
| `tests/standin.py` | A server that behaves as GitHub's API does, with its limits |
| `docs/github-behaviour.md` | What was measured, and where |

## Rules that hold everything together

- **`review` runs with a token that may write, on files of strangers.** Never check out, import,
  install or run anything from the pull request. Its files are read as Git objects and parsed.
- **Text from a pull request goes through `text.py`** before it is shown. No `${{ }}` in a `run:`
  of an action: a value goes through `env`.
- **Nothing passes silently.** What cannot be read, uploaded or posted gets a thread or fails.
- **The marks stay as they are**: `<!-- code-scanning: added:<path>:<rule>:<hash> -->`, or
  `removed:`, and what the hash is made of. Another form would open every thread anew.
  `tests/marks.json` holds real ones.
- **A mark counts only from `github-actions[bot]`.**
- **All runtime dependencies are the parser and its grammars.** Each more is code beside the token.
- **What GitHub does is measured, not assumed.** A new fact goes into `docs/github-behaviour.md`
  with where it was seen, and into `tests/standin.py`.

## Style

Python 3.12, `from __future__ import annotations`, lines of at most 100 characters, Google
docstrings. Little code that is easy to check comes before options nobody asked for. Tests say what
the code does in their names, call `git` itself, and never reach the network.
