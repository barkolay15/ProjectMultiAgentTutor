"""Выбор нерешённой задачи по профилю, без LLM и без доступа к сессиям API."""
from collections.abc import Iterable

from schemas.messages import StudentProfile, Task, TaskRequest

DEFAULT_TOPIC = "основы"
LEVELS = {"beginner": 0, "intermediate": 1, "advanced": 2}


def profile_request(student_id: str, profile: StudentProfile) -> TaskRequest:
    """Один порядок тем для /recommend и автоматического подбора в графе."""
    first, *rest = [*profile.weak_topics, DEFAULT_TOPIC]
    return TaskRequest(student_id=student_id, topic=first, alternative_topics=rest,
                       level=profile.level, solved_task_ids=profile.solved_task_ids)


def select_task(tasks: list[Task], request: TaskRequest, solved: Iterable[str] = ()) -> Task:
    if not tasks:
        raise ValueError("Банк задач пуст")
    done = set(request.solved_task_ids) | set(solved)
    candidates = [task for task in tasks if task.task_id not in done] or tasks
    target = LEVELS[request.level]
    topics = [request.topic, *request.alternative_topics]
    available = {task.topic for task in candidates}
    preferred = next((topic for topic in topics if topic in available), None)

    def rank(task: Task):
        level = LEVELS.get(task.level)
        return (task.topic != preferred,
                abs(level - target) if level is not None else len(LEVELS),
                level > target if level is not None else False)

    # При одинаковой пригодности сохраняется порядок банка. Если всё решено — повторение.
    return min(candidates, key=rank)
