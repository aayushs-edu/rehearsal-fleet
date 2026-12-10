"""Smoke tests. Run with: python -m unittest -v"""
import hashlib
import json
import os
import pathlib
import tempfile
import unittest

import relate

from agent import loop
from fleet import plan as plans, query
from fleet.runner import BASE, Fleet, check_today, export_world
from fleet.tune import naive_plan, revised_plan


def sha(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


class FleetTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base_hash = sha(BASE)
        cls.fleet = Fleet(procs=min(8, os.cpu_count() or 4))

    @classmethod
    def tearDownClass(cls):
        cls.fleet.close()

    def test_same_seed_same_worlds(self):
        p = naive_plan(self.fleet.world)
        a, _ = self.fleet.run(p, n=40, seed=11)
        b, _ = self.fleet.run(p, n=40, seed=11)
        self.assertEqual([r["ok"] for r in a], [r["ok"] for r in b])
        self.assertEqual([r["events"] for r in a], [r["events"] for r in b])

    def test_calibration(self):
        w = self.fleet.world
        red = lambda p: sum(not r["ok"] for r in self.fleet.run(p, n=200, seed=7)[0])
        self.assertLessEqual(red(plans.empty_plan()), 4, "status quo should survive almost every world")
        self.assertTrue(20 <= red(naive_plan(w)) <= 60, "naive plan should fail 10-30% of worlds")
        self.assertLessEqual(red(revised_plan(w)), 8, "reference revision should survive almost every world")

    def test_todays_graph_cannot_see_the_risk(self):
        # The baseline in the README: every plan passes a check against today's world; only the forks tell them apart.
        w = self.fleet.world
        for p in (plans.empty_plan(), naive_plan(w), revised_plan(w)):
            self.assertTrue(check_today(p)["ok"], p["title"])
        self.assertGreater(sum(not r["ok"] for r in self.fleet.run(naive_plan(w), n=200, seed=7)[0]), 20)

    def test_any_world_can_be_written_out_as_a_file(self):
        # Worlds run as rolled-back transactions; export_world rebuilds one as its own .rl file.
        p = naive_plan(self.fleet.world)
        res, _ = self.fleet.run(p, n=40, seed=7)
        red = next(r for r in res if not r["ok"])
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "world.rl")
            again = export_world(p, red["id"], out, seed=7, world=self.fleet.world)
            self.assertFalse(again["ok"])
            self.assertEqual(again["explanation"]["path"], red["explanation"]["path"])
            db = relate.connect(out)
            events = next(iter(db.execute("MATCH (e:Event) RETURN count(e) AS n")))["n"]
            del db
            self.assertEqual(events, len(red["events"]))

    def test_red_worlds_explain_themselves(self):
        res, _ = self.fleet.run(naive_plan(self.fleet.world), n=60, seed=7)
        red = [r for r in res if not r["ok"]]
        self.assertTrue(red)
        for r in red:
            e = r["explanation"]
            self.assertTrue(e["part"] and e["board"] and e["order"] and e["customer"])
            self.assertGreater(e["need"], e["have"])

    def test_recorded_agent_run_replays(self):
        committed = {}
        real_commit = loop.committer.commit
        loop.committer.commit = lambda p, econ: committed.update(title=p["title"]) or {"store": "test", **econ, "title": p["title"], "changes": 1}
        try:
            events = list(loop.run(self.fleet, n=200, backend="replay"))
        finally:
            loop.committer.commit = real_commit
        reds = [e["red"] for e in events if e["type"] == "rehearsal"]
        self.assertEqual(reds[0], 49)
        self.assertEqual(reds[-1], 0)
        # The hosted page replays viewer/replay.json; it must show the same run (python -m fleet.record_replay).
        recorded = json.loads((pathlib.Path(BASE).parent.parent / "viewer" / "replay.json").read_text(encoding="utf-8"))
        self.assertEqual([e["red"] for e in recorded["events"] if e["type"] == "rehearsal"], reds)
        self.assertIn("committed", [e["type"] for e in events])
        self.assertTrue(committed)

    def test_base_store_is_never_modified(self):
        self.fleet.run(naive_plan(self.fleet.world), n=24)
        query.run("MATCH (p:Part) RETURN count(p) AS c")
        self.assertEqual(sha(BASE), self.base_hash)


class QueryTest(unittest.TestCase):
    def test_read_only(self):
        self.assertIn("error", query.run("MATCH (n) DETACH DELETE n"))
        self.assertIn("error", query.run("CREATE (:X)"))
        rows = query.run("MATCH (b:Board) RETURN count(b) AS c")["rows"]
        self.assertEqual(rows, [{"c": 17}])


if __name__ == "__main__":
    unittest.main()
