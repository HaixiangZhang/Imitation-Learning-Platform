"""Machine-local Studio diagnostics. Reading a snapshot never opens a device."""
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock

from ... import paths
from .. import runtime_info

_lock = Lock()


def _environment():
    prefix = Path(sys.prefix)
    if sys.prefix != sys.base_prefix or (prefix / 'pyvenv.cfg').is_file():
        return {'kind': 'venv', 'prefix': str(prefix)}
    if (prefix / 'conda-meta').is_dir():
        return {'kind': 'conda', 'prefix': str(prefix)}
    return None


def _checks():
    try:
        result = subprocess.run(
            [sys.executable, str(paths.PROJECT_ROOT / 'scripts/check_env.py')],
            cwd=paths.PROJECT_ROOT, capture_output=True, text=True, errors='replace', timeout=20,
        )
        return {'ok': result.returncode == 0,
                'lines': result.stdout.splitlines() or ['无法完成检查，请确认 scripts/check_env.py 存在']}
    except (OSError, subprocess.TimeoutExpired):
        return {'ok': False, 'lines': ['启动检查失败或超时，请手动扫描重试']}


def _read(file):
    try:
        data = json.loads(file.read_text('utf-8'))
    except (FileNotFoundError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def snapshot(*, scan=False, bind=False):
    with _lock:
        folder = paths.VAR_DIR
        file = folder / 'runtime.json'
        data = _read(file)
        current = _environment()
        binding = data.get('binding')
        if bind and not current:
            raise ValueError('请先从 conda 或 venv 环境启动 Studio')
        if bind or not isinstance(binding, dict):
            binding = current
        if (scan or bind or data.get('prefix') != sys.prefix
                or not all(k in data for k in ('checked_at', 'checks', 'python', 'gpu', 'packages'))):
            if scan and hasattr(runtime_info._cuda_info, 'cache_clear'):
                runtime_info._cuda_info.cache_clear()
            data = runtime_info.runtime_info()
            if data.get('config_error'):
                data['config_error'] = '配置加载失败，请检查 YAML'
            data.update(checks=_checks(), prefix=sys.prefix, binding=binding,
                        checked_at=datetime.now(timezone.utc).isoformat())
            folder.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=folder) as tmp:
                staged = Path(tmp) / file.name
                staged.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
                staged.chmod(0o600)
                os.replace(staged, file)
        return {**data, 'binding': {**binding, 'matches': current == binding} if binding else None}
