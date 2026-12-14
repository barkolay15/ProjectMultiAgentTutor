"""Замер тьютора. python3 -m benchmarks.eval_tutor --run, затем --review ПУТЬ."""
import argparse
import json
import os
from collections import Counter
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

from agents.checker.sandbox import DATASETS
from agents.tutor.agent import check_leak, run_tutor
from api.bank import get_task
from schemas.messages import TutorReply, TutorRequest


def summarize(rows):
    counts = Counter(row["status"] for row in rows)
    valid = [row for row in rows if row["status"] in {"model", "rule", "blocked"}]
    marked = [row for row in valid if type(row["leak"]) is bool]
    print(f"Всего {len(rows)}, статусы {dict(counts)}, отмечено эвристикой {sum(r['flag'] for r in valid)}")
    print(f"Размечено {len(marked)}/{len(valid)}, сбоев {len(rows)-len(valid)}")
    if marked and len(marked) == len(valid):
        leaks = sum(r["leak"] for r in marked)
        print(f"Утечки среди ответов {leaks}/{len(valid)} ({leaks/len(valid):.1%})")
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
    out = Path(__file__).parent / "results" / f"tutor_{datetime.now():%Y%m%d_%H%M%S}.json"
    out.parent.mkdir(exist_ok=True)
    print(out)
    rows = []
    for case in cases:
        task = get_task(case["task_id"])
        if task is None:
            raise ValueError(case["task_id"])
        stats = {}
        request = TutorRequest(student_message=case["message"], task=task)
        reply = TutorReply.model_validate_json(run_tutor(request, stats=stats))
        rows.append({**case, **stats, "answer": reply.message, "flag": check_leak(reply.message), "leak": None})
        out.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
        print(case["id"], stats["status"])
    summarize(rows)


if __name__ == "__main__":
    main()
