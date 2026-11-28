"""Seeded, hand-written perturbations. Each fork draws 1-2 events from its own RNG.

Every event is written into the fork as an (:Event)-[:HITS]->(target) node, and the
properties it changes are tagged with the event id, so the failure explanation can
walk from the event to the missed order through the graph.
"""
import random

from fleet.score import WINDOW_DAYS

# kind -> weight
KINDS = {
    "distributor_cut": 0.30,
    "manufacturer_allocation": 0.22,
    "demand_spike": 0.22,
    "logistics_delay": 0.12,
    "quality_hold": 0.08,
    "onboarding_slip": 0.06,
}
COUNTRY_NAME = {"TW": "Taiwan", "JP": "Japan", "CN": "China", "KR": "South Korea", "DE": "Germany", "US": "US"}
PORTS = {"TW": "Kaohsiung", "JP": "Yokohama", "CN": "Shenzhen Yantian", "KR": "Busan"}
CAUSES = ["warehouse system outage", "allocation from its franchise lines", "DC flooding", "credit hold on our account"]


def draw(fork_id, seed, world):
    """Pick this fork's events. Pure function of (fork_id, seed) so every run is reproducible."""
    rng = random.Random(f"{seed}:{fork_id}")
    n = 1 if rng.random() < 0.7 else 2
    events = []
    for i in range(n):
        kind = rng.choices(list(KINDS), weights=list(KINDS.values()))[0]
        events.append(globals()[f"_draw_{kind}"](rng, world, f"E{fork_id}-{i}"))
    return events


def _families(world, dist=None):
    """(manufacturer, category) -> part count, optionally only parts a distributor offers."""
    fam = {}
    for p in world["parts"].values():
        if dist is None or dist in p["offers"]:
            fam[(p["mfr"], p["category"])] = fam.get((p["mfr"], p["category"]), 0) + 1
    return fam


def _pick_family(rng, fam, min_parts=2):
    keys = [k for k, c in fam.items() if c >= min_parts]
    return rng.choices(keys, weights=[fam[k] for k in keys])[0]


def _draw_distributor_cut(rng, world, eid):
    names = list(world["distributors"])
    d = rng.choices(names, weights=[world["distributors"][x]["spend"] for x in names])[0]
    mfr, _ = _pick_family(rng, _families(world, d))
    f = round(rng.uniform(0.4, 0.75), 2)
    return {"id": eid, "kind": "distributor_cut", "target": ("Distributor", d), "mfr": mfr, "factor": f,
            "text": f"{d}: {rng.choice(CAUSES)}, deliveries of {mfr} parts cut to {int(f * 100)}%"}


def _draw_manufacturer_allocation(rng, world, eid):
    mfr, cat = _pick_family(rng, _families(world), 3)
    f = round(rng.uniform(0.6, 0.85), 2)
    return {"id": eid, "kind": "manufacturer_allocation", "target": ("Manufacturer", mfr), "cat": cat, "factor": f,
            "text": f"{mfr} puts {cat.lower()}s on allocation: shipments at {int(f * 100)}% of forecast"}


def _draw_demand_spike(rng, world, eid):
    c = rng.choice(world["customers"])
    f = round(rng.uniform(1.3, 2.0), 2)
    return {"id": eid, "kind": "demand_spike", "target": ("Customer", c["id"]), "factor": f,
            "text": f"{c['name']} pulls in demand: open orders x{f}"}


def _draw_logistics_delay(rng, world, eid):
    by_port = {cc: [m for m, c in world["manufacturers"].items() if c["country"] == cc and c["parts"] >= 2] for cc in PORTS}
    cc = rng.choice([cc for cc, ms in by_port.items() if ms])
    mfrs = by_port[cc]
    m = rng.choices(mfrs, weights=[world["manufacturers"][x]["parts"] for x in mfrs])[0]
    days = rng.choice([21, 35, 42])
    return {"id": eid, "kind": "logistics_delay", "target": ("Manufacturer", m), "days": days,
            "text": f"Port congestion at {PORTS[cc]}: {m} shipments +{days // 7} weeks"}


def _draw_quality_hold(rng, world, eid):
    mfr, cat = _pick_family(rng, _families(world), 3)
    return {"id": eid, "kind": "quality_hold", "target": ("Manufacturer", mfr), "cat": cat,
            "text": f"Incoming QA quarantines the on-hand lot of {mfr} {cat.lower()}s (counterfeit-lot alert)"}


def _draw_onboarding_slip(rng, world, eid):
    days = rng.choice([14, 35, 42])
    return {"id": eid, "kind": "onboarding_slip", "days": days, "target": None,
            "text": f"Supplier onboarding for re-sourced parts slips by {days // 7} weeks"}


def apply(db, events):
    for e in events:
        db.execute("CREATE (:Event {id:$id, kind:$kind, text:$text})", e)
        kind, tgt = e["kind"], e["target"]
        p = {"id": e["id"], "f": e.get("factor"), "days": e.get("days"), "mfr": e.get("mfr"), "cat": e.get("cat"),
             "window": WINDOW_DAYS}
        if kind == "distributor_cut":
            db.execute("MATCH (e:Event {id:$id}) MATCH (d:Distributor {name:$t}) CREATE (e)-[:HITS]->(d)", {**p, "t": tgt[1]})
            db.execute("""MATCH (d:Distributor {name:$t})-[o:OFFERS]->(p:Part)
                          WHERE p.manufacturer = $mfr
                          SET o.alloc = toInteger(o.alloc * $f), o.hits = coalesce(o.hits, []) + $id""", {**p, "t": tgt[1]})
        elif kind == "manufacturer_allocation":
            db.execute("MATCH (e:Event {id:$id}) MATCH (m:Manufacturer {name:$t}) CREATE (e)-[:HITS]->(m)", {**p, "t": tgt[1]})
            db.execute("""MATCH (m:Manufacturer {name:$t})-[:MAKES]->(p:Part {category:$cat})<-[o:OFFERS]-(:Distributor)
                          SET o.alloc = toInteger(o.alloc * $f), o.hits = coalesce(o.hits, []) + $id""", {**p, "t": tgt[1]})
        elif kind == "demand_spike":
            db.execute("MATCH (e:Event {id:$id}) MATCH (c:Customer {id:$t}) CREATE (e)-[:HITS]->(c)", {**p, "t": tgt[1]})
            db.execute("""MATCH (o:Order)-[:PLACED_BY]->(c:Customer {id:$t})
                          SET o.qty = toInteger(ceil(o.qty * $f)), o.value = o.value * $f, o.hits = coalesce(o.hits, []) + $id""", {**p, "t": tgt[1]})
        elif kind == "logistics_delay":
            db.execute("MATCH (e:Event {id:$id}) MATCH (m:Manufacturer {name:$t}) CREATE (e)-[:HITS]->(m)", {**p, "t": tgt[1]})
            # Only offers the delay pushes out of the delivery window are affected (and tagged).
            db.execute("""MATCH (m:Manufacturer {name:$t})-[:MAKES]->(p:Part)<-[o:OFFERS]-(:Distributor)
                          WHERE o.lead_days <= $window AND o.lead_days + $days > $window
                          SET o.lead_days = o.lead_days + $days, o.hits = coalesce(o.hits, []) + $id""", {**p, "t": tgt[1]})
        elif kind == "quality_hold":
            # The existing lot is quarantined; buffer stock the plan bought is a separate, fresh lot.
            db.execute("MATCH (e:Event {id:$id}) MATCH (m:Manufacturer {name:$t}) CREATE (e)-[:HITS]->(m)", {**p, "t": tgt[1]})
            db.execute("""MATCH (m:Manufacturer {name:$t})-[:MAKES]->(p:Part {category:$cat})
                          SET p.on_hand = coalesce(p.buffered, 0), p.hits = coalesce(p.hits, []) + $id""", {**p, "t": tgt[1]})
        elif kind == "onboarding_slip":
            db.execute("""MATCH (e:Event {id:$id}) MATCH (d:Distributor)-[o:OFFERS {moved:true}]->(:Part)
                          WHERE o.lead_days <= $window AND o.lead_days + $days > $window
                          SET o.lead_days = o.lead_days + $days, o.hits = coalesce(o.hits, []) + $id
                          WITH DISTINCT e, d CREATE (e)-[:HITS]->(d)""", p)
