"""遥操作会话接口：启动、停止、状态和键盘步进。

启动必须带 ``confirm=true``；``execute=false`` 时只演练，不打开串口、不下发电机指令。
"""

from fastapi import APIRouter

from ..services import teleop_service
from .schemas_teleop import TeleopStartRequest, TeleopStepRequest

router = APIRouter(tags=['teleop'])


@router.post('/teleop/start')
def start(body: TeleopStartRequest):
    session = teleop_service.get_session()
    session.start(body.mode, body.execute, body.confirm)
    status = session.status()
    if status['execute']:
        message = f"{status['mode']} 遥操作已启动，正在驱动真实机械臂"
    else:
        message = f"{status['mode']} 遥操作演练中，未打开串口、未驱动电机"
    return {
        'ok': True,
        'active': status['active'],
        'mode': status['mode'],
        'started_at': status['started_at'],
        'execute': status['execute'],
        'step': status['step'],
        'message': message,
    }


@router.post('/teleop/stop')
def stop():
    session = teleop_service.get_session()
    session.stop()
    return {'ok': True, 'active': session.status()['active']}


@router.get('/teleop/status')
def status():
    return teleop_service.get_session().status()


@router.post('/teleop/step')
def step(body: TeleopStepRequest):
    action = teleop_service.get_session().step(body.joints)
    return {'ok': True, 'action': action, 'message': f'已下发 {len(action)} 维动作'}
