from __future__ import annotations

from src.gis.gemini_orthophoto_reviewer import ALLOWED_CLASSES, _response_schema, build_review_prompt


def test_orthophoto_prompt_prohibits_geometry_invention_and_text_transcription():
    prompt = build_review_prompt(tile_id=7, semantic_hints=["cemetery"])
    assert "Tile ID: 7" in prompt
    assert "cemetery" in prompt
    assert "Do not infer" in prompt
    assert "Do not describe or transcribe text" in prompt
    assert "cannot authorize a render surface" in prompt


def test_orthophoto_schema_limits_classes_to_review_taxonomy():
    schema = _response_schema()
    classes = schema["properties"]["observed_classes"]["items"]["properties"]["class"]["enum"]
    assert tuple(classes) == ALLOWED_CLASSES
    assert schema["properties"]["requires_source_geometry"]["type"] == "BOOLEAN"
