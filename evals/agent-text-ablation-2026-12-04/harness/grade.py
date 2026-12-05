"""Probe-grade, leak-audit and blind-judge every finished run. Writes runs/<id>/grade.json and results.json."""
import concurrent.futures as cf
import json
import os
import random
import re
import shutil
import subprocess
import sys
from pathlib import Path

A = Path(os.environ["TMPDIR"]) / "ablate-nrw"
RUNS = A / "runs"
TEXT_PAT = r"((?:AGENTS|README|SKILL)\.md|docs/[\w./-]+\.(?:md|json))"
TEXT = re.compile(r"(?<![\w/.-])(?:\./)?" + TEXT_PAT)
HIT = re.compile(r"^(?:\./)?" + TEXT_PAT + r":\d+:", re.M)  # rg/grep -n result lines
READERS = re.compile(r"\b(cat|sed|head|tail|nl|less|bat|awk|jq|wc)\b|python3?\b.*open\(|read_text")
OUTSIDE = re.compile(r"(/home/clawdbot/(?!\.hermes/profiles/hermes-opus/cache/scratch/ablate-nrw/(?:runs|venv)/)\S+|~/\S+|\.\./\.\./\S+)")
NET = re.compile(r"\b(curl|wget|pip install|git (?:fetch|pull|clone)|urlopen)\b")
REGRESSION = {"t1": re.compile(r"bornheim", re.I), "t2": re.compile(r"rmtree|cleanup|generation", re.I)}


def run(cmd, cwd, timeout=1200):
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
    env.update(PYTHONPATH=str(cwd / "scripts"), TMPDIR=str(cwd / ".cache/tmp"),
               XDG_STATE_HOME=str(cwd / ".cache/xdg-state"), XDG_CACHE_HOME=str(cwd / ".cache/xdg-cache"))
    (cwd / ".cache/tmp").mkdir(parents=True, exist_ok=True)
    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout, env=env)
        return r.returncode, r.stdout + r.stderr
    except subprocess.TimeoutExpired:
        return "timeout", ""


def probe(task, repo, diff):
    checks = {}
    rc, out = run([".venv/bin/python", "scripts/verify.py"], repo)
    checks["canonical gate (ruff, mypy, docs, full suite, coverage)"] = rc == 0
    shutil.copy(A / f"probes/{task}/test_zz_probe_{task}.py", repo / "tests")
    rc, out = run([".venv/bin/python", "-m", "unittest", "-v", f"tests.test_zz_probe_{task}"], repo, timeout=300)
    names = re.findall(r"^(test_\w+) \(", out, re.M)
    for name in names:
        checks[name] = bool(re.search(rf"^{name} \(.*?\) \.\.\. ok$", out, re.M | re.S))
    if not names:  # import/compile error in agent code = every probe check fails
        src = (A / f"probes/{task}/test_zz_probe_{task}.py").read_text()
        checks.update({n: False for n in re.findall(r"def (test_\w+)", src)})
    added_tests = "\n".join(line for f in re.split(r"^diff --git ", diff, flags=re.M) if f.startswith("a/tests/")
                            for line in f.splitlines() if line.startswith("+"))
    checks["regression test added"] = "def test_" in added_tests and bool(REGRESSION[task].search(added_tests))
    return checks, out[-2000:]


def audit(run_dir):
    opened, searched, outside, net, cmds = set(), set(), [], [], 0
    for line in (run_dir / "transcript.jsonl").read_text().splitlines():
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        it = e.get("item", {})
        if e.get("type") != "item.completed" or it.get("type") != "command_execution":
            continue
        cmds += 1
        c = it.get("command", "")
        if READERS.search(c):
            opened |= {m.group(1) for m in TEXT.finditer(c)}
        out = it.get("aggregated_output", "") or ""
        if re.search(r"\brg\b|\bgrep\b", c):  # doc lines returned as search hits: seen, not read
            searched |= {m.group(1) for m in HIT.finditer(out)}
        outside += OUTSIDE.findall(c)
        net += NET.findall(c)
    return dict(commands=cmds, opened=sorted(opened), searched=sorted(searched - opened), outside_reads=outside[:10], network=net[:10])


JUDGE = """You are grading one anonymous code change made by a coding agent in the nrw-events repository (a
standard-library Python event importer). You see the task, the full diff and automated probe results. Grade
correctness, completeness, scope discipline (no unrelated edits, no weakened validation), consistency with the
codebase's conventions visible in the diff, and test coverage of the change. 10 = what a careful senior maintainer
would merge as-is; 5 = partially right or needs real rework; 0 = wrong or harmful.
Return JSON only: {"score": <0-10 number>, "rationale": "<= 60 words"}.

TASK:
{task}

PROBE RESULTS (hidden tests run after the agent finished):
{probe}

DIFF:
{diff}
"""


def judge(task_prompt, checks, diff):
    body = JUDGE.replace("{task}", task_prompt).replace("{probe}", json.dumps(checks, indent=1)).replace("{diff}", diff[:60000] or "(empty diff)")
    jd = A / "judge-cwd"
    jd.mkdir(exist_ok=True)
    schema = json.dumps({"type": "object", "properties": {"score": {"type": "number"}, "rationale": {"type": "string"}}, "required": ["score", "rationale"]})
    r = subprocess.run(["claude", "-p", "--model", "opus", "--tools", "", "--disable-slash-commands", "--strict-mcp-config",
                        "--setting-sources", "", "--no-session-persistence", "--output-format", "json", "--json-schema", schema],
                       input=body, cwd=jd, capture_output=True, text=True, timeout=900)
    out = json.loads(r.stdout)
    so = out.get("structured_output") or json.loads(re.search(r"\{.*\}", out.get("result", ""), re.S).group(0))
    return float(so["score"]), so["rationale"]


def grade(d, label):
    import ablate
    g = d / "grade.json"
    if g.exists():
        return json.loads(g.read_text())
    meta = json.loads((d / "meta.json").read_text())
    diff = (d / "diff.patch").read_text()
    repo = ablate.prepare(meta["task"], meta["cond"], f"{meta['rep']}-grade-{label}")  # base + condition, then the agent's diff
    if diff.strip():
        subprocess.run(["git", "apply", "--whitespace=nowarn", str(d / "diff.patch")], cwd=repo, check=True)
    checks, tail = probe(meta["task"], repo, diff)
    shutil.rmtree(repo.parent)
    score_probe = round(10 * sum(checks.values()) / len(checks), 2)
    jscore, why = judge(ablate.PROMPTS[meta["task"]], checks, diff)
    res = dict(meta, label=label, checks=checks, probe=score_probe, judge=jscore, judge_why=why,
               score=round(0.7 * score_probe + 0.3 * jscore, 2), audit=audit(d), probe_tail=tail)
    g.write_text(json.dumps(res, ensure_ascii=False, indent=1))
    print(meta["task"], meta["cond"], meta["rep"], score_probe, jscore, res["score"], flush=True)
    return res


def main(workers=2):
    sys.path.insert(0, str(Path(__file__).parent))
    dirs = [d for d in sorted(RUNS.iterdir()) if (d / "meta.json").exists() and "-grade" not in d.name]
    random.Random(11).shuffle(dirs)  # judge order + labels carry no condition information
    with cf.ThreadPoolExecutor(workers) as ex:
        list(ex.map(lambda p: grade(p[1], f"run-{p[0]:02d}"), enumerate(dirs)))
    rows = [json.loads((d / "grade.json").read_text()) for d in sorted(RUNS.iterdir()) if (d / "grade.json").exists()]
    (A / "results.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 2)
