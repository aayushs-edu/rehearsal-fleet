"""Two ways to branch a Relate world, measured on the same 200 rehearsal worlds.

    python -m fleet.bench_branching          # prints a markdown table for the README

file per fork:      copy base.rl, open it, apply the plan and disruptions, score, close, delete
rollback per fork:  open one copy once, then per fork apply, score, and roll the transaction back (what the fleet does)

Both are run serially in one process and in parallel across worker processes (for rollback, each
worker opens its own copy once, since one store takes one writer at a time). The verdicts must match.
"""
import multiprocessing as mp
import os
import platform
import shutil
import signal
import tempfile
import time

import relate

from fleet import perturb, plan as plans, score
from fleet.runner import BASE, DEFAULT_SEED, snapshot
from fleet.tune import naive_plan

_W = {}


def _file_fork(i, the_plan, seed, world, tmp):
    path = os.path.join(tmp, f"fork_{i:04d}.rl")
    shutil.copy(BASE, path)
    db = relate.connect(path)
    try:
        plans.apply(db, the_plan)
        perturb.apply(db, perturb.draw(i, seed, world))
        return score.score(db)["ok"]
    finally:
        del db
        os.remove(path)


def _rollback_fork(db, i, the_plan, seed, world):
    try:
        plans.apply(db, the_plan)
        perturb.apply(db, perturb.draw(i, seed, world))
        return score.score(db)["ok"]
    finally:
        db.rollback()


def _open_store(tmp):
    path = os.path.join(tmp, f"store_{os.getpid()}.rl")
    shutil.copy(BASE, path)
    db = relate.connect(path)
    db.autocommit = False
    return db


def serial(world, the_plan, n, seed):
    tmp = tempfile.mkdtemp(prefix="rf-branch-")
    try:
        t = time.perf_counter()
        a = [_file_fork(i, the_plan, seed, world, tmp) for i in range(n)]
        t_file = time.perf_counter() - t
        t = time.perf_counter()
        db = _open_store(tmp)
        b = [_rollback_fork(db, i, the_plan, seed, world) for i in range(n)]
        del db
        t_roll = time.perf_counter() - t
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return a, t_file, b, t_roll


def _init_worker(world, the_plan, seed, tmp, rollback):
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    _W.update(world=world, plan=the_plan, seed=seed, tmp=tmp, db=_open_store(tmp) if rollback else None)


def _rollback_task(i):
    return i, _rollback_fork(_W["db"], i, _W["plan"], _W["seed"], _W["world"])


def _file_task(i):
    return i, _file_fork(i, _W["plan"], _W["seed"], _W["world"], _W["tmp"])


def parallel(world, the_plan, n, seed, procs, rollback):
    tmp = tempfile.mkdtemp(prefix="rf-branch-")
    task = _rollback_task if rollback else _file_task
    pool = mp.get_context("spawn").Pool(procs, initializer=_init_worker, initargs=(world, the_plan, seed, tmp, rollback))
    try:
        pool.map(task, range(n, n + procs))  # warm every worker (worlds outside the measured range)
        t = time.perf_counter()
        out = dict(pool.imap_unordered(task, range(n)))
        el = time.perf_counter() - t
    finally:
        pool.terminate()
        pool.join()
        shutil.rmtree(tmp, ignore_errors=True)
    return [out[i] for i in range(n)], el


def main(n=200, seed=DEFAULT_SEED):
    world = snapshot()
    p = naive_plan(world)
    a, t_file, b, t_roll = serial(world, p, n, seed)
    assert a == b, "file-per-fork and rollback-per-fork verdicts differ"
    procs = min(12, os.cpu_count() or 4)
    c, t_fleet = parallel(world, p, n, seed, procs, rollback=False)
    d, t_proll = parallel(world, p, n, seed, procs, rollback=True)
    assert a == c == d, "parallel verdicts differ"
    red = sum(not x for x in a)
    print(f"{n} worlds of the naive plan ({red} red, identical verdicts in all four runs). "
          f"{platform.machine()}, {os.cpu_count()} cores, relate-db {getattr(relate, '__version__', '?')}\n")
    print("| Branching | 1 process | ms per world | " + f"{procs} processes | worlds per second |")
    print("|---|---|---|---|---|")
    print(f"| file per fork (copy, open, close, delete) | {t_file:.2f} s | {t_file / n * 1000:.1f} | {t_fleet:.2f} s | {n / t_fleet:.0f} |")
    print(f"| rollback per fork (one store per process) | {t_roll:.2f} s | {t_roll / n * 1000:.1f} | {t_proll:.2f} s | {n / t_proll:.0f} |")


if __name__ == "__main__":
    main()
