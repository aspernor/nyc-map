# The Towns RP: compressed New York map (handoff package)

| File or folder | What it is |
|---|---|
| `PROMPT.md` | The review request to paste into Antigravity |
| `HANDOFF.md` | Full project context: goals, method, pipeline, numbers, known weaknesses, open decisions |
| `CLAUDE_ESTIMATE.md` | Claude's time estimate. The prompt asks the reviewer to open it last |
| `preview/` | The version 6 3D browser preview. Run `python -m http.server 8000 --directory preview` and open http://localhost:8000 (needs internet for three.js) |
| `pipeline/scripts/` | The Python pipeline (shapely, pyshp, pillow; see `pipeline/requirements.txt`) |
| `pipeline/work/` | Layout files the pipeline builds on (blocks, land, islands, bridges, landmarks, chosen projects) |
| `pipeline/dl_*` | Raw downloads: OpenStreetMap, Census outlines and water, terrain tiles, NYCHA boundaries |
| `pipeline/run_pipeline.ps1` / `.sh` | Rebuilds the version 6 data from the version 4 layout (about 15 minutes) |

Map data © OpenStreetMap contributors (ODbL). Shorelines from US Census cartographic and TIGER
files. Terrain from USGS-based elevation tiles. Housing boundaries from NYC Open Data.
