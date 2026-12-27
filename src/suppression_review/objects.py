"""The files of a pull request, read as Git objects and never checked out.

They come from people who may not write to the repository. So they are fetched into an empty bare
repository, where no hook, filter, attribute or submodule of theirs has any effect.
"""

from __future__ import annotations

import base64
import os
import re
import subprocess
from collections.abc import Iterable
from pathlib import Path


class Objects:
    """A bare repository in `folder` that fetches from `url`."""

    def __init__(self, folder: Path, url: str, token: str = "") -> None:
        """Make the repository. `token` is sent to `url` only, and is in no command line."""
        self._folder = folder
        self._url = url
        self._environment = {
            **{k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_TERMINAL_PROMPT": "0",
        }
        if token:
            secret = base64.b64encode(f"x-access-token:{token}".encode()).decode()
            self._environment |= {
                "GIT_CONFIG_COUNT": "1",
                "GIT_CONFIG_KEY_0": f"http.{url}.extraheader",
                "GIT_CONFIG_VALUE_0": f"Authorization: Basic {secret}",
            }
        self._git("init", "--quiet", "--bare", "--template=")

    def fetch(self, source: str) -> str:
        """Fetch one commit, named by a ref or its id, without its history, and give its id."""
        options = ("--quiet", "--depth=1", "--no-tags", "--no-recurse-submodules")
        # Maintenance goes on in the background, and would write while the folder is deleted.
        self._git("fetch", "--no-auto-maintenance", *options, self._url, source)
        return self._git("rev-parse", "FETCH_HEAD").decode().strip()

    def files(self, commit: str) -> dict[str, tuple[str, str]]:
        """Give the mode and the blob of every file in a commit, by its path."""
        listed = self._git("ls-tree", "-r", "-z", commit).decode("utf-8", "surrogateescape")
        files = {}
        for entry in listed.split("\0")[:-1]:
            about, path = entry.split("\t", 1)
            mode, _, blob = about.split()
            files[path] = (mode, blob)
        return files

    def read(self, blobs: Iterable[str]) -> dict[str, bytes]:
        """Give the bytes of every blob, as they are stored."""
        wanted = sorted(set(blobs))
        answer = self._git("cat-file", "--batch", given="".join(f"{b}\n" for b in wanted))
        contents, at = {}, 0
        for blob in wanted:
            start = answer.index(b"\n", at) + 1
            at = start + int(answer[at:start].split()[2])
            contents[blob] = answer[start:at]
            at += 1
        return contents

    def changed_lines(self, old: str, new: str) -> set[int]:
        """Give the lines of the blob `new` that differ from `old`, or stand where lines went."""
        diff = self._git("diff", "--unified=0", "--no-ext-diff", old, new).decode(errors="replace")
        lines: set[int] = set()
        for start, count in re.findall(r"(?m)^@@ \S+ \+(\d+)(?:,(\d+))? @@", diff):
            lines.update(range(int(start), int(start) + (int(count or 1) or 2)))
        return lines

    def _git(self, *arguments: str, given: str = "") -> bytes:
        return subprocess.run(
            ["git", f"--git-dir={self._folder}", *arguments],
            input=given.encode(),
            env=self._environment,
            stdout=subprocess.PIPE,
            check=True,
        ).stdout
