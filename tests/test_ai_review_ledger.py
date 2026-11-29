import json

from src.gis.ai_review_ledger import audit_review_ledger, build_review_queue, write_review_queue


def _contract():
    tile = {
        "id": "sample__tile_7", "slice_id": "sample", "world_origin": [0, 0, 0], "priority": 4,
        "real_world_reference": {"available": True}, "preflight_findings": [],
    }
    return {"tiles": [tile], "aerial_views": [{"id": "sample__tile_7__aerial_top", "camera": {}}],
            "pedestrian_sweeps": [{"id": "sample__tile_7__street_x_00", "sample_count": 80}]}


def test_splits_sweeps_and_requires_every_task():
    queue = build_review_queue(_contract(), samples_per_task=35)
    assert len(queue) == 4  # one aerial, then 35/35/10 sweep samples
    assert [item["sample_count"] for item in queue if item["kind"] == "pedestrian_sweep_segment"] == [35, 35, 10]
    partial = audit_review_ledger(queue, [{"task_id": queue[0]["id"], "status": "accepted"}])
    assert partial["ready"] is False
    assert len(partial["missing"]) == 3


def test_high_finding_prevents_completion_and_output_is_jsonl(tmp_path):
    contract = _contract()
    paths = write_review_queue(contract, tmp_path, samples_per_task=80)
    queue = [json.loads(line) for line in paths["queue"].read_text().splitlines()]
    ledger = [{"task_id": task["id"], "status": "accepted", "findings": []} for task in queue]
    ledger[-1] = {"task_id": queue[-1]["id"], "status": "findings", "findings": [{"severity": "high", "code": "isolated_signal"}]}
    result = audit_review_ledger(queue, ledger)
    assert result["ready"] is False
    assert result["unaccepted_high_or_blocker"][0]["code"] == "isolated_signal"
