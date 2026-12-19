"""任务启动时记录代码、最终配置和输入数据版本。"""

import hashlib
import subprocess
from pathlib import Path

import yaml

from ...config import load
from ...config.snapshot import redact
from ...data.quality import fingerprint
from ...data.record import record_root
from ...paths import PROJECT_ROOT, resolve_path


def _git_commit() -> str | None:
    if not (PROJECT_ROOT / '.git').exists():
        return None
    try:
        return subprocess.check_output(
            ['git', 'rev-parse', '--verify', 'HEAD'], cwd=PROJECT_ROOT,
            text=True, stderr=subprocess.DEVNULL, timeout=2,
        ).strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def _input_fingerprint(action: str, args: list[str], config: dict) -> str | None:
    try:
        if action == 'evaluate':
            path = Path(args[0])
            if not path.is_file():
                return None
            digest = hashlib.sha256()
            with path.open('rb') as stream:
                for chunk in iter(lambda: stream.read(1 << 20), b''):
                    digest.update(chunk)
            return digest.hexdigest()
        if action == 'remote' or (action == 'inference' and config['inference'].get('live')):
            return None
        root = record_root(config) if action == 'record' else config['dataset']['root']
        if root:
            return fingerprint(resolve_path(root)) or None
        return None
    except OSError:
        # 数据读取失败由任务本身报告，追溯信息不可用不应阻止启动。
        return None


def launch_metadata(action: str, args: list[str]) -> dict[str, str | None]:
    """与各 CLI 一致，评估任务的第一个参数为 trials 文件。"""
    config = load(args[1:] if action == 'evaluate' else args)
    snapshot = yaml.safe_dump(redact(config), sort_keys=False).encode()
    return {
        'git_commit': _git_commit(),
        'config_hash': hashlib.sha256(snapshot).hexdigest(),
        'dataset_fingerprint': _input_fingerprint(action, args, config),
    }
