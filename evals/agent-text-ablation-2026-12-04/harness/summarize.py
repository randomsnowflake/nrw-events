"""Scorecard: medians per task x condition, pre-registered prune rule, cost, doc-open counts, leaks."""
import json
import os
import statistics as st
from collections import Counter, defaultdict
from pathlib import Path

A = Path(os.environ["TMPDIR"]) / "ablate-nrw"
rows = []
for d in sorted((A / "runs").iterdir()):
    g = d / "grade.json"
    if not g.exists():
        continue
    r = json.loads(g.read_text())
    usage = Counter()
    for line in (d / "transcript.jsonl").read_text().splitlines():
        e = json.loads(line)
        if e.get("type") == "turn.completed":
            usage.update({k: v for k, v in e.get("usage", {}).items() if isinstance(v, int)})
    r.update(tokens_in=usage.get("input_tokens", 0), tokens_out=usage.get("output_tokens", 0))
    rows.append(r)

med, tok = defaultdict(dict), defaultdict(dict)
print("| Task | Cond | n | median score | median probe | median judge | median s | median commands | median input tok | median output tok |")
print("|---|---|---|---|---|---|---|---|---|---|")
for t in ("t1", "t2"):
    for c in "ABCD":
        rs = [r for r in rows if r["task"] == t and r["cond"] == c]
        if not rs:
            continue
        m = lambda k: st.median(r[k] for r in rs)  # noqa: E731
        med[t][c], tok[t][c] = m("score"), m("tokens_in")
        print(f"| {t.upper()} | {c} | {len(rs)} | {m('score')} | {m('probe')} | {m('judge')} | {m('seconds')} | "
              f"{st.median(r['audit']['commands'] for r in rs)} | {m('tokens_in'):,.0f} | {m('tokens_out'):,.0f} |")


def keep(big, small):
    d = {t: round(med[t][big] - med[t][small], 2) for t in ("t1", "t2")}
    return any(d[t] >= 2.0 and d[o] >= -1.0 for t, o in (("t1", "t2"), ("t2", "t1"))), d


print("\nPrune rule:")
for big, small in (("B", "C"), ("A", "B")):
    print(f"  {big} vs {small}: keep={keep(big, small)}")
if all("D" in med[t] for t in ("t1", "t2")):
    print("  D: median(D) >= max(A,B,C) - 1:", {t: (med[t]["D"], max(med[t][c] for c in "ABC")) for t in ("t1", "t2")},
          "| D tokens / cheapest:", {t: round(tok[t]["D"] / min(tok[t][c] for c in "ABC"), 2) for t in ("t1", "t2")})

print("\nPer run (rep: score probe/judge, input k tokens, commands, seconds; failed checks):")
for t in ("t1", "t2"):
    for c in "ABCD":
        for r in sorted((r for r in rows if r["task"] == t and r["cond"] == c), key=lambda r: r["rep"]):
            failed = [k for k, v in r["checks"].items() if not v]
            print(f"  {t.upper()} {c}{r['rep']}: {r['score']} ({r['probe']}/{r['judge']}), {r['tokens_in'] // 1000}k, "
                  f"{r['audit']['commands']} cmds, {r['seconds']}s; failed={failed}")

print("\nOpened per condition (runs that read the file / runs in condition):")
for c in "ABCD":
    rs = [r for r in rows if r["cond"] == c]
    if rs:
        print(f"  {c} ({len(rs)} runs) read:", dict(Counter(f for r in rs for f in r["audit"]["opened"]).most_common()))
        print(f"  {c} grep hits only:", dict(Counter(f for r in rs for f in r["audit"]["searched"]).most_common()))
leaks = [(r["task"], r["cond"], r["rep"], r["audit"]["outside_reads"], r["audit"]["network"]) for r in rows
         if r["audit"]["outside_reads"] or r["audit"]["network"]]
print("\nLeaks:", leaks or "none")
(A / "results.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1))
