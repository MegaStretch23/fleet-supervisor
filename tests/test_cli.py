import json
import shlex
import sys
from pathlib import Path

import pytest

from fleet_supervisor.cli import main

STUB = Path(__file__).with_name("fake_claude.py")
CLAUDE_BIN = f"{shlex.quote(sys.executable)} -I {shlex.quote(str(STUB))}"


@pytest.fixture
def ledger(tmp_path):
    return tmp_path / "ledger.jsonl"


def rows(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def run(ledger, *extra, mode="ok", monkeypatch=None):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", mode)
    return main(["run", "--prompt", "say hi", "--ledger", str(ledger),
                 "--claude-bin", CLAUDE_BIN, "--backoff", "0", *extra])


def test_ok_path_writes_one_row_with_cost(ledger, monkeypatch, capsys):
    assert run(ledger, monkeypatch=monkeypatch) == 0
    (row,) = rows(ledger)
    assert row["status"] == "ok" and row["attempt"] == 1
    assert row["cost_usd"] == pytest.approx(0.0123) and row["exit_code"] == 0
    assert "stub-ok" in capsys.readouterr().out


def test_hang_path_is_killed_and_recorded(ledger, monkeypatch):
    code = run(ledger, "--idle-timeout", "1.5", "--retries", "0", mode="hang", monkeypatch=monkeypatch)
    assert code == 4
    (row,) = rows(ledger)
    assert row["status"] == "hang" and row["duration_s"] < 30
    assert "idle timeout" in row["reason"]


def test_limit_stall_is_recorded_and_not_retried(ledger, monkeypatch):
    code = run(ledger, "--retries", "2", mode="limit", monkeypatch=monkeypatch)
    assert code == 3
    (row,) = rows(ledger)
    assert row["status"] == "limit_stall" and "usage limit" in row["reason"]


def test_error_retries_then_gives_up(ledger, monkeypatch):
    code = run(ledger, "--retries", "1", mode="error", monkeypatch=monkeypatch)
    assert code == 5
    assert [r["status"] for r in rows(ledger)] == ["error", "error"]


def test_hang_then_ok_retry_path(ledger, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_STATE", str(tmp_path / "calls"))
    code = run(ledger, "--idle-timeout", "1.5", "--retries", "2", mode="flaky-hang", monkeypatch=monkeypatch)
    assert code == 0
    assert [(r["attempt"], r["status"]) for r in rows(ledger)] == [(1, "hang"), (2, "ok")]
    assert len({r["run_id"] for r in rows(ledger)}) == 1


def test_summary_counts_retries_and_cost(ledger, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("FAKE_CLAUDE_STATE", str(tmp_path / "calls"))
    run(ledger, "--idle-timeout", "1.5", "--retries", "2", mode="flaky-hang", monkeypatch=monkeypatch)
    capsys.readouterr()
    assert main(["summary", "--ledger", str(ledger)]) == 0
    out = capsys.readouterr().out
    assert "attempts: 2" in out and "retries: 1" in out and "cost: $0.0123" in out


def test_missing_binary_is_an_error_row(ledger, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "ok")
    code = main(["run", "--prompt", "x", "--ledger", str(ledger), "--retries", "0",
                 "--claude-bin", "/nonexistent/claude-binary"])
    assert code == 5
    (row,) = rows(ledger)
    assert row["status"] == "error" and "not found" in row["reason"]


def test_empty_prompt_is_usage_error(ledger):
    assert main(["run", "--prompt", "   ", "--ledger", str(ledger)]) == 2
    assert not ledger.exists()
