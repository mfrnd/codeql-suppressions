"""The command `codeql-suppressions`."""

from __future__ import annotations

import argparse
from pathlib import Path

from . import reader
from .text import log


def _lint(arguments: argparse.Namespace) -> bool:
    files, suppressions, problems = reader.scan(arguments.root, arguments.exclude)
    for problem in problems:
        log(f"{problem.path}:{problem.line}: {problem.text}")
    log(f"{files} files, {len(suppressions)} suppressions, {len(problems)} problems.")
    return not problems


def main(argv: list[str] | None = None) -> int:
    """Run one subcommand, and give 1 when what it checks does not pass."""
    parser = argparse.ArgumentParser(prog="codeql-suppressions", description=__doc__)
    commands = parser.add_subparsers(required=True, metavar="command")
    exclude = argparse.ArgumentParser(add_help=False)
    exclude.add_argument(
        "--exclude", type=str.split, default=[], help="paths to skip, separated by spaces: 'gen/*'"
    )

    lint = commands.add_parser(
        "lint", parents=[exclude], help="check how the suppressions in the code are written"
    )
    lint.add_argument("root", type=Path, nargs="?", default=Path(), help="default: this folder")
    lint.set_defaults(run=_lint)

    arguments = parser.parse_args(argv)
    return 0 if arguments.run(arguments) else 1
