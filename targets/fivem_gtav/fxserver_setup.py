"""Prepare a local, clean-IP FXServer data directory for city map validation."""
from __future__ import annotations

import argparse
import json
import shutil
import time
from pathlib import Path

DEFAULT_FXSERVER_ROOT = Path(r"D:\nyc-map-build\fxserver")
CORE_RESOURCES = ("mapmanager", "chat", "spawnmanager", "sessionmanager", "basic-gamemode", "hardcap")
BLANK_WORLD = "city_blank_world"
CITY_RESOURCES = ("city_world_loader", "city_postals", "city_spawn", "city_devreload")
DEFAULT_GENERATED_RESOURCES = Path(r"D:\nyc-map-build\fivem_out\resources")
PATHS = "city_paths"  # road network for GPS and AI traffic (targets/fivem_gtav/paths_compiler.py)
NAVMESH = "city_navmesh"  # one pedestrian navmesh for the whole city (targets/fivem_gtav/navmesh_compiler.py)
LEVEL = "city_level"  # level swap: Los Santos map archives unmounted (targets/fivem_gtav/level_swap.py)
DEV_RELOAD = "city_devreload"
RELOAD_STAMP = "reload_stamp.json"
_SKIP_PARTS = {".git", "__pycache__"}


def _copy_resource(source: Path, destination: Path) -> None:
    if not source.is_dir():
        raise FileNotFoundError(f"Required resource directory is missing: {source}")
    shutil.copytree(source, destination, dirs_exist_ok=True, ignore=shutil.ignore_patterns(".git", "__pycache__", "*.pyc"))


def _sync_resource(source: Path, destination: Path, keep: tuple[str, ...] = (RELOAD_STAMP,)) -> bool:
    """Mirror `source` into `destination`, touching only files whose bytes differ.

    Returns True when anything changed, so only those resources get restarted on the live server.
    """
    if not source.is_dir():
        raise FileNotFoundError(f"Required resource directory is missing: {source}")
    changed = False
    wanted: set[Path] = set()
    for src in source.rglob("*"):
        rel = src.relative_to(source)
        if not src.is_file() or _SKIP_PARTS & set(rel.parts) or src.suffix == ".pyc":
            continue
        dst = destination / rel
        wanted.add(dst)
        data = src.read_bytes()
        if dst.is_file() and dst.stat().st_size == len(data) and dst.read_bytes() == data:
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)
        changed = True
    if destination.is_dir():
        for dst in destination.rglob("*"):
            if dst.is_file() and dst not in wanted and dst.name not in keep:
                dst.unlink()
                changed = True
    return changed


def _extract_existing_license_key(cfg_path: Path) -> str | None:
    if not cfg_path.is_file():
        return None
    for raw_line in cfg_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        stripped = raw_line.strip()
        if stripped.startswith("sv_licenseKey ") and len(stripped.split(None, 1)) == 2:
            return stripped
    return None


def setup_fxserver(
    fxserver_root: Path = DEFAULT_FXSERVER_ROOT,
    repo_root: Path | None = None,
    compiled_map_dirs: list[Path] | None = None,
    server_port: int = 30120,
    license_key: str | None = None,
    reload_changed: bool = True,
    retire_resources: list[str] | None = None,
    blank_world_dir: Path | None = None,
    include_blank_world: bool = True,
    include_dev_tools: bool = True,
    spawn_override: tuple[float, float, float, float, str] | None = None,
) -> dict:
    """Copy core and city resources into a local server-data tree and write config."""
    fxserver_root = Path(fxserver_root)
    repo_root = Path(repo_root) if repo_root is not None else Path(__file__).resolve().parents[2]
    gen9_artifact = fxserver_root / "artifacts_gen9" / "cfx-server.exe"
    legacy_artifact = fxserver_root / "artifacts" / "FXServer.exe"
    core_root = fxserver_root / "cfx-server-data" / "resources"
    if not gen9_artifact.is_file() and not legacy_artifact.is_file():
        raise FileNotFoundError(
            f"Neither Gen9 cfx-server.exe ({gen9_artifact}) nor Legacy FXServer.exe ({legacy_artifact}) found"
        )
    if not core_root.is_dir():
        raise FileNotFoundError(f"Core resource directory not found: {core_root}")

    server_data = fxserver_root / "server-data"
    resources = server_data / "resources"
    core_destination = resources / "[cfx-default]"
    city_destination = resources / "[city]"
    core_destination.mkdir(parents=True, exist_ok=True)
    city_destination.mkdir(parents=True, exist_ok=True)
    artifact_system = (
        fxserver_root / "artifacts_gen9" / "system_resources"
        if gen9_artifact.is_file()
        else fxserver_root / "artifacts" / "citizen" / "system_resources"
    )
    for name in CORE_RESOURCES:
        # On Gen9 cfx-server, system_resources/chat is prebuilt and resource builders are removed;
        # avoid shadowing it with cfx-server-data's legacy webpack chat resource.
        if name == "chat" and (fxserver_root / "artifacts_gen9" / "system_resources" / "chat").is_dir():
            stale_chat = core_destination / "chat"
            if stale_chat.is_dir():
                shutil.rmtree(stale_chat)
            continue
        candidates = [c for c in core_root.rglob(name) if c.is_dir()]
        if not candidates and (artifact_system / name).is_dir():
            candidates = [artifact_system / name]
        if candidates:
            _copy_resource(candidates[0], core_destination / name)

    source_resources = repo_root / "targets" / "fivem_gtav" / "resources"
    copied_city = []
    changed_city = []
    base_city_resources = tuple(name for name in CITY_RESOURCES if name != DEV_RELOAD)
    for name in base_city_resources:
        if _sync_resource(source_resources / name, city_destination / name):
            changed_city.append(name)
        copied_city.append(name)

    maps = list(compiled_map_dirs or [])
    if compiled_map_dirs is None:
        output_root = DEFAULT_GENERATED_RESOURCES
        if output_root.is_dir():
            maps = [entry for entry in output_root.iterdir() if entry.is_dir()]
    # Explicit one-map QA deploys must preserve the generated blank-world
    # resource too.  Otherwise the next clean server start restores Los Santos.
    selected_blank = Path(blank_world_dir) if blank_world_dir is not None else DEFAULT_GENERATED_RESOURCES / BLANK_WORLD
    if include_blank_world and selected_blank.is_dir() and not any(Path(entry).name == BLANK_WORLD for entry in maps):
        maps.append(selected_blank)
    slots_destination = resources / "[slots]"
    for map_dir in maps:
        map_dir = Path(map_dir)
        if not map_dir.is_dir():
            raise FileNotFoundError(f"Compiled map resource directory is missing: {map_dir}")
        if map_dir.name == "[slots]":
            slots_destination.mkdir(parents=True, exist_ok=True)
            for slot_dir in sorted(p for p in map_dir.iterdir() if p.is_dir() and p.name.startswith("nyc_slot_")):
                if _sync_resource(slot_dir, slots_destination / slot_dir.name):
                    changed_city.append(slot_dir.name)
                if slot_dir.name not in copied_city:
                    copied_city.append(slot_dir.name)
            continue
        dest_root = slots_destination if map_dir.name.startswith("nyc_slot_") else city_destination
        dest_root.mkdir(parents=True, exist_ok=True)
        if _sync_resource(map_dir, dest_root / map_dir.name):
            changed_city.append(map_dir.name)
        if map_dir.name not in copied_city:
            copied_city.append(map_dir.name)

    cfg_path = server_data / "server.cfg"
    preserved_key_line = (
        f'sv_licenseKey "{license_key}"'
        if license_key
        else (_extract_existing_license_key(cfg_path) or "# sv_licenseKey optional for local LAN testing")
    )

    resources_to_ensure = ["chat"]
    # Gen9 bundles may provide session handling internally rather than as a
    # standalone resource.  Never emit a failing `ensure sessionmanager`.
    if (core_destination / "sessionmanager").is_dir():
        resources_to_ensure.append("sessionmanager")
    if LEVEL in copied_city:
        resources_to_ensure.append(LEVEL)
    resources_to_ensure.extend(["city_world_loader", "city_postals", "city_spawn"])
    for generated in (PATHS, NAVMESH):
        if generated in copied_city:
            resources_to_ensure.append(generated)
    if "nyc_base_world" in copied_city:
        resources_to_ensure.append("nyc_base_world")
    resources_to_ensure.extend(sorted(name for name in copied_city if name.startswith("city_map_")))
    resources_to_ensure.extend(sorted(name for name in copied_city if name.startswith("city_mlo_")))
    resources_to_ensure.extend(sorted(name for name in copied_city if name.startswith("nyc_slot_")))
    if include_dev_tools and (source_resources / "city_qa_remote").is_dir():
        if _sync_resource(source_resources / "city_qa_remote", city_destination / "city_qa_remote"):
            changed_city.append("city_qa_remote")
        copied_city.append("city_qa_remote")
        resources_to_ensure.append("city_qa_remote")
    # The blank world starts after everything of ours. It shares no file names with them (it skips
    # every name another resource streams), and FiveM caps the map-file pool growth at +5,000: if the
    # pool ever runs out, the last registrations (far-away blanks) miss out, never the city.
    if BLANK_WORLD in copied_city:
        resources_to_ensure.append(BLANK_WORLD)
    if include_dev_tools:
        if _sync_resource(source_resources / DEV_RELOAD, city_destination / DEV_RELOAD):
            changed_city.append(DEV_RELOAD)
        if DEV_RELOAD not in copied_city:
            copied_city.append(DEV_RELOAD)
        resources_to_ensure.append(DEV_RELOAD)
    cfg = [
        f'endpoint_add_tcp "0.0.0.0:{server_port}"',
        f'endpoint_add_udp "0.0.0.0:{server_port}"',
        "sv_maxclients 8",
        'sv_hostname "Clean-IP City Map Dev Server"',
        'sv_master1 ""',
        "sv_lan 1",
        "sv_devMode true",
        "sv_enforceGameBuild 1",
        "set sv_syncTickRate 60",
        preserved_key_line,
        "ensure mapmanager",
    ]
    insert_at = cfg.index("ensure mapmanager")
    if spawn_override is not None:
        x, y, z, heading, label = spawn_override
        cfg[insert_at:insert_at] = [
            f'setr city_spawn_x "{float(x):.3f}"',
            f'setr city_spawn_y "{float(y):.3f}"',
            f'setr city_spawn_z "{float(z):.3f}"',
            f'setr city_spawn_heading "{float(heading):.3f}"',
            f'setr city_spawn_label "{str(label).replace(chr(34), "")}"',
        ]
    if include_dev_tools:
        insert_at = cfg.index("ensure mapmanager")
        cfg[insert_at:insert_at] = [
            "# Dev-only live reload (city_devreload): restarts changed city resources without a server restart.",
            f"add_ace resource.{DEV_RELOAD} command allow",
            f"set {DEV_RELOAD}_enabled 1",
        ]
    for name in resources_to_ensure:
        cfg.append(f"ensure {name}")
        if name.startswith("nyc_slot_") and name.endswith("_proc"):
            mlo_swap = name[:-5] + "_mlo"
            if mlo_swap not in resources_to_ensure:
                cfg.append(f"# Hot-swap custom MLO: disable {name} and uncomment -> ensure {mlo_swap}")
    cfg_text = "\n".join(cfg) + "\n"
    if not cfg_path.is_file() or cfg_path.read_text(encoding="utf-8", errors="ignore") != cfg_text:
        cfg_path.write_text(cfg_text, encoding="utf-8")

    # Tell the running server (through city_devreload) which resources changed, in start order.
    # Include the reloader itself.  Otherwise a corrected server.lua is copied
    # to disk but the currently running Lua never receives the update.
    reload_names = [name for name in resources_to_ensure if name in changed_city]
    retire = [name for name in (retire_resources or []) if name and name != DEV_RELOAD]
    if (reload_names or retire) and reload_changed and include_dev_tools:
        stamp = {"stamp": time.time(), "resources": reload_names, "retire": retire}
        (city_destination / DEV_RELOAD / RELOAD_STAMP).write_text(json.dumps(stamp), encoding="utf-8")
    gen9_cmd = (
        '"%~dp0artifacts_gen9\\cfx-server.exe" +exec server.cfg'
        if gen9_artifact.is_file()
        else '"%~dp0artifacts\\FXServer.exe" +exec server.cfg'
    )
    (fxserver_root / "start_server_gen9.bat").write_text(
        f'@echo off\r\ncd /d "%~dp0server-data"\r\n{gen9_cmd}\r\n',
        encoding="utf-8",
    )
    if legacy_artifact.is_file():
        (fxserver_root / "start_server_gen8.bat").write_text(
            '@echo off\r\ncd /d "%~dp0server-data"\r\n"%~dp0artifacts\\FXServer.exe" +exec server.cfg\r\n',
            encoding="utf-8",
        )
    return {
        "fxserver_root": fxserver_root,
        "server_data": server_data,
        "server_binary": gen9_artifact if gen9_artifact.is_file() else legacy_artifact,
        "resources": resources_to_ensure,
        "city_resources": copied_city,
        "changed_resources": reload_names,
        "retired_resources": retire,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fxserver-root", type=Path, default=DEFAULT_FXSERVER_ROOT)
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--port", type=int, default=30120)
    parser.add_argument("--no-reload", action="store_true", help="stage files without writing city_devreload stamp")
    args = parser.parse_args()
    result = setup_fxserver(args.fxserver_root, args.repo_root, server_port=args.port, reload_changed=not args.no_reload)
    print(f"Prepared {result['server_data']} with {len(result['city_resources'])} city resources.")
    changed = result["changed_resources"]
    print(f"Live reload requested for: {', '.join(changed)}" if changed else "No resource files changed.")
