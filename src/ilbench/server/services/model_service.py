"""模型检测：扫描 ``models/`` 下已安装的模型，并把选中路径写入 ``policy.pretrained``。

扫描与检查都在 ``ilbench.models`` 里，本模块只负责定位当前策略的配置文件、
按前端契约组织响应，并复用配置中心（保留注释、备份、整体校验）落盘。
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from ...config import source
from ...models import inspect, scan as scan_models
from ...paths import CONFIG_DIR, PROJECT_ROOT
from ..api.schemas import ConfigSaveFile
from . import config_editor_service

PRETRAINED = 'pretrained'


def _policy(policy: str) -> str:
    text = str(policy or '').strip()
    if not text or not set(text) <= config_editor_service.GROUP_CHARS:
        raise ValueError(f'非法的策略名：{policy!r}；只允许字母、数字、下划线和短横线')
    return text


def _file(policy: str) -> str:
    return f'policy/{policy}.yaml'


def _path(policy: str) -> Path:
    return Path(CONFIG_DIR) / 'policy' / f'{policy}.yaml'


def _pretrained(policy: str) -> str:
    """读取 configs/policy/<policy>.yaml 的 pretrained 原值，空值归一为空串。"""
    path = _path(policy)
    if not path.is_file():
        raise ValueError(f'未知策略：{policy}；缺少配置文件 configs/policy/{policy}.yaml')
    try:
        data = source.parse(path.read_text('utf-8'))
    except Exception as exc:
        raise ValueError(f'configs/policy/{policy}.yaml: YAML 解析失败：{exc}') from exc
    if not isinstance(data, dict):
        raise ValueError(f'configs/policy/{policy}.yaml: 根节点必须是映射')
    value = data.get(PRETRAINED)
    return '' if value is None else str(value).strip()


def scan(policy: str) -> dict:
    policy = _policy(policy)
    return scan_models(policy, _pretrained(policy), PROJECT_ROOT)


def apply(policy: str, path: str | None = None, save: bool = True) -> dict:
    """检查路径并可选写回 pretrained；检查未通过只返回 ok=false，不抛异常。"""
    policy = _policy(policy)
    report = scan(policy)
    value = str(path or '').strip() or (report['suggested'] or '')
    if not value:
        raise ValueError(
            '没有可用的预训练模型路径：请把模型目录放到项目 models/ 下（例如 models/'
            f'{report["policy"]}_base），或显式传入 path'
        )

    item = inspect('policy.pretrained', value, ('models',))
    result = {
        'ok': item['status'] == 'ok',
        'policy': policy,
        'path': value,
        'status': item['status'],
        'detail': item['detail'],
        'saved': False,
        'file': None,
        'backup': None,
    }
    if not save:
        return result

    rel = _file(policy)
    content = config_editor_service.patch(rel, PRETRAINED, value)['content']
    disk = _path(policy).read_text('utf-8')
    saved = config_editor_service.save(
        policy,
        [
            ConfigSaveFile(
                path='configs/' + rel,
                content=content,
                hash=hashlib.sha256(disk.encode('utf-8')).hexdigest(),
            )
        ],
    )
    result.update({'saved': True, 'file': 'configs/' + rel, 'backup': saved['backup']})
    return result
