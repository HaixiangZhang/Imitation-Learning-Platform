from fastapi import APIRouter

from ..runtime_info import runtime_info

router = APIRouter(tags=['runtime'])


@router.get('/runtime')
def runtime():
    return runtime_info()
