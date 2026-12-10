"""Record one full demo run to viewer/replay.json, for the hosted page that has no fleet behind it.

    python -m fleet.record_replay

The page at https://aayushs-edu.github.io/rehearsal-fleet/ replays this file event by event: the agent's
recorded answers, every world's result and its failure path, with the timings they had when recorded.
Nothing is committed: the commit step is skipped (the event says where it would have written).
"""
import json
import time

from agent import loop
from fleet import demo
from fleet.runner import BASE, Fleet

OUT = demo.VIEWER / "replay.json"


def main():
    with Fleet() as fleet:
        demo.FLEET = fleet
        fleet.run(loop.plans.empty_plan(), n=fleet.procs)  # warm every worker
        real_commit = loop.committer.commit
        loop.committer.commit = lambda p, econ: {"store": "world/company.rl", "title": p["title"],
                                                 "net_annual_savings": econ["net_annual_savings"], "changes": 1}
        events, t0, forks, fork_seconds = [], time.perf_counter(), 0, 0.0
        try:
            events.append({"type": "start", "n": 200, "world": demo.world_info()})
            for ev in loop.run(fleet, n=200, backend="replay"):
                if ev["type"] == "fork":
                    forks += 1
                elif ev["type"] == "rehearsal":
                    fork_seconds += ev["seconds"]
                events.append({**ev, "t": round(time.perf_counter() - t0, 4)})
        finally:
            loop.committer.commit = real_commit
        events.append({"type": "end", "forks": forks, "fork_seconds": round(fork_seconds, 2),
                       "total_seconds": round(time.perf_counter() - t0, 1), "procs": fleet.procs})
    data = {"recorded": time.strftime("%Y-%m-%d"), "store": str(BASE.name), "world": events[0]["world"], "events": events}
    OUT.write_text(json.dumps(data, default=str, separators=(",", ":")), encoding="utf-8")
    print(f"wrote {OUT.relative_to(demo.ROOT)}: {len(events)} events, {OUT.stat().st_size / 1e6:.2f} MB")


if __name__ == "__main__":
    main()
