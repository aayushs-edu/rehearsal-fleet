"""Plans an agent can propose, and how they are applied to a world as Cypher writes.

A plan is a plain dict so the agent (an LLM) can emit it as JSON:
    {
      "title": "...",
      "drop_distributors": ["Arrow", ...],          # close these accounts
      "add_sources": {"<mpn>": "<distributor>" | ["<distributor>", ...]}, # list a part at more distributors
      "buffer": {"<mpn>": <units>, ...},             # extra safety stock bought up front
      "keep_offers": {"<distributor>": ["<mpn>", ...]}  # exceptions: keep these offers despite the drop
    }
"""

ONBOARDING_LEAD_DAYS = 28  # a newly listed part at a distributor ships after onboarding
CONSOLIDATION_DISCOUNT = 0.03  # volume discount on spend moved to the remaining distributors
CARRYING_COST = 0.25  # annual cost of holding inventory, as a fraction of its value
NEW_LISTING_PREMIUM = 0.04  # a newly listed part costs 4% more than its current price at that distributor
QUALIFICATION_COST = 250  # one-off cost of qualifying a part at a new distributor (counted in year one)
ANNUAL = 52 / 12  # world horizon is 12 weeks


def empty_plan(title="Status quo"):
    return {"title": title, "drop_distributors": [], "add_sources": {}, "buffer": {}, "keep_offers": {}}


def apply(db, plan):
    """Apply the plan to an open fork. Dropped offers become DROPPED edges so explanations can show them."""
    keep = [{"d": d, "m": m} for d, ms in plan.get("keep_offers", {}).items() for m in ms]
    if plan.get("drop_distributors"):
        db.execute("""MATCH (d:Distributor)-[o:OFFERS]->(p:Part)
                      WHERE d.name IN $drop AND NOT {d: d.name, m: p.mpn} IN $keep
                      CREATE (d)-[:DROPPED {alloc:o.alloc}]->(p) DELETE o""",
                   {"drop": plan["drop_distributors"], "keep": keep})
    if plan.get("add_sources"):
        # A newly listed source takes over the allocation a dropped source had; on a part that lost
        # nothing it gets a typical single-source allocation. Either way it ships after onboarding.
        db.execute("""UNWIND $rows AS r MATCH (d:Distributor {name:r.d}) MATCH (p:Part {mpn:r.m})
                      WHERE NOT EXISTS { (d)-[:OFFERS]->(p) }
                      OPTIONAL MATCH (:Distributor)-[x:DROPPED]->(p)
                      WITH d, p, max(x.alloc) AS a
                      CREATE (d)-[:OFFERS {alloc:coalesce(a, toInteger((p.need - p.on_hand) * 1.25) + 1),
                                           price:p.unit_cost * (1 + $premium), lead_days:$lead, moved:true}]->(p)""",
                   {"rows": [{"m": m, "d": d} for m, d in listings(plan)], "lead": ONBOARDING_LEAD_DAYS,
                    "premium": NEW_LISTING_PREMIUM})
    if plan.get("buffer"):
        db.execute("UNWIND $rows AS r MATCH (p:Part {mpn:r.m}) SET p.on_hand = p.on_hand + r.u, p.buffered = r.u",
                   {"rows": [{"m": m, "u": int(u)} for m, u in plan["buffer"].items()]})


def listings(plan):
    """(mpn, distributor) pairs a plan newly lists."""
    return sorted({(m, d) for m, ds in plan.get("add_sources", {}).items() for d in ([ds] if isinstance(ds, str) else ds)})


def economics(world, plan):
    """Annual savings of a plan, from the static world snapshot (no fork needed)."""
    drop = set(plan.get("drop_distributors", []))
    kept = {(d, m) for d, ms in plan.get("keep_offers", {}).items() for m in ms}
    still_open = {d for d, _ in kept}
    overhead = sum(world["distributors"][d]["overhead"] for d in drop - still_open)
    moved_spend = 0.0
    for p in world["parts"].values():
        n = len(p["offers"])
        for d in p["offers"]:
            if d in drop and (d, p["mpn"]) not in kept:
                moved_spend += p["annual_spend"] / n
    discount = moved_spend * CONSOLIDATION_DISCOUNT
    # New listings: a share of the part's spend now goes through a pricier offer, plus qualification.
    new = listings(plan)
    added = {}
    for m, _ in new:
        added[m] = added.get(m, 0) + 1
    premium = 0.0
    for m, k in added.items():
        p = world["parts"][m]
        live = len([d for d in p["offers"] if d not in drop or (d, m) in kept]) + k
        premium += p["annual_spend"] * k / live * NEW_LISTING_PREMIUM
    listing_cost = premium + QUALIFICATION_COST * len(new)
    buffer_value = sum(world["parts"][m]["unit_cost"] * u for m, u in plan.get("buffer", {}).items())
    carrying = buffer_value * CARRYING_COST
    return {"overhead_saved": round(overhead), "discount": round(discount), "new_listing_cost": round(listing_cost),
            "buffer_value": round(buffer_value), "carrying_cost": round(carrying),
            "net_annual_savings": round(overhead + discount - listing_cost - carrying)}
