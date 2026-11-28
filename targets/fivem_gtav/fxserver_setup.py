"""Prepare a local, clean-IP FXServer data directory for city map validation."""
from __future__ import annotations

import argparse
import shutil
from pathlib import Path

DEFAULT_FXSERVER_ROOT = Path(r"D:\nyc-map-build\fxserver")
CORE_RESOURCES = ("mapmanager", "chat", "spawnmanager", "sessionmanager", "basic-gamemode", "hardcap")
CITY_RESOURCES = ("city_world_loader", "city_postals", "city_spawn")


def _copy_resource(source: Path, destination: Path) -> None:
    if not source.is_dir():
        raise FileNotFoundError(f"Required resource directory is missing: {source}")
    shutil.copytree(source, destination, dirs_exist_ok=True, ignore=shutil.ignore_patterns(".git", "__pycache__", "*.pyc"))


def setup_fxserver(
    fxserver_root: Path = DEFAULT_FXSERVER_ROOT,
    repo_root: Path | None = None,
    compiled_map_dirs: list[Path] | None = None,
    server_port: int = 30120,
) -> dict:
    """Copy core and city resources into a local server-data tree and write config."""
    fxserver_root = Path(fxserver_root)
    repo_root = Path(repo_root) if repo_root is not None else Path(__file__).resolve().parents[2]
    artifact = fxserver_root / "artifacts" / "FXServer.exe"
    core_root = fxserver_root / "cfx-server-data" / "resources"
    if not artifact.is_file():
        raise FileNotFoundError(f"FXServer executable not found: {artifact}")
    if not core_root.is_dir():
        raise FileNotFoundError(f"Core resource directory not found: {core_root}")

    server_data = fxserver_root / "server-data"
    resources = server_data / "resources"
    core_destination = resources / "[cfx-default]"
    city_destination = resources / "[city]"
    core_destination.mkdir(parents=True, exist_ok=True)
    city_destination.mkdir(parents=True, exist_ok=True)
    artifact_system = fxserver_root / "artifacts" / "citizen" / "system_resources"
    for name in CORE_RESOURCES:
        candidates = list(core_root.rglob(name))
        candidates = [candidate for candidate in candidates if candidate.is_dir()]
        if not candidates and (artifact_system / name).is_dir():
            candidates = [artifact_system / name]
        if candidates:
            _copy_resource(candidates[0], core_destination / name)

    source_resources = repo_root / "targets" / "fivem_gtav" / "resources"
    copied_city = []
    for name in CITY_RESOURCES:
        _copy_resource(source_resources / name, city_destination / name)
        copied_city.append(name)

    maps = list(compiled_map_dirs or [])
    if compiled_map_dirs is None:
        output_root = Path(r"D:\nyc-map-build\fivem_out\resources")
        if output_root.is_dir():
            maps = [entry for entry in output_root.iterdir() if entry.is_dir()]
    for map_dir in maps:
        map_dir = Path(map_dir)
        if not map_dir.is_dir():
            raise FileNotFoundError(f"Compiled map resource directory is missing: {map_dir}")
        _copy_resource(map_dir, city_destination / map_dir.name)
        if map_dir.name not in copied_city:
            copied_city.append(map_dir.name)

    resources_to_ensure = ["chat", "sessionmanager", "city_world_loader", "city_postals", "city_spawn"]
    resources_to_ensure.extend(sorted(name for name in copied_city if name.startswith("city_map_")))
    cfg = [
        f'endpoint_add_tcp "0.0.0.0:{server_port}"',
        f'endpoint_add_udp "0.0.0.0:{server_port}"',
        "sv_maxclients 8",
        'sv_hostname "Clean-IP City Map Dev Server"',
        "sv_lan 1",
        "# sv_licenseKey optional for local LAN testing",
        "ensure mapmanager",
    ]
    cfg.extend(f"ensure {name}" for name in resources_to_ensure)
    (server_data / "server.cfg").write_text("\n".join(cfg) + "\n", encoding="utf-8")
    (fxserver_root / "start_server_gen9.bat").write_text(
        '@echo off\r\ncd /d "%~dp0server-data"\r\n"%~dp0artifacts\\FXServer.exe" +exec server.cfg\r\n',
        encoding="utf-8",
    )
    return {"fxserver_root": fxserver_root, "server_data": server_data, "resources": resources_to_ensure, "city_resources": copied_city}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fxserver-root", type=Path, default=DEFAULT_FXSERVER_ROOT)
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--port", type=int, default=30120)
    args = parser.parse_args()
    result = setup_fxserver(args.fxserver_root, args.repo_root, server_port=args.port)
    print(f"Prepared {result['server_data']} with {len(result['city_resources'])} city resources.")
