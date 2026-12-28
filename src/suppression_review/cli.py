"""The command `suppression-review`. Its actions run every subcommand but `lint`."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from . import judge, reader, review
from .github import GitHub, RefusedError
from .text import annotate, log


def _switch(text: str) -> bool:
    if text not in ("true", "false"):
        raise argparse.ArgumentTypeError(f"must be true or false, not {text!r}")
    return text == "true"


def _github() -> GitHub:
    environment = os.environ
    api = environment["GITHUB_API_URL"]
    return GitHub(environment["GITHUB_REPOSITORY"], environment["GITHUB_TOKEN"], api)


def _output(name: str, value: int) -> None:
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as outputs:
        outputs.write(f"{name}={value}\n")


def _lint(arguments: argparse.Namespace) -> bool:
    files, suppressions, problems = reader.scan(arguments.root, arguments.exclude)
    for problem in problems:
        log(f"{problem.path}:{problem.line}: {problem.text}")
    log(f"{files} files, {len(suppressions)} suppressions, {len(problems)} problems.")
    return not problems


def _prepare(arguments: argparse.Namespace) -> bool:
    pull_request = os.environ["GITHUB_EVENT_NAME"] == "pull_request"
    judge.prepare(arguments.analyzed, arguments.upload, pull_request)
    return True


def _verdict(arguments: argparse.Namespace) -> bool:
    environment = os.environ
    read = judge.logs(arguments.analyzed)
    _, suppressions, problems = reader.scan(arguments.root, arguments.exclude)
    passed, summary = judge.verdict(
        read,
        suppressions,
        problems,
        fail_on_findings=arguments.fail_on_findings,
        fail_on_unused=arguments.fail_on_unused,
    )
    with Path(environment["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as written:
        written.write(summary)
    suppressed = [f.suppressed for one in read for f in one.findings]
    _output("suppressed", sum(suppressed))
    _output("findings", len(suppressed) - sum(suppressed))
    log(f"{len(suppressed) - sum(suppressed)} findings, {sum(suppressed)} suppressed in the code.")

    github = _github()
    if error := judge.upload_error(github, arguments.sarif_id):
        annotate("error", f"GitHub did not take the results: {error}")
        return False
    if environment["GITHUB_EVENT_NAME"] != "pull_request":
        ref, commit = environment["GITHUB_REF"], environment["GITHUB_SHA"]
        newest = judge.is_newest(github, ref, commit)
        if not newest:
            log(f"{ref} is no longer at this commit, so no alert is opened again.")
        for one in read:
            dismissed, opened = judge.keep_dismissed(
                github, one, suppressions, ref, commit, newest=newest
            )
            log(f"{one.language}: {dismissed} alerts dismissed, {opened} opened again.")
    return passed


def _review(arguments: argparse.Namespace) -> bool:
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
    if "pull_request" not in event:
        annotate("error", "The review runs for a pull request only.")
        return False
    complete, opened = review.review(
        _github(),
        os.environ["GITHUB_SERVER_URL"],
        os.environ["GITHUB_TOKEN"],
        event,
        threads=arguments.threads,
        threads_for_removed=arguments.threads_for_removed,
        comment_when_empty=arguments.comment_when_empty,
        exclude=arguments.exclude,
    )
    _output("threads", opened)
    return complete


def main(argv: list[str] | None = None) -> int:
    """Run one subcommand, and give 1 when its check does not pass."""
    parser = argparse.ArgumentParser(prog="suppression-review", description=__doc__)
    commands = parser.add_subparsers(required=True, metavar="command")
    exclude = argparse.ArgumentParser(add_help=False)
    exclude.add_argument(
        "--exclude", type=str.split, default=[], help="paths to skip, separated by spaces: 'gen/*'"
    )

    lint = commands.add_parser(
        "lint", parents=[exclude], help="check the spelling of the suppressions in the code"
    )
    lint.add_argument("root", type=Path, nargs="?", default=Path(), help="default: this folder")
    lint.set_defaults(run=_lint)

    prepare = commands.add_parser("prepare", help="for the action `judge`: write the upload")
    prepare.add_argument("--analyzed", type=Path, required=True)
    prepare.add_argument("--upload", type=Path, required=True)
    prepare.set_defaults(run=_prepare)

    verdict = commands.add_parser(
        "verdict", parents=[exclude], help="for the action `judge`: judge the findings"
    )
    verdict.add_argument("--analyzed", type=Path, required=True)
    verdict.add_argument("--root", type=Path, required=True)
    verdict.add_argument("--sarif-id", required=True)
    verdict.add_argument("--fail-on-findings", type=_switch, required=True)
    verdict.add_argument("--fail-on-unused", type=_switch, required=True)
    verdict.set_defaults(run=_verdict)

    reviewing = commands.add_parser(
        "review", parents=[exclude], help="for the action `review`: open the threads"
    )
    reviewing.add_argument("--threads", type=_switch, required=True)
    reviewing.add_argument("--threads-for-removed", type=_switch, required=True)
    reviewing.add_argument("--comment-when-empty", type=_switch, required=True)
    reviewing.set_defaults(run=_review)

    arguments = parser.parse_args(argv)
    try:
        return 0 if arguments.run(arguments) else 1
    except RefusedError as refusal:
        annotate("error", str(refusal))
        return 1
