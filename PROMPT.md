I'm building a custom server-agnostic New York map for FiveM roleplay servers (250–500 players,
serious New York street and civilian RP). So far I've built it with Claude (Claude Code). This
folder holds everything: the plan, the Python pipeline, the raw data and a 3D browser preview. I
want your honest, independent opinion before I decide how to finish it.

Start by reading HANDOFF.md, which has the full context. Then:
- Look through `pipeline/scripts`, starting with `common.py`, `layout_v6.py`, `build_v4.py` / `build_v6.py`, `city_terrain.py` and `layers.py`.
- Open the preview: run `python -m http.server 8000 --directory preview`, open http://localhost:8000 in your browser and look around (search, camera views, the Storefronts, Property and Crew blocks layers).
- Don't open CLAUDE_ESTIMATE.md until Part 4.

Ground rules:
- This is a review. Don't change any files in this folder. If you want to test something, copy it to a scratch folder first.
- Label everything as either verified (you ran it, read it or looked at it) or your judgement or guess.
- Be specific: name files and line numbers, and give numbers wherever you can.
- Don't go easy on the work and don't trash it. I want a straight assessment.
- Check claims about tools, licenses and FiveM, Cfx.re or Rockstar terms against current sources, and link them.
- Write in plain language. I'm the server owner, not a full-time developer.

## Part 1. Review
1. Is the core approach (real data, distances shrunk 4×, buildings kept at real size, 140 m blocks from 120 m real samples) sound for a FiveM map that 250–500 players use at once? What would you change about it?
2. Map design for serious New York gang and civilian RP: what works, what's missing, what should be removed or moved?
3. Pipeline quality: correctness, reproducibility and technical debt. Would you keep it, refactor it or rewrite it?
4. Risks with the FiveM, Cfx.re or Rockstar terms, or with data and asset licenses.
5. Your **top 10 problems**, ranked by impact, each with a concrete fix and a rough effort.

## Part 2. What must be fixed before real GTA asset work starts
Split it into "must fix first" and "can wait". Tell me what you would verify first (for example a
first drivable chunk in game) and how.

## Part 3. If you took over the project
Give your own time estimate, phase by phase, in a table, for two paces:
- (A) me working 10–15 hours a week.
- (B) me working 16 hours a day, with AI agents running around the clock.

For each:
- Hours of my time and calendar weeks.
- What you'd do in the first two weeks.
- What can't be automated.
- The most likely reasons it would run late.

## Part 4. Getting it done fastest with what I already pay for
My tools: **Claude Pro** (Claude Code), **Google AI Pro** (Antigravity: one Gemini quota group
with Neon, Carbon, Argon and Hydrogen, plus a separate Claude and GPT group with Claude Opus 5.5
and Sonnet 5.5), and **$100 in OpenAI Codex credits**.
1. How should the work be split across them? Which tool and model for which kind of task (for
   example cheap models like Hydrogen for routine jobs, stronger ones for GTA file formats and
   debugging)?
2. How do we stop two agents editing the same files? (Git branches, ownership of folders?)
3. Where will each tool's quota run out first, and what's the realistic total time with this setup?
4. Now open CLAUDE_ESTIMATE.md, compare it with yours, and explain where and why you differ.

## Format
- A heading for each part, and tables for the estimates.
- End with a five-sentence bottom line: is this on the right track, the single most important
  fix, how long to finish, and how to use my three AI subscriptions.
