"""Smoke tests for tools/mcp_pipeline (map-mcp): the tool functions are called directly, no MCP client needed.
Covers the file policy (denylist, write scope, raw-data previews, images), the QA readers, the grid probe, the
crop render, the job runner and the server's tool registration. Data-dependent tests skip when the Phase 1 build
outputs are absent."""
from __future__ import annotations

import asyncio
import json

import numpy as np
import pytest

from tools.mcp_pipeline import files as FL
from tools.mcp_pipeline import jobs as J
from tools.mcp_pipeline import policy as P
from tools.mcp_pipeline import qa as QA
from tools.mcp_pipeline.config import MASTER, MCP_TMP, PY, QA_REPORT, REPO, WATERFRONT_PLAN

needs_qa = pytest.mark.skipif(not QA_REPORT.is_file(), reason="Phase 1 QA report not built")
needs_master = pytest.mark.skipif(not (MASTER / "Z.npy").is_file(), reason="Phase 1 master grids not built")
PNG_SIG = b"\x89PNG\r\n\x1a\n"


@pytest.fixture
def scratch():
    d = MCP_TMP / "smoke_test"
    d.mkdir(parents=True, exist_ok=True)
    yield d
    for p in sorted(d.rglob("*"), reverse=True):
        p.unlink() if p.is_file() else p.rmdir()


# ================================================================================================ file policy
@pytest.mark.parametrize("path", [
    r"D:\nyc-map-build\fxserver\server-data\server.cfg",
    str(REPO / ".env"),
    str(REPO / ".git" / "config"),
    str(REPO / "config" / "server_dev.cfg"),
    str(REPO / "secrets.json"),
    str(REPO / "id_rsa"),
])
def test_denylist_blocks_read(path):
    with pytest.raises(P.PolicyError):
        FL.read_file(path)


def test_denylist_blocks_write_and_listing(scratch):
    with pytest.raises(P.PolicyError):
        FL.write_file(str(scratch / "server.cfg"), "x")
    (scratch / "server.cfg").write_text("hidden", encoding="utf-8")
    (scratch / "ok.txt").write_text("visible", encoding="utf-8")
    names = [e["path"] for e in FL.list_dir(str(scratch))["entries"]]
    assert "ok.txt" in names and "server.cfg" not in names
    hits = FL.search_files("hidden|visible", str(scratch))["hits"]
    assert [h["file"].endswith("ok.txt") for h in hits] == [True]


def test_secret_content_is_refused_and_redacted(scratch):
    fake = "cfx" + "k_" + "A1b2C3d4E5f6G7h8J9k0"          # built at runtime so this file holds no key literal
    p = scratch / "notes.txt"
    p.write_text(f"line one\nsv_licenseKey {fake}\n", encoding="utf-8")
    with pytest.raises(P.PolicyError):
        FL.read_file(str(p))
    assert FL.search_files("line one", str(scratch))["hits"] == []
    with pytest.raises(P.PolicyError):
        FL.write_file(str(scratch / "planted.txt"), f"sv_licenseKey {fake}")
    assert fake not in P.redact(f"x {fake} y")


def test_outside_roots_refused():
    with pytest.raises(P.PolicyError):
        FL.read_file(r"C:\Windows\win.ini")


def test_write_scope(scratch):
    # both roots are fully writable (user decision); only secrets, .git internals and other drives are refused
    for bad in (REPO / ".git" / "config", REPO / ".env", P.resolve(r"D:\nyc-map-build\fxserver\server-data\server.cfg"),
                P.resolve(r"C:\Windows\x.txt"), P.resolve(r"C:\Users\Joshua\Desktop\x.txt")):
        with pytest.raises(P.PolicyError):
            P.check_write(bad)
    for ok in (REPO / "src" / "gis" / "x.py", REPO / "README.md", REPO / "AGENTS.md", REPO / "builds" / "x.json",
               REPO / "tools" / "mcp_pipeline" / "x.py", REPO / "pipeline" / "dl_x" / "a.txt",
               P.resolve(r"D:\nyc-map-build\cache\x.json"), scratch / "x.bin"):
        assert P.check_write(ok)
    r = FL.write_file(str(scratch / "m.py"), "a = 1\n")
    assert r["syntax"]["ok"]
    r = FL.edit_file(str(scratch / "m.py"), "a = 1", "a = (")
    assert not r["syntax"]["ok"]
    assert r["backup_of_previous"]
    with pytest.raises(ValueError):
        FL.edit_file(str(scratch / "m.py"), "not there", "x")
    with pytest.raises(ValueError):
        FL.write_file(str(scratch / "bad.json"), "{not json")



def test_game_folder_is_read_only():
    from tools.mcp_pipeline.config import GAME
    assert GAME not in P.WRITE_ROOTS
    for bad in (GAME / "x.txt", GAME / "common.rpf", GAME / "mods" / "update.rpf"):
        with pytest.raises(P.PolicyError):
            P.check_write(bad)
        with pytest.raises(P.PolicyError):
            FL.write_file(str(bad), "x")
    assert P.check_read(GAME / "common.rpf")


@pytest.mark.skipif(not __import__("tools.mcp_pipeline.config", fromlist=["GAME"]).GAME.is_dir(),
                    reason="GTA V Enhanced not installed")
def test_game_info_and_archetypes():
    from tools.mcp_pipeline import game as G
    info = G.info()
    assert info["exists"] and info["writable"] is False
    assert any(r["name"].lower() == "common.rpf" for r in info["top_level_rpfs"])
    if info["index"]["path"]:
        r = G.archetypes("^prop_bench", limit=5)
        assert r["matches"] > 0 and len(r["archetypes"]) <= 5
        assert all(a["name"].startswith("prop_bench") for a in r["archetypes"])
    with pytest.raises(ValueError):
        G.export_models(["../evil"])
    with pytest.raises(ValueError):
        G.export_models([])


def test_raw_data_is_preview_only(scratch):
    assert P.is_raw(REPO / "pipeline" / "dl_terrain" / "a" / "b.tif")
    assert P.is_raw(REPO / "pipeline" / "work" / "lots.geojson")
    assert P.is_raw(REPO / "preview" / "city-nyc.json")
    assert P.is_raw(P.resolve(r"D:\nyc-map-build\raw_data\nyc\x.csv"))
    assert not P.is_raw(REPO / "pipeline" / "scripts" / "phase1_build_terrain.py")
    raw = [p for p in (P.resolve(r"D:\nyc-map-build\raw_data")).rglob("*.csv")][:1] \
        if P.resolve(r"D:\nyc-map-build\raw_data").is_dir() else []
    if raw:
        r = FL.read_file(str(raw[0]))
        assert r["preview_only"] and "content" not in r and len(r.get("head_sample", "")) <= FL.PREVIEW_CHARS
        r = FL.read_file(str(raw[0]), offset=2, limit=5, full=True)     # explicit paging is allowed
        assert r["from_line"] == 2 and r["to_line"] <= 6 and len(r["content"]) <= FL.TEXT_MAX_CHARS


def test_big_file_paging(scratch, monkeypatch):
    p = scratch / "big.txt"
    p.write_text("".join(f"row {i}\n" for i in range(1, 2001)), encoding="utf-8")
    monkeypatch.setattr(P, "BIG_FILE_BYTES", 1000)
    assert FL.read_file(str(p))["preview_only"]
    r = FL.read_file(str(p), offset=1500, limit=10, full=True)
    assert r["content"].splitlines()[0].endswith("row 1500") and r["next_offset"] == 1510


def test_read_text_and_paging():
    r = FL.read_file("AGENTS.md", offset=1, limit=3)
    assert r["from_line"] == 1 and r["to_line"] == 3 and r["next_offset"] == 4 and "AGENTS.md" in r["content"]


def test_read_png_as_image(scratch):
    from PIL import Image
    p = scratch / "img.png"
    Image.new("RGB", (3000, 200), (10, 200, 30)).save(p)
    r = FL.read_file(str(p))
    assert r["image"].startswith(PNG_SIG)
    from io import BytesIO
    assert max(Image.open(BytesIO(r["image"])).size) <= FL.IMAGE_MAX_PX


# ================================================================================================ QA readers
@needs_qa
def test_scorecard_and_anomalies():
    sc = QA.scorecard()
    for c in ("CLIFF_WATERFALL", "PIT_CRATER", "INLAND_FLOOD", "SEAM_STEP", "ROAD_SLANT_OR_GRADE", "TILE_CRACK",
              "COAST_CLIFF", "MESH_ERROR_SPIKE"):
        assert c in sc["scorecard"] and sc["compact"][c].endswith("G")
    assert sc["compiler_failures_total"] == sum(v["compiler_failures"] for v in sc["scorecard"].values())
    an = QA.anomalies(limit=300)["anomalies"]
    scores = [a["score"] for a in an]
    assert scores == sorted(scores, reverse=True)
    f = QA.anomalies(status="COMPILER_FAILURE", limit=300)
    assert all(a["status"] == "COMPILER_FAILURE" for a in f["anomalies"])
    if an:
        one = QA.anomaly(an[0]["id"])
        assert one["threshold"] == json.loads(QA_REPORT.read_text(encoding="utf-8"))["thresholds"][one["class"]]
        cls = QA.anomalies(cls=an[0]["class"], limit=300)["anomalies"]
        assert cls and all(a["class"] == an[0]["class"] for a in cls)
    assert QA.probes()["count"] == 45


@needs_qa
def test_iteration_log_roundtrip(tmp_path, monkeypatch):
    log = tmp_path / "log.json"
    log.write_text(json.dumps([{"iteration": 4, "title": "t", "findings": ["a"], "fixes": ["b"],
                                "scorecard": {"PIT_CRATER": "9F/1G"}}]), encoding="utf-8")
    monkeypatch.setattr(QA, "ITER_LOG", log)
    with pytest.raises(ValueError):
        QA.iteration_log_append("x", [], ["y"])
    r = QA.iteration_log_append("next", ["found"], ["fixed"], regression="none", remaining="pits")
    assert r["appended"]["iteration"] == 5 and r["appended"]["scorecard"]["PIT_CRATER"].endswith("G")
    assert QA.iteration_log()["iterations"] == 2 and QA.iteration_log(1)["entries"][0]["title"] == "next"


@pytest.mark.skipif(not WATERFRONT_PLAN.is_file(), reason="waterfront plan not built")
def test_waterfront_plan():
    s = QA.waterfront_plan()
    assert set(s["km_by_type"]) <= {"esplanade", "port", "beach"} and s["piers"] > 0
    pg = QA.waterfront_plan("piers", limit=3)
    assert len(pg["items"]) <= 3 and all("geometry" not in p for p in pg["items"])


# ================================================================================================ grids + render
@needs_master
def test_grid_probe_matches_master():
    from src.gis import phase1_grid as G
    x, y = 100, 200
    r = QA.grid_probe(x, y, radius=3, fields=["Z", "owner", "corridor"])
    assert len(r["fields"]["Z"]) == 7 and len(r["fields"]["Z"][0]) == 7
    Z = np.load(MASTER / "Z.npy", mmap_mode="r")
    assert abs(r["at_center"]["Z"] - float(Z[y - G.Y0, x - G.X0])) < 1e-3
    assert r["fields"]["Z"][3][3] == round(float(Z[y - G.Y0, x - G.X0]), 2)
    assert r["y_rows_north_first"][0] > r["y_rows_north_first"][-1]
    with pytest.raises(ValueError):
        QA.grid_probe(1e6, 0)


@needs_master
def test_crop_render_png():
    r = QA.crop_render(0, 0, 300, 200, base="Z")
    assert r["png"].startswith(PNG_SIG) and r["size_px"][0] >= 600
    r2 = QA.crop_render(0, 0, 300, 200, base="diff", overlays=["sectors", "scale"], max_px=400)
    assert r2["png"].startswith(PNG_SIG) and max(r2["size_px"]) <= 400
    with pytest.raises(ValueError):
        QA.crop_render(9000, 9000, 9500, 9500)        # outside the grid


# ================================================================================================ jobs + server
def test_background_job_roundtrip():
    st = J.start("smoke", [str(PY), "-B", "-c", "import os; print('hello', os.environ['TEMP'])"], label="smoke")
    st = J.wait(st["id"], 60)
    assert st["status"] == "succeeded", J.tail(st["id"])["tail"]
    t = J.tail(st["id"])["tail"]
    assert "hello" in t and "nyc-map-build" in t


def test_pytest_target_validation():
    from tools.mcp_pipeline import pipeline as PL
    for bad in ("../x.py", "tests/x.py; rm -rf", "src/gis/phase1_grid.py"):
        with pytest.raises(ValueError):
            PL.run_pytest(bad)


def test_http_key_gate():
    from tools.mcp_pipeline.http_serve import KeyAuth
    gate = KeyAuth(None, "s3cret-key")

    def scope(headers=(), qs=b""):
        return {"type": "http", "headers": [(k.encode(), v.encode()) for k, v in headers], "query_string": qs}

    assert not gate._ok(scope())
    assert not gate._ok(scope([("authorization", "Bearer wrong")]))
    assert gate._ok(scope([("authorization", "Bearer s3cret-key")]))
    assert gate._ok(scope([("x-api-key", "s3cret-key")]))
    assert gate._ok(scope(qs=b"key=s3cret-key"))
    assert KeyAuth(None, None)._ok(scope())
    # link-only clients (Grok): the key is the first path segment; it is stripped and kept as root_path
    inner = gate._strip_prefix({"type": "http", "path": "/s3cret-key/mcp", "root_path": ""})
    assert inner["path"] == "/mcp" and inner["root_path"] == "/s3cret-key"
    assert gate._strip_prefix({"type": "http", "path": "/wrong/mcp"}) is None
    assert gate._strip_prefix({"type": "http", "path": "/mcp"}) is None
    # Grok probes HEAD / GET before POSTing initialize: answer 400 like server-everything, not 405 / 406
    sent = []

    async def app(scope, receive, send):
        sent.append("app")

    async def send(msg):
        sent.append(msg.get("status"))

    g = KeyAuth(app, "s3cret-key", probe_400=True)
    for method, hdrs, want in (("HEAD", [], 400), ("GET", [], 400), ("POST", [], "app"),
                               ("GET", [(b"mcp-session-id", b"abc")], "app")):
        sent.clear()
        asyncio.run(g({"type": "http", "method": method, "path": "/s3cret-key/mcp", "headers": hdrs,
                       "query_string": b""}, None, send))
        assert sent[0] == want, (method, sent)
    sent.clear()
    asyncio.run(g({"type": "http", "method": "GET", "path": "/mcp", "headers": [], "query_string": b""}, None, send))
    assert sent[0] == 401
    # stateless mode: session close always succeeds (even without the key); a session GET stream is 405, not a hang
    st = KeyAuth(app, "s3cret-key", probe_400=True, stateless=True)
    for method, path, hdrs, want in (("DELETE", "/s3cret-key/mcp", [(b"mcp-session-id", b"old")], 200),
                                     ("DELETE", "/mcp", [(b"mcp-session-id", b"old")], 200),
                                     ("GET", "/s3cret-key/mcp", [(b"mcp-session-id", b"old")], 405),
                                     ("GET", "/s3cret-key/mcp", [], 400), ("POST", "/s3cret-key/mcp", [], "app"),
                                     ("POST", "/mcp", [], 401)):
        sent.clear()
        asyncio.run(st({"type": "http", "method": method, "path": path, "headers": hdrs, "query_string": b""},
                       None, send))
        assert sent[0] == want, (method, path, sent)
    from tools.mcp_pipeline import http_serve
    assert P.is_denied(http_serve.KEY_FILE)            # map-mcp's own file tools can't leak the key


def test_run_command_and_python():
    from tools.mcp_pipeline import shell as SH
    from tools.mcp_pipeline.config import GAME
    r = SH.run_python(code="import sys, numpy; print(sys.executable)")
    assert r["exit_code"] == 0 and r["output"].strip().lower() == str(PY).lower()
    r = SH.run_command('python -c "import sys; print(sys.executable)"')
    assert r["exit_code"] == 0 and r["output"].strip().lower() == str(PY).lower()
    r = SH.run_command(["python", "-c", "print(6 * 7)"])
    assert r["output"].strip() == "42"
    r = SH.run_command("ping -n 6 127.0.0.1", timeout_s=1)
    assert r["timed_out"]
    for bad in ("type server.cfg", "more .env", "type .git/config", "git commit -m x", "git -c a=b push origin",
                "git reset --hard", f'del "{GAME}/x.txt"'):
        with pytest.raises(SH.CommandError):
            SH.run_command(bad)
    with pytest.raises(SH.CommandError):
        SH.run_command("dir", cwd="C:/Windows")
    with pytest.raises(SH.CommandError):
        SH.run_python(code="print(open('server.cfg').read())")
    fake = "cfxk_" + "A" * 24
    r = SH.run_python(code=f"print('cfxk_' + 'A' * 24)")
    assert fake not in r["output"]                   # secret values never reach the client


def test_server_registers_tools():
    from tools.mcp_pipeline import server as S
    tools = {t.name: t for t in asyncio.run(S.mcp.list_tools())}
    for name in ("read_file", "write_file", "edit_file", "search_files", "phase1_build", "phase1_atlas",
                 "phase1_report", "job_status", "job_log", "job_cancel", "scorecard", "anomalies", "probes",
                 "iteration_log", "iteration_log_append", "waterfront_plan", "grid_probe", "crop_render",
                 "cw_compile", "cw_dump", "cw_preview", "blender_phase1_shots", "blender_run_script", "run_pytest",
                 "game_info", "game_archetypes", "game_export_models", "game_index_refresh",
                 "grid_probe_many", "read_files", "run_command", "run_python"):
        assert name in tools
    schema = tools["read_file"].input_schema if hasattr(tools["read_file"], "input_schema") \
        else tools["read_file"].inputSchema
    assert "path" in schema["properties"]
    prompts = [p.name for p in asyncio.run(S.mcp.list_prompts())]
    assert "keep_working" in prompts
