"""Page-recognition model lifecycle: sample splits, blind tests and one-shot promotion."""
from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from core.errors import DomainError
from domain import page_model
from domain.contracts import EvaluationInput, GroupInput, ModelVersionInput, PromotionInput

router = APIRouter(tags=["判页模型版本与盲测"])


@router.post("/picture-editions/{code}/sample-groups", status_code=201)
def allocate(code: str, body: GroupInput, actor=Depends(allow("admin"))):
    with transaction() as conn:
        return page_model.allocate_group(
            conn, code, body.leaf_no, body.group_ref, body.allocation, actor["username"],
        )


@router.post("/picture-editions/{code}/sample-groups/{group_id}/withdrawal", status_code=201)
def withdraw(code: str, group_id: int, actor=Depends(allow("admin"))):
    with transaction() as conn:
        group = page_model.withdraw_group(conn, group_id, actor["username"])
        if group["edition"] != code:
            raise DomainError(409, "Sample group belongs to another printing")
        return group


@router.post("/picture-editions/{code}/model-versions", status_code=201)
def train(code: str, body: ModelVersionInput, actor=Depends(allow("admin"))):
    with transaction() as conn:
        return page_model.create_version(conn, code, body.version, actor["username"])


@router.get("/picture-editions/{code}/model-versions")
def versions(code: str, _actor=Depends(allow())):
    with transaction() as conn:
        return {"versions": page_model.list_versions(conn, code)}


@router.post("/picture-editions/{code}/blind-evaluations", status_code=201)
def blind_evaluate(code: str, body: EvaluationInput, actor=Depends(allow("admin"))):
    with transaction() as conn:
        return page_model.evaluate(conn, code, body.candidate_version, actor["username"])


@router.get("/blind-evaluations/{evaluation_id}")
def evaluation(evaluation_id: int, _actor=Depends(allow())):
    with transaction() as conn:
        return page_model.get_evaluation(conn, evaluation_id)


@router.post("/picture-editions/{code}/model-versions/promote", status_code=201)
def promote(code: str, body: PromotionInput, actor=Depends(allow("admin"))):
    with transaction() as conn:
        return page_model.promote(conn, code, body.evaluation_id, actor["username"])
