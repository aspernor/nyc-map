# Claude's time estimate (for comparison: open this only after writing your own)

Made on 2026-11-27 for the scope in HANDOFF.md. It's a judgement, not a measurement.

## Totals
- **Part-time** (owner 10–15 h/week, Claude doing most of the coding): **32–49 weeks, most likely about 9 months**.
- **Flat out** (owner 16 h/day, agents running around the clock): **11–18 weeks, about 3–4 months**.
- **Launch-first option** (core city, shared shells for most interiors plus about 15 custom
  ones; upstate, City Island, New Jersey and the remaining interiors added after launch):
  6–9 months part-time, or 2–3½ months flat out.
- Owner's time, part-time: roughly 320–735 hours, mostly in-game testing and judging how it looks.

## By phase
| # | Phase | Part-time | 16 h/day + agents |
|---|---|---|---|
| 1 | Setup on the owner's PC | 1 week | 1–2 days |
| 2 | Pipeline and first test chunk on real hills | 4–6 weeks | 1½–2½ weeks |
| 3 | Buying and converting assets (runs alongside phase 2) | 3–4 weeks | 1–1½ weeks |
| 4 | Building styles | 2–3 weeks | 4–7 days |
| 5 | Whole city plus upstate country | 5–7 weeks | 2–3 weeks |
| 6 | Bridges, tunnels, elevated subway, projects, landmarks, Coney Island and the Rockaways | 6–9 weeks | 2–3 weeks |
| 7 | Street props, night lighting, parking, RP props | 3–5 weeks | 1–1½ weeks |
| 8 | GPS road paths, including ramps and country roads | 1–2 weeks | 2–4 days |
| 9 | Minimap with street names and postals, water | 2 weeks | 3–5 days |
| 10 | Interiors: about 40 key places plus shared shells | 4–8 weeks | 1½–3 weeks |
| 11 | Testing, performance and fixes | 4–6 weeks | 1½–2 weeks |
| | **Total** | **32–49 weeks** | **11–18 weeks** |

Milestones (part-time): first chunk drivable at weeks 5–7 (go/no-go); whole city drivable at
weeks 12–17; finished at weeks 32–49.

## What moves it most
- **Phase 2 is the wildcard.** If GTA's file formats fight the pipeline, it could take twice as long.
- **Interiors:** buying ready-made interiors (licenses checked) is faster than building them.
- **Server scripts:** replacing Los Santos means moving every job, shop, garage and door
  script to new coordinates. That's on top of the map work.
- **The test loop:** each export, load and check round takes minutes no matter how many agents run.
- **Cost of the flat-out pace:** it needs pay-per-use API billing. A rough guess is $100–300+ a
  day on a frontier model. Measure it in the first week.

## Extra AI capacity
The extra tools speed up self-contained side tools that run in parallel, not the main
pipeline or the in-game testing:
- **Codex credits and Antigravity:** a postal and 911 resource, a test bot, a GPS road-path
  writer, asset batch scripts, and license checks.
- **Claude Code:** keeps the pipeline and the decisions.
- **Effect:** perhaps a few weeks off the part-time estimate, not months.
- **Prerequisite:** the project needs to be a Git repository, with each agent on its own branch
  and its own files.
