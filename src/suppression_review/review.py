"""Opens a review thread on every suppression that a pull request adds.

The two versions of each changed C# and Python file are read whole, and their suppressions are
compared. A suppression is the same in both when its rule, its comment and the code it covers read
the same, wherever in the file it stands. So a suppression that only moved within its file, or with
it, gets no thread, and a suppression with another reason, rule or line of code under it does. A
suppression that moved to another file is new there.

When asked to, it does the same for every suppression that a pull request removes without a
replacement: the same suppression elsewhere, or another for the same line or with the same comment.

A thread is known by a mark at the end of its text, which holds the file, the rule and a hash of the
comment and the code. A later run opens only the threads that are missing, and deletes its own
threads whose suppression is gone.

The check that a run gives belongs to the head commit. So a run fails whenever that commit could
pass unreviewed in an open pull request. A merged pull request gets nothing and passes.
"""

from __future__ import annotations

import hashlib
import re
import tempfile
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import partial
from operator import attrgetter
from pathlib import Path
from typing import Any

from .github import GitHub, RefusedError
from .objects import Objects
from .reader import RULE, Suppression, UnreadableError, excluded, language_of, read
from .text import annotate, code, log

# The workflow's token. Marks are taken from nobody else: anybody may write a comment.
AUTHOR = "github-actions[bot]"
_MARK = re.compile(r"<!-- code-scanning: (.+) -->\s*\Z")
_SUMMARY = "summary"
_SUMMARY_LIMIT = 60_000  # GitHub takes 65,536 characters in a comment.
_REGULAR = ("100644", "100755")
_REMOVED = "If its finding is still there, it has to be fixed now, or the check on it fails."

_REVIEW = """
mutation($pull: ID!, $commit: GitObjectID!) {
  addPullRequestReview(input: {pullRequestId: $pull, commitOID: $commit}) {
    pullRequestReview { id fullDatabaseId }
  }
}"""
_THREAD = """
mutation($review: ID!, $path: String!, $body: String!, $subject: PullRequestReviewThreadSubjectType,
         $line: Int, $side: DiffSide, $startLine: Int, $startSide: DiffSide) {
  addPullRequestReviewThread(input: {pullRequestReviewId: $review, path: $path, body: $body,
      subjectType: $subject, line: $line, side: $side, startLine: $startLine,
      startSide: $startSide}) {
    thread { id }
  }
}"""
_SUBMIT = """
mutation($review: ID!) {
  submitPullRequestReview(input: {pullRequestReviewId: $review, event: COMMENT}) {
    pullRequestReview { id }
  }
}"""
_RESOLVED = """
query($owner: String!, $name: String!, $number: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      reviewThreads(first: 100, after: $after) {
        pageInfo { hasNextPage endCursor }
        nodes { isResolved comments(first: 1) { nodes { fullDatabaseId } } }
      }
    }
  }
}"""


@dataclass(frozen=True)
class Note:
    """The subject of a thread: a suppression, or a file whose suppressions cannot be read.

    `first` and `last` are the lines the thread shows, None for the whole file. They and `line` are
    those of the old version where the suppression is `removed`.
    """

    path: str
    line: int
    key: str
    title: str
    reason: str
    first: int | None = None
    last: int | None = None
    removed: bool = False


def _safe(text: str) -> str:
    # A name may hold characters that would end the mark. Ordinary names stay as they are, so that
    # marks written by earlier versions are recognized.
    return "".join(
        c if c.isprintable() and c not in "<>" else "".join(f"%{b:02X}" for b in _bytes(c))
        for c in text
    )


def _bytes(text: str) -> bytes:
    return text.encode("utf-8", "surrogateescape")


def key_of(suppression: Suppression, kind: str = "added") -> str:
    """Give the key that the mark of a suppression's thread holds."""
    text = f"{suppression.comment}\n{suppression.target}"
    digest = hashlib.sha256(text.encode()).hexdigest()[:12]
    return f"{kind}:{_safe(suppression.path)}:{_safe(suppression.rule)}:{digest}"


def added(
    base: list[Suppression], head: list[Suppression], changed_lines: Callable[[], set[int]]
) -> list[Suppression]:
    """Give the suppressions of `head` that `base` does not have.

    Among several equal suppressions, `changed_lines` identifies the one that was added.
    """

    def same(s: Suppression) -> tuple[str, str, str]:
        return s.rule, s.comment, s.target

    before = Counter(same(s) for s in base)
    groups: dict[tuple[str, str, str], list[Suppression]] = {}
    for suppression in head:
        groups.setdefault(same(suppression), []).append(suppression)
    new = []
    for text, twins in groups.items():
        count = max(0, len(twins) - before[text])
        if 0 < count < len(twins):
            lines = changed_lines()
            twins.sort(key=lambda s: lines.isdisjoint({s.line, *s.covers}))
        new += twins[:count]
    return sorted(new, key=lambda s: s.line)


def taken_away(gone: list[Suppression], new: list[Suppression]) -> list[Suppression]:
    """Give those of `gone` that none of `new` replaces. Each of `new` replaces only one.

    A suppression is replaced by the same one in any file, and in its own file by one of the same
    rule for the same line or with the same comment. The loss of an ignored one does not count.
    """
    left, spare = [s for s in gone if s.covers], list(new)
    for alike in (
        attrgetter("rule", "target", "comment"),
        attrgetter("path", "rule", "target"),
        attrgetter("path", "rule", "comment"),
    ):
        for old in list(left):
            if instead := next((s for s in spare if alike(s) == alike(old)), None):
                left.remove(old)
                spare.remove(instead)
    return left


def find(
    objects: Objects,
    base: str,
    head: str,
    renamed: dict[str, str],
    exclude: Sequence[str] = (),
    with_removed: bool = False,
) -> list[Note]:
    """Give a note for each suppression that the commit `head` has and `base` does not.

    `with_removed` adds a note for each suppression of `base` that `head` does not replace.

    The changed files come from the two trees, which have no limit; GitHub's list of files, which
    ends at 3,000, is needed only for the old name of each `renamed` file.
    """
    old, new = objects.files(base), objects.files(head)

    def reviewed(path: str) -> bool:
        return language_of(path) is not None and not excluded(path, exclude)

    # The name of each file, and its blob now and before, empty where there is none to compare.
    changed: list[tuple[str, str, str]] = []
    notes = []
    compared = set()
    for path, (mode, blob) in new.items():
        if (mode, blob) == old.get(path) or not reviewed(path):
            continue
        if mode not in _REGULAR:
            notes.append(_unreadable(path, blob, "it is a link or a submodule, and not a file"))
            continue
        name = renamed.get(path, path)
        if name in new:  # A file that is still there was copied, and its copy suppresses anew.
            name = path
        mode, before = old.get(name, ("", ""))
        known = mode in _REGULAR and language_of(name) == language_of(path) and reviewed(name)
        changed.append((path, blob, before if known else ""))
        if known:
            compared.add(name)
    if with_removed:
        for path, (mode, blob) in old.items():
            if path not in new and path not in compared and mode in _REGULAR and reviewed(path):
                changed.append((path, "", blob))
    blobs = (b for _, now, was in changed for b in (now, was) if b)
    contents = {"": b"", **objects.read(blobs)}
    all_new: list[Suppression] = []
    gone: list[Suppression] = []
    for path, now, was in changed:
        try:
            head_has, _ = read(path, contents[now])
        except UnreadableError as error:
            notes.append(_unreadable(path, now, str(error)))
            continue
        try:
            base_has, _ = read(path, contents[was])
        except UnreadableError:
            base_has = []
        new_ones = added(base_has, head_has, partial(objects.changed_lines, was, now))
        notes += [_note(s, contents[now]) for s in new_ones]
        all_new += new_ones
        if with_removed:
            gone += added(head_has, base_has, partial(objects.changed_lines, now, was))
    olds = {path: contents[was] for path, _, was in changed}
    return notes + [_note(s, olds[s.path], removed=True) for s in taken_away(gone, all_new)]


def _unreadable(path: str, blob: str, why: str) -> Note:
    title = "**The suppressions of this file cannot be read**"
    return Note(path, 1, f"unread:{_safe(path)}:{blob[:12]}", title, why)


def _note(suppression: Suppression, file: bytes, removed: bool = False) -> Note:
    rule = suppression.rule
    what = "No longer suppresses" if removed else "Suppresses"
    title = f"**{what} {'every rule' if rule == '*' else code(rule)}**"
    if RULE.fullmatch(rule):
        page = f"{language_of(suppression.path)}/{rule.replace('/', '-')}"
        title += f" ([about the rule](https://codeql.github.com/codeql-query-help/{page}/))"
    if not suppression.covers:
        title += ", in a place where `lint` refuses it"
    # The comment or the line under it is changed, and GitHub shows three lines around a change, so
    # these are lines it takes a thread on.
    first, last = max(1, suppression.line - 2), min(len(file.splitlines()), suppression.line + 3)
    return Note(
        suppression.path,
        suppression.line,
        key_of(suppression, "removed" if removed else "added"),
        title,
        suppression.reason,
        first,
        last,
        removed,
    )


@dataclass
class _Threads:
    """The review's own threads on a pull request, by the key in the mark of each."""

    marked: list[tuple[str, dict[str, Any]]]
    answered: set[int]

    def missing(self, notes: list[Note]) -> list[Note]:
        """Give the notes without a thread; equal notes are counted, and matched by the line."""
        groups: dict[str, list[Note]] = {}
        for note in notes:
            groups.setdefault(note.key, []).append(note)
        missing = []
        for key, twins in groups.items():
            have = [_lines(t) for k, t in self.marked if k == key]
            twins.sort(key=lambda n: any(n.line in lines for lines in have))
            missing += twins[: max(0, len(twins) - len(have))]
        return missing


def _mark(comment: dict[str, Any]) -> str | None:
    found = _MARK.search(str(comment.get("body") or ""))
    if found is None or (comment.get("user") or {}).get("login") != AUTHOR:
        return None
    return found[1]


def _lines(thread: dict[str, Any]) -> range:
    # GitHub gives no line for a thread whose code a later push changed, but its original line.
    last = thread.get("line") or thread.get("original_line") or 0
    first = thread.get("start_line") or thread.get("original_start_line") or last
    return range(min(first, last), last + 1)


def _threads(github: GitHub, number: int) -> _Threads:
    comments = github.pages(f"/pulls/{number}/comments")
    marked = [(k, c) for c in comments if not c.get("in_reply_to_id") and (k := _mark(c))]
    return _Threads(marked, {c["in_reply_to_id"] for c in comments if c.get("in_reply_to_id")})


def _pending(github: GitHub, number: int) -> list[dict[str, Any]]:
    return [r for r in github.pages(f"/pulls/{number}/reviews") if r["state"] == "PENDING"]


def open_threads(github: GitHub, pull: dict[str, Any], commit: str, notes: list[Note]) -> None:
    """Open a thread for each note, all in one review.

    One review is one notification. It is filled while it is pending, since GitHub refuses a review
    that arrives with more than 80 comments, and nobody sees it before it is whole.
    """
    pending = partial(_pending, github, pull["number"])
    reviews = f"/pulls/{pull['number']}/reviews"
    wanted = {"pull": pull["node_id"], "commit": commit}
    if made := github.graphql(_REVIEW, wanted, lambda: bool(pending())):
        review = made["addPullRequestReview"]["pullRequestReview"]
        node, path = review["id"], f"{reviews}/{review['fullDatabaseId']}"
    else:
        review = pending()[0]
        node, path = review["node_id"], f"{reviews}/{review['id']}"

    opened = 0

    def add(note: Note, on_lines: bool) -> bool:
        nonlocal opened
        side, old, after = "RIGHT", "", ""
        if note.removed:
            side, old, after = "LEFT", " of the old version", f"\n\n{_REMOVED}"
        where = f"\n\nAt line {note.line}{old}, on which GitHub takes no thread."
        body = (
            f"{note.title}: {code(note.reason)}{'' if on_lines or note.first is None else where}"
            f"{after}\n\nResolve this thread to accept it.\n\n<!-- code-scanning: {note.key} -->"
        )
        thread: dict[str, Any] = {"review": node, "path": note.path, "body": body}
        if on_lines:
            thread |= {"subject": "LINE", "line": note.last, "side": side}
            if note.first != note.last:
                thread |= {"startLine": note.first, "startSide": side}
        else:
            thread["subject"] = "FILE"
        try:
            answer = github.graphql(
                _THREAD, thread, lambda: len(github.pages(f"{path}/comments")) > opened
            )
        except RefusedError as refusal:
            if refusal.status == 422:
                log(f"No thread at {note.path}:{note.line}. {refusal}")
                return False
            raise
        # GitHub answers a line that its diff does not show with no thread and no error.
        landed = not answer or bool((answer["addPullRequestReviewThread"] or {}).get("thread"))
        opened += landed
        return landed

    for note in notes:
        if note.first is None or not add(note, True):
            add(note, False)
    if opened:
        # GitHub answers 502 to a review that takes it more than ten seconds, and submits it.
        github.graphql(_SUBMIT, {"review": node}, lambda: not pending())
    else:
        github.request("DELETE", path, done=lambda: not pending())


def delete_gone(github: GitHub, number: int, threads: _Threads, notes: list[Note]) -> int:
    """Delete the review's threads whose suppression is gone, and give their number.

    A merge would wait for them for nothing. A thread that somebody answered in or resolved stays.
    """
    keys = {n.key for n in notes}
    gone = [c["id"] for k, c in threads.marked if k not in keys and c["id"] not in threads.answered]
    if not gone:
        return 0
    deleted = 0
    for thread in set(gone) - _resolved(github, number):
        try:
            github.request("DELETE", f"/pulls/comments/{thread}")
        except RefusedError as refusal:
            if refusal.status != 404:
                raise
        deleted += 1
    return deleted


def _resolved(github: GitHub, number: int) -> set[int]:
    owner, name = github.repository.split("/")
    variables: dict[str, Any] = {"owner": owner, "name": name, "number": number, "after": None}
    resolved: set[int] = set()
    while True:
        data = github.graphql(_RESOLVED, variables)
        threads = data["repository"]["pullRequest"]["reviewThreads"]
        for thread in threads["nodes"]:
            if thread["isResolved"]:
                resolved |= {int(c["fullDatabaseId"]) for c in thread["comments"]["nodes"]}
        if not threads["pageInfo"]["hasNextPage"]:
            return resolved
        variables["after"] = threads["pageInfo"]["endCursor"]


def summary(notes: list[Note], nowhere: list[Note]) -> str:
    """Write the comment that lists the suppressions the pull request adds and removes."""
    new, removed = [n for n in notes if not n.removed], [n for n in notes if n.removed]
    parts = [f"### CodeQL suppressions that this pull request adds: {len(new)}\n"]
    if nowhere:
        parts.append(
            f"**GitHub took no thread for {len(nowhere)} of those below, marked there.**\n"
        )
    size = 0
    for group in (new, removed):
        if group is removed and removed:
            parts.append(f"\n### CodeQL suppressions that it removes: {len(removed)}\n")
        if group:
            parts += ["| Place | Suppression | Reason |", "| --- | --- | --- |"]
        for index, note in enumerate(group):
            missing = " **no thread**" if note in nowhere else ""
            where = code(f"{note.path}:{note.line}")
            row = f"| {where}{missing} | {note.title} | {code(note.reason)} |"
            size += len(row) + 1
            if size > _SUMMARY_LIMIT:
                left = len(group) - index
                parts.append(f"\nAnd {left} more, for which this comment has no room.")
                break
            parts.append(row)
    return "\n".join([*parts, "", f"<!-- code-scanning: {_SUMMARY} -->"])


def write_summary(github: GitHub, number: int, text: str, new: bool) -> None:
    """Bring the summary comment up to date, or write it when there is none and `new` is set."""
    comments = f"/issues/{number}/comments"

    def existing() -> list[int]:
        return [c["id"] for c in github.pages(comments) if _mark(c) == _SUMMARY]

    if found := existing():
        github.request("PATCH", f"/issues/comments/{found[0]}", {"body": text})
    elif new:
        github.request("POST", comments, {"body": text}, lambda: bool(existing()))


def review(
    github: GitHub,
    server: str,
    token: str,
    event: dict[str, Any],
    *,
    threads: bool,
    threads_for_removed: bool,
    comment_when_empty: bool,
    exclude: Sequence[str],
) -> tuple[bool, int]:
    """Review the pull request of `event`.

    Gives whether the check passes, which takes that every added suppression was shown unless the
    pull request is merged, and the number of threads opened.
    """
    number, head = event["pull_request"]["number"], event["pull_request"]["head"]["sha"]
    listed = github.pages(f"/pulls/{number}/files")
    renamed = {f["filename"]: f["previous_filename"] for f in listed if f["status"] == "renamed"}
    with tempfile.TemporaryDirectory() as folder:
        objects = Objects(Path(folder), f"{server}/{github.repository}.git", token)
        fetched = objects.fetch(f"refs/pull/{number}/head")
        # Asked last: while this is still the event's commit, all of the above was about it.
        pull = github.request("GET", f"/pulls/{number}")
        if pull["head"]["sha"] != head:
            annotate("error", "The pull request has a newer commit, whose own run reviews it.")
            return False, 0
        if fetched != head:
            annotate("error", "GitHub does not serve the commit of this pull request yet. Re-run.")
            return False, 0
        for other in github.pages("/pulls?state=open"):
            if other["head"]["sha"] == head and other["number"] != number:
                text = (
                    f"Pull request {other['number']} has the same head commit, so that one check "
                    "would count for both. Close one of them, or push another commit, and re-run."
                )
                annotate("error", text)
                return False, 0
        # Only now, since this check counts for an open pull request with the same commit too. A
        # closed one that is not merged is reviewed, as it can be reopened and keeps the check.
        if pull["merged"]:
            log("The pull request is merged, so there is nothing to review.")
            return True, 0
        compared = github.request("GET", f"/compare/{pull['base']['sha']}...{head}?per_page=1")
        base = objects.fetch(compared["merge_base_commit"]["sha"])
        notes = find(objects, base, head, renamed, exclude, threads_for_removed)

    missing: list[Note] = []
    nowhere: list[Note] = []
    if threads:
        # Left by a run that was stopped. GitHub allows one for each user.
        for left in _pending(github, number):
            path = f"/pulls/{number}/reviews/{left['id']}"
            github.request("DELETE", path, done=lambda: not _pending(github, number))
        there = _threads(github, number)
        if missing := there.missing(notes):
            open_threads(github, pull, head, missing)
            # The threads GitHub has now, whatever it answered.
            nowhere = _threads(github, number).missing(notes)
        deleted = delete_gone(github, number, there, notes)
        log(f"{deleted} threads deleted, since their suppressions are gone.")
    write_summary(github, number, summary(notes, nowhere), bool(notes) or comment_when_empty)
    opened = len(missing) - len(nowhere)
    removed = sum(n.removed for n in notes)
    log(f"{len(notes) - removed} suppressions added, {removed} removed, {opened} threads opened.")
    for note in nowhere:
        # A removal hides nothing, so it does not hold the merge. Its line is not in the new file.
        kind, line = ("warning", 1) if note.removed else ("error", note.line)
        annotate(kind, "GitHub took no thread for this suppression.", note.path, line)
    return all(n.removed for n in nowhere), opened
