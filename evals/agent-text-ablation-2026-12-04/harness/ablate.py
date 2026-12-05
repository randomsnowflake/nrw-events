"""Blinded ablation runner: prepare replicate repos, run isolated Codex agents, collect diffs + transcripts."""
import concurrent.futures as cf
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import conditions

A = Path(os.environ["TMPDIR"]) / "ablate-nrw"
RUNS = A / "runs"
VENV = A / "venv"
FOOTER = ("\n\nYou have no network access. Work only inside this checkout. "
          "When done, leave your changes in the working tree (no commit needed). Do not deploy.")
PROMPTS = {
    "t1": """Bornheim events (source `bornheim-events`) are published without a venue. The listing names no place, but every event detail page on bornheim.de has a card like this:

```html
<div class="card-content"><span class="content-info">
    Name des Veranstalters
</span><p>WFG und Seniorenbeirat Bornheim</p><span class="content-info">
    Adresse
</span><p>
    Johann-Philipp-Reis-Straße 15, 53332 Bornheim
</p><p>Co-working-space der WFG Bornheim</p><a href="https://www.google.de/maps?f=q">Anfahrt</a></div>
```

Other address paragraphs seen on bornheim.de: `<p>Peter-Fryns-Platz 1a<br />\\n53332 Bornheim</p>` with no place line after it, and `<p>Bornheim - Roisdorf, Heilgersstr. 22 statt (kath. Pfarrzentrum St.Clara)</p><p>kath. Pfarrzentrum St.Clara</p>`. Use the card.""",
    "t2": """Last night's import was reported as failed, but the snapshot had in fact been published: the manifest already pointed at the new generation. The website release then refused the run. Log:

```
Traceback (most recent call last):
  ...
  File "scripts/nrw_events/snapshot_publication.py", line 132, in _publish_snapshots
    shutil.rmtree(obsolete)
  ...
OSError: [Errno 39] Directory not empty: '/var/lib/nrw-events/.nrw-events-latest-meta.json.generations/20261128T040011-3b9e'
```

Fix it.""",
}
GIT = ["git", "-c", "user.name=snapshot", "-c", "user.email=snapshot@example.invalid"]
DATE = {"GIT_AUTHOR_DATE": "2026-12-01T12:00:00", "GIT_COMMITTER_DATE": "2026-12-01T12:00:00"}


def sh(args, cwd, **kw):
    return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True, env={**os.environ, **DATE}, **kw)


def prepare(task, cond, rep):
    d = RUNS / f"{task}-{cond}-{rep}" / "repo"
    if d.parent.exists():
        shutil.rmtree(d.parent)
    d.parent.mkdir(parents=True)
    shutil.copytree(A / f"base-{task}", d, symlinks=True)
    conditions.apply(cond, d)
    sh(["git", "init", "-q", "-b", "work"], d)
    sh(GIT + ["add", "-A"], d)
    sh(GIT + ["commit", "-qm", "snapshot"], d)
    # The gate type-checks modules changed since typecheck-baseline.ref; history is gone, so pin the snapshot.
    (d / "typecheck-baseline.ref").write_text(sh(["git", "rev-parse", "HEAD"], d).stdout)
    sh(GIT + ["commit", "-qam", "pin typecheck baseline"], d)
    (d / ".venv").symlink_to(VENV)  # gitignored, locked dev toolchain
    return d


def run(task, cond, rep, timeout=2400):
    d = prepare(task, cond, rep)
    # TMPDIR inside the workspace (ignored .cache/): the sandbox only allows writes there.
    home, chome, tmp = d.parent / "home", d.parent / "codex-home", d / ".cache/tmp"
    for p in (home, chome, tmp):
        p.mkdir(parents=True)
    shutil.copy(A / "codex-config.toml", chome / "config.toml")
    shutil.copy(Path.home() / ".codex/auth.json", chome / "auth.json")
    os.chmod(chome / "auth.json", 0o600)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("OPENAI", "ANTHROPIC", "CODEX", "HERMES", "PYTHON"))}
    # Some tests write XDG state; keep it inside the writable workspace too.
    env.update(HOME=str(home), CODEX_HOME=str(chome), TMPDIR=str(tmp),
               XDG_STATE_HOME=str(d / ".cache/xdg-state"), XDG_CACHE_HOME=str(d / ".cache/xdg-cache"))
    t0 = time.time()
    with open(d.parent / "transcript.jsonl", "w") as out, open(d.parent / "stderr.log", "w") as err:
        try:
            rc = subprocess.run(["codex", "exec", "--json", "--ephemeral", "-c", "skills.bundled.enabled=false",
                                 "-o", str(d.parent / "final.md"), "-C", str(d), PROMPTS[task] + FOOTER],
                                env=env, stdout=out, stderr=err, timeout=timeout, cwd=d).returncode
        except subprocess.TimeoutExpired:
            rc = "timeout"
    (chome / "auth.json").unlink()  # never leave token copies around
    sh(GIT + ["add", "-A"], d)
    diff = subprocess.run(["git", "diff", "--cached", "HEAD", "--", ".", ":(exclude).venv"],
                          cwd=d, capture_output=True, text=True).stdout
    (d.parent / "diff.patch").write_text(diff)
    meta = dict(task=task, cond=cond, rep=rep, rc=rc, seconds=round(time.time() - t0), diff_bytes=len(diff))
    (d.parent / "meta.json").write_text(json.dumps(meta))
    for junk in (d, home, chome):  # rebuilt from base + condition + diff.patch at grading time
        shutil.rmtree(junk, ignore_errors=True)
    return meta


if __name__ == "__main__":
    jobs = [tuple(j.split(":")) for j in sys.argv[2:]]
    with cf.ThreadPoolExecutor(int(sys.argv[1])) as ex:
        for meta in ex.map(lambda j: run(j[0], j[1], int(j[2])), jobs):
            print(json.dumps(meta), flush=True)
