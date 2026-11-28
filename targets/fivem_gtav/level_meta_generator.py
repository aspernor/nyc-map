"""Generate a clean-room `gta5.meta` for FiveM `replace_level_meta` that strips vanilla Los Santos map RPFs.

Used together with `city_blank_world` (`targets/fivem_gtav/blank_world.py`): this level file stops
the base Los Santos map from loading at all, which costs no streaming slots, and the blank world
covers only the map pieces that DLC packs and title-update patches add back. Streaming a blank
file for every base map piece instead overflows the game's MapDataStore (+5,000) and StaticBounds
(+10,000) pool limits, which leaves no room for the city's own files.

A change to this file only takes effect when the game starts, not on `restart`.

Reads the local GTA V / GTA V Enhanced `common.rpf` (`data/levels/gta5/gta5.meta` + `images.meta`)
and emits a standalone `data/gta5.meta` that keeps every mount except the Los Santos and Blaine
County map geometry archives (`_citye`, `_cityw`, `_hills`, `_prologue`).
"""
from __future__ import annotations

import re
from pathlib import Path
import fivefury

# Only the map geometry archives are removed. GTA V Enhanced crashed a few seconds after spawning
# when this list also removed data the game uses at runtime (navmeshes, paths.rpf, popzone.ipl,
# the sp_manifest dependency manifest, destruction, interiors, lights and ambient ipls), so those
# stay. Anything they still make visible is handled separately and kept small.
STRIP_SUBSTRINGS = (
    "levels/gta5/_citye/",
    "levels/gta5/_cityw/",
    "levels/gta5/_hills/",
    "levels/gta5/_prologue/",
)

# Kept mounted inside those folders:
#  * placement archives (*_metadata.rpf: the map's .ymap and .ytyp files). DLC packs run change
#    sets that edit base-map placements, and GTA V Enhanced crashed 2-3 s after spawning whenever
#    those placements were missing. With them kept but the model and collision archives switched
#    off, the placements exist but have nothing to draw and nothing to collide with.
#  * shared-asset ("xref") archives: models and textures other content still uses, no placements.
KEEP_SUBSTRINGS = ("_metadata.rpf", "_xr.rpf", "xref.rpf")


def _should_keep_item(item_xml: str) -> bool:
    m = re.search(r"<filename>([^<]+)</filename>", item_xml, re.I)
    if not m:
        return True
    fname = m.group(1).strip().lower().replace("\\", "/")
    if any(tok in fname for tok in KEEP_SUBSTRINGS):
        return True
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

    out_meta_path.parent.mkdir(parents=True, exist_ok=True)
    out_meta_path.write_text(build_level_meta(gta5_txt, images_txt), encoding="utf-8", newline="\n")
    return out_meta_path


def build_level_meta(gta5_txt: str, images_txt: str) -> str:
    """Return the game's own gta5.meta, unchanged except for a filled-in <disabledFiles> list.

    The game skips every archive named in <disabledFiles>, so the file keeps its original structure
    (including its xi:include of images.meta). An earlier version rebuilt the file with the image
    list inlined; GTA V Enhanced crashed right after spawning with that, while the unchanged
    original loads fine.
    """
    item_re = re.compile(r"<Item>.*?</Item>", re.S)
    disabled: list[str] = []
    for item in item_re.findall(images_txt) + item_re.findall(gta5_txt):
        if _should_keep_item(item):
            continue
        name = re.search(r"<filename>([^<]+)</filename>", item, re.I).group(1).strip()
        if name not in disabled:
            disabled.append(name)
    block = "<disabledFiles>\n" + "".join(f"    <Item>{name}</Item>\n" for name in disabled) + "  </disabledFiles>"
    out, count = re.subn(r"<disabledFiles\s*/>|<disabledFiles>.*?</disabledFiles>", lambda _m: block, gta5_txt,
                         count=1, flags=re.S)
    if count != 1:
        raise RuntimeError("Malformed gta5.meta: missing <disabledFiles>")
    return out


if __name__ == "__main__":
    p = generate_clean_level_meta()
    print(f"Generated {p} ({p.stat().st_size} bytes)")
