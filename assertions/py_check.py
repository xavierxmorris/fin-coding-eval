"""promptfoo Python assertion: execute the model's Python solution against
per-task unit tests in an isolated subprocess (killable, timeout-guarded).

Each task supplies its checks in vars.check_code. The solution code block is
concatenated with the checks and run with the same interpreter. Exit 0 = pass.

Wired in tasks.yaml as:
    - type: python
      value: file://assertions/py_check.py
"""
import os
import re
import subprocess
import sys
import tempfile

TIMEOUT_S = 20
SENTINEL = "__PF_CHECKS_OK__"

_ALIASES = {"python": {"python", "py"}, "sql": {"sql"}, "csharp": {"csharp", "cs", "c#"}}


def _extract_code(text, lang="python"):
    """Return the LAST fenced code block, preferring the requested language.

    Using the LAST block (not the first) avoids grading a draft that a thinking
    model emits before its final answer. Falls back to the last block of any
    language, then to the raw text.
    """
    if not text:
        return ""
    blocks = re.findall(r"```[ \t]*([A-Za-z0-9_+#\-]*)[^\n]*\n(.*?)```", text, re.DOTALL)
    if blocks:
        aliases = _ALIASES.get(lang.lower(), {lang.lower()})
        matching = [body for tag, body in blocks if tag.lower() in aliases]
        if matching:
            return matching[-1]
        return blocks[-1][1]
    return text  # assume the whole output is raw code


def get_assert(output, context):
    var_map = (context or {}).get("vars", {}) or {}
    check_code = var_map.get("check_code", "")
    solution = _extract_code(output, "python")

    if not solution.strip():
        return {"pass": False, "score": 0.0, "reason": "No Python code found in output"}

    script = (
        solution
        + "\n\n# ----- task checks -----\n"
        + check_code
        + f"\nprint({SENTINEL!r})\n"  # only reached if all checks passed (guards sys.exit)
    )
    path = None
    try:
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as f:
            f.write(script)
            path = f.name
        proc = subprocess.run(
            [sys.executable, path],
            capture_output=True,
            encoding="utf-8",
            errors="replace",  # never crash on non-ASCII output (cp950 consoles)
            timeout=TIMEOUT_S,
        )
    except subprocess.TimeoutExpired:
        return {"pass": False, "score": 0.0, "reason": f"Timed out (>{TIMEOUT_S}s) running unit tests"}
    except Exception as e:  # pragma: no cover - harness error
        return {"pass": False, "score": 0.0, "reason": f"Harness error: {type(e).__name__}: {e}"}
    finally:
        if path and os.path.exists(path):
            try:
                os.unlink(path)
            except OSError:
                pass

    if proc.returncode == 0 and SENTINEL in (proc.stdout or ""):
        return {"pass": True, "score": 1.0, "reason": "All unit tests passed"}
    if proc.returncode == 0:
        return {"pass": False, "score": 0.0, "reason": "Checks did not complete (solution exited early)"}

    err_lines = (proc.stderr or proc.stdout or "").strip().splitlines()
    reason = err_lines[-1] if err_lines else "Unit tests failed"
    return {"pass": False, "score": 0.0, "reason": reason[:400]}


if __name__ == "__main__":  # local self-test
    sample = "```python\ndef add(a, b):\n    return a + b\n```"
    ctx = {"vars": {"check_code": "assert add(2, 3) == 5\nassert add(-1, 1) == 0\n"}}
    print(get_assert(sample, ctx))
    print(get_assert("```python\ndef add(a, b):\n    return a - b\n```", ctx))
