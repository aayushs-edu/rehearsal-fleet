# Demo video: shot list (target 1:45)

Record at 1920x1080. Start `python -m fleet.demo`, then open `http://127.0.0.1:8765/?pace=2.2` so each recorded agent turn stays on screen for about 2 seconds (the worlds themselves are never slowed). Do one dry run first so the page and fonts are cached.

| Time | On screen | Voice-over (suggested) |
|---|---|---|
| 0:00-0:12 | Viewer before the run, on the empty panel. Pan across the header: `world/base.rl`, 1.5 MB, 1,558 nodes, 17 boards, 729 real parts. | "Before he makes a move, Doctor Strange looks at fourteen million futures. Your AI agent looks at none." *(beat)* "So we gave it two hundred." |
| 0:12-0:22 | Press **Run rehearsal**. The goal appears: save $150k a year on distributor accounts. | "This is a small electronics maker built from real bills of materials: 17 open-hardware boards, 729 real parts, stored in one Relate file. Finance wants $150k a year saved." |
| 0:22-0:38 | Claude's two Cypher queries appear in the feed; open one with **Show rows**. | "The agent is Claude. It reads the graph with Cypher: which parts lose every source if we drop three distributors, and which are left with only one." |
| 0:38-0:48 | Plan 1 card: close Avnet, Arrow, Future; $218,650 a year. | "It proposes closing three accounts, and re-lists the one part that would lose every supplier. On paper, every part still has a supplier." |
| 0:48-1:00 | The panel fills: 200 tiles in about half a second, red X-outs appear. Counter lands on **49**. | "Before anything is written, the plan runs in 200 forked worlds of the database, each hit by a different disruption. In 49 of them, the plan breaks something." |
| 1:00-1:15 | Click a red tile. The path draws: Farnell DC flooding, Farnell, Bourns CDSOD323-T36S, Glasgow Interface Explorer, SO-24462, Vantor Agritech. Point at "The plan dropped Arrow". | "Every red world explains itself, read from the fork's graph: a flood at Farnell, a Bourns diode runs short, a board can't be built, a strategic customer's order is missed. The plan had dropped this part's backup supplier." |
| 1:15-1:30 | Claude's round-2 query and Plan 2 ($164,874 a year); the panel refills all green: **0 of 200**. | "Claude reads the failures, prices safety stock for every part the cut left with a single supplier, and still clears the savings target. Rerun: zero of 200 worlds fail." |
| 1:30-1:40 | "Committed to world/company.rl" card; footer: 400 forked worlds in about a second. | "Only now is the real store written. 400 worlds in about a second, on one machine, from one Relate file." |
| 1:40-1:45 | Hold on the green panel and the title. | "Strange needed one future that worked. Ours had to work in all two hundred." |

Notes
- Keep the Doctor Strange line spoken only: no film clips, music or imagery. The rules require every third-party element in the video to be licensed.
- Optional, if there is time at 1:15: press **Save world 4 as a .rl file** to show that any rehearsed world can be written out and opened with `relate.connect`.
- Say once, clearly, that the agent's answers are replayed from the recording and the forks run live.
- If you re-record agent answers (`RF_LLM=claude-cli`), the plans and counts may change; update the voice-over to match the new run.
