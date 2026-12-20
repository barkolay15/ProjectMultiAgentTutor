"""Сравнение постановщика на фиксированных профилях. По умолчанию без сети."""
import argparse
import json
import random
from pathlib import Path
from types import SimpleNamespace

from agents.evaluator.agent import select_with_source
from api.bank import all_tasks
from core.task_selection import profile_request
from schemas.messages import StudentProfile

DATA = Path(__file__).with_name("datasets") / "evaluator_profiles.json"


def profiles():
    return json.loads(DATA.read_text(encoding="utf-8"))


class Probe:
    """Считаем вызовы invoke, включая неудачные. Без клиента выбираем второй ID."""

    def __init__(self, client=None, reply=None):
        self.client = client
        self.reply = reply
        self.calls = 0

    def invoke(self, messages):
        self.calls += 1
        if self.client is not None:
            return self.client.invoke(messages)
        if self.reply is not None:
            return SimpleNamespace(content=self.reply)
        second = json.loads(messages[-1].content)["tasks"][1]
        return SimpleNamespace(content=json.dumps({"task_id": second["task_id"]}))


def evaluate(case, tasks, model=None):
    bank = {task.task_id: task for task in tasks}
    memory = case.get("memory", [])
    session = case.get("session", [])
    profile = StudentProfile(student_id=case["id"], level=case["level"],
                             weak_topics=case["topics"], typical_errors=case.get("errors", []),
                             solved_task_ids=list(bank) if memory == "all" else memory)
    done = set(profile.solved_task_ids).union(session)
    request = profile_request(profile.student_id, profile)
    task, source = select_with_source(tasks, request, session, model,
                                      typical_errors=profile.typical_errors)
    if bank.get(task.task_id) != task:
        raise ValueError(f"Ответ вне банка: {task.task_id}")
    return dict(id=profile.student_id, task=task.task_id, source=source,
                hit=task.task_id in case["allowed"], fresh_available=bool(bank.keys() - done),
                repeated=task.task_id in done)


def summary(rows):
    fresh = [r for r in rows if r["fresh_available"]]
    return (f'допустимые {sum(r["hit"] for r in rows)}/{len(rows)}, '
            f'повторы {sum(r["repeated"] for r in fresh)}/{len(fresh)}, '
            f'fallback {sum(r["source"] == "fallback" for r in rows)}/{len(rows)}')


def blind_review(folder, pairs, tasks):
    folder.mkdir(parents=True, exist_ok=False)
    statements = {t.task_id: t.statement for t in tasks}
    sheet, key = [], {}
    for first, second in pairs:
        if first["task"] == second["task"]:
            continue
        choices = [first, second]
        random.shuffle(choices)
        name = first["id"]
        key[name] = [r["source"] for r in choices]
        sheet.append(dict(profile=name, A=statements[choices[0]["task"]],
                          B=statements[choices[1]["task"]], vote=""))
    for name, data in [("review", sheet), ("key", key)]:
        (folder / f"{name}.json").write_text(json.dumps(data, ensure_ascii=False, indent=2),
                                            encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="вызвать GigaChat")
    parser.add_argument("--blind", type=Path, help="новая папка для слепой оценки")
    args = parser.parse_args()
    model = Probe()
    if args.live:
        from core.llm_client import get_llm
        model = Probe(get_llm())
    tasks = all_tasks()
    cases = profiles()
    rules = [evaluate(c, tasks) for c in cases]
    other = [evaluate(c, tasks, model) for c in cases]
    label = "GigaChat" if args.live else "заглушка"
    print("Профиль | правила |", label, "| источник | допустимы оба")
    for a, b in zip(rules, other):
        print(a["id"], a["task"], b["task"], b["source"], a["hit"] and b["hit"], sep=" | ")
    print("Правила:", summary(rules))
    print(label, summary(other), "вызовов invoke:", model.calls)
    print("Вызовов GigaChat:", model.calls if args.live else 0)
    case = next(c for c in cases if c["id"] == "strings")
    errors = [evaluate(case, tasks, Probe(reply=s))
              for s in ('{"task_id":"outside"}', "bad json")]
    print("Ошибочные ответы отдельно:", summary(errors))
    if args.blind:
        blind_review(args.blind, zip(rules, other), tasks)
    if any(not r["hit"] or (r["repeated"] and r["fresh_available"])
           for r in rules + other + errors) or any(r["source"] != "fallback" for r in errors):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
