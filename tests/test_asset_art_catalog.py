import json
from pathlib import Path


def test_asset_art_catalog_has_safe_unique_conversion_briefs():
    catalog = json.loads((Path(__file__).parents[1] / "config" / "asset_art_catalog.json").read_text())
    assets = catalog["assets"]
    identifiers = [item["id"] for item in assets]
    assert len(identifiers) == len(set(identifiers))
    candidates = [item for item in assets if item["kind"] in {"target_prop_candidate", "procedural_kit_reference"}]
    assert candidates
    assert all("prompt" in item for item in candidates)
    assert "logos" in " ".join(catalog["image_contract"]["constraints"]).lower()
    assert any(item["kind"] == "gis_generated_geometry" for item in assets)
