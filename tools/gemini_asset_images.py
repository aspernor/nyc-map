"""Generate clean-IP asset-reference turntable sheets through Google AI Studio.

The script deliberately generates references only.  They are inputs to an
asset-review/mesh-cleanup workflow, never automatically shipped map assets.
It reads ``GEMINI_API_KEY`` from the environment or the ignored project ``.env``
file and never prints it.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any


REPO = Path(__file__).resolve().parents[1]
CATALOG_PATH = REPO / "config" / "asset_art_catalog.json"
DEFAULT_OUT = Path(r"D:\nyc-map-build\asset_reference\generated\gemini")
DEFAULT_MODEL = "gemini-3.1-flash-lite-image"


def load_key(env_path: Path = REPO / ".env") -> str:
    """Get the local API key without emitting it into logs or errors."""
    key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if key:
        return key.strip()
    if env_path.is_file():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            if line.startswith("GEMINI_API_KEY="):
                return line.partition("=")[2].strip()
    raise RuntimeError("No Gemini API key found in GEMINI_API_KEY, GOOGLE_API_KEY, or the project .env file.")


def asset_by_id(catalog: dict[str, Any], asset_id: str) -> dict[str, Any]:
    for asset in catalog.get("assets", []):
        if asset.get("id") == asset_id:
            if "prompt" not in asset:
                raise ValueError(f"{asset_id} is GIS-generated and has no image-generation brief.")
            return asset
    raise ValueError(f"Unknown asset id: {asset_id}")


def build_prompt(catalog: dict[str, Any], asset: dict[str, Any]) -> str:
    contract = catalog["image_contract"]
    constraints = " ".join(contract["constraints"])
    dimensions = asset.get("dimensions_m")
    scale = f" Target bounding dimensions: {dimensions[0]} m wide, {dimensions[1]} m deep, {dimensions[2]} m high." if dimensions else ""
    return (
        "Use case: product-mockup. Asset type: game-asset reference for later clean-IP 3D reconstruction. "
        f"Primary request: {asset['prompt']}"
        f"{scale} "
        f"Create {contract['format']}. {contract['background']}. {contract['camera']}. "
        f"Constraints: {constraints} Do not include people, vehicles, streets, buildings, extra props, text, arrows, labels, or a watermark. "
        "All six views must depict exactly the same object with consistent proportions and attachments."
    )


def build_request(prompt: str) -> dict[str, Any]:
    return {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"responseModalities": ["TEXT", "IMAGE"]},
    }


def _image_parts(response: dict[str, Any]) -> list[tuple[str, bytes]]:
    images: list[tuple[str, bytes]] = []
    for candidate in response.get("candidates") or []:
        for part in ((candidate.get("content") or {}).get("parts") or []):
            inline = part.get("inlineData") or part.get("inline_data") or {}
            data = inline.get("data")
            if data:
                images.append((str(inline.get("mimeType") or inline.get("mime_type") or "image/png"), base64.b64decode(data)))
    return images


def generate(asset_id: str, *, model: str = DEFAULT_MODEL, out_dir: Path = DEFAULT_OUT,
             catalog_path: Path = CATALOG_PATH, timeout_s: float = 90.0) -> list[Path]:
    catalog = json.loads(Path(catalog_path).read_text(encoding="utf-8"))
    asset = asset_by_id(catalog, asset_id)
    prompt = build_prompt(catalog, asset)
    key = load_key()
    url = "https://generativelanguage.googleapis.com/v1beta/models/{}:generateContent?key={}".format(
        urllib.parse.quote(model, safe=""), urllib.parse.quote(key, safe=""))
    request = urllib.request.Request(url, data=json.dumps(build_request(prompt)).encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as raw:
            response = json.loads(raw.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        # Deliberately do not include the URL because it contains the API key.
        payload = exc.read().decode("utf-8", errors="replace")
        try:
            detail = json.loads(payload).get("error", {}).get("message", "")
        except json.JSONDecodeError:
            detail = ""
        raise RuntimeError(f"Gemini image request failed (HTTP {exc.code}): {detail}") from None
    images = _image_parts(response)
    if not images:
        raise RuntimeError("Gemini returned no inline image data.")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    suffix_for_mime = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}
    saved: list[Path] = []
    for index, (mime, raw) in enumerate(images, start=1):
        destination = out_dir / f"{asset_id}__{model.replace('/', '_')}__v{index}{suffix_for_mime.get(mime, '.png')}"
        destination.write_bytes(raw)
        saved.append(destination)
    manifest = {
        "asset_id": asset_id, "model": model, "prompt": prompt,
        "files": [str(path) for path in saved], "kind": asset["kind"],
        "note": "Reference image only. Requires source/rights, mesh cleanup, and QA before any map use.",
    }
    (out_dir / f"{asset_id}__{model.replace('/', '_')}__manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return saved


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate one clean-IP asset reference sheet with Gemini.")
    parser.add_argument("--asset-id", required=True)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    asset = asset_by_id(catalog, args.asset_id)
    if args.dry_run:
        print(json.dumps({"asset_id": args.asset_id, "model": args.model, "prompt": build_prompt(catalog, asset)}, indent=2))
        return
    saved = generate(args.asset_id, model=args.model, out_dir=args.out_dir)
    print(json.dumps({"asset_id": args.asset_id, "model": args.model, "files": [str(path) for path in saved]}))


if __name__ == "__main__":
    main()
