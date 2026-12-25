from fastapi import APIRouter, HTTPException, Query, Request

from ..services import model_service, train_advisor
from .schemas_models import DependencyRequest, ModelApplyRequest, RecommendRequest

router = APIRouter(tags=['models'])


@router.get('/models/scan')
def scan(policy: str = Query('bc')):
    return model_service.scan(policy)


@router.post('/models/open-folder')
def open_folder(request: Request, body: dict):
    if request.headers.get('content-type', '').split(';')[0].strip().lower() != 'application/json':
        raise HTTPException(415, '需要 JSON 请求')
    if body or request.query_params:
        raise ValueError('只能打开项目的 models/ 目录，不接受路径参数')
    return model_service.open_models_folder()


@router.post('/models/apply')
def apply(body: ModelApplyRequest):
    return model_service.apply(body.policy, body.path, body.save)


@router.get('/models/checkpoints')
def checkpoints(policy: str = Query('bc'), inference: bool = False):
    return model_service.checkpoints(policy, inference=inference)


@router.post('/models/recommend')
def recommend(body: RecommendRequest):
    return train_advisor.recommend(body.policy, body.pretrained, body.root, body.train_fraction,
                                   sharding=body.sharding, allow_sharding=body.allow_sharding)


@router.post('/models/dependency')
def save_dependency(body: DependencyRequest):
    return model_service.save_dependency(body.base, body.dependency)
