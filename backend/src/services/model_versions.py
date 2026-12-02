"""模型版本登记、复验换版与运行单排队锁定。"""

from __future__ import annotations

import logging

from fastapi import HTTPException
from sqlalchemy import select, update

from src.business.selection import fit_version_representatives, revalidate
from src.business.versioning import next_version_label, promotion_decision
from src.config.settings import Session
from src.models.dataset import Dataset
from src.models.family import ModelVersion, SelectionJob
from src.models.base import utcnow
from src.services.audit import record

log = logging.getLogger(__name__)

BASELINE_VERSION = "baseline-0.52"
BASELINE_PARAMETER = 0.52

CANDIDATE = "candidate"
ACTIVE = "active"
RETIRED = "retired"
REJECTED = "rejected"


def version_view(version: ModelVersion) -> dict:
    representatives = version.representatives or []
    return {
        "id": version.id,
        "version": version.version,
        "parameter": version.parameter,
        "status": version.status,
        "source_job_id": version.source_job_id,
        "representatives": representatives,
        "representative_count": len(representatives),
        "validation": version.validation,
        "note": version.note,
        "created_by": version.created_by,
        "created_at": version.created_at.isoformat() if version.created_at else None,
        "activated_at": version.activated_at.isoformat() if version.activated_at else None,
        "retired_at": version.retired_at.isoformat() if version.retired_at else None,
    }


def ensure_baseline(db) -> ModelVersion:
    """没有任何生效版本时，补一条与旧手工默认参数一致的基线版。"""
    active = db.scalar(select(ModelVersion).where(ModelVersion.status == ACTIVE))
    if active is not None:
        return active
    baseline = ModelVersion(
        version=BASELINE_VERSION,
        parameter=BASELINE_PARAMETER,
        status=ACTIVE,
        representatives=None,
        validation={"mode": "baseline", "note": "内置基线偏好分位 0.52，尚未经过批次留验选参。"},
        note="系统基线版本",
        created_by="system",
        activated_at=utcnow(),
    )
    db.add(baseline)
    db.flush()
    return baseline


def active_version(db) -> ModelVersion:
    return ensure_baseline(db)


def require_version(db, version_id: str) -> ModelVersion:
    version = db.get(ModelVersion, version_id)
    if version is None:
        raise HTTPException(404, "模型版本不存在。")
    return version


def list_versions() -> list[dict]:
    with Session() as db:
        items = db.scalars(select(ModelVersion).order_by(ModelVersion.created_at.desc(), ModelVersion.id.desc())).all()
        return [version_view(item) for item in items]


def active_view() -> dict:
    with Session() as db:
        return version_view(ensure_baseline(db))


def get_pinned_version(version_id: str | None) -> dict | None:
    """执行器按排队时锁定的版本取参数与代表；版本缺失时返回 None 走旧的实时聚类。"""
    if not version_id:
        return None
    with Session() as db:
        version = db.get(ModelVersion, version_id)
        if version is None:
            log.warning("Run pinned model version %s is missing; falling back to live clustering.", version_id)
            return None
        raw_representatives = version.representatives or None
        if raw_representatives and isinstance(raw_representatives[0], dict):
            representatives = [item["sample_id"] for item in raw_representatives if item.get("sample_id")]
        else:
            representatives = raw_representatives
        return {
            "id": version.id,
            "version": version.version,
            "parameter": float(version.parameter),
            "representatives": representatives,
            "status": version.status,
        }


def create_candidate(db, job: SelectionJob, actor: str) -> ModelVersion:
    """选参成功后，用冻结纸批快照拟合该版代表并登记为候选版（不直接生效）。"""
    dataset = db.get(Dataset, job.dataset_id)
    if dataset is None:
        raise HTTPException(404, "选参单关联的数据版本不存在。")
    fit = fit_version_representatives(
        dataset.rows,
        job.chosen_parameter,
        sealed_batches=job.sealed_snapshot or [],
        batch_ids=job.batch_snapshot or [],
    )
    chosen_report = job.report or {}
    chosen = chosen_report.get("chosen") or {}
    version = ModelVersion(
        version=next_version_label(),
        parameter=float(job.chosen_parameter),
        status=CANDIDATE,
        source_job_id=job.id,
        representatives=fit["representatives"],
        validation={
            "mode": "selection",
            "rule": chosen_report.get("rule"),
            "recognized": chosen.get("recognized"),
            "scored": chosen.get("scored"),
            "card_violation_count": chosen.get("card_violation_count", 0),
            "fold_count": chosen.get("batch_count"),
            "representative_fit": {key: fit[key] for key in ("iterations", "row_count", "family_count")},
        },
        note=f"选参单 {job.id} 按批次留验与实测配对选出",
        created_by=actor,
    )
    db.add(version)
    db.flush()
    job.candidate_version_id = version.id
    record(db, actor, "model_version_candidate", version.id)
    return version


def _gate_for_version(db, version: ModelVersion) -> dict:
    """换版前复验：优先沿用选参单冻结的行域与配对快照，保证复验口径可复现。"""
    job = db.get(SelectionJob, version.source_job_id) if version.source_job_id else None
    if job is not None:
        dataset = db.get(Dataset, job.dataset_id)
        rows = dataset.rows if dataset is not None else []
        pairs = job.pairs_snapshot or []
        batch_ids = job.batch_snapshot or []
        sealed = job.sealed_snapshot or []
    else:
        rows, pairs, batch_ids, sealed = [], [], None, []
    try:
        return revalidate(rows, pairs, version.parameter, sealed_batches=sealed, batch_ids=batch_ids)
    except Exception as exc:  # 复验本身失败视为不通过，绝不换版
        log.exception("Version %s revalidation failed", version.id)
        return {"ok": False, "fit_ok": False, "error": str(exc), "reason": f"复验异常：{exc}",
                "card_violation_count": None, "card_violations": []}


def promote(db, version_id: str, actor: str, note: str | None = None) -> dict:
    version = require_version(db, version_id)
    if version.status == ACTIVE:
        raise HTTPException(409, "该模型版本已是当前生效版本。")
    if version.status in (RETIRED, REJECTED):
        raise HTTPException(409, f"版本 {version.version} 当前状态为 {version.status}，不能再次换版；请从新的选参单生成候选版。")

    validation = _gate_for_version(db, version)
    decision = promotion_decision(validation)
    version.validation = validation

    if not decision["promote"]:
        version.status = REJECTED
        if note:
            version.note = note
        db.flush()
        record(db, actor, "model_version_promote_failed", version.id)
        active = ensure_baseline(db)
        return {
            "promoted": False,
            "reason": decision["reason"],
            "version": version_view(version),
            "validation": {key: validation.get(key) for key in ("ok", "reason", "card_total", "card_violation_count", "recognized", "scored", "error")},
            "active": version_view(active),
        }

    # 复验通过才换版：旧生效版退役，候选版成为唯一 active。
    db.execute(update(ModelVersion).where(ModelVersion.status == ACTIVE).values(status=RETIRED, retired_at=utcnow()))
    version.status = ACTIVE
    version.activated_at = utcnow()
    if note:
        version.note = note
    db.flush()
    record(db, actor, "model_version_promoted", version.id)
    return {
        "promoted": True,
        "reason": None,
        "version": version_view(version),
        "validation": {key: validation.get(key) for key in ("ok", "reason", "card_total", "card_violation_count", "recognized", "scored", "error")},
        "active": version_view(version),
    }
