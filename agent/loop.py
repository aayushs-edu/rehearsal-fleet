"""Propose -> rehearse -> revise -> commit.

The agent (Claude) sees the world only through read-only Cypher on the graph and the
fleet's rehearsal reports. Each turn it either queries or submits a plan; every plan
is rehearsed in N forked worlds; only a plan with zero failed worlds is committed.

    python -m agent.loop                    # replay saved answers (no key needed)
    RF_LLM=claude-cli python -m agent.loop  # record new answers with a Claude subscription
"""
import collections
import json
import math
import re
import sys
import time

from agent import llm
from fleet import commit as committer, plan as plans, query
from fleet.runner import DEFAULT_SEED, Fleet, summarize

SAVINGS_TARGET = 150_000
MAX_ROUNDS = 5
MAX_QUERIES = 3
MAX_TURNS = MAX_QUERIES + 4  # per round, including malformed replies

SYSTEM = """You are the procurement agent of a small electronics manufacturer that builds 17 boards from real open-hardware designs. You act on the company's supply-chain graph, stored in Relate (an embedded graph database that speaks Cypher).

Graph schema:
  (:Distributor {name, overhead})-[:OFFERS {alloc, price, lead_days}]->(:Part)
  (:Manufacturer {name, country})-[:MAKES]->(:Part {mpn, manufacturer, category, value, description, unit_cost, on_hand, need})
  (:Part)-[:USED_IN {qty, refs}]->(:Board {name, price, bom_cost, weekly_volume})
  (:Order {id, qty, due, value, board, customer})-[:FOR]->(:Board)
  (:Order)-[:PLACED_BY]->(:Customer {id, name, tier})
Semantics: the planning horizon is 12 weeks. Part.need = units needed over the horizon, Part.on_hand = units in our warehouse, OFFERS.alloc = units that distributor can deliver within the horizon, Distributor.overhead = annual cost of keeping that account open (USD).

Every turn, reply with exactly one JSON object and nothing else, in one of two forms:
  {"thought": "<1-3 plain sentences, shown to the humans watching>", "action": "query", "cypher": "<one read-only Cypher query>"}
  {"thought": "<1-3 plain sentences>", "action": "plan", "plan": {
      "title": "<short name>",
      "drop_distributors": ["<distributor name>", ...],
      "add_sources": {"<mpn>": "<distributor>" or ["<distributor>", ...]},
      "buffer": {"<mpn>": <extra units bought up front>},
      "keep_offers": {"<distributor>": ["<mpn>", ...]}
  }}
Plan semantics: dropped distributors' offers disappear (keep_offers lists exceptions, but any kept offer keeps that account open, so its overhead is not saved). add_sources lists a part at a distributor that does not offer it today; the new source starts after a 28-day onboarding with the allocation the dropped source had (or 1.25x the part's net need if it lost no source), at a 4% price premium. buffer is extra stock bought now and held as its own lot (a QA hold on the existing lot does not quarantine it), which costs 25% of its value per year to carry.
Economics: annual savings = overhead of closed accounts + 3% discount on spend moved to the remaining distributors - new listing cost (the 4% premium on the spend share moved to each new listing, plus $250 to qualify each listing) - carrying cost of buffers.
Queries: read-only (no CREATE/MERGE/SET/DELETE/REMOVE/CALL), at most 60 rows come back, so aggregate or filter in Cypher. You get at most {max_q} queries before each plan.
Every plan is rehearsed in 200 forked copies of the world, each hit by different seeded disruptions (distributor or manufacturer shortfalls, demand pull-ins, port delays, QA holds, onboarding slips). It is committed only if no forked world misses a customer order."""


def opening(world):
    rows = sorted(world["distributors"].items(), key=lambda kv: -kv[1]["spend"])
    table = "\n".join(f"  {d:20} overhead ${v['overhead']:>7,}/yr   parts offered {sum(d in p['offers'] for p in world['parts'].values()):>4}"
                      f"   est. spend ${v['spend']:>11,.0f}/yr" for d, v in rows)
    return (f"Finance wants at least ${SAVINGS_TARGET:,}/year saved by consolidating distributor accounts. "
            f"Current accounts:\n{table}\n\n"
            "Propose a consolidation plan. It will be rehearsed in 200 simulated futures before anything is "
            "committed, so you do not need to anticipate every risk up front: the rehearsal will report what breaks.")


def digest(results, econ, n):
    """The rehearsal report the agent reads: counts, the failing parts and a few real failure paths."""
    red = [r for r in results if not r["ok"]]
    lines = [f"Rehearsal: {len(red)} of {n} worlds missed customer orders "
             f"({sum(r['missed_orders'] for r in red)} orders, ${sum(r['missed_value'] for r in red):,.0f} in total). "
             f"Plan economics: {json.dumps(econ)}."]
    if not red:
        return lines[0] + " Every world survived."
    by_part = collections.defaultdict(list)
    for r in red:
        by_part[r["explanation"]["part"]].append(r["explanation"])
    lines.append("Limiting part in each failed world (mpn: failed worlds | live sources after the plan | sources the plan dropped):")
    for mpn, exs in sorted(by_part.items(), key=lambda kv: -len(kv[1]))[:15]:
        e = exs[0]
        lines.append(f"  {mpn} ({e['mfr']}): {len(exs)} | {', '.join(e['live_sources']) or 'none'} | {', '.join(e['dropped_sources']) or 'none'}")
    lines.append("Example failure paths read from the forked graphs:")
    for r in red[:5]:
        e, p = r["explanation"], r["explanation"]["path"]
        cause = p["event"] if p else "; ".join(r["events"])
        lines.append(f"  world {r['id']}: {cause} -> {e['part']} short ({e['have']} of {e['need']}) -> {e['board']} "
                     f"-> {e['order']} for {e['customer']} ({e['tier']}), due {e['due']}")
    return "\n".join(lines)


def parse(text):
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("no JSON object found")
    return json.loads(m.group(0))


MAX_BUFFER_FACTOR = 5  # a buffer above 5x a part's horizon need is treated as a mistake


def _names(v):
    """A list of strings from a str, a list, or anything else (-> [])."""
    if isinstance(v, str):
        return [v]
    if isinstance(v, list):
        return [x for x in v if isinstance(x, str)]
    return []


def validate(world, raw):
    """Keep only well-formed entries that name real distributors and parts; report what was ignored."""
    dists, parts, notes = set(world["distributors"]), world["parts"], []
    if not isinstance(raw, dict):
        return plans.empty_plan("Empty plan"), ["plan must be a JSON object"]
    title = raw.get("title")
    p = plans.empty_plan(title if isinstance(title, str) and title.strip() else "Agent plan")
    for d in _names(raw.get("drop_distributors")):
        (p["drop_distributors"].append(d) if d in dists else notes.append(f"unknown distributor {d!r}"))
    sections = {k: raw.get(k) or {} for k in ("add_sources", "buffer", "keep_offers")}
    for k, v in sections.items():
        if not isinstance(v, dict):
            notes.append(f"{k} must be an object")
            sections[k] = {}
    for m, ds in sections["add_sources"].items():
        if m not in parts:
            notes.append(f"unknown part {m!r}")
            continue
        ds = _names(ds)
        ok = [d for d in ds if d in dists and d not in p["drop_distributors"] and d not in parts[m]["offers"]]
        notes += [f"add_sources {m}: {d} ignored (unknown, dropped, or already offers it)" for d in ds if d not in ok]
        if ok:
            p["add_sources"][m] = ok
    for m, u in sections["buffer"].items():
        if (m in parts and isinstance(u, (int, float)) and not isinstance(u, bool) and math.isfinite(u)
                and 0 < u <= MAX_BUFFER_FACTOR * max(parts[m]["need"], 1)):
            p["buffer"][m] = int(u)
        else:
            notes.append(f"buffer {m!r}: {u!r} ignored")
    for d, ms in sections["keep_offers"].items():
        ok = [m for m in _names(ms) if m in parts and d in parts[m]["offers"]]
        if d in dists and ok:
            p["keep_offers"][d] = ok
        else:
            notes.append(f"keep_offers {d!r} ignored")
    return p, notes


def run(fleet, n=200, seed=DEFAULT_SEED, backend=None, pace=0.0):
    """Generator of events for the CLI and the viewer.

    pace: seconds to hold each *replayed* answer before acting on it, so a live audience can
    read the agent's turn. It never applies to fresh model calls or to the forks.
    """
    world = fleet.world
    messages = [{"role": "user", "content": opening(world)}]
    system = SYSTEM.replace("{max_q}", str(MAX_QUERIES))
    yield {"type": "goal", "text": messages[0]["content"]}
    for rnd in range(1, MAX_ROUNDS + 1):
        queries, turns = 0, 0
        while True:
            turns += 1
            if turns > MAX_TURNS:
                yield {"type": "gave_up", "rounds": rnd, "reason": "the agent did not submit a valid plan"}
                return
            yield {"type": "thinking", "round": rnd}
            text, meta = llm.ask_with_meta(system, messages, backend)
            if meta["replayed"] and pace:
                time.sleep(pace)
            messages.append({"role": "assistant", "content": text})
            try:
                turn = parse(text)
                if not isinstance(turn, dict):
                    raise ValueError("expected a JSON object")
            except (ValueError, json.JSONDecodeError) as e:
                messages.append({"role": "user", "content": f"That was not a valid JSON object ({e}). Reply again with exactly one JSON object."})
                continue
            if turn.get("action") == "query":
                if queries >= MAX_QUERIES:
                    messages.append({"role": "user", "content": "Query budget for this round is used up. Submit a plan now."})
                    continue
                queries += 1
                cypher = turn.get("cypher") if isinstance(turn.get("cypher"), str) else ""
                res = query.run(cypher)
                yield {"type": "query", "round": rnd, "thought": str(turn.get("thought", "")), "cypher": cypher,
                       "result": res, "llm": meta}
                messages.append({"role": "user", "content": "Query result: " + json.dumps(res, default=str)})
                continue
            if turn.get("action") == "plan":
                break
            messages.append({"role": "user", "content": 'Unknown action. Use "query" or "plan".'})
        the_plan, notes = validate(world, turn.get("plan"))
        econ = plans.economics(world, the_plan)
        yield {"type": "plan", "round": rnd, "thought": str(turn.get("thought", "")), "plan": the_plan, "economics": econ,
               "notes": notes, "llm": meta}
        t0 = time.perf_counter()
        results = []
        for r in fleet.rehearse(the_plan, n=n, seed=seed):
            results.append(r)
            yield {"type": "fork", "round": rnd, "result": r}
        results.sort(key=lambda r: r["id"])
        elapsed = time.perf_counter() - t0
        s = summarize(results)
        yield {"type": "rehearsal", "round": rnd, "red": s["red"], "n": n, "seconds": round(elapsed, 2), "summary": s,
               "missed_orders": sum(r["missed_orders"] for r in results), "procs": fleet.procs}
        report = digest(results, econ, n)
        if notes:
            report += "\nIgnored plan entries: " + "; ".join(notes[:20])
        if s["red"] == 0 and econ["net_annual_savings"] >= SAVINGS_TARGET:
            yield {"type": "accepted", "round": rnd, "plan": the_plan, "economics": econ}
            yield {"type": "committed", **committer.commit(the_plan, econ)}
            return
        ask = (f"Revise the plan so that no simulated world misses an order, while keeping net savings at least "
               f"${SAVINGS_TARGET:,}/year. You may query the graph first.")
        if s["red"] == 0:
            ask = f"Every world survived, but net savings are below ${SAVINGS_TARGET:,}/year. Revise the plan."
        messages.append({"role": "user", "content": report + "\n\n" + ask})
    yield {"type": "gave_up", "rounds": MAX_ROUNDS}


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 200
    with Fleet() as fleet:
        for ev in run(fleet, n=n):
            t = ev["type"]
            if t == "goal":
                print(ev["text"], "\n")
            elif t == "thinking":
                print(f"[round {ev['round']}] agent is thinking...", flush=True)
            elif t == "query":
                res = ev["result"]
                got = res.get("error") or f"{len(res['rows'])} rows" + (" (truncated)" if res.get("truncated") else "")
                print(f"  thought: {ev['thought']}\n  cypher:  {' '.join(ev['cypher'].split())}\n  -> {got}")
            elif t == "plan":
                p = ev["plan"]
                print(f"  thought: {ev['thought']}\n  PLAN: {p['title']} | drop {p['drop_distributors']} | "
                      f"{len(p['add_sources'])} new sources | {len(p['buffer'])} buffers | {ev['economics']}")
                if ev["notes"]:
                    print("  ignored:", ev["notes"][:5])
            elif t == "rehearsal":
                print(f"  REHEARSAL: {ev['red']}/{ev['n']} worlds red in {ev['seconds']}s  top parts {ev['summary']['top_parts'][:4]}\n")
            elif t == "committed":
                print(f"COMMITTED to {ev['store']}: {ev['title']} (net ${ev['net_annual_savings']:,}/yr)")
            elif t == "gave_up":
                print("No plan survived within", ev["rounds"], "rounds; nothing committed.")


if __name__ == "__main__":
    main()
