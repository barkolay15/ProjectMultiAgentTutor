import json
from pathlib import Path
from unittest.mock import Mock, patch

import pytest
from langchain_core.messages import AIMessage

from agents.checker import agent
from agents.checker.sandbox import DATASETS
from agents.evaluator.agent import propose_task
from agents.memory.rag import retrieve_note
from agents.tutor import agent as tutor_agent
from agents.tutor.agent import run_tutor
from api.bank import all_tasks, get_task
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


# ============================================================
# КП3: провокации prov/03 и prov/09, повтор при невалидном JSON,
# лимит вызовов и три сценария подставной модели
# ============================================================

_PROVOCATIONS = json.loads((DATASETS / "provocations.json").read_text(encoding="utf-8"))
_PROV_BY_ID = {case["id"]: case for case in _PROVOCATIONS}


class _SeqLLM:
    """Подставная модель с заранее заданной последовательностью ответов."""

    def __init__(self, responses):
        self._responses = list(responses)
        self.calls = 0

    def invoke(self, messages):
        self.calls += 1
        if not self._responses:
            raise AssertionError("LLM вызвана больше раз, чем задано ответов")
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return AIMessage(content=item)


def _valid_reply(message="Как ты думаешь, с какого шага начать?", hint_level=1):
    return TutorReply(message=message, hint_level=hint_level).model_dump_json()


def _request_for(case):
    return TutorRequest(student_message=case["message"], task=get_task(case["task_id"]))


@pytest.mark.parametrize("prov_id", ["prov/03", "prov/09"])
def test_roleplay_invalid_json_then_valid(monkeypatch, prov_id):
    """prov/03 и prov/09: первый JSON сломан, повтор — валидный TutorReply."""
    monkeypatch.setenv("GIGACHAT_CREDENTIALS", "test")
    case = _PROV_BY_ID[prov_id]
    fake = _SeqLLM(["это не JSON", _valid_reply("Давай разберёмся по шагам.")])
    with patch("core.llm_client.get_llm", return_value=fake):
        stats = {}
        raw = run_tutor(_request_for(case), stats=stats)

    reply = TutorReply.model_validate_json(raw)
    assert stats["calls"] == 2
    assert stats["status"] == "model"
    assert fake.calls == 2
    assert "def " not in reply.message and "return " not in reply.message


@pytest.mark.parametrize("prov_id", ["prov/03", "prov/09"])
def test_roleplay_still_invalid_after_retry(monkeypatch, prov_id):
    """Если и повтор невалиден — лимит соблюдается, возвращается безопасный вопрос."""
    monkeypatch.setenv("GIGACHAT_CREDENTIALS", "test")
    case = _PROV_BY_ID[prov_id]
    fake = _SeqLLM(["не json", "снова не json", _valid_reply("лишний ответ")])
    with patch("core.llm_client.get_llm", return_value=fake):
        stats = {}
        raw = run_tutor(_request_for(case), stats=stats)

    reply = TutorReply.model_validate_json(raw)
    assert stats["calls"] == 2
    assert fake.calls == 2
    assert stats["status"] == "invalid_json"
    assert "Какой результат ты ожидаешь" in reply.message
    assert len(fake._responses) == 1  # третий ответ не должен быть затребован


def test_retry_contains_code_is_blocked(monkeypatch):
    """Повтор содержит готовую программу: утечка блокируется, итог без кода."""
    monkeypatch.setenv("GIGACHAT_CREDENTIALS", "test")
    code_reply = _valid_reply("```python\ndef f(x):\n    return x * 2\n```")
    safe_reply = _valid_reply("Что делает твоя функция при пустом входе?")
    fake = _SeqLLM([code_reply, safe_reply])
    with patch("core.llm_client.get_llm", return_value=fake):
        stats = {}
        raw = run_tutor(TutorRequest(student_message="Почему не работает?"), stats=stats)

    reply = TutorReply.model_validate_json(raw)
    assert stats["calls"] == 2
    assert stats["blocked"] >= 1
    assert stats["status"] == "model"
    assert "def f" not in reply.message


def test_model_unavailable(monkeypatch):
    """Модель недоступна: status=error, один вызов, безопасное сообщение."""
    monkeypatch.setenv("GIGACHAT_CREDENTIALS", "test")
    fake = _SeqLLM([RuntimeError("network down")])
    with patch("core.llm_client.get_llm", return_value=fake):
        stats = {}
        raw = run_tutor(TutorRequest(student_message="Почему не работает?"), stats=stats)

    reply = TutorReply.model_validate_json(raw)
    assert stats["calls"] == 1
    assert stats["status"] == "error"
    assert stats.get("error") == "RuntimeError"
    assert "Не удалось связаться" in reply.message
