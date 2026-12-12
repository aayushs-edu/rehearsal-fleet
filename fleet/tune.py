"""Calibration check: red-tile rate for the status quo, the naive plan, the revised plan and Claude's
two recorded plans, over any seeds.

    python -m fleet.tune 200 7 8 9

Target (from the brief): status quo ~0% red, naive plan 10-30% red, revised plan ~0% red.
Seed 7 is the demo's 200 worlds; other seeds are futures the recorded plans were never shown.
"""
import collections
import json
import pathlib
import sys
import time

from fleet import plan as plans
from fleet.runner import Fleet, check_today, summarize

DROP = ["Arrow", "Avnet", "Future Electronics"]
REPLAY = pathlib.Path(__file__).resolve().parent.parent / "viewer" / "replay.json"


def naive_plan(world):
    """Close three accounts; parts only they carry are re-listed at Digi-Key."""
    orphans = [m for m, p in world["parts"].items() if p["offers"] and set(p["offers"]) <= set(DROP)]
    return {"title": "Consolidate distributors: drop Arrow, Avnet, Future Electronics",
            "drop_distributors": DROP, "add_sources": {m: "Digi-Key" for m in orphans}, "buffer": {}, "keep_offers": {}}


def revised_plan(world):
    """Reference revision: same three closures, but no part is left with a single source.

    Parts that would keep only one distributor get a second one; parts only the dropped
    distributors carried get two new ones plus a bridge buy covering the onboarding gap.
    """
    p = naive_plan(world)
    orphans = list(p["add_sources"])
    adds = {m: ["Digi-Key", "Mouser"] for m in orphans}
    for m, part in world["parts"].items():
        rest = [d for d in part["offers"] if d not in DROP]
        if len(part["offers"]) >= 2 and len(rest) == 1:
            adds[m] = next(d for d in ("Mouser", "Digi-Key", "Farnell") if d not in rest)
    return {**p, "title": "Consolidate, but second-source every part the cut leaves single-sourced",
            "add_sources": adds, "buffer": {m: world["parts"][m]["need"] for m in orphans}}


def recorded_plans():
    """Claude's plans from the recorded run (viewer/replay.json), so they can be rehearsed on any seed."""
    events = json.loads(REPLAY.read_text(encoding="utf-8"))["events"]
    return [{**e["plan"], "title": f"Claude, round {e['round']} (recorded): {e['plan']['title']}"}
            for e in events if e["type"] == "plan"]


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 200
    seeds = [int(s) for s in sys.argv[2:]] or [7]
    with Fleet() as fleet:
        fleet.run(plans.empty_plan(), n=fleet.procs)  # warm the pool
        for p in (plans.empty_plan(), naive_plan(fleet.world), revised_plan(fleet.world), *recorded_plans()):
            print(f"{p['title']}\n   economics: {plans.economics(fleet.world, p)}")
            print(f"   check against today's graph (no disruption): {'pass' if check_today(p)['ok'] else 'FAIL'}")
            for seed in seeds:
                res, el = fleet.run(p, n=n, seed=seed)
                s = summarize(res)
                allk = collections.Counter(k for r in res for k in set(r["kinds"]))
                redk = collections.Counter(k for r in res if not r["ok"] for k in set(r["kinds"]))
                print(f"   seed {seed}: red {s['red']:3}/{n} in {el:.2f}s  top parts {s['top_parts'][:4]}")
                print(f"      red by event kind: { {k: f'{redk[k]}/{allk[k]}' for k in allk} }")
            ex = next((r for r in res if not r["ok"]), None)
            if ex:
                print("   example red fork:", json.dumps(ex["explanation"]["path"], default=str))


if __name__ == "__main__":
    t = time.perf_counter()
    main()
    print(f"total {time.perf_counter() - t:.1f}s")
