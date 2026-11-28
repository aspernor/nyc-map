"""Generate a clean-room `gta5.meta` for FiveM `replace_level_meta` that strips vanilla Los Santos map RPFs.

Reads the local GTA V / GTA V Enhanced `common.rpf` (`data/levels/gta5/gta5.meta` + `images.meta`)
and emits a standalone `data/gta5.meta` keeping core engine, prop (`CONTENTS_PROPS`), vehiclemod,
shader, texture, weather, and timecycle mounts while omitting all vanilla Los Santos & Blaine County
terrain, city, interior, navmesh, road-path, distant-light, and train mounts.
"""
from __future__ import annotations

import re
from pathlib import Path
import fivefury

STRIP_SUBSTRINGS = (
    "levels/gta5/_citye/",
    "levels/gta5/_cityw/",
    "levels/gta5/_hills/",
    "levels/gta5/_prologue/",
    "levels/gta5/destruction/",
    "levels/gta5/outsource/",
    "levels/gta5/navmeshes",
    "levels/gta5/paths.rpf",
    "levels/gta5/waypointrec.rpf",
    "levels/gta5/lodlights.rpf",
    "distantlights",
    "sp_manifest",
    "trains.xml",
    "traintracks.xml",
    "maparea.ipl",
    "popzone.ipl",
    "ambient.ipl",
    "ambient_leeds.ipl",
    "ambient_mp.ipl",
    "ambient_sd.ipl",
)


def _should_keep_item(item_xml: str) -> bool:
    m = re.search(r"<filename>([^<]+)</filename>", item_xml, re.I)
    if not m:
        return True
    fname = m.group(1).strip().lower().replace("\\", "/")
    if "levels/gta5/interiors/" in fname:
        # Keep prop archetype definitions (`int_props/*.ityp`), strip actual vanilla MLO interior RPFs
        return "int_props/" in fname
    return not any(tok in fname for tok in STRIP_SUBSTRINGS)


def generate_clean_level_meta(
    gta_root: Path = Path(r"D:\Program Files (x86)\Epic Games\GTAVEnhanced"),
    out_meta_path: Path | None = None,
) -> Path:
    if out_meta_path is None:
        out_meta_path = (
            Path(__file__).resolve().parent
            / "resources"
            / "city_world_loader"
            / "data"
            / "gta5.meta"
        )

    common_rpf = Path(gta_root) / "common.rpf"
    rpf = fivefury.RpfArchive.from_path(common_rpf)
    gta5_txt = ""
    images_txt = ""
    for entry in rpf.iter_entries():
        p = getattr(entry, "path", "")
        if p == "data/levels/gta5/gta5.meta":
            gta5_txt = rpf.read_entry_bytes(entry).decode("utf-8", "replace")
        elif p == "data/levels/gta5/images.meta":
            images_txt = rpf.read_entry_bytes(entry).decode("utf-8", "replace")

    if not gta5_txt or not images_txt:
        raise RuntimeError(f"Could not locate gta5.meta and images.meta in {common_rpf}")

    item_re = re.compile(r"<Item>.*?</Item>", re.S)

    img_items = [it for it in item_re.findall(images_txt) if _should_keep_item(it)]

    df_match = re.search(r"<dataFiles>(.*)</dataFiles>", gta5_txt, re.S)
    if not df_match:
        raise RuntimeError("Malformed gta5.meta: missing <dataFiles>")
    gta_items = [it for it in item_re.findall(df_match.group(1)) if _should_keep_item(it)]

    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        "<CDataFileMgr__ContentsOfDataFileXml>",
        "  <disabledFiles/>",
        "  <includedXmlFiles>",
        "    <Item>",
        '      <xi:include href="commoncrc:/data/common.meta" xpointer="xpointer(/dataFiles)"/>',
        "    </Item>",
        "    <Item>",
        '      <xi:include href="commoncrc:/data/common_anim.meta" xpointer="xpointer(/dataFiles)"/>',
        "    </Item>",
        "  </includedXmlFiles>",
        "  <includedDataFiles>",
        "    <Item>commoncrc:/data/common_cutscene.meta</Item>",
        "  </includedDataFiles>",
        "  <dataFiles>",
    ]
    for block in [*img_items, *gta_items]:
        lines.append("    " + block.strip())
    lines.append("  </dataFiles>")
    lines.append("</CDataFileMgr__ContentsOfDataFileXml>")
    out_meta_path.parent.mkdir(parents=True, exist_ok=True)
    out_meta_path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return out_meta_path


if __name__ == "__main__":
    p = generate_clean_level_meta()
    print(f"Generated {p} ({p.stat().st_size} bytes)")
