# fleet-supervisor

A small Python CLI that runs headless `claude -p` jobs under watchdogs. It detects a **hung** run,
detects a run **stalled on the plan's usage limit**, **reroutes** the stalled job to a cheaper model
rung instead of waiting, and appends one JSON line per attempt to a local run ledger.

No hosted dashboard. One entrypoint, one JSONL file, MIT licence.

## Install

```bash
git clone https://github.com/MegaStretch23/fleet-supervisor
cd fleet-supervisor
uv run fleet-supervisor --help        # or: pip install .
```

Requires Python 3.10+ and the `claude` CLI on `PATH` (or pass `--claude-bin`).

## Use

```bash
# one prompt, on opus; a plan-limit stall reroutes to sonnet, then haiku
fleet-supervisor run --prompt-file brief.md --ledger fleet-ledger.jsonl \
    --ladder opus,sonnet,haiku --idle-timeout 600 --wall-timeout 3600 --retries 2

# totals: attempts, retries, reroutes, cost, and per-status counts
fleet-supervisor summary --ledger fleet-ledger.jsonl --by-run
```

`--ladder` lists models from most to least expensive. Without it, `--model` (or no model) is one rung
and there is nothing to reroute to. The result text goes to stdout; progress goes to stderr.

## Hang and limit detection

Each attempt runs `claude -p <prompt> --output-format stream-json --verbose` in its own process group.

- **Hang.** No byte of stdout or stderr for `--idle-timeout` seconds, or `--wall-timeout` reached.
  The group the supervisor started gets SIGTERM, then SIGKILL after 5 s. Nothing else is signalled.
- **Limit stall.** A failed run whose result text (or, with no result event, its output) matches limit
  wording: `usage limit`, `weekly limit`, `5-hour limit`, `limit reached`, `rate limit`, `out of extra usage`.
- **Error.** Any other failure: non-zero exit, `is_error`, or no result event.
- **Ok.** Exit 0 with a result event whose `is_error` is false.

## Reroute decision

Decisions live in `src/fleet_supervisor/reroute.py` (pure functions, unit-tested):

| attempt result | what happens next |
|---|---|
| ok | done, exit 0 |
| limit stall | **reroute** to the next cheaper rung at once, no retry on the same rung. On the last rung: stop (exit 3) |
| hang or error | retry on the same rung, up to `--retries`, with `--backoff` × attempt number between tries |
| hang after its retries | **reroute** to the next cheaper rung. On the last rung: stop (exit 4) |
| error after its retries | stop (exit 5). An error does not reroute: a cheaper model will not fix a bad request |

Every ledger row records its `decision`, the `decision_reason` and, for a reroute, `to_model`.

### Reroute example

Real output from `examples/demo.sh`, run against the stub `tests/fake_claude.py` (plan limit on opus and
sonnet, haiku answers):

```
[ba5e9774f0] attempt 1 on opus: limit_stall - plan limit: Claude AI usage limit reached. Your limit resets at 5pm (America/New_York).
[ba5e9774f0]   decision: reroute - plan limit on opus: moved to cheaper rung sonnet instead of waiting
[ba5e9774f0] attempt 2 on sonnet: limit_stall - plan limit: Claude AI usage limit reached. Your limit resets at 5pm (America/New_York).
[ba5e9774f0]   decision: reroute - plan limit on sonnet: moved to cheaper rung haiku instead of waiting
[ba5e9774f0] attempt 3 on haiku: ok - result event, is_error=false
[ba5e9774f0]   decision: done - ok
stub-ok
exit=0
```

The full demo (hang flag, limit-stall flag, reroute, last-rung stop, ledger lines, summary) is in
`examples/demo.sh`; its captured output is `examples/demo-output.txt`. Run it with `bash examples/demo.sh`.

### Exit codes

| code | meaning |
|---|---|
| 0 | ok |
| 2 | usage (empty prompt, or `--ladder` together with `--model`) |
| 3 | plan-limit stall on the last rung; wait for the reset |
| 4 | hang on the last rung, after its retries |
| 5 | error after the last retry (includes a missing `claude` binary) |

## Ledger format

`fleet-ledger.jsonl`, one JSON object per attempt:

```json
{"attempt": 3, "cost_usd": 0.0123, "decision": "done", "decision_reason": "ok", "duration_s": 0.5,
 "exit_code": 0, "model": "haiku", "prompt_chars": 4, "reason": "result event, is_error=false",
 "rung": 2, "rung_attempt": 1, "run_id": "ba5e9774f0", "status": "ok", "to_model": null,
 "ts": "2026-12-11T18:21:26+00:00"}
```

`status` is one of `ok`, `hang`, `limit_stall`, `error`. `decision` is one of `done`, `retry`, `reroute`, `stop`.
`cost_usd` is `null` when the output carried no cost field. `rung` is the index on the ladder;
`rung_attempt` counts attempts on that rung. Rows written by 0.1.0 have no `rung`, `decision` or `to_model`.

## Verified and not verified

- **Verified by the test suite** (`uv run pytest`, 32 tests): classification of ok, hang, limit-stall and error
  outputs; the watchdog kills a hung child; a limit stall reroutes down the ladder without a same-rung retry;
  a limit stall on the last rung stops; a hang retries, then reroutes; a missing binary becomes an error row.
  These drive a **stub** `claude` (`tests/fake_claude.py`), not the real CLI.
- **Verified against the real CLI** (one run, Haiku, one-word prompt, 2026-12-11): an `ok` row at
  $0.0031 with `decision: done`. A run with `ANTHROPIC_API_KEY` set in the environment failed with
  `Credit balance is too low` and was classified `error`, not a limit stall: the API key outranks the
  OAuth login in the CLI, so unset it for a subscription run.
- **Not verified**: a real plan-limit stall and the reroute it causes on the live CLI (needs the plan at
  its limit). The reroute assumes the limit is per model, so a cheaper model can still run; that is
  [ASSUMPTION] and not checked against every plan. Behaviour on other Claude Code versions. The
  stream-json `result` event carrying `is_error`, `result` and `total_cost_usd` is assumed; the parser
  tolerates their absence (cost becomes `null`).
- **Not built**: a web UI or hosted dashboard, PyPI or directory publishing, scheduling, prices or checkout.

## Develop

```bash
uv run pytest
bash examples/demo.sh
```

## Licence

MIT. See [LICENSE](LICENSE).
