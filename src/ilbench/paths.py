import os
from pathlib import Path


def _find_project_root() -> Path:
    env = os.environ.get('ILBENCH_HOME')
    if env:
        root = Path(env).expanduser().resolve()
        if not (root / 'configs' / 'config.yaml').is_file():
            raise RuntimeError(f'ILBENCH_HOME has no configs/config.yaml: {root}')
        return root

    starts = [Path.cwd().resolve(), Path(__file__).resolve().parents[2]]
    for start in starts:
        for path in (start, *start.parents):
            if (path / 'pyproject.toml').is_file() and (path / 'configs' / 'config.yaml').is_file():
                return path
    raise RuntimeError('Cannot locate project root; set ILBENCH_HOME to the directory containing configs/config.yaml')


PROJECT_ROOT = _find_project_root()
CONFIG_DIR = PROJECT_ROOT / 'configs'
VAR_DIR = Path(os.environ.get('ILBENCH_VAR_DIR', PROJECT_ROOT / 'var')).expanduser().resolve()
JOBS_DIR = VAR_DIR / 'jobs'
OUTPUTS_DIR = VAR_DIR / 'outputs'


def resolve_path(value) -> Path:
    path = Path(str(value)).expanduser()
    return path if path.is_absolute() else PROJECT_ROOT / path


def display_path(path: Path, root: Path = PROJECT_ROOT) -> str:
    """项目内路径用相对形式展示，外部路径保留原样。"""
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)
