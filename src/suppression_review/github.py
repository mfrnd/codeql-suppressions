"""GitHub's API, with the waiting and reading back that its answers make necessary.

`docs/github-behaviour.md` names the place where each of these answers was measured.
"""

from __future__ import annotations

import http.client
import json
import re
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

# The seconds between two writes. GitHub took 112 threads at this pace, and refuses 81 at once.
GAP = 1.0
# The wait before each further try where GitHub names no time, as its documentation asks.
WAITS = (60.0, 120.0, 240.0)


class RefusedError(Exception):
    """A request that GitHub did not carry out, as far as its answer shows."""

    def __init__(self, status: int, message: str, wait: float | None = None) -> None:
        """Keep GitHub's status and message, and the wait it asks for."""
        super().__init__(f"GitHub answered {status}: {message}")
        self.status = status
        self.wait = wait
        # After a 5xx or no answer at all, GitHub may have done what was asked all the same.
        self.unknown = status >= 500
        self.passing = self.unknown or (status in (403, 429) and "rate limit" in message.lower())


class GitHub:
    """One repository, as the workflow's token reaches it."""

    def __init__(self, repository: str, token: str, api: str) -> None:
        """Talk to `repository`, an `owner/name`, at the address `api`."""
        self.repository = repository
        self._api = api
        self._token = token
        self._written = float("-inf")

    def request(
        self, method: str, path: str, body: Any = None, done: Callable[[], bool] | None = None
    ) -> Any:
        """Send one request and give the answer, trying again after what may pass.

        `done` checks whether the request took effect. It is called before a second try, when the
        first try ended without a clear answer; the result is then None.
        """
        return self._send(method, f"{self._api}/repos/{self.repository}{path}", body, done)[0]

    def pages(self, path: str) -> list[dict[str, Any]]:
        """Give every entry of a list that GitHub answers in pages."""
        entries: list[dict[str, Any]] = []
        separator = "&" if "?" in path else "?"
        url = f"{self._api}/repos/{self.repository}{path}{separator}per_page=100"
        while url:
            page, links = self._send("GET", url, None, None)
            entries += page
            following = re.search(r'<([^>]+)>;\s*rel="next"', links)
            url = following[1] if following else ""
        return entries

    def graphql(
        self, query: str, variables: dict[str, Any], done: Callable[[], bool] | None = None
    ) -> dict[str, Any]:
        """Run one GraphQL query or mutation, as `request` does; empty when `done` confirmed it."""
        body = {"query": query, "variables": variables}
        answer = self._send("POST", f"{self._api}/graphql", body, done)[0]
        data: dict[str, Any] = answer["data"] if answer else {}
        return data

    def _send(
        self, method: str, url: str, body: Any, done: Callable[[], bool] | None
    ) -> tuple[Any, str]:
        for wait in (*WAITS, None):
            try:
                return self._once(method, url, body)
            except RefusedError as refusal:
                if wait is None or not refusal.passing:
                    raise
                time.sleep(wait if refusal.wait is None else refusal.wait)
                if refusal.unknown and done is not None and done():
                    return None, ""
        raise AssertionError("the last try returns or raises")

    def _once(self, method: str, url: str, body: Any) -> tuple[Any, str]:
        if method != "GET":
            time.sleep(max(0.0, self._written + GAP - time.monotonic()))
            self._written = time.monotonic()
        request = urllib.request.Request(
            url,
            data=None if body is None else json.dumps(body).encode(),
            method=method,
            headers={
                "Authorization": f"Bearer {self._token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                text = response.read()
                links = response.headers.get("Link", "")
        except urllib.error.HTTPError as error:
            raise _refusal(error) from error
        except (OSError, http.client.HTTPException) as error:
            raise RefusedError(599, f"no answer, {error}") from error
        answer = json.loads(text) if text else None
        # GraphQL answers a refusal with 200.
        if url.endswith("/graphql") and (errors := (answer or {}).get("errors")):
            kinds = {error.get("type") for error in errors}
            # An error without a type is GitHub's own, and leaves the outcome open.
            status = 403 if kinds & {"FORBIDDEN", "RATE_LIMITED"} else 422 if all(kinds) else 502
            raise RefusedError(status, "; ".join(str(e.get("message")) for e in errors))
        return answer, links


def _refusal(answer: urllib.error.HTTPError) -> RefusedError:
    text = answer.read().decode(errors="replace")
    try:
        message = str(json.loads(text)["message"])
    except (ValueError, KeyError, TypeError):
        message = text.strip()[:300] or str(answer.reason)
    wait = None
    after, reset = answer.headers.get("retry-after"), answer.headers.get("x-ratelimit-reset")
    if after and after.isdigit():
        wait = float(after)
    elif answer.headers.get("x-ratelimit-remaining") == "0" and reset and reset.isdigit():
        wait = max(int(reset) - time.time(), 0.0) + 1
    return RefusedError(answer.code, message, wait)
