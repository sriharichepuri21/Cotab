"""The report card's own plumbing works (the real run needs a Gemini key)."""

import pytest

from evals import run_tabby_evals as evals
from evals import tabby_state
from tests import fake_gemini


def test_the_report_card_seeds_runs_and_grades(monkeypatch):
    monkeypatch.setattr(evals.chat_service, "_check_rate_limit", lambda _u: None)
    stream = fake_gemini.Stream(
        [fake_gemini.call("find_purchases", store="costco")],
        [fake_gemini.call("remove_budget", budget="coffee")],
        [fake_gemini.text("Here's the plan.")],
    )
    monkeypatch.setattr(evals.chat_service.ai_client, "stream", stream)
    got = evals.run_case({"id": "x", "say": ["Remove my coffee budget"]})
    assert got["actions"] == ["remove_budget"]
    assert evals.grade({"plan": ["remove_budget"]}, got) == []
    assert evals.grade({"ask": True}, got) == [
        "should have asked first",
        "planned ['remove_budget'] instead of asking",
    ]


def test_every_request_has_a_checkable_expectation():
    import json

    cases = json.loads((evals.HERE / "tabby_requests.json").read_text())
    assert len(cases) >= 50
    assert len({c["id"] for c in cases}) == len(cases)
    known = {"plan", "plan_any", "plan_min", "plan_or_ask", "ask", "no_plan", "now"}
    known |= {"link", "item_ids", "args", "no_error", "or_now"}
    for case in cases:
        assert case["say"] and set(case["expect"]) <= known, case["id"]


# --- the final state -----------------------------------------------------------


def _cases():
    import json

    return {
        c["id"]: c for c in json.loads((evals.HERE / "tabby_requests.json").read_text())
    }


@pytest.mark.parametrize(
    "case_id", sorted(i for i, c in _cases().items() if "gold" in c)
)
def test_every_gold_plan_runs_on_the_seed(case_id):
    # A gold plan that can't run would grade every reply as wrong.
    for plan in _cases()[case_id]["gold"]:
        db, ada = evals.fresh()
        before = tabby_state.snapshot(db, ada.id)
        tabby_state.run_gold(db, ada.id, plan)
        changed = tabby_state.differences(tabby_state.snapshot(db, ada.id), before)
        assert changed or not plan, f"{case_id}: the gold plan changed nothing"
        db.close()


def _reply(monkeypatch, *calls):
    monkeypatch.setattr(evals.chat_service, "_check_rate_limit", lambda _u: None)
    stream = fake_gemini.Stream(*[[c] for c in calls], [fake_gemini.text("Done.")])
    monkeypatch.setattr(evals.chat_service.ai_client, "stream", stream)


def test_the_right_plan_leaves_the_gold_state(monkeypatch):
    case = _cases()["raise-budget"]
    _reply(
        monkeypatch, fake_gemini.call("change_budget", budget="groceries", amount=500)
    )
    got = evals.run_case(case)
    assert got["actions"] == ["change_budget"] and got["ran"] is True
    assert evals.grade_state(case, got) == []


def test_the_right_tool_with_the_wrong_amount_fails(monkeypatch):
    case = _cases()["raise-budget"]
    _reply(
        monkeypatch, fake_gemini.call("change_budget", budget="groceries", amount=600)
    )
    got = evals.run_case(case)
    assert evals.grade(case["expect"], got) == []  # the old check passes it
    assert evals.grade_state(case, got) == [
        "state budgets.category:groceries:monthly: 600.0 (want 500.0)"
    ]


def test_a_change_nobody_asked_for_fails(monkeypatch):
    case = _cases()["budget-question"]  # a question: nothing may change
    _reply(monkeypatch, fake_gemini.call("remove_budget", budget="coffee"))
    got = evals.run_case(case)
    assert evals.grade_state(case, got) == [
        "state budgets.item:coffee:monthly: null (want 50.0)"
    ]


def test_pass_hat_k():
    # Three requests, four tries each: passed 4, 2 and 0 times.
    assert tabby_state.pass_hat_k([4, 2, 0], 4, 1) == pytest.approx(0.5)
    assert tabby_state.pass_hat_k([4, 2, 0], 4, 2) == pytest.approx((1 + 1 / 6) / 3)
    assert tabby_state.pass_hat_k([4, 2, 0], 4, 5) is None
