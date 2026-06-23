# Financial-services coding model-routing eval

Pick the **cheapest Claude model + thinking budget that reliably passes each
category of coding task** — so you route Haiku / Sonnet / Opus (and the right
thinking level) per task type instead of paying for Opus on everything.

This is a [promptfoo](https://www.promptfoo.dev) project. It runs a
**3 models × 3 thinking levels = 9-provider matrix** over a set of synthetic
financial-services coding tasks, grades them (mostly by **executing the code**),
and produces a **routing policy** with pass-rate, cost, and latency per category.

> **Why not τ-bench / SWE-bench directly?** τ-bench tests customer-service tool
> agents (not coding). SWE-bench/Aider are great *general* coding signals but
> contain none of your internal financial tasks. Routing decisions need tasks
> shaped like *your* work with deterministic checks — that's what this is.

---

## What's in the matrix

9 providers = 3 models × 3 thinking levels. **Thinking is controlled differently
per model** (verified against promptfoo's source — this is easy to get wrong):

| Model | Level 1 | Level 2 | Level 3 | Control |
|---|---|---|---|---|
| **claude-haiku-4-5** | no thinking | ~4k budget | ~16k budget | `budget_tokens` (+ `temperature: 1`) |
| **claude-sonnet-4-6** | no thinking | ~4k budget | ~16k budget | `budget_tokens` (+ `temperature: 1`) |
| **claude-opus-4-8** | no thinking | adaptive | adaptive + `effort: high` | adaptive; **budget ignored**, temperature omitted |

> **Why Opus is different:** promptfoo converts any enabled thinking on Opus
> 4.7/4.8 to **adaptive** (manual `budget_tokens` is dropped) and **omits**
> `temperature`/`top_p`/`top_k` (pinning them returns HTTP 400). So an Opus
> "4k vs 16k budget" sweep would be two identical runs — instead Opus uses
> off / adaptive / adaptive+high-effort. Don't read Opus rows as token budgets.

All thinking providers set `showThinking: false` so the grader sees only the
final answer (thinking prose can't contaminate code extraction). The 16k
variants stream (`max_tokens` > 21333).

Edit `promptfooconfig.yaml` to change models or thinking levels.

## Task set (`tests/tasks.yaml`)

16 synthetic tasks across 9 categories, in Python / SQL / C#:

| Category | Tasks | Grading |
|---|---|---|
| business-rule | amortization, Luhn, **decimal-rounding trap**, **idempotent state machine** | **exec** (Py) |
| text-to-SQL | settled-debit totals, duplicate detection, **running-balance window fn**, **anti-join NULL trap** | **exec** (SQLite) |
| data-analytics | ledger reconciliation | **exec** (Py) |
| bug-fix | proration rounding | **exec** (Py) |
| feature-add | new fee tier | **exec** (Py) |
| refactor | nested-if → mapping | **exec** (Py) |
| api-integration | `place_limit_order` w/ fake client | **exec** (Py) |
| test-writing | pytest for `monthly_payment` | rubric + structural |
| business-rule-cs / feature-add-cs | C# MonthlyPayment + validation | rubric (isolated) |

**13 of 16 tasks are graded by execution** (deterministic, gold standard). The
4 "hard" tasks (bold) exist to **separate models** — if even haiku-nothink
passed everything, the eval would just say "route everything to Haiku" and teach
you nothing. C# and test-writing are in **their own categories** so their
rubric/LLM-judged noise can't corrupt the deterministic categories' routing.

> **Sample size:** main categories have 2–4 tasks. For trustworthy routing, add
> 3–5 *real* (sanitized) tasks per category and run with `--repeat` (below).

## How grading works

- **Python** (`assertions/py_check.py`): extracts the **last** fenced code block
  (so a thinking model's draft isn't graded), runs it plus the task's hidden unit
  tests in an isolated, timeout-guarded subprocess, with a completion sentinel so
  a `sys.exit(0)` can't skip the checks. UTF-8 decoding with `errors=replace`.
- **SQL** (`assertions/sql_check.py`): runs the model's statement(s) against an
  in-memory SQLite seeded per task (executing sequentially, grading the last
  result set), compares rows with **float tolerance**, and aborts runaway queries
  via a progress handler.
- **Rubric**: a fixed, OAuth-authed grader (Sonnet 4.6, thinking off) scores
  quality; gating only for the isolated C#/test-writing categories.

---

## Run it

Prereqs: Node + a global `promptfoo` (`npm i -g promptfoo`), Python 3.11+
(graders), and a logged-in Claude Code session (`claude /login`) — the config
uses `apiKeyRequired: false` to reuse it.

```powershell
# 0) sanity-check tasks are solvable + expected values correct (no API spend)
python scripts\selftest_tasks.py

# 1) run the full 9-provider matrix WITH REPEATS (thinking runs at temperature 1,
#    so repeats are needed for a stable, confident pass-rate)
promptfoo eval --repeat 8 -o data\results.json

# 2) browse interactively
promptfoo view

# 3) generate the routing policy
python scripts\routing_report.py
#    -> data\routing_report.md  +  data\routing_matrix.csv
```

Cheap first smoke run (one provider, 3 tasks) to confirm the loop end-to-end:

```powershell
promptfoo eval --filter-providers haiku-nothink --filter-first-n 3 -o data\results.json
```

## Reading the output

`data/routing_report.md` gives you:
- **Recommended routing policy** — the **cheapest** provider the data is
  *confident* about for each category: at least `ROUTE_MIN_SAMPLES` (default 3)
  samples **and** a **Wilson 95% lower bound** ≥ `ROUTE_TARGET` (default 0.8).
- **Pass-rate matrix** — provider × category (passes/n), with Wilson LB in the CSV.
- **Cost & latency per provider**.

> **Why a confidence bound, not raw pass-rate?** A single 1/1 or even 10/10 is
> not enough to claim a model "reliably" handles a category. The Wilson lower
> bound demands real evidence — so a category may show *"no provider met the
> confidence bar"* until you run more repeats. That's the methodology working,
> not a bug. Tune via env vars:

```powershell
$env:ROUTE_TARGET="0.8"; $env:ROUTE_MIN_SAMPLES="5"; python scripts\routing_report.py
```

Typical decision: route trivial categories (bug-fix, refactor) to **haiku-nothink**,
mid categories to **sonnet** (no/low thinking), and only the categories where
cheaper models fail to **opus** or higher thinking. Let the data decide — don't
assume.

---

## ⚠️ Data governance (read before using real code)

This config calls models via your **personal Claude Code session**, which sends
prompts to Anthropic. **Do not put real internal financial-services code or data
into the tasks on that path.** Options:

- Keep tasks **synthetic/sanitized** (as shipped here), or
- Switch the providers to an **approved enterprise endpoint with a DPA** —
  promptfoo supports the same models on **AWS Bedrock**, **Azure AI Foundry**, and
  **GCP Vertex** (swap the `id:` prefixes; see promptfoo provider docs).

## Customizing for your work

1. Replace the tasks in `tests/tasks.yaml` with sanitized versions of *your*
   real tickets — keep a deterministic check for each (unit test / expected SQL).
2. Add a difficulty mix; the more tasks per category, the more trustworthy the
   routing decision.
3. Re-run steps 0–3.

## Upgrading C# to execution-based grading

`dotnet` is available on this machine, so C# can be graded deterministically:
write an `assertions/csharp_check.py` that drops the extracted method into a
temp `dotnet` project with an xUnit test and runs `dotnet test`, returning the
same `{pass, score, reason}` shape. Until then C# uses `llm-rubric`.

## Verify pricing

The `$` figures depend on the `inputCost`/`outputCost` placeholders in
`promptfooconfig.yaml`. Confirm current per-MTok prices at
<https://www.anthropic.com/pricing> and update both the config and the `PRICING`
dict in `scripts/routing_report.py`.

## Files

```
promptfooconfig.yaml      # 9-provider matrix, prompts, grading defaults
prompts/coding.json       # system+user chat template
tests/tasks.yaml          # 16 synthetic tasks + hidden checks
assertions/py_check.py    # Python execution grader (last-block, sentinel, utf-8)
assertions/sql_check.py   # SQL (SQLite) execution grader (multi-stmt, tolerance, guard)
scripts/selftest_tasks.py # offline sanity check (reference solutions, no API)
scripts/routing_report.py # results.json -> routing policy w/ Wilson CI (md + csv)
data/                     # results.json + generated reports
```
