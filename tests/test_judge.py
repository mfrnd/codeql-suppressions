"""The verdict on what CodeQL wrote, what is uploaded of it, and the alerts kept dismissed."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from standin import Failure, StandIn

from suppression_review import cli

SHA = "c" * 40
CODE = "# codeql[py/x] the reason\nx = 1\ny = 2\n"


def _result(
    line: int, suppressed: bool = False, rule: str = "py/x", path: str = "a.py"
) -> dict[str, Any]:
    where = {"artifactLocation": {"uri": path}, "region": {"startLine": line}}
    return {
        "ruleId": rule,
        "message": {"text": "a finding\n::error::x"},
        "locations": [{"physicalLocation": where}],
        "suppressions": [{"kind": "inSource"}] if suppressed else [],
    }


def _alert(number: int, line: int, state: str, comment: str | None = None, **more: Any) -> Any:
    latest = {
        "category": "/language:python",
        "commit_sha": SHA,
        "location": {"path": "a.py", "start_line": line},
    }
    return {
        "number": number,
        "state": state,
        "rule": {"id": "py/x"},
        "dismissed_comment": comment,
        "most_recent_instance": {**latest, **more},
    }


class Judge:
    """The action `judge` over one Python file and one SARIF file."""

    def __init__(self, folder: Path, state: StandIn, patch: pytest.MonkeyPatch) -> None:
        self.root, self.analyzed = folder / "code", folder / "analyzed"
        self.upload, self.output, self.summary = folder / "up", folder / "out", folder / "sum"
        self.root.mkdir()
        self.patch = patch
        for name, value in {
            "GITHUB_API_URL": state.api,
            "GITHUB_REPOSITORY": "o/r",
            "GITHUB_TOKEN": "secret-token",
            "GITHUB_OUTPUT": str(self.output),
            "GITHUB_STEP_SUMMARY": str(self.summary),
            "GITHUB_REF": "refs/heads/main",
            "GITHUB_SHA": SHA,
            "GITHUB_EVENT_NAME": "pull_request",
        }.items():
            patch.setenv(name, value)

    def write(self, code: str, *results: dict[str, Any], language: str = "python") -> None:
        (self.root / "a.py").write_text(code, encoding="utf-8", newline="\n")
        subprocess.run(["git", "init", "--quiet"], cwd=self.root, check=True)
        subprocess.run(["git", "add", "a.py"], cwd=self.root, check=True)
        rules = [{"id": "py/x", "properties": {"security-severity": "7.5"}}]
        run = {
            "automationDetails": {"id": f"/language:{language}/"},
            "tool": {"driver": {"rules": []}, "extensions": [{"rules": rules}]},
            "results": list(results),
        }
        file = self.analyzed / f"analyzed-{language}" / f"{language}.sarif"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps({"runs": [run]}), encoding="utf-8")

    def prepare(self) -> int:
        options = ["--analyzed", str(self.analyzed), "--upload", str(self.upload)]
        return cli.main(["prepare", *options])

    def verdict(
        self, findings: str = "true", unused: str = "true", sarif: str = "id", exclude: str = ""
    ) -> int:
        self.output.write_text("")
        options = ["--analyzed", str(self.analyzed), "--root", str(self.root)]
        options += ["--fail-on-findings", findings, "--fail-on-unused", unused]
        return cli.main(["verdict", *options, "--sarif-id", sarif, "--exclude", exclude])


@pytest.fixture
def judge(tmp_path: Path, state: StandIn, monkeypatch: pytest.MonkeyPatch) -> Judge:
    return Judge(tmp_path, state, monkeypatch)


def test_the_check_passes_when_every_finding_is_suppressed_by_a_comment(judge: Judge) -> None:
    judge.write(CODE, _result(2, suppressed=True))
    assert judge.verdict() == 0
    assert judge.output.read_text() == "suppressed=1\nfindings=0\n"
    assert "| `py/x` | 7.5 | 1 |" in judge.summary.read_text()


@pytest.mark.parametrize(
    ("code", "results", "expected", "options"),
    [
        (CODE, [_result(2, True), _result(3)], "a.py,line=3::py/x: a finding%0A", "findings"),
        (CODE, [], "a.py,line=1::This suppresses nothing", "unused"),
        (CODE, [_result(3)], "a.py,line=1::This suppresses nothing", ""),
        (CODE.replace("py/x", "py/y"), [_result(2, True)], "that nobody was shown", ""),
        ("x = 1  # noqa\n", [_result(1, True)], "`noqa` without codes", ""),
        ("x = (  # noqa\n", [_result(1, True)], "cannot be read", ""),
    ],
    ids=["finding", "unused", "elsewhere", "not recognized", "refused spelling", "unreadable"],
)
def test_the_check_fails_and_shows_the_line(
    judge: Judge,
    capsys: pytest.CaptureFixture[str],
    code: str,
    results: list[dict[str, Any]],
    expected: str,
    options: str,
) -> None:
    judge.write(code, *results)
    assert judge.verdict() == 1
    assert expected in capsys.readouterr().out
    # Only these two can be set to pass.
    assert judge.verdict("false" if options == "findings" else "true") == (options != "findings")
    assert judge.verdict(unused="false") == (options != "unused")


@pytest.mark.parametrize("branches", [("int a;", "int b;"), ("[X]", "[Y]")])
@pytest.mark.parametrize(("compiled", "other"), [(5, 7), (8, 4)], ids=["#if", "#else"])
def test_a_suppression_in_a_branch_that_was_not_compiled_passes(
    judge: Judge,
    capsys: pytest.CaptureFixture[str],
    branches: tuple[str, str],
    compiled: int,
    other: int,
) -> None:
    marker = "// codeql[cs/x] the reason"
    lines = ["class C", "{", "#if NET", marker, branches[0], "#else", marker, branches[1]]
    (judge.root / "a.cs").write_text("\n".join([*lines, "#endif", "void M() { }", "}", ""]))
    judge.write("", _result(compiled, True, rule="cs/x", path="a.cs"), language="csharp")
    subprocess.run(["git", "add", "a.cs"], cwd=judge.root, check=True)
    assert judge.verdict() == 0
    assert f"::notice file=a.cs,line={other}::CodeQL has no" in capsys.readouterr().out


def test_a_finding_suppressed_in_an_excluded_path_fails_the_check(
    judge: Judge, capsys: pytest.CaptureFixture[str]
) -> None:
    judge.write("x = 1  # noqa\n")
    assert judge.verdict() == 1
    assert judge.verdict(exclude="gen/* a.p?") == 0
    judge.write(CODE, _result(2, suppressed=True))
    assert judge.verdict() == 0
    capsys.readouterr()
    assert judge.verdict(exclude="a.*") == 1
    assert "a.py,line=2::CodeQL suppresses" in capsys.readouterr().out


def test_a_marker_for_every_rule_accounts_for_the_finding_on_its_line(
    judge: Judge, capsys: pytest.CaptureFixture[str]
) -> None:
    judge.write("x = 1  # noqa\n", _result(1, suppressed=True))
    judge.verdict()
    printed = capsys.readouterr().out
    assert "without codes" in printed
    assert "nobody was shown" not in printed and "suppresses nothing" not in printed


def test_a_marker_after_other_text_is_not_reported_as_unused(
    judge: Judge, capsys: pytest.CaptureFixture[str]
) -> None:
    judge.write("if a:\n    b()\nelse:  # codeql[py/x] r\n    x = 1\n", _result(4, suppressed=True))
    assert judge.verdict() == 1
    printed = capsys.readouterr().out
    assert "a.py,line=3::after code" in printed and "suppresses nothing" not in printed


def test_a_name_and_a_message_stay_inside_their_places(
    judge: Judge, capsys: pytest.CaptureFixture[str]
) -> None:
    judge.write(CODE, _result(3, path="a%20b,c%3A100%25.py"))
    judge.verdict()
    assert "::error file=a b%2Cc%3A100%25.py,line=3::py/x: a finding%0A" in capsys.readouterr().out
    assert "`a b,c:100%.py:3`" in judge.summary.read_text(encoding="utf-8")


def test_a_suppression_in_a_language_that_was_not_analyzed_is_not_unused(judge: Judge) -> None:
    judge.write(CODE, language="actions")
    assert judge.verdict() == 0


@pytest.mark.parametrize(
    ("sarif", "analyses", "status"),
    [
        ("", [{"error": ""}], "complete"),
        ("id", [{"error": ""}], "failed"),
        ("id", [{"error": ""}], "pending"),
        ("id", [{"error": ""}, {"error": "Unknown Error"}], "complete"),
        ("id", [], "complete"),
    ],
)
def test_an_upload_that_did_not_land_fails_the_check(
    judge: Judge, state: StandIn, sarif: str, analyses: list[dict[str, Any]], status: str
) -> None:
    judge.write(CODE, _result(2, suppressed=True))
    state.sarif, state.analyses = {"processing_status": status, "errors": ["x"]}, analyses
    assert judge.verdict(sarif=sarif) == 1


def test_a_pull_request_uploads_only_unsuppressed_findings_and_main_all(judge: Judge) -> None:
    judge.write(CODE, _result(2, suppressed=True), _result(3))
    assert judge.prepare() == 0
    written = judge.upload / "python.sarif"
    (run,) = json.loads(written.read_text())["runs"]
    assert [
        r["locations"][0]["physicalLocation"]["region"]["startLine"] for r in run["results"]
    ] == [3]
    assert run["automationDetails"]["id"] == "/language:python/"

    judge.patch.setenv("GITHUB_EVENT_NAME", "push")
    judge.upload = judge.upload / "main"
    assert judge.prepare() == 0
    (file,) = judge.analyzed.rglob("*.sarif")
    assert (judge.upload / "python.sarif").read_bytes() == file.read_bytes()


def test_an_analysis_that_wrote_nothing_or_one_name_twice_is_refused(judge: Judge) -> None:
    judge.analyzed.mkdir()
    with pytest.raises(SystemExit, match="No SARIF"):
        judge.prepare()
    judge.write(CODE)
    (judge.analyzed / "python.sarif").write_text("{}")
    with pytest.raises(SystemExit, match="same name"):
        judge.prepare()


@pytest.mark.parametrize("event", ["pull_request", "push"])
@pytest.mark.parametrize("mode", ["diff-informed", "overlay", "diff-informed,overlay"])
def test_an_analysis_of_less_than_the_whole_code_is_refused(
    judge: Judge, mode: str, event: str
) -> None:
    judge.write(CODE, _result(2, suppressed=True))
    (file,) = judge.analyzed.rglob("*.sarif")
    sarif = json.loads(file.read_text())
    sarif["runs"][0]["properties"] = {"incrementalMode": mode}
    file.write_text(json.dumps(sarif))
    judge.patch.setenv("GITHUB_EVENT_NAME", event)
    for step in (judge.prepare, judge.verdict):
        with pytest.raises(SystemExit, match="CODEQL_ACTION_DIFF_INFORMED_QUERIES"):
            step()


def test_the_dismissed_alerts_are_those_the_code_suppresses(judge: Judge, state: StandIn) -> None:
    ours = "Suppressed in code: x"
    current = ("Suppressed in code: " + "why " * 99)[:280].strip()
    state.alerts = [
        _alert(1, 2, "open"),
        _alert(2, 3, "open"),
        _alert(3, 2, "open", commit_sha="old"),
        _alert(4, 2, "open", category="/language:other"),
        _alert(5, 2, "dismissed", current),
        _alert(6, 3, "dismissed", ours),
        _alert(7, 2, "dismissed", ours, commit_sha="old"),
        _alert(8, 3, "dismissed", "a person's reason"),
        _alert(9, 3, "dismissed", ours, category="/language:other"),
    ]
    judge.write(CODE.replace("the reason", "why " * 99), _result(2, True), _result(3))
    judge.verdict()
    assert state.writes() == []

    judge.patch.setenv("GITHUB_EVENT_NAME", "push")
    judge.verdict()
    states = {a["number"]: a["state"] for a in state.alerts}
    assert [n for n, s in states.items() if s == "open"] == [2, 3, 4, 6, 7]
    assert len(state.writes()) == 3
    assert state.alerts[0]["dismissed_reason"] == "won't fix"
    comment = state.alerts[0]["dismissed_comment"]
    assert comment == current
    # A change already made is not made again.
    judge.verdict()
    assert len(state.writes()) == 3


def test_a_reason_reworded_in_the_code_reaches_its_alert(judge: Judge, state: StandIn) -> None:
    state.alerts = [_alert(1, 2, "dismissed", "Suppressed in code: as it was")]
    judge.write(CODE, _result(2, suppressed=True))
    judge.patch.setenv("GITHUB_EVENT_NAME", "push")
    assert judge.verdict() == 0
    assert state.alerts[0]["state"] == "dismissed"
    assert state.alerts[0]["dismissed_comment"] == "Suppressed in code: the reason"
    assert len(state.writes()) == 2


@pytest.mark.parametrize("lands", [True, False])
def test_a_change_to_an_alert_that_got_no_clear_answer_is_made_once(
    judge: Judge, state: StandIn, lands: bool
) -> None:
    state.alerts = [_alert(1, 2, "dismissed", "Suppressed in code: as it was")]
    state.failures = [Failure("PATCH /code-scanning/alerts/1", 502, lands=lands) for _ in range(2)]
    judge.write(CODE, _result(2, suppressed=True))
    judge.patch.setenv("GITHUB_EVENT_NAME", "push")
    assert judge.verdict() == 0
    assert state.alerts[0]["dismissed_comment"] == "Suppressed in code: the reason"
    # It is opened and then dismissed. Only what did not land is sent again, here two times.
    assert len(state.writes()) == (2 if lands else 4)


@pytest.mark.parametrize(
    ("answers", "status"),
    [
        ([(400, True)], 0),
        ([(502, False), (502, False), (502, False), (502, True)], 0),
        ([(403, False)], 1),
    ],
    ids=["another run was first", "the last try landed", "refused"],
)
def test_a_refusal_counts_only_when_the_alert_is_not_as_wanted(
    judge: Judge, state: StandIn, answers: list[tuple[int, bool]], status: int
) -> None:
    state.alerts = [_alert(1, 2, "open")]
    state.failures = [
        Failure("PATCH /code-scanning/alerts/1", s, lands=done) for s, done in answers
    ]
    judge.write(CODE, _result(2, suppressed=True))
    judge.patch.setenv("GITHUB_EVENT_NAME", "push")
    assert judge.verdict() == status
    assert (state.alerts[0]["state"] == "dismissed") == (status == 0)


def test_an_alert_that_is_fixed_once_opened_is_opened_once(judge: Judge, state: StandIn) -> None:
    gone = _alert(1, 2, "dismissed", "Suppressed in code: x")
    state.alerts = [{**gone, "fixed_at": "2026-12-26T02:49:24Z"}]
    state.failures = [Failure("PATCH /code-scanning/alerts/1", 502, lands=True)]
    judge.write("x = 1\n")
    judge.patch.setenv("GITHUB_EVENT_NAME", "push")
    assert judge.verdict() == 0
    assert state.alerts[0]["state"] == "fixed" and len(state.writes()) == 1


@pytest.mark.parametrize("main", ["d" * 40, None], ids=["overtaken", "branch deleted"])
def test_a_run_for_a_commit_no_longer_the_newest_opens_nothing_again(
    judge: Judge, state: StandIn, main: str | None
) -> None:
    state.main = main
    ours = "Suppressed in code: the reason"
    state.alerts = [
        # The alert that the newer commit's run dismissed, and one that only this run may see.
        _alert(1, 2, "dismissed", ours, commit_sha="d" * 40),
        _alert(2, 2, "open"),
    ]
    judge.write(CODE, _result(2, suppressed=True))
    judge.patch.setenv("GITHUB_EVENT_NAME", "push")
    assert judge.verdict() == 0
    assert [a["state"] for a in state.alerts] == ["dismissed", "dismissed"]
    assert len(state.writes()) == 1


def test_an_alert_whose_suppression_nobody_was_shown_stays_open(
    judge: Judge, state: StandIn
) -> None:
    state.alerts = [_alert(1, 2, "open")]
    judge.write(CODE, _result(2, suppressed=True))
    judge.patch.setenv("GITHUB_EVENT_NAME", "push")
    assert judge.verdict(exclude="a.py") == 1
    assert state.writes() == []


def test_a_switch_that_is_neither_true_nor_false_is_refused(judge: Judge) -> None:
    judge.write(CODE, _result(2))
    with pytest.raises(SystemExit):
        judge.verdict(findings="False")
