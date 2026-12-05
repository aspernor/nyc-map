"""Remote FiveM QA command runner + live GPU screenshot capture via `city_qa_remote`."""
from __future__ import annotations

import argparse
import json
import shutil
import time
import uuid
from pathlib import Path
from typing import Any

DEFAULT_FX_RESOURCES = Path(r"D:\nyc-map-build\fxserver\server-data\resources\[city]")
SRC_RESOURCE = Path(__file__).resolve().parent / "resources" / "city_qa_remote"


def ensure_qa_remote_deployed(fx_city_dir: Path = DEFAULT_FX_RESOURCES) -> Path:
    dest = fx_city_dir / "city_qa_remote"
    need_ensure = not (dest / "fxmanifest.lua").is_file()
    (dest / "shots").mkdir(parents=True, exist_ok=True)
    for rel in ("fxmanifest.lua", "client.lua", "server.lua", "html/index.html"):
        src_file = SRC_RESOURCE / rel
        dst_file = dest / rel
        dst_file.parent.mkdir(parents=True, exist_ok=True)
        if not dst_file.is_file() or dst_file.read_bytes() != src_file.read_bytes():
            shutil.copy2(src_file, dst_file)
            need_ensure = True

    if need_ensure:
        stamp_path = fx_city_dir / "city_devreload" / "reload_stamp.json"
        stamp_payload = {"stamp": time.time(), "resources": ["city_qa_remote"]}
        stamp_path.write_text(json.dumps(stamp_payload), encoding="utf-8")
        time.sleep(2.5)
    return dest


def run_qa_request(
    commands: list[str],
    *,
    screenshot: str | None = None,
    stream_xyz: list[float] | None = None,
    check_models: list[str] | None = None,
    check_resources: list[str] | None = None,
    check_txds: list[str] | None = None,
    model_dims: list[str] | None = None,
    texture_res: list[list[str]] | None = None,
    find_models: list[list] | None = None,
    atmosphere: bool = False,
    settle_ms: int = 1200,
    width: int = 1920,
    height: int = 1080,
    quality: float = 0.9,
    hide_hud: bool = True,
    restore_hud: bool = True,
    visual_baseline: bool = False,
    timeout_s: float = 20.0,
    fx_city_dir: Path = DEFAULT_FX_RESOURCES,
) -> dict[str, Any]:
    dest = ensure_qa_remote_deployed(fx_city_dir)
    req_id = f"qa_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}"
    payload: dict[str, Any] = {
        "id": req_id,
        "commands": commands,
        "settle_ms": settle_ms,
        "hide_hud": hide_hud,
        "restore_hud": restore_hud,
        "width": width,
        "height": height,
        "quality": quality,
        "visual_baseline": visual_baseline,
    }
    if screenshot:
        payload["screenshot"] = screenshot
    if stream_xyz:
        payload["stream_xyz"] = stream_xyz
    if check_models:
        payload["check_models"] = check_models
    if check_resources:
        payload["check_resources"] = check_resources
    if check_txds:
        payload["check_txds"] = check_txds
    if model_dims:
        payload["model_dims"] = model_dims
    if texture_res:
        payload["texture_res"] = texture_res
    if find_models:
        payload["find_models"] = find_models
    if atmosphere:
        payload["atmosphere"] = True

    req_file = dest / "qa_cmd.json"
    res_file = dest / "qa_res.json"
    req_file.write_text(json.dumps(payload), encoding="utf-8")

    deadline = time.time() + timeout_s
    while time.time() < deadline:
        time.sleep(0.35)
        if res_file.is_file():
            try:
                res = json.loads(res_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if res.get("id") == req_id:
                if screenshot:
                    shot_src = dest / "shots" / screenshot
                    if shot_src.is_file():
                        qa_dst = Path(r"D:\nyc-map-build\qa") / screenshot
                        qa_dst.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(shot_src, qa_dst)
                        res["qa_file"] = str(qa_dst)
                return res
    raise TimeoutError(f"Timed out waiting for city_qa_remote response {req_id}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Send FiveM QA commands and capture live screenshots.")
    parser.add_argument("--cmd", action="append", default=[], help="Client command to execute (repeatable)")
    parser.add_argument("--screenshot", default=None, help="Output JPEG filename under D:\\nyc-map-build\\qa\\")
    parser.add_argument("--stream", nargs=3, type=float, default=None, metavar=("X", "Y", "Z"))
    parser.add_argument("--settle-ms", type=int, default=1400)
    parser.add_argument("--width", type=int, default=1920)
    parser.add_argument("--height", type=int, default=1080)
    parser.add_argument("--quality", type=float, default=0.9)
    parser.add_argument("--keep-hud", action="store_true")
    args = parser.parse_args()

    res = run_qa_request(
        args.cmd,
        screenshot=args.screenshot,
        stream_xyz=args.stream,
        settle_ms=args.settle_ms,
        width=args.width,
        height=args.height,
        quality=args.quality,
        hide_hud=not args.keep_hud,
    )
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
