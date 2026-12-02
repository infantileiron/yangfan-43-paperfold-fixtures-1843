import logging

from fastapi import HTTPException
from redis.exceptions import RedisError
from sqlalchemy import select

from src.business.profile import PROFILE
from src.config.settings import Session, redis
from src.models.run import Run
from src.schemas.resources import run_view
from src.services import datasets, model_versions
from src.services.audit import record

WAKE_KEY = "workbench:wake"
logger = logging.getLogger(__name__)


def require(db, run_id):
    run = db.get(Run, run_id)
    if run is None:
        raise HTTPException(404, "计算单不存在。")
    return run


def list_runs():
    with Session() as db:
        return [run_view(run) for run in db.scalars(select(Run).order_by(Run.created_at.desc(), Run.id.desc()))]


def _resolve_pin(db, body):
    """排队瞬间定下模型版本与参数。

    - 显式 ``model_version_id``：锁定该版本（即使之后被换版退役，本单仍按其代表算）；
    - 显式 ``parameter``：保留旧的手工分位口径，不绑版本；
    - 两者都缺：锁定当前生效版本（无版本表时回退 profile 默认 0.52 基线）。
    """
    control = PROFILE["parameter"]
    if body.model_version_id:
        version = model_versions.require_version(db, body.model_version_id)
        parameter = float(version.parameter)
        if not control["min"] <= parameter <= control["max"]:
            raise HTTPException(422, f"锁定版本 {version.version} 的「{control['label']}」超出允许范围。")
        return parameter, version.id
    if body.parameter is not None:
        parameter = float(body.parameter)
        if not control["min"] <= parameter <= control["max"]:
            raise HTTPException(422, f"「{control['label']}」超出允许范围。")
        return parameter, None
    version = model_versions.ensure_baseline(db)
    parameter = float(version.parameter)
    if not control["min"] <= parameter <= control["max"]:
        raise HTTPException(422, f"当前生效版本 {version.version} 的「{control['label']}」超出允许范围。")
    return parameter, version.id


def submit(body, actor):
    with Session.begin() as db:
        datasets.require(db, body.dataset_id)
        parameter, model_version_id = _resolve_pin(db, body)
        run = Run(dataset_id=body.dataset_id, label=body.label, parameter=parameter,
                  model_version_id=model_version_id, actor=actor)
        db.add(run)
        db.flush()
        record(db, actor, "run_queued", run.id)
        response = run_view(run)
    try:
        with redis.pipeline() as commands:
            commands.lpush(WAKE_KEY, run.id)
            commands.ltrim(WAKE_KEY, 0, 99)
            commands.execute()
    except RedisError:
        logger.warning("Redis wake signal failed for %s. Worker will poll the database.", run.id)
    return response
