from __future__ import annotations

import os
import subprocess
from collections.abc import Iterator, Mapping
from pathlib import Path

import pytest
from standin import StandIn, serve

from codeql_suppressions.github import GitHub

# As the text of a file, makes it a submodule.
SUBMODULE = "1" * 40


class Repository:
    """The bare repository `o/r`, written with `git fast-import`, so that few programs start."""

    def __init__(self, server: Path) -> None:
        self.folder = server / "o" / "r.git"
        self.server = f"file://{'/' if os.name == 'nt' else ''}{server.as_posix()}"
        self._git("init", "--quiet", "--bare", str(self.folder))

    def commit(
        self, ref: str, files: Mapping[str, str | bytes], links: tuple[str, ...] = ()
    ) -> str:
        """Point `ref` at a commit holding exactly `files`; those in `links` are symbolic links."""
        stream = [f"commit {ref}\ncommitter T <t@example.com> 0 +0000\ndata 0\n".encode()]
        for path, text in files.items():
            if text == SUBMODULE:
                stream.append(f"M 160000 {text} {path}\n".encode())
                continue
            data = text if isinstance(text, bytes) else text.encode()
            mode = "120000" if path in links else "100644"
            stream.append(f"M {mode} inline {path}\ndata {len(data)}\n".encode() + data + b"\n")
        self._git(
            "--git-dir",
            str(self.folder),
            "fast-import",
            "--quiet",
            "--force",
            given=b"".join(stream),
        )
        return self._git("--git-dir", str(self.folder), "rev-parse", ref).decode().strip()

    @staticmethod
    def _git(*arguments: str, given: bytes = b"") -> bytes:
        return subprocess.run(
            ["git", *arguments], input=given, stdout=subprocess.PIPE, check=True
        ).stdout


@pytest.fixture
def repository(tmp_path: Path) -> Repository:
    return Repository(tmp_path / "server")


@pytest.fixture
def state() -> Iterator[StandIn]:
    state = StandIn()
    server = serve(state)
    yield state
    server.shutdown()
    server.server_close()


@pytest.fixture
def github(state: StandIn) -> GitHub:
    return GitHub("o/r", "secret-token", state.api)


@pytest.fixture(autouse=True)
def sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The waits that would have been made; a test makes none."""
    made: list[float] = []
    monkeypatch.setattr("codeql_suppressions.github.time.sleep", made.append)
    return made
