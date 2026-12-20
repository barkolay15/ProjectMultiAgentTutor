"""Приёмочные тесты на публичном банке, без ключей и сетевых вызовов."""
import pytest

from api.bank import all_tasks
from benchmarks.eval_evaluator import Probe, evaluate, profiles

CASES = profiles()
TASKS = all_tasks()


def test_profile_bank():
    assert len({c["id"] for c in CASES}) == len(CASES) >= 10
    ids = {t.task_id for t in TASKS}
    for case in CASES:
        assert case["allowed"] and set(case["allowed"]) <= ids
        for field in ("memory", "session"):
            if case.get(field) != "all":
                assert set(case.get(field, [])) <= ids


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["id"])
def test_profile(case):
    model = Probe()
    rules = evaluate(case, TASKS)
    result = evaluate(case, TASKS, model)
    for row in (rules, result):
        assert row["hit"], row
        assert not row["repeated"] or case["id"] == "exhausted"
        assert row["fresh_available"] == (case["id"] != "exhausted")
    assert rules["source"] == "rules"
    single = case["id"] == "unknown" or len(case["allowed"]) == 1
    assert model.calls == (0 if single else 1)
    assert result["source"] == ("rules" if single else "llm")
    assert (result["task"] == rules["task"]) == single


@pytest.mark.parametrize("reply", ['{"task_id":"outside"}', "bad json", '{"task_id":"mbpp/99"}'])
def test_invalid_choice_returns_rule_task(reply):
    case = next(c for c in CASES if c["id"] == "strings")
    model = Probe(reply=reply)
    result = evaluate(case, TASKS, model)
    assert model.calls == 1
    assert result["source"] == "fallback"
    assert result["task"] == evaluate(case, TASKS)["task"] == "mbpp/666"
