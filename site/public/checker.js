// One submission per worker. The editor terminates the worker on timeout.
const checker = String.raw`
import ast
import json
import math
import reprlib
import traceback

def describe_error(exc):
    line = exc.lineno if isinstance(exc, SyntaxError) else None
    for frame in traceback.extract_tb(exc.__traceback__):
        if frame.filename == "solution.py":
            line = frame.lineno
    where = f"Строка {line}. " if line else ""
    message = exc.msg if isinstance(exc, SyntaxError) else str(exc)
    return f"{where}{type(exc).__name__}: {message}"[:350].rstrip(": ")

def check_submission(code, tests):
    namespace = {"__name__": "__main__"}
    try:
        exec(compile(code, "solution.py", "exec"), namespace)
    except BaseException as exc:
        return {"results": [], "error": describe_error(exc)}

    display = reprlib.Repr()
    display.maxlist = display.maxtuple = display.maxdict = 30
    display.maxstring = display.maxother = 200
    results = []
    for source in tests:
        # A comma after the comparison starts an assert message (mbpp/313).
        comparison = ast.parse(source).body[0].test
        expected = ast.literal_eval(comparison.comparators[0])
        row = dict(call=ast.unparse(comparison.left), expected=repr(expected),
                   actual="", passed=False, error=None)
        try:
            expression = compile(ast.Expression(comparison.left), "<test>", "eval")
            value = eval(expression, namespace)
            row["actual"] = display.repr(value)[:500]
            if isinstance(expected, float) and isinstance(value, (float, int)):
                row["passed"] = math.isclose(value, expected, abs_tol=1e-12)
            else:
                row["passed"] = bool(value == expected)
        except BaseException as exc:
            row["error"] = describe_error(exc)
        results.append(row)
    return {"results": results, "error": None}

json.dumps(check_submission(**json.loads(submission)))
`

async function initialize() {
  const indexURL = new URL('./python/', self.location.href).href
  importScripts(indexURL + 'pyodide.js')
  const python = await loadPyodide({ indexURL })
  // Discard print output as bytes, even if a loop never emits a newline.
  const sink = { write: buffer => buffer.length }
  python.setStdout(sink)
  python.setStderr(sink)
  self.onmessage = ({ data: { code, tests } }) => {
    self.onmessage = null
    try {
      python.globals.set('submission', JSON.stringify({ code, tests }))
      const result = JSON.parse(python.runPython(checker))
      self.postMessage({ type: 'result', ...result })
    } catch (error) {
      console.error(error)
      self.postMessage({ type: 'error', message: 'Проверка прервалась. Запусти код ещё раз.' })
    }
  }
  self.postMessage({ type: 'ready' })
}

initialize().catch(error => {
  console.error(error)
  self.postMessage({ type: 'error', message: 'Не удалось загрузить Python. Обнови страницу.' })
})
