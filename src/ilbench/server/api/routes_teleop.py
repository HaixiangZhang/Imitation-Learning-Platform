"""遥操作会话接口：启动、停止、状态和键盘步进。

启动必须带 ``confirm=true``；``execute=false`` 时只演练，不打开串口、不下发电机指令。
"""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException

from ..deps import get_jobs, hardware_lock, require_idle_hardware
from ..services import arm_settings, config_editor_service, teleop_service
from .schemas_teleop import TeleopReturnRequest, TeleopReturnSession, TeleopSettingsRequest, TeleopStartRequest, TeleopStepRequest

router = APIRouter(tags=['teleop'])


@router.post('/teleop/start')
def start(body: TeleopStartRequest, jobs=Depends(get_jobs)):
    session = teleop_service.get_session()
    try:
        with hardware_lock:
            if body.execute is not False:
                require_idle_hardware(jobs)
            status = session.start(body.mode, body.execute, body.confirm)
    except ImportError as exc:
        raise ValueError(f"遥操作缺少依赖 {exc.name}，请在服务环境安装 ilbench[robot]") from exc
    except (RuntimeError, OSError) as exc:
        raise ValueError(f"遥操作设备启动失败，请检查串口、供电和接线：{exc}") from exc
    if status['execute']:
        message = f"{status['mode']} 遥操作已启动，正在驱动真实机械臂"
    else:
        message = f"{status['mode']} 遥操作演练中，未打开串口、未驱动电机"
    return {
        'ok': True,
        'active': status['active'],
        'phase': status['phase'],
        'mode': status['mode'],
        'started_at': status['started_at'],
        'execute': status['execute'],
        'step': status['step'],
        'message': message,
    }


@router.post('/teleop/check')
def check(mode: Literal['leader', 'keyboard', 'hybrid'], jobs=Depends(get_jobs)):
    with hardware_lock:
        require_idle_hardware(jobs)
        return teleop_service.diagnose(mode)


@router.post('/teleop/hold')
def hold() -> dict:
    return teleop_service.get_session().hold()


@router.post('/teleop/return-zero')
def return_zero(body: TeleopReturnRequest) -> dict:
    return teleop_service.get_session().return_zero(body.confirm, body.started_at, body.generation)


@router.post('/teleop/cancel-return')
def cancel_return(body: TeleopReturnSession) -> dict:
    return teleop_service.get_session().cancel_return(body.started_at, body.generation)


@router.post('/teleop/stop')
def stop():
    session = teleop_service.get_session()
    result = session.stop()
    if result.get('disable_error'):
        raise HTTPException(409, result['disable_error'])
    if result['active']:
        raise HTTPException(409, '设备仍在退出，请核实从臂状态')
    return {'ok': True, 'active': False}


@router.get('/teleop/status')
def status():
    return teleop_service.get_session().status()


@router.post('/teleop/step')
def step(body: TeleopStepRequest):
    session = teleop_service.get_session()
    action = session.step(body.joints)
    if session.mode == 'hybrid':
        return {'ok': True, 'action': action, 'message': '已更新夹爪目标'}
    label = '已下发' if session.execute else '演练已计算'
    return {'ok': True, 'action': action, 'message': f'{label} {len(action)} 维动作'}


@router.get('/teleop/settings')
def settings() -> dict:
    return teleop_service.settings()


@router.post('/teleop/settings')
def save_settings(body: TeleopSettingsRequest, jobs=Depends(get_jobs)) -> dict:
    return _save(body, jobs, teleop_service.settings)


@router.get('/arm/homing/settings')
def homing_settings() -> dict:
    return arm_settings.homing_settings()


@router.post('/arm/homing/settings')
def save_homing_settings(body: TeleopSettingsRequest, jobs=Depends(get_jobs)) -> dict:
    return _save(body, jobs, arm_settings.homing_settings)


def _save(body, jobs, save):
    with hardware_lock:
        require_idle_hardware(jobs)
        try:
            return save(body.revision, body.changes)
        except config_editor_service.ConfigConflict as exc:
            raise HTTPException(409, '配置已变化，请重新加载参数后再修改') from exc
