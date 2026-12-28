"""The effect of a suppression comment, as CodeQL decides it, and its one accepted spelling.

CodeQL's query `AlertSuppression.ql` reads these comments:

- `codeql[rule]` anywhere in a comment covers the next line, unless a statement or an expression
  stands before it on its line.
- `lgtm[rule]` anywhere in a comment covers the comment's line, and the next one too when the
  comment stands alone. `lgtm` without a bracket, at the start of a comment or after a `;`, does the
  same for every rule.
- In Python, `noqa` without a colon right after it covers every rule on its own line.
- In C#, a `/* */` comment over several lines is never read.

This module takes a `codeql[rule]` after any other text for ignored, which is not true after
`else:` or a `/* */`. `lint` refuses every such comment, and the review marks it as refused.

`tests/vectors.json` holds this module to the answers of the real CodeQL. tree-sitter finds the
comments, so that a marker inside a string does not count. It reads every branch of an `#if`. A file
that it cannot parse, or may parse in another way than the compiler, is refused if it may hold a
marker. A comment on a `#define` or `#undef` line is not seen; it covers no code.
"""

from __future__ import annotations

import io
import re
import subprocess
import tokenize
from collections.abc import Sequence
from dataclasses import dataclass
from fnmatch import fnmatchcase
from itertools import pairwise
from pathlib import Path, PurePosixPath

import tree_sitter_c_sharp
import tree_sitter_python
from tree_sitter import Language, Node, Parser, Query, QueryCursor

LANGUAGES = {".cs": "csharp", ".py": "python", ".pyw": "python"}
_GRAMMARS = {
    "csharp": Language(tree_sitter_c_sharp.language()),
    "python": Language(tree_sitter_python.language()),
}

_COMMENTS = {
    "csharp": "(comment) @c",
    "python": "(comment) @c",
}

# Texts of C# that the grammar may read on over a line that ends them for the compiler.
_TEXTS = """[(comment) (preproc_arg) (verbatim_string_literal) (raw_string_literal)
             (interpolated_string_expression)] @t"""
_BRANCH = re.compile(r"\s*#\s*(?:if|elif|else|endif)\b")

# CodeQL's own patterns, to which only ASCII has letters and spaces. It writes the third as
# `(?<=^|;)`, which Python does not take.
_CODEQL = re.compile(r"(?ai)\bcodeql\s*\[([^\]]*)\]")
_LGTM = re.compile(r"(?ai)\blgtm\s*\[([^\]]*)\]")
_BARE_LGTM = re.compile(r"(?ai)(?:^|(?<=;))\s*lgtm(?!\B|\s*\[)")
_NOQA = re.compile(r"(?ai)\s*noqa\s*([^:].*)?")

# Without one of these, no comment in a file can be a suppression.
_CANDIDATE = re.compile(r"(?ai)codeql\s*\[|lgtm|noqa(?!:)")
# Ends a line for the language but not for tree-sitter, git and GitHub, so that a line number would
# mean two places and a comment could seem to go on.
_ODD_NEWLINE = {
    "csharp": re.compile("\r(?!\n)|[\x85\u2028\u2029]"),
    "python": re.compile("\r(?!\n)"),
}
# The encodings a Python file may declare: in these, every ASCII byte is the same character.
_ENCODINGS = ("utf-8", "utf-8-sig", "ascii", "iso-8859-1")

RULE = re.compile(r"[a-z0-9]+(?:/[a-z0-9][a-z0-9_-]*)+")
SPELLING = "write `codeql[rule-id] reason` in a comment of its own, directly above the code"


class UnreadableError(Exception):
    """A file whose suppressions cannot be known, with the reason."""


@dataclass(frozen=True)
class Suppression:
    """One marker: `rule` is `*` for every rule, and `covers` are the lines it applies to.

    `covers` is empty where CodeQL ignores the marker, as far as this module can know. `target` is
    the code on the covered lines. Without covered lines it is the whole file, since the file
    decides whether CodeQL ignores the marker: a person who accepted an ignored marker has not
    accepted it anywhere else. `conditional` is true in a branch of an `#if`, which a build may
    leave out.
    """

    path: str
    rule: str
    line: int
    covers: tuple[int, ...]
    comment: str
    target: str
    reason: str
    conditional: bool


@dataclass(frozen=True)
class Problem:
    """The reason a comment is refused, or a whole file on line 1."""

    path: str
    line: int
    text: str


@dataclass(frozen=True)
class _Comment:
    line: int
    end: int
    opening: str
    text: str
    alone: bool
    conditional: bool


def language_of(path: str) -> str | None:
    """Give the language a file is read in, or None where its comments suppress nothing."""
    return LANGUAGES.get(PurePosixPath(path).suffix.lower())


def excluded(path: str, patterns: Sequence[str]) -> bool:
    """Check whether `path` fits one of `patterns`, in which `*` stands for any text, `/` too."""
    return any(fnmatchcase(path, pattern) for pattern in patterns)


def read(path: str, data: bytes) -> tuple[list[Suppression], list[Problem]]:
    """Give every suppression in a file, and the problems in its spelling.

    Raises:
        UnreadableError: The file may hold a suppression that this module cannot see.
    """
    language = LANGUAGES[PurePosixPath(path).suffix.lower()]
    text = _decode(data, language)
    if _CANDIDATE.search(text) is None:
        return [], []
    if _ODD_NEWLINE[language].search(text):
        raise UnreadableError("it holds a line break that GitHub does not take for one")
    text = text.replace("\r\n", "\n")
    lines = text.split("\n")
    comments = _comments(text, lines, language)
    suppressions: list[Suppression] = []
    problems: list[Problem] = []
    for comment in comments:
        for rule, covers, reason in _markers(comment, language):
            shown = [lines[n - 1].strip() for n in covers if n <= len(lines)]
            target = "\n".join(shown) if covers else f"ignored in\n{text}"
            suppressions.append(
                Suppression(
                    path,
                    rule,
                    comment.line,
                    covers,
                    comment.text.strip(),
                    target,
                    reason,
                    comment.conditional,
                )
            )
        problems += [Problem(path, comment.line, p) for p in _problems(comment, comments, lines)]
    return suppressions, problems


def _decode(data: bytes, language: str) -> str:
    try:
        if language == "python":
            declared, _ = tokenize.detect_encoding(io.BytesIO(data).readline)
            if declared not in _ENCODINGS:
                raise UnreadableError(f"it declares the encoding {declared}")
        return data.decode("utf-8-sig")
    except (SyntaxError, UnicodeDecodeError) as error:
        raise UnreadableError("it is not UTF-8") from error


def _comments(text: str, lines: list[str], language: str) -> list[_Comment]:
    grammar = _GRAMMARS[language]
    root = Parser(grammar).parse(text.encode()).root_node
    if root.has_error:
        raise UnreadableError("it does not parse, or is newer than the grammar that reads it")
    if language == "csharp":
        _check_lines(root, lines)
    found = []
    for node in QueryCursor(Query(grammar, _COMMENTS[language])).captures(root).get("c", []):
        row, column = node.start_point
        alone = not lines[row].encode()[:column].decode().strip()
        raw = (node.text or b"").decode().strip()
        opening = next(o for o in ("////", "///", "//", "/*", "#") if raw.startswith(o))
        opening = opening.replace("////", "//")
        body = raw[len(opening) :]
        if opening == "/*":
            body = body.removesuffix("*/")
        end = row + raw.count("\n") + 1
        found.append(_Comment(row + 1, end, opening, body, alone, _in_branch(node)))
    return sorted(found, key=lambda c: c.line)


def _in_branch(node: Node) -> bool:
    # An `#if` around an attribute has a type of its own, `preproc_if_in_attribute_list`.
    parent = node.parent
    while parent is not None and not parent.type.startswith("preproc_if"):
        parent = parent.parent
    return parent is not None


def _check_lines(root: Node, lines: list[str]) -> None:
    # A directive ends with its line, and a branch that is not compiled ends at the next `#else` or
    # `#endif`, whatever text is open there. The grammar reads on, and would take code for text.
    query = Query(_GRAMMARS["csharp"], _TEXTS)
    for node in QueryCursor(query).captures(root).get("t", []):
        first, last = node.start_point[0], node.end_point[0]
        if first < last and (
            node.type == "preproc_arg"
            or (node.type == "comment" and lines[first].lstrip().startswith("#"))
            or (node.parent is not None and node.parent.type == "interpolation_format_clause")
            or (_in_branch(node) and any(map(_BRANCH.match, lines[first + 1 : last + 1])))
        ):
            raise UnreadableError(f"the text that begins on line {first + 1} may end earlier")


def _fills_its_line(comment: _Comment, lines: list[str]) -> bool:
    ends = comment.opening != "/*" or comment.end > comment.line
    return comment.alone and (ends or lines[comment.line - 1].rstrip().endswith("*/"))


def _is_noqa(comment: _Comment, language: str) -> bool:
    return language == "python" and _NOQA.fullmatch(comment.text) is not None


def _markers(comment: _Comment, language: str) -> list[tuple[str, tuple[int, ...], str]]:
    # Each marker's rule, the lines CodeQL applies it to, and its reason.
    seen = comment.opening != "/*" or comment.end == comment.line
    below: tuple[int, ...] = (comment.end + 1,) if seen and comment.alone else ()
    own: tuple[int, ...] = (comment.line,) if seen else ()
    text = comment.text
    codeql = list(_CODEQL.finditer(text))
    reason = text[codeql[-1].end() :].strip() if codeql else text.strip()
    markers = [(str(m[1]).strip(), below, reason) for m in codeql]
    markers += [(m[1].strip(), own + below, reason) for m in _LGTM.finditer(text)]
    markers += [("*", own + below, reason) for _ in _BARE_LGTM.finditer(text)]
    if _is_noqa(comment, language):
        markers.append(("*", own, reason))
    return markers


def _problems(comment: _Comment, comments: list[_Comment], lines: list[str]) -> list[str]:
    text = comment.text
    problems = []
    if _LGTM.search(text) or _BARE_LGTM.search(text):
        problems.append(f"`lgtm` suppresses on its own line too: {SPELLING}.")
    if comment.opening == "#" and _is_noqa(comment, "python"):
        problems.append("`noqa` without codes suppresses every CodeQL rule: write `noqa: CODE`.")
    codeql = list(_CODEQL.finditer(text))
    if not codeql:
        return problems

    rules = [m[1] for m in codeql]
    for marker in codeql:
        if "," in marker[1]:
            problems.append(f"{marker[0]} is a list and suppresses nothing: one marker per rule.")
        elif RULE.fullmatch(marker[1]) is None or not marker[0].startswith("codeql["):
            problems.append(f"{marker[0]} is not spelled `codeql[rule-id]`, all in lower case.")
    if len(set(rules)) < len(rules):
        problems.append("one rule is named twice.")
    if text[: codeql[0].start()].strip():
        problems.append("there is text before the marker: give the reason after it.")
    if any(text[a.end() : b.start()].strip() for a, b in pairwise(codeql)):
        problems.append("there is text between the markers: give one reason after the last.")
    if not text[codeql[-1].end() :].strip():
        problems.append("the reason is missing: write it after the marker.")

    if comment.opening in ("///", "/*"):
        problems.append(f"a `{comment.opening}` comment is no place for it: {SPELLING}.")
    elif not comment.alone:
        problems.append(f"after code on its line it may suppress nothing: {SPELLING}.")
    else:
        under = comment.end + 1
        if under > len(lines) or not lines[under - 1].strip():
            problems.append("there is no code directly below it, and it covers only the next line.")
        elif any(c.line == under and _fills_its_line(c, lines) for c in comments):
            problems.append("there is a comment below it, and it covers only the next line.")
    return problems


def scan(root: Path, exclude: Sequence[str] = ()) -> tuple[int, list[Suppression], list[Problem]]:
    """Read every C# and Python file git tracks under `root` but those that `exclude` names.

    Gives the number of files, their suppressions, and the problems for which `lint` refuses them.
    """
    listed = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--", *(f":(icase)*{e}" for e in LANGUAGES)],
        cwd=root,
        capture_output=True,
        check=True,
    ).stdout.decode("utf-8", "surrogateescape")
    names = [
        name
        for name in listed.split("\0")
        if name and not excluded(name, exclude) and (root / name).is_file()
    ]
    suppressions: list[Suppression] = []
    problems: list[Problem] = []
    for name in names:
        try:
            found, wrong = read(name, (root / name).read_bytes())
        except UnreadableError as error:
            problems.append(Problem(name, 1, f"its suppressions cannot be read: {error}."))
            continue
        suppressions += found
        problems += wrong
    return len(names), suppressions, problems
