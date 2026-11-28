# Demo video: shot list (target 1:45)

Record at 1920x1080. Start `python -m fleet.demo`, then open `http://127.0.0.1:8765/?pace=2.2` so each recorded agent turn stays on screen for about 2 seconds (the forks are never slowed). Do one dry run first so the page and fonts are cached.

| Time | On screen | Voice-over (suggested) |
|---|---|---|
| 0:00-0:12 | Viewer before the run. Pan across the header: `world/base.rl`, 1.5 MB, 1,558 nodes, 17 boards, 729 real parts. | "AI agents are starting to make real changes: close a supplier, retire a service. They reason about consequences in text, and they miss the third-order effects. Rehearsal Fleet makes the agent rehearse first." |
| 0:12-0:22 | Press **Run rehearsal**. The goal appears: save $150k a year on distributor accounts. | "This is a small electronics maker built from real bills of materials: 17 open-hardware boards, 729 real parts, stored in one Relate file. Finance wants $150k a year saved." |
| 0:22-0:38 | Claude's two Cypher queries appear in the feed; open one with **Show rows**. | "The agent is Claude. It reads the graph with Cypher: which parts lose every source if we drop three distributors, and which are left with only one." |
| 0:38-0:48 | Plan 1 card: close Avnet, Arrow, Future; $218,650 a year. | "It proposes closing three accounts, and re-lists the one part that would lose every supplier. On paper, every part still has a supplier." |
| 0:48-1:00 | The panel fills: 200 tiles in about 1.5 seconds, red X-outs appear. Counter lands on **49**. | "Before anything is written, the plan runs in 200 forked copies of the world. Each copy is a real copy of the .rl file, hit by a different disruption, scored, and deleted." |
| 1:00-1:15 | Click a red tile. The path draws: Farnell DC flooding, Farnell, Bourns CDSOD323-T36S, Glasgow Interface Explorer, SO-24462, Vantor Agritech. Point at "The plan dropped Arrow". | "Every red world explains itself, read from the fork's graph: a flood at Farnell, a Bourns diode runs short, a board can't be built, a strategic customer's order is missed. The plan had dropped this part's backup supplier." |
| 1:15-1:30 | Claude's round-2 query and Plan 2 ($164,874 a year); the panel refills all green: **0 of 200**. | "Claude reads the failures, prices safety stock for every part the cut left with a single supplier, and still clears the savings target. Rerun: zero of 200 worlds fail." |
| 1:30-1:40 | "Committed to world/company.rl" card; footer: 400 forked worlds in about 3 s. | "Only now is the real store written. 400 worlds in about three seconds, on one machine." |
| 1:40-1:45 | Hold on the green panel and the title. | "Before your agent touches the real world, it rehearses in 200 copies of it." |

Notes
- Say once, clearly, that the agent's answers are replayed from the recording and the forks run live.
- If you re-record agent answers (`RF_LLM=claude-cli`), the plans and counts may change; update the voice-over to match the new run.
