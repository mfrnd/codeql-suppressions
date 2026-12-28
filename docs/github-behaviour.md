# Behavior of GitHub and CodeQL

The code relies on the behavior below, which the documentation leaves out or describes differently.
Each entry names the place where it was seen:

- **probe**: measured on 29 to 31 October 2026 in `codeql-suppression-probe`, a public repository
  made for it, with `github/codeql-action` 4.39.1 and CodeQL 2.27.3. The full record is in
  KeePassGate's branch `spikes/codeql-suppressions`, in `RESULTS.md`.
- **trial**: measured on 26 December 2026 in the same repository, with both actions of this
  repository.
- **rerun**: measured on 28 December 2026 in the same repository. An older CodeQL run on `main` was
  run again after the newer one, and small results for the two commits were uploaded in both orders.
- **KeePassGate**: seen in that repository's own runs or threads.
- **docs**: GitHub's documentation or public GraphQL schema, read and not tried.

## Reviews and threads

| Behavior | Seen in | Effect on the code |
| --- | --- | --- |
| A review that arrives with 81 comments or more is refused at once: 403, "secondary rate limit", no `retry-after`, nothing made. The same for a pending review of 112. It lifts within four minutes | probe, KeePassGate | Opens an empty pending review and adds the threads one by one |
| Threads added to a pending review one second apart are taken; 92 in a row were | probe | `GAP` in `github.py`, for every write |
| GitHub takes 0.25 to 0.33 seconds for each comment. After about ten seconds it answers 502, and finishes the review all the same | probe | After a 5xx, waits and reads the outcome before it tries again |
| Submitting a pending review of 113 threads was answered 502, and done | probe | The same |
| A pending review can be opened with no comment through GraphQL | trial | Opens it so |
| A user has one pending review on a pull request | probe, trial | Deletes a pending review that a stopped run left. In the trial, a run canceled on the way to 110 threads was repeated, and each was there once |
| A check belongs to a commit, so two pull requests with the same head commit share it. A newer push leaves the check of the old commit as it is | docs | Fails for both, and for a commit that is no longer the head |
| A job that an `if:` skips counts as passed for a required check | docs; the skipped runs in grocy-mcp-ng | Decides in the action, not in the workflow, that a merged pull request needs no review, and only after the look for an open pull request with the same commit. A closed one that is not merged is reviewed, as it can be reopened |
| Without a policy that allows it, a run on `pull_request_target` ends as `startup_failure`, and the pull request shows nothing of it | trial | The README has the policy |
| A workflow that a fork's pull request adds shares the concurrency groups of the others, and can cancel the review. Its check then ends as canceled. A run that is canceled while it still waits leaves no check, so an earlier check of the same commit still counts | trial; run 52312845648 of grocy-mcp-ng | A canceled or missing check holds the merge, unless an earlier review passed the same commit |
| When GitHub deletes the branch of a merged pull request, it points the pull requests based on it at the target of the merged one, and `edited` is sent. Deleting the branch through the API closes them instead | trial | The workflow in the README listens to `edited` |
| `addPullRequestReviewThread` answers a line outside the diff with no thread **and no error** | probe | Takes an answer without a thread as a refusal |
| A thread goes only on lines that GitHub's own diff shows: changed ones and three around them, also in a file marked `linguist-generated` or `-diff`. A range that leaves its hunk is refused with 422 | probe, trial | Shows two lines above the comment and three below, which is always inside |
| A rename that changes nothing takes no thread on any line. A file of 25,000 new lines answers 422, "diff is too large"; one of 5,000 takes its threads, although the list of files has no diff for it | probe | Falls back to a thread on the whole file |
| A thread on the old side of the diff is taken like one on the new side, also in a deleted file, and in a renamed one under its new name | probe, trial, KeePassGate | Puts the thread of a removed suppression there |
| A comment on the whole file is a thread, which a merge waits for like any other | probe | |
| The token of the review may delete a thread it opened. It may **not** resolve one: `FORBIDDEN` with status 200, unless it holds `contents: write` | probe | Deletes threads whose suppression is gone |
| A push that changes the lines of a thread leaves it unresolved, and its `line` becomes null | probe, docs | Compares marks, and reads `original_line` |
| Comment ids no longer fit into 32 bits, so GraphQL's `databaseId` cannot hold them. `fullDatabaseId` can, as a string | KeePassGate, docs | Reads `fullDatabaseId` |
| The list of a pull request's files ends at 3,000 | docs | Compares the two trees; the list only gives the old names of renamed files |

Not measured: a comment on the whole of a deleted file.

## Code scanning

| Behavior | Seen in | Effect on the code |
| --- | --- | --- |
| CodeQL marks a suppressed finding in its results, and code scanning makes an alert of it all the same | probe | `prepare` leaves it out for a pull request; `verdict` dismisses the alert elsewhere |
| One upload of a folder takes the results of several languages, each under its own category | trial | Uploads once |
| The upload, and reading its outcome, work with the token of a pull request from a fork | trial | Does the same for every pull request |
| The upload of a pull request is cut to the lines it changed. A finding whose suppression was removed does not show there | probe | Judges CodeQL's own files |
| On a pull request, CodeQL's action has most data-flow queries report only a flow that starts or ends on an added or changed line, and writes `diff-informed` into the property `incrementalMode` of the results. `CODEQL_ACTION_DIFF_INFORMED_QUERIES: false` for `init` switches it off | source of 4.39.7; the mark in runs of grocy-mcp-ng, none with the variable in one of KeePassGate | Refuses results with that property |
| The property is `overlay` when the action analyzed only changed files on top of an older database. The queries may then miss a flow between files that did not change. By itself, the action does so on a pull request only together with the above; `CODEQL_OVERLAY_DATABASE_MODE` can force it | source of 4.39.7 and of CodeQL's data-flow library, not tried | The same |
| An upload can end in an error although the step that made it passed | probe | Reads the state of the upload and the error of each analysis |
| A dismissed alert stays dismissed when its finding is no longer suppressed, or is gone | probe | Opens it again; GitHub then closes it if it is fixed, at once, so that it reads `fixed` and never `open` |
| An edit to the flagged line or a line after it makes a new alert. An edit above it does not | probe | Dismisses again on every run |
| To dismiss an alert that is dismissed is refused with 400, "Alert is already dismissed." | KeePassGate | Opens it first, to give it another reason, and reads the alert before a second try |
| A dismissal comment of more than 280 characters is refused with 422 | probe | Cuts it |
| `GET /commits/<ref>` takes a full ref with its slashes encoded, gives the commit of an annotated tag, and answers 422 for a ref that does not exist | this repository, grocy-mcp-ng | Asks it whether a run was overtaken |
| Of several uploads for a branch in one category, the last one counts, also when it is for an older commit. A finding that only the newer commit has then reads `fixed`, a finding that only the older commit has is open, and the newest instance of each alert that both have names the older commit. A dismissed alert stays dismissed | rerun | Opens no alert again in a run whose commit is not the newest of its branch |
| Findings with the same rule, place and fingerprint are one alert, also when their uploads have different categories | rerun | Takes an alert for the language whose category its newest instance has |

So when a run for an older commit uploads after the newest run did, some alerts are wrong until the
next run. Two of these cases come from `judge`, and are rare enough to be left:

- The older run uploads before the newest one reads the alerts, which then name the older commit.
  The newest run opens those that `judge` had dismissed, and dismisses none. If the older run judges
  after that, it dismisses again the alerts of the findings that its own commit suppresses, with the
  reason given there.
- The older run dismisses the alerts of the findings that only its own commit suppresses.

Not to open an alert whose place is still suppressed would help in the first case, but leave another
alert wrong: an edit to a flagged line makes a new alert, and the old one at the same place would
stay dismissed as long as the suppressed finding is on that line. A check of which run uploaded
last, after the alerts are read and before an alert is opened, would avoid the wrong opening without
that.

## Comments that CodeQL takes for a suppression

`tests/vectors.json` holds 58 cases with CodeQL's own answers, written by `tests/make_vectors.py`,
and the tests hold the reader to them. The surprising cases:

- **A list in one marker suppresses nothing**: `codeql[a, b]`. Two markers in one comment suppress
  both rules.
- **The rule's case counts, that of the keyword does not.** Spaces inside the brackets are trimmed.
- **`codeql[...]` covers the next line**, and only when no statement or expression stands before it
  on its own line. After `else:`, `finally:` or a `/* */` it does cover it. The reader takes every
  marker after other text for ignored, and `lint` refuses them all.
- **Of two such comments above each other, only the lower one covers code.**
- **Only ASCII letters count as letters.** A `codeql[...]` right after an e with an accent
  suppresses, and a space beyond ASCII before the bracket makes it no marker.
- **`lgtm[...]` covers its own line, and the next one too when it stands alone.** A bare `lgtm`
  covers every rule there, at the start of a comment or after a `;`.
- **A Python `noqa` without codes suppresses every rule on its line.** `noqa: E501` does not.
- **A `/* */` over several lines suppresses nothing.** A `/* */` on a single line does, and so does
  `///`.
- **A `.pyw` file is analyzed as Python**, and so is a file without an extension whose `#!` line
  names Python.

All of it was seen with CodeQL 2.27.7 run locally, and most of it in the probe too.
