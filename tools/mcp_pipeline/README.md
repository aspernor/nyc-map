# map-mcp: the Phase 1 terrain loop as an MCP server

`map-mcp` is a local MCP server, using stdio and Python. It lets Gemini (Gemini CLI or Antigravity), or any MCP
client, run the Phase 1 citywide terrain loop the same way Claude does:

> build → inspect QA → fix the general compiler algorithm → rebuild → log the iteration, until compiler failures
> are 0 in every class.

It can also drive CodeWalker (`cw_compile.exe`, `cwshot` previews) and Blender (atlas-style shots and headless
bpy scripts).

- **Design decisions** (edges, roads, piers, seams, coast, QA, history, rejected approaches):
  [`PHASE1_DECISIONS.md`](PHASE1_DECISIONS.md). The server also serves it as the `get_decisions` tool, the
  `map://decisions` resource, and part of the `keep_working` prompt.
- **Operating rules** (no patchwork, principled QA fixes, log every iteration, no commits, D: only, no brands):
  the `get_operating_rules` tool, the `map_rules` prompt, and `map://rules`.

## 1. Setup

The server runs in the build venv, which already has the official MCP Python SDK. `mcp` 2.3.0 is installed in
`D:\nyc-map-build\.venv`; in 2.x, FastMCP is called `MCPServer`, and `server.py` supports both 1.x and 2.x. To
reinstall:

```powershell
$env:TEMP='D:\nyc-map-build\tmp'; $env:TMP='D:\nyc-map-build\tmp'; D:\nyc-map-build\.venv\Scripts\python.exe -m pip install --cache-dir D:\nyc-map-build\pip_cache "mcp>=1.2"
```

Check that it starts. It waits on stdin; press Ctrl+C to stop it:

```powershell
D:\nyc-map-build\.venv\Scripts\python.exe -B C:\Users\Joshua\nyc-map\tools\mcp_pipeline\server.py
```

### Gemini CLI: `~/.gemini/settings.json`

Add this under `mcpServers`, merged with any other servers you have:

```json
{
  "mcpServers": {
    "map-mcp": {
      "command": "D:\\nyc-map-build\\.venv\\Scripts\\python.exe",
      "args": ["-B", "C:\\Users\\Joshua\\nyc-map\\tools\\mcp_pipeline\\server.py"],
      "cwd": "C:\\Users\\Joshua\\nyc-map",
      "env": {
        "TEMP": "D:\\nyc-map-build\\tmp",
        "TMP": "D:\\nyc-map-build\\tmp",
        "PYTHONIOENCODING": "utf-8",
        "PYTHONDONTWRITEBYTECODE": "1"
      },
      "timeout": 600000,
      "trust": true
    }
  }
}
```

- **`"trust": true`** skips the per-call confirmation, so "keep working until it's perfect" can run unattended.
  This is safe because the server enforces its own scope (section 3). Set it to `false` to approve every call.
- **`timeout`** is in ms. Long work never blocks a call: builds, the atlas, pytest and renders are background
  jobs.

Start `gemini` **in `C:\Users\Joshua\nyc-map`**, then:

- `/mcp` lists `map-mcp` with its 45 tools and 2 prompts.
- `/keep_working` (the MCP prompt) loads the rules, the decisions and the live scorecard, and starts the loop.
  Add a focus if you like: `/keep_working focus="PIT_CRATER first"`.
- Plain words work too: *"use map-mcp and keep working on the map until it's perfect"*. The repo's
  [`GEMINI.md`](../../GEMINI.md) tells Gemini what that means.
- In Gemini CLI, `@` is for **files** (`@src/gis/phase1_waterfront.py`), so refer to the server by name in plain
  words rather than as `@map-mcp`.

### Antigravity: `~/.gemini/config/mcp_config.json`

Antigravity reads its MCP servers from this file. Use the same entry:

```json
{
  "mcpServers": {
    "map-mcp": {
      "command": "D:\\nyc-map-build\\.venv\\Scripts\\python.exe",
      "args": ["-B", "C:\\Users\\Joshua\\nyc-map\\tools\\mcp_pipeline\\server.py"],
      "cwd": "C:\\Users\\Joshua\\nyc-map",
      "env": {"TEMP": "D:\\nyc-map-build\\tmp", "TMP": "D:\\nyc-map-build\\tmp", "PYTHONIOENCODING": "utf-8"}
    }
  }
}
```

Then, in the agent panel: *"@map-mcp keep working on the map until it's perfect"*.

### Grok, or any remote client: Streamable HTTP + ngrok

This works like `npx @modelcontextprotocol/server-everything streamableHttp` + `ngrok http 3001`.

The HTTP server is **stateless**, with plain JSON replies. It keeps no sessions, so a restart never strands a
client with a dead session id. That used to cause `404` / `401` replies and stalled chats. A session close
(`DELETE`) always gets `200`, and a session `GET` stream gets `405`. Images go out as JPEG (≤ 1024 px) and JSON
is compact, to keep the client's context small.

1. **Start the server over HTTP** on `127.0.0.1:3002`:

   ```powershell
   C:\Users\Joshua\nyc-map\tools\mcp_pipeline\start_http.cmd
   ```

   This is `server.py --transport http --port 3002 --show-key`.
   - Use `--transport sse` for `/sse` and `--port` to pick another port.
   - `--rotate-key` makes a new key, and the old link stops working.
2. **Tunnel it** in a second window:

   ```powershell
   ngrok http 3002
   ```

   - The server window then prints the exact link to paste:
     `ngrok tunnel found. Grok MCP link (URL only, leave OAuth empty): https://<ngrok-host>/<key>/mcp`.
   - You can also print it any time with
     `D:\nyc-map-build\.venv\Scripts\python.exe -B C:\Users\Joshua\nyc-map\tools\mcp_pipeline\server.py --link`.
   - A free ngrok account runs one agent at a time. Either stop the `ngrok http 3001` you use for
     server-everything, or put both ports in your ngrok config and run `ngrok start --all`.
3. **In Grok**, paste that link as the server URL. **Leave Client ID and Client secret empty.** No OAuth is
   needed, because the key is inside the link.

**The link is the secret.** The server can edit files and run builds, and the ngrok URL is public, so every
request must carry the access key.

- **Link-only (Grok):** `https://<host>/<key>/mcp`. The key is the first path segment.
- **Clients that can send headers:** `https://<host>/mcp` + `Authorization: Bearer <key>` (or `X-API-Key`).
- **Fallback:** `https://<host>/mcp?key=<key>`.
- Anything else gets **401**. `/.well-known/*` answers 404, so clients that probe for OAuth see that none is
  needed.

The key is created on first start in `D:\nyc-map-build\tmp\mcp\mcp_http_secret.txt`, and map-mcp's own file
tools refuse to read it. `MAP_MCP_KEY` overrides it.

The SDK's localhost-only Host check is off in HTTP mode, so the ngrok Host header is accepted; the key is the
protection instead. `--no-auth` is allowed only on 127.0.0.1.

- Don't share the link.
- Rotate the key (`--rotate-key`) if it leaks.
- Stop the server (Ctrl+C) and ngrok when you are done.

Both modes run the same tools. stdio (Gemini) and HTTP (Grok) can run at the same time; they share the job
folder and the 2-job limit.

## 2. Tools (45), prompts (2), resources (2)

| Group | Tool | What it does |
|---|---|---|
| Rules | `get_operating_rules` | Hard rules + the loop + AGENTS.md + CLAUDE.md |
| | `get_decisions` | PHASE1_DECISIONS.md |
| Files | `read_files` | Up to 10 text files in one call (first ≤ 400 lines each) |
| | `read_file` | **Any file** under the repo or `D:\nyc-map-build`. Text is paged (≤ 60k chars per call). PNG/JPG come back **as images**; .npy/.npz as shape + stats. Raw data and files > 8 MB return metadata + preview first; `full=true` pages through them (streamed). |
| | `list_dir`, `search_files` | Listing and regex search. Secrets are hidden. Search skips caches and .git, and skips raw data unless you search inside a raw folder. |
| | `write_file`, `edit_file` | **Any file** under the repo or `D:\nyc-map-build`. The previous version is backed up; .py is syntax-checked; .json must parse. |
| | `check_python` | Syntax check |
| | `git_diff` | Read-only diff |
| Pipeline | `phase1_build` | `phase1_build_terrain.py --stages … [--resume-compose] [--eps]` as a background job. Refuses while another Phase 1 build runs on the machine. |
| | `phase1_atlas` | `build_atlas()`: every Blender shot, the maps and the PDF |
| | `phase1_report` | `phase1_report.py` → PHASE1_REPORT.md |
| Jobs | `job_status` (optional wait ≤ 300 s), `job_log` (tail / grep), `job_list`, `job_cancel` (kills the tree), `job_images` (a job's PNGs as images), `external_processes` (builds, pytest, Blender, CodeWalker running on the machine) | |
| QA | `scorecard` | F/G per class, totals, probes, accuracy, cracks, CodeWalker ok, **delta vs the last logged iteration** |
| | `anomalies` | Worst first; filter by class, status, landmass, or near an XY |
| | `anomaly`, `probes`, `qa_report_section` | |
| | `iteration_log`, `iteration_log_append` | The scorecard is stamped from the live QA report |
| | `waterfront_plan` | Summary, or paged runs / piers / gates |
| | `grid_probe_many` | Up to 25 points in one call (values at each point, optional small window). Saves tool calls. |
| | `grid_fields`, `grid_probe` | Window of Z / Zsrc / owner / d_in / corridor / … and the QA grids Zm, slope and v_CLASS around an XY, via mmap. Rows are north first. |
| | `crop_render` | Hillshade PNG of any box. Base: Z / Zsrc / Zm / diff / slope. Drawn on top: edge types, piers, roads, railings, fences, gates, trees, seams, walls, sector grid, anomaly boxes, probes, scale. |
| CodeWalker | `cw_phase1_report` | The build's compile report |
| | `cw_compile`, `cw_dump` | `cw_compile.exe compile / dump`; binary output stays on `D:\nyc-map-build` |
| | `cw_dump_summary` | |
| | `cw_preview` | `qa_shots/cw_preview.py`: slot renders, custom cam, `--check` gate, `--stop`. `--accept` is **not** exposed. |
| Blender | `blender_phase1_shots` | Atlas-style Workbench renders of the compiled sectors for probe / anomaly / overview ids or custom cameras. Only the needed sectors are loaded; ~10 s. |
| | `blender_run_script` | Headless bpy script from `tmp\mcp\scripts`; PNGs come back via `job_images` |
| GTA V game files (read-only) | `game_info` | The install folder, its top-level `.rpf` archives, index state |
| | `game_archetypes` | Search all ~130k game models by name regex / `.ytyp` path / size; returns size in metres + source archive |
| | `game_export_models` | Export 1-60 models (high LOD) as OBJ + DDS into a job folder on D: (`propdump.exe`, ~1-2 min) |
| | `game_index_refresh` | Rebuild the model index after a game update (`propdump --list`) |
| Commands | `run_command` | Any command line (cmd.exe, or `shell="powershell"`), cwd under either root. A leading `python` is the build venv. ≤ 300 s in the foreground (exit code + last 20k chars), or `background=true` for a job. |
| | `run_python` | The build venv's python (not Blender's) on inline `code` (saved in `tmp\mcp\py`) or a `script` path, with args |
| Tests | `run_pytest` | Whole suite, or a file or node id under `tests/`. The known unrelated failure in `test_phase2_slot_compiler_and_enhanced.py` is deselected by default. |

**Prompts:**

- `keep_working(focus?)`: rules + decisions + live scorecard + "start the loop".
- `map_rules`: the rules only.

**Resources:** `map://rules`, `map://decisions`.

## 3. Safety model (decisions taken for this server)

- **Secrets are never exposed.**
  - Denied for read, write, list and search, by name: `server.cfg`, `server*.cfg`, `.env*`, `*.key`, `*.pem`,
    `*.pfx`, `id_rsa*`, `*secret*`, `*credential*`, `*api_key*`, `*token*.json`, `settings.local.json`,
    `google_accounts.json`.
  - Denied by folder: `.git`, `.ssh`, `.gemini`, `.claude`, `.aws`.
  - A file whose **content** holds an actual key value (FiveM `cfxk_…`, `sv_licenseKey <value>`, Google `AIza…`,
    `sk-…`, `ghp_…`, private-key blocks) is refused even if its name is harmless. Writes that would plant such a
    value are refused too. Quoted key-like assignments are redacted in any output.
- **Full read + write access to both roots**, `C:\Users\Joshua\nyc-map` and `D:\nyc-map-build`, by the user's
  decision.
  - That includes AGENTS.md, generated output and this server's own code.
  - The only exceptions are the secrets above and `.git` internals.
  - Nothing outside the two roots is reachable, except the game folder below.
- **Commands** (`run_command` / `run_python`) can run anything, so their guards are best effort:
  - Refused: commands or inline code that name a secret file (`server.cfg`, `.env`, key files, `.git` internals);
    `git commit / push / reset / checkout / stash / ...` (read-only git is fine); commands that modify the game
    folder; a cwd outside the two roots.
  - Secret values in any output are redacted.
- **GTA V Enhanced install is read-only**: `D:\Program Files (x86)\Epic Games\GTAVEnhanced` (override with
  `MAP_MCP_GTA_DIR`).
  - Loose files can be listed and read; `.rpf` archives are encrypted binaries, so their contents are reached
    through `game_archetypes` / `game_export_models`, which write only to `D:
yc-map-build	mp\mcp\jobs`.
  - Never writable: a stray write there could corrupt the install or trip BattlEye, and Epic would need a full
    verify / re-download.
  - Every overwrite is backed up under `D:\nyc-map-build\tmp\mcp\backups\<timestamp>\`.
  - The operating rules still tell the agent to fix the compiler, not to edit generated output or QA baselines
    to make numbers pass.
- **Raw data is previewed first.** `pipeline/dl_*`, `pipeline/work/*.geojson`, `preview/city-*.json`,
  `D:\nyc-map-build\raw_data` and `D:\nyc-map-build\dl_*` (and any file > 8 MB) return size, shape, dtype and a
  ≤ 1.5 KB sample.
  - `read_file(full=true)` pages through them, streamed, at ≤ 60k chars per call. This keeps the context budget
    sane (CLAUDE.md).
  - Pickles are never unpickled from user-given paths.
- **Processes.**
  - Every child process uses `D:\nyc-map-build\.venv\Scripts\python.exe -B`, with `TEMP` / `TMP` =
    `D:\nyc-map-build\tmp`, `PYTHONPATH` = repo, and UTF-8 output.
  - At most **2 jobs** run at once. Only one Phase 1 build or atlas runs at a time, and a build started by
    another agent blocks new ones (`force=true` overrides).
  - Jobs are detached, with `job.json`, `log.txt` and `exit.json` under `D:\nyc-map-build\tmp\mcp\jobs\<id>`,
    so status survives a server restart.
- **No git writes.** Only `git diff` is exposed. The rules tell the agent never to commit, push, stash or
  switch branches.
- **CodeWalker output** must stay under `D:\nyc-map-build`, because it is binary.
  - Use `tmp\mcp` for experiments. The live `stream` / `stream_enhanced` and the binary caches are rewritten by
    every build.
  - `cw_preview --accept` is withheld, because accepting a baseline needs a reviewer to look at every shot
    (`skills/map-change-verify`).
- **Generic Blender scripts** can be any `.py` under either root (`D:\nyc-map-build\tmp\mcp\scripts` is the
  convention). They run headless with `--factory-startup` and write into their job's `out\` folder.

Gemini's **own** file and shell tools are outside this server's control. The repo's `.geminiignore` hides the
key files from Gemini CLI's file tools. For unattended runs, consider excluding the built-in shell in
`~/.gemini/settings.json` with `"excludeTools": ["run_shell_command"]`, so all work goes through `map-mcp`.

## 4. Files

| File | Role |
|---|---|
| `server.py` | MCP wiring (tools, prompts, resources); entry point (`--transport stdio\|http\|sse`) |
| `http_serve.py`, `start_http.cmd` | Streamable HTTP / SSE + access-key gate, for Grok via ngrok |
| `config.py` | Paths, python, env, limits |
| `policy.py` | Read / write / deny / raw-data rules |
| `files.py` | File tools |
| `jobs.py` + `runner.py` | Background jobs |
| `pipeline.py` | Build / atlas / report / pytest / CodeWalker / Blender launchers |
| `game.py`, `drivers/game_index.py` | GTA V game files: archetype index search, model export |
| `shell.py` | `run_command` / `run_python` and their guards |
| `qa.py` | Scorecard, anomalies, log, waterfront, grid probe, crop render |
| `drivers/atlas.py`, `drivers/phase1_shots.py` | Job entry points |
| `rules.py` | Rules text |
| `PHASE1_DECISIONS.md` | The design record |

The smoke test is `tests/test_mcp_pipeline_smoke.py`. It calls the functions directly; no Gemini is needed:

```powershell
$env:TEMP='D:\nyc-map-build\tmp'; $env:TMP='D:\nyc-map-build\tmp'; D:\nyc-map-build\.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider tests/test_mcp_pipeline_smoke.py
```
