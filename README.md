# Rehearsal Fleet
Before your agent touches the real world, it rehearses in 200 copies of it.

## Use case
An AI procurement agent proposes closing three distributor accounts (Arrow, Avnet, Future Electronics) at a small electronics manufacturer to save about $220k a year. On paper every part is still covered. Before anything is written to the real system, Rehearsal Fleet copies the company's world graph 200 times, applies the plan in every copy under a different seeded disruption (a distributor cuts a manufacturer's line, a manufacturer goes on allocation, a customer pulls in demand, a port backs up, a QA hold, an onboarding slip), and propagates the effects through the graph.

About a fifth of the worlds end with missed customer orders. Every failure traces the same way: the cut silently left a part with a single source, and a disruption hit that source. The agent reads the failures, revises the plan (same closures, but every part the cut leaves single-sourced gets a second source first), the fleet reruns, and only a plan that survives is committed.

The relationships that matter: **Distributor -OFFERS-> Part**, **Manufacturer -MAKES-> Part**, **Part -USED_IN-> Board**, **Order -FOR-> Board**, **Order -PLACED_BY-> Customer**. A failure is a path through them: disruption → distributor or manufacturer → part → board → order → customer.

## How it uses Relate
- Mode: single file
- Why this mode: a world is one `.rl` file, so forking a world is a file copy. Each fork runs isolated in its own process with no server, and disposing of it means deleting the file. Hundreds of throwaway worlds per plan is only cheap because of this.
- What the graph models: a hardware company's supply chain. 17 real open-hardware boards and their real bills of materials (729 parts from 91 manufacturers), plus a seeded synthetic layer: 8 distributors with per-part allocations, on-hand stock, 96 fictional customers and 617 open orders over 12 weeks. Plans and disruptions are applied as Cypher writes; dropped offers become `DROPPED` edges and disruptions become `(:Event)-[:HITS]->` nodes, so each failure explanation is a real path read out of the fork.

## Setup and run
TODO: `pip install -r requirements.txt && python -m fleet.demo`

Agent loop (Claude proposes a plan, the fleet rehearses it in 200 forks, Claude reads the failures and revises; only a plan with zero failed worlds is written to `world/company.rl`):

```
.venv/bin/python -m agent.loop                      # replays the recorded Claude answers in agent/cache/, no key needed
RF_LLM=claude-cli .venv/bin/python -m agent.loop    # record fresh answers via Claude Code (`claude -p`)
RF_LLM=anthropic  .venv/bin/python -m agent.loop    # or via the Anthropic API (pip install anthropic, ANTHROPIC_API_KEY)
```

The forks always run live; only the model's answers are replayed. The agent reads the world through read-only Cypher (`fleet/query.py`, run on a throwaway copy) and the fleet's rehearsal reports.

Calibration check (runs the status quo, the naive plan and the revised plan through 200 forks each):

```
python -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m fleet.tune 200 7
```

## Where the data lives
`world/base.rl` (single-file Relate store, committed). It is built by `python -m fleet.build_world` from `data/derived/bom_lines.csv`, which is derived from the pinned open-hardware sources in `data/sources.json` (see `data/derived/NOTICE.md` for sources, licences and what is synthetic).

## AI use disclosure
This project was built with the help of Claude Code (Anthropic). TODO: detail which parts.
