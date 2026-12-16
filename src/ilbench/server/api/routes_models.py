from fastapi import APIRouter, Query

from ..services import model_service
from .schemas_models import ModelApplyRequest

router = APIRouter(tags=['models'])


@router.get('/models/scan')
def scan(policy: str = Query('bc')):
    return model_service.scan(policy)


@router.post('/models/apply')
def apply(body: ModelApplyRequest):
    return model_service.apply(body.policy, body.path, body.save)
