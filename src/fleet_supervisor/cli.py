"""fleet-supervisor: run headless `claude -p` jobs and write a run ledger.

    fleet-supervisor run --prompt-file brief.md --ledger fleet-ledger.jsonl
    fleet-supervisor summary --ledger fleet-ledger.jsonl

Every attempt appends one JSON row to the ledger: hangs (idle or wall-clock
watchdog, process group killed), plan-limit stalls, errors, cost per attempt
and retries, and every reroute to a cheaper model rung (--ladder). Exit codes:
0 ok, 2 usage, 3 limit stall with no cheaper rung left, 4 hang with no cheaper
rung left, 5 error after the last retry.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import signal
import subprocess
import sys
import threading
import time
import uuid
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from .detect import ERROR, HANG, LIMIT_STALL, OK, Attempt, classify
from .reroute import DONE, REROUTE, RETRY, decide, parse_ladder

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_LIMIT = 3
EXIT_HANG = 4
EXIT_ERROR = 5

KILL_GRACE_S = 5.0
POLL_S = 0.5


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class _PipeReader(threading.Thread):
    """Drain one pipe, keep its text, and stamp the time of the last byte."""

    def __init__(self, pipe) -> None:
        super().__init__(daemon=True)
        self._pipe = pipe
        self._chunks: list[str] = []
        self.last_activity = time.monotonic()

    def run(self) -> None:
        for line in iter(self._pipe.readline, ""):
            self._chunks.append(line)
            self.last_activity = time.monotonic()
        self._pipe.close()

    def text(self) -> str:
        return "".join(self._chunks)


def _kill_group(proc: subprocess.Popen) -> None:
    """Stop the process group this run started (its pid == its pgid)."""
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        proc.wait(KILL_GRACE_S)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()


def run_attempt(
    argv: list[str], *, idle_timeout: float, wall_timeout: float
) -> tuple[Attempt, float, int | None]:
    """Run one `claude` invocation under the watchdogs.

    Returns (attempt, duration_s, exit_code). The child gets its own session so
    a kill reaches anything it spawned, and only the pid we started is signalled.
    """
    proc = subprocess.Popen(
        argv,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        start_new_session=True,
    )
    out, err = _PipeReader(proc.stdout), _PipeReader(proc.stderr)
    out.start()
    err.start()
    started = time.monotonic()
    hung = timed_out = False
    while proc.poll() is None:
        now = time.monotonic()
        if now - max(out.last_activity, err.last_activity) > idle_timeout:
            hung = True
            break
        if now - started > wall_timeout:
            timed_out = True
            break
        time.sleep(POLL_S)
    if proc.poll() is None:
        _kill_group(proc)
    out.join(5)
    err.join(5)
    duration = time.monotonic() - started
    attempt = classify(
        exit_code=proc.returncode,
        stdout=out.text(),
        stderr=err.text(),
        hung=hung,
        timed_out=timed_out,
    )
    return attempt, duration, proc.returncode


def build_argv(args: argparse.Namespace, prompt: str, model: str | None) -> list[str]:
    argv = shlex.split(args.claude_bin) + [
        "-p",
        prompt,
        "--output-format",
        "stream-json",
        "--verbose",
    ]
    if model:
        argv += ["--model", model]
    if args.max_budget_usd is not None:
        argv += ["--max-budget-usd", str(args.max_budget_usd)]
    for extra in args.claude_arg or []:
        argv.append(extra)
    return argv


def append_row(ledger: Path, row: dict) -> None:
    ledger.parent.mkdir(parents=True, exist_ok=True)
    with ledger.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, sort_keys=True) + "\n")


def read_rows(ledger: Path) -> list[dict]:
    if not ledger.exists():
        return []
    rows: list[dict] = []
    for line in ledger.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _read_prompt(args: argparse.Namespace) -> str | None:
    if args.prompt is not None:
        return args.prompt
    if args.prompt_file == "-":
        return sys.stdin.read()
    if args.prompt_file:
        return Path(args.prompt_file).read_text(encoding="utf-8")
    return None


def cmd_run(args: argparse.Namespace) -> int:
    try:
        prompt = _read_prompt(args)
    except OSError as exc:
        print(f"fleet-supervisor: cannot read prompt: {exc}", file=sys.stderr)
        return EXIT_USAGE
    if not prompt or not prompt.strip():
        print("fleet-supervisor: empty prompt", file=sys.stderr)
        return EXIT_USAGE

    if args.ladder is not None and args.model is not None:
        print("fleet-supervisor: use --ladder or --model, not both", file=sys.stderr)
        return EXIT_USAGE
    if args.ladder is not None:
        rungs: list[str | None] = list(parse_ladder(args.ladder))
        if not rungs:
            print("fleet-supervisor: --ladder has no model names", file=sys.stderr)
            return EXIT_USAGE
    else:
        rungs = [args.model]

    run_id = args.run_id or uuid.uuid4().hex[:10]
    ledger = Path(args.ledger)
    rung = 0
    rung_attempts = 0
    attempt_no = 0
    last_status = ERROR
    while True:
        attempt_no += 1
        rung_attempts += 1
        model = rungs[rung]
        try:
            attempt, duration, code = run_attempt(
                build_argv(args, prompt, model),
                idle_timeout=args.idle_timeout,
                wall_timeout=args.wall_timeout,
            )
        except FileNotFoundError as exc:
            attempt = Attempt(ERROR, f"claude binary not found: {exc.filename}")
            duration, code = 0.0, None

        last_status = attempt.status
        decision = decide(
            attempt.status,
            rungs=rungs,
            rung=rung,
            rung_attempts=rung_attempts,
            retries=args.retries,
        )
        append_row(
            ledger,
            {
                "ts": _now(),
                "run_id": run_id,
                "attempt": attempt_no,
                "rung": rung,
                "rung_attempt": rung_attempts,
                "status": attempt.status,
                "reason": attempt.reason,
                "exit_code": code,
                "duration_s": round(duration, 2),
                "cost_usd": attempt.cost_usd,
                "model": model,
                "decision": decision.action,
                "decision_reason": decision.reason,
                "to_model": decision.to_model if decision.action == REROUTE else None,
                "prompt_chars": len(prompt),
            },
        )
        print(
            f"[{run_id}] attempt {attempt_no} on {model or 'default'}: {attempt.status} - {attempt.reason}"
            f"\n[{run_id}]   decision: {decision.action} - {decision.reason}",
            file=sys.stderr,
        )
        if decision.action == DONE:
            print(attempt.result_text)
            return EXIT_OK
        if decision.action == REROUTE:
            rung += 1
            rung_attempts = 0
            continue
        if decision.action == RETRY:
            time.sleep(args.backoff * rung_attempts)
            continue
        return {LIMIT_STALL: EXIT_LIMIT, HANG: EXIT_HANG}.get(last_status, EXIT_ERROR)


def cmd_summary(args: argparse.Namespace) -> int:
    rows = read_rows(Path(args.ledger))
    if not rows:
        print(f"no ledger rows in {args.ledger}")
        return EXIT_OK
    counts: dict[str, int] = defaultdict(int)
    runs: dict[str, dict] = defaultdict(lambda: {"attempts": 0, "cost": 0.0, "last": ""})
    total_cost = 0.0
    for row in rows:
        status = str(row.get("status", "?"))
        counts[status] += 1
        run = runs[str(row.get("run_id", "?"))]
        run["attempts"] += 1
        run["last"] = status
        cost = row.get("cost_usd")
        if isinstance(cost, (int, float)):
            run["cost"] += float(cost)
            total_cost += float(cost)
    # retries = attempts after the first on the same rung; reroutes = moves to a cheaper rung
    retries = sum(1 for row in rows if int(row.get("rung_attempt", row.get("attempt", 1)) or 1) > 1)
    reroutes = sum(1 for row in rows if row.get("decision") == REROUTE)
    print(
        f"attempts: {len(rows)}  runs: {len(runs)}  retries: {retries}  reroutes: {reroutes}"
        f"  cost: ${total_cost:.4f}"
    )
    for status in (OK, HANG, LIMIT_STALL, ERROR):
        print(f"  {status:<12} {counts.get(status, 0)}")
    if args.by_run:
        print("runs:")
        for run_id, info in sorted(runs.items()):
            print(f"  {run_id}  attempts={info['attempts']}  last={info['last']}  cost=${info['cost']:.4f}")
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fleet-supervisor",
        description="Run headless `claude -p` jobs under watchdogs and log every attempt.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="run one prompt with watchdogs, retries and a ledger row per attempt")
    source = run.add_mutually_exclusive_group()
    source.add_argument("--prompt", help="prompt text")
    source.add_argument("--prompt-file", help="read the prompt from a file ('-' = stdin)")
    run.add_argument("--ledger", default=os.environ.get("FLEET_LEDGER", "fleet-ledger.jsonl"))
    run.add_argument("--run-id", help="id for this run (default: random)")
    run.add_argument("--claude-bin", default=os.environ.get("FLEET_CLAUDE_BIN", "claude"),
                     help="command that runs claude (shell-split, default: claude)")
    run.add_argument("--model", help="passed through as --model")
    run.add_argument("--ladder",
                     help="models from most to least expensive, e.g. opus,sonnet,haiku. A stalled "
                          "attempt reroutes to the next rung instead of waiting (replaces --model)")
    run.add_argument("--max-budget-usd", type=float, help="passed through as --max-budget-usd")
    run.add_argument("--claude-arg", action="append", help="extra argument passed to claude (repeatable)")
    run.add_argument("--idle-timeout", type=float, default=600.0,
                     help="seconds with no output before a run counts as hung (default 600)")
    run.add_argument("--wall-timeout", type=float, default=3600.0,
                     help="hard cap on one attempt in seconds (default 3600)")
    run.add_argument("--retries", type=int, default=2, help="retries after a hang or error (default 2)")
    run.add_argument("--backoff", type=float, default=5.0, help="seconds x attempt number between retries")
    run.set_defaults(func=cmd_run)

    summary = sub.add_parser("summary", help="totals from the ledger: statuses, retries, cost")
    summary.add_argument("--ledger", default=os.environ.get("FLEET_LEDGER", "fleet-ledger.jsonl"))
    summary.add_argument("--by-run", action="store_true", help="also list each run")
    summary.set_defaults(func=cmd_summary)
    return parser


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
