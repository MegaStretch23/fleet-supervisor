#!/usr/bin/env bash
# Runs the CLI against the stub claude (tests/fake_claude.py). It is NOT the real CLI.
# Shows: a hang flag, a limit-stall flag, a reroute decision, the ledger lines.
set -uo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
stub="$here/tests/fake_claude.py"
work="$(mktemp -d)"
ledger="$work/fleet-ledger.jsonl"
claude_bin="python3 -I $stub"
fs() { uv run --project "$here" fleet-supervisor "$@"; }

echo "== 1. hang flag: stub prints nothing after init; idle watchdog kills its process group"
FAKE_CLAUDE_MODE=hang fs run --prompt "demo" --ledger "$ledger" --claude-bin "$claude_bin" \
  --idle-timeout 2 --retries 0
echo "exit=$?"

echo
echo "== 2. limit-stall flag + reroute: plan limit on opus and sonnet, haiku succeeds"
FAKE_CLAUDE_MODE=limit-except-model FAKE_CLAUDE_OK_MODEL=haiku fs run --prompt "demo" \
  --ledger "$ledger" --claude-bin "$claude_bin" --ladder opus,sonnet,haiku --backoff 0
echo "exit=$?"

echo
echo "== 3. limit-stall on the last rung: nothing cheaper, the run stops (exit 3)"
FAKE_CLAUDE_MODE=limit-except-model FAKE_CLAUDE_OK_MODEL=sonnet fs run --prompt "demo" \
  --ledger "$ledger" --claude-bin "$claude_bin" --ladder haiku --backoff 0
echo "exit=$?"

echo
echo "== ledger rows written (one per attempt)"
cat "$ledger"
echo
echo "== summary"
fs summary --ledger "$ledger" --by-run
rm -rf "$work"
