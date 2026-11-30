import json

import pytest

from tools.gemini_asset_images import asset_by_id, build_prompt, build_request, load_key


def _catalog():
    return {
        "image_contract": {"format": "six views", "background": "neutral", "camera": "orthographic", "constraints": ["No logos."]},
        "assets": [
            {"id": "prop", "kind": "target_prop_candidate", "dimensions_m": [1, 2, 3], "prompt": "A clean generic prop."},
            {"id": "roads", "kind": "gis_generated_geometry", "reason": "source geometry"},
        ],
    }


def test_prompt_preserves_asset_and_shared_clean_ip_contract():
    catalog = _catalog()
    prompt = build_prompt(catalog, asset_by_id(catalog, "prop"))
    assert "A clean generic prop." in prompt
    assert "No logos." in prompt
    assert "1 m wide" in prompt
    assert build_request(prompt)["generationConfig"]["responseModalities"] == ["TEXT", "IMAGE"]


def test_gis_asset_cannot_be_sent_to_image_generation():
    with pytest.raises(ValueError, match="GIS-generated"):
        asset_by_id(_catalog(), "roads")


def test_load_key_from_ignored_env_file_without_printing(tmp_path, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    env = tmp_path / ".env"
    env.write_text("GEMINI_API_KEY=test-key\n")
    assert load_key(env) == "test-key"
