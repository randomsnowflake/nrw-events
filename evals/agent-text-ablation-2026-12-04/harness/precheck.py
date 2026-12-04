"""Every condition snapshot must pass the canonical gate before any agent touches it."""
import concurrent.futures as cf, shutil, sys
sys.path.insert(0, ".")
import ablate, grade
def check(job):
    task, cond = job
    repo = ablate.prepare(task, cond, "precheck")
    rc, out = grade.run([".venv/bin/python", "scripts/verify.py"], repo)
    shutil.rmtree(repo.parent)
    return task, cond, rc, out[-600:] if rc else ""
jobs = [(t, c) for t in ("t1", "t2") for c in sys.argv[1:]]
with cf.ThreadPoolExecutor(3) as ex:
    for r in ex.map(check, jobs):
        print(*r, flush=True)
