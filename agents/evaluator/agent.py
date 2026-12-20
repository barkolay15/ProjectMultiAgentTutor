"""Выбор задания из публичного банка с проверкой ответа модели."""
import json
import logging
from typing import NamedTuple

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel

from agents.memory.agent import get_profile
from core.task_selection import select_task
from schemas.messages import SelectionSource, Task, TaskRequest


# Учебные навыки по условиям задач, без чтения эталонов или скрытых тестов.
PRACTICE = {
    "IndexError": {
        "mbpp/322": "находить индексы минимальных элементов списка",
        "mbpp/534": "определять границы подстроки и проверять позиции символов",
    },
    "TypeError": {
        "mbpp/310": "преобразовывать строку в кортеж символов",
        "mbpp/792": "различать списки и другие типы элементов при подсчёте",
    },
    "KeyError": {
        "mbpp/653": "группировать значения по ключам и обрабатывать новые ключи",
        "mbpp/862": "учитывать первое появление слова при подсчёте частот",
    },
    "ZeroDivisionError": {
        "mbpp/886": "проверять делитель перед вычислением среднего",
    },
}


def _prioritize(candidates: list[Task], student_id: str,
                typical_errors: list[str] | None) -> tuple[list[Task], str | None]:
    """Первая по частоте ошибка, для которой есть подходящая практика."""
    if len(candidates) < 2:
        return candidates, None
    if typical_errors is None:
        # TaskRequest не включает ошибки. Явный список (даже пустой) отключает чтение.
        try:
            typical_errors = get_profile(student_id).typical_errors
        except Exception as exc:
            logging.getLogger(__name__).warning("Память недоступна: %s", type(exc).__name__)
            return candidates, None
    for error in typical_errors:
        if error in PRACTICE:
            matches = [t for t in candidates if t.task_id in PRACTICE[error]]
            if matches:
                return matches, error if len(matches) < len(candidates) else None
    return candidates, None


class Choice(BaseModel):
    task_id: str


class Selection(NamedTuple):
    task: Task
    source: SelectionSource


class ExplainedSelection(NamedTuple):
    task: Task
    source: SelectionSource
    reason: str


def propose_task(tasks: list[Task], request: TaskRequest, solved=(), llm=None,
                 *, typical_errors: list[str] | None = None) -> Task:
    return select_with_source(tasks, request, solved, llm, typical_errors=typical_errors).task


def select_with_source(tasks: list[Task], request: TaskRequest, solved=(), llm=None,
                       *, typical_errors: list[str] | None = None) -> Selection:
    result = select_with_explanation(tasks, request, solved, llm, typical_errors=typical_errors)
    return Selection(result.task, result.source)


def select_with_explanation(tasks: list[Task], request: TaskRequest, solved=(), llm=None,
                            *, typical_errors: list[str] | None = None) -> ExplainedSelection:
    """Объяснить фактический отбор без повторного чтения профиля или вызова модели."""
    done = set(solved) | set(request.solved_task_ids)
    best = select_task(tasks, request, done)
    pool = [t for t in tasks if t.task_id not in done] or tasks
    peers = [t for t in pool if t.topic == best.topic and t.level == best.level]
    selected, error = _prioritize(peers, request.student_id, typical_errors)
    task, source = _choose(selected[:6], request, llm)
    if error:
        reason = (f"Среди заданий по теме «{task.topic}» приоритет получила эта задача, "
                  f"потому что в вашем профиле отмечена ошибка {error}. "
                  f"Здесь вы потренируетесь {PRACTICE[error][task.task_id]}.")
    elif len(peers) == 1:
        reason = f"По теме «{task.topic}» на выбранном уровне доступна только эта задача."
    elif source == "llm":
        reason = f"Модель выбрала эту задачу из нескольких вариантов по теме «{task.topic}»."
    else:
        reason = f"Это первая из равноценных задач по теме «{task.topic}» в порядке банка."
    if source == "fallback":
        reason += " Ответ модели не удалось использовать, поэтому сработали правила."
    return ExplainedSelection(task, source, reason)


def _choose(candidates: list[Task], request: TaskRequest, llm) -> Selection:
    best = candidates[0]
    if llm is None or len(candidates) < 2:
        return Selection(best, "rules")
    messages = [
        SystemMessage(content='Выбери одно задание для закрепления темы. Учитывай уровень ученика. '
                              'Предпочти самое понятное условие с однозначным примером. '
                              'Верни только JSON вида {"task_id":"идентификатор из списка"}.'),
        HumanMessage(content=json.dumps({
            "topic": best.topic, "level": request.level,
            "tasks": [t.model_dump() for t in candidates],
        }, ensure_ascii=False)),
    ]
    try:
        choice = Choice.model_validate_json(llm.invoke(messages).content)
        return Selection(next(t for t in candidates if t.task_id == choice.task_id), "llm")
    except Exception as exc:
        logging.getLogger(__name__).warning("Выбор по правилам: %s", type(exc).__name__)
        return Selection(best, "fallback")
