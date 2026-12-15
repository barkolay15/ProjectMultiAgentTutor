"""Граница определяется аргументами вызова и долей пройденных проверок."""
import pytest

from agents.checker.agent import analyze
from agents.checker.boundaries import boundary_failure
from schemas.messages import CheckVerdict
from tests.test_checker_agent import FakeLLM, REQ, WRONG, analysis, tool_call


def failed(*tests, total=4):
    return CheckVerdict(task_id="sample", passed=False, error_type="AssertionError",
                        tests_total=total, tests_passed=total-len(tests), failed_tests=list(tests))


@pytest.mark.parametrize("args", ["[]", "''", "-1", "n=0", "[7]", "[4, 4]", "5, 5"])
def test_special_argument(args):
    assert boundary_failure(failed(f"assert f({args}) == 42"))


@pytest.mark.parametrize("test", [
    "assert f([2, 3]) == []",  # Граница только в ожидаемом ответе.
    "assert f(42) == 0",
    "assert f(other()) == 1",
    "assert f(0",
])
def test_ordinary_or_unreadable_input(test):
    assert not boundary_failure(failed(test))


def test_mixed_failures_and_small_samples():
    assert not boundary_failure(failed("assert f(0) == 1", total=2))
    assert not boundary_failure(failed("assert f(0) == 1", "assert f(45) == 1", total=5))


def test_original_model_category_is_recorded():
    code = "def sum_even(numbers):\n    return sum(x for x in numbers if x % 2 == 0) if numbers else None"
    stats = {}
    _, result = analyze(REQ(code), FakeLLM([tool_call(), analysis()]), stats)
    assert result.category == "edge_case"
    assert stats["model_category"] == "logic"
    _, result = analyze(REQ(WRONG), FakeLLM([tool_call(), analysis()]))
    assert result.category == "logic"
