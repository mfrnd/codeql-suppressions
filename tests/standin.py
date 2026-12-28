"""A stand-in for GitHub's API: one repository with one pull request, over real HTTP.

It answers as `docs/github-behaviour.md` describes GitHub's answers.
"""

from __future__ import annotations

import json
import re
import threading
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

BOT = "github-actions[bot]"
RATE = "You have exceeded a secondary rate limit. Please wait a few minutes."


@dataclass
class Failure:
    """An answer given instead of the usual one, once, to the first request that matches.

    With status 200 it is the error without a type that GraphQL gives when something went wrong.
    """

    request: str
    status: int
    message: str = "Server Error"
    headers: dict[str, str] = field(default_factory=dict)
    lands: bool = False


class StandIn:
    """The state of the repository `o/r` and its pull request 7, and the requests it got."""

    def __init__(self) -> None:
        self.head = "h" * 40
        self.state, self.merged = "open", False
        self.base = "b" * 40
        self.merge_base = "b" * 40
        # The commit of the default branch, and None for a branch that is gone.
        self.main: str | None = "c" * 40
        self.files: list[dict[str, Any]] = []
        # The lines on which a thread is taken, by file; every line of a file not named here.
        self.shown: dict[str, set[int]] = {}
        self.takes_files = True
        self.others: list[dict[str, Any]] = []
        self.reviews: dict[int, dict[str, Any]] = {}
        self.threads: list[dict[str, Any]] = []
        self.resolved: set[int] = set()
        self.comments: list[dict[str, Any]] = []
        self.alerts: list[dict[str, Any]] = []
        self.sarif: dict[str, Any] = {"processing_status": "complete", "errors": None}
        self.analyses: list[dict[str, Any]] = [{"error": ""}]
        self.failures: list[Failure] = []
        self.requests: list[str] = []
        # Larger than 32 bits, as the numbers of comments and reviews are today.
        self._last = 5_000_000_000
        self.api = ""

    def number(self) -> int:
        self._last += 1
        return self._last

    def writes(self) -> list[str]:
        return [r for r in self.requests if not r.startswith("GET") and "resolved" not in r]

    def thread(self, body: str, login: str = BOT, **more: Any) -> int:
        number = self.number()
        thread = {"id": number, "body": body, "user": {"login": login}, "path": "a.py", "line": 1}
        self.threads.append({**thread, "in_reply_to_id": None, "review": None, **more})
        return number

    def visible(self) -> list[dict[str, Any]]:
        pending = {n for n, r in self.reviews.items() if r["state"] == "PENDING"}
        return [t for t in self.threads if t["review"] not in pending]

    def answer(self, method: str, url: str, body: Any) -> tuple[int, dict[str, str], Any]:
        address = urlsplit(url)
        path = address.path.removeprefix("/repos/o/r")
        name = f"{method} {path}"
        if path == "/graphql":
            mutation = re.search(r"  (\w+)\(input", body["query"])
            name += f" {mutation[1] if mutation else 'resolved'}"
        self.requests.append(name)
        for failure in self.failures:
            if re.search(failure.request, name):
                self.failures.remove(failure)
                if failure.lands:
                    self._usual(method, path, body)
                error = {"message": failure.message}
                if failure.status == 200:
                    return 200, failure.headers, {"data": None, "errors": [error]}
                return failure.status, failure.headers, error
        status, answer = self._usual(method, path, body)
        headers = {}
        if isinstance(answer, list):
            query = parse_qs(address.query)
            answer = [
                a for a in answer if a.get("state", "") in query.get("state", [a.get("state", "")])
            ]
            page = int(query.get("page", ["1"])[0])
            if len(answer) > page * 100:
                rest = re.sub(r"&page=\d+", "", address.query)
                following = f"{self.api}{address.path}?{rest}&page={page + 1}"
                headers["Link"] = f'<{following}>; rel="next"'
            answer = answer[(page - 1) * 100 : page * 100]
        return status, headers, answer

    def _usual(self, method: str, path: str, body: Any) -> tuple[int, Any]:
        if path == "/graphql":
            return 200, self._graphql(body["query"], body["variables"])
        last = path.rsplit("/", 1)[-1]
        number = int(last) if last.isdigit() else 0
        match method, re.sub(r"/\d{2,}", "/N", path):
            case "GET", "/pulls":
                own = {"number": 7, "state": self.state, "head": {"sha": self.head}}
                return 200, [p for p in (own, *self.others) if p["state"] == "open"]
            case "GET", "/pulls/7":
                pull = {"number": 7, "node_id": "PULL", "head": {"sha": self.head}}
                pull |= {"state": self.state, "merged": self.merged}
                return 200, {**pull, "base": {"sha": self.base}}
            case "GET", "/pulls/7/files":
                return 200, self.files[:3000]
            case "GET", "/pulls/7/comments":
                return 200, self.visible()
            case "GET", "/pulls/7/reviews":
                return 200, [r for r in self.reviews.values() if r["state"] != "DISMISSED"]
            case "DELETE", "/pulls/7/reviews/N":
                del self.reviews[number]
                self.threads = [t for t in self.threads if t["review"] != number]
                return 200, {}
            case "GET", "/pulls/7/reviews/N/comments":
                review = int(path.split("/")[-2])
                return 200, [t for t in self.threads if t["review"] == review]
            case "DELETE", "/pulls/comments/N":
                kept = [t for t in self.threads if t["id"] != number]
                if len(kept) == len(self.threads):
                    return 404, {"message": "Not Found"}
                self.threads = kept
                return 204, None
            case "GET", "/issues/7/comments":
                return 200, self.comments
            case "POST", "/issues/7/comments":
                comment = {"id": self.number(), "body": body["body"], "user": {"login": BOT}}
                self.comments.append(comment)
                return 201, comment
            case "PATCH", "/issues/comments/N":
                found = next(c for c in self.comments if c["id"] == number)
                found["body"] = body["body"]
                return 200, found
            case "GET", "/code-scanning/alerts":
                return 200, self.alerts
            case "GET", path if path.startswith("/code-scanning/alerts/"):
                return 200, next(a for a in self.alerts if a["number"] == int(last))
            case "PATCH", path if path.startswith("/code-scanning/alerts/"):
                alert = next(a for a in self.alerts if a["number"] == int(last))
                if alert["state"] == body["state"] == "dismissed":
                    return 400, {"message": "Alert is already dismissed."}
                alert.update(body)
                if body["state"] == "open" and alert.get("fixed_at"):
                    alert["state"] = "fixed"
                return 200, alert
            case "GET", "/code-scanning/analyses":
                return 200, self.analyses
            case "GET", path if path.startswith("/code-scanning/sarifs/"):
                return 200, self.sarif
            case "GET", "/commits/refs%2Fheads%2Fmain":
                if self.main is None:
                    return 422, {"message": "No commit found for SHA: refs/heads/main"}
                return 200, {"sha": self.main}
            case "GET", path if path.startswith("/compare/"):
                return 200, {"merge_base_commit": {"sha": self.merge_base}}
        return 404, {"message": f"Not Found: {method} {path}"}

    def _graphql(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        if "addPullRequestReviewThread" in query:
            return {"data": {"addPullRequestReviewThread": {"thread": self._add(variables)}}}
        if "addPullRequestReview" in query:
            if any(r["state"] == "PENDING" for r in self.reviews.values()):
                return _refused("User can only have one pending review per pull request")
            number = self.number()
            made = {"id": number, "node_id": f"R{number}", "state": "PENDING"}
            self.reviews[number] = {**made, "commit": variables["commit"]}
            answer = {"id": f"R{number}", "fullDatabaseId": str(number)}
            return {"data": {"addPullRequestReview": {"pullRequestReview": answer}}}
        if "submitPullRequestReview" in query:
            review = self.reviews[int(variables["review"][1:])]
            if review["state"] != "PENDING":
                return _refused("Can not submit a review that is not pending")
            review["state"] = "COMMENTED"
            return {"data": {"submitPullRequestReview": {"pullRequestReview": {"id": "R"}}}}
        nodes = [
            {
                "isResolved": t["id"] in self.resolved,
                "comments": {"nodes": [{"fullDatabaseId": str(t["id"])}]},
            }
            for t in self.visible()
        ]
        start = int(variables["after"] or 0)
        page = {"hasNextPage": len(nodes) > start + 100, "endCursor": str(start + 100)}
        threads = {"pageInfo": page, "nodes": nodes[start : start + 100]}
        return {"data": {"repository": {"pullRequest": {"reviewThreads": threads}}}}

    def _add(self, wanted: dict[str, Any]) -> dict[str, Any] | None:
        first, last = wanted.get("startLine"), wanted.get("line")
        if wanted["subject"] == "FILE":
            if not self.takes_files:
                return None
            last = 1
        elif (shown := self.shown.get(wanted["path"])) is not None and not {
            first or last,
            last,
        } <= shown:
            return None
        number = self.thread(
            wanted["body"],
            path=wanted["path"],
            line=last,
            side=wanted.get("side"),
            start_line=first,
            subject_type=wanted["subject"].lower(),
            review=int(wanted["review"][1:]),
        )
        return {"id": f"T{number}"}


def _refused(message: str) -> dict[str, Any]:
    return {"data": None, "errors": [{"type": "UNPROCESSABLE", "message": message}]}


def serve(state: StandIn) -> ThreadingHTTPServer:
    """Answer for `state` on a free port of this machine, until `shutdown`."""

    class Handler(BaseHTTPRequestHandler):
        def _answer(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length)) if length else None
            status, headers, answer = state.answer(self.command, self.path, body)
            text = b"" if answer is None else json.dumps(answer).encode()
            self.send_response(status)
            for name, value in {**headers, "Content-Length": str(len(text))}.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(text)

        do_GET = do_POST = do_PATCH = do_DELETE = _answer

        def log_message(self, format: str, *arguments: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    state.api = f"http://127.0.0.1:{server.server_port}"
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    return server
