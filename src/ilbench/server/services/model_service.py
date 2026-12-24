"""模型检测：扫描 ``models/`` 下已安装的模型，并把选中路径写入 ``policy.pretrained``。

扫描与检查都在 ``ilbench.models`` 里，本模块只负责定位当前策略的配置文件、
按前端契约组织响应，并复用配置中心（保留注释、备份、整体校验）落盘。
"""

from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

from ...config import load, source
from ...models import checkpoints as scan_checkpoints, inspect_pretrained, scan as scan_models
from ...paths import CONFIG_DIR, PROJECT_ROOT, VAR_DIR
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
    return {**scan_models(policy, _pretrained(policy), PROJECT_ROOT),
            'models_dir': str(PROJECT_ROOT / 'models')}


def open_models_folder() -> dict:
    """只打开项目固定目录，不接受客户端路径或命令。"""
    folder = PROJECT_ROOT / 'models'
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError('请先在项目根目录创建普通目录 models/，不能使用符号链接')
    opener = 'open' if sys.platform == 'darwin' else 'xdg-open'
    try:
        subprocess.run([opener, str(folder)], check=True, timeout=5,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError('无法启动桌面文件管理器，请在运行 Studio 的电脑上手动打开项目的 models/ 目录') from exc
    return {'ok': True}


def checkpoints(policy: str, *, inference: bool = False) -> dict:
    name = _policy(policy)
    if not _path(name).is_file():
        raise ValueError('未知策略：' + name)
    root = load(['policy=' + name], config_dir=CONFIG_DIR).logging.train_root
    return scan_checkpoints(name, PROJECT_ROOT, VAR_DIR, train_root=root, inference=inference)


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

    item = inspect_pretrained(policy, value, PROJECT_ROOT)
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
    if not save or not result['ok']:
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


def _model_directory(value: str) -> Path:
    root = PROJECT_ROOT / 'models'
    path = PROJECT_ROOT / value.strip()
    if (not value.strip() or '..' in path.parts or root.is_symlink() or path.is_symlink()
            or path.parent != root or not path.is_dir()):
        raise ValueError('请选择项目 models/ 下的一级模型目录，不能使用符号链接')
    return path


def save_dependency(base: str, dependency: str) -> dict:
    """仅更新选中 SmolVLA 的两个本地引用，沿用配置中心的备份和回滚。"""
    import json
    from ...model_scan import dependency_warning, is_smolvlm, model_size

    with config_editor_service.SAVE_LOCK:
        folder = _model_directory(base)
        vision = _model_directory(dependency)
        model_size(folder, 'smolvla')
        if not is_smolvlm(vision):
            raise ValueError('配套目录需要 SmolVLM 视觉模型')
        model_size(vision)
        files = ('config.json', 'policy_preprocessor.json')
        if any((folder / name).is_symlink() or not (folder / name).is_file() for name in files):
            raise ValueError('需要普通文件 config.json 和 policy_preprocessor.json')
        originals = {name: (folder / name).read_text(encoding='utf-8') for name in files}
        config, processor = (json.loads(originals[name]) for name in files)
        steps = processor['steps']
        tokens = [step.get('config') for step in steps if step.get('registry_name') == 'tokenizer_processor']
        if len(tokens) != 1 or not isinstance(tokens[0], dict) or 'vlm_model_name' not in config:
            raise ValueError('无法定位 SmolVLA 视觉模型或唯一的分词器配置')
        config['vlm_model_name'] = tokens[0]['tokenizer_name'] = str(vision)
        warning = dependency_warning(folder, PROJECT_ROOT / 'models', config=config, processor_steps=steps)
        if warning:
            raise ValueError(warning)
        entries = [(name, json.dumps(data, ensure_ascii=False, indent=2) + '\n')
                   for name, data in zip(files, (config, processor), strict=True)
                   if json.loads(originals[name]) != data]
        backup = None
        if entries:
            backup = config_editor_service.commit_files(
                entries, originals, folder, VAR_DIR / 'model-backups' / folder.name)
        return {'path': str(vision), 'backup': str(backup) if backup else None}
