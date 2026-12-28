"""Text from a pull request, made safe for each place it is shown in."""

from __future__ import annotations

# The characters that could end a code span, start HTML or a mark of the review, notify a person or
# end a cell of a table, each with a harmless character that looks like it.
_HARMLESS = str.maketrans({"`": "'", "<": "\u2039", "@": "\uff20", "|": "\u00a6"})


def code(text: str, limit: int = 300) -> str:
    """Give `text` as one Markdown code span that nothing in it can leave."""
    line = " ".join("".join(c if c.isprintable() else " " for c in text).split())
    if len(line) > limit:
        line = line[:limit] + "..."
    return f"`{line.translate(_HARMLESS) or '-'}`"


def log(text: str) -> None:
    """Print one line that the runner never takes for a workflow command."""
    print("- " + " ".join(text.split()).replace("##[", "# #["))


def annotate(level: str, message: str, path: str = "", line: int = 1) -> None:
    """Print the workflow command that shows `message`, on a line of a file when one is named."""
    where = f" file={_escape(path, ':,')},line={line}" if path else ""
    print(f"::{level}{where}::{_escape(message)}")


def _escape(text: str, more: str = "") -> str:
    for character in "%\r\n" + more:
        text = text.replace(character, f"%{ord(character):02X}")
    return text
