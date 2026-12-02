"""批次留验选参单：快照冻结、同步执行、计分台账与失败重试。"""

from __future__ import annotations

import logging

from fastapi import HTTPException
from sqlalchemy import select

from src.business.selection import SelectionError, default_parameters, row_batch, run_selection
from src.business.profile import PROFILE
from src.config.settings import Session
from src.constants.workflow import Stage
from src.models.dataset import Dataset
from src.models.family import ModelVersion, PaperBatch, SelectionJob, SelectionScore
from src.models.base import utcnow
from src.services import model_versions
from src.services.audit import record
from src.services.datasets import require as require_dataset
from src.services.family_batches import pair_dicts_for_dataset, register_pairs

log = logging.getLogger(__name__)


def job_view(job: SelectionJob, include_report: bool = True) -> dict:
    return {
        "id": job.id,
        "dataset_id": job.dataset_id,
        "label": job.label,
        "actor": job.actor,
        "status": job.status,
        "attempt": job.attempt,
        "retry_of": job.retry_of,
        "parameters": job.parameters or [],
        "batch_snapshot": job.batch_snapshot or [],
        "sealed_snapshot": job.sealed_snapshot or [],
        "pairs_snapshot": job.pairs_snapshot or [],
        "pair_count": len(job.pairs_snapshot or []),
        "chosen_parameter": job.chosen_parameter,
        "candidate_version_id": job.candidate_version_id,
        "error": job.error,
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
        "report": job.report if include_report else None,
    }


def list_jobs() -> list[dict]:
    with Session() as db:
        jobs = db.scalars(select(SelectionJob).order_by(SelectionJob.created_at.desc(), SelectionJob.id.desc())).all()
        return [job_view(job, include_report=False) for job in jobs]


def require_job(db, job_id: str) -> SelectionJob:
    job = db.get(SelectionJob, job_id)
    if job is None:
        raise HTTPException(404, "选参单不存在。")
    return job


def _validate_grid(parameters: list[float] | None) -> list[float]:
    control = PROFILE["parameter"]
    grid = [float(value) for value in parameters] if parameters else default_parameters()
    if not grid:
        raise HTTPException(422, "候选参数网格不能为空。")
    for value in grid:
        if not control["min"] <= value <= control["max"]:
            raise HTTPException(422, f"候选偏好分位 {value} 超出允许范围 "
                                      f"[{control['min']}, {control['max']}]。")
    if len(set(round(value, 2) for value in grid)) != len(grid):
        raise HTTPException(422, "候选参数存在重复值。")
    return [round(value, 2) for value in grid]


def _freeze_snapshots(db, dataset: Dataset, pair_inputs: list[dict], actor: str):
    """起算时冻结已齐纸批、当时封存批与实测配对；新实测先照收登记。"""
    if pair_inputs:
        register_pairs(db, dataset.id, pair_inputs, actor)
    pairs = pair_dicts_for_dataset(db, dataset.id)
    batches = list(dict.fromkeys(
        batch_id for row in dataset.rows if (batch_id := row_batch(row)) is not None
    ))
    sealed_now = {
        item.batch_id for item in db.scalars(select(PaperBatch).where(PaperBatch.status == "sealed")).all()
    }
    sealed = [batch_id for batch_id in batches if batch_id in sealed_now]
    return batches, sealed, pairs


def _upsert_scores(db, job: SelectionJob, report: dict) -> int:
    """按 (选参单, 参数, 配对) 唯一键写入/覆盖判定分；重试不追加，不重复计分。"""
    written = 0
    for candidate in report.get("candidates", []):
        parameter = float(candidate["parameter"])
        for verdict in candidate.get("pair_results", []):
            key = str(verdict["pair_id"])
            score = db.scalar(
                select(SelectionScore).where(
                    SelectionScore.job_id == job.id,
                    SelectionScore.parameter == parameter,
                    SelectionScore.pair_key == key,
                )
            )
            values = dict(
                fold_batch=verdict.get("fold_batch"),
                predicted_same=verdict.get("predicted_same"),
                expected_same=verdict.get("expected_same"),
                correct=verdict.get("correct"),
                violation=bool(verdict.get("violation")),
                skipped=bool(verdict.get("skipped")),
            )
            if score is None:
                db.add(SelectionScore(job_id=job.id, parameter=parameter, pair_key=key, **values))
            else:
                for column, value in values.items():
                    setattr(score, column, value)
            written += 1
    return written


def ledger_counts(db, job_id: str) -> dict:
    rows = db.scalars(select(SelectionScore).where(SelectionScore.job_id == job_id)).all()
    return {
        "score_rows": len(rows),
        "distinct_pairs": len({row.pair_key for row in rows}),
        "parameters_scored": len({row.parameter for row in rows}),
        "card_violation_rows": sum(1 for row in rows if row.violation),
    }


def run_job(db, job: SelectionJob, actor: str) -> SelectionJob:
    """执行（或重试执行）一张选参单；输入始终取单上冻结的快照。"""
    dataset = db.get(Dataset, job.dataset_id)
    if dataset is None:
        job.status = Stage.FAILED.value
        job.error = "选参单关联的数据版本已不存在。"
        job.finished_at = utcnow()
        record(db, actor, "selection_failed", job.id)
        return job
    job.status = Stage.RUNNING.value
    job.started_at = utcnow()
    job.error = None
    try:
        report = run_selection(
            dataset.rows,
            job.pairs_snapshot or [],
            parameters=job.parameters or default_parameters(),
            sealed_batches=job.sealed_snapshot or [],
            batch_ids=job.batch_snapshot or [],
        )
        _upsert_scores(db, job, report)
        job.report = report
        job.chosen_parameter = report.get("chosen_parameter")
        if job.chosen_parameter is None:
            job.status = Stage.FAILED.value
            job.error = report.get("reason") or "没有满足安全规则的候选参数。"
            record(db, actor, "selection_failed", job.id)
        else:
            job.status = Stage.SUCCEEDED.value
            job.error = None
            record(db, actor, "selection_succeeded", job.id)
            try:
                model_versions.create_candidate(db, job, actor)
            except Exception:
                log.exception("Candidate version creation failed for selection job %s", job.id)
    except SelectionError as exc:
        job.report = None
        job.chosen_parameter = None
        job.status = Stage.FAILED.value
        job.error = str(exc)
        record(db, actor, "selection_failed", job.id)
    except Exception:
        log.exception("Selection job %s failed", job.id)
        job.report = None
        job.chosen_parameter = None
        job.status = Stage.FAILED.value
        job.error = "选参计算失败，请检查配对与轮廓数据后重试。"
        record(db, actor, "selection_failed", job.id)
    finally:
        job.finished_at = utcnow()
        db.flush()
    return job


def create_and_run(db, body, actor: str) -> SelectionJob:
    dataset = require_dataset(db, body.dataset_id)
    grid = _validate_grid(body.parameters)
    pair_inputs = [pair.model_dump() for pair in (body.pairs or [])]
    batches, sealed, pairs = _freeze_snapshots(db, dataset, pair_inputs, actor)
    if not batches:
        # 不直接拒绝：允许只有配对、批次口径缺失时由核心给出失败诊断；但先落单便于审计与重试。
        pass
    job = SelectionJob(
        dataset_id=dataset.id,
        label=body.label,
        actor=actor,
        status=Stage.QUEUED.value,
        parameters=grid,
        batch_snapshot=batches,
        sealed_snapshot=sealed,
        pairs_snapshot=pairs,
        attempt=1,
    )
    db.add(job)
    db.flush()
    record(db, actor, "selection_queued", job.id)
    return run_job(db, job, actor)


def retry(db, job_id: str, actor: str) -> SelectionJob:
    job = require_job(db, job_id)
    if job.status == Stage.RUNNING.value:
        raise HTTPException(409, "选参单正在计算中，不能重复重试。")
    if job.status == Stage.SUCCEEDED.value:
        raise HTTPException(409, "选参已成功并已生成候选版本；如需重新选参请提交新的选参单。")
    job.attempt += 1
    record(db, actor, "selection_retried", job.id)
    # 刻意不重新读取当前纸批/配对：沿用起算时已齐纸批快照，计分台账按唯一键覆盖。
    return run_job(db, job, actor)


def get_detail(job_id: str) -> dict:
    with Session() as db:
        job = require_job(db, job_id)
        view = job_view(job)
        view["ledger"] = ledger_counts(db, job.id)
        if job.candidate_version_id:
            version = db.get(ModelVersion, job.candidate_version_id)
            view["candidate_version"] = model_versions.version_view(version) if version else None
        return view
