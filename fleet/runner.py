"""Fork runner. Every rehearsal world is a branch of base.rl, at two levels.

Each spawn-pool worker copies base.rl once into a store of its own (a branch is a file, so workers
never share a writer). Each world it is handed then runs as a transaction on that store: apply the
plan and the world's disruptions, propagate, score, roll back. Rolling back is about 4x cheaper than
copying, opening and deleting a file per world (python -m fleet.bench_branching gives identical
verdicts both ways), and any single world can still be written out as its own .rl file with
export_world().

Workers use the spawn start method: the default fork start method hangs with relate-db.
"""
import collections
import multiprocessing as mp
import os
import pathlib
import shutil
import signal
import tempfile
import time

import relate

from fleet import perturb, plan as plans, score

ROOT = pathlib.Path(__file__).resolve().parent.parent
BASE = ROOT / "world" / "base.rl"
DEFAULT_SEED = 7

_WORLD = None  # per-worker copy of the static world snapshot
_STORE = None  # this worker's branch of base.rl: (base, tmpdir, path, connection)


def snapshot(base=BASE):
    """Read the static facts perturbations and economics need, once, in the parent.

    Reads a temporary copy: opening a .rl file rewrites it even for reads, and the
    committed base.rl must stay byte-identical.
    """
    tmp = tempfile.mkdtemp(prefix="rf-snapshot-")
    copy = os.path.join(tmp, "base.rl")
    shutil.copy(base, copy)
    db = relate.connect(copy)
    parts = {r["mpn"]: dict(r) for r in db.execute(
        """MATCH (p:Part) OPTIONAL MATCH (d:Distributor)-[o:OFFERS]->(p)
           RETURN p.mpn AS mpn, p.manufacturer AS mfr, p.category AS category, p.unit_cost AS unit_cost,
                  p.on_hand AS on_hand, p.need AS need, collect(d.name) AS offers""")}
    for p in parts.values():
        p["annual_spend"] = max(p["need"] - p["on_hand"], 0) * p["unit_cost"] * plans.ANNUAL
    dists = {r["name"]: {"overhead": r["overhead"], "spend": 0.0} for r in db.execute(
        "MATCH (d:Distributor) RETURN d.name AS name, d.overhead AS overhead")}
    for p in parts.values():
        for d in p["offers"]:
            dists[d]["spend"] += p["annual_spend"] / len(p["offers"])
    mfrs = {r["name"]: {"country": r["country"], "parts": r["n"]} for r in db.execute(
        "MATCH (m:Manufacturer)-[:MAKES]->(p) RETURN m.name AS name, m.country AS country, count(p) AS n")}
    customers = [dict(r) for r in db.execute("MATCH (c:Customer) RETURN c.id AS id, c.name AS name, c.tier AS tier ORDER BY c.id")]
    boards = [dict(r) for r in db.execute("MATCH (b:Board) RETURN b.name AS name, b.price AS price ORDER BY b.name")]
    counts = {"nodes": next(iter(db.execute("MATCH (n) RETURN count(n) AS c")))["c"],
              "edges": next(iter(db.execute("MATCH ()-[r]->() RETURN count(r) AS c")))["c"],
              "orders": next(iter(db.execute("MATCH (o:Order) RETURN count(o) AS c")))["c"]}
    del db
    shutil.rmtree(tmp, ignore_errors=True)
    return {"parts": parts, "distributors": dists, "manufacturers": mfrs, "customers": customers, "boards": boards,
            "counts": counts, "bytes": os.path.getsize(base)}


def _open_branch(base, tmpdir):
    path = os.path.join(tmpdir, f"worker_{os.getpid()}.rl")
    shutil.copy(base, path)
    db = relate.connect(path)
    db.autocommit = False  # every world is one transaction, rolled back when it has been scored
    return base, tmpdir, path, db


def _init(world, base, tmpdir):
    global _WORLD, _STORE
    _WORLD = world
    # Ctrl+C is the parent's job; a worker killed mid-task would leave the pool waiting forever.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    _STORE = _open_branch(base, tmpdir)


def run_fork(task):
    global _STORE
    fork_id, the_plan, seed = task
    t0 = time.perf_counter()
    base, tmpdir, path, db = _STORE
    events = perturb.draw(fork_id, seed, _WORLD)
    try:
        plans.apply(db, the_plan)
        perturb.apply(db, events)
        result = score.score(db)
    finally:
        try:
            db.rollback()
        except Exception:
            # A branch that cannot be rolled back is replaced, so no world ever sees another's writes.
            _STORE = None
            del db
            _STORE = _open_branch(base, tmpdir)
    result.update(id=fork_id, store=os.path.basename(path), events=[e["text"] for e in events],
                  kinds=[e["kind"] for e in events], ms=round((time.perf_counter() - t0) * 1000, 1))
    return result


def export_world(the_plan, fork_id, out, seed=DEFAULT_SEED, world=None, base=BASE):
    """Write one rehearsal world to its own .rl file: the same plan and disruptions, committed.

    Worlds are pure functions of (plan, fork id, seed), so any world from a run, red or green,
    can be materialized afterwards and opened with relate.connect.
    """
    world = world or snapshot(base)
    shutil.copy(base, out)
    db = relate.connect(str(out))
    events = perturb.draw(fork_id, seed, world)
    plans.apply(db, the_plan)
    perturb.apply(db, events)
    result = score.score(db)
    del db
    result.update(id=fork_id, events=[e["text"] for e in events], file=str(out))
    return result


def check_today(the_plan, base=BASE):
    """The baseline the fleet is compared with: apply the plan to one copy of today's world, no disruption, and score it."""
    tmp = tempfile.mkdtemp(prefix="rf-today-")
    path = os.path.join(tmp, "today.rl")
    shutil.copy(base, path)
    try:
        db = relate.connect(path)
        plans.apply(db, the_plan)
        result = score.score(db)
        del db
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return result


class Fleet:
    """A warm worker pool. Reused across rehearsal rounds so only the first round pays process start-up."""

    def __init__(self, procs=None, base=BASE):
        self.base = str(base)
        self.world = snapshot(base)
        self.procs = procs or min(12, os.cpu_count() or 4)
        self.tmp = tempfile.mkdtemp(prefix="rehearsal-fleet-")
        self.pool = mp.get_context("spawn").Pool(self.procs, initializer=_init, initargs=(self.world, self.base, self.tmp))

    def rehearse(self, the_plan, n=200, seed=DEFAULT_SEED):
        """Yield fork results as they finish (for the live grid)."""
        tasks = [(i, the_plan, seed) for i in range(n)]
        yield from self.pool.imap_unordered(run_fork, tasks)

    def run(self, the_plan, n=200, seed=DEFAULT_SEED):
        t0 = time.perf_counter()
        results = sorted(self.rehearse(the_plan, n, seed), key=lambda r: r["id"])
        return results, time.perf_counter() - t0

    def close(self, terminate=False):
        if terminate:
            self.pool.terminate()
        else:
            self.pool.close()
        self.pool.join()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, *exc):
        self.close(terminate=exc_type is not None)


def summarize(results):
    red = [r for r in results if not r["ok"]]
    parts = collections.Counter(r["explanation"]["part"] for r in red)
    return {"forks": len(results), "red": len(red), "missed_value": round(sum(r["missed_value"] for r in red)),
            "top_parts": parts.most_common(10)}
