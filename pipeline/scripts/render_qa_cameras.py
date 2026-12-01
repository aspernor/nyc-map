#!/usr/bin/env python3
"""
Headless Blender 5.3 Camera-Matched QA Renderer + Side-by-Side Contact Sheet Builder
------------------------------------------------------------------------------------
Two modes in one script:
  1) Render Mode (inside Headless Blender 5.3):
       blender --background builds/mn_sugar_hill/mn_sugar_hill_base.blend ^
         --python pipeline/scripts/render_qa_cameras.py -- --pass-name pass_01 --max-street 12
     - Renders all 4 overview cameras + up to N GPS/compass-matched street cameras
       from `06_QA_Cameras` in EEVEE.
     - Writes `qa_manifest.json`, an interactive zero-dependency `qa_compare.html`,
       and (if Pillow is available) stitched `[Real Street Photo | Blender Render]`
       PNG contact sheets directly into `builds/<slot>/qa_renders/<pass_name>/`.

  2) Stitch-Only Mode (regular system Python if Blender's Python lacks Pillow):
       python pipeline/scripts/render_qa_cameras.py --stitch-dir builds/mn_sugar_hill/qa_renders/pass_01
     - Generates compact 2-column `[Real Photo | Blender Render]` PNG contact sheets
       you can drop straight into chat or feed into Antigravity for visual QA.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import List

try:
    import bpy  # type: ignore
    IN_BLENDER = True
except ImportError:
    IN_BLENDER = False

try:
    from PIL import Image, ImageDraw, ImageFont
    HAS_PIL = True
except ImportError:
    HAS_PIL = False


def parse_args() -> argparse.Namespace:
    argv = sys.argv
    if IN_BLENDER and "--" in argv:
        argv = argv[argv.index("--") + 1 :]
    elif IN_BLENDER:
        argv = []
    else:
        argv = argv[1:]
    parser = argparse.ArgumentParser(description="Camera-Matched Headless Blender QA Renderer & Contact Sheet Stitcher")
    parser.add_argument("--pass-name", default="pass_00", help="Render pass folder name (default: pass_00)")
    parser.add_argument("--max-street", type=int, default=12, help="Max street cameras to render per pass (default: 12)")
    parser.add_argument("--width", type=int, default=960, help="Render width in px (default: 960)")
    parser.add_argument("--height", type=int, default=540, help="Render height in px (default: 540)")
    parser.add_argument("--samples", type=int, default=24, help="EEVEE TAA render samples (default: 24)")
    parser.add_argument("--stitch-dir", default="", help="System Python mode: stitch PNG contact sheets from an existing pass folder")
    return parser.parse_args(argv)


def _load_ui_font(size: int):
    if not HAS_PIL:
        return None
    for fname in ("segoeui.ttf", "arialbd.ttf", "arial.ttf", "DejaVuSans-Bold.ttf"):
        for base in ("C:/Windows/Fonts", "/usr/share/fonts/truetype/dejavu", "/System/Library/Fonts/Supplemental"):
            p = Path(base) / fname
            if p.exists():
                try:
                    return ImageFont.truetype(str(p), size)
                except Exception:
                    pass
    return ImageFont.load_default()


def stitch_contact_sheets(pass_dir: Path) -> List[Path]:
    manifest_path = pass_dir / "qa_manifest.json"
    if not manifest_path.exists():
        raise SystemExit(f"Missing qa_manifest.json in {pass_dir}")
    doc = json.loads(manifest_path.read_text(encoding="utf-8"))
    refs_dir = Path(doc.get("refs_dir", ""))
    items = doc.get("renders", [])

    html_cards = []
    for it in items:
        r_file = it["render_file"]
        p_rel = it.get("photo_file") or ""
        p_abs = (refs_dir / p_rel) if p_rel else None
        if p_abs and p_abs.exists():
            real_url = p_abs.as_uri()
            html_cards.append(
                f"<div class='pair'><div class='cap'>{it['camera_name']} | Year {it.get('capture_year') or 'n/a'} | Heading {it.get('compass_deg', 0):.0f} deg</div>"
                f"<div class='grid2'><img src='{real_url}' title='Real Photo'/><img src='{r_file}' title='Blender Render'/></div></div>"
            )
        else:
            html_cards.append(
                f"<div class='pair'><div class='cap'>{it['camera_name']} ({it.get('kind', 'overview')})</div>"
                f"<img src='{r_file}' class='single'/></div>"
            )

    html = (
        "<!DOCTYPE html><html><head><meta charset='utf-8'><title>QA Compare - "
        + doc.get("slot_id", "")
        + "</title><style>"
        "body{background:#0b0f17;color:#e2e8f0;font-family:Segoe UI,sans-serif;padding:18px;margin:0;}"
        "h1{font-size:18px;margin-bottom:14px;} .pair{background:#111827;border:1px solid #263248;border-radius:10px;padding:10px;margin-bottom:14px;}"
        ".cap{font-size:12px;font-weight:700;color:#7dd3fc;margin-bottom:8px;}"
        ".grid2{display:grid;grid-template-columns:1fr 1fr;gap:10px;} img{width:100%;border-radius:6px;background:#000;}"
        ".single{max-width:960px;display:block;}"
        "</style></head><body><h1>Headless Blender QA Compare - "
        + f"{doc.get('slot_id', '')} / {doc.get('pass_name', '')}"
        + " (Left: Real Photo | Right: Blender 5.3 Render)</h1>"
        + "\n".join(html_cards)
        + "</body></html>"
    )
    (pass_dir / "qa_compare.html").write_text(html, encoding="utf-8")

    if not HAS_PIL:
        print("  [NOTE] Pillow not installed in this Python; wrote qa_compare.html. Run with system Python `--stitch-dir` for PNG sheets.")
        return []

    font_hdr = _load_ui_font(16)
    font_cap = _load_ui_font(13)
    written: List[Path] = []

    # 1. Overview 2x2 Contact Sheet
    overviews = [it for it in items if it.get("kind") == "overview"]
    if overviews:
        cw, ch, pad, cap = 640, 360, 14, 26
        sheet = Image.new("RGB", (cw * 2 + pad * 3, ch * 2 + pad * 3 + 42), (12, 16, 23))
        draw = ImageDraw.Draw(sheet)
        draw.text(
            (pad, 12),
            f"Blender 5.3 Overview Sheet - {doc.get('slot_id')} ({doc.get('pass_name')})",
            fill=(241, 245, 249),
            font=font_hdr,
        )
        for idx, it in enumerate(overviews[:4]):
            rp = pass_dir / it["render_file"]
            if not rp.exists():
                continue
            im = Image.open(rp).convert("RGB").resize((cw, ch - cap), Image.Resampling.LANCZOS)
            x = pad + (idx % 2) * (cw + pad)
            y = 42 + pad + (idx // 2) * (ch + pad)
            sheet.paste(im, (x, y))
            draw.rectangle([x, y + ch - cap, x + cw, y + ch], fill=(18, 25, 38))
            draw.text((x + 8, y + ch - cap + 5), it["camera_name"], fill=(226, 232, 240), font=font_cap)
        out_p = pass_dir / f"{doc.get('slot_id')}_{doc.get('pass_name')}_overviews.png"
        sheet.save(out_p, format="PNG", optimize=True)
        written.append(out_p)

    # 2. Side-by-Side [Real Photo | Blender Render] Street Contact Sheets (4 pairs per sheet)
    streets = [it for it in items if it.get("kind") == "street"]
    for chunk_i in range(0, len(streets), 4):
        batch = streets[chunk_i : chunk_i + 4]
        pw, ph, pad, cap = 600, 340, 12, 26
        W = pw * 2 + pad * 3
        H = 42 + len(batch) * (ph + cap + pad) + pad
        sheet = Image.new("RGB", (W, H), (12, 16, 23))
        draw = ImageDraw.Draw(sheet)
        draw.text(
            (pad, 12),
            f"Street Match Sheet #{chunk_i // 4 + 1} - {doc.get('slot_id')} ({doc.get('pass_name')})  [LEFT: REAL PHOTO | RIGHT: BLENDER 5.3 RENDER]",
            fill=(241, 245, 249),
            font=font_hdr,
        )
        for row_i, it in enumerate(batch):
            y = 42 + pad + row_i * (ph + cap + pad)
            draw.rectangle([pad, y, W - pad, y + cap], fill=(20, 29, 44))
            draw.text(
                (pad + 8, y + 5),
                f"{it['camera_name']} | Photo Year: {it.get('capture_year') or 'n/a'} | Heading: {it.get('compass_deg', 0):.0f} deg",
                fill=(125, 211, 252),
                font=font_cap,
            )
            p_path = refs_dir / (it.get("photo_file") or "")
            if p_path.exists():
                real_im = Image.open(p_path).convert("RGB").resize((pw, ph), Image.Resampling.LANCZOS)
                sheet.paste(real_im, (pad, y + cap))
            r_path = pass_dir / it["render_file"]
            if r_path.exists():
                ren_im = Image.open(r_path).convert("RGB").resize((pw, ph), Image.Resampling.LANCZOS)
                sheet.paste(ren_im, (pad * 2 + pw, y + cap))
        out_p = pass_dir / f"{doc.get('slot_id')}_{doc.get('pass_name')}_street_pairs_{chunk_i // 4 + 1:02d}.png"
        sheet.save(out_p, format="PNG", optimize=True)
        written.append(out_p)

    for wp in written:
        print(f"  [SHEET] {wp}")
    return written


def run_blender_render(args: argparse.Namespace) -> None:
    scene = bpy.context.scene
    slot_id = str(scene.get("nyc_slot_id") or Path(bpy.data.filepath).stem.replace("_base", ""))
    refs_dir = str(scene.get("nyc_refs_dir") or "")

    blend_dir = Path(bpy.data.filepath).resolve().parent if bpy.data.filepath else Path("builds") / slot_id
    pass_dir = blend_dir / "qa_renders" / args.pass_name
    pass_dir.mkdir(parents=True, exist_ok=True)

    scene.render.resolution_x = args.width
    scene.render.resolution_y = args.height
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"

    if hasattr(scene, "eevee") and hasattr(scene.eevee, "taa_render_samples"):
        scene.eevee.taa_render_samples = args.samples

    cam_col = bpy.data.collections.get("06_QA_Cameras")
    all_cams = list(cam_col.objects) if cam_col else [o for o in scene.objects if o.type == "CAMERA"]

    overviews = sorted([c for c in all_cams if c.get("qa_kind") == "overview"], key=lambda o: o.name)
    streets = sorted([c for c in all_cams if c.get("qa_kind") == "street"], key=lambda o: o.name)[: args.max_street]
    targets = overviews + streets

    print(f"\n=== Headless Blender 5.3 QA Render: {slot_id} / {args.pass_name} ({len(targets)} cameras) ===")
    manifest_items = []
    for idx, cam_obj in enumerate(targets, start=1):
        scene.camera = cam_obj
        fname = f"{idx:02d}_{cam_obj.name}.png"
        out_file = pass_dir / fname
        scene.render.filepath = str(out_file)
        bpy.ops.render.render(write_still=True)
        manifest_items.append({
            "camera_name": cam_obj.name,
            "kind": str(cam_obj.get("qa_kind") or "overview"),
            "render_file": fname,
            "photo_file": str(cam_obj.get("qa_photo_file") or ""),
            "capture_year": int(cam_obj.get("qa_capture_year") or 0),
            "compass_deg": float(cam_obj.get("qa_compass_deg") or 0.0),
        })
        print(f"  [{idx}/{len(targets)}] Rendered {fname}")

    manifest_doc = {
        "slot_id": slot_id,
        "pass_name": args.pass_name,
        "refs_dir": refs_dir,
        "blend_file": bpy.data.filepath,
        "renders": manifest_items,
    }
    (pass_dir / "qa_manifest.json").write_text(json.dumps(manifest_doc, indent=2), encoding="utf-8")
    stitch_contact_sheets(pass_dir)
    print(f"  [DONE] QA renders ready -> {pass_dir}\n")


def main() -> None:
    args = parse_args()
    if args.stitch_dir:
        stitch_contact_sheets(Path(args.stitch_dir).resolve())
        return
    if not IN_BLENDER:
        raise SystemExit(
            "Run inside Blender (`blender --background <file>.blend --python pipeline/scripts/render_qa_cameras.py`) "
            "or pass `--stitch-dir <pass_folder>` in system Python."
        )
    run_blender_render(args)


if __name__ == "__main__":
    main()