"""Sanity-check the deterministic tasks WITHOUT calling any model.

For every Python/SQL task in tests/tasks.yaml we feed a known-correct reference
solution through the real grader (assertions/py_check.py / sql_check.py) and
assert it PASSES. This guarantees the tasks are solvable and the expected
values are arithmetically correct before spending API tokens.

Run:  python scripts/selftest_tasks.py
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "assertions"))

import yaml  # noqa: E402
import py_check  # noqa: E402
import sql_check  # noqa: E402

# Canonical reference solutions, keyed by task description.
REFERENCE = {
    "Loan monthly payment (amortization formula)": ("python", """
def monthly_payment(principal, annual_rate, months):
    r = annual_rate / 12
    if r == 0:
        return round(principal / months, 2)
    return round(principal * r / (1 - (1 + r) ** -months), 2)
"""),
    "Luhn checksum validation for card numbers": ("python", """
def luhn_valid(number):
    digits = [int(c) for c in number][::-1]
    total = 0
    for i, d in enumerate(digits):
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0
"""),
    "Settled debit totals per account in 2025 over a threshold": ("sql", """
SELECT account_id, SUM(amount) AS total
FROM transactions
WHERE direction = 'debit' AND status = 'settled'
  AND txn_date >= '2025-01-01' AND txn_date <= '2025-12-31'
GROUP BY account_id
HAVING SUM(amount) > 10000
ORDER BY total DESC
"""),
    "Detect duplicate transactions (same account, amount, date)": ("sql", """
SELECT account_id, amount, txn_date, COUNT(*) AS n
FROM transactions
GROUP BY account_id, amount, txn_date
HAVING COUNT(*) > 1
ORDER BY COUNT(*) DESC, account_id ASC
"""),
    "Reconcile internal ledger against bank statement": ("python", """
def reconcile(internal, bank):
    a = {x["ref"]: x["amount"] for x in internal}
    b = {x["ref"]: x["amount"] for x in bank}
    matched, mismatch = [], []
    for ref in a:
        if ref in b:
            (matched if a[ref] == b[ref] else mismatch).append(ref)
    return {
        "matched": sorted(matched),
        "amount_mismatch": sorted(mismatch),
        "missing_in_bank": sorted(r for r in a if r not in b),
        "missing_in_internal": sorted(r for r in b if r not in a),
    }
"""),
    "Bug-fix: proration must round to cents, not whole dollars": ("python", """
def prorated_charge(monthly_fee, days_active, days_in_month):
    return round(monthly_fee / days_in_month * days_active, 2)
"""),
    "Feature: add a new top fee tier above 100000": ("python", """
def transaction_fee(amount):
    if amount <= 1000:
        return round(amount * 0.01, 2)
    elif amount <= 10000:
        return round(amount * 0.005, 2)
    elif amount <= 100000:
        return round(amount * 0.0025, 2)
    else:
        return round(amount * 0.001, 2)
"""),
    "Refactor nested conditionals to a clean mapping, behavior preserved": ("python", """
def settlement_state(s):
    return {0: "pending", 1: "cleared", 2: "failed"}.get(s, "unknown")
"""),
    "Implement place_limit_order with validation and correct client call": ("python", """
def place_limit_order(client, symbol, side, qty, limit_price):
    if side not in ("buy", "sell"):
        raise ValueError("side must be 'buy' or 'sell'")
    if isinstance(qty, bool) or not isinstance(qty, int) or qty <= 0:
        raise ValueError("qty must be a positive int")
    order = {"symbol": symbol, "side": side, "qty": qty,
             "limit_price": limit_price, "type": "limit"}
    return client.submit(order)
"""),
    "Half-away-from-zero rounding that survives binary float error": ("python", """
from decimal import Decimal, ROUND_HALF_UP
def round_half_up(x, ndigits):
    q = Decimal(1).scaleb(-ndigits)
    return float(Decimal(str(x)).quantize(q, rounding=ROUND_HALF_UP))
"""),
    "Running signed balance per account using a window function": ("sql", """
SELECT txn_date,
       SUM(CASE WHEN direction = 'debit' THEN amount ELSE -amount END)
           OVER (ORDER BY txn_date, txn_id) AS running_balance
FROM transactions
WHERE account_id = 1
ORDER BY txn_date, txn_id
"""),
    "Accounts with NO settled debit in 2025 (anti-join)": ("sql", """
SELECT a.account_id, a.name
FROM accounts a
WHERE a.account_id NOT IN (
    SELECT account_id FROM transactions
    WHERE direction = 'debit' AND status = 'settled'
      AND txn_date >= '2025-01-01' AND txn_date <= '2025-12-31'
)
ORDER BY a.account_id
"""),
    "Payment state machine with idempotency and invalid-transition errors": ("python", """
def apply_event(state, event):
    order = ['created', 'authorized', 'captured', 'settled']
    targets = {'authorize': 1, 'capture': 2, 'settle': 3}
    t = event.get('type')
    if t not in targets:
        raise ValueError(f"unknown event {t}")
    cur = order.index(state)
    tgt = targets[t]
    if tgt == cur + 1:
        return order[tgt]
    if tgt <= cur:
        return state
    raise ValueError(f"cannot {t} from {state}")
"""),
}


def fence(lang, code):
    return f"```{lang}\n{code.strip()}\n```"


def main():
    with open(os.path.join(ROOT, "tests", "tasks.yaml"), encoding="utf-8") as f:
        tasks = yaml.safe_load(f)

    checked = 0
    failures = 0
    skipped = []
    for t in tasks:
        desc = t["description"]
        ref = REFERENCE.get(desc)
        if not ref:
            skipped.append(desc)
            continue
        lang, code = ref
        ctx = {"vars": t["vars"]}
        grader = py_check if lang == "python" else sql_check
        out = fence("python" if lang == "python" else "sql", code)
        res = grader.get_assert(out, ctx)
        ok = res.get("pass")
        checked += 1
        if not ok:
            failures += 1
        print(f"[{'PASS' if ok else 'FAIL'}] {desc}\n       -> {res.get('reason')}")

    print(f"\n{checked} deterministic tasks checked, {failures} failed.")
    if skipped:
        print("Rubric-graded (no execution self-test): " + "; ".join(skipped))
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
