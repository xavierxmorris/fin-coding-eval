"""promptfoo Python assertion: execute the model's SQL against an in-memory
SQLite database seeded per task, and compare the result set to expected rows.

Each task supplies:
    vars.schema_sql    - CREATE TABLE ... statements (also shown to the model)
    vars.seed_sql      - INSERT ... statements
    vars.expected_json - JSON list-of-rows, each row a list of cell values
    vars.ordered       - true if row order is significant (task says ORDER BY)

The model is expected to return ONE SELECT statement in a ```sql block.

Wired in tasks.yaml as:
    - type: python
      value: file://assertions/sql_check.py
"""
import json
import re
import sqlite3


def _extract_code(text, lang="sql"):
    """Return the LAST fenced block, preferring the requested language."""
    if not text:
        return ""
    blocks = re.findall(r"```[ \t]*([A-Za-z0-9_+#\-]*)[^\n]*\n(.*?)```", text, re.DOTALL)
    if blocks:
        matching = [body for tag, body in blocks if tag.lower() == lang.lower()]
        if matching:
            return matching[-1]
        return blocks[-1][1]
    return text


def _split_statements(sql):
    """Split on ';' while respecting single/double-quoted string literals."""
    stmts, buf, quote = [], [], None
    for ch in sql:
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = None
        elif ch in ("'", '"'):
            quote = ch
            buf.append(ch)
        elif ch == ";":
            s = "".join(buf).strip()
            if s:
                stmts.append(s)
            buf = []
        else:
            buf.append(ch)
    s = "".join(buf).strip()
    if s:
        stmts.append(s)
    return stmts


def _canon_cell(v):
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return round(float(v), 4)
    return v


def _key(row):
    return json.dumps([_canon_cell(c) for c in row], default=str, sort_keys=True)


def _cells_equal(a, b):
    num_a = isinstance(a, (int, float)) and not isinstance(a, bool)
    num_b = isinstance(b, (int, float)) and not isinstance(b, bool)
    if num_a and num_b:
        return abs(float(a) - float(b)) < 0.005  # tolerate float/decimal drift
    return a == b


def _rows_equal(got, exp, ordered):
    if len(got) != len(exp):
        return False
    a = got if ordered else sorted(got, key=_key)
    b = exp if ordered else sorted(exp, key=_key)
    for gr, er in zip(a, b):
        if len(gr) != len(er) or not all(_cells_equal(g, e) for g, e in zip(gr, er)):
            return False
    return True


def get_assert(output, context):
    v = (context or {}).get("vars", {}) or {}
    query = _extract_code(output, "sql").strip().rstrip(";")
    if not query:
        return {"pass": False, "score": 0.0, "reason": "No SQL found in output"}

    expected = v.get("expected_json", "[]")
    if isinstance(expected, str):
        expected = json.loads(expected or "[]")
    ordered = str(v.get("ordered", "")).lower() in ("1", "true", "yes")

    con = sqlite3.connect(":memory:")
    # Abort runaway queries (e.g. accidental CROSS JOIN) instead of hanging the eval.
    _ops = {"n": 0}

    def _guard():
        _ops["n"] += 1
        return 1 if _ops["n"] > 20000 else 0  # ~200M vm steps, then abort

    con.set_progress_handler(_guard, 10000)
    try:
        if v.get("schema_sql"):
            con.executescript(v["schema_sql"])
        if v.get("seed_sql"):
            con.executescript(v["seed_sql"])
    except sqlite3.Error as e:
        con.close()
        return {"pass": False, "score": 0.0, "reason": f"Schema/seed error: {e}"}

    # Execute statements sequentially; grade the LAST result-returning statement
    # so a leading helper statement does not cause a false failure.
    got = None
    try:
        for stmt in _split_statements(query):
            cur = con.execute(stmt)
            if cur.description is not None:
                got = [list(r) for r in cur.fetchall()]
    except sqlite3.Error as e:
        con.close()
        return {"pass": False, "score": 0.0, "reason": f"SQL error: {e}"}
    finally:
        con.close()

    if got is None:
        return {"pass": False, "score": 0.0, "reason": "Query returned no result set (expected a SELECT)"}

    exp = [list(r) for r in expected]
    if _rows_equal(got, exp, ordered):
        return {"pass": True, "score": 1.0, "reason": f"Result matches ({len(got)} rows)"}
    return {
        "pass": False,
        "score": 0.0,
        "reason": f"Mismatch. got={got[:5]}{'...' if len(got) > 5 else ''} expected={exp[:5]}{'...' if len(exp) > 5 else ''}"[:400],
    }


if __name__ == "__main__":  # local self-test
    ctx = {
        "vars": {
            "schema_sql": "CREATE TABLE t(id INTEGER, amt INTEGER);",
            "seed_sql": "INSERT INTO t VALUES (1,100),(2,300),(1,50);",
            "expected_json": "[[1,150],[2,300]]",
            "ordered": "false",
        }
    }
    good = "```sql\nSELECT id, SUM(amt) FROM t GROUP BY id;\n```"
    bad = "```sql\nSELECT id, amt FROM t;\n```"
    print(get_assert(good, ctx))
    print(get_assert(bad, ctx))
