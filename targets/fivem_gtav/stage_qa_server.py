"""Stage one compiled city candidate as the only map on the local QA FXServer.

This intentionally leaves other resources on disk but rewrites ``server.cfg`` so
only the specified candidate's map, shared paths, and shared pedestrian navmesh
are mounted.  It is a reversible live-QA switch, not a deployment command.
"""
from __future__ import annotations

import argparse
from pathlib import Path

from targets.fivem_gtav.fxserver_setup import DEFAULT_FXSERVER_ROOT, setup_fxserver


def stage_candidate(
    candidate_root: Path,
    fxserver_root: Path = DEFAULT_FXSERVER_ROOT,
    repo_root: Path | None = None,
    *,
    include_blank_world: bool = True,
    include_dev_tools: bool = True,
    spawn_override: tuple[float, float, float, float, str] | None = None,
    resource_name: str | None = None,
    allow_embedded_navmesh: bool = False,
) -> dict:
    """Synchronize exactly one compiled candidate and select it for QA.

    Pedestrian navmesh belongs in the separately validated ``city_navmesh``
    resource.  An isolated map probe with per-slice ``.ynv`` cells can crash a
    client during join even when its YMAP/YDR/YBNs decode offline, so it is
    rejected by default instead of being silently staged.
    """
    candidate_root = Path(candidate_root)
    fxserver_root = Path(fxserver_root)
    repo_root = Path(repo_root) if repo_root is not None else Path(__file__).resolve().parents[2]
    city_resources = fxserver_root / "server-data" / "resources" / "[city]"
    blank_world = city_resources / "city_blank_world"
    # A tiny renderer/collision probe deliberately has neither shared paths
    # nor a pedestrian navmesh.  Include those resources when a candidate has
    # them, but never make an isolated binary-crash test depend on them.
    required = [path for path in (candidate_root / "city_paths", candidate_root / "city_navmesh") if path.is_dir()]
    if include_blank_world:
        required.append(blank_world)
    if candidate_root.name.startswith("city_map_") and candidate_root.is_dir():
        candidate_maps = [candidate_root]
    else:
        candidate_maps = sorted(path for path in candidate_root.glob("city_map_*") if path.is_dir())
    if resource_name:
        candidate_maps = [path for path in candidate_maps if path.name == resource_name]
    if len(candidate_maps) > 1:
        choices = ", ".join(path.name for path in candidate_maps)
        raise ValueError(f"QA staging requires one map resource; select --resource-name from: {choices}")
    required.extend(candidate_maps)
    missing = [str(path) for path in required if not path.is_dir()]
    if missing:
        raise FileNotFoundError("Missing QA resource directories: " + ", ".join(missing))
    if not candidate_maps:
        raise FileNotFoundError(f"No city_map_* resource exists in {candidate_root}")
    embedded_navmesh = [
        str(path)
        for candidate in candidate_maps
        for stream_name in ("stream", "stream_enhanced")
        for path in (candidate / stream_name).glob("*.ynv")
    ]
    if embedded_navmesh and not allow_embedded_navmesh:
        raise ValueError(
            "QA map candidate contains per-resource .ynv navmesh cells. Recompile with --no-navmesh "
            "or stage a separate verified city_navmesh resource: " + ", ".join(embedded_navmesh[:3])
        )
    return setup_fxserver(
        fxserver_root=fxserver_root,
        repo_root=repo_root,
        compiled_map_dirs=required,
        reload_changed=False,
        include_blank_world=include_blank_world,
        include_dev_tools=include_dev_tools,
        spawn_override=spawn_override,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate-root", type=Path, required=True)
    parser.add_argument("--fxserver-root", type=Path, default=DEFAULT_FXSERVER_ROOT)
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--no-blank-world", action="store_true",
                        help="Use a small isolated QA scene without the broad blank-world resource.")
    parser.add_argument("--crash-isolation", action="store_true",
                        help="Exclude optional QA capture and hot-reload resources for a minimal binary-crash probe.")
    parser.add_argument("--spawn", nargs=4, type=float, metavar=("X", "Y", "Z", "HEADING"),
                        help="Spawn at this candidate's world coordinate instead of the generic city default.")
    parser.add_argument("--spawn-label", default="QA sample", help="Label for --spawn.")
    parser.add_argument("--resource-name", help="Exact city_map_* directory to stage when the candidate root has several.")
    parser.add_argument("--allow-embedded-navmesh", action="store_true",
                        help="Only for a deliberately validated standalone navmesh experiment.")
    args = parser.parse_args()
    result = stage_candidate(
        args.candidate_root, args.fxserver_root, args.repo_root,
        include_blank_world=not args.no_blank_world,
        include_dev_tools=not args.crash_isolation,
        spawn_override=((*args.spawn, args.spawn_label) if args.spawn else None),
        resource_name=args.resource_name,
        allow_embedded_navmesh=args.allow_embedded_navmesh,
    )
    print("Staged QA resources: " + ", ".join(result["resources"]))
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised by the CLI
    raise SystemExit(main())
