"""Признаки граничного ввода по аргументам теста, без запуска выражений."""
import ast

from schemas.messages import CheckVerdict


def _special_input(test: str) -> bool:
    try:
        stmt, = ast.parse(test).body
        if not isinstance(stmt, ast.Assert) or not isinstance(stmt.test, ast.Compare):
            return False
        call = stmt.test.left
        if not isinstance(call, ast.Call):
            return False
        args = [ast.literal_eval(node) for node in call.args]
        args.extend(ast.literal_eval(kw.value) for kw in call.keywords)
    except (SyntaxError, ValueError, TypeError, RecursionError):
        return False

    for arg in args:
        if isinstance(arg, (str, list, tuple, dict, set)) and len(arg) <= 1:
            return True
        if type(arg) in (float, int) and arg <= 0:
            return True
        if isinstance(arg, (list, tuple)) and arg and all(x == arg[0] for x in arg):
            return True
    return len(args) == 2 and args[0] == args[1]


def boundary_failure(verdict: CheckVerdict) -> bool:
    """Применяем эвристику только при согласованных счётчиках и большинстве успехов."""
    total, passed = verdict.tests_total, verdict.tests_passed
    return (
        verdict.error_type == "AssertionError"
        and not verdict.passed
        and total is not None and passed is not None
        and total / 2 < passed < total
        and total - passed == len(verdict.failed_tests)
        and all(_special_input(test) for test in verdict.failed_tests)
    )
