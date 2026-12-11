from fleet_supervisor.detect import ERROR, HANG, LIMIT_STALL, OK, classify, is_retryable

RESULT_OK = '{"type": "result", "is_error": false, "result": "done", "total_cost_usd": 0.5}'
RESULT_LIMIT = '{"type": "result", "is_error": true, "result": "Claude AI usage limit reached. Resets at 5pm."}'
RESULT_500 = '{"type": "result", "is_error": true, "result": "API Error: 500 Internal server error"}'


def test_clean_result_is_ok_with_cost():
    a = classify(exit_code=0, stdout=RESULT_OK, stderr="")
    assert a.status == OK and a.cost_usd == 0.5 and a.result_text == "done"


def test_idle_kill_is_hang_even_with_output():
    assert classify(exit_code=-9, stdout=RESULT_OK, stderr="", hung=True).status == HANG


def test_wall_clock_kill_is_hang():
    assert classify(exit_code=-15, stdout="", stderr="", timed_out=True).status == HANG


def test_limit_in_result_event_is_limit_stall():
    a = classify(exit_code=1, stdout=RESULT_LIMIT, stderr="")
    assert a.status == LIMIT_STALL and "usage limit" in a.reason


def test_limit_text_in_stderr_without_event_is_limit_stall():
    a = classify(exit_code=1, stdout="", stderr="Error: weekly limit reached")
    assert a.status == LIMIT_STALL


def test_limit_words_in_successful_text_do_not_stall():
    text = '{"type": "result", "is_error": false, "result": "we hit a rate limit in the docs"}'
    assert classify(exit_code=0, stdout=text, stderr="").status == OK


def test_server_error_is_error_and_retryable():
    a = classify(exit_code=1, stdout=RESULT_500, stderr="")
    assert a.status == ERROR and is_retryable(a.status)


def test_exit_zero_without_result_event_is_error():
    assert classify(exit_code=0, stdout="plain text", stderr="").status == ERROR


def test_limit_is_not_retryable():
    assert not is_retryable(LIMIT_STALL)
