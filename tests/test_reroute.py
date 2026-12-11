import pytest

from fleet_supervisor.detect import ERROR, HANG, LIMIT_STALL, OK
from fleet_supervisor.reroute import DONE, REROUTE, RETRY, STOP, decide, parse_ladder

LADDER = ["opus", "sonnet", "haiku"]


def test_parse_ladder_trims_and_drops_empty():
    assert parse_ladder(" opus, sonnet ,,haiku ") == ["opus", "sonnet", "haiku"]
    assert parse_ladder(" , ") == []


def test_ok_is_done():
    assert decide(OK, rungs=LADDER, rung=0, rung_attempts=1, retries=2).action == DONE


def test_limit_stall_reroutes_to_next_rung_without_retry():
    d = decide(LIMIT_STALL, rungs=LADDER, rung=0, rung_attempts=1, retries=2)
    assert d.action == REROUTE and d.to_model == "sonnet" and "instead of waiting" in d.reason


def test_limit_stall_on_last_rung_stops():
    d = decide(LIMIT_STALL, rungs=LADDER, rung=2, rung_attempts=1, retries=2)
    assert d.action == STOP and d.to_model is None and "wait for the reset" in d.reason


@pytest.mark.parametrize("status", [HANG, ERROR])
def test_retries_stay_on_the_same_rung_first(status):
    d = decide(status, rungs=LADDER, rung=0, rung_attempts=2, retries=2)
    assert d.action == RETRY and d.to_model is None


def test_hang_after_retries_reroutes_down():
    d = decide(HANG, rungs=LADDER, rung=0, rung_attempts=3, retries=2)
    assert d.action == REROUTE and d.to_model == "sonnet"


def test_error_after_retries_does_not_reroute():
    d = decide(ERROR, rungs=LADDER, rung=0, rung_attempts=3, retries=2)
    assert d.action == STOP and d.to_model is None


def test_hang_on_last_rung_stops():
    assert decide(HANG, rungs=LADDER, rung=2, rung_attempts=3, retries=2).action == STOP


def test_single_default_rung_never_reroutes():
    assert decide(LIMIT_STALL, rungs=[None], rung=0, rung_attempts=1, retries=0).action == STOP
