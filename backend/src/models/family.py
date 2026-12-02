from datetime import datetime

from sqlalchemy import Boolean, ForeignKey, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from src.models.base import Base, new_id, utcnow


class PaperBatch(Base):
    """纸批登记与封存状态。封存批不参与拟合和选参。"""

    __tablename__ = "paper_batches"

    batch_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)  # active / sealed
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    author: Mapped[str] = mapped_column(String(160))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


class MeasuredPair(Base):
    """实测配对（含卡页对安全负配对）。同自然键重复登记按最新实测照收更新。"""

    __tablename__ = "measured_pairs"
    __table_args__ = (UniqueConstraint("pair_key", name="one_pair_key"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    pair_key: Mapped[str] = mapped_column(String(160), index=True)
    dataset_id: Mapped[str | None] = mapped_column(ForeignKey("datasets.id"), index=True, nullable=True)
    sample_a: Mapped[str] = mapped_column(String(120))
    sample_b: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(20), default="measured", index=True)  # card_page / measured
    expected_same: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    author: Mapped[str] = mapped_column(String(160))
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


class SelectionJob(Base):
    """一次批次留验选参计算；重试沿用起算时冻结的纸批与配对快照。"""

    __tablename__ = "selection_jobs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    dataset_id: Mapped[str] = mapped_column(ForeignKey("datasets.id"), index=True)
    label: Mapped[str] = mapped_column(String(100))
    actor: Mapped[str] = mapped_column(String(160))
    status: Mapped[str] = mapped_column(String(20), default="queued", index=True)  # queued/running/succeeded/failed
    parameters: Mapped[list] = mapped_column(JSON)
    batch_snapshot: Mapped[list] = mapped_column(JSON)
    sealed_snapshot: Mapped[list] = mapped_column(JSON)
    pairs_snapshot: Mapped[list] = mapped_column(JSON)
    attempt: Mapped[int] = mapped_column(Integer, default=1)
    retry_of: Mapped[str | None] = mapped_column(ForeignKey("selection_jobs.id"), nullable=True, index=True)
    chosen_parameter: Mapped[float | None] = mapped_column(nullable=True)
    candidate_version_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    report: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)


class SelectionScore(Base):
    """选参计分台账：(选参单, 参数, 配对) 唯一，重试只覆盖不追加，不重复计分。"""

    __tablename__ = "selection_scores"
    __table_args__ = (
        UniqueConstraint("job_id", "parameter", "pair_key", name="one_score_per_job_parameter_pair"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    job_id: Mapped[str] = mapped_column(ForeignKey("selection_jobs.id"), index=True)
    parameter: Mapped[float] = mapped_column(index=True)
    pair_key: Mapped[str] = mapped_column(String(160), index=True)
    fold_batch: Mapped[str | None] = mapped_column(String(64), nullable=True)
    predicted_same: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    expected_same: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    correct: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    violation: Mapped[bool] = mapped_column(Boolean, default=False)
    skipped: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


class ModelVersion(Base):
    """分族模型版本：候选版经复验通过后换为 active；换版失败保留旧 active。"""

    __tablename__ = "model_versions"
    __table_args__ = (UniqueConstraint("version", name="one_model_version_label"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    version: Mapped[str] = mapped_column(String(64), index=True)
    parameter: Mapped[float]
    status: Mapped[str] = mapped_column(String(20), default="candidate", index=True)  # candidate/active/retired/rejected
    source_job_id: Mapped[str | None] = mapped_column(ForeignKey("selection_jobs.id"), nullable=True, index=True)
    representatives: Mapped[list | None] = mapped_column(JSON, nullable=True)
    validation: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_by: Mapped[str] = mapped_column(String(160))
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    activated_at: Mapped[datetime | None]
    retired_at: Mapped[datetime | None]
