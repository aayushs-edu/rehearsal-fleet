"""Fork runner: copy base.rl -> apply plan + perturbation -> propagate -> score -> delete.

One task per fork, in a spawn-pool worker (the default fork start method hangs with relate-db).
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


def _init(world):
    global _WORLD
    _WORLD = world
    # Ctrl+C is the parent's job; a worker killed mid-task would leave the pool waiting forever.
    signal.signal(signal.SIGINT, signal.SIG_IGN)


def run_fork(task):
    fork_id, the_plan, seed, base, tmpdir = task
    t0 = time.perf_counter()
    path = os.path.join(tmpdir, f"fork_{fork_id:04d}.rl")
    shutil.copy(base, path)
    db = relate.connect(path)
    try:
        events = perturb.draw(fork_id, seed, _WORLD)
        plans.apply(db, the_plan)
        perturb.apply(db, events)
        result = score.score(db)
    finally:
        del db
        os.remove(path)
    result.update(id=fork_id, file=os.path.basename(path), events=[e["text"] for e in events],
                  kinds=[e["kind"] for e in events], ms=round((time.perf_counter() - t0) * 1000))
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
        self.pool = mp.get_context("spawn").Pool(self.procs, initializer=_init, initargs=(self.world,))

    def rehearse(self, the_plan, n=200, seed=DEFAULT_SEED):
        """Yield fork results as they finish (for the live grid)."""
        tasks = [(i, the_plan, seed, self.base, self.tmp) for i in range(n)]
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
