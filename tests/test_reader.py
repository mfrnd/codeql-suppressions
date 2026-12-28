"""What the reader makes of a comment, held to what CodeQL answered for the same source."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import make_vectors
import pytest

from suppression_review.cli import main
from suppression_review.reader import Suppression, UnreadableError, read, scan

CASES = json.loads(Path(__file__).with_name("vectors.json").read_text(encoding="utf-8"))["cases"]


def _found(path: str, text: str) -> list[Suppression]:
    return read(path, text.encode())[0]


def _problems(path: str, text: str) -> list[str]:
    return [p.text for p in read(path, text.encode())[1]]


def _method(*lines: str) -> str:
    return "class C\n{\n    void M()\n    {\n" + "\n".join(lines) + "\n    }\n}\n"


# CodeQL applies the marker in these, and the reader takes it for ignored.
AFTER_OTHER_TEXT = {"else-before", "block-before", "py-else-before", "py-finally-before"}


@pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
def test_the_reader_suppresses_exactly_what_codeql_did(case: dict[str, Any]) -> None:
    path = "x" + make_vectors.EXTENSIONS[case["language"]]
    found = _found(path, "\n".join(case["source"]) + "\n")
    for result in case["results"]:
        mine = any(s.rule in ("*", result["rule"]) and result["line"] in s.covers for s in found)
        if case["name"] in AFTER_OTHER_TEXT:
            assert result["suppressed"] and found and _problems(path, "\n".join(case["source"]))
        else:
            assert mine == result["suppressed"], result


def test_the_vectors_are_the_cases_of_the_script_that_makes_them() -> None:
    written = [(c.name, c.language, c.source) for c in make_vectors.cases()]
    assert [(c["name"], c["language"], "\n".join(c["source"])) for c in CASES] == written


@pytest.mark.parametrize(
    ("path", "text"),
    [
        ("a.cs", 'var url = "https://example.com/codeql[cs/x]";\n'),
        ("a.cs", 'var v = @"a verbatim string\n// codeql[cs/x] inside it";\n'),
        ("a.cs", 'var raw = """\n    // codeql[cs/x] inside a raw string\n    """;\n'),
        ("a.py", 'doc = """\n# codeql[py/x] inside a string\n"""\n'),
        ("a.py", "x = 1  # noqa: F841, a reason\n"),
        ("a.cs", _method("// nobody would call this lgtm", "Call();")),
    ],
)
def test_what_is_no_suppression_is_left_alone(path: str, text: str) -> None:
    assert read(path, text.encode()) == ([], [])


@pytest.mark.parametrize(
    ("path", "text"),
    [
        ("a.py", "# codeql[py/x] the reason\nx = 1\n"),
        ("a.cs", _method("// codeql[cs/x] codeql[cs/y-z] one reason for both", "Call();")),
        ("a.cs", _method("// codeql[cs/x] the reason", "/* the name */ Call();")),
        ("a.cs", "\ufeff" + _method("// codeql[cs/x] with a BOM", "Call();").replace("\n", "\r\n")),
    ],
)
def test_the_one_spelling_is_accepted(path: str, text: str) -> None:
    found, problems = read(path, text.encode())
    assert found and all(s.covers == (s.line + 1,) for s in found)
    assert problems == []


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        (_method("// codeql[cs/a, cs/b] a list", "Call();"), "is a list"),
        (_method("// codeql[CS/A] upper case", "Call();"), "is not spelled"),
        (_method("// CODEQL[cs/a] upper case", "Call();"), "is not spelled"),
        (_method("// codeql[ cs/a ] spaces", "Call();"), "is not spelled"),
        (_method("// codeql[cs/a] codeql[cs/a] twice", "Call();"), "named twice"),
        (_method("// the reason, codeql[cs/a]", "Call();"), "text before"),
        (_method("// codeql[cs/a] first codeql[cs/b] second", "Call();"), "text between"),
        (_method("// codeql[cs/a]", "Call();"), "reason is missing"),
        (_method("/// codeql[cs/a] documentation", "Call();"), "`///` comment"),
        (_method("/* codeql[cs/a] a block */", "Call();"), "`/*` comment"),
        (_method("Call(); // codeql[cs/a] after code", "Call();"), "after code"),
        (_method("// codeql[cs/a] a blank line", "", "Call();"), "no code directly below"),
        ("class C { }\n// codeql[cs/a] at the end\n", "no code directly below"),
        (_method("// codeql[cs/a] upper", "// codeql[cs/b] lower", "Call();"), "a comment below"),
        (_method("Call(); // lgtm[cs/a]"), "`lgtm`"),
        (_method("// checked by hand; lgtm", "Call();"), "`lgtm`"),
    ],
)
def test_every_other_spelling_is_refused(text: str, problem: str) -> None:
    assert any(problem in found for found in _problems("a.cs", text)), _problems("a.cs", text)


@pytest.mark.parametrize(
    "text", ["x = 1  # noqa\n", "x = 1  # NOQA because\n", "x = 1  # noqa :x\n"]
)
def test_a_noqa_without_codes_suppresses_every_rule_and_is_refused(text: str) -> None:
    assert [(s.rule, s.covers) for s in _found("a.py", text)] == [("*", (1,))]
    assert "`noqa` without codes" in _problems("a.py", text)[0]


@pytest.mark.parametrize(
    ("path", "data"),
    [
        ("a.cs", b"class C {\n    // codeql[cs/a] reason\n    void M( {\n}\n"),
        ("a.py", b"name = '\xe4'\n"),
        ("a.cs", "class C { }".encode("utf-16")),
        # Python reads this as a comment that suppresses, and as text it holds no `#` at all.
        ("a.py", b"# coding: utf-7\nx = 1  +ACM- noqa\n"),
        ("a.py", b"# coding: raw_unicode_escape\nx = 1  \\u0023 noqa\n"),
        # To Python and C# the comment ends at the line break; to tree-sitter it goes on.
        ("a.py", b"# a comment\rx = 1  # noqa\n"),
        ("a.cs", "// a comment\u2028Call(); // lgtm\n".encode()),
    ],
)
def test_a_file_that_could_hide_a_suppression_is_not_read_with_a_guess(
    path: str, data: bytes
) -> None:
    with pytest.raises(UnreadableError):
        read(path, data)


def test_a_comment_is_read_in_every_branch_of_a_condition() -> None:
    text = _method(
        "#if DEBUG",
        "// codeql[cs/a] first",
        "Call();",
        "#elif TRACE",
        "// codeql[cs/b] second",
        "Call();",
        "#else",
        "#if NET",
        "// codeql[cs/c] nested",
        "Call();",
        "#else",
        "/// codeql[cs/d] refused",
        "Call();",
        "#endif",
        "#endif",
    )
    assert [s.rule for s in _found("a.cs", text)] == ["cs/a", "cs/b", "cs/c", "cs/d"]
    assert len(_problems("a.cs", text)) == 1


@pytest.mark.parametrize(
    "lines",
    [
        ("#region src/", "// codeql[cs/x] r", "Call();", "#endregion"),
        ("#region a \\", "// codeql[cs/x] r", "Call();", "#endregion"),
        ("#region /* a", "// lgtm", "Call();", "// */", "#endregion"),
        ("#if A", 'var a = @"', "#endif", "// codeql[cs/x] r", "Call();", "#if A", '";', "#endif"),
        ("#if A", "/*", "#endif", "// lgtm", "Call();", "#if A", "*/", "#endif"),
        ("#if A", '[X(@"', "#endif", "// lgtm", "int a;", "#if A", '")]', "#endif", "void F() { }"),
        ('var a = $"{b:/*}";', "// lgtm", 'var c = $"{F(/* a */ 1)}";'),
    ],
)
def test_text_that_ends_before_the_grammar_thinks_is_not_read(lines: tuple[str, ...]) -> None:
    with pytest.raises(UnreadableError):
        read("a.cs", _method(*lines).encode())


def test_a_file_that_does_not_parse_is_no_matter_without_a_marker() -> None:
    assert read("a.cs", b"class C { void M( {\n") == ([], [])


def test_lint_reads_the_tracked_files_and_names_what_it_refuses(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The runner takes `##[` for the start of a command wherever it is.
    bad = "##[error]b\u00e4d.PY"
    good = b"# codeql[py/x] the reason\nx = 1\n"
    files = {"good.py": good, bad: b"x = 1  # noqa\n", "notes.md": b"lgtm\n"}
    for name, data in files.items():
        (tmp_path / name).write_bytes(data)
    subprocess.run(["git", "init", "--quiet"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "--", *files], cwd=tmp_path, check=True)
    (tmp_path / "untracked.py").write_bytes(b"x = 1  # noqa\n")
    assert scan(tmp_path)[0] == 2
    assert main(["lint", str(tmp_path)]) == 1
    printed = capsys.readouterr().out
    assert "d.PY:1: `noqa`" in printed and "good.py" not in printed and "##[" not in printed

    (tmp_path / bad).write_bytes(b"x = '\xff'\n")
    assert main(["lint", str(tmp_path)]) == 1
    assert "cannot be read" in capsys.readouterr().out
    assert main(["lint", str(tmp_path), "--exclude", "gen/* ##*"]) == 0
    (tmp_path / bad).write_bytes(b"x = 1\n")
    assert main(["lint", str(tmp_path)]) == 0
