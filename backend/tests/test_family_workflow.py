"""End-to-end tests for batch selection, pair intake, sealing, version promotion
and queue-time version pinning, using SQLite + FastAPI TestClient.

Run with: python -m pytest tests/test_family_workflow.py -q  (from backend/).
"""
import csv
import io
import uuid

import pytest
from fastapi.testclient import TestClient

from src.main import app
from src.config.settings import Session, engine
from migrations.bootstrap import migrate
from src.models.account import Account
from src.models.family import ModelVersion
from src.services import selection_jobs
from src.services.datasets import save_in
from src.services.executor import claim, execute
from src.utils.passwords import hash_password
from src.schemas.family import PairInput, SelectionRequest

FEATURE_KEYS = ("thickness", "channel", "depth", "rebound", "offset")
CANONICAL_COLUMNS = [
    "sample_id", "split", "thickness", "channel", "depth", "rebound", "offset",
    "presses", "priority", "setup", "due",
]


def row(sample_id, split, batch, center, **extra):
    data = {"sample_id": sample_id, "split": split,
            **dict(zip(FEATURE_KEYS, center)), **extra}
    if batch is not None:
        data["batch_id"] = batch
    return data


def safe_rows():
    centers = {
        "B1": (0.50, 0.90, 0.22, 11.0, 0.20),
        "B2": (0.85, 1.50, 0.34, 16.0, 0.30),
        "B3": (1.80, 4.10, 0.95, 35.0, 0.90),
        "B4": (2.40, 5.70, 1.35, 48.0, 1.25),
    }
    return [row(f"{b}-S{i:02d}", "历史试条", b, center)
            for b, center in centers.items() for i in range(10)]


def safe_pairs():
    return [
        {"pair_id": "CP1", "sample_a": "B1-S00", "sample_b": "B4-S00", "kind": "card_page"},
        {"pair_id": "CP2", "sample_a": "B4-S00", "sample_b": "B1-S00", "kind": "card_page"},
        {"pair_id": "CP3", "sample_a": "B2-S00", "sample_b": "B3-S00", "kind": "card_page"},
        {"pair_id": "POS1", "sample_a": "B1-S01", "sample_b": "B1-S02", "expected_same": True},
        {"pair_id": "POS2", "sample_a": "B2-S01", "sample_b": "B2-S02", "expected_same": True},
        {"pair_id": "POS3", "sample_a": "B3-S01", "sample_b": "B3-S02", "expected_same": True},
    ]


def tricky_rows():
    centers = {
        "B1": (0.55, 0.95, 0.25, 12.0, 0.22),
        "B2": (1.05, 2.20, 0.50, 21.0, 0.40),
        "B3": (1.60, 3.50, 0.82, 34.0, 0.78),
    }
    return [row(f"{b}-S{i:02d}", "历史试条", b, center)
            for b, center in centers.items() for i in range(12)]


def tricky_pairs():
    return [
        {"pair_id": "CP1", "sample_a": "B2-S00", "sample_b": "B3-S00", "kind": "card_page"},
        {"pair_id": "CP2", "sample_a": "B1-S00", "sample_b": "B2-S00", "kind": "card_page"},
        {"pair_id": "POS1", "sample_a": "B1-S01", "sample_b": "B1-S02", "expected_same": True},
    ]


def workflow_rows():
    """带 batch_id 的试条 + 同数据集内夹具与短单，满足 prepare() 口径。"""
    rows = list(safe_rows())
    for sample_id, center, presses, setup in [
        ("WF-F1", (0.52, 0.92, 0.24, 12.5, 0.21), 10, 4),
        ("WF-F2", (0.88, 1.55, 0.36, 16.5, 0.32), 8, 5),
        ("WF-F3", (1.82, 4.15, 0.97, 35.5, 0.92), 5, 6),
    ]:
        rows.append(row(sample_id, "夹具", None, center, presses=float(presses), setup=float(setup)))
    for sample_id, center, presses, priority, due in [
        ("WF-P1", (0.55, 0.95, 0.25, 12.0, 0.22), 5, 5, 20),
        ("WF-P2", (0.90, 1.60, 0.38, 17.0, 0.33), 4, 4, 40),
    ]:
        rows.append(row(sample_id, "待排单", None, center,
                        presses=float(presses), priority=float(priority), due=float(due)))
    return rows


def rows_to_csv(data_rows, with_batch=True):
    fieldnames = CANONICAL_COLUMNS + (["batch_id"] if with_batch else [])
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=fieldnames)
    writer.writeheader()
    for item in data_rows:
        record = {key: item.get(key) for key in CANONICAL_COLUMNS}
        if with_batch:
            record["batch_id"] = item.get("batch_id") or ""
        writer.writerow(record)
    return buffer.getvalue()


@pytest.fixture(scope="module", autouse=True)
def database():
    migrate(engine)
    with Session.begin() as db:
        for email, role in (("wf-analyst@test.local", "analyst"),
                            ("wf-reviewer@test.local", "reviewer"),
                            ("wf-viewer@test.local", "viewer")):
            if db.get(Account, email) is None:
                db.add(Account(email=email, role=role, password_hash=hash_password("pw-123456")))
    yield


def login(client, email):
    response = client.post("/api/auth/login", json={"email": email, "password": "pw-123456"})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def drain_worker():
    for _ in range(20):
        job = claim()
        if job is None:
            break
        execute(job)


def import_workflow_dataset(client, headers):
    response = client.post("/api/datasets", headers=headers,
                           json={"name": f"wf-workflow-{uuid.uuid4().hex[:8]}",
                                 "csv": rows_to_csv(workflow_rows())})
    assert response.status_code == 200, response.text
    return response.json()["id"]


def test_csv_extension_column_import_roundtrip_and_unknown_column_rejected():
    with TestClient(app) as client:
        headers = login(client, "wf-analyst@test.local")
        dataset_id = import_workflow_dataset(client, headers)
        detail = client.get(f"/api/datasets/{dataset_id}", headers=headers).json()
        strips = [item for item in detail["rows"] if item["sample_id"].startswith("B1-")]
        assert strips and all(item.get("batch_id") == "B1" for item in strips)
        exported = client.get(f"/api/datasets/{dataset_id}/csv", headers=headers).text
        assert "batch_id" in exported.splitlines()[0]
        bad_csv = rows_to_csv(workflow_rows()).replace(",batch_id", ",mystery_col")
        response = client.post("/api/datasets", headers=headers,
                               json={"name": "bad-ext", "csv": bad_csv})
        assert response.status_code == 422


def test_full_selection_promotion_and_queue_pin():
    with TestClient(app) as client:
        headers = login(client, "wf-analyst@test.local")
        dataset_id = import_workflow_dataset(client, headers)

        # 新实测配对先照收登记（关联数据版本）
        response = client.post("/api/family/pairs", headers=headers,
                                json={"dataset_id": dataset_id, "pairs": safe_pairs()})
        assert response.status_code == 201, response.text
        assert response.json()["accepted"] == len(safe_pairs())

        # 选参：请求内不带配对，服务沿用已登记实测配对
        response = client.post("/api/family/selection-jobs", headers=headers,
                               json={"dataset_id": dataset_id, "label": "wf 批次留验选参"})
        assert response.status_code == 201, response.text
        job = response.json()
        assert job["status"] == "succeeded", job.get("error")
        # 该确定性语料（40 条带批试条 + 5 条夹具/短单）上的规则景观：
        # q<=0.70 各候选均有卡页误并被淘汰，0.72–0.80 全对，平分取最小 → 0.72。
        assert job["chosen_parameter"] == 0.72
        chosen = job["report"]["chosen"]
        assert chosen["card_violation_count"] == 0
        eligible = [c for c in job["report"]["candidates"]
                    if c["fit_ok"] and c["card_violation_count"] == 0]
        top_score = max((c["recognized"], c["same_recognized"]) for c in eligible)
        winners = [c["parameter"] for c in eligible
                   if (c["recognized"], c["same_recognized"]) == top_score]
        assert chosen["parameter"] == min(winners)
        assert job["batch_snapshot"] == ["B1", "B2", "B3", "B4"]
        assert job["pair_count"] == len(safe_pairs())
        candidate_id = job["candidate_version_id"]
        assert candidate_id
        candidate = client.get(f"/api/family/model-versions/{candidate_id}", headers=headers).json()
        assert candidate["status"] == "candidate"
        assert candidate["parameter"] == 0.72
        assert candidate["representative_count"] >= 1

        # 复验通过 → 换版；候选成为 active
        response = client.post(f"/api/family/model-versions/{candidate_id}/promote",
                               headers=headers, json={"note": "wf 复验通过"})
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["promoted"] is True, body
        active = client.get("/api/family/model-versions/active", headers=headers).json()
        assert active["id"] == candidate_id and active["status"] == "active"

        # 班次照常接单：排队时不带参数 → 锁定当前生效版本
        response = client.post("/api/runs", headers=headers,
                               json={"dataset_id": dataset_id, "label": "wf 班次一"})
        assert response.status_code == 202, response.text
        run_id = response.json()["id"]
        assert response.json()["model_version_id"] == candidate_id
        drain_worker()
        detail = client.get(f"/api/runs/{run_id}", headers=headers).json()
        assert detail["status"] == "succeeded", detail.get("error")
        version_meta = detail["result"]["model_version"]
        assert version_meta["anchored"] is True
        assert version_meta["mode"] == "version_representatives"
        assert version_meta["version"] == candidate["version"]
        assert detail["parameter"] == 0.72
        csv_response = client.get(f"/api/runs/{run_id}/csv", headers=headers)
        assert csv_response.status_code == 200
        assert "sample_id,exemplar,fixture" in csv_response.text

        # 显式锁定基线版（代表为空）→ 按锁定参数实时消息传递
        versions = client.get("/api/family/model-versions", headers=headers).json()
        baseline_id = next(v["id"] for v in versions if v["version"] == "baseline-0.52")
        response = client.post("/api/runs", headers=headers,
                               json={"dataset_id": dataset_id, "label": "wf 基线对照",
                                     "model_version_id": baseline_id})
        assert response.status_code == 202, response.text
        run2_id = response.json()["id"]
        drain_worker()
        detail2 = client.get(f"/api/runs/{run2_id}", headers=headers).json()
        assert detail2["status"] == "succeeded", detail2.get("error")
        assert detail2["result"]["model_version"]["anchored"] is False
        assert detail2["parameter"] == 0.52


def test_retry_reuses_snapshot_ledger_idempotent_and_failed_promote_keeps_active():
    with Session.begin() as db:
        item, _ = save_in(db, f"tricky-{uuid.uuid4().hex[:8]}", tricky_rows(), "wf-analyst@test.local")
        dataset_id = item.id
        body = SelectionRequest(
            dataset_id=dataset_id, label="tricky 选参失败",
            pairs=[PairInput(**pair) for pair in tricky_pairs()],
        )
        job = selection_jobs.create_and_run(db, body, "wf-analyst@test.local")
        job_id = job.id
        assert job.status == "failed"
        assert "卡页对" in (job.error or "")
        first_counts = selection_jobs.ledger_counts(db, job_id)
    assert first_counts["score_rows"] == 31 * len(tricky_pairs())
    assert first_counts["card_violation_rows"] >= 1

    # 重试沿用冻结快照；计分台账按唯一键覆盖，行数不翻倍
    with Session.begin() as db:
        retried = selection_jobs.retry(db, job_id, "wf-analyst@test.local")
        assert retried.attempt == 2
        assert retried.status == "failed"
        assert retried.batch_snapshot == ["B1", "B2", "B3"]
        second_counts = selection_jobs.ledger_counts(db, job_id)
    assert second_counts["score_rows"] == first_counts["score_rows"]

    # 手工登记关联失败选参单的候选版（参数过松），复验必不过
    with Session.begin() as db:
        bad = ModelVersion(
            version=f"MV-BAD-{uuid.uuid4().hex[:8]}", parameter=0.2, status="candidate",
            source_job_id=job_id, representatives=[], created_by="wf-analyst@test.local",
        )
        db.add(bad)
        db.flush()
        bad_id = bad.id

    with TestClient(app) as client:
        headers = login(client, "wf-analyst@test.local")
        active_before = client.get("/api/family/model-versions/active", headers=headers).json()
        response = client.post(f"/api/family/model-versions/{bad_id}/promote", headers=headers, json={})
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["promoted"] is False
        assert "卡页" in body["reason"]
        after = client.get("/api/family/model-versions/active", headers=headers).json()
        assert after["id"] == active_before["id"]  # 换版失败保留旧版
        bad_view = client.get(f"/api/family/model-versions/{bad_id}", headers=headers).json()
        assert bad_view["status"] == "rejected"
        audit = client.get("/api/audit", headers=headers).json()
        actions = {event["action"] for event in audit}
        assert "model_version_promote_failed" in actions
        assert "selection_retried" in actions


def test_viewer_cannot_write_family_operations_but_can_read():
    with TestClient(app) as client:
        viewer = login(client, "wf-viewer@test.local")
        analyst = login(client, "wf-analyst@test.local")
        dataset_id = import_workflow_dataset(client, analyst)
        assert client.get(f"/api/family/batches?dataset_id={dataset_id}", headers=viewer).status_code == 200
        assert client.get("/api/family/model-versions/active", headers=viewer).status_code == 200
        assert client.post("/api/family/selection-jobs", headers=viewer,
                           json={"dataset_id": dataset_id}).status_code == 403
        assert client.post("/api/family/batches/B1/seal", headers=viewer, json={}).status_code == 403
        assert client.post("/api/family/pairs", headers=viewer,
                           json={"pairs": [{"sample_a": "B1-S00", "sample_b": "B2-S00"}]}).status_code == 403


def test_queued_run_keeps_pinned_version_representatives_after_later_switch():
    """排队时锁定版本；之后换版，已排队单仍按旧版代表算，新单按新版。"""
    case = uuid.uuid4().hex
    pinned_rows = [{**item, "pin_case": case} for item in workflow_rows()]
    with Session.begin() as db:
        dataset, _ = save_in(db, f"pin-{case[:8]}", pinned_rows, "wf-analyst@test.local")
        dataset_id = dataset.id

    with TestClient(app) as client:
        headers = login(client, "wf-analyst@test.local")

        def select_and_promote(label):
            response = client.post("/api/family/selection-jobs", headers=headers,
                                   json={"dataset_id": dataset_id, "label": label, "pairs": safe_pairs()})
            assert response.status_code == 201, response.text
            job = response.json()
            assert job["status"] == "succeeded", job.get("error")
            version_id = job["candidate_version_id"]
            response = client.post(f"/api/family/model-versions/{version_id}/promote",
                                   headers=headers, json={})
            assert response.status_code == 200 and response.json()["promoted"] is True, response.text
            return client.get(f"/api/family/model-versions/{version_id}", headers=headers).json()

        version_a = select_and_promote("pin 版本A")
        # 排队一张单：此刻 active 是 A，锁定 A 的版本与代表
        response = client.post("/api/runs", headers=headers,
                               json={"dataset_id": dataset_id, "label": "pin 旧版排队单"})
        assert response.status_code == 202, response.text
        old_run_id = response.json()["id"]
        assert response.json()["model_version_id"] == version_a["id"]

        # 随后完成第二次选参并换版到 B（A 被退役，但代表快照不可变）
        version_b = select_and_promote("pin 版本B")
        assert version_b["id"] != version_a["id"]
        active = client.get("/api/family/model-versions/active", headers=headers).json()
        assert active["id"] == version_b["id"]
        old_a = client.get(f"/api/family/model-versions/{version_a['id']}", headers=headers).json()
        assert old_a["status"] == "retired"

        # worker 此刻才执行旧单：必须仍按 A 的代表锚定
        drain_worker()
        old_detail = client.get(f"/api/runs/{old_run_id}", headers=headers).json()
        assert old_detail["status"] == "succeeded", old_detail.get("error")
        old_meta = old_detail["result"]["model_version"]
        assert old_meta["id"] == version_a["id"]
        assert old_meta["version"] == version_a["version"]
        assert old_meta["anchored"] is True
        assert old_detail["model_version_id"] == version_a["id"]

        # 换版后新排队的单锁定 B
        response = client.post("/api/runs", headers=headers,
                               json={"dataset_id": dataset_id, "label": "pin 新版排队单"})
        new_run_id = response.json()["id"]
        assert response.json()["model_version_id"] == version_b["id"]
        drain_worker()
        new_detail = client.get(f"/api/runs/{new_run_id}", headers=headers).json()
        assert new_detail["status"] == "succeeded", new_detail.get("error")
        assert new_detail["result"]["model_version"]["version"] == version_b["version"]
        assert new_detail["result"]["model_version"]["anchored"] is True
