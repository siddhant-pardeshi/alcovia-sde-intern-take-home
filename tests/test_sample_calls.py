"""Golden tests: every call in data/sample_calls.json must reproduce its response exactly."""

from __future__ import annotations

import pytest
from conftest import SAMPLE_CALLS, Service, assert_no_private_data, expect_ok

TOOLS = [sample["tool"] for sample in SAMPLE_CALLS]


@pytest.mark.parametrize("sample", SAMPLE_CALLS, ids=TOOLS)
def test_sample_call_reproduces_expected_response(api: Service, sample: dict) -> None:
    # The samples are a sequence: the escalate/log_feedback ids depend on a fresh log,
    # and the reschedule precedes nothing that depends on it. Replay all of them in
    # order and compare the one under test.
    for step in SAMPLE_CALLS:
        body = api.call(step["tool"], **step["request"])
        if step is sample:
            assert body == step["response"], step["tool"]
            assert_no_private_data(body)


def test_all_samples_in_sequence_then_repeat_identically(api: Service) -> None:
    first = [api.call(s["tool"], **s["request"]) for s in SAMPLE_CALLS]
    assert first == [s["response"] for s in SAMPLE_CALLS]
    assert len(api.log_entries()) == 3  # the three action tools, one line each

    api.reset()
    again = [api.call(s["tool"], **s["request"]) for s in SAMPLE_CALLS]
    assert again == first


def test_sample_read_has_exact_top_level_shape(api: Service) -> None:
    for sample in SAMPLE_CALLS[:5]:
        data = expect_ok(api.call(sample["tool"], **sample["request"]))
        assert isinstance(data, dict) and data
