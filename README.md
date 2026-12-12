# Rehearsal Fleet
[![tests](https://github.com/aayushs-edu/rehearsal-fleet/actions/workflows/tests.yml/badge.svg)](https://github.com/aayushs-edu/rehearsal-fleet/actions/workflows/tests.yml)

An AI agent's plan is tested in 200 forked worlds of its database, each hit by a different disruption, before it is allowed to touch the real one.

**For judges**
- **Try it with nothing to install:** [aayushs-edu.github.io/rehearsal-fleet](https://aayushs-edu.github.io/rehearsal-fleet/) replays the recorded run in the browser. Every world's result and failure path there was produced by the fleet.
- **Run it live in about a minute:** three commands in [Setup and run](#setup-and-run). Python 3.11+, no API key, no database server.
- **Relate version: `relate-db==1.4.0`, pinned in [`requirements.txt`](requirements.txt).** Please judge with this version: the project, its tests and its benchmarks were built and verified on it (CI on Linux and macOS, Python 3.11 and 3.12). Later releases have not been tested.
- **Where Relate does the work:** [`fleet/runner.py`](fleet/runner.py) (`_open_branch`, `run_fork`: one copy of the store per worker, one transaction per world, rolled back), [`fleet/score.py`](fleet/score.py) (the Cypher path queries that explain each failure), [`fleet/query.py`](fleet/query.py) (the agent's read-only Cypher, bounded by `statement_timeout`) and [`fleet/commit.py`](fleet/commit.py) (the committed store).

![Rehearsal Fleet: 49 of 200 forked worlds miss a customer order under the agent's first plan; the selected red world shows the failure path from a Farnell shortfall to a Strategic customer's order, with a button to save that world as its own .rl file](docs/screenshot.png)

## Use case
An agent proposes closing three distributor accounts to save $219k a year. Checked against today's graph, the plan is fine: every part still has a supplier and every open order ships. Rehearsed in 200 forked futures, **49 of them miss a customer order**. The agent reads why, revises, and commits a $165k plan that survives all 200.

**Who it is for.** Operations and procurement teams that want to let an AI agent make changes to a real system, and the engineers building those agents. They get a gate between "the agent proposed it" and "it happened": a plan is only applied once it has survived hundreds of plausible futures, and every failure comes with a path a person can read and check.

AI agents are starting to take consequential actions on real systems: close a supplier account, retire a service, change a schedule. The risk is rarely visible in today's data; it is in what happens when the world moves. Rehearsal Fleet makes the agent rehearse first. Before a plan touches the real store, the world graph (one Relate `.rl` file) is forked into 200 worlds, the plan is applied in every world under a different seeded disruption, the effects propagate through the graph's dependency edges, and every copy is scored as survived or failed. The failures, each with its causal path, go back to the agent, which revises. Only a plan that survives every world is written to the real store.

The demo world is a small electronics manufacturer built from **real bills of materials**: 17 open-hardware boards (Antmicro, Glasgow, LibreSolar), 729 real parts from 91 real manufacturers. Finance wants $150k a year saved by consolidating distributor accounts. In the recorded run:

1. **Claude** (the agent) queries the graph twice with Cypher, finds that one part (a TI USB-PD controller) would lose every source, and proposes closing Arrow, Avnet and Future Electronics, listing that part at Mouser and Digi-Key with a bridge buy of stock. Savings on paper: $219k a year.
2. **The fleet** rehearses it: **49 of 200 worlds miss customer orders**. A typical red world: *Farnell: DC flooding, deliveries of Bourns parts cut to 50%* → Farnell → Bourns CDSOD323-T36S, short 564 of 694 → Glasgow Interface Explorer → order SO-24462 → Vantor Agritech (Strategic). The plan had dropped Arrow, the part's other source.
3. Claude reads the failures: most are parts the cut leaves with a single distributor, plus a Murata capacitor that a port delay starves even with two. It prices safety stock for all of them against its $68k of headroom over the target, and revises: same closures, with the full remaining need bought up front for 46 parts.
4. **0 of 200 worlds fail.** The plan is committed to `world/company.rl`. Net savings: $165k a year.

**With and without the fleet.** A check against today's graph (apply the plan, no disruption, score it) passes every plan in this run: the naive cut, Claude's first plan and its final one. Only the forks tell them apart: the naive cut fails 59 of 200 futures and Claude's first plan 49, while the committed plan fails none. On 800 futures it was never rehearsed on (seeds 8 to 11) it misses an order in 4 (0.5%), against 7 (0.9%) for changing nothing: it saves $165k a year without adding risk.

**The model is not in the simulation loop.** In the whole recorded run Claude is called five times (three graph queries, two plans); the 400 worlds make no model calls at all. Each world is a Relate transaction running deterministic Cypher, so rehearsing 1,000 worlds instead of 200 costs CPU seconds, not tokens.

**Beyond supply chains.** The same loop fits any agent that changes a connected system: retiring a cloud service (rehearsed against outages and traffic spikes), changing a shift rota (sick calls, demand surges), re-routing deliveries (road closures, weather). Each needs its own graph, disruptions and pass rule; the fleet and Relate stay the same. This repository builds and tests the supply-chain case only.

**Where it sits.** Checking a change against the current graph tells you what the change does now. Rehearsal Fleet asks a different question, whether a plan still holds when suppliers, ports and customers move, so it runs the plan in many forked futures at once instead of one transaction on one store.

The relationships that matter: **Distributor -OFFERS-> Part**, **Manufacturer -MAKES-> Part**, **Part -USED_IN-> Board**, **Order -FOR-> Board**, **Order -PLACED_BY-> Customer**. Every failure is a path through them, from the disruption to the customer whose order is missed.

## How it uses Relate
- Mode: single file
- Why this mode: a world is one `.rl` file, so a branch of the world is a file. The fleet forks at two levels. Each worker process copies `base.rl` once into a store of its own (0.3 ms for the 1.5 MB file), so workers run fully isolated with no server and never share a writer. Inside a worker, each world is a transaction on that store: apply the plan and the world's disruptions, score, roll back. That makes 200 worlds per plan cheap enough to sit inside an agent's decision loop: about 0.5 s on an 18-core Mac. Any world can still be written out as its own `.rl` file (the viewer's "Save world" button), because a world is a pure function of the plan, its number and the seed. A server database would need hundreds of branches or databases per decision (see [Why forking a database matters](#why-forking-a-database-matters)). The agent's read-only Cypher queries also run against a throwaway copy, and a committed plan is written to a separate single-file store, `world/company.rl`.
- Relate features used: the embedded Python API (`relate.connect` on a `.rl` file, one isolated connection per worker process), single-file stores as the unit of forking, exporting and committing, explicit transactions (`autocommit = False`, `rollback()`) as the per-world branch, Cypher writes inside each world (`CREATE`, `DELETE`, `SET` on list properties, `UNWIND` batches, `EXISTS {}` subqueries), variable relationship types and path patterns for the explanations (`[:OFFERS|DROPPED]`, `[:OFFERS|MAKES]`), aggregation (`sum`, `collect`, `OPTIONAL MATCH`), and `statement_timeout` to bound the agent's read-only queries.
- What the graph models: a hardware company's supply chain. Real layer: `(:Manufacturer)-[:MAKES]->(:Part)-[:USED_IN {qty, refs}]->(:Board)` from the boards' actual BOMs. Seeded synthetic layer: `(:Distributor)-[:OFFERS {alloc, price, lead_days}]->(:Part)`, on-hand stock, and `(:Customer)<-[:PLACED_BY]-(:Order)-[:FOR]->(:Board)` for 617 open orders over 12 weeks. Inside each fork, the plan's cuts become `DROPPED` edges and each disruption becomes an `(:Event)-[:HITS]->` node, so the explanation for a red world is a Cypher path query: `(:Event)-[:HITS]->()-[:OFFERS|MAKES]->(:Part)-[:USED_IN]->(:Board)<-[:FOR]-(:Order)-[:PLACED_BY]->(:Customer)`.

## Setup and run
Prerequisites: Python 3.11 or newer on macOS or Linux (both tested in CI). No API key, no database server, no network access after install. Relate version: `relate-db==1.4.0`, pinned in `requirements.txt` (the only dependency).

```bash
git clone https://github.com/aayushs-edu/rehearsal-fleet && cd rehearsal-fleet
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt && python -m fleet.demo
```

`fleet.demo` starts the worker pool and opens the viewer at http://127.0.0.1:8765 (if that port is taken: `python -m fleet.demo --port 9000`). Press **Run rehearsal**. What you should see:

1. Claude queries the graph and proposes its first plan, about $219k a year.
2. The panel of 200 worlds fills in about half a second: **49 of 200 miss a customer order**. Click any red tile to see the failure path through the graph, and save that world as its own `.rl` file to open with `relate.connect`.
3. Claude revises; the panel refills: **0 of 200**, and the plan is committed to `world/company.rl`.

The 400 worlds run live on your machine; the agent's answers are replayed from `agent/cache/`, so the run is reproducible and needs no key. To check everything at once: `python -m unittest -v` (8 tests, about 10 s).

**You will see 49 of 200 every time, by design.** The 200 futures come from a fixed seed, Claude's answers are replayed, and scoring is plain Cypher, so every run matches the video and the tests can pin it. The worlds are still computed live: to rehearse the same two recorded plans on futures they were never shown, run `python -m fleet.tune 200 8 9` (about 8 s). Claude's first plan then fails 38 and 41 of 200, and the committed plan 1 and 1. To see Claude plan differently, run it live with your own key (below).

**LLM, and where to enter your API key.** The agent is Anthropic's Claude, model `claude-opus-5-5`. No key is needed to judge, because the recorded answers replay by default. To run the agent live with your own key, set it in your environment (it is read from there only, never stored):

```bash
pip install anthropic
export ANTHROPIC_API_KEY=your-key-here
RF_LLM=anthropic RF_FRESH=1 python -m fleet.demo
```

`RF_FRESH=1` makes every turn a fresh model call (about five per run). A live run may propose different plans from the recorded one; the fleet's verdict on any plan is deterministic. Fresh answers are saved to `tmp/fresh/`, never over the recorded run. With a Claude subscription instead of a key, use `RF_LLM=claude-cli`.

Other entry points:

| Command | What it does |
|---|---|
| `python -m fleet.demo --cli` | The same run, printed in the terminal |
| `python -m fleet.tune 200 7 8 9` | Calibration: status quo, naive plan and reference revision over three seeds |
| `python -m fleet.bench` | Per-stage timings and fleet throughput |
| `python -m fleet.record_replay` | Re-record `viewer/replay.json`, the run the hosted page replays |
| `python -m fleet.bench_branching` | Two ways to branch in Relate on the same 200 worlds: a file per world, or a transaction per world |
| `python -m unittest -v` | Smoke tests: determinism, calibration, today's-graph baseline, the recorded agent run, read-only queries, base store untouched |
| `RF_LLM=claude-cli python -m agent.loop` | Record fresh agent answers with Claude Code (`claude -p`, uses a Claude subscription) |
| `RF_LLM=anthropic python -m agent.loop` | Record fresh answers with the Anthropic API (`pip install anthropic`, `ANTHROPIC_API_KEY`) |
| `python data/fetch_sources.py && python data/extract_boms.py && python -m fleet.build_world` | Rebuild the BOM table and `world/base.rl` from the pinned upstream sources |

A recorded answer is keyed by a hash of the full conversation, so a fresh recording only calls the model where the conversation differs.

**Use the fleet from any MCP agent.** `fleet/mcp_server.py` is a standard-library MCP server (stdio) with four tools: `world_overview`, `query_world` (read-only Cypher), `rehearse` (a plan through N worlds, returns the failure report) and `commit_plan` (rehearses again and writes to `world/company.rl` only if every world survives). With Claude Code:

```bash
claude mcp add rehearsal-fleet -- "$PWD/.venv/bin/python" -m fleet.mcp_server
```

Then ask, for example: "Use rehearsal-fleet to find a distributor consolidation that saves $150k a year without missing an order, and commit it."

## Where the data lives
`world/base.rl`: the persistent single-file Relate store, committed. Every fork is a copy of it and it is never modified at runtime (opening a `.rl` file rewrites it, so even reads go through a copy; a test checks the hash). `world/company.rl` is the "real" store that surviving plans are committed to; it is created from `base.rl` on the first commit and is not committed to git. The world is built by `fleet/build_world.py` from `data/derived/bom_lines.csv`, which `data/extract_boms.py` derives from the upstream repositories pinned in `data/sources.json`.

---

## Why forking a database matters

Columbia's DAPLab argues that agents will "need databases that can support thousands of cheap alternate realities without giving up normal query performance", and its BranchBench benchmark found that today's branchable server databases trade one for the other: Neon hit a 20-active-branch limit in a 1,000-step tree-search workload, and Dolt's cheap branches paid heavily on reads and joins ([Ang, Kaffes and Wu, "Branchable Databases Aren't Ready for Agentic Workloads", May 2026](https://daplab.cs.columbia.edu/general/2026/05/26/branchable-databases-arent-ready-for-agentic-workloads.html); [paper](https://arxiv.org/pdf/2604.17180)).

Rehearsal Fleet takes the embedded route: a branch is a file, and inside it a branch is a transaction. With Relate's single-file mode a process gets its own full copy of the world for a 0.3 ms file copy, with full Cypher and no server, and each world inside it costs a write, a score and a rollback: 19 ms, so a single decision can afford hundreds of worlds. Measured both ways on the same 200 worlds (`python -m fleet.bench_branching`), a transaction per world is about 3 times faster than a file per world, with identical verdicts:

| Branching | 1 process | 12 processes | Worlds per second |
|---|---|---|---|
| a file per world (copy, open, close, delete) | 9.12 s | 1.59 s | 126 |
| a transaction per world, one file per process (the fleet) | 4.14 s | 0.53 s | 377 |

Opening and closing a store costs more than copying its file, so the fleet pays that once per process and lets each world end in a rollback.

## How it works

```
           propose plan (JSON)                   read-only Cypher
  Claude ─────────────────────────┐      ┌──────────────────────── world/base.rl
    ▲                             ▼      ▼                               │
    │                     ┌──────────────────────┐   copy once per worker │
    │  failure report     │  fleet (12 workers)  │◄──────────────────────┘
    └─────────────────────│  per world (200):    │
                          │  1 begin transaction │  on the worker's own copy
                          │  2 apply plan        │  Cypher writes, cuts become DROPPED edges
                          │  3 apply 1-2 events  │  seeded, become (:Event)-[:HITS]-> nodes
                          │  4 propagate, score  │  Part -> Board -> Order, earliest due first
                          │  5 explain worst miss│  Cypher path query
                          │  6 roll back         │  any world can be re-made as its own .rl
                          └──────────┬───────────┘
                                     │ 0 red and savings >= target
                                     ▼
                              world/company.rl  (commit, :Change node)
```

- `agent/loop.py`: each round the agent may run up to three read-only Cypher queries, then submits a plan: accounts to close, parts to list at another distributor, safety stock, exceptions. The fleet rehearses it; the agent gets a digest of failing parts and five real failure paths.
- `fleet/perturb.py`: six hand-written, seeded disruption types: a distributor cuts one manufacturer's line, a manufacturer puts a product family on allocation, a customer pulls in demand, a port backs up, incoming QA quarantines the existing lot of a product family (safety stock the plan bought is a separate lot), supplier onboarding slips. Each fork draws one or two, from its own RNG, so a given seed always produces the same 200 worlds.
- `fleet/score.py`: a part is short when on-hand stock plus deliverable allocation is below what open orders need. Shortages propagate along `USED_IN` to boards and along `FOR` to orders, served earliest due date first. A world is red if any order is missed.
- `fleet/query.py`: the agent's window onto the graph. Writes are rejected and queries run against a throwaway copy.

## Results

Calibration over 200 worlds per seed (`python -m fleet.tune 200 7 8 9`):

| Plan | Check against today's graph | Red worlds, seed 7 / 8 / 9 | Net savings a year |
|---|---|---|---|
| Status quo | pass | 2 / 2 / 1 | n/a |
| Naive: close Arrow, Avnet, Future | pass | 59 / 45 / 50 | $220k |
| Reference revision: same closures, second-source the 45 parts left single-sourced | pass | 5 / 2 / 2 | $193k |
| Claude, round 1 (recorded) | pass | 49 / 38 / 41 | $219k |
| Claude, round 2 (recorded, committed) | pass | 0 / 1 / 1 | $165k |

"Check against today's graph" (`check_today` in `fleet/runner.py`, printed by `fleet.tune` and asserted by the tests) applies the plan to one copy of `base.rl` with no disruption and scores it: every part keeps a supplier and every open order ships, for every plan.

The status quo almost always survives because almost every part has two or more sources; its rare failures are real (a Murata 0.1 µF capacitor whose every source ships in three weeks cannot ride out a six-week port delay). A plan that looks fine on paper (every part still has a supplier) quietly removes that redundancy, and the fleet finds it.

Two things the table shows. The reference revision saves more than Claude's plan but would not be committed: 5 of the 200 gate worlds fail. And Claude's plan was committed on seed 7 only; on seeds it never saw (8 to 11, 800 worlds) it fails in 4 (0.5%; per seed 1, 1, 2, 0), against 7 (0.9%; 2, 1, 3, 1) for doing nothing. The gate is as strong as the number of worlds it rehearses, and more worlds cost linear time.

## Benchmarks

`python -m fleet.bench` on an Apple silicon Mac (18 cores, Python 3.12, relate-db 1.4.0), world of 1,558 nodes and 5,469 relationships:

| Stage | ms |
|---|---|
| copy `base.rl` (once per worker) | 0.3 |
| open (once per worker) | 7.0 |
| apply plan (Cypher writes, each world) | 2.6 |
| apply disruptions (each world) | 0.3 |
| propagate and score (each world) | 15.9 |
| roll back (each world) | 0.1 |
| **each world, total** | **19.0** |

| Worker processes | 200 worlds | 1,000 worlds | Worlds per second |
|---|---|---|---|
| 1 | 3.95 s | | 51 |
| 4 | 1.10 s | 5.74 s | 174 |
| 8 | 0.82 s | 3.55 s | 282 |
| 12 | 0.52 s | 2.69 s | 371 |

Scoring dominates; branching itself (the copy once per worker, the rollback per world) is under 1% of the time. The fleet uses the `spawn` start method: relate-db hangs under Python's default `fork`.

## Project layout

```
agent/        loop.py (propose, rehearse, revise, commit), llm.py (recorded answers), cache/ (recorded Claude answers)
data/         sources.json (pinned upstream BOMs), fetch_sources.py, extract_boms.py, derived/ (bom_lines.csv, NOTICE.md)
fleet/        build_world.py, runner.py (spawn pool: a branch per worker, a transaction per world), plan.py, perturb.py, score.py, query.py, commit.py,
              demo.py (server), mcp_server.py (MCP tools), record_replay.py (the hosted page's run), tune.py (calibration),
              bench.py, bench_branching.py
viewer/       index.html (the grid; replays replay.json when no fleet is behind it), fonts/ (IBM Plex Sans Condensed, SIL OFL)
world/        base.rl (committed store)
tests/        test_fleet.py
docs/         screenshot.png, VIDEO.md (shot list for the demo video)
```

## Data, licences and what is synthetic

**Real:** the 17 boards, their bills of materials (parts, quantities, reference designators) and the manufacturers, derived from Antmicro's open-hardware repositories (Apache-2.0), Glasgow Interface Explorer revC2 (0BSD) and LibreSolar BMS C1, MPPT 1210 HUS and MPPT 2420 HC (CERN-OHL-W-2.0), each pinned to a commit. MNT Reform was evaluated and left out because of its share-alike licence and trademark terms.

**Synthetic (seeded, `fleet/build_world.py`):** the company, its distributor offers (allocation, price, lead time), on-hand stock, customers, orders and due dates. Distributor and manufacturer names are real companies used only as labels; their behaviour in the simulation is invented and says nothing about them. Customer names are invented. Full attribution: [`data/derived/NOTICE.md`](data/derived/NOTICE.md).

**Licence:** the code is Apache-2.0 ([`LICENSE`](LICENSE)). Data derived from the upstream boards keeps its upstream licence (see `NOTICE.md`), and the bundled IBM Plex Sans Condensed font is SIL OFL 1.1 (`viewer/fonts/LICENSE.txt`).

## Limitations

- The disruption library is hand-written and deliberately small (six kinds). The rehearsal can only find failures that some disruption can cause.
- Shortage propagation is a capacity model over a 12-week horizon, not a week-by-week MRP schedule.
- Calibration was tuned so the naive plan fails in roughly a quarter of worlds (22-30% across three seeds): enough to matter, few enough that the plan is plausible. The status-quo and reference-revision rates are checked by the tests.
- A plan is committed when the 200 worlds of one fixed seed all survive. That bounds, rather than eliminates, the risk: see [Results](#results) for the committed plan on unseen seeds.
- The recorded agent answers come from one session. Recording again may produce different plans; the fleet's verdict on any plan is deterministic for a given seed.

## Prior work

None. Rehearsal Fleet was started during the contest (first commit on November 28, 2026) and all of its code was written during the Contest Period. It reuses no earlier code of mine; its only library is relate-db, and its data comes from the open-hardware projects listed above.

## Tools used

- **Relate capabilities:** the embedded Python API on single-file `.rl` stores, file copies as the per-worker branch, explicit transactions with rollback as the per-world branch, Cypher reads and writes, path queries for explanations, and `statement_timeout` (details in [How it uses Relate](#how-it-uses-relate)).
- **Third-party tools:** relate-db 1.4.0 (the only Python dependency), the upstream open-hardware BOMs listed above, IBM Plex Sans Condensed (SIL OFL 1.1), GitHub Actions and GitHub Pages. The optional `anthropic` SDK is needed only to run the agent live with your own key.
- **AI tools:** Claude Code and Claude, as described below.

## AI use disclosure

- **Built with Claude Code** (Anthropic, Claude Opus 5.5). The author wrote the concept and the brief and made the product decisions. Claude Code did most of the implementation: dataset research and evaluation, the BOM pipeline, world model, fork runner, disruption and scoring logic and their calibration, agent loop, viewer, tests, benchmark and this README, iterating with the author.
- **Claude at runtime:** the agent in the demo is Claude (`claude-opus-5-5`), called through Claude Code's headless mode. Its answers are recorded verbatim in `agent/cache/` (each file holds the full conversation it answered) and replayed by default.
- **Not AI-generated:** the bills of materials (upstream open-hardware projects) and the worlds' verdicts (deterministic simulation code).
