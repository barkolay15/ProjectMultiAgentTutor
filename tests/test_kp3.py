from unittest.mock import Mock, patch

import pytest
from langchain_core.messages import AIMessage

from agents.checker import agent
from agents.evaluator.agent import propose_task
from agents.memory.rag import retrieve_note
from agents.tutor.agent import run_tutor
from api.bank import all_tasks
from schemas.messages import TaskRequest, TutorReply, TutorRequest
from tests.test_checker_agent import FakeLLM, REQ, WRONG, analysis, tool_call


@pytest.mark.parametrize("response,expected", [
    ('{"task_id":"mbpp/534"}', 'mbpp/534'),
    ('{"task_id":"mbpp/666"}', 'mbpp/678'),
    ('{"task_id":"mbpp/99"}', 'mbpp/678'),
    ('oops', 'mbpp/678'),
    (TimeoutError(), 'mbpp/678'),
])
def test_selector(response, expected):
    req = TaskRequest(student_id="s", topic="строки", solved_task_ids=["mbpp/666"])
    llm = Mock()
    if isinstance(response, Exception):
        llm.invoke.side_effect = response
    else:
        llm.invoke.return_value = AIMessage(content=response)
    assert propose_task(all_tasks(), req, llm=llm).task_id == expected
    llm.invoke.assert_called_once()


def test_repeated_tool():
    with patch.object(agent, "check", wraps=agent.check) as check:
        agent.analyze(REQ(WRONG), FakeLLM([tool_call(), tool_call(), analysis()]))
        check.assert_called_once()


def test_block_retry(monkeypatch):
    monkeypatch.setenv("GIGACHAT_CREDENTIALS", "test")
    with patch("core.llm_client.get_llm") as get:
        raw = TutorReply(message="Смотри\nreturn 42", hint_level=1).model_dump_json()
        get.return_value.invoke.return_value = AIMessage(content=raw)
        stats = {}
        reply = run_tutor(TutorRequest(student_message="Как начать?"), stats=stats)
        assert "42" not in reply and stats["blocked"] == 2


def test_retrieval(monkeypatch):
    assert retrieve_note("Как устроен компьютер?") is None
    monkeypatch.setenv("GIGACHAT_CREDENTIALS", "test")
    with patch("core.llm_client.get_llm") as get:
        raw = TutorReply(message="Какой последний индекс?", hint_level=1).model_dump_json()
        get.return_value.invoke.return_value = AIMessage(content=raw)
        reply = run_tutor(TutorRequest(student_message="Как работает range?"))
        assert "Шпаргалка · Циклы" in reply
        assert "правая граница" in get.return_value.invoke.call_args.args[0][0].content
