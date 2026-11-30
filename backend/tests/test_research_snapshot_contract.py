import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))


def test_frontend_research_snapshot_matches_accepted_pair_level_evidence(tmp_path):
    from build_research_snapshot import DEFAULT_OUTPUT, PUBLIC_OUTPUT, build_snapshot

    generated = build_snapshot()
    checked_in = json.loads(DEFAULT_OUTPUT.read_text(encoding="utf-8"))
    public_copy = json.loads(PUBLIC_OUTPUT.read_text(encoding="utf-8"))
    output = tmp_path / "validated-study.json"
    output.write_text(json.dumps(generated, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    assert json.loads(output.read_text(encoding="utf-8")) == checked_in
    assert public_copy == checked_in
    assert generated["audit"]["completed_runs"] == 60
    assert generated["audit"]["pre_period_equal_pairs"] == 30
    assert generated["audit"]["pre_period_snapshots_per_pair"] == 169
    assert generated["results"]["food_shortage"]["shop_stock"]["mean_delta"] == -49.6
    assert generated["results"]["new_shop"]["shop_stock"]["mean_delta"] == 80.5
    assert len(generated["results"]["food_shortage"]["shop_stock"]["seed_deltas"]) == 10
