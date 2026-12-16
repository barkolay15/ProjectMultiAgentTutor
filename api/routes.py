"""HTTP-ручки: интерфейс отправляет сюда сообщения, оркестратор отвечает."""
import dataclasses
import json
import logging
import os
import threading
from collections import deque
from pathlib import Path as FilePath

from dotenv import load_dotenv

load_dotenv(FilePath(__file__).resolve().parents[1] / ".env")

from fastapi import APIRouter, HTTPException, Path
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator

from api import bank
from agents.checker.prompts import PROMPT_VERSION as CHECKER_PROMPT_VERSION
from core.llm_client import MODEL_NAME
from core.metrics import summarize
from core.orchestrator import MAX_STEPS, Agents, call_validated, run_turn, stream_turn
from core.stubs import stub_agents
from agents.evaluator.agent import select_with_source
from core.task_selection import profile_request
from schemas.messages import Recommendation, StudentProfile

STUDENT_ID_PATTERN = r"^[\w.\-]+$"

log = logging.getLogger("tutor.api")
if not log.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(_handler)
    log.setLevel(logging.INFO)

router = APIRouter()

# По умолчанию заглушки. USE_REAL_CHECKER=1 подключает настоящего проверяющего (нужен ключ в .env).
_agents: Agents = stub_agents()
from core.adapters import with_real_memory  # память без ключа, подключается всегда
_agents = with_real_memory(_agents)
_real_tutor = bool(os.getenv("GIGACHAT_CREDENTIALS"))
if _real_tutor:
    from core.adapters import with_real_tutor
    _agents = with_real_tutor(_agents)
_real_checker = os.getenv("USE_REAL_CHECKER") == "1"
_api_runner = "docker" if _real_checker else None
if _real_checker:
    from core.adapters import with_real_checker
    from core.llm_client import get_llm
    if os.getenv("CHECKER_RUNNER", "docker") != "docker":
        raise RuntimeError("Для реального проверяющего в API требуется CHECKER_RUNNER=docker.")
    _agents = with_real_checker(_agents, get_llm(), runner=_api_runner)

_sessions: dict[str, dict] = {}              # student_id -> {"task", "hint_level", "history", "solved"}
_runs: deque[dict] = deque(maxlen=1000)      # последние ходы для /metrics
_state_lock = threading.Lock()               # защищает _sessions, _runs и _student_locks
_student_locks: dict[str, threading.Lock] = {}


def _new_session() -> dict:
    return {"task": None, "hint_level": 1, "history": [], "solved": []}


def _session_solved(student_id):
    with _state_lock:
        return set(_sessions.get(student_id, {}).get("solved", []))


def _select_bank_task(req, tasks, solved):
    llm = get_llm() if _real_checker and os.getenv("USE_LLM_SELECTOR") == "1" else None
    return select_with_source(tasks, req, solved, llm)


def _bank_next_task(req, err):
    """Следующая нерешённая задача из банка."""
    return _select_bank_task(req, bank.all_tasks(), _session_solved(req.student_id)).task


if _real_checker and bank.all_tasks():
    _agents = dataclasses.replace(_agents, next_task=_bank_next_task)


def set_agents(agents: Agents) -> None:
    global _agents
    _agents = agents


def _student_lock(student_id: str) -> threading.Lock:
    """Ходы одного студента выполняются по очереди, ходы разных студентов параллельно."""
    with _state_lock:
        return _student_locks.setdefault(student_id, threading.Lock())


class ChatRequest(BaseModel):
    student_id: str = Field(min_length=1, max_length=64, pattern=STUDENT_ID_PATTERN)
    message: str = Field(min_length=1, max_length=2000)
    code: str | None = Field(default=None, max_length=10000)
    task_id: str | None = Field(default=None, min_length=1, max_length=100)

    @field_validator("message")
    @classmethod
    def _message_not_blank(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("пустое сообщение")
        return v

    @field_validator("code")
    @classmethod
    def _blank_code_is_none(cls, v: str | None) -> str | None:
        return v if v and v.strip() else None


def _dump(obj):
    return obj.model_dump() if obj is not None else None


def _demo_enabled() -> bool:
    return os.getenv("TUTOR_DEMO") == "1"


@router.get("/health")
def health():
    return {"status": "ok"}


@router.get("/info")
def info():
    """Режим работы: интерфейс показывает, какие агенты настоящие, а какие заглушки."""
    return {
        "checker": "real" if _real_checker else "stub",
        "tutor": "llm" if _real_tutor else "stub",
        "memory": _agents.memory_backend,
        "max_steps": MAX_STEPS,
        "bank": len(bank.all_tasks()),
        "checker_runner": _api_runner,
        "selector": ("llm" if os.getenv("USE_LLM_SELECTOR") == "1" else "rules") if _real_checker else "stub",
        "demo": _demo_enabled(),
        "model": MODEL_NAME if _real_checker or _real_tutor else None,
        "checker_prompt_version": CHECKER_PROMPT_VERSION,
    }


def _commit_turn(req: ChatRequest, sess: dict, out: dict) -> dict:
    """Сохраняет итог хода в сессии студента и собирает ответ API."""
    with _state_lock:
        sess.update(
            task=out.get("next_task"),
            hint_level=out.get("next_hint_level", 1),
            history=out["history"][-50:],
        )
        profile = out.get("profile")
        if profile is not None:
            sess["solved"] = list(dict.fromkeys([*sess["solved"], *profile.solved_task_ids]))
        verdict, solved_task = out.get("verdict"), out.get("task")
        if verdict is not None and verdict.passed and solved_task is not None:
            if solved_task.task_id not in sess["solved"]:
                sess["solved"].append(solved_task.task_id)
        solved = list(sess["solved"])
        _runs.append({"seconds": out["total_seconds"], "status": out["status"]})
    log.info("turn: student=%s status=%s seconds=%s retries=%s errors=%d",
             req.student_id, out["status"], out["total_seconds"], out.get("retries", 0),
             len(out.get("errors", [])))
    return {
        "reply": out["reply"].message,
        "hint_level": out["reply"].hint_level,
        "task": _dump(out.get("task")),
        "verdict": _dump(out.get("verdict")),
        "analysis": _dump(out.get("analysis")),
        "status": out["status"],
        "retries": out.get("retries", 0),
        "errors": out.get("errors", []),
        "timings": out.get("timings", []),
        "total_seconds": out["total_seconds"],
        "solved": solved,
    }


def _session_for_turn(req: ChatRequest):
    with _state_lock:
        sess = _sessions.setdefault(req.student_id, _new_session())
        if req.task_id is not None and (sess["task"] is None or sess["task"].task_id != req.task_id):
            raise HTTPException(status_code=409, detail="Текущая задача изменилась. Выберите задачу заново.")
        return sess, sess["task"], sess["hint_level"], list(sess["history"])


@router.post("/chat")
def chat(req: ChatRequest):
    with _student_lock(req.student_id):
        sess, task, hint_level, history = _session_for_turn(req)
        try:
            out = run_turn(
                student_id=req.student_id,
                message=req.message,
                code=req.code,
                task=task,
                hint_level=hint_level,
                history=history,
                agents=_agents,
            )
        except Exception:
            log.exception("turn failed: student=%s", req.student_id)
            raise HTTPException(status_code=500, detail="Оркестратор не смог обработать ход.")
        return _commit_turn(req, sess, out)


def _turn_events(req: ChatRequest):
    """События одного хода для потоковой ручки: step (после каждого узла графа), затем result или error."""
    with _student_lock(req.student_id):
        final = None
        try:
            sess, task, hint_level, history = _session_for_turn(req)
            for ev in stream_turn(
                student_id=req.student_id, message=req.message, code=req.code,
                task=task, hint_level=hint_level, history=history, agents=_agents,
            ):
                if ev["type"] == "step":
                    yield ev
                else:
                    final = ev["state"]
            payload = _commit_turn(req, sess, final)
        except HTTPException as e:
            yield {"type": "error", "message": e.detail, "status": e.status_code}
            return
        except Exception:
            log.exception("stream turn failed: student=%s", req.student_id)
            yield {"type": "error", "message": "Оркестратор не смог обработать ход."}
            return
    yield {"type": "result", "data": payload}


@router.post("/chat/stream")
def chat_stream(req: ChatRequest):
    """Тот же ход, что и /chat, но построчным JSON (NDJSON): интерфейс показывает шаги по мере выполнения."""
    def lines():
        for ev in _turn_events(req):
            yield json.dumps(ev, ensure_ascii=False) + "\n"

    return StreamingResponse(lines(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


def _read_profile(student_id: str) -> StudentProfile:
    profile, _ = call_validated(_agents.memory_get, student_id, StudentProfile)
    if profile.student_id != student_id:
        raise ValueError("Память вернула профиль другого студента")
    return profile


@router.get("/profile/{student_id}", response_model=StudentProfile)
def profile(student_id: str = Path(min_length=1, max_length=64, pattern=STUDENT_ID_PATTERN)):
    """Свежий профиль обучения из подключённой памяти."""
    with _student_lock(student_id):
        try:
            return _read_profile(student_id)
        except Exception:
            log.exception("profile read failed: student=%s", student_id)
            raise HTTPException(status_code=503, detail="Память недоступна. Попробуйте позже.")


@router.post("/recommend/{student_id}", response_model=Recommendation)
def recommend(student_id: str = Path(min_length=1, max_length=64, pattern=STUDENT_ID_PATTERN)):
    student = profile(student_id)
    tasks = bank.all_tasks()
    if not tasks:
        raise HTTPException(status_code=503, detail="Банк задач пока недоступен.")

    solved = set(student.solved_task_ids) | _session_solved(student_id)
    req = profile_request(student_id, student)
    task, source = _select_bank_task(req, tasks, solved)

    if task.topic in student.weak_topics:
        reason = f"По теме «{task.topic}» в профиле больше ошибок, чем успешных решений."
    elif student.weak_topics:
        reason = f"Среди доступных задач нет подходящей по слабым темам. Следующая тема — «{task.topic}»."
    else:
        reason = f"В профиле пока нет тем для повторения. Следующая тема — «{task.topic}»."

    if all(t.task_id in solved for t in tasks):
        reason += " Все задачи из банка уже решены. Эту можно пройти ещё раз."
    levels = {"beginner": "начальный", "intermediate": "средний", "advanced": "продвинутый"}
    if task.level == student.level:
        reason += f" Сложность совпадает с текущим уровнем («{levels[student.level]}»)."
    elif task.level:
        reason += (f" Уровень в профиле — {levels[student.level]}. "
                   f"Ближайшая доступная сложность по выбранной теме — {levels[task.level]}.")
    else:
        reason += " Для этой задачи сложность не размечена."

    return {**task.model_dump(), "source": source, "reason": reason, "typical_errors": student.typical_errors}


@router.get("/session/{student_id}")
def session(student_id: str = Path(min_length=1, max_length=64, pattern=STUDENT_ID_PATTERN)):
    """Диалог из сессии и сохранённый прогресс из памяти, в том числе до первого хода."""
    with _student_lock(student_id):
        saved_profile, errors = None, []
        try:
            saved_profile = _read_profile(student_id)
        except Exception as e:
            log.exception("session profile read failed: student=%s", student_id)
            errors.append(f"load_profile: {type(e).__name__}: {e}")
        with _state_lock:
            sess = _sessions.get(student_id)
            if sess is None:
                sess = _new_session()
            if saved_profile is not None:
                sess["solved"] = list(dict.fromkeys([*sess["solved"], *saved_profile.solved_task_ids]))
            return {
                "student_id": student_id,
                "hint_level": sess["hint_level"],
                "task": _dump(sess["task"]),
                "history": list(sess["history"]),
                "solved": list(sess["solved"]),
                "profile": _dump(saved_profile),
                "errors": errors,
            }


@router.get("/tasks")
def tasks():
    """Банк задач для выбора в интерфейсе (без тестов)."""
    return bank.public_list()


class TaskChoice(BaseModel):
    task_id: str = Field(min_length=1, max_length=100)


@router.post("/session/{student_id}/task")
def choose_task(choice: TaskChoice, student_id: str = Path(min_length=1, max_length=64, pattern=STUDENT_ID_PATTERN)):
    """Студент выбрал задачу из банка: подсказки начинаются заново с первого уровня."""
    task = bank.get_task(choice.task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="Такой задачи нет в банке.")
    with _student_lock(student_id):
        with _state_lock:
            sess = _sessions.setdefault(student_id, _new_session())
            sess.update(task=task, hint_level=1)
    return {"task": task.model_dump(), "hint_level": 1, "starter": bank.starter(task.task_id)}


@router.get("/demo/{task_id:path}")
def demo(task_id: str):
    """Эталон и неверные решения для показа. Выключено по умолчанию: включается TUTOR_DEMO=1."""
    if not _demo_enabled():
        raise HTTPException(status_code=404, detail="Демо-режим выключен.")
    data = bank.demo_for(task_id)
    if data is None:
        raise HTTPException(status_code=404, detail="Для этой задачи нет демо-данных.")
    return data


@router.post("/reset/{student_id}")
def reset(student_id: str = Path(min_length=1, max_length=64, pattern=STUDENT_ID_PATTERN)):
    """Сбросить диалог; профиль и решённые задачи остаются в памяти."""
    with _student_lock(student_id):
        with _state_lock:
            _sessions.pop(student_id, None)
    return {"reset": student_id}


@router.post("/reset/{student_id}/all")
def reset_all(student_id: str = Path(min_length=1, max_length=64, pattern=STUDENT_ID_PATTERN)):
    """Сбросить сессию и профиль одного студента после завершения его текущего хода."""
    with _student_lock(student_id):
        if _agents.memory_reset is None:
            raise HTTPException(status_code=501, detail="Подключённая память не поддерживает сброс профиля.")
        try:
            _agents.memory_reset(student_id)
        except Exception:
            log.exception("profile reset failed: student=%s", student_id)
            raise HTTPException(status_code=503, detail="Не удалось сбросить профиль. Попробуйте позже.")
        with _state_lock:
            _sessions.pop(student_id, None)
    return {"reset": student_id, "profile_reset": True}


@router.get("/metrics")
def metrics():
    with _state_lock:
        runs = list(_runs)
    return summarize(runs)
