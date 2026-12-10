"""Score a fork: propagate part shortages through boards to orders, and explain the worst miss."""

WINDOW_DAYS = 56  # supply that cannot arrive within 8 weeks does not help this horizon

SHORT_PARTS = """
MATCH (p:Part)-[u:USED_IN]->(:Board)<-[:FOR]-(o:Order)
WITH p, sum(u.qty * o.qty) AS need
OPTIONAL MATCH (:Distributor)-[s:OFFERS]->(p) WHERE s.lead_days <= $window
WITH p, need, p.on_hand + coalesce(sum(s.alloc), 0) AS have
WHERE have < need
RETURN p.mpn AS mpn, p.manufacturer AS mfr, p.category AS cat, need, have
"""

# Boards reached by the short parts, one hop along USED_IN.
BOARDS_HIT = """
MATCH (p:Part)-[u:USED_IN]->(b:Board) WHERE p.mpn IN $mpns
RETURN b.name AS board, p.mpn AS mpn, u.qty AS per_board
"""

# Orders on those boards, earliest due first: they are served first.
ORDERS_HIT = """
MATCH (b:Board)<-[:FOR]-(o:Order)-[:PLACED_BY]->(c:Customer) WHERE b.name IN $boards
RETURN b.name AS board, o.id AS id, o.qty AS qty, o.due AS due, o.value AS value, c.name AS customer, c.tier AS tier
ORDER BY o.due, o.id
"""

# Why is this part short? Every source edge, dropped or live, plus the events that touched it.
CAUSES = """
MATCH (p:Part {mpn:$mpn})
OPTIONAL MATCH (d:Distributor)-[s:OFFERS|DROPPED]->(p)
WITH p, d, s ORDER BY id(d) DESC  // collect() order is unspecified; fix it so explanations are deterministic
RETURN p.on_hand AS on_hand, p.hits AS part_hits,
       collect({dist:d.name, rel:type(s), alloc:s.alloc, lead:s.lead_days, hits:s.hits, moved:s.moved}) AS sources
"""

# The causal path for the explanation, read straight out of the fork's graph.
PATH_SUPPLY = """
MATCH (e:Event {id:$eid})-[:HITS]->(x)-[:OFFERS|MAKES]->(p:Part {mpn:$mpn})-[:USED_IN]->(b:Board)<-[:FOR]-(o:Order {id:$oid})-[:PLACED_BY]->(c:Customer)
RETURN e.text AS event, labels(x)[0] AS via_label, coalesce(x.name, x.id) AS via, p.mpn AS part, p.manufacturer AS mfr,
       b.name AS board, o.id AS order, o.due AS due, c.name AS customer, c.tier AS tier
LIMIT 1
"""
# Two MATCH clauses: the spiked customer's orders are often on the same board as the missed order,
# and one pattern may not traverse the same relationship twice.
PATH_DEMAND = """
MATCH (e:Event {id:$eid})-[:HITS]->(c0:Customer)<-[:PLACED_BY]-(:Order)-[:FOR]->(:Board)<-[:USED_IN]-(p:Part {mpn:$mpn})
MATCH (p)-[:USED_IN]->(b:Board)<-[:FOR]-(o:Order {id:$oid})-[:PLACED_BY]->(c:Customer)
RETURN e.text AS event, 'Customer' AS via_label, c0.name AS via, p.mpn AS part, p.manufacturer AS mfr,
       b.name AS board, o.id AS order, o.due AS due, c.name AS customer, c.tier AS tier
LIMIT 1
"""
EVENT_KIND = "MATCH (e:Event {id:$eid}) RETURN e.kind AS kind, e.text AS text"
DEMAND_EVENTS_ON_PART = """
MATCH (p:Part {mpn:$mpn})-[:USED_IN]->(:Board)<-[:FOR]-(o:Order) WHERE o.hits IS NOT NULL
UNWIND o.hits AS eid
RETURN DISTINCT eid
"""


def score(db):
    short = list(db.execute(SHORT_PARTS, {"window": WINDOW_DAYS}))
    if not short:
        return {"ok": True, "short_parts": 0, "missed_orders": 0, "missed_value": 0.0}
    cover = {s["mpn"]: s["have"] / s["need"] for s in short}
    board_cover = {}
    for r in db.execute(BOARDS_HIT, {"mpns": list(cover)}):
        c = cover[r["mpn"]]
        if c < board_cover.get(r["board"], (2.0, None))[0]:
            board_cover[r["board"]] = (c, r["mpn"])

    orders = list(db.execute(ORDERS_HIT, {"boards": list(board_cover)}))
    total = {}
    for o in orders:
        total[o["board"]] = total.get(o["board"], 0) + o["qty"]
    served, missed = {}, []
    for o in orders:
        cap = int(board_cover[o["board"]][0] * total[o["board"]])
        if served.get(o["board"], 0) + o["qty"] <= cap:
            served[o["board"]] = served.get(o["board"], 0) + o["qty"]
        else:
            missed.append({**o, "limiting_part": board_cover[o["board"]][1]})
    result = {"ok": not missed, "short_parts": len(short), "missed_orders": len(missed),
              "missed_value": round(sum(m["value"] for m in missed), 2),
              "short": sorted(({"mpn": s["mpn"], "mfr": s["mfr"], "need": s["need"], "have": s["have"]} for s in short),
                              key=lambda s: s["have"] / s["need"])[:8],
              "boards": sorted(board_cover)}
    if missed:
        worst = max(missed, key=lambda m: (m["tier"] == "Strategic", m["value"]))
        result["explanation"] = explain(db, worst, short)
        result["customers_hit"] = len({m["customer"] for m in missed})
    return result


def explain(db, order, short):
    mpn = order["limiting_part"]
    s = next(x for x in short if x["mpn"] == mpn)
    c = next(iter(db.execute(CAUSES, {"mpn": mpn})))
    sources = [x for x in c["sources"] if x["dist"]]
    eids = {h for x in sources for h in (x["hits"] or [])} | set(c["part_hits"] or [])
    eids |= {r["eid"] for r in db.execute(DEMAND_EVENTS_ON_PART, {"mpn": mpn})}
    path = None
    for eid in sorted(eids):
        kind = next(iter(db.execute(EVENT_KIND, {"eid": eid})))["kind"]
        q = PATH_DEMAND if kind == "demand_spike" else PATH_SUPPLY
        rows = list(db.execute(q, {"eid": eid, "mpn": mpn, "oid": order["id"]}))
        if rows:
            path = rows[0]
            break
    dropped = [x["dist"] for x in sources if x["rel"] == "DROPPED"]
    live = [x["dist"] for x in sources if x["rel"] == "OFFERS"]
    return {
        "order": order["id"], "customer": order["customer"], "tier": order["tier"], "due": order["due"],
        "value": order["value"], "board": order["board"], "part": mpn, "mfr": s["mfr"],
        "need": s["need"], "have": s["have"], "dropped_sources": dropped, "live_sources": live,
        "events": [next(iter(db.execute(EVENT_KIND, {"eid": e})))["text"] for e in sorted(eids)],
        "path": path,
    }
