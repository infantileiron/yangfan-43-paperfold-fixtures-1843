"""批次留验选参、实测配对、纸批封存与模型版本换版接口。"""

from fastapi import APIRouter, Depends

from src.config.settings import Session
from src.routes.dependencies import analyst, analyst_or_reviewer, current_account
from src.schemas.family import (
    BatchSealRequest,
    PairImport,
    PromotionRequest,
    SelectionRequest,
)
from src.services import family_batches, model_versions, selection_jobs

router = APIRouter(dependencies=[Depends(current_account)])


@router.get("/family/batches")
def list_batches(dataset_id: str):
    return family_batches.list_batches(dataset_id)


@router.post("/family/batches/{batch_id}/seal")
def seal_batch(batch_id: str, body: BatchSealRequest, account=Depends(analyst)):
    return family_batches.set_sealed(batch_id, True, account.email, body.note)


@router.post("/family/batches/{batch_id}/unseal")
def unseal_batch(batch_id: str, body: BatchSealRequest, account=Depends(analyst)):
    return family_batches.set_sealed(batch_id, False, account.email, body.note)


@router.get("/family/pairs")
def list_pairs(dataset_id: str | None = None):
    return family_batches.list_pairs(dataset_id)


@router.post("/family/pairs", status_code=201)
def import_pairs(body: PairImport, account=Depends(analyst)):
    with Session.begin() as db:
        views = family_batches.register_pairs(db, body.dataset_id, [pair.model_dump() for pair in body.pairs], account.email)
    return {"accepted": len(views), "pairs": views}


@router.post("/family/selection-jobs", status_code=201)
def create_selection_job(body: SelectionRequest, account=Depends(analyst)):
    with Session.begin() as db:
        job = selection_jobs.create_and_run(db, body, account.email)
        return selection_jobs.job_view(job)


@router.get("/family/selection-jobs")
def list_selection_jobs():
    return selection_jobs.list_jobs()


@router.get("/family/selection-jobs/{job_id}")
def get_selection_job(job_id: str):
    return selection_jobs.get_detail(job_id)


@router.post("/family/selection-jobs/{job_id}/retry")
def retry_selection_job(job_id: str, account=Depends(analyst)):
    with Session.begin() as db:
        job = selection_jobs.retry(db, job_id, account.email)
        return selection_jobs.job_view(job)


@router.get("/family/model-versions")
def list_model_versions():
    return model_versions.list_versions()


@router.get("/family/model-versions/active")
def active_model_version():
    return model_versions.active_view()


@router.get("/family/model-versions/{version_id}")
def get_model_version(version_id: str):
    with Session() as db:
        return model_versions.version_view(model_versions.require_version(db, version_id))


@router.post("/family/model-versions/{version_id}/promote")
def promote_model_version(version_id: str, body: PromotionRequest | None = None,
                           account=Depends(analyst_or_reviewer)):
    note = body.note if body is not None else None
    with Session.begin() as db:
        return model_versions.promote(db, version_id, account.email, note)
