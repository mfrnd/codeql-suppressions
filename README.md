# suppression-review

Makes sure that nobody merges a comment that suppresses a CodeQL finding without having seen it.

A comment such as `# codeql[py/weak-hash] not used for security` takes a finding out of CodeQL's
results. It arrives like any other line of a pull request and is easily missed. This repository has
two GitHub actions and one command against that:

| Part | Task |
| --- | --- |
| Action `review` | Opens a review thread on every suppression that a pull request adds, and if wanted on every one it removes, and lists them in one comment. A ruleset that requires resolved conversations then holds the merge |
| Action `judge` | Uploads CodeQL's results and fails on a finding that nothing suppresses. Also on a suppression that suppresses nothing, on a suppression that CodeQL applied but the review cannot see, and on an upload GitHub did not take |
| Command `suppression-review lint` | Refuses every spelling of a suppression but one, locally and in CI |

It reads the suppressions of **Python** and **C#**, the two languages it has a parser for. CodeQL
results of other languages, GitHub Actions among them, are judged too, but a finding suppressed
there fails the check. So does one in a Python file without an extension, which CodeQL analyzes
when it begins with a `#!` line, and which neither `review` nor `lint` reads.

## The one spelling

```python
# codeql[py/weak-hash] not used for security
digest = hashlib.md5(data)
```

A comment of its own directly above the code, with a marker for each rule and then the reason; `//`
in C#. Everything else is refused, because it often has another effect than it seems to have: a list
in one marker or a rule in upper case suppresses nothing, a marker after code mostly nothing, while
`lgtm`, or a Python `noqa` without codes, can suppress every CodeQL rule. `noqa: E501` is fine.

## Setting it up

Each step names the pinned commit of a release. Dependabot moves such pins.

### 1. The review

Since 2 December 2026, GitHub blocks `pull_request_target` in public repositories unless a policy
allows it. **Do this first**: under Settings, Actions, Policies, create an active policy that
targets the workflow `.github/workflows/suppressions.yml` only and whose rule "Restrict events"
permits `pull_request_target`. Without it every run ends as `startup_failure`, under Actions only:
the pull request shows nothing. An administrator can also create it with the GitHub CLI:

```bash
gh api repos/<owner>/<repository>/actions/policies --input - <<'EOF'
{
  "name": "Allow the review of suppressions",
  "enforcement": "active",
  "conditions": {
    "workflow_path": {"include": [".github/workflows/suppressions.yml"], "exclude": []}
  },
  "rules": [
    {
      "type": "restrict_action_events",
      "parameters": {"allowed_events": ["pull_request_target"]}
    }
  ]
}
EOF
```

`.github/workflows/suppressions.yml`:

```yaml
# Runs from the default branch with a token that may write, for pull requests from forks too.
# It must never check out, install or run anything from the pull request.
name: suppressions
on:
  pull_request_target:
    branches: [main]
    # `edited` for a pull request that is pointed at another branch, which changes what it adds.
    types: [opened, synchronize, reopened, edited]
concurrency:
  group: suppressions-${{ github.event.pull_request.number }}
  cancel-in-progress: true
permissions: {}
jobs:
  review:
    name: suppressions reviewed
    # No `if:` here: a skipped check counts as passed, for every pull request with its commit. The
    # action itself writes nothing to a merged pull request.
    runs-on: ubuntu-latest
    timeout-minutes: 20
    permissions:
      contents: read
      pull-requests: write
    steps:
      - uses: mfrnd/suppression-review/review@<commit> # v0.2.0
        # Optional: also a thread for each suppression that the pull request removes.
        # with:
        #   threads-for-removed: "true"
```

| Input | Default | Meaning |
| --- | --- | --- |
| `comment-when-empty` | `false` | Write the summary comment when there is nothing to report. A comment that exists is always kept up to date |
| `threads` | `true` | With `false`, only the summary comment is written |
| `threads-for-removed` | `false` | With `true`, a suppression that is removed gets a thread too, on the old side of the diff, and the comment lists it apart from the added ones. With `threads` on `false` the comment lists it and no thread is opened |
| `exclude` | empty | Paths to skip, separated by spaces or line breaks, such as `vendor/*`. `*` stands for any text, `/` too, and `?` for one character |

`exclude` is for files that CodeQL does not analyze. **Give `judge` the same value**: only then does
it fail on a finding that a comment in an excluded path suppresses. With `exclude` in `review`
alone, such a comment passes unseen.

Output: `threads`, the number of threads the run opened.

### 2. The verdict

The jobs that analyze keep their results as artifacts named `analyzed-<language>` and upload
nothing. `.github/workflows/codeql.yml`:

```yaml
name: codeql
on:
  push:
    branches: [main]
  pull_request:
  schedule:
    - cron: "17 3 * * 1"
permissions:
  contents: read
jobs:
  analyze:
    runs-on: ubuntu-latest
    permissions:
      contents: read
      security-events: write
    env:
      # Analyze the whole code on a pull request too, not only the changed lines.
      CODEQL_ACTION_DIFF_INFORMED_QUERIES: false
    strategy:
      fail-fast: false
      matrix:
        language: [python, actions]
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          persist-credentials: false
      - uses: github/codeql-action/init@536ab0cf61cdc964bbc218ac93b5274e7c297b2c # v4.39.7
        with:
          languages: ${{ matrix.language }}
          build-mode: none
          config-file: ./.github/codeql/codeql-config.yml
      - uses: github/codeql-action/analyze@536ab0cf61cdc964bbc218ac93b5274e7c297b2c # v4.39.7
        with:
          category: /language:${{ matrix.language }}
          output: analyzed
          upload: failure-only
      - uses: actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9 # v7.0.2
        with:
          name: analyzed-${{ matrix.language }}
          path: analyzed
          if-no-files-found: error
  verdict:
    name: code scanning passed
    needs: analyze
    # Also after a failed analysis: a skipped check would not hold a merge.
    if: ${{ !cancelled() }}
    runs-on: ubuntu-latest
    timeout-minutes: 20
    permissions:
      contents: read
      security-events: write
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          persist-credentials: false
      - uses: mfrnd/suppression-review/judge@<commit> # v0.2.0
        with:
          analysis: ${{ needs.analyze.result }}
```

A compiled language needs its build between `init` and `analyze`, on whatever system it builds on.
The job name `verdict` is part of the key by which GitHub follows its alerts: another name makes
new ones.

**The analysis has to cover the whole code.** On a pull request, CodeQL's action otherwise has most
data-flow queries leave out a finding that neither starts nor ends on a line that the pull request
added or changed. A pull request that only removes a check, or only a suppression, could pass, and
the finding would show after the merge. `judge` refuses such results. `init` reads the variable, and
`analyze` uses the setup of `init`.

CodeQL reads suppressions only when its query for them runs. `.github/codeql/codeql-config.yml`:

```yaml
queries:
  - uses: security-and-quality
packs:
  python: [codeql/python-queries:AlertSuppression.ql]
  csharp: [codeql/csharp-queries:AlertSuppression.ql]
```

| Input | Default | Meaning |
| --- | --- | --- |
| `analysis` | required | The result of the job that analyzes. Anything but `success` fails |
| `fail-on-findings` | `true` | With `false`, findings that nothing suppresses are only shown |
| `fail-on-unused` | `true` | With `false`, suppressions that suppress nothing are only shown. A suppression inside a C# `#if` never fails, as CodeQL finds nothing in a branch that is not compiled |
| `exclude` | empty | Paths whose suppressions are neither checked nor known, as for `review` |

Outputs: `findings` and `suppressed`, two numbers.

On a pull request, the suppressed findings are left out of the upload, so that none becomes an
alert. On a push and on the schedule everything is uploaded, and the alert of each suppressed
finding is dismissed with the reason from its comment. An alert dismissed this way is opened again
once the code no longer suppresses it, and gets the new reason when that is reworded. Alerts that a
person dismissed stay as they are. A run whose commit is no longer the newest of its branch opens
none again and changes no reason; that waits for the next run.

### 3. The ruleset

For the default branch, require resolved conversations and the checks `code scanning passed` and
`suppressions reviewed`. The second one can be required only after it has run once.

Requiring branches to be up to date before merging is recommended. The review compares with the
commit where a branch left its target. So a branch that is behind can bring back a suppression that
the target has removed since, without a thread: either it moved the suppression within its file, or
it holds the commits of the removal and puts the suppression back. In a stack of pull requests,
where each points at the branch of the one before, the second case gets its thread: GitHub points
the next one at the default branch when it deletes that branch after the merge, and the review runs
then.

A merge queue is not supported: `pull_request_target` does not run for one, so the check
`suppressions reviewed` would never report there.

### 4. The lint

```bash
uvx suppression-review lint          # the files git tracks in this folder
uv add --dev suppression-review      # pinned by the project's own lock
```

`--exclude 'vendor/* gen/*'` skips paths, as the input `exclude` of both actions does. `judge` runs
the same lint, so CI needs no step of its own for it.

## Suppressions that get a thread

The two versions of each changed file are compared: that of the pull request, and that of the
commit where its branch left the target. A suppression is the same in both when **its rule, its
comment and the line of code under it** read the same, apart from indentation. For a comment in a
place where `lint` refuses it, such as after code, the whole file has to read the same.

- A new suppression gets a thread, and so does a suppression with another reason, another rule or
  another line of code under it.
- A suppression that moved within its file, or together with its renamed file, gets no thread. A
  suppression that moved to another file gets a thread.
- A thread of the review is deleted when its suppression is gone, unless somebody answered in it or
  resolved it.
- A removed suppression gets a thread only with `threads-for-removed`. With or without a thread,
  `judge` fails if its finding is still there. A suppression counts as removed when nothing takes
  its place: the same suppression in any file, or a suppression of the same rule in its file for the
  same line or with the same comment. Each added suppression takes the place of only one other. A
  removal that GitHub takes no thread for is marked in the comment and does not fail the check.
- A file whose suppressions cannot be read gets a thread of its own. Such a file is not UTF-8, is a
  symbolic link or a submodule, or holds a text that looks like a suppression but does not parse, or
  not for certain as the compiler reads it. See [C# that cannot be read](#c-that-cannot-be-read).
- A merged pull request gets none, also when its title or text is edited.
- Only the first line of code under the comment is compared. A change further down in the same
  statement gets no thread.

## C# that cannot be read

The grammar does not know all of C#. `lint` and both actions refuse a file that they cannot read if
it may hold a suppression, so that none goes unseen. Known causes:

- An `#if` around less than a whole declaration or statement, such as an enum member, a `case`, an
  argument or a modifier. Move the `#if` around the whole of it.
- `$""`, for which `""` does the same, and `allows ref struct`.
- A variable named `with`. Give it another name.
- Text that the grammar may read on over the end of its line: a directive that ends in `/` or `\`,
  as `#region src/` does, or has a `/*`, and a string or comment that a branch of an `#if` leaves
  open.

## Pull requests from forks

- **They get the same review.** It runs from the default branch, so no pull request can change it.
- **They can cancel it, but not pass that way.** A workflow in the pull request may use the review's
  concurrency group. The canceled or missing check then holds the merge, unless an earlier review
  passed the same commit. As a check belongs to a commit and not to a pull request, the review fails
  while two open pull requests have the same head commit.
- **They cannot run code in it.** Their files are fetched as Git objects and read as text. Nothing
  is checked out, and no hook, filter, attribute or submodule of theirs has an effect.
- **The author of a pull request may resolve its threads.** On a pull request from a fork, a
  resolved thread is no approval. The summary comment lists every suppression, also when its thread
  is resolved or deleted.
- **They can change `code scanning passed`**, as every check that runs on `pull_request`, because
  its workflow file comes from the pull request. Set "Require approval for all external
  contributors" under Settings, Actions, and read changes under `.github/` before approving a run.

## Code that runs

Both actions install [tree-sitter](https://tree-sitter.github.io) and its two grammars from this
repository's `uv.lock`, by hash and from wheels only, and nothing else. The uv that does it is the
version in `uv.lock`, and `astral-sh/setup-uv` checks its checksum: against the list it holds, or
for a newer version against the one uv publishes. The review's token may write to pull requests and
read the repository; it cannot push or merge. GitHub's behavior beyond its documentation is
described in
[docs/github-behaviour.md](https://github.com/mfrnd/suppression-review/blob/main/docs/github-behaviour.md).

## Origin

The code comes from the tools of [KeePassGate](https://github.com/mfrnd/KeePassGate), at commit
`39de3b953`, of which [grocy-mcp-ng](https://github.com/mfrnd/grocy-mcp-ng) had a copy. It was made
smaller here so that both can share it. Threads and comments that those tools wrote are recognized.

CodeQL is a trademark of GitHub, Inc. This project is not affiliated with GitHub, nor
endorsed by it.

MIT license, see [LICENSE](https://github.com/mfrnd/suppression-review/blob/main/LICENSE).
