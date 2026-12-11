"""Classify one headless `claude -p` attempt from its exit code and output.

Pure functions only: no processes, no files. The CLI feeds in what it observed
(exit code, captured stdout/stderr, whether the watchdog killed the run) and
gets back a status plus a human-readable reason.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

OK = "ok"
HANG = "hang"
LIMIT_STALL = "limit_stall"
ERROR = "error"

# Phrases the Claude CLI prints when the plan's usage window is exhausted.
# Matched case-insensitively against the final result text (or, when no result
# event exists, against stderr + stdout).
LIMIT_RE = re.compile(
    r"usage limit|weekly limit|5-hour limit|limit reached|rate[ _-]?limit|out of extra usage",
    re.IGNORECASE,
)

# Failures that are worth retrying as-is (server side, network).
TRANSIENT_RE = re.compile(
    r"overloaded|\b5\d\d\b|timed? ?out|ECONNRESET|socket hang up|network error",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Attempt:
    status: str
    reason: str
    cost_usd: float | None = None
    result_text: str = ""


def parse_result_event(stdout: str) -> dict | None:
    """Return the last `{"type": "result"}` event of a stream-json transcript."""
    last: dict | None = None
    for line in stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and event.get("type") == "result":
            last = event
    return last


def _first_matching_line(text: str, pattern: re.Pattern[str]) -> str:
    for line in text.splitlines():
        if pattern.search(line):
            return line.strip()[:200]
    return text.strip()[:200]


def _as_cost(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def classify(
    *,
    exit_code: int | None,
    stdout: str,
    stderr: str,
    hung: bool = False,
    timed_out: bool = False,
) -> Attempt:
    """Decide what one attempt was.

    Order matters: a watchdog kill is a hang regardless of what was printed;
    a limit message wins over a generic error; an exit 0 with a clean result
    event is the only ok.
    """
    event = parse_result_event(stdout)
    cost = _as_cost(event.get("total_cost_usd", event.get("cost_usd"))) if event else None
    result_text = str(event.get("result") or "") if event else ""
    is_error = bool(event.get("is_error")) if event else False

    if hung:
        return Attempt(HANG, "no output for the idle timeout; process group killed", cost)
    if timed_out:
        return Attempt(HANG, "wall-clock timeout reached; process group killed", cost)

    failed = (exit_code != 0) or is_error
    if not failed and event is not None:
        return Attempt(OK, "result event, is_error=false", cost, result_text)
    if not failed:
        return Attempt(ERROR, "exit 0 but no result event in the output", cost)

    probe = result_text if event is not None else f"{stderr}\n{stdout}"
    if LIMIT_RE.search(probe):
        line = _first_matching_line(probe, LIMIT_RE)
        return Attempt(LIMIT_STALL, f"plan limit: {line}", cost, result_text)
    if event is not None and result_text:
        reason = f"claude reported an error: {_first_matching_line(result_text, TRANSIENT_RE)}"
    else:
        reason = f"exit {exit_code}: {_first_matching_line(stderr or stdout, TRANSIENT_RE)}"
    return Attempt(ERROR, reason, cost, result_text)


def is_retryable(status: str) -> bool:
    """Hangs and errors are retried; a plan-limit stall is not (it waits for the reset)."""
    return status in (HANG, ERROR)
