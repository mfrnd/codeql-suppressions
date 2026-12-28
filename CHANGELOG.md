# Changelog

The format is that of [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). While the version
begins with 0, a minor version may change inputs or behavior.

## [0.2.1] - 2026-12-28

### Changed

- `CONTRIBUTING.md` has rules for wording, titles and files, and the CI refuses a commit message
  with a link to a session or the footer of a tool
- The documentation, the help, the messages and the texts that the review posts follow the rules for
  wording, such as American spelling

### Fixed

- An edit of a merged pull request no longer opens threads or writes a comment there. The check
  still fails if an open pull request has the same head commit

## [0.2.0] - 2026-12-28

### Changed

- **`judge` refuses results that do not cover the whole code**, as CodeQL's action writes them for a
  pull request by default. One that only took away a check, or a suppression, could pass with a
  finding that showed after the merge. The job that analyzes needs
  `CODEQL_ACTION_DIFF_INFORMED_QUERIES: false` in its `env`, as the README shows. Add it together
  with this version, or before: without it, pull requests fail the check.
- **Some C# files that were read before are reported as unreadable**, if they may hold a
  suppression: the grammar 0.24 does not know an `#if` around less than a whole declaration or
  statement, `$""`, `allows ref struct` or a variable named `with`. The same goes for text that it
  may read on over the line where it ends for the compiler, such as the name in `#region src/`. The
  README says what to do.

### Fixed

- A suppression in the `#elif` or `#else` of a C# `#if` is no longer passed over in silence, as the
  version 0.25 of the C# grammar takes them for plain text. The grammar is now 0.24. A suppression
  inside an `#if` under which CodeQL finds nothing is shown but does not fail `judge`, since the
  branch may not have been compiled.
- A reason that is reworded in the code reaches its alert in the Security tab, which kept the old
  one.
- `judge` no longer fails when GitHub dismisses an alert but answers with an error, or when another
  run has just dismissed it. GitHub refuses to dismiss an alert twice, so `judge` now reads the
  alert before it tries again or gives up.
- Of two runs of `judge` on a branch, the one for the older commit no longer opens alerts again. It
  could open what the newer one had dismissed.

## [0.1.1] - 2026-12-27

### Fixed

- The review no longer fails now and then with `Directory not empty` when it deletes its temporary
  folder. `git fetch` left maintenance running in the background, which with Git 2.56 can still be
  repacking in that folder. The review now fetches without it.

## [0.1.0] - 2026-12-26

### Added

- The action `review`: a thread on every CodeQL suppression that a pull request adds, and a comment
  that lists them. It works on pull requests from forks. With `threads-for-removed`, a suppression
  that is taken away gets a thread and a line in the comment too.
- The action `judge`: uploads the results of CodeQL, and fails on a finding that nothing suppresses,
  on a suppression that suppresses nothing, on one that was not recognized, on a failed analysis and
  on an upload that GitHub did not take. On the default branch it dismisses the alerts of suppressed
  findings with the reason from the code.
- The command `suppression-review lint`: refuses every spelling of a suppression but one.
