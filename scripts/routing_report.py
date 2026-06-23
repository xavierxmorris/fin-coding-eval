"""Turn a promptfoo results file into a model-routing decision.

Input:  data/results.json   (from: npx promptfoo@latest eval -o data/results.json)
Output: data/routing_report.md   - human-readable routing policy + pass/cost/latency
        data/routing_matrix.csv  - per (provider x category) pass-rate / cost / latency

Routing rule: for each task category, recommend the CHEAPEST provider (then
lowest latency) whose pass-rate meets PASS_THRESHOLD. That is the model+thinking
level you should route that category to.

Run:  python scripts/routing_report.py [path/to/results.json]
"""
import csv
import json
import os
import sys
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

# --- Routing decision parameters (override via env) --------------------------
# Route a category to a provider only when we are CONFIDENT it clears the bar:
# the Wilson 95% lower bound of its pass-rate must be >= TARGET_PASS_RATE, and
# we must have at least MIN_SAMPLES observations. Run `promptfoo eval --repeat N`
# to raise the sample count (n = tasks_in_category * N) and tighten the bound.
TARGET_PASS_RATE = float(os.environ.get("ROUTE_TARGET", "0.8"))
MIN_SAMPLES = int(os.environ.get("ROUTE_MIN_SAMPLES", "3"))
Z = 1.96  # 95% confidence


def wilson_lower(passes, n):
    """Wilson score interval lower bound for a binomial proportion."""
    if n == 0:
        return 0.0
    phat = passes / n
    z2 = Z * Z
    denom = 1 + z2 / n
    centre = phat + z2 / (2 * n)
    margin = Z * ((phat * (1 - phat) / n + z2 / (4 * n * n)) ** 0.5)
    return max(0.0, (centre - margin) / denom)


# Fallback per-MTok pricing (USD) if a row has no cost. VERIFY at anthropic.com/pricing.
PRICING = {  # label-substring: (input_per_mtok, output_per_mtok)
    "haiku": (1.0, 5.0),
    "sonnet": (3.0, 15.0),
    "opus": (5.0, 25.0),
}


def price_for(label):
    for key, p in PRICING.items():
        if key in label:
            return p
    return (0.0, 0.0)


def _results_array(data):
    r = data.get("results", data)
    if isinstance(r, dict):
        r = r.get("results", [])
    return r or []


def _meta(row, key, default=None):
    for holder in (row.get("testCase", {}), row, row.get("vars", {})):
        md = (holder or {}).get("metadata") if isinstance(holder, dict) else None
        if isinstance(md, dict) and key in md:
            return md[key]
    return default


def _label(row):
    prov = row.get("provider")
    if isinstance(prov, dict):
        return prov.get("label") or prov.get("id") or "unknown"
    return str(prov or "unknown")


def _cost(row):
    c = row.get("cost")
    if isinstance(c, (int, float)) and c > 0:
        return float(c)
    tu = (row.get("response") or {}).get("tokenUsage") or row.get("tokenUsage") or {}
    pin, pout = price_for(_label(row))
    return (tu.get("prompt", 0) / 1e6) * pin + (tu.get("completion", 0) / 1e6) * pout


def _passed(row):
    if "success" in row:
        return bool(row["success"])
    return float(row.get("score", 0)) >= 1.0


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "data", "results.json")
    if not os.path.exists(path):
        sys.exit(f"Results file not found: {path}\nRun: npx promptfoo@latest eval -o data/results.json")

    with open(path, encoding="utf-8") as f:
        rows = _results_array(json.load(f))
    if not rows:
        sys.exit("No results found in file.")

    # agg[(provider, category)] = {n, passes, cost, latency}
    agg = defaultdict(lambda: {"n": 0, "passes": 0, "cost": 0.0, "latency": 0.0})
    prov_total = defaultdict(lambda: {"n": 0, "passes": 0, "cost": 0.0, "latency": 0.0})
    categories, providers = set(), set()

    for row in rows:
        label = _label(row)
        cat = _meta(row, "category", "uncategorized")
        providers.add(label)
        categories.add(cat)
        a = agg[(label, cat)]
        a["n"] += 1
        a["passes"] += 1 if _passed(row) else 0
        a["cost"] += _cost(row)
        a["latency"] += float(row.get("latencyMs", 0))
        p = prov_total[label]
        p["n"] += 1
        p["passes"] += 1 if _passed(row) else 0
        p["cost"] += _cost(row)
        p["latency"] += float(row.get("latencyMs", 0))

    categories = sorted(categories)
    providers = sorted(providers)

    # ---- routing recommendation per category ----
    # Route to the cheapest (then fastest) provider we are CONFIDENT about:
    # enough samples AND Wilson lower bound >= target pass-rate.
    routing = {}
    for cat in categories:
        candidates = []
        for prov in providers:
            a = agg.get((prov, cat))
            if not a or a["n"] == 0:
                continue
            rate = a["passes"] / a["n"]
            lb = wilson_lower(a["passes"], a["n"])
            avg_cost = a["cost"] / a["n"]
            avg_lat = a["latency"] / a["n"]
            if a["n"] >= MIN_SAMPLES and lb >= TARGET_PASS_RATE:
                candidates.append((avg_cost, avg_lat, prov, rate, lb))
        candidates.sort()
        routing[cat] = candidates[0] if candidates else None

    underpowered = any(
        (agg.get((prov, cat), {}).get("n", 0) or 0) < MIN_SAMPLES
        for cat in categories for prov in providers
        if agg.get((prov, cat))
    )

    # ---- write CSV ----
    csv_path = os.path.join(ROOT, "data", "routing_matrix.csv")
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["provider", "category", "n", "passes", "pass_rate",
                    "wilson_lower_95", "avg_cost_usd", "avg_latency_ms"])
        for prov in providers:
            for cat in categories:
                a = agg.get((prov, cat))
                if not a or a["n"] == 0:
                    continue
                w.writerow([prov, cat, a["n"], a["passes"], round(a["passes"] / a["n"], 3),
                            round(wilson_lower(a["passes"], a["n"]), 3),
                            round(a["cost"] / a["n"], 6), round(a["latency"] / a["n"], 1)])

    # ---- write Markdown ----
    md = []
    md.append("# Model routing report\n")
    md.append(f"_Routing rule: cheapest provider with **n >= {MIN_SAMPLES}** samples and "
              f"**Wilson 95% lower bound >= {TARGET_PASS_RATE:.0%}** pass-rate._\n")
    if underpowered:
        md.append("> ⚠️ Some provider/category cells have fewer than "
                  f"{MIN_SAMPLES} samples. Re-run with `promptfoo eval --repeat N` "
                  "(n = tasks_in_category × N) before trusting these routes.\n")

    md.append("## Recommended routing policy\n")
    md.append("| Task category | Route to (cheapest confident) | Pass rate | 95% LB | Avg cost (USD) | Avg latency (ms) |")
    md.append("|---|---|---|---|---|---|")
    for cat in categories:
        r = routing[cat]
        if r:
            avg_cost, avg_lat, prov, rate, lb = r
            md.append(f"| {cat} | **{prov}** | {rate:.0%} | {lb:.0%} | {avg_cost:.6f} | {avg_lat:.0f} |")
        else:
            md.append(f"| {cat} | _no provider met the confidence bar_ | - | - | - | - |")
    md.append("")

    md.append("## Pass-rate matrix (provider x category)\n")
    md.append("| provider | " + " | ".join(categories) + " | overall |")
    md.append("|" + "---|" * (len(categories) + 2))
    for prov in providers:
        cells = []
        for cat in categories:
            a = agg.get((prov, cat))
            cells.append(f"{a['passes']}/{a['n']}" if a and a["n"] else "-")
        p = prov_total[prov]
        overall = f"{p['passes']}/{p['n']} ({p['passes']/p['n']:.0%})" if p["n"] else "-"
        md.append(f"| {prov} | " + " | ".join(cells) + f" | {overall} |")
    md.append("")

    md.append("## Cost & latency per provider (totals across all tasks)\n")
    md.append("| provider | tasks | passes | total cost (USD) | avg latency (ms) |")
    md.append("|---|---|---|---|---|")
    for prov in providers:
        p = prov_total[prov]
        md.append(f"| {prov} | {p['n']} | {p['passes']} | {p['cost']:.5f} | "
                  f"{(p['latency']/p['n'] if p['n'] else 0):.0f} |")
    md.append("")

    md_path = os.path.join(ROOT, "data", "routing_report.md")
    with open(md_path, "w", encoding="utf-8") as f:
        f.write("\n".join(md))

    print(f"Wrote {md_path}")
    print(f"Wrote {csv_path}\n")
    print("\n".join(md))


if __name__ == "__main__":
    main()
