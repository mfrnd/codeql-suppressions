"""Judges the findings of CodeQL, from the SARIF files it wrote.

CodeQL marks a finding that a comment suppresses as `inSource`. Code scanning ignores that mark and
would make an alert of it. So the analysis uploads nothing; `prepare` writes the upload, and
`verdict` decides whether the check passes. It judges CodeQL's own files, since GitHub cuts the
upload of a pull request to the lines it changed.
"""

from __future__ import annotations

import json
import shutil
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote

from .github import GitHub, RefusedError
from .reader import Problem, Suppression, language_of
from .text import annotate, code

# Begins the comment of every dismissal made here, by which it is recognized later.
_DISMISSED = "Suppressed in code: "
_DISMISSED_LIMIT = 280  # GitHub refuses a longer comment.


@dataclass(frozen=True)
class Finding:
    """One result of the analysis. `severity` is a number for a security finding, else empty."""

    rule: str
    path: str
    line: int
    message: str
    severity: str
    suppressed: bool

    @property
    def place(self) -> tuple[str, int, str]:
        """The place that a finding, the suppression over it and its alert share."""
        return self.path, self.line, self.rule


@dataclass(frozen=True)
class Log:
    """One SARIF file of CodeQL: a language, the category of its upload, and the findings."""

    language: str
    category: str
    findings: list[Finding]


def _suppressed(result: dict[str, Any]) -> bool:
    return any(s.get("kind") == "inSource" for s in result.get("suppressions", []))


def _files(analyzed: Path) -> list[Path]:
    files = sorted(analyzed.rglob("*.sarif"))
    if not files:
        raise SystemExit(f"::error::No SARIF file under {analyzed}: there is nothing to judge.")
    if len({f.name for f in files}) < len(files):
        raise SystemExit("::error::Two SARIF files have the same name; each language writes one.")
    return files


def _runs(file: Path) -> dict[str, Any]:
    # The file as CodeQL wrote it, refused where it may leave out findings in unchanged code.
    sarif: dict[str, Any] = json.loads(file.read_text(encoding="utf-8"))
    for run in sarif["runs"]:
        if mode := run.get("properties", {}).get("incrementalMode"):
            raise SystemExit(
                f"::error::{code(file.name)} is no analysis of the whole code but {code(mode)}, so "
                "a finding away from the change could go unseen. Set "
                "`CODEQL_ACTION_DIFF_INFORMED_QUERIES: false` in the `env` of the job that "
                "analyzes, as the README shows."
            )
    return sarif


def logs(analyzed: Path) -> list[Log]:
    """Read every SARIF file under `analyzed`."""
    read = []
    for file in _files(analyzed):
        findings, category = [], ""
        for run in _runs(file)["runs"]:
            category = run.get("automationDetails", {}).get("id", "").rstrip("/")
            tool = run["tool"]
            severity = {
                rule["id"]: rule.get("properties", {}).get("security-severity", "")
                for part in [tool["driver"], *tool.get("extensions", [])]
                for rule in part.get("rules", [])
            }
            for result in run["results"]:
                where = result["locations"][0]["physicalLocation"]
                findings.append(
                    Finding(
                        result["ruleId"],
                        unquote(where["artifactLocation"]["uri"]),
                        where.get("region", {}).get("startLine", 1),
                        result["message"]["text"],
                        severity.get(result["ruleId"], ""),
                        _suppressed(result),
                    )
                )
        read.append(Log(file.stem, category, findings))
    return read


def prepare(analyzed: Path, upload: Path, pull_request: bool) -> None:
    """Write the files to upload into `upload`.

    For a pull request the suppressed findings are left out, so that none becomes an alert there.
    Otherwise everything is uploaded, and `keep_dismissed` dismisses the alerts of those.
    """
    files = _files(analyzed)
    upload.mkdir(parents=True)
    for file in files:
        sarif = _runs(file)
        if not pull_request:
            shutil.copyfile(file, upload / file.name)
            continue
        for run in sarif["runs"]:
            run["results"] = [r for r in run["results"] if not _suppressed(r)]
        (upload / file.name).write_text(json.dumps(sarif), encoding="utf-8")


def upload_error(github: GitHub, sarif: str) -> str:
    """Give the error of an upload that GitHub did not take; empty when it took the upload.

    The step that uploads can pass although GitHub could not process the file.
    """
    if not sarif:
        return "nothing was uploaded"
    upload = github.request("GET", f"/code-scanning/sarifs/{quote(sarif, safe='')}")
    if upload["processing_status"] != "complete":
        return f"{upload['processing_status']}: {upload.get('errors')}"
    analyses = github.pages(f"/code-scanning/analyses?sarif_id={quote(sarif, safe='')}")
    if not analyses:
        return "it made no analysis"
    return "; ".join(a["error"] for a in analyses if a["error"])


def _change_alert(github: GitHub, number: int, change: dict[str, str]) -> None:
    # GitHub refuses to dismiss an alert twice, so it is read before a second try. An alert
    # whose finding is gone reads `fixed` once it is opened, so only `dismissed` is certain.
    address = f"/code-scanning/alerts/{number}"

    def done() -> bool:
        dismissed = github.request("GET", address)["state"] == "dismissed"
        return bool(dismissed == (change["state"] == "dismissed"))

    try:
        github.request("PATCH", address, change, done)
    except RefusedError:
        # Another run may have made the change since the alerts were listed, or the last try did.
        if not done():
            raise


def is_newest(github: GitHub, ref: str, commit: str) -> bool:
    """Check that `ref` is still at `commit`; a ref deleted meanwhile is not."""
    try:
        newest = github.request("GET", f"/commits/{quote(ref, safe='')}")
    except RefusedError as refusal:
        if refusal.status != 422:
            raise
        return False
    return bool(newest["sha"] == commit)


def keep_dismissed(
    github: GitHub,
    log: Log,
    suppressions: list[Suppression],
    ref: str,
    commit: str,
    *,
    newest: bool,
) -> tuple[int, int]:
    """Bring the dismissed alerts of one language in line with the suppressions in the code.

    GitHub keeps an alert dismissed when its finding goes. An alert dismissed here is opened again
    once the code no longer suppresses it, and GitHub then closes it if it is fixed. An alert whose
    reason was reworded in the code is dismissed anew. An alert that a person dismissed is left
    alone, and an alert whose suppression nobody was shown stays open.

    Without `newest`, a newer commit overtook this run, and the alerts that its run dismissed would
    look here as if they were no longer suppressed. So nothing is opened then. The alerts of the
    findings that this commit suppresses are still dismissed, since the newer commit may get no run.
    """
    suppressed = {f.place for f in log.findings if f.suppressed}
    reasons = {(s.path, line, s.rule): s.reason for s in suppressions for line in s.covers}
    counts = [0, 0]
    for state in ("open", "dismissed") if newest else ("open",):
        query = f"ref={quote(ref, safe='')}&state={state}&tool_name=CodeQL"
        for alert in github.pages(f"/code-scanning/alerts?{query}"):
            latest = alert["most_recent_instance"]
            path, line = latest["location"]["path"], latest["location"]["start_line"]
            place = (path, line, alert["rule"]["id"])
            if latest["category"] != log.category:
                continue
            reason = reasons.get(place, reasons.get((path, line, "*")))
            shown = place in suppressed and reason is not None
            holds = shown and latest["commit_sha"] == commit
            # Stripped after the cut, to compare equal should GitHub trim it.
            comment = (_DISMISSED + (reason or "no reason given"))[:_DISMISSED_LIMIT].strip()
            if state == "dismissed":
                given = str(alert["dismissed_comment"] or "")
                if not given.startswith(_DISMISSED) or (holds and given == comment):
                    continue
                # Also before a new reason: GitHub refuses to dismiss an alert twice.
                _change_alert(github, alert["number"], {"state": "open"})
                counts[1] += not holds
            if holds:
                change = {"state": "dismissed", "dismissed_reason": "won't fix"}
                _change_alert(github, alert["number"], {**change, "dismissed_comment": comment})
                counts[0] += 1
    return counts[0], counts[1]


def verdict(
    read: list[Log],
    suppressions: list[Suppression],
    problems: list[Problem],
    *,
    fail_on_findings: bool,
    fail_on_unused: bool,
) -> tuple[bool, str]:
    """Compare the findings of CodeQL with the suppressions in the code.

    Gives the verdict, true when the check passes, and the text for the summary of the run. Each
    finding, unused suppression and refused comment is shown on its line. CodeQL finds nothing in a
    branch of an `#if` that was not compiled, so an unused suppression in such a branch is shown and
    fails nothing.
    """
    found = [f for one in read for f in one.findings]
    left = [f for f in found if not f.suppressed]
    covering = {(s.path, line, s.rule) for s in suppressions for line in s.covers}
    unknown = [f for f in found if f.suppressed and not {f.place, (f.path, f.line, "*")} & covering]
    used = {f.place for f in found if f.suppressed}
    used |= {(path, line, "*") for path, line, _ in used}
    analyzed = {one.language for one in read}
    without = [
        s
        for s in suppressions
        if s.covers  # Lint refuses any other already, whatever CodeQL does with it.
        and language_of(s.path) in analyzed
        and not any((s.path, line, s.rule) in used for line in s.covers)
    ]
    unused = [s for s in without if not s.conditional]

    level = "error" if fail_on_findings else "warning"
    for f in left:
        annotate(level, f"{f.rule}: {f.message}", f.path, f.line)
    level = "error" if fail_on_unused else "warning"
    for s in unused:
        text = f"This suppresses nothing: CodeQL has no {s.rule} finding under it. Remove it."
        annotate(level, text, s.path, s.line)
    for s in without:
        if s.conditional:
            text = f"CodeQL has no {s.rule} finding under this in the branches that were compiled."
            annotate("notice", text, s.path, s.line)
    for f in unknown:
        text = (
            f"CodeQL suppresses a {f.rule} finding here, by a comment that nobody was shown: it is "
            "in an excluded path, or not recognized."
        )
        annotate("error", text, f.path, f.line)
    for p in problems:
        annotate("error", p.text, p.path, p.line)

    failed = (left and fail_on_findings) or (unused and fail_on_unused) or unknown or problems
    return not failed, _summary(found, left, unused, unknown, len(problems))


def _summary(
    found: list[Finding],
    left: list[Finding],
    unused: list[Suppression],
    unknown: list[Finding],
    problems: int,
) -> str:
    parts = ["### CodeQL findings", ""]
    for title, entries in (
        ("Findings that nothing suppresses", left),
        ("Suppressions that suppress nothing", unused),
        ("Findings suppressed by a comment that nobody was shown", unknown),
    ):
        parts.append(f"**{title}: {len(entries)}**\n")
        parts += [f"- {code(e.rule)} at {code(f'{e.path}:{e.line}')}" for e in entries[:100]]
        parts.append("")
    parts += [f"**Suppression comments that lint refuses: {problems}**\n"]
    totals = Counter((f.rule, f.severity) for f in found if f.suppressed)
    parts += [f"**Suppressed in the code: {totals.total()}**\n"]
    if totals:
        parts += ["| Rule | Security severity | Count |", "| --- | --- | --- |"]
        parts += [f"| {code(r)} | {s or 'none'} | {n} |" for (r, s), n in totals.most_common()]
    return "\n".join(parts) + "\n"
