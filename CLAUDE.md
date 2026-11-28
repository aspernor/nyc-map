# CLAUDE.md

Read and follow all rules in `@AGENTS.md` before making any edits.

Key reminders for Claude Code sessions:
- Do NOT read raw files inside `pipeline/dl_*/`, `pipeline/work/*.geojson`, or `preview/city-*.json` directly into context; write small Python inspection scripts using `D:\nyc-map-build\.venv\Scripts\python.exe -B` instead to preserve session quota.
- Keep edits strictly within your assigned module/worktree and run `D:\nyc-map-build\.venv\Scripts\python.exe -B -m pytest` before finishing.
- Never write large intermediate files to `C:\`; write build/work artifacts to `D:\nyc-map-build\`.
