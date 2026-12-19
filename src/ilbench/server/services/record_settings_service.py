"""采集页独立保存表单覆盖和历史，不修改共享 YAML，也不启动设备。"""

import hashlib
import json
import tempfile
from pathlib import Path

from ...config import wrap
from ...data.record import validate_record
from ...paths import VAR_DIR
from .config_editor_service import SAVE_LOCK, ConfigConflict
from .config_service import resolve

_SETTINGS = VAR_DIR / 'record_settings.json'
_HISTORY_LIMIT = 50
_TYPES = {
    'task.instruction': (str,),
    'record.dataset_name': (str, type(None)),
    'dataset.root': (str, type(None)),
    'record.resume': (bool,),
    'teleop.mode': (str,),
    'robot.type': (str,),
    'robot.plugin': (str, type(None)),
    'robot.args': (dict,),
    'record.fps': (int,),
    'record.episodes': (int,),
    'record.episode_time_s': (int, float),
    'record.reset_time_s': (int, float),
    'record.auto_inspect': (bool,),
    'record.operator': (str, type(None)),
    'record.scene': (str, type(None)),
    'record.notes': (str, type(None)),
    'camera.keys': (list,),
    'camera.devices': (dict,),
}


def _validate(changes: dict) -> dict:
    for key, value in changes.items():
        if key not in _TYPES or type(value) not in _TYPES[key]:
            raise ValueError(f'不允许的采集参数或类型：{key}')
    if not all(isinstance(key, str) for key in changes.get('camera.keys', [])):
        raise ValueError('camera.keys 必须是字符串列表')
    if not all(isinstance(device, dict) for device in changes.get('camera.devices', {}).values()):
        raise ValueError('camera.devices 每项必须是相机配置对象')
    try:
        config = wrap(resolve('bc', changes)[0])
        if not config.task.instruction.strip():
            raise ValueError('任务指令不能为空')
        validate_record(config)
    except (TypeError, OverflowError) as exc:
        raise ValueError('采集参数类型或数值无效') from exc
    return config


def _recent(value: str | None, previous: list[str]) -> list[str]:
    values = [value.strip(), *previous] if value and value.strip() else previous
    return list(dict.fromkeys(values))[:_HISTORY_LIMIT]


def read() -> dict:
    try:
        raw = _SETTINGS.read_bytes()
    except FileNotFoundError:
        raw = b''
        defaults = resolve('bc')[0]
        state = {'values': {}, 'history': {
            'instructions': _recent(defaults['task']['instruction'], []),
            'dataset_names': _recent(defaults['record'].get('dataset_name'), []),
        }}
    else:
        state = json.loads(raw)
    return {**state, 'revision': hashlib.sha256(raw).hexdigest()}


def save(revision: str, changes: dict) -> dict:
    """changes 是对共享配置的完整覆盖，移除的键恢复为共享默认值。"""
    with SAVE_LOCK:
        current = read()
        if revision != current['revision']:
            raise ConfigConflict([_SETTINGS.name])
        config = _validate(changes)
        history = current['history']
        state = {'values': changes, 'history': {
            'instructions': _recent(config.task.instruction, history['instructions']),
            'dataset_names': _recent(config.record.dataset_name, history['dataset_names']),
        }}
        return _write(state)


def delete_history(revision: str, field: str, value: str) -> dict:
    keys = {'task.instruction': 'instructions', 'record.dataset_name': 'dataset_names'}
    if field not in keys or not value.strip():
        raise ValueError('无效的采集历史项')
    with SAVE_LOCK:
        state = read()
        current_revision = state.pop('revision')
        if revision != current_revision:
            raise ConfigConflict([_SETTINGS.name])
        items = state['history'][keys[field]]
        if value not in items:
            raise ValueError('历史项不存在，请刷新后重试')
        items.remove(value)
        values = state['values']
        group, key = field.split('.')
        saved = values.get(field, resolve('bc')[0][group].get(key))
        if str(saved or '').strip() == value:
            # 显式清空，避免刷新后由共享 YAML 将已移除的当前值重新填入。
            values[field] = '' if field == 'task.instruction' else None
            if field == 'record.dataset_name':
                values['record.resume'] = False
        return _write(state)


def _write(state: dict) -> dict:
    raw = json.dumps(state, ensure_ascii=False, allow_nan=False, indent=2).encode()
    _SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=_SETTINGS.parent) as folder:
        tmp = Path(folder) / _SETTINGS.name
        tmp.write_bytes(raw)
        tmp.replace(_SETTINGS)
    return {**state, 'revision': hashlib.sha256(raw).hexdigest()}
