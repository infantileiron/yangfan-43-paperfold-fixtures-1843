"""模型版本与换版判定的纯业务口径。

持久化与 HTTP 编排在 ``src.services.model_versions``；这里只放不依赖数据库的
判定与命名规则，方便业务级测试直接覆盖“复验不过保留旧版”。
"""

from __future__ import annotations

from datetime import datetime

from .selection import revalidate  # noqa: F401  (re-exported for callers that import from versioning)


def promotion_decision(validation: dict) -> dict:
    """根据复验结果给出换版决定。

    唯一硬门槛：复验必须完成且卡页对零误并。任何拟合失败或卡页错并都不得换版，
    旧版继续生效。
    """
    ok = bool(validation.get("ok")) and int(validation.get("card_violation_count", 1) or 0) == 0
    if ok:
        return {"promote": True, "reason": None}
    if validation.get("reason"):
        reason = validation["reason"]
    elif validation.get("card_violation_count"):
        reason = "复验未通过：卡页对被错归同族，保留旧版。"
    else:
        reason = "复验未完成：新参数在留验折上拟合失败，保留旧版。"
    return {"promote": False, "reason": reason}


def next_version_label(now: datetime | None = None, suffix: str | None = None) -> str:
    """生成可读且唯一的版本号，如 ``MV-20261202-083015-ab12cd34``。"""
    moment = now or datetime.utcnow()
    tail = (suffix or "").replace("-", "")[:8]
    if not tail:
        import uuid

        tail = uuid.uuid4().hex[:8]
    return f"MV-{moment:%Y%m%d-%H%M%S}-{tail}"


def pin_snapshot(version: dict | None, fallback_parameter: float) -> dict:
    """排队时定下版本快照：运行单据此记录参数与代表，换版不影响已排队的单。"""
    if version is None:
        return {"model_version_id": None, "parameter": float(fallback_parameter), "representatives": None}
    return {
        "model_version_id": version.get("id"),
        "parameter": float(version["parameter"]),
        "representatives": version.get("representatives") or None,
    }
