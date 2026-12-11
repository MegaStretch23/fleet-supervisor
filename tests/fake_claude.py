"""Stub standing in for `claude -p` in the tests. It is NOT the real CLI.

FAKE_CLAUDE_MODE selects the behaviour:
  ok            stream-json result, is_error=false, cost 0.0123, exit 0
  hang          prints the init event, then sleeps (the watchdog must kill it)
  limit         result with is_error=true and the plan-limit text, exit 1
  error         result with is_error=true and an HTTP 500 text, exit 1
  flaky-hang    first call hangs, later calls return ok (state in FAKE_CLAUDE_STATE)
  limit-except-model  plan-limit result unless --model equals FAKE_CLAUDE_OK_MODEL (ok then)
"""

import json
import os
import pathlib
import sys
import time

mode = os.environ.get("FAKE_CLAUDE_MODE", "ok")
if mode == "limit-except-model":
    argv = sys.argv[1:]
    model = argv[argv.index("--model") + 1] if "--model" in argv else None
    mode = "ok" if model == os.environ.get("FAKE_CLAUDE_OK_MODEL") else "limit"
if mode == "flaky-hang":
    counter = pathlib.Path(os.environ["FAKE_CLAUDE_STATE"])
    calls = int(counter.read_text()) if counter.exists() else 0
    counter.write_text(str(calls + 1))
    mode = "hang" if calls == 0 else "ok"

print(json.dumps({"type": "system", "subtype": "init", "args": sys.argv[1:]}), flush=True)

if mode == "hang":
    time.sleep(600)
    sys.exit(0)

if mode == "limit":
    text, is_error, code = "Claude AI usage limit reached. Your limit resets at 5pm (America/New_York).", True, 1
elif mode == "error":
    text, is_error, code = "API Error: 500 Internal server error", True, 1
else:
    text, is_error, code = "stub-ok", False, 0

print(json.dumps({
    "type": "result",
    "subtype": "success" if not is_error else "error",
    "is_error": is_error,
    "result": text,
    "total_cost_usd": 0.0123 if not is_error else 0.0,
    "num_turns": 1,
}), flush=True)
sys.exit(code)
