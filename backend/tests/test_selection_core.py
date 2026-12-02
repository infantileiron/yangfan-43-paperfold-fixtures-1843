"""Business-level tests for batch leave-out parameter selection rules.

Run with: python -m pytest tests/test_selection_core.py -q  (from backend/).
"""
import numpy as np
import pytest

from src.business import selection
from src.business.selection import (
    SelectionError,
    anchor_family_indices,
    choose_parameter,
    evaluate_candidate,
    fit_version_representatives,
    normalize_pair,
    plan_batches,
    revalidate,
    run_selection,
)

FEATURE_KEYS = ("thickness", "channel", "depth", "rebound", "offset")


def make_row(sample_id, batch, center):
    return {
        "sample_id": sample_id,
        "split": "历史试条",
        "batch_id": batch,
        **{key: float(value) for key, value in zip(FEATURE_KEYS, center)},
    }


# 四个纸批沿五个量错开；B1/B2 较近，B3/B4 更远，保证远端卡页对在留验口径下稳定异族。
def safe_rows():
    centers = {
        "B1": (0.50, 0.90, 0.22, 11.0, 0.20),
        "B2": (0.85, 1.50, 0.34, 16.0, 0.30),
        "B3": (1.80, 4.10, 0.95, 35.0, 0.90),
        "B4": (2.40, 5.70, 1.35, 48.0, 1.25),
    }
    rows = []
    for batch, center in centers.items():
        for i in range(10):
            rows.append(make_row(f"{batch}-S{i:02d}", batch, center))
    return rows


def safe_pairs():
    return [
        # 远端跨批卡页对：任一端所在批被留出时，最近的训练族都属于第三/中间批，不会与对端同族
        {"pair_id": "CP1", "sample_a": "B1-S00", "sample_b": "B4-S00", "kind": "card_page"},
        {"pair_id": "CP2", "sample_a": "B4-S00", "sample_b": "B1-S00", "kind": "card_page"},
        {"pair_id": "CP3", "sample_a": "B2-S00", "sample_b": "B3-S00", "kind": "card_page"},
        {"pair_id": "POS1", "sample_a": "B1-S01", "sample_b": "B1-S02", "expected_same": True},
        {"pair_id": "POS2", "sample_a": "B2-S01", "sample_b": "B2-S02", "expected_same": True},
        {"pair_id": "POS3", "sample_a": "B3-S01", "sample_b": "B3-S02", "expected_same": True},
    ]


# 相邻近距批 + 首行即代表：留验时held批被吸到相邻训练族，卡页对在所有分位下误并（选参失败场景）。
def tricky_rows():
    centers = {
        "B1": (0.55, 0.95, 0.25, 12.0, 0.22),
        "B2": (1.05, 2.20, 0.50, 21.0, 0.40),
        "B3": (1.60, 3.50, 0.82, 34.0, 0.78),
    }
    rows = []
    for batch, center in centers.items():
        for i in range(12):
            rows.append(make_row(f"{batch}-S{i:02d}", batch, center))
    return rows


def tricky_pairs():
    return [
        {"pair_id": "CP1", "sample_a": "B2-S00", "sample_b": "B3-S00", "kind": "card_page"},
        {"pair_id": "CP2", "sample_a": "B1-S00", "sample_b": "B2-S00", "kind": "card_page"},
        {"pair_id": "POS1", "sample_a": "B1-S01", "sample_b": "B1-S02", "expected_same": True},
    ]


def test_normalize_pair_card_forces_negative_and_aliases():
    pair = normalize_pair({"a": "X1", "b": "X2", "pair_type": "卡页对"})
    assert pair["kind"] == "card_page"
    assert pair["expected_same"] is False
    assert pair["sample_a"] == "X1" and pair["sample_b"] == "X2"
    assert pair["pair_id"]


def test_unknown_pair_endpoint_raises():
    with pytest.raises(SelectionError):
        run_selection(safe_rows(), [{"sample_a": "B1-S00", "sample_b": "GHOST", "kind": "card_page"}],
                      parameters=[0.5])


def test_plan_batches_respects_snapshot_and_sealed():
    rows = safe_rows()
    active, sealed = plan_batches(rows, sealed_batches=["B2"], batch_ids=["B1", "B2", "B3"])
    assert active == ["B1", "B3"]  # 冻结快照内、且未封存
    assert sealed == {"B2"}
    active2, _ = plan_batches(rows, batch_ids=["B1"])
    assert active2 == ["B1"]  # 快照之后新到的批不在留验范围


def test_each_fold_excludes_the_held_batch_and_sealed_batches():
    rows = safe_rows()
    report = evaluate_candidate(rows, safe_pairs(), 0.52, sealed_batches=["B4"])
    assert report["fit_ok"] is True
    held = {fold["batch"]: fold for fold in report["folds"]}
    assert set(held) == {"B1", "B2", "B3"}  # B4 封存，不设折
    for fold in report["folds"]:
        assert fold["batch"] not in fold["train_batches"]  # 留出整批不参加当次拟合
        assert "B4" not in fold["train_batches"]  # 封存批不参加当次拟合
    # 每批 10 条；B4 封存（10 条全程排除），留出某批后训练集为另外两个未封存批 = 20 条
    assert held["B1"]["train_size"] == 20
    assert held["B2"]["train_size"] == 20
    assert held["B3"]["train_size"] == 20


def test_sealed_batch_representatives_excluded():
    fit = fit_version_representatives(safe_rows(), 0.52, sealed_batches=["B1", "B2"])
    batches = {rep["batch_id"] for rep in fit["representatives"]}
    assert batches <= {"B3", "B4"}
    assert fit["family_count"] >= 1


def test_safe_data_all_candidates_pass_and_smallest_quantile_wins_tie():
    rows, pairs = safe_rows(), safe_pairs()
    report = run_selection(rows, pairs, parameters=[0.6, 0.4, 0.2])  # 故意乱序传入
    assert report["chosen_parameter"] == 0.2  # 分数并列时显式取更小分位，与传入顺序无关
    chosen = report["chosen"]
    assert chosen["card_violation_count"] == 0
    assert chosen["card_total"] == 3
    assert chosen["recognized"] == chosen["scored"] == 6
    assert choose_parameter(rows, pairs, parameters=[0.6, 0.4, 0.2]) == 0.2


def test_revalidate_gate_passes_for_safe_parameter():
    gate = revalidate(safe_rows(), safe_pairs(), 0.52)
    assert gate["ok"] is True
    assert gate["card_violation_count"] == 0


def test_tricky_data_vetoes_all_and_reports_failure():
    report = run_selection(tricky_rows(), tricky_pairs(), parameters=[0.2, 0.52, 0.8])
    assert report["chosen_parameter"] is None
    assert "卡页对" in report["reason"]
    for candidate in report["candidates"]:
        assert candidate["card_violation_count"] >= 1


def test_revalidate_gate_fails_on_tricky_card_pairs():
    gate = revalidate(tricky_rows(), tricky_pairs(), 0.52)
    assert gate["ok"] is False
    assert gate["card_violation_count"] >= 1
    assert "卡页" in gate["reason"]


def test_selection_loop_veto_then_max_score_and_tie_break(monkeypatch):
    """用脚本化候选报告验证选参循环本身的三条规则。"""
    scorable_verdict = [{"pair_id": "P1", "kind": "measured", "skipped": False, "correct": True,
                         "predicted_same": True, "violation": False, "expected_same": True}]
    scripted = {
        0.20: dict(parameter=0.20, fit_ok=True, card_violation_count=1, recognized=5, same_recognized=3),
        0.40: dict(parameter=0.40, fit_ok=True, card_violation_count=0, recognized=4, same_recognized=3),
        0.60: dict(parameter=0.60, fit_ok=True, card_violation_count=0, recognized=8, same_recognized=4),
        0.80: dict(parameter=0.80, fit_ok=True, card_violation_count=0, recognized=8, same_recognized=4),
        0.30: dict(parameter=0.30, fit_ok=False, card_violation_count=0, recognized=0, same_recognized=0),
    }

    def fake_evaluate(rows, pairs, parameter, sealed_batches=None, batch_ids=None):
        item = dict(scripted[round(float(parameter), 2)])
        item["pair_results"] = list(scorable_verdict)
        return item

    monkeypatch.setattr(selection, "evaluate_candidate", fake_evaluate)
    row = {"sample_id": "r1", **{key: 1.0 for key in FEATURE_KEYS}}
    report = run_selection([row], [{"sample_a": "r1", "sample_b": "r1"}],
                           parameters=[0.2, 0.3, 0.4, 0.6, 0.8])
    # 0.2 卡页误并被淘汰；0.3 拟合失败；0.6 与 0.8 计分并列 → 更小的 0.6 中选
    assert report["chosen_parameter"] == 0.6
    assert report["reason"] is None


def test_all_candidates_vetoed_returns_failure_reason(monkeypatch):
    def fake_evaluate(rows, pairs, parameter, sealed_batches=None, batch_ids=None):
        return {"parameter": parameter, "fit_ok": True, "card_violation_count": 2,
                "recognized": 0, "same_recognized": 0,
                "pair_results": [
                    {"pair_id": "CP", "kind": "card_page", "skipped": False, "correct": False,
                     "predicted_same": True, "violation": True, "fold_batch": "B1",
                     "sample_a": "a", "sample_b": "b", "expected_same": False}],
                "card_violations": []}

    monkeypatch.setattr(selection, "evaluate_candidate", fake_evaluate)
    row = {"sample_id": "r1", **{key: 1.0 for key in FEATURE_KEYS}}
    report = run_selection([row], [{"sample_a": "r1", "sample_b": "r1", "kind": "card_page"}],
                            parameters=[0.5])
    assert report["chosen_parameter"] is None
    assert "卡页对" in report["reason"]


def test_anchor_family_indices_maps_to_nearest_exemplar():
    features = np.array([[0.0], [10.0], [1.0], [9.0]])  # 简化坐标
    reps = anchor_family_indices(features, [0, 1])
    assert reps == [0, 1, 0, 1]
