"""The review: what needs a thread, and what is written to the pull request, over real HTTP."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from pathlib import Path

import pytest
from conftest import SUBMODULE, Repository
from standin import BOT, RATE, Failure, StandIn

from suppression_review import cli, review
from suppression_review.github import GitHub, RefusedError
from suppression_review.objects import Objects
from suppression_review.reader import read
from suppression_review.review import Note, find

ONE = "# codeql[py/x] the reason\nx = 1\n"
MARK = "<!-- code-scanning: {} -->"


# Suppressions that need a thread


def _find(
    repository: Repository,
    tmp_path: Path,
    base: Mapping[str, str | bytes],
    head: Mapping[str, str | bytes],
    renamed: dict[str, str] | None = None,
    links: tuple[str, ...] = (),
    exclude: tuple[str, ...] = (),
    removed: bool = False,
) -> list[tuple[str, int, str]]:
    repository.commit("refs/heads/base", base)
    repository.commit("refs/heads/head", head, links)
    objects = Objects(tmp_path / "objects", f"{repository.server}/o/r.git")
    commits = objects.fetch("refs/heads/base"), objects.fetch("refs/heads/head")
    notes = find(objects, *commits, renamed or {}, exclude, removed)
    return sorted((n.path, n.line, n.key.split(":")[0]) for n in notes)


def test_a_suppression_is_new_when_its_text_or_the_code_under_it_is(
    repository: Repository, tmp_path: Path
) -> None:
    far = "y = 2\n" * 9
    cases = {
        "added": ("", ONE, [1]),
        "another reason": (ONE, ONE.replace("the reason", "another reason"), [1]),
        "another rule": (ONE, ONE.replace("py/x", "py/y"), [1]),
        "other code": (ONE, ONE.replace("x = 1", "x = 2"), [1]),
        "moved": (ONE, far + ONE, []),
        "indented": (ONE, "if y:\n    # codeql[py/x] the reason\n    x = 1\n", []),
        "taken away": (ONE, "x = 1\n", []),
        # A second equal one is new, wherever it stands, and is the one that is named.
        "second below": (ONE + far, ONE + far + ONE, [12]),
        "second above": (far + ONE, ONE + far + ONE, [1]),
        # Code taken away between a comment and other code puts the comment over that code.
        "code taken away": ("# codeql[py/x] the reason\ny = 2\nx = 1\n", ONE, [1]),
        # A marker shown as ignored was not accepted as a suppression, nor after any other code.
        "ignored, then not": ("x = 1  # codeql[py/x] r\ny = 2\n", "# codeql[py/x] r\ny = 2\n", [1]),
        "ignored, other code": (
            "if y:\n    y()  # codeql[py/x] r\n    x = 1\n",
            "if y:\n    y()\nelse:  # codeql[py/x] r\n    x = 1\n",
            [3],
        ),
        "every rule": ("x = 1\n", "x = 1  # noqa\n", [1]),
        "every rule, other code": ("x = 1  # noqa\n", "x = 2  # noqa\n", [1]),
    }
    before = {f"{name}.py": case[0] for name, case in cases.items()}
    after = {f"{name}.py": case[1] for name, case in cases.items()}
    expected = [(f"{name}.py", n, "added") for name, case in cases.items() for n in case[2]]
    assert _find(repository, tmp_path, before, after) == sorted(expected)


def test_a_suppression_is_removed_when_no_other_takes_its_place(
    repository: Repository, tmp_path: Path
) -> None:
    other = "# codeql[py/x] something else\ny = 2\n"
    two = "# codeql[py/x] codeql[py/y] two\nx = 3\n"
    cases = {
        "taken away": (ONE, "x = 1\n", [1]),
        "with its line": ("y = 2\n" + ONE, "y = 2\n", [2]),
        "another in its place": (ONE, other, [1]),
        "one rule of two": (two, two.replace(" codeql[py/y]", ""), [1]),
        "every rule": ("x = 1  # noqa\n", "x = 1\n", [1]),
        "another reason": (ONE, ONE.replace("the reason", "another reason"), []),
        "other code": (ONE, ONE.replace("x = 1", "x = 2"), []),
        "moved": (ONE, "y = 2\n" * 9 + ONE, []),
        "one of two twins": (ONE + "y = 2\n" * 9 + ONE, "x = 1\n" + "y = 2\n" * 9 + ONE, [1]),
        "one of two with one reason": (ONE + ONE.replace("1", "2"), ONE + "x = 2\n", [3]),
        "two for one, the line first": (
            ONE + ONE.replace("the reason", "another reason").replace("1", "2"),
            ONE.replace("1", "2"),
            [1],
        ),
        "it suppressed nothing": ("x = 1  # codeql[py/x] after code\n", "x = 1\n", []),
        "unreadable now": (ONE, "x = (\n# codeql[py/x] the reason\n", []),
        "a submodule now": (ONE, SUBMODULE, []),
    }
    before, after, expected = {}, {}, []
    for index, (name, (old, new, lines)) in enumerate(cases.items()):
        # Each has rules of its own, as one that shows up in another file has moved there.
        before[f"{name}.py"] = old.replace("py/", f"py/{index}-")
        after[f"{name}.py"] = new.replace("py/", f"py/{index}-")
        expected += [(f"{name}.py", line, "removed") for line in lines]
    found = _find(repository, tmp_path, before, after, removed=True)
    assert [f for f in found if f[2] == "removed"] == sorted(expected)
    assert ("a submodule now.py", 1, "unread") in found
    assert not [f for f in _find(repository, tmp_path, before, after) if f[2] == "removed"]


def test_a_file_that_goes_takes_its_suppressions_away_and_one_that_moves_does_not(
    repository: Repository, tmp_path: Path
) -> None:
    def one(name: str) -> str:
        return ONE.replace("the reason", name).replace("x = 1", f"x = {name!r}")

    names = ("deleted", "renamed", "moved", "text", "from", "python")
    base = {f"{name}.py": one(name) for name in names}
    head = {"new.py": one("renamed"), "into.py": one("moved"), "text.txt": one("text")}
    base |= {"skipped/a.py": one("skipped"), "into.py": "", "changed.py": one("changed")}
    head |= {"renamed and changed.py": "x = 1\n", "from.py": "", "c.cs": "class C {}\n"}
    # Of two that were equal, one moved.
    base |= {"twin.py": one("twin"), "other twin.py": one("twin")}
    head |= {"their.py": one("twin")}
    base |= {"module.py": SUBMODULE}
    renamed = {
        "new.py": "renamed.py",
        "text.txt": "text.py",
        "c.cs": "python.py",
        "renamed and changed.py": "changed.py",
    }
    found = _find(repository, tmp_path, base, head, renamed, exclude=("skipped/*",), removed=True)
    assert [path for path, _, kind in found if kind == "added"] == ["into.py", "their.py"]
    assert [path for path, _, kind in found if kind == "removed"] == [
        "deleted.py",
        "from.py",
        "python.py",
        "renamed and changed.py",
        "text.py",
        "twin.py",
    ]


def test_a_renamed_file_keeps_its_suppressions_and_a_copied_one_does_not(
    repository: Repository, tmp_path: Path
) -> None:
    base = {"old.py": ONE, "copied.py": ONE, "from.py": ONE, "to.py": "", "text.txt": ONE}
    head = {"new.py": ONE, "copied.py": ONE, "copy.py": ONE, "from.py": "", "to.py": ONE}
    renamed = {"new.py": "old.py", "copy.py": "copied.py", "code.py": "text.txt"}
    assert _find(repository, tmp_path, base, {**head, "code.py": ONE}, renamed) == [
        ("code.py", 1, "added"),
        ("copy.py", 1, "added"),
        ("to.py", 1, "added"),
    ]


def test_suppressions_a_file_had_under_an_excluded_name_are_new(
    repository: Repository, tmp_path: Path
) -> None:
    base, head = {"vendor/a.py": ONE}, {"src/a.py": ONE}
    renamed = {"src/a.py": "vendor/a.py"}
    found = _find(repository, tmp_path, base, head, renamed, exclude=("vendor/*",))
    assert found == [("src/a.py", 1, "added")]


def test_a_file_whose_suppressions_cannot_be_known_is_named(
    repository: Repository, tmp_path: Path
) -> None:
    head: dict[str, str | bytes] = {
        "broken.cs": "class C { // codeql[cs/x] reason\n void M( {\n",
        "latin.py": b"x = '\xe4'\n",
        "link.py": "code.txt",
        "module.py": SUBMODULE,
        "notes.md": "# codeql[py/x] no code\n",
        "picture.bin": b"\x00\xff",
        "window.pyw": ONE,
        "skipped/a.py": ONE,
    }
    found = _find(repository, tmp_path, {}, head, links=("link.py",), exclude=("skipped/*",))
    assert found == [
        ("broken.cs", 1, "unread"),
        ("latin.py", 1, "unread"),
        ("link.py", 1, "unread"),
        ("module.py", 1, "unread"),
        ("window.pyw", 1, "added"),
    ]


def test_a_file_that_could_not_be_read_before_has_only_new_suppressions(
    repository: Repository, tmp_path: Path
) -> None:
    broken = {"a.py": "x = (\n# codeql[py/x] the reason\n"}
    assert _find(repository, tmp_path, broken, {"a.py": ONE}) == [("a.py", 1, "added")]


def test_nothing_in_the_pull_request_changes_how_its_files_are_read(
    repository: Repository, tmp_path: Path
) -> None:
    head = {
        ".gitattributes": "*.py -diff binary filter=evil text eol=crlf\n",
        ".gitmodules": '[submodule "s"]\n\tpath = s\n\turl = file:///nowhere\n',
        "a.py": ONE + "y = 2\n" + ONE,
    }
    assert _find(repository, tmp_path, {"a.py": ONE}, head) == [("a.py", 4, "added")]


def test_more_files_than_github_lists_are_all_read(repository: Repository, tmp_path: Path) -> None:
    head = {f"f{n:04}.py": "x = 1\n" for n in range(3000)}
    head["z.py"] = ONE
    assert _find(repository, tmp_path, {}, head) == [("z.py", 1, "added")]


# The marks


@pytest.mark.parametrize(
    ("path", "text", "mark"),
    json.loads(Path(__file__).with_name("marks.json").read_text(encoding="utf-8")),
)
def test_a_mark_is_the_one_that_keepassgate_s_threads_carry(
    path: str, text: str, mark: str
) -> None:
    key = review.key_of(read(path, text.encode())[0][0])
    comment = {"body": f"Any wording.\n\n{mark}", "user": {"login": BOT}}
    assert MARK.format(key) == mark and review._mark(comment) == key


def test_a_name_or_a_rule_cannot_end_the_mark() -> None:
    hostile = f"a --> {MARK.format('added:b.py:py/x:0')}\n.py"
    text = f"# codeql[{MARK.format('x')}] {MARK.format('y')}\nx = 1\n"
    key = review.key_of(read(hostile, text.encode())[0][0])
    comment = {"body": f"Text\n\n{MARK.format(key)}", "user": {"login": BOT}}
    assert review._mark(comment) == key


# The threads and the comment


class Memory:
    """In place of `Objects`, since starting git takes most of a test's time on Windows."""

    def __init__(self) -> None:
        self.server = "file:///nowhere"
        self.commits: dict[str, Mapping[str, str | bytes]] = {}

    def __call__(self, folder: Path, url: str, token: str) -> Memory:
        return self

    def commit(self, ref: str, files: Mapping[str, str | bytes]) -> str:
        commit = hashlib.sha1(repr((ref, files)).encode()).hexdigest()
        self.commits[ref] = self.commits[commit] = files
        self.commits[f"{ref} is"] = {commit: ""}
        return commit

    def fetch(self, source: str) -> str:
        return next(iter(self.commits.get(f"{source} is", {source: ""})))

    def files(self, commit: str) -> dict[str, tuple[str, str]]:
        return {p: ("100644", f"{commit}:{p}") for p in self.commits[commit]}

    def read(self, blobs: Iterable[str]) -> dict[str, bytes]:
        texts = {b: self.commits[b[:40]][b[41:]] for b in blobs}
        return {b: t if isinstance(t, bytes) else t.encode() for b, t in texts.items()}

    def changed_lines(self, old: str, new: str) -> set[int]:
        raise AssertionError("no test here changes a file that has equal suppressions")


class Pull:
    """Pull request 7 of the stand-in, reviewed by the command as the action runs it."""

    def __init__(
        self,
        state: StandIn,
        repository: Memory | Repository,
        tmp_path: Path,
        patch: pytest.MonkeyPatch,
    ) -> None:
        self.state, self.repository = state, repository
        self._event, self._output = tmp_path / "event.json", tmp_path / "output"
        for name, value in {
            "GITHUB_API_URL": state.api,
            "GITHUB_SERVER_URL": repository.server,
            "GITHUB_REPOSITORY": "o/r",
            "GITHUB_TOKEN": "secret-token",
            "GITHUB_EVENT_PATH": str(self._event),
            "GITHUB_OUTPUT": str(self._output),
        }.items():
            patch.setenv(name, value)
        state.base = state.merge_base = repository.commit("refs/heads/main", {"a.py": "x = 0\n"})

    def push(self, files: Mapping[str, str | bytes]) -> None:
        self.state.head = self.repository.commit("refs/pull/7/head", files)
        event = {"pull_request": {"number": 7, "head": {"sha": self.state.head}}}
        self._event.write_text(json.dumps(event), encoding="utf-8")

    def review(
        self,
        threads: str = "true",
        empty: str = "false",
        exclude: str = "",
        removed: str = "false",
    ) -> tuple[int, str]:
        self._output.write_text("")
        options = ["--threads", threads, "--threads-for-removed", removed]
        options += ["--comment-when-empty", empty, "--exclude", exclude]
        code = cli.main(["review", *options])
        return code, self._output.read_text()


@pytest.fixture
def pull(state: StandIn, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Pull:
    memory = Memory()
    monkeypatch.setattr(review, "Objects", memory)
    return Pull(state, memory, tmp_path, monkeypatch)


def _many(count: int) -> dict[str, str]:
    return {"a.py": "".join(f"# codeql[py/x] reason {n}\nx = {n}\n" for n in range(count))}


def test_a_new_suppression_gets_a_thread_on_its_lines_and_a_line_in_the_comment(
    state: StandIn, repository: Repository, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pull = Pull(state, repository, tmp_path, monkeypatch)
    pull.push({"a.py": "x = 0\n" * 5 + ONE + "y = 2\n" * 5})
    assert pull.review() == (0, "threads=1\n")
    (thread,) = state.visible()
    assert (thread["path"], thread["start_line"], thread["line"]) == ("a.py", 4, 9)
    assert "`py/x`" in thread["body"] and "`the reason`" in thread["body"]
    (made,) = state.reviews.values()
    assert (made["state"], made["commit"]) == ("COMMENTED", state.head)
    (comment,) = state.comments
    assert "`a.py:6`" in comment["body"] and comment["body"].endswith(MARK.format("summary"))


def test_a_second_run_writes_nothing_twice(pull: Pull, state: StandIn) -> None:
    pull.push(_many(3))
    pull.review()
    state.requests.clear()
    assert pull.review() == (0, "threads=0\n")
    assert len(state.visible()) == 3 and len(state.comments) == 1
    assert state.writes() == ["PATCH /issues/comments/" + str(state.comments[0]["id"])]


def test_110_suppressions_arrive_in_one_review_a_second_apart(
    pull: Pull, state: StandIn, sleeps: list[float]
) -> None:
    pull.push(_many(110))
    assert pull.review() == (0, "threads=110\n")
    assert len(state.visible()) == 110 and len(state.reviews) == 1
    # The review, 110 threads, its submission and the comment: all but the first wait.
    assert sum(1 for s in sleeps if s > 0.5) == 112
    # GitHub lists 100 threads on a page.
    assert pull.review() == (0, "threads=0\n") and len(state.visible()) == 110
    resolved = state.threads[-1]["id"]
    state.resolved.add(resolved)
    pull.push({"a.py": "x = 1\n"})
    pull.review()
    assert [t["id"] for t in state.visible()] == [resolved]


@pytest.mark.parametrize(
    "failure",
    [
        Failure("submitPullRequestReview", 502, lands=True),
        Failure("submitPullRequestReview", 502),
        Failure("addPullRequestReviewThread", 502, lands=True),
        Failure("addPullRequestReviewThread", 502),
        Failure("addPullRequestReview$", 502, lands=True),
        Failure("addPullRequestReviewThread", 403, RATE),
        Failure("addPullRequestReviewThread", 200, lands=True),
        Failure("POST /issues", 502, lands=True),
        Failure("GET /pulls/7/files", 500),
    ],
    ids=lambda f: f"{f.request} {f.status} {'lands' if f.lands else ''}",
)
def test_an_answer_that_may_pass_is_waited_out_and_nothing_is_written_twice(
    pull: Pull, state: StandIn, sleeps: list[float], failure: Failure
) -> None:
    pull.push(_many(3))
    state.failures = [failure]
    assert pull.review() == (0, "threads=3\n")
    assert not state.failures and 60.0 in sleeps
    assert len(state.visible()) == 3 and len(state.reviews) == 1 and len(state.comments) == 1


def test_the_wait_that_github_names_is_kept_and_a_refusal_for_good_is_not_retried(
    github: GitHub, state: StandIn, sleeps: list[float]
) -> None:
    state.failures = [Failure("GET", 429, RATE, {"Retry-After": "7"})]
    github.request("GET", "/pulls/7")
    assert sleeps == [7.0]
    state.failures = [Failure("GET", 403, "Resource not accessible by integration")]
    with pytest.raises(RefusedError):
        github.request("GET", "/pulls/7")
    assert sleeps == [7.0]
    state.failures = [Failure("GET", 502) for _ in range(9)]
    with pytest.raises(RefusedError):
        github.request("GET", "/pulls/7")
    assert sleeps == [7.0, 60.0, 120.0, 240.0]


def test_a_review_that_a_stopped_run_left_is_deleted_first(pull: Pull, state: StandIn) -> None:
    state.reviews[77] = {"id": 77, "node_id": "R77", "state": "PENDING"}
    state.thread("half", review=77)
    pull.push(_many(2))
    assert pull.review() == (0, "threads=2\n")
    assert len(state.visible()) == 2 and 77 not in state.reviews


def test_a_pending_review_is_deleted_before_its_threads_can_count(
    pull: Pull, state: StandIn, monkeypatch: pytest.MonkeyPatch
) -> None:
    pull.push({"a.py": ONE})
    key = review.key_of(read("a.py", ONE.encode())[0][0])
    state.reviews[77] = {"id": 77, "node_id": "R77", "state": "PENDING"}
    state.thread(MARK.format(key), review=77)
    # Should GitHub show the token the comments of its own pending review.
    monkeypatch.setattr(state, "visible", lambda: state.threads)
    assert pull.review() == (0, "threads=1\n")
    assert [r["state"] for r in state.reviews.values()] == ["COMMENTED"]


def test_a_thread_that_github_reported_but_did_not_make_fails_the_check(
    pull: Pull, state: StandIn, monkeypatch: pytest.MonkeyPatch
) -> None:
    pull.push(_many(3))
    visible = state.visible
    monkeypatch.setattr(state, "visible", lambda: visible()[1:])
    assert pull.review() == (1, "threads=2\n")
    assert state.comments[0]["body"].count("**no thread**") == 1


def test_only_a_refused_line_sends_the_thread_to_the_file(
    pull: Pull, state: StandIn, capsys: pytest.CaptureFixture[str]
) -> None:
    pull.push({"a.py": ONE})
    state.failures = [Failure("addPullRequestReviewThread", 403, "No access")]
    assert pull.review()[0] == 1 and not state.visible()
    state.failures = [Failure("addPullRequestReviewThread", 422, "The diff is too large")]
    assert pull.review() == (0, "threads=1\n")
    assert state.visible()[0]["subject_type"] == "file"
    assert "The diff is too large" in capsys.readouterr().out


def test_the_thread_of_a_withdrawn_suppression_goes_unless_a_person_used_it(
    pull: Pull, state: StandIn
) -> None:
    pull.push(_many(4))
    pull.review()
    untouched, answered, resolved, kept = [t["id"] for t in state.visible()]
    state.thread("I disagree.", "somebody", in_reply_to_id=answered)
    state.resolved.add(resolved)
    foreign = state.thread("A thread of a person")
    old = state.thread("Removed.\n\n" + MARK.format("removed:a.py:py/x:0"))
    pull.push({"a.py": "# codeql[py/x] reason 3\nx = 3\n"})
    assert pull.review() == (0, "threads=0\n")
    left = {t["id"] for t in state.visible()}
    assert {answered, resolved, kept, foreign} <= left
    assert not {untouched, old} & left


def test_an_equal_suppression_added_later_gets_its_own_thread(pull: Pull, state: StandIn) -> None:
    pull.push({"a.py": ONE + "y = 0\n" * 20})
    pull.review()
    # GitHub moves the first thread with its code, or knows only where it was.
    state.threads[0].update(start_line=None, line=None, original_start_line=1, original_line=4)
    pull.push({"a.py": ONE + "y = 0\n" * 20 + ONE})
    assert pull.review() == (0, "threads=1\n")
    assert state.threads[1]["start_line"] == 21


def test_the_old_name_of_a_renamed_file_comes_from_github(pull: Pull, state: StandIn) -> None:
    state.base = state.merge_base = pull.repository.commit("refs/heads/main", {"old.py": ONE})
    renamed = {"filename": "new.py", "previous_filename": "old.py", "status": "renamed"}
    state.files = [renamed]
    pull.push({"new.py": ONE})
    assert pull.review() == (0, "threads=0\n")


def test_a_removed_suppression_gets_a_thread_on_the_old_side_when_asked_for(
    pull: Pull, state: StandIn
) -> None:
    old = "y = 0\n" * 5 + ONE + "y = 2\n" * 5
    state.base = state.merge_base = pull.repository.commit("refs/heads/main", {"a.py": old})
    pull.push({"a.py": "y = 0\n" * 5 + "x = 1\n" + "y = 2\n" * 5})
    assert pull.review() == (0, "threads=0\n") and state.writes() == []
    assert pull.review(removed="true") == (0, "threads=1\n")
    (thread,) = state.visible()
    assert (thread["side"], thread["start_line"], thread["line"]) == ("LEFT", 4, 9)
    assert "No longer suppresses" in thread["body"] and "it has to be fixed" in thread["body"]
    (comment,) = state.comments
    assert "adds: 0" in comment["body"] and "removes: 1" in comment["body"]
    assert pull.review(removed="true") == (0, "threads=0\n")
    # Put back, and it is no removal any more.
    pull.push({"a.py": old})
    assert pull.review(removed="true") == (0, "threads=0\n") and not state.visible()
    assert "adds: 0" in comment["body"] and "removes" not in comment["body"]


def test_without_threads_the_comment_still_lists_what_is_removed(
    pull: Pull, state: StandIn
) -> None:
    state.base = state.merge_base = pull.repository.commit("refs/heads/main", {"a.py": ONE})
    pull.push({"b.py": ONE.replace("py/x", "py/z")})
    assert pull.review(threads="false", removed="true") == (0, "threads=0\n")
    text = state.comments[0]["body"]
    order = [text.index(part) for part in ("adds: 1", "py/z", "removes: 1", "a.py")]
    assert order == sorted(order) and not state.visible()


def test_a_removal_without_a_place_for_its_thread_warns_and_passes(
    pull: Pull, state: StandIn, capsys: pytest.CaptureFixture[str]
) -> None:
    state.base = state.merge_base = pull.repository.commit("refs/heads/main", {"a.py": ONE})
    pull.push({"b.py": "x = 1\n"})
    state.shown = {"a.py": set()}
    assert pull.review(removed="true") == (0, "threads=1\n")
    assert "At line 1 of the old version" in state.visible()[0]["body"]
    state.threads, state.takes_files = [], False
    assert pull.review(removed="true") == (0, "threads=0\n")
    assert "`a.py:1` **no thread**" in state.comments[0]["body"]
    assert "::warning file=a.py,line=1::" in capsys.readouterr().out
    pull.push({"a.py": ONE.replace("py/x", "py/z")})
    assert pull.review(removed="true") == (1, "threads=0\n")


def test_a_mark_that_somebody_else_wrote_counts_for_nothing(pull: Pull, state: StandIn) -> None:
    pull.push({"a.py": ONE})
    key = review.key_of(read("a.py", ONE.encode())[0][0])
    state.thread(MARK.format(key), login="somebody")
    # Nor does one of the token that is quoted inside another text.
    state.thread(f"{MARK.format(key)}\n\nas somebody wrote")
    summary = {"id": 1, "body": MARK.format("summary"), "user": {"login": "somebody"}}
    state.comments.append(summary)
    assert pull.review() == (0, "threads=1\n")
    assert len(state.comments) == 2 and summary["body"] == MARK.format("summary")


def test_text_of_the_pull_request_stays_inside_its_code_span(
    pull: Pull, state: StandIn, capsys: pytest.CaptureFixture[str]
) -> None:
    evil = f"` @somebody | <b>\u202e {MARK.format('summary')} ##[error]x ::error::y"
    pull.push({"a.py": f"# codeql[py/x] {evil}\nx = 1\n", "::error::`@z.py": ONE})
    pull.review()
    texts = [t["body"] for t in state.visible()] + [state.comments[0]["body"]]
    for text in texts:
        shown = text.rsplit("<!-- code-scanning: ", 1)[0]
        assert "@" not in shown and "<" not in shown and "\u202e" not in shown
        assert shown.count("`") % 2 == 0
    printed = capsys.readouterr().out.splitlines()
    assert not [line for line in printed if line.lstrip().startswith("::") or "##[" in line]


def test_where_github_takes_no_line_the_file_gets_the_thread(pull: Pull, state: StandIn) -> None:
    state.shown = {"a.py": set()}
    pull.push({"a.py": "y = 0\n" * 9 + ONE})
    assert pull.review() == (0, "threads=1\n")
    (thread,) = state.visible()
    assert thread["subject_type"] == "file" and "line 10" in thread["body"]


def test_where_github_takes_no_thread_at_all_the_check_fails_and_names_it(
    pull: Pull, state: StandIn, capsys: pytest.CaptureFixture[str]
) -> None:
    state.shown, state.takes_files = {"a.py": set()}, False
    pull.push({"a.py": ONE})
    assert pull.review() == (1, "threads=0\n")
    assert "`a.py:1` **no thread**" in state.comments[0]["body"]
    assert "::error file=a.py,line=1::" in capsys.readouterr().out
    assert not state.reviews


def test_with_nothing_to_report_nothing_is_written_but_a_comment_is_kept_true(
    pull: Pull, state: StandIn
) -> None:
    pull.push({"a.py": "x = 1\n"})
    assert pull.review() == (0, "threads=0\n")
    pull.push({"a.py": ONE, "b/c.py": ONE})
    assert pull.review(exclude="b/* a.py") == (0, "threads=0\n")
    assert state.writes() == []
    pull.push({"a.py": "x = 1\n"})
    pull.review(empty="true")
    assert "adds: 0" in state.comments[0]["body"]
    pull.push({"a.py": ONE})
    pull.review(threads="false")
    assert "adds: 1" in state.comments[0]["body"] and not state.visible()
    pull.push({"a.py": "x = 1\n"})
    pull.review()
    assert "adds: 0" in state.comments[0]["body"]


def test_a_run_for_an_older_commit_writes_nothing_and_does_not_pass(
    pull: Pull, state: StandIn
) -> None:
    pull.push({"a.py": ONE})
    state.head = "f" * 40
    assert pull.review() == (1, "threads=0\n")
    assert state.writes() == []


def test_a_commit_that_two_open_pull_requests_share_does_not_pass(
    pull: Pull, state: StandIn, capsys: pytest.CaptureFixture[str]
) -> None:
    pull.push({"a.py": ONE})
    state.others = [
        {"number": n, "state": "open", "head": {"sha": f"{n:040}"}} for n in range(100, 250)
    ]
    assert pull.review()[0] == 0
    state.others[-1]["head"]["sha"] = state.head
    assert pull.review()[0] == 1
    assert "Pull request 249 has the same head commit" in capsys.readouterr().out


def test_a_merged_pull_request_gets_nothing_and_passes_unless_an_open_one_has_its_commit(
    pull: Pull, state: StandIn
) -> None:
    pull.push({"a.py": ONE})
    state.state, state.merged = "closed", True
    assert pull.review(empty="true") == (0, "threads=0\n")
    state.others = [{"number": 8, "state": "open", "head": {"sha": state.head}}]
    assert pull.review()[0] == 1
    assert state.writes() == []


def test_a_closed_pull_request_is_reviewed_since_it_can_be_reopened(
    pull: Pull, state: StandIn
) -> None:
    pull.push({"a.py": ONE})
    state.state = "closed"
    assert pull.review() == (0, "threads=1\n")


def test_a_suppression_the_target_branch_lost_since_is_not_new(pull: Pull, state: StandIn) -> None:
    state.merge_base = pull.repository.commit("refs/heads/fork", {"a.py": ONE})
    pull.push({"a.py": ONE + "y = 2\n"})
    assert pull.review() == (0, "threads=0\n")


def test_a_commit_that_git_does_not_serve_yet_fails(pull: Pull, state: StandIn) -> None:
    pull.push({"a.py": ONE})
    pull.repository.commit("refs/pull/7/head", {"a.py": "x = 1\n"})
    assert pull.review()[0] == 1
    assert state.writes() == []


def test_a_token_that_may_not_write_fails_the_check(
    pull: Pull, state: StandIn, capsys: pytest.CaptureFixture[str]
) -> None:
    pull.push({"a.py": ONE})
    message = "Resource not accessible by integration"
    state.failures = [Failure("addPullRequestReview$", 403, message)]
    assert pull.review()[0] == 1
    assert f"::error::GitHub answered 403: {message}" in capsys.readouterr().out


def test_a_very_long_list_still_fits_into_a_comment() -> None:
    notes = [Note("a.py", n, f"k{n}", "**Suppresses**", "r" * 999) for n in range(500)]
    text = review.summary(notes, [])
    assert len(text) < 65_536 and "more, for which this comment has no room" in text


def test_git_does_not_obey_the_environment(
    repository: Repository, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    commit = repository.commit("refs/heads/main", {"a.py": ONE})
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "elsewhere"))
    monkeypatch.setenv("GIT_OBJECT_DIRECTORY", str(tmp_path / "elsewhere"))
    objects = Objects(tmp_path / "objects", f"{repository.server}/o/r.git")
    assert list(objects.files(objects.fetch(commit))) == ["a.py"]
    assert not (tmp_path / "elsewhere").exists()


def test_git_starts_no_maintenance_that_could_outlive_it(
    repository: Repository, tmp_path: Path
) -> None:
    commit = repository.commit("refs/heads/main", {"a.py": ONE, "b.py": "x = 1\n"})
    objects = Objects(tmp_path / "objects", f"{repository.server}/o/r.git")
    trace = tmp_path / "trace"
    objects._environment["GIT_TRACE2_EVENT"] = str(trace)
    blobs = [blob for _, blob in objects.files(objects.fetch(commit)).values()]
    objects.read(blobs)
    objects.changed_lines(*blobs)
    # Git writes down each program before it starts it, and so do the programs it starts.
    events = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
    started = [event["argv"] for event in events if event["event"] == "child_start"]
    assert started  # The other side of the fetch at least, or the trace is empty.
    assert not [argv for argv in started if {"maintenance", "gc"} & set(argv)]


def test_the_token_reaches_git_in_no_command_line(tmp_path: Path) -> None:
    objects = Objects(tmp_path / "objects", "https://example.com/o/r.git", "secret-token")
    environment = objects._environment
    assert environment["GIT_CONFIG_KEY_0"] == "http.https://example.com/o/r.git.extraheader"
    assert "secret-token" not in str(environment)
