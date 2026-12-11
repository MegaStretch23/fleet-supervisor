# fleet-supervisor

A small Python CLI that runs headless `claude -p` jobs under watchdogs and writes a run ledger.
It records the failures that stall unattended runs: **hangs**, **plan-limit (weekly usage) stalls**,
**errors**, **retries** and **cost per attempt**.

No hosted dashboard. One command, one JSONL file, MIT licence.

## Install

```bash
git clone https://github.com/MegaStretch23/fleet-supervisor
cd fleet-supervisor
uv run fleet-supervisor --help        # or: pip install .
```

Requires Python 3.10+ and the `claude` CLI on `PATH` (or pass `--claude-bin`).

## Use

```bash
# one prompt, with watchdogs, up to 2 retries, one ledger row per attempt
fleet-supervisor run --prompt-file brief.md --ledger fleet-ledger.jsonl \
    --idle-timeout 600 --wall-timeout 3600 --retries 2

# totals: attempts, retries, cost, and per-status counts
fleet-supervisor summary --ledger fleet-ledger.jsonl --by-run
```

The result text goes to stdout; progress goes to stderr.

### What it does per attempt

1. Runs `claude -p <prompt> --output-format stream-json --verbose` in its own process group.
2. **Hang**: no byte of stdout or stderr for `--idle-timeout` seconds, or `--wall-timeout` reached.
   The group the supervisor started is sent SIGTERM, then SIGKILL after 5 s. Nothing else is signalled.
3. **Plan-limit stall**: a failed run whose result text (or, with no result event, its output) matches
   limit wording such as `usage limit`, `weekly limit` or `limit reached`. Not retried.
4. **Error**: any other failure (non-zero exit, `is_error`, no result event). Retried.
5. **Ok**: exit 0 with a result event whose `is_error` is false.

Hangs and errors are retried after `--backoff` × attempt number seconds.

### Exit codes

| code | meaning |
|---|---|
| 0 | ok |
| 2 | usage (empty or missing prompt) |
| 3 | plan-limit stall; not retried. Reroute, or retry after the reset |
| 4 | hang, after the last retry |
| 5 | error, after the last retry (includes a missing `claude` binary) |

### Ledger format

`fleet-ledger.jsonl`, one JSON object per attempt:

```json
{"attempt": 1, "cost_usd": 0.0123, "duration_s": 4.2, "exit_code": 0, "model": null,
 "prompt_chars": 812, "reason": "result event, is_error=false", "run_id": "3f9a1c2b7d",
 "status": "ok", "ts": "2026-12-11T14:40:00+00:00"}
```

`status` is one of `ok`, `hang`, `limit_stall`, `error`. `cost_usd` is `null` when the output carried no cost field.

## Verified and not verified

- **Verified by the test suite** (`uv run pytest`): classification of ok, hang, limit-stall and error outputs;
  the watchdog kills a hung child; a limit stall is not retried; a hang followed by an ok is retried and
  both attempts land in the ledger; a missing binary becomes an error row. These tests drive a **stub**
  `claude` (`tests/fake_claude.py`), not the real CLI.
- **Assumed, not validated against every Claude Code version**: the stream-json `result` event carries
  `is_error`, `result` and `total_cost_usd`. The parser tolerates their absence (cost becomes `null`).
- Not built: a web UI, PyPI or directory publishing, scheduling, automatic rerouting to another model.

## Develop

```bash
uv run pytest
```

## Licence

MIT. See [LICENSE](LICENSE).
