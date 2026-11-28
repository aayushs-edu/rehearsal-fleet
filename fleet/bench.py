"""Fork throughput benchmark: where the time in one fork goes, and how the fleet scales.

    python -m fleet.bench            # prints a markdown table for the README
"""
import os
import platform
import shutil
import statistics
import tempfile
import time

import relate

from fleet import perturb, plan as plans, score
from fleet.runner import BASE, DEFAULT_SEED, Fleet, snapshot
from fleet.tune import naive_plan


def stage_breakdown(world, the_plan, n=40):
    """Time each stage of a fork in this process (no pool), median over n forks."""
    tmp = tempfile.mkdtemp(prefix="rf-bench-")
    stages = {k: [] for k in ("copy", "open", "plan", "disruptions", "score", "close+delete")}
    try:
        for i in range(n):
            path = os.path.join(tmp, f"fork_{i:04d}.rl")
            t = time.perf_counter(); shutil.copy(BASE, path); stages["copy"].append(time.perf_counter() - t)
            t = time.perf_counter(); db = relate.connect(path); stages["open"].append(time.perf_counter() - t)
            t = time.perf_counter(); plans.apply(db, the_plan); stages["plan"].append(time.perf_counter() - t)
            events = perturb.draw(i, DEFAULT_SEED, world)
            t = time.perf_counter(); perturb.apply(db, events); stages["disruptions"].append(time.perf_counter() - t)
            t = time.perf_counter(); score.score(db); stages["score"].append(time.perf_counter() - t)
            t = time.perf_counter(); del db; os.remove(path); stages["close+delete"].append(time.perf_counter() - t)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return {k: statistics.median(v) * 1000 for k, v in stages.items()}


def main():
    world = snapshot()
    p = naive_plan(world)
    print(f"Machine: {platform.machine()} {platform.system()} {platform.release()}, {os.cpu_count()} CPUs, "
          f"Python {platform.python_version()}, relate-db {getattr(relate, '__version__', '1.4.0')}")
    print(f"World: {BASE.name}, {os.path.getsize(BASE) / 1e6:.2f} MB, {world['counts']['nodes']:,} nodes, "
          f"{world['counts']['edges']:,} relationships\n")

    st = stage_breakdown(world, p)
    print("One fork, stage by stage (single process, median of 40):\n")
    print("| Stage | ms |\n|---|---|")
    for k, v in st.items():
        print(f"| {k} | {v:.1f} |")
    print(f"| **total** | **{sum(st.values()):.1f}** |\n")

    print("Fleet throughput (warm spawn pool, naive plan, seed 7):\n")
    print("| Worker processes | 200 forks | 1,000 forks | forks / s |\n|---|---|---|---|")
    for procs in sorted({1, 4, 8, min(12, os.cpu_count() or 4)}):
        with Fleet(procs=procs) as fleet:
            fleet.run(p, n=procs)  # warm
            _, t200 = fleet.run(p, n=200)
            _, t1000 = fleet.run(p, n=1000) if procs > 1 else (None, float("nan"))
        rate = 1000 / t1000 if t1000 == t1000 else 200 / t200
        print(f"| {procs} | {t200:.2f} s | {'' if t1000 != t1000 else f'{t1000:.2f} s'} | {rate:.0f} |")


if __name__ == "__main__":
    main()
