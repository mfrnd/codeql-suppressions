# Changelog

The format is that of [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). While the version
begins with 0, a minor version may change inputs or behaviour.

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
