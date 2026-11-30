"""Evidence-only Gemini review of official orthophoto crops.

This deliberately produces a *review ledger*, never geometry, textures or a
render acceptance.  Model observations can prioritize a human/AI correction
pass, but a source polygon is introduced only after it is independently
derived and validated by the GIS pipeline.
"""
from __future__ import annotations

import argparse
import base64
import json
import mimetypes
import os
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


API_ROOT = "https://generativelanguage.googleapis.com/v1beta/models"
DEFAULT_MODEL = "gemini-2.5-flash"
ALLOWED_CLASSES = (
    "road", "sidewalk_or_path", "parking_or_service", "grass_or_turf",
    "tree_canopy", "building_roof", "cemetery", "water", "unknown",
)


def build_review_prompt(*, tile_id: int, semantic_hints: list[str]) -> str:
    """Constrain the model to evidence extraction, never map invention."""
    hints = ", ".join(sorted(set(semantic_hints))) or "none"
    return f"""You are reviewing one official aerial reference tile for a 3D city compiler.
Tile ID: {tile_id}. Existing surveyed semantic hints: {hints}.

Return JSON only. Inspect visible ground and report which of these classes are
actually supported by the image: {', '.join(ALLOWED_CLASSES)}. Be conservative:
if a material cannot be distinguished, use unknown. Do not infer buildings,
paths, props, signs, addresses, brands, or geometry that cannot be seen.
Do not describe or transcribe text from the image. This is diagnostic evidence
only and cannot authorize a render surface.

Required JSON schema:
{{
  "observed_classes": [{{"class": "one allowed class", "confidence": 0.0, "evidence": "short visual reason"}}],
  "priority": "low|medium|high|blocker",
  "summary": "short non-speculative summary",
  "requires_source_geometry": true
}}"""


def _response_schema() -> dict[str, Any]:
    return {
        "type": "OBJECT",
        "properties": {
            "observed_classes": {
                "type": "ARRAY",
                "items": {
                    "type": "OBJECT",
                    "properties": {
                        "class": {"type": "STRING", "enum": list(ALLOWED_CLASSES)},
                        "confidence": {"type": "NUMBER"},
                        "evidence": {"type": "STRING"},
                    },
                    "required": ["class", "confidence", "evidence"],
                },
            },
            "priority": {"type": "STRING", "enum": ["low", "medium", "high", "blocker"]},
            "summary": {"type": "STRING"},
            "requires_source_geometry": {"type": "BOOLEAN"},
        },
        "required": ["observed_classes", "priority", "summary", "requires_source_geometry"],
    }


def review_image(image_path: Path, *, tile_id: int, semantic_hints: list[str],
                 api_key: str, model: str = DEFAULT_MODEL) -> dict[str, Any]:
    """Ask Gemini for constrained observations from one official source crop."""
    image_path = Path(image_path)
    mime = mimetypes.guess_type(image_path.name)[0] or "image/jpeg"
    image_data = base64.b64encode(image_path.read_bytes()).decode("ascii")
    payload = {
        "contents": [{"role": "user", "parts": [
            {"text": build_review_prompt(tile_id=tile_id, semantic_hints=semantic_hints)},
            {"inlineData": {"mimeType": mime, "data": image_data}},
        ]}],
        "generationConfig": {"responseMimeType": "application/json", "responseSchema": _response_schema(), "temperature": 0.0},
    }
    req = Request(
        f"{API_ROOT}/{model}:generateContent",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
        method="POST",
    )
    try:
        with urlopen(req, timeout=90) as response:  # nosec B310: fixed official API host
            raw = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:800]
        raise RuntimeError(f"Gemini request failed ({exc.code}): {detail}") from exc
    except URLError as exc:
        raise RuntimeError(f"Gemini request failed: {exc.reason}") from exc
    candidates = raw.get("candidates") or []
    try:
        text = candidates[0]["content"]["parts"][0]["text"]
        observation = json.loads(text)
    except (IndexError, KeyError, TypeError, ValueError) as exc:
        raise RuntimeError("Gemini response did not contain structured JSON") from exc
    observed = observation.get("observed_classes")
    if not isinstance(observed, list) or any(row.get("class") not in ALLOWED_CLASSES for row in observed if isinstance(row, dict)):
        raise RuntimeError("Gemini response contains an unsupported observation class")
    return {
        "schema_version": 1,
        "purpose": "orthophoto visual-review evidence only; not a render input",
        "tile_id": int(tile_id),
        "image": image_path.name,
        "model": model,
        "semantic_hints": sorted(set(semantic_hints)),
        "observation": observation,
        "acceptance": "not_accepted_requires_independent_source_geometry_and_rendered_qa",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Record a constrained Gemini orthophoto review.")
    parser.add_argument("--image", type=Path, required=True)
    parser.add_argument("--tile-id", type=int, required=True)
    parser.add_argument("--semantic-hint", action="append", default=[])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    args = parser.parse_args()
    api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not api_key:
        raise SystemExit("GEMINI_API_KEY or GOOGLE_API_KEY is required; no request was made.")
    result = review_image(args.image, tile_id=args.tile_id, semantic_hints=args.semantic_hint,
                          api_key=api_key, model=args.model)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"tile_id": result["tile_id"], "out": str(args.out), "priority": result["observation"].get("priority")}))


if __name__ == "__main__":
    main()
