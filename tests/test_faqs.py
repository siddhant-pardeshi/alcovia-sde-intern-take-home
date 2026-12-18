"""search_faqs: audience before ranking, freshest version only, direct match first."""

from __future__ import annotations

import json

import pytest
from conftest import (
    DATA_DIR,
    SAMPLE_CALLS,
    Service,
    assert_no_private_data,
    expect_error,
    expect_ok,
)

FAQS = json.loads((DATA_DIR / "faqs.json").read_text(encoding="utf-8"))
PUBLIC_CURRENT = [
    faq for faq in FAQS if faq["audience"] == "all" and faq["faq_id"] not in {"F002", "F003"}
]
SUPERSEDED = {"F002", "F003"}
INTERNAL = {"F020", "F021"}
PUBLIC_ROLES = [("ST001", "teen"), ("P001", "parent")]
RESULT_KEYS = {"faq_id", "question", "answer", "updated_at"}


def search(api: Service, caller: str, role: str, query: str) -> list[dict]:
    return expect_ok(api.call("search_faqs", caller, role, {"query": query}))["results"]


def found(results: list[dict]) -> set[str]:
    return {result["faq_id"] for result in results}


# ------------------------------------------------------------------ the sample


def test_sample_query_reproduces_the_expected_response(api: Service) -> None:
    body = api.call("search_faqs", "ST004", "teen", {"query": "how long is a mentor session"})
    assert body == SAMPLE_CALLS[4]["response"]
    assert_no_private_data(body)


@pytest.mark.parametrize(("caller", "role"), PUBLIC_ROLES)
def test_sample_query_first_result_is_the_direct_match_for_any_public_caller(
    api: Service, caller: str, role: str
) -> None:
    results = search(api, caller, role, "How long is a mentor session?")
    assert results[0]["faq_id"] == "F004"


# ------------------------------------------------------------------ audience


@pytest.mark.parametrize(("caller", "role"), PUBLIC_ROLES)
@pytest.mark.parametrize(
    "query",
    [
        "What retention discount can a coach offer?",
        "retention discount",
        "What is the escalation SLA?",
        "escalation SLA",
        "discount",
        "coach",
        "How long is a mentor session",
        "session",
        "fees",
        "renewal",
        "acknowledged within 4 working hours",
    ],
)
def test_internal_faqs_never_reach_teens_or_parents(
    api: Service, caller: str, role: str, query: str
) -> None:
    body = api.call("search_faqs", caller, role, {"query": query})
    assert found(expect_ok(body)["results"]).isdisjoint(INTERNAL)
    assert_no_private_data(body)  # not their titles, answers or wording either


@pytest.mark.parametrize(
    "query", ["What retention discount can a coach offer?", "What is the escalation SLA?"]
)
def test_coach_receives_internal_faqs_first(api: Service, query: str) -> None:
    results = search(api, "C01", "coach", query)
    assert results[0]["faq_id"] in INTERNAL
    assert set(results[0]) == RESULT_KEYS


def test_every_public_faq_is_reachable_by_its_own_question(api: Service) -> None:
    for faq in PUBLIC_CURRENT:
        results = search(api, "ST001", "teen", faq["question"].rstrip("?").lower())
        assert results[0]["faq_id"] == faq["faq_id"], faq["question"]
        assert results[0] == {
            key: faq[key] for key in ("faq_id", "question", "answer", "updated_at")
        }


# ------------------------------------------------------------------ stale versus current


@pytest.mark.parametrize(
    "query",
    [
        "How do I reschedule a session?",
        "reschedule",
        "rescheduling a session",
        "how much notice to reschedule",
        "how many reschedules per month",
    ],
)
@pytest.mark.parametrize(("caller", "role"), [*PUBLIC_ROLES, ("C01", "coach")])
def test_only_the_latest_reschedule_policy_is_ever_shown(
    api: Service, caller: str, role: str, query: str
) -> None:
    results = search(api, caller, role, query)
    assert results and results[0]["faq_id"] == "F017"
    assert found(results).isdisjoint(SUPERSEDED)
    assert "12 hours" in results[0]["answer"] and "3 sessions" in results[0]["answer"]


@pytest.mark.parametrize(
    "query", ["What is the refund policy?", "refund", "refunds", "can I get a refund"]
)
@pytest.mark.parametrize(("caller", "role"), [*PUBLIC_ROLES, ("C01", "coach")])
def test_only_the_latest_refund_policy_is_ever_shown(
    api: Service, caller: str, role: str, query: str
) -> None:
    results = search(api, caller, role, query)
    assert results and results[0]["faq_id"] == "F018"
    assert found(results).isdisjoint(SUPERSEDED)
    assert "pro-rata" in results[0]["answer"]


def test_no_query_ever_returns_a_superseded_faq(api: Service) -> None:
    # Including the superseded entries' own answer text, which differs from the current one.
    for query in ("24 hours notice 2 sessions", "full refund within 30 days of joining", "policy"):
        for caller, role in [*PUBLIC_ROLES, ("C01", "coach")]:
            assert found(search(api, caller, role, query)).isdisjoint(SUPERSEDED)


# ------------------------------------------------------------------ relevance and no-result


def test_results_are_deterministic_and_capped(api: Service) -> None:
    first = search(api, "ST001", "teen", "mentor session")
    assert 1 <= len(first) <= 5
    assert first == search(api, "ST001", "teen", "mentor session")
    assert first == search(api, "ST001", "teen", "  MENTOR   session  ")


@pytest.mark.parametrize(
    "query",
    ["quantum computing for cats", "pizza toppings", "how do I fly a plane", "what is it", "zzzz"],
)
def test_query_with_no_relevant_faq_returns_an_empty_list(api: Service, query: str) -> None:
    assert search(api, "ST001", "teen", query) == []


def test_weak_partial_matches_are_not_offered_as_answers(api: Service) -> None:
    """'change mentor' should not drag in FAQs that merely mention sessions or coaches."""
    assert found(search(api, "ST001", "teen", "change my mentor")) == {"F010"}
    assert found(search(api, "ST001", "teen", "sibling discount")) == {"F015"}
    assert found(search(api, "ST001", "teen", "progress report")) == {"F007"}


def test_answer_text_is_searchable(api: Service) -> None:
    assert search(api, "ST001", "teen", "UPI")[0]["faq_id"] == "F014"
    assert search(api, "ST001", "teen", "winter break")[0]["faq_id"] == "F016"
    assert search(api, "ST001", "teen", "pause the programme")[0]["faq_id"] == "F011"


# ------------------------------------------------------------------ validation


@pytest.mark.parametrize(
    "args",
    [
        {},
        {"query": ""},
        {"query": "   "},
        {"query": "a"},
        {"query": 1},
        {"query": ["refund"]},
        {"query": "x" * 201},
    ],
)
def test_meaningless_query_is_invalid_request(api: Service, args: dict) -> None:
    expect_error(api.call("search_faqs", "ST001", "teen", args), "invalid_request")


def test_unauthenticated_caller_cannot_search(api: Service) -> None:
    expect_error(
        api.call("search_faqs", "ST001", "coach", {"query": "retention discount"}), "forbidden"
    )
