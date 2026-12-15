"""Выбор задания из публичного банка с проверкой ответа модели."""
import json
import logging
from typing import NamedTuple

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel

from core.task_selection import select_task
from schemas.messages import SelectionSource, Task, TaskRequest


class Choice(BaseModel):
    task_id: str


class Selection(NamedTuple):
    task: Task
    source: SelectionSource


def propose_task(tasks: list[Task], request: TaskRequest, solved=(), llm=None) -> Task:
    return select_with_source(tasks, request, solved, llm).task


def select_with_source(tasks: list[Task], request: TaskRequest, solved=(), llm=None) -> Selection:
    done = set(solved) | set(request.solved_task_ids)
    best = select_task(tasks, request, done)
    if llm is None:
        return Selection(best, "rules")
    # Даём модели выбор только среди подходящих по профилю задач.
    pool = [t for t in tasks if t.task_id not in done] or tasks
    candidates = [t for t in pool if t.topic == best.topic and t.level == best.level][:6]
    if len(candidates) < 2:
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
