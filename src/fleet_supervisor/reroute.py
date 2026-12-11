"""Model ladder and the reroute decision for one stalled attempt.

A ladder lists models from most to least expensive, for example
`opus,sonnet,haiku`. A job starts on the first rung. When an attempt stalls
it is not waited on: a plan-limit stall moves the job to the next (cheaper)
rung at once, and a hang that has used up its retries on the current rung
moves it down too. The last rung never reroutes; the run stops instead.

Pure functions only. The CLI supplies the rung, the attempt count on that
rung and the status; this module returns what to do next.
"""

from __future__ import annotations

from dataclasses import dataclass

from .detect import ERROR, HANG, LIMIT_STALL, OK

DONE = "done"
RETRY = "retry"
REROUTE = "reroute"
STOP = "stop"


@dataclass(frozen=True)
class Decision:
    action: str
    reason: str
    to_model: str | None = None


def parse_ladder(text: str) -> list[str]:
    """`"opus, sonnet,haiku"` -> `["opus", "sonnet", "haiku"]`. Empty entries are dropped."""
    return [part.strip() for part in text.split(",") if part.strip()]


def _label(model: str | None) -> str:
    return model or "default"


def decide(
    status: str,
    *,
    rungs: list[str | None],
    rung: int,
    rung_attempts: int,
    retries: int,
) -> Decision:
    """What to do after one attempt.

    rung           index of the model the attempt ran on
    rung_attempts  attempts run on this rung so far, counting this one (1-based)
    retries        retries allowed on one rung after its first attempt
    """
    if status == OK:
        return Decision(DONE, "ok")
    current = _label(rungs[rung])
    cheaper = rung + 1 < len(rungs)
    if status == LIMIT_STALL:
        if cheaper:
            nxt = _label(rungs[rung + 1])
            return Decision(
                REROUTE,
                f"plan limit on {current}: moved to cheaper rung {nxt} instead of waiting",
                rungs[rung + 1],
            )
        return Decision(STOP, f"plan limit on {current}, the last rung: nothing cheaper; wait for the reset")
    if status in (HANG, ERROR) and rung_attempts <= retries:
        return Decision(RETRY, f"{status} on {current}: retry {rung_attempts}/{retries}")
    if status == HANG and cheaper:
        nxt = _label(rungs[rung + 1])
        return Decision(
            REROUTE,
            f"hang on {current} after {rung_attempts} attempt(s): moved to cheaper rung {nxt}",
            rungs[rung + 1],
        )
    return Decision(STOP, f"{status} on {current} after {rung_attempts} attempt(s); no cheaper rung left")
