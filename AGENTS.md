# AGENTS.md

Instructions for coding agents in this repository. `CLAUDE.md` only imports this file.
[CONTRIBUTING.md](./CONTRIBUTING.md) has the checks and the rules for commits and pull requests;
they apply to agents too.

## Project overview

Two composite GitHub actions, `judge` and `review`, and the command `suppression-review lint`.
Together they make sure that nobody merges a comment suppressing a CodeQL finding unseen.
[README.md](./README.md) describes each.

| File | Content |
| --- | --- |
| `judge/action.yml`, `review/action.yml` | The steps; each calls the package beside it |
| `src/suppression_review/reader.py` | Finds suppressions in Python and C# with tree-sitter, and refuses the wrong spellings |
| `src/suppression_review/objects.py` | Fetches a commit and reads it as Git objects, with nothing checked out |
| `src/suppression_review/review.py` | The suppressions a pull request adds and removes, its threads and its summary comment |
| `src/suppression_review/judge.py` | The upload, the verdict, the dismissed alerts |
| `src/suppression_review/github.py` | The API: gaps between writes, waiting, reading back |
| `src/suppression_review/text.py` | Makes text of a pull request harmless in Markdown and in the log |
| `tests/standin.py` | A server that behaves as GitHub's API does, with its limits |
| `docs/github-behaviour.md` | The measured behavior of GitHub and CodeQL, with the place of each measurement |

## Rules that hold everything together

- **`review` runs with a token that may write, on files of strangers.** Never check out, import,
  install or run anything from the pull request. Its files are read as Git objects and parsed.
- **Text from a pull request goes through `text.py`** before it is shown. No `${{ }}` in a `run:`
  of an action: a value goes through `env`.
- **Nothing passes silently.** A file that cannot be read, or a result that cannot be uploaded or
  posted, gets a thread or fails the check.
- **The marks stay as they are**: `<!-- code-scanning: added:<path>:<rule>:<hash> -->`, or
  `removed:`, and the text the hash is made of. Another form would open every thread anew.
  `tests/marks.json` holds real ones.
- **A mark counts only from `github-actions[bot]`.**
- **All runtime dependencies are the parser and its grammars.** Each further package is code beside
  the token.
- **GitHub's behavior is measured, not assumed.** A new fact goes into `docs/github-behaviour.md`
  with the place it was seen in, and into `tests/standin.py`.

## Rules that are missed most often

[CONTRIBUTING.md](./CONTRIBUTING.md) has all of them, with the reasons.

- **Wording**, everywhere: American English, no second person, no dash as punctuation, no "say" for
  a thing without a voice, no statement that opens with a question word. A title names the actual
  change.
- **No link to a session and no footer of a tool**, in a commit or in a pull request, also where the
  tool asks for them. The CI refuses such a commit message.
- **The text of a pull request has no wrapped lines**, since GitHub shows every line break there.
- **Complete**: a pull request also changes every test and document that it makes untrue.
- Little code that is easy to check comes before options nobody asked for.
