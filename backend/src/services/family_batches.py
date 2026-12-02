"""纸批台账、封存状态与实测配对登记。"""

from __future__ import annotations

import hashlib

from fastapi import HTTPException
from sqlalchemy import select

from src.business.selection import normalize_pair, row_batch
from src.config.settings import Session
from src.models.dataset import Dataset
from src.models.family import MeasuredPair, PaperBatch
from src.services.audit import record

SEALED = "sealed"
ACTIVE = "active"


def require_dataset(db, dataset_id: str) -> Dataset:
    dataset = db.get(Dataset, dataset_id)
    if dataset is None:
        raise HTTPException(404, "数据版本不存在。")
    return dataset


def derive_batches(rows: list[dict]) -> dict[str, dict]:
    """从数据集行的 batch_id 扩展列汇总纸批及其试条数。"""
    batches: dict[str, dict] = {}
    for row in rows:
        batch_id = row_batch(row)
        if batch_id is None:
            continue
        item = batches.setdefault(batch_id, {"batch_id": batch_id, "sample_count": 0, "strip_count": 0})
        item["sample_count"] += 1
        if row.get("split") == "历史试条" or not row.get("split"):
            item["strip_count"] += 1
    return batches


def batch_view(batch: PaperBatch | None, derived: dict | None = None) -> dict:
    derived = derived or {}
    return {
        "batch_id": derived.get("batch_id") or (batch.batch_id if batch else None),
        "sample_count": derived.get("sample_count", 0),
        "strip_count": derived.get("strip_count", 0),
        "status": batch.status if batch else ACTIVE,
        "sealed": bool(batch and batch.status == SEALED),
        "note": batch.note if batch else None,
        "author": batch.author if batch else None,
        "updated_at": batch.updated_at.isoformat() if batch and batch.updated_at else None,
    }


def list_batches(dataset_id: str) -> list[dict]:
    with Session() as db:
        dataset = require_dataset(db, dataset_id)
        derived = derive_batches(dataset.rows)
        registry = {item.batch_id: item for item in db.scalars(select(PaperBatch))}
        views = [batch_view(registry.get(batch_id), info) for batch_id, info in sorted(derived.items())]
        known = set(derived)
        for batch_id, batch in sorted(registry.items()):
            if batch_id not in known:
                views.append(batch_view(batch))
        return views


def set_sealed(batch_id: str, sealed: bool, actor: str, note: str | None = None) -> dict:
    with Session.begin() as db:
        batch = db.get(PaperBatch, batch_id)
        if batch is None:
            batch = PaperBatch(batch_id=batch_id, author=actor, note=note)
            db.add(batch)
        batch.status = SEALED if sealed else ACTIVE
        if note is not None:
            batch.note = note
        batch.author = actor
        record(db, actor, "batch_sealed" if sealed else "batch_unsealed", batch_id)
        db.flush()
        return batch_view(batch)


def pair_key_of(pair: dict) -> str:
    if pair.get("pair_id"):
        return str(pair["pair_id"])
    payload = f"{pair.get('sample_a')}\u0000{pair.get('sample_b')}\u0000{pair.get('kind', 'measured')}"
    return "P" + hashlib.sha1(payload.encode("utf-8")).hexdigest()[:16]


def pair_view(pair: MeasuredPair) -> dict:
    return {
        "id": pair.id,
        "pair_key": pair.pair_key,
        "pair_id": pair.pair_key,
        "dataset_id": pair.dataset_id,
        "sample_a": pair.sample_a,
        "sample_b": pair.sample_b,
        "kind": pair.kind,
        "expected_same": pair.expected_same,
        "note": pair.note,
        "author": pair.author,
        "created_at": pair.created_at.isoformat() if pair.created_at else None,
        "updated_at": pair.updated_at.isoformat() if pair.updated_at else None,
    }


def register_pairs(db, dataset_id: str | None, raw_pairs: list[dict], actor: str) -> list[dict]:
    """登记实测配对；同自然键重复提交按最新实测更新（新实测照收）。"""
    normalized = [normalize_pair(item, index) for index, item in enumerate(raw_pairs)]
    views = []
    for pair in normalized:
        key = pair_key_of(pair)
        existing = db.scalar(select(MeasuredPair).where(MeasuredPair.pair_key == key))
        if existing is None:
            existing = MeasuredPair(
                pair_key=key, dataset_id=dataset_id, sample_a=pair["sample_a"], sample_b=pair["sample_b"],
                kind=pair["kind"], expected_same=pair["expected_same"], note=pair.get("note"), author=actor,
            )
            db.add(existing)
            db.flush()
        else:
            existing.dataset_id = dataset_id if dataset_id is not None else existing.dataset_id
            existing.sample_a = pair["sample_a"]
            existing.sample_b = pair["sample_b"]
            existing.kind = pair["kind"]
            existing.expected_same = pair["expected_same"]
            existing.note = pair.get("note")
            existing.author = actor
            db.flush()
        views.append(pair_view(existing))
    if normalized:
        record(db, actor, "family_pairs_imported", f"{dataset_id or 'global'}:{len(normalized)}")
    return views


def list_pairs(dataset_id: str | None = None) -> list[dict]:
    with Session() as db:
        query = select(MeasuredPair).order_by(MeasuredPair.created_at.desc(), MeasuredPair.id.desc())
        if dataset_id:
            query = query.where(MeasuredPair.dataset_id == dataset_id)
        return [pair_view(item) for item in db.scalars(query)]


def pair_dicts_for_dataset(db, dataset_id: str) -> list[dict]:
    """选参使用的数据域配对快照（含卡页对），按登记顺序稳定返回。"""
    items = db.scalars(
        select(MeasuredPair)
        .where(MeasuredPair.dataset_id == dataset_id)
        .order_by(MeasuredPair.created_at.asc(), MeasuredPair.id.asc())
    ).all()
    return [
        {
            "pair_id": item.pair_key,
            "sample_a": item.sample_a,
            "sample_b": item.sample_b,
            "kind": item.kind,
            "expected_same": item.expected_same,
            "note": item.note,
        }
        for item in items
    ]
