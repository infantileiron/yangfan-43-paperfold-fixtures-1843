"""批次留验的实测配对选参、卡页安全否决与换版复验核心。

业务口径（对应班次选参规则）：

1. 同批纸的试条轮廓过于接近，把试条打散做随机验证会高估分族准度，因此选参采用
   **逐批留验（leave-one-batch-out）**：每一轮留出整批纸批作为验证批，该批的全部
   记录都不进入当次拟合。
2. 用**实测配对**评价候选参数（``preference_quantile`` 网格）：逐对判定两个样本是否
   被分到同族，并与实测关系对照计分；每对在一次选参中只计分一次。
3. **卡页对**是安全负配对（实测分属不同纸族，错并会导致卡页）：只要某个候选参数在
   任一留验折里把卡页对判成同族，该参数立即淘汰。
4. 其余候选中，选出正确认出实测配对最多的参数；平分时取更小的偏好分位（网格升序、
   严格更优才替换，保证确定性）。
5. **封存批**不参与任何折的拟合，也不参与选参计分。
6. 换版前用同一口径**复验**：卡页对零误并才允许换版；复验不过则保留旧版。

本模块只依赖 NumPy 与既有消息传递聚类，不依赖数据库 / Web，便于直接做业务级测试。
"""

from __future__ import annotations

import hashlib
from typing import Any, Iterable

import numpy as np

from . import clustering
from .profile import PROFILE
from .profiles import FEATURES, TOLERANCE

CARD_PAGE = "card_page"
MEASURED = "measured"

CARD_KIND_TOKENS = {"card_page", "cardpage", "card", "card-pair", "卡页对", "卡页", "卡页配对"}

_BATCH_KEYS = ("batch_id", "batch", "paper_batch", "paper_batch_id", "batch_no", "batch_code", "纸批", "纸批编号")
_PAIR_A_KEYS = ("sample_a", "a", "left", "left_id", "a_id", "sample_a_id", "left_sample_id", "page_a")
_PAIR_B_KEYS = ("sample_b", "b", "right", "right_id", "b_id", "sample_b_id", "right_sample_id", "page_b")
_PAIR_ID_KEYS = ("pair_id", "id", "pair_key", "code", "编号")
_PAIR_KIND_KEYS = ("kind", "pair_type", "type", "pair_kind", "category", "类别", "配对类型")
_EXPECTED_KEYS = (
    "expected_same", "same_family", "is_same_family", "is_same", "same",
    "expected", "expect_same", "relation", "verdict", "ground_truth", "truth", "实测关系",
)
_SAME_TOKENS = {"same", "same_family", "samefamily", "match", "matched", "positive", "pos", "1", "true", "yes", "同族", "同族", "同批", "一致", "匹配", "相同"}
_DIFF_TOKENS = {"different", "diff", "different_family", "mismatch", "negative", "neg", "0", "false", "no", "异族", "不同族", "不同", "不一致", "不匹配"}


class SelectionError(ValueError):
    """选参输入口径不成立（引用缺失、数据不足等）。"""


def default_parameters() -> list[float]:
    """与运行参数控件一致的偏好分位网格（默认 0.20–0.80，步长 0.02）。"""
    control = PROFILE["parameter"]
    low = float(control["min"])
    high = float(control["max"])
    step = float(control.get("step", 0.02))
    count = int(round((high - low) / step)) + 1
    return [round(low + i * step, 2) for i in range(count)]


def row_batch(row: dict[str, Any]) -> str | None:
    """取记录所属纸批编号；没有批次口径时返回 None。"""
    for key in _BATCH_KEYS:
        value = row.get(key)
        if value is not None and str(value).strip() != "":
            return str(value).strip()
    return None


def feature_vector(row: dict[str, Any]) -> np.ndarray:
    try:
        return np.array([float(row[key]) for key in FEATURES], dtype=float) / TOLERANCE
    except (KeyError, TypeError, ValueError) as exc:
        raise SelectionError(f"记录 {row.get('sample_id', '?')} 的五个截面量不完整或不是数字。") from exc


def feature_matrix(rows: list[dict[str, Any]]) -> np.ndarray:
    return np.vstack([feature_vector(row) for row in rows])


def _as_bool(value: Any) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return bool(value)
    token = str(value).strip().lower().replace(" ", "")
    if token in _SAME_TOKENS:
        return True
    if token in _DIFF_TOKENS:
        return False
    return None


def pair_identity(pair: dict[str, Any], index: int = 0) -> str:
    for key in _PAIR_ID_KEYS:
        value = pair.get(key)
        if value is not None and str(value).strip() != "":
            return str(value).strip()
    a = str(pair.get("sample_a") or pair.get("a") or "").strip()
    b = str(pair.get("sample_b") or pair.get("b") or "").strip()
    kind = str(pair.get("kind") or pair.get("pair_type") or MEASURED).strip()
    digest = hashlib.sha1(f"{a}\u0000{b}\u0000{kind}".encode("utf-8")).hexdigest()[:16]
    return f"PAIR-{index + 1:04d}-{digest}"


def normalize_pair(pair: Any, index: int = 0) -> dict[str, Any]:
    """把宽松的配对输入归一化为 ``{pair_id, sample_a, sample_b, kind, expected_same}``。"""
    if isinstance(pair, (list, tuple)):
        if len(pair) < 2:
            raise SelectionError(f"第 {index + 1} 条配对至少需要两个样本编号。")
        pair = {"sample_a": pair[0], "sample_b": pair[1]}
    if not isinstance(pair, dict):
        raise SelectionError(f"第 {index + 1} 条配对格式不被支持。")

    def first(keys: Iterable[str]) -> Any:
        for key in keys:
            if pair.get(key) is not None and str(pair.get(key)).strip() != "":
                return pair.get(key)
        return None

    sample_a = first(_PAIR_A_KEYS)
    sample_b = first(_PAIR_B_KEYS)
    if sample_a is None or sample_b is None:
        raise SelectionError(f"第 {index + 1} 条配对缺少两端样本编号。")
    raw_kind = first(_PAIR_KIND_KEYS)
    kind_token = str(raw_kind).strip().lower().replace(" ", "") if raw_kind is not None else MEASURED
    is_card = kind_token in {t.lower().replace(" ", "") for t in CARD_KIND_TOKENS} or "卡页" in str(raw_kind or "")
    kind = CARD_PAGE if is_card else MEASURED

    expected = None
    for key in _EXPECTED_KEYS:
        if key in pair and pair[key] is not None:
            expected = _as_bool(pair[key])
            if expected is not None:
                break
    if kind == CARD_PAGE:
        # 卡页对是已知的安全负配对：绝不能归同族。
        expected = False

    return {
        "pair_id": pair_identity(pair, index),
        "sample_a": str(sample_a).strip(),
        "sample_b": str(sample_b).strip(),
        "kind": kind,
        "expected_same": expected,
        "note": str(pair.get("note") or "").strip() or None,
    }


def normalize_pairs(pairs: Iterable[Any]) -> list[dict[str, Any]]:
    return [normalize_pair(pair, index) for index, pair in enumerate(pairs or [])]


def validate_rows(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    if not rows or not isinstance(rows, list):
        raise SelectionError("选参需要至少一批实测轮廓记录。")
    row_by_id: dict[str, dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict):
            raise SelectionError("轮廓记录必须是对象。")
        identifier = row.get("sample_id")
        if identifier is None or str(identifier).strip() == "":
            raise SelectionError("存在缺少 sample_id 的轮廓记录。")
        identifier = str(identifier).strip()
        if identifier in row_by_id:
            raise SelectionError(f"轮廓记录编号重复：{identifier}。")
        feature_vector(row)  # 提前暴露口径问题
        row_by_id[identifier] = row
    return row_by_id


def plan_batches(
    rows: list[dict[str, Any]],
    sealed_batches: Iterable[str] | None = None,
    batch_ids: Iterable[str] | None = None,
) -> tuple[list[str], set[str]]:
    """返回（留验批顺序，封存批集合）。

    ``batch_ids`` 是起算时冻结的“已齐纸批”快照；给出时留验范围以它为准，
    快照之后新到的纸批不会进入本次计算。
    """
    sealed = {str(b).strip() for b in (sealed_batches or []) if b is not None and str(b).strip()}
    present = list(dict.fromkeys(b for row in rows if (b := row_batch(row)) is not None))
    if batch_ids is not None:
        wanted = [str(b).strip() for b in batch_ids if b is not None and str(b).strip()]
        batches = [b for b in dict.fromkeys(wanted) if b in set(present)]
    else:
        batches = present
    active = [b for b in batches if b not in sealed]
    return active, sealed


def _row_allowed(row: dict[str, Any], held_batch: str | None, active_batches: list[str], sealed: set[str]) -> bool:
    batch = row_batch(row)
    if batch is not None and batch in sealed:
        return False
    if held_batch is not None and batch == held_batch:
        return False
    if batch is not None and active_batches is not None and batch not in set(active_batches):
        return False
    return True


def fit_family_model(train_rows: list[dict[str, Any]], parameter: float) -> dict[str, Any]:
    """在拟合折上运行消息传递分族，保留每个训练行归属的代表与代表特征。"""
    if len(train_rows) < 2:
        raise SelectionError("参与当次拟合的记录不足两条，无法确定族代表。")
    features = feature_matrix(train_rows)
    rep_of_row, iterations = clustering.cluster(features, float(parameter))
    rep_of_row = [int(index) for index in rep_of_row]
    exemplar_positions = sorted(set(rep_of_row))
    if not exemplar_positions:
        raise SelectionError("消息传递没有选出族代表。")
    return {
        "rows": train_rows,
        "features": features,
        "rep_of_row": rep_of_row,
        "exemplar_positions": exemplar_positions,
        "iterations": int(iterations),
        "parameter": float(parameter),
    }


def _family_for_endpoint(identifier: str, row: dict[str, Any], model: dict[str, Any]) -> str:
    train_index = {item["sample_id"]: position for position, item in enumerate(model["rows"])}
    if identifier in train_index:
        # 训练集内的样本直接采用消息传递给出的族（代表编号即族键）。
        exemplar_position = model["rep_of_row"][train_index[identifier]]
        return str(model["rows"][exemplar_position]["sample_id"])
    # 留出批样本不参与拟合：按标准化平方距离归到最近的训练族代表。
    vector = feature_vector(row)
    exemplar_features = model["features"][np.asarray(model["exemplar_positions"], dtype=int)]
    distances = ((exemplar_features - vector) ** 2).sum(axis=1)
    chosen = int(np.argmin(distances))
    exemplar_position = model["exemplar_positions"][chosen]
    return str(model["rows"][exemplar_position]["sample_id"])


def _pair_fold(pair: dict[str, Any], row_by_id: dict[str, dict[str, Any]], active_batches: list[str], sealed: set[str]):
    """把每对配对确定性地分配到唯一一个留验折，保证不重复计分。"""
    row_a = row_by_id[pair["sample_a"]]
    row_b = row_by_id[pair["sample_b"]]
    batch_a, batch_b = row_batch(row_a), row_batch(row_b)
    for batch in (batch_a, batch_b):
        if batch is not None and batch in sealed:
            return None, "sealed"
    active_set = set(active_batches)
    if batch_a is not None and batch_a in active_set:
        return batch_a, "batch"
    if batch_b is not None and batch_b in active_set:
        return batch_b, "batch"
    for batch in (batch_a, batch_b):
        if batch is not None and batch not in active_set:
            return None, "outside_snapshot"
    return None, "full"


def _judge_pair(
    pair: dict[str, Any],
    row_by_id: dict[str, dict[str, Any]],
    active_batches: list[str],
    sealed: set[str],
    fold_models: dict[str, dict[str, Any]],
    full_model: dict[str, Any] | None,
    fold_errors: dict[str, str],
) -> dict[str, Any]:
    verdict = {
        "pair_id": pair["pair_id"],
        "sample_a": pair["sample_a"],
        "sample_b": pair["sample_b"],
        "kind": pair["kind"],
        "expected_same": pair["expected_same"],
        "fold_batch": None,
        "predicted_same": None,
        "correct": None,
        "violation": False,
        "skipped": False,
        "reason": None,
    }
    fold, why = _pair_fold(pair, row_by_id, active_batches, sealed)
    verdict["fold_batch"] = fold
    if why in ("sealed", "outside_snapshot"):
        verdict.update(skipped=True, reason=why)
        return verdict
    model = fold_models.get(fold) if fold is not None else full_model
    if model is None:
        verdict.update(skipped=True, reason=fold_errors.get(fold or "", "fold_unavailable"))
        return verdict
    row_a = row_by_id[pair["sample_a"]]
    row_b = row_by_id[pair["sample_b"]]
    family_a = _family_for_endpoint(pair["sample_a"], row_a, model)
    family_b = _family_for_endpoint(pair["sample_b"], row_b, model)
    predicted_same = family_a == family_b
    expected = pair["expected_same"]
    verdict["predicted_same"] = bool(predicted_same)
    verdict["correct"] = (bool(predicted_same) == expected) if expected is not None else None
    verdict["violation"] = pair["kind"] == CARD_PAGE and bool(predicted_same)
    return verdict


def evaluate_candidate(
    rows: list[dict[str, Any]],
    pairs: list[dict[str, Any]],
    parameter: float,
    sealed_batches: Iterable[str] | None = None,
    batch_ids: Iterable[str] | None = None,
) -> dict[str, Any]:
    """评估单个候选分位在逐批留验口径下的配对判定结果。"""
    row_by_id = validate_rows(rows)
    normalized = normalize_pairs(pairs)
    for pair in normalized:
        if pair["sample_a"] not in row_by_id or pair["sample_b"] not in row_by_id:
            missing = pair["sample_a"] if pair["sample_a"] not in row_by_id else pair["sample_b"]
            raise SelectionError(f"配对 {pair['pair_id']} 引用了不存在的样本：{missing}。")

    active_batches, sealed = plan_batches(rows, sealed_batches, batch_ids)

    fold_models: dict[str, dict[str, Any]] = {}
    fold_info: list[dict[str, Any]] = []
    fold_errors: dict[str, str] = {}
    for batch in active_batches:
        train_rows = [row for row in rows if _row_allowed(row, batch, active_batches, sealed)]
        try:
            model = fit_family_model(train_rows, parameter)
            fold_models[batch] = model
            train_batches = sorted({row_batch(row) or "（无批）" for row in train_rows})
            fold_info.append({
                "batch": batch,
                "train_size": len(train_rows),
                "train_batches": train_batches,
                "iterations": model["iterations"],
            })
        except Exception as exc:  # 该候选在这一折无法拟合，候选整体不可用
            fold_errors[batch] = str(exc)
            fold_info.append({"batch": batch, "train_size": len(train_rows), "iterations": None, "error": str(exc)})

    full_model = None
    full_error = None
    if not fold_errors:
        full_train = [row for row in rows if _row_allowed(row, None, active_batches, sealed)]
        try:
            full_model = fit_family_model(full_train, parameter)
        except Exception as exc:
            full_error = str(exc)

    pair_results = [
        _judge_pair(pair, row_by_id, active_batches, sealed, fold_models, full_model, fold_errors)
        for pair in normalized
    ]

    card_results = [item for item in pair_results if item["kind"] == CARD_PAGE and not item["skipped"]]
    card_violations = [item for item in card_results if item["violation"]]
    scored = [item for item in pair_results if not item["skipped"] and item["correct"] is not None]
    recognized = sum(1 for item in scored if item["correct"])
    same_pairs = [item for item in pair_results if not item["skipped"] and item["expected_same"] is True]
    same_recognized = sum(1 for item in same_pairs if item["predicted_same"])
    fit_ok = not fold_errors and full_error is None
    error = None
    if not fit_ok:
        error = full_error or next(iter(fold_errors.values()))

    return {
        "parameter": round(float(parameter), 2),
        "fit_ok": fit_ok,
        "error": error,
        "folds": fold_info,
        "batch_count": len(active_batches),
        "pair_results": pair_results,
        "card_total": len(card_results),
        "card_violation_count": len(card_violations),
        "card_violations": card_violations,
        "scored": len(scored),
        "recognized": int(recognized),
        "same_pair_total": len(same_pairs),
        "same_recognized": int(same_recognized),
        "eligible": fit_ok and len(card_violations) == 0,
    }


def run_selection(
    rows: list[dict[str, Any]],
    pairs: Iterable[Any],
    parameters: Iterable[float] | None = None,
    sealed_batches: Iterable[str] | None = None,
    batch_ids: Iterable[str] | None = None,
) -> dict[str, Any]:
    """完整选参：逐批留验评估网格 → 卡页否决 → 配对认出数最大化 → 平分取小分位。

    返回可 JSON 序列化的报告字典；``chosen_parameter`` 为 ``None`` 表示选参失败
    （没有安全且可拟合的候选，或缺少可评分实测配对）。
    """
    row_by_id = validate_rows(rows)
    normalized_pairs = normalize_pairs(pairs)
    for pair in normalized_pairs:
        if pair["sample_a"] not in row_by_id or pair["sample_b"] not in row_by_id:
            missing = pair["sample_a"] if pair["sample_a"] not in row_by_id else pair["sample_b"]
            raise SelectionError(f"配对 {pair['pair_id']} 引用了不存在的样本：{missing}。")

    grid = [round(float(value), 2) for value in (parameters if parameters is not None else default_parameters())]
    if not grid:
        raise SelectionError("候选参数网格不能为空。")
    active_batches, sealed = plan_batches(rows, sealed_batches, batch_ids)

    candidates = [
        evaluate_candidate(rows, normalized_pairs, parameter, sealed_batches=sealed, batch_ids=active_batches)
        for parameter in grid
    ]

    scorable = [
        item for candidate in candidates for item in candidate["pair_results"]
        if not item["skipped"] and item["correct"] is not None
    ]
    report: dict[str, Any] = {
        "rule": "leave_one_batch_out; card_page_veto; maximize_recognized_pairs; tie_smallest_quantile",
        "parameters": grid,
        "batch_snapshot": active_batches,
        "sealed_batches": sorted(sealed),
        "pair_count": len(normalized_pairs),
        "scorable_pair_count": len(scorable),
        "candidates": candidates,
        "chosen_parameter": None,
        "chosen": None,
        "reason": None,
    }

    if not normalized_pairs:
        report["reason"] = "没有实测配对，无法按配对选参。"
        return report
    if not scorable:
        report["reason"] = "实测配对均属于封存批或快照外纸批，没有可评分的配对。"
        return report

    best: dict[str, Any] | None = None
    for candidate in candidates:
        if not candidate["fit_ok"]:
            continue
        if candidate["card_violation_count"] > 0:
            continue
        if best is None:
            best = candidate
            continue
        score = (candidate["recognized"], candidate["same_recognized"])
        best_score = (best["recognized"], best["same_recognized"])
        # 认出配对数最多；平分时取更小的偏好分位（合并更克制、族数更少的一侧），
        # 且与候选网格传入顺序无关，保证确定性。
        if score > best_score or (score == best_score and candidate["parameter"] < best["parameter"]):
            best = candidate

    if best is None:
        failed_fit = [c for c in candidates if not c["fit_ok"]]
        if len(failed_fit) == len(candidates):
            report["reason"] = "所有候选参数在逐批留验折上都未完成消息传递，请检查轮廓数据。"
        else:
            report["reason"] = "全部候选参数都把卡页对判成同族，按安全规则全部淘汰，选参失败。"
        return report

    report["chosen_parameter"] = best["parameter"]
    report["chosen"] = best
    return report


def choose_parameter(
    rows: list[dict[str, Any]],
    pairs: Iterable[Any],
    parameters: Iterable[float] | None = None,
    sealed_batches: Iterable[str] | None = None,
    batch_ids: Iterable[str] | None = None,
) -> float | None:
    """只返回中选偏好分位（选参失败返回 None）。"""
    return run_selection(rows, pairs, parameters, sealed_batches, batch_ids)["chosen_parameter"]


def revalidate(
    rows: list[dict[str, Any]],
    pairs: Iterable[Any],
    parameter: float,
    sealed_batches: Iterable[str] | None = None,
    batch_ids: Iterable[str] | None = None,
) -> dict[str, Any]:
    """换版前复验：与选参同口径的逐批留验，专门把关卡页对误并。"""
    candidate = evaluate_candidate(rows, pairs, parameter, sealed_batches=sealed_batches, batch_ids=batch_ids)
    ok = bool(candidate["fit_ok"] and candidate["card_violation_count"] == 0)
    if not candidate["fit_ok"]:
        reason = f"复验参数 {parameter} 的留验拟合未完成：{candidate['error']}"
    elif candidate["card_violation_count"]:
        reason = f"复验发现 {candidate['card_violation_count']} 个卡页对被错归同族，不予换版。"
    else:
        reason = None
    return {
        "ok": ok,
        "parameter": round(float(parameter), 2),
        "fit_ok": candidate["fit_ok"],
        "error": candidate["error"],
        "reason": reason,
        "card_total": candidate["card_total"],
        "card_violation_count": candidate["card_violation_count"],
        "card_violations": candidate["card_violations"],
        "recognized": candidate["recognized"],
        "scored": candidate["scored"],
        "candidate": candidate,
    }


def fit_version_representatives(
    rows: list[dict[str, Any]],
    parameter: float,
    sealed_batches: Iterable[str] | None = None,
    batch_ids: Iterable[str] | None = None,
) -> dict[str, Any]:
    """用起算快照内全部已齐且未封存纸批拟合该版代表（真实试条）。"""
    validate_rows(rows)
    active_batches, sealed = plan_batches(rows, sealed_batches, batch_ids)
    train_rows = [row for row in rows if _row_allowed(row, None, active_batches, sealed)]
    model = fit_family_model(train_rows, parameter)
    representatives = [
        {
            "sample_id": str(model["rows"][position]["sample_id"]),
            "batch_id": row_batch(model["rows"][position]),
        }
        for position in model["exemplar_positions"]
    ]
    return {
        "parameter": round(float(parameter), 2),
        "iterations": model["iterations"],
        "row_count": len(train_rows),
        "family_count": len(representatives),
        "representatives": representatives,
    }


def anchor_family_indices(features: np.ndarray, exemplar_positions: list[int]) -> list[int]:
    """把每条记录按标准化平方距离锚到指定代表，返回与 ``features`` 同坐标的代表行下标。

    供“按模型版本代表算分族”的排程路径复用：版本代表固定后，排队的班次结果不再随
    当次重新聚类漂移。
    """
    if not exemplar_positions:
        raise SelectionError("模型版本没有可用代表。")
    exemplar_positions = [int(position) for position in exemplar_positions]
    exemplar_features = features[np.asarray(exemplar_positions, dtype=int)]
    differences = features[:, None, :] - exemplar_features[None, :, :]
    distances = (differences ** 2).sum(axis=2)
    assigned = np.argmin(distances, axis=1)
    return [exemplar_positions[int(index)] for index in assigned]


# 面向不同调用习惯的语义别名（同一实现，避免口径分叉）。
select_parameters = run_selection
select_parameter = choose_parameter
select_family_parameter = choose_parameter
select_best_parameter = choose_parameter
evaluate_parameters = run_selection
batch_leave_out_selection = run_selection
leave_one_batch_out_evaluate = evaluate_candidate
