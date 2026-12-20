"""Агент D «Проверяющий»: запускает код студента на тестах задачи.

Вердикт даёт запуск тестов, а не мнение модели. Результат: CheckVerdict.

Формат задачи (tasks.json):
    {"task_id": "...", "entry_point": "имя_функции",
     "statement": "...", "tests": ["assert f(1) == 2", ...]}

CHECKER_RUNNER=docker запускает каждую проверку в новом контейнере.
Режим local подходит для доверенного кода: отдельный процесс видит файлы хоста.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

from schemas.messages import CheckRequest, CheckVerdict

# Задачи лежат в benchmarks/datasets: tasks_sample.json (примеры для тестов) и tasks.json (набор Олега)
DATASETS = Path(__file__).resolve().parents[2] / "benchmarks" / "datasets"
TASK_FILES = ("tasks_sample.json", "tasks.json")
DOCKER_IMAGE = "python:3.12-slim"

# Код-раннер, выполняется в отдельном процессе. Результат печатается JSON-ом
# после маркера, чтобы print() студента его не ломал.
_RUNNER = r"""
import ast, json, os, sys, traceback
MARK = "@@RESULT@@"
if len(sys.argv) > 1:
    code = open(sys.argv[1], encoding="utf-8").read()
    tests = json.load(open(sys.argv[2], encoding="utf-8"))
    result_stream = sys.stdout
else:
    request = json.load(sys.stdin)
    code, tests = request["code"], request["tests"]
    # Не передаём произвольный вывод студента в буфер Docker CLI на хосте.
    result_stream = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8")
    with open(os.devnull, "wb") as sink:
        os.dup2(sink.fileno(), sys.stdout.fileno())
        os.dup2(sink.fileno(), sys.stderr.fileno())
ns = {}
out = {"error_type": None, "traceback_short": None, "failed": [], "details": [], "ran": False}


def got_value(t):
    # для теста вида "assert <выражение> == <ожидаемое>" берём фактическое значение выражения
    try:
        node = ast.parse(t).body[0]
        if (isinstance(node, ast.Assert) and isinstance(node.test, ast.Compare)
                and len(node.test.ops) == 1 and isinstance(node.test.ops[0], ast.Eq)):
            expr = ast.Expression(node.test.left)
            return repr(eval(compile(expr, "<test>", "eval"), ns))[:200]
    except BaseException:
        pass
    return None

try:
    exec(compile(code, "<student>", "exec"), ns)
except BaseException as e:
    out["error_type"] = type(e).__name__
    out["traceback_short"] = "".join(traceback.format_exception_only(type(e), e)).strip()[:300]
else:
    out["ran"] = True
    for t in tests:
        try:
            exec(t, ns)
        except AssertionError:
            out["failed"].append(t)
            out["details"].append({"test": t, "got": got_value(t)})
        except BaseException as e:
            out["failed"].append(t)
            out["details"].append({"test": t, "got": None})
            if out["error_type"] is None:
                out["error_type"] = type(e).__name__
                out["traceback_short"] = "".join(traceback.format_exception_only(type(e), e)).strip()[:300]
print(MARK + json.dumps(out, ensure_ascii=False), file=result_stream, flush=True)
"""


def load_tasks(folder: Path = DATASETS) -> dict[str, dict]:
    """Собирает задачи из всех файлов TASK_FILES, которые есть в папке."""
    tasks: dict[str, dict] = {}
    for name in TASK_FILES:
        path = Path(folder) / name
        if path.exists():
            for t in json.loads(path.read_text(encoding="utf-8")):
                tasks[t["task_id"]] = t
    return tasks


def _limits():  # выполняется в дочернем процессе до запуска кода
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_CPU, (5, 5))
    except Exception:
        pass


def _run_local(tests: list[str], student_code: str, timeout: float) -> subprocess.CompletedProcess:
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        (tmp_path / "runner.py").write_text(_RUNNER, encoding="utf-8")
        (tmp_path / "student.py").write_text(student_code, encoding="utf-8")
        (tmp_path / "tests.json").write_text(json.dumps(tests), encoding="utf-8")
        return subprocess.run(
            [sys.executable, "-I", "runner.py", "student.py", "tests.json"],
            cwd=tmp, capture_output=True, text=True, timeout=timeout,
            env={}, preexec_fn=_limits if sys.platform != "win32" else None,
        )


def _docker_cli() -> str:
    configured = os.getenv("DOCKER_CLI_PATH")
    if configured:
        path = Path(configured).expanduser()
        if path.is_absolute() and path.is_file() and os.access(path, os.X_OK):
            return str(path)
        raise RuntimeError("DOCKER_CLI_PATH должен указывать на исполняемый файл Docker по абсолютному пути.")

    found = shutil.which("docker")
    if found:
        return found

    candidates = []
    if sys.platform == "darwin":
        candidates = [
            Path.home() / ".docker/bin/docker",
            Path("/Applications/Docker.app/Contents/Resources/bin/docker"),
        ]
    elif sys.platform == "win32" and os.getenv("ProgramFiles"):
        candidates = [Path(os.environ["ProgramFiles"]) / "Docker/Docker/resources/bin/docker.exe"]

    for path in candidates:
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
    raise RuntimeError("Docker CLI не найден. Установите Docker или задайте DOCKER_CLI_PATH в .env.")


def _run_docker(tests: list[str], student_code: str, timeout: float) -> subprocess.CompletedProcess:
    cli = _docker_cli()
    name = f"tutor-check-{uuid4().hex}"
    command = [
        cli, "run", "--rm", "--interactive", "--pull=never", "--name", name,
        "--network=none", "--read-only", "--cap-drop=ALL",
        "--security-opt=no-new-privileges", "--user=65534:65534",
        "--memory=128m", "--memory-swap=128m", "--cpus=1", "--pids-limit=32",
        "--log-driver=none", "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=16m,mode=1777",
        "--workdir=/tmp", DOCKER_IMAGE,
        "timeout", "--kill-after=1s", f"{timeout}s", "python", "-I", "-c", _RUNNER,
    ]
    try:
        proc = subprocess.run(
            command, input=json.dumps({"code": student_code, "tests": tests}),
            capture_output=True, encoding="utf-8", errors="replace", timeout=timeout + 10,
        )
    except FileNotFoundError as e:
        raise RuntimeError("Docker CLI не найден") from e
    except subprocess.TimeoutExpired as e:
        # Таймаут CLI отличается от таймаута программы внутри контейнера.
        try:
            subprocess.run(
                [cli, "rm", "--force", name], capture_output=True, timeout=5,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
        raise RuntimeError("Docker не вернул результат проверки вовремя") from e
    if proc.returncode not in (0, 124) and "@@RESULT@@" not in proc.stdout and proc.stderr.strip().lower().startswith(("docker:", "failed to connect", "permission denied", "cannot connect")):
        raise RuntimeError(f"Docker недоступен: {proc.stderr.strip()[:300]}")
    if proc.returncode in (125, 126, 127):
        raise RuntimeError(f"Не удалось запустить Docker runner: {proc.stderr.strip()[:300]}")
    if proc.returncode == 124:
        raise subprocess.TimeoutExpired(command, timeout)
    return proc


def run_tests(task: dict, student_code: str, timeout: float = 5.0, *, runner: str | None = None) -> CheckVerdict:
    tid = task["task_id"]
    tests = task["tests"]
    runner = os.getenv("CHECKER_RUNNER", "local") if runner is None else runner
    if runner not in ("local", "docker"):
        raise ValueError(f"Неизвестный CHECKER_RUNNER: {runner}")
    execute = _run_docker if runner == "docker" else _run_local
    try:
        proc = execute(tests, student_code, timeout)
    except subprocess.TimeoutExpired:
        return CheckVerdict(task_id=tid, passed=False, error_type="Timeout", tests_total=len(tests),
                            traceback_short=f"Код работает дольше {timeout} с")

    marker = "@@RESULT@@"
    line = next((ln for ln in reversed(proc.stdout.splitlines()) if ln.startswith(marker)), None)
    if line is None:  # процесс упал до вывода результата (например, по лимиту CPU)
        return CheckVerdict(task_id=tid, passed=False, error_type="RuntimeCrash", tests_total=len(task["tests"]),
                            traceback_short=(proc.stderr or "нет вывода")[-300:])
    res = json.loads(line[len(marker):])
    failed = res["failed"]
    total = len(task["tests"])
    passed_count = total - len(failed) if res.get("ran") else None   # тесты не запускались, если код не загрузился
    if res["error_type"] is None and not failed:
        return CheckVerdict(task_id=tid, passed=True, tests_total=total, tests_passed=total)
    return CheckVerdict(
        task_id=tid, passed=False, failed_tests=failed,
        failed_details=res.get("details", []),
        error_type=res["error_type"] or "AssertionError",
        traceback_short=res["traceback_short"],
        tests_total=total, tests_passed=passed_count,
    )


def check(request: CheckRequest, tasks: dict[str, dict] | None = None,
          *, runner: str | None = None) -> CheckVerdict:
    """Точка входа для оркестратора: CheckRequest -> CheckVerdict."""
    tasks = tasks or load_tasks()
    task = tasks.get(request.task_id)
    if task is None:
        return CheckVerdict(task_id=request.task_id, passed=False,
                            error_type="UnknownTask",
                            traceback_short=f"Нет задачи {request.task_id}")
    return run_tests(task, request.student_code, runner=runner)
