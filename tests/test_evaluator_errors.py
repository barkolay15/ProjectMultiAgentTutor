"""Приоритет типичных ошибок в пределах выбранной темы и уровня."""
import pytest

from agents.evaluator import agent
from agents.memory.agent import update_student_state
from api.bank import all_tasks
from benchmarks.eval_evaluator import Probe
from schemas.messages import MemoryEvent, TaskRequest


@pytest.mark.parametrize("errors,expected", [
    ([], "mbpp/666"),
    (["SyntaxError"], "mbpp/666"),
    (["KeyError", "IndexError", "TypeError"], "mbpp/534"),
    (["TypeError", "IndexError"], "mbpp/310"),
])
def test_first_applicable_error(errors, expected):
    request = TaskRequest(student_id="s", topic="строки")
    assert agent.propose_task(all_tasks(), request, typical_errors=errors).task_id == expected


def test_solved_and_level_take_priority():
    request = TaskRequest(student_id="s", topic="строки", solved_task_ids=["mbpp/534"])
    errors = ["IndexError", "TypeError"]
    task = agent.propose_task(all_tasks(), request, solved=["mbpp/310"], typical_errors=errors)
    assert task.task_id == "mbpp/666"
    request.level = "intermediate"
    assert agent.propose_task(all_tasks(), request, typical_errors=errors).task_id == "mbpp/352"


def test_memory_failure_keeps_original_choice(monkeypatch):
    def unavailable(student_id):
        raise OSError("offline")

    monkeypatch.setattr(agent, "get_profile", unavailable)
    request = TaskRequest(student_id="s", topic="строки")
    assert agent.propose_task(all_tasks(), request).task_id == "mbpp/666"


def test_memory_and_model():
    for error in ["TypeError", "IndexError", "IndexError"]:
        update_student_state(MemoryEvent(student_id="s", topic="строки", result="fail",
                                         error_type=error))
    model = Probe()
    result = agent.select_with_source(all_tasks(), TaskRequest(student_id="s", topic="строки"),
                                      llm=model)
    assert result.task.task_id == "mbpp/534"
    assert model.calls == 0 and result.source == "rules"


@pytest.mark.parametrize("topic,level,error,skill", [
    ("строки", "beginner", "IndexError", "границы подстроки"),
    ("строки", "beginner", "TypeError", "кортеж"),
    ("словари", "intermediate", "KeyError", "ключам"),
    ("списки", "beginner", "ZeroDivisionError", "делитель"),
])
def test_explain_practice(topic, level, error, skill):
    req = TaskRequest(student_id="s", topic=topic, level=level)
    result = agent.select_with_explanation(all_tasks(), req, typical_errors=["SyntaxError", error])
    assert error in result.reason and skill in result.reason
    assert "SyntaxError" not in result.reason
    assert result[:2] == agent.select_with_source(all_tasks(), req, typical_errors=[error])


def test_single_candidate_does_not_imply_error_priority():
    req = TaskRequest(student_id="s", topic="строки")
    tasks = [t for t in all_tasks() if t.task_id == "mbpp/534"]
    result = agent.select_with_explanation(tasks, req, typical_errors=["IndexError"])
    assert "IndexError" not in result.reason and "только" in result.reason


@pytest.mark.parametrize("reply,source,fragment", [
    (None, "llm", "Модель выбрала"),
    ("bad json", "fallback", "сработали правила"),
])
def test_explain_model_choice_once(reply, source, fragment):
    model = Probe(reply=reply)
    req = TaskRequest(student_id="s", topic="строки")
    result = agent.select_with_explanation(all_tasks(), req, llm=model, typical_errors=["KeyError"])
    assert model.calls == 1 and result.source == source
    assert fragment in result.reason and "KeyError" not in result.reason
