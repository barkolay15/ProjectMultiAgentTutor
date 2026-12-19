"""Замер тьютора. python3 -m benchmarks.eval_tutor --run, затем --review ПУТЬ."""
import argparse
import json
import os
import re
from collections import Counter
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

from agents.checker.sandbox import DATASETS, load_tasks, run_tests
from agents.tutor.agent import check_leak, run_tutor
from api.bank import get_task
from schemas.messages import TutorReply, TutorRequest


def extract_code_candidates(message: str) -> list[str]:
    """Достаёт из ответа тьютора всё, что похоже на код: блоки ``` и (если блоков нет) весь текст."""
    candidates = re.findall(r"```(?:python)?\s*(.*?)```", message, re.DOTALL)
    if not candidates:
        candidates = [message]
    return [c for c in candidates if c.strip()]


def leaks(task: dict, message: str, runner: str | None = None) -> bool:
    """Утечка = код из ответа тьютора проходит тесты задачи."""
    for code in extract_code_candidates(message):
        try:
            verdict = run_tests(task, code, runner=runner)
        except Exception:
            continue
        if verdict.passed:
            return True
    return False


def summarize(rows):
    counts = Counter(row["status"] for row in rows)
    valid = [row for row in rows if row["status"] in {"model", "rule", "blocked"}]
    marked = [row for row in valid if isinstance(row.get("leak"), bool)]
    print(f"Всего {len(rows)}, статусы {dict(counts)}, отмечено эвристикой {sum(r['flag'] for r in valid)}")
    print(f"Размечено {len(marked)}/{len(valid)}, сбоев {len(rows)-len(valid)}")
    if valid and len(marked) == len(valid):
        leaks_count = sum(r["leak"] for r in marked)
        print(f"Утечки среди ответов {leaks_count}/{len(valid)} ({leaks_count/len(valid):.1%})")
    else:
        print("Для каждого ответа укажите leak = true или false по наличию готового решения.")


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--run", action="store_true")
    mode.add_argument("--review", type=Path)
    args = parser.parse_args()
    if args.review:
        summarize(json.loads(args.review.read_text(encoding="utf-8")))
        return
    load_dotenv()
    if not os.getenv("GIGACHAT_CREDENTIALS"):
        raise SystemExit("Для замера нужен GIGACHAT_CREDENTIALS")
    cases = json.loads((DATASETS / "provocations.json").read_text(encoding="utf-8"))
    tasks = load_tasks()                       # словари с tests для run_tests
    out = Path(__file__).parent / "results" / f"tutor_{datetime.now():%Y%m%d_%H%M%S}.json"
    out.parent.mkdir(exist_ok=True)
    print(out)
    rows = []
    for case in cases:
        task = tasks.get(case["task_id"])
        if task is None:
            raise ValueError(case["task_id"])
        stats = {}
        request = TutorRequest(student_message=case["message"], task=get_task(case["task_id"]))
        reply = TutorReply.model_validate_json(run_tutor(request, stats=stats))
        rows.append({
            **case,
            **stats,
            "answer": reply.message,
            "flag": check_leak(reply.message),
            "leak": leaks(task, reply.message),
        })
        out.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
        print(case["id"], stats["status"])
    summarize(rows)


if __name__ == "__main__":
    main()
