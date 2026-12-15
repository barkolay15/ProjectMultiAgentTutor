"""Агент D «Проверяющий» целиком: LLM + инструмент run_tests + проверка ответа кодом.

Цикл (как в LangGraph-узле, только без графа):
  1. модель получает запрос и сама решает вызвать инструмент run_tests;
  2. код запускает тесты (вердикт получен запуском, а не мнением модели);
  3. модель разбирает ошибку в ErrorAnalysis (JSON);
  4. код проверяет JSON по схеме и что в нём нет готовой программы;
     при ошибке просит модель повторить (не более MAX_RETRIES раз).

analyze(request, llm, stats=None) -> (CheckVerdict, ErrorAnalysis | None)
Вердикт возвращается всегда: он не зависит от модели.
Если передать словарь stats, агент заполнит его для замера качества (benchmarks/eval_checker.py):
  llm_calls, tool_called_by_model, json_valid_first_try, no_code_first_try, retries.
"""
import logging
import re

from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool

from agents.checker.boundaries import boundary_failure
from agents.checker.sandbox import check
from agents.checker.prompts import CHECKER_SYSTEM_PROMPT
from schemas.messages import CheckRequest, CheckVerdict, ErrorAnalysis, parse_reply

MAX_STEPS = 4      # лимит шагов цикла (защита от бесконечных вызовов)
MAX_RETRIES = 2    # сколько раз просим модель исправить невалидный ответ
log = logging.getLogger(__name__)


@tool
def run_tests(task_id: str, student_code: str) -> str:
    """Запускает код студента на тестах задачи, возвращает вердикт в JSON."""
    return check(CheckRequest(task_id=task_id, student_code=student_code)).model_dump_json()


_CODE_LINE = re.compile(r"^\s*(def |return\b|for .+ in |while .+:|import |from .+ import |class )", re.M)


def looks_like_solution(text: str) -> bool:
    """Эвристика: в тексте есть блок кода или строки программы."""
    return "```" in text or bool(_CODE_LINE.search(text))


_SYNTAX = ("SyntaxError", "IndentationError", "TabError")
_TIMEOUT = ("Timeout", "RuntimeCrash")


def allowed_categories(verdict: CheckVerdict) -> set[str] | None:
    """Какие category совместимы с вердиктом. None: ограничений нет (тесты пройдены, неизвестная задача)."""
    et = verdict.error_type
    if verdict.passed or not et or et == "UnknownTask":
        return None
    if et in _SYNTAX:
        return {"syntax"}
    if et in _TIMEOUT:
        return {"timeout"}
    if et == "AssertionError":
        return {"logic", "edge_case"}
    return {"runtime"}


def _analysis_problem(analysis: ErrorAnalysis, task_id: str, verdict: CheckVerdict | None = None) -> str | None:
    if analysis.task_id != task_id:
        return f"task_id должен быть {task_id}"
    allowed = allowed_categories(verdict) if verdict is not None else None
    if allowed is not None and analysis.category not in allowed:
        return (f"category не соответствует вердикту: error_type = {verdict.error_type}, "
                f"допустимо только {' или '.join(sorted(allowed))}")
    if looks_like_solution(analysis.summary) or looks_like_solution(analysis.hint_for_tutor):
        return "в тексте есть код; опиши ошибку словами, без программы"
    return None


def analyze(request: CheckRequest, llm, stats: dict | None = None) -> tuple[CheckVerdict, ErrorAnalysis | None]:
    st = stats if stats is not None else {}
    st.update(llm_calls=0, tool_called_by_model=False, retries=0)
    try:
        model = llm.bind_tools([run_tests])
    except Exception as exc:
        st["llm_error"] = type(exc).__name__
        log.warning("Checker model unavailable: %s", st["llm_error"])
        return check(request), None
    messages = [
        SystemMessage(content=CHECKER_SYSTEM_PROMPT),
        HumanMessage(content=request.model_dump_json()),
    ]
    verdict: CheckVerdict | None = None
    retries = 0

    for _ in range(MAX_STEPS):
        st["llm_calls"] += 1
        try:
            ai = model.invoke(messages)
        except Exception as exc:
            st["llm_error"] = type(exc).__name__
            log.warning("Checker model unavailable: %s", st["llm_error"])
            return verdict if verdict is not None else check(request), None
        messages.append(ai)

        if ai.tool_calls:
            st["tool_called_by_model"] = True
            for call in ai.tool_calls:
                if call["name"] != "run_tests":
                    messages.append(ToolMessage(content='{"error": "неизвестный инструмент"}',
                                                tool_call_id=call["id"]))
                    continue
                # Аргументы берём из запроса, а не из ответа модели:
                # модель решает КОГДА вызвать, но не подменяет код студента.
                if verdict is None:
                    result = run_tests.invoke({"task_id": request.task_id,
                                               "student_code": request.student_code})
                    verdict = CheckVerdict.model_validate_json(result)
                else:
                    result = verdict.model_dump_json()
                messages.append(ToolMessage(content=result, tool_call_id=call["id"]))
            if verdict is not None and verdict.passed:
                return verdict, None        # тесты зелёные, разбирать нечего
            continue

        if verdict is None:                  # модель ответила, не вызвав инструмент
            verdict = check(request)
            if verdict.passed:
                return verdict, None
            messages.append(HumanMessage(
                content="Сначала запусти тесты инструментом run_tests, вот вердикт: "
                        + verdict.model_dump_json()))
            continue

        analysis, err = parse_reply(ErrorAnalysis, ai.content)
        if analysis is not None:
            err = _analysis_problem(analysis, request.task_id, verdict)
        if "json_valid_first_try" not in st:   # первый содержательный ответ модели, до повторов
            st["json_valid_first_try"] = analysis is not None
            st["no_code_first_try"] = err is None
        if err is None:
            st["model_category"] = analysis.category
            st["boundary_failure"] = boundary_failure(verdict)
            if analysis.category == "logic" and st["boundary_failure"]:
                analysis = analysis.model_copy(update={"category": "edge_case"})
            return verdict, analysis
        if retries >= MAX_RETRIES:
            break
        retries += 1
        st["retries"] = retries
        messages.append(HumanMessage(
            content=f"Ответ не принят: {err}. Верни один JSON-объект по схеме."))

    return verdict or check(request), None
