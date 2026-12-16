"""КП3: FastAPI, LangGraph, локальные тесты и SQLite. Ответы модели заданы заранее."""
import dataclasses
from collections import deque
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from core.adapters import with_real_checker, with_real_memory
from core.orchestrator import FALLBACK_MESSAGE
from core.stubs import stub_agents
from schemas.messages import StudentProfile, Task
from tests.test_checker_agent import FakeLLM, RIGHT, WRONG, analysis, tool_call


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setenv("GIGACHAT_CREDENTIALS", "")
    monkeypatch.setenv("USE_REAL_CHECKER", "0")
    monkeypatch.setenv("USE_LLM_SELECTOR", "0")
    monkeypatch.setenv("CHECKER_RUNNER", "local")
    from api import routes
    from api.main import app

    checker = FakeLLM([tool_call(), analysis(), tool_call()])
    agents = with_real_checker(with_real_memory(stub_agents()), checker)
    monkeypatch.setattr(routes, "_agents", dataclasses.replace(agents, next_task=routes._bank_next_task))
    monkeypatch.setattr(routes, "_real_checker", True)
    monkeypatch.setattr(routes, "_real_tutor", False)
    monkeypatch.setattr(routes, "_sessions", {})
    monkeypatch.setattr(routes, "_student_locks", {})
    monkeypatch.setattr(routes, "_runs", deque(maxlen=1000))
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 12345)) as client:
        yield client, routes


def test_recommend_check_hint_correct_and_move_on(api, monkeypatch):
    client, routes = api
    # Две настоящие задачи с фиксированными ID независимо от порядка расширения банка.
    tasks = [routes.bank.get_task(tid) for tid in ("sample/sum_even", "sample/reverse_words")]
    monkeypatch.setattr(routes.bank, "all_tasks", lambda: tasks)
    info = client.get("/info").json()
    assert (info["checker"], info["memory"], info["selector"]) == ("real", "sqlite", "rules")
    first = client.post("/recommend/kp3").json()
    assert first["task_id"] == "sample/sum_even" and first["source"] == "rules"
    assert client.get("/session/kp3").json()["task"] is None
    client.post("/session/kp3/task", json={"task_id": first["task_id"]}).raise_for_status()

    def chat(code=None):
        response = client.post("/chat", json={"student_id": "kp3", "task_id": first["task_id"],
                                              "message": "Проверь" if code else "Подскажи", "code": code})
        result = response.raise_for_status().json()
        assert result["status"] == "ok" and not result["errors"]
        return result, [step["node"] for step in result["timings"]]

    bad, nodes = chat(WRONG)
    assert nodes == ["load_profile", "pick_task", "check", "review", "tutor", "update_memory", "finish"]
    assert bad["verdict"]["tests_passed"] == 2 and bad["analysis"]["category"] == "logic"
    assert client.get("/profile/kp3").json()["weak_topics"] == [first["topic"]]
    hint, nodes = chat()
    assert hint["hint_level"] == 2 and hint["verdict"] is None
    assert nodes == ["load_profile", "pick_task", "tutor", "update_memory", "finish"]
    good, nodes = chat(RIGHT)
    assert good["verdict"]["passed"] and "review" not in nodes
    assert client.get("/session/kp3").json()["hint_level"] == 1
    # Убираем кэш сессии, чтобы повторный подбор опирался именно на SQLite.
    client.post("/reset/kp3").raise_for_status()
    profile = client.get("/profile/kp3").json()
    assert profile["solved_task_ids"] == [first["task_id"]] and not profile["weak_topics"]
    assert client.post("/recommend/kp3").json()["task_id"] == "sample/reverse_words"
    metrics = client.get("/metrics").json()
    assert metrics["sessions"] == 3 and metrics["error_rate"] == 0
    assert 0 <= metrics["p50"] <= metrics["p95"]


def test_graph_and_recommend_skip_exhausted_topic(api, monkeypatch):
    client, routes = api
    tasks = [Task(task_id=tid, statement=tid, topic=topic, level="beginner")
             for tid, topic in [("a", "числа"), ("b", "строки"), ("c", "строки"), ("d", "списки")]]
    monkeypatch.setattr(routes.bank, "all_tasks", lambda: tasks)
    profile = StudentProfile(student_id="kp3", weak_topics=["строки", "списки"], solved_task_ids=["b"])
    monkeypatch.setattr(routes, "_agents", dataclasses.replace(routes._agents, memory_get=lambda *_: profile))
    routes._sessions["kp3"] = {**routes._new_session(), "solved": ["c"]}
    recommendation = client.post("/recommend/kp3").json()
    turn = client.post("/chat", json={"student_id": "kp3", "message": "Подбери задачу"}).json()
    assert recommendation["task_id"] == turn["task"]["task_id"] == "d"


@pytest.mark.parametrize("reply,source,expected", [
    ('{"task_id":"b"}', "llm", "b"),
    ('{"task_id":"unknown"}', "fallback", "a"),
    ("broken", "fallback", "a"),
    (TimeoutError(), "fallback", "a"),
    (None, "rules", "a"),
])
def test_source_reports_actual_selection(api, monkeypatch, reply, source, expected):
    client, routes = api
    tasks = [Task(task_id=tid, statement=tid, topic="строки") for tid in ("a", "b")]
    monkeypatch.setattr(routes.bank, "all_tasks", lambda: tasks if reply is not None else tasks[:1])
    monkeypatch.setenv("USE_LLM_SELECTOR", "1")
    model = Mock()
    if isinstance(reply, Exception):
        model.invoke.side_effect = reply
    elif reply is not None:
        model.invoke.return_value = AIMessage(content=reply)
    monkeypatch.setattr(routes, "get_llm", lambda: model, raising=False)
    result = client.post("/recommend/kp3").json()
    assert result["source"] == source and result["task_id"] == expected
    assert result["reason"] and result["typical_errors"] == []
    assert model.invoke.call_count == int(reply is not None)


def test_tutor_crash_preserves_result_and_counts_error(api, monkeypatch):
    client, routes = api
    offline = Mock(side_effect=RuntimeError("tutor offline"))
    monkeypatch.setattr(routes, "_agents", dataclasses.replace(routes._agents, tutor=offline))
    tid = "sample/sum_even"
    client.post("/session/kp3/task", json={"task_id": tid}).raise_for_status()
    turn = client.post("/chat", json={"student_id": "kp3", "task_id": tid,
                                      "message": "Проверь", "code": RIGHT}).json()
    assert turn["status"] == "error" and turn["reply"] == FALLBACK_MESSAGE
    assert turn["verdict"]["passed"] and turn["errors"][0].startswith("tutor:")
    assert client.get("/profile/kp3").json()["solved_task_ids"] == [tid]
    assert client.get("/metrics").json()["error_rate"] == 1
