"""文档中心：读写项目根 ``docs/`` 下一层的 Markdown 文件。

只做纯逻辑，不依赖 FastAPI：根目录与备份目录由调用方传入，
测试可以用临时目录替换。所有路径都先解析再做归属检查，
挡住 ``../``、绝对路径和指向 ``docs/`` 之外的符号链接。
"""

import os
import re
import shutil
import tempfile
from datetime import datetime
from pathlib import Path

NAME_RE = re.compile(r'[A-Za-z0-9._-]+\.md')
MAX_BYTES = 512 * 1024


def _name(name) -> str:
    text = str(name or '').strip()
    if not NAME_RE.fullmatch(text):
        raise ValueError('非法的文档名：' + str(name) + '；只允许 docs/ 下的 .md 文件名')
    return text


def _resolve(root, name) -> Path:
    """把文档名解析成绝对路径，并要求其父目录就是 docs/ 本身。"""
    base = Path(root).resolve()
    target = (base / _name(name)).resolve()
    if target.parent != base:
        raise ValueError('文档不在 docs/ 目录内：' + str(name))
    return target


def _entry(path: Path) -> dict:
    stat = path.stat()
    return {'name': path.name, 'size': stat.st_size, 'modified': int(stat.st_mtime)}


def list_docs(root) -> list[dict]:
    """列出 docs/ 下一层的 *.md 文件，按文件名排序；目录不存在时返回空列表。"""
    base = Path(root)
    if not base.is_dir():
        return []
    items = [path for path in base.glob('*.md') if path.is_file() and not path.is_symlink()]
    return [_entry(path) for path in sorted(items, key=lambda path: path.name)]


def read_doc(root, name) -> dict:
    target = _resolve(root, name)
    if not target.is_file():
        raise FileNotFoundError('文档不存在：' + str(name))
    return {
        'name': target.name,
        'content': target.read_text(encoding='utf-8'),
        'modified': int(target.stat().st_mtime),
    }


def _backup(target: Path, backup_dir) -> Path:
    folder = Path(backup_dir)
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    path = folder / f'{target.name}.{stamp}'
    suffix = 1
    while path.exists():
        path = folder / f'{target.name}.{stamp}-{suffix}'
        suffix += 1
    shutil.copy2(target, path)
    return path


def write_doc(root, name, content, backup_dir) -> dict:
    """备份原文件后用临时文件 + ``os.replace`` 原子替换，返回新的 mtime 与备份路径。"""
    if not isinstance(content, str):
        raise ValueError('文档内容必须是文本：' + str(name))
    data = content.encode('utf-8')
    if len(data) > MAX_BYTES:
        raise ValueError(f'文档内容超过 {MAX_BYTES // 1024}KB：{len(data)} 字节')
    target = _resolve(root, name)
    if not target.is_file():
        raise FileNotFoundError('文档不存在：' + str(name))
    backup = _backup(target, backup_dir)

    handle, temp = tempfile.mkstemp(dir=target.parent, prefix='.doc-', suffix='.md')
    path = Path(temp)
    try:
        with os.fdopen(handle, 'w', encoding='utf-8') as stream:
            stream.write(content)
        os.chmod(path, target.stat().st_mode & 0o777)
        os.replace(path, target)
    except BaseException:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        raise
    return {'name': target.name, 'modified': int(target.stat().st_mtime), 'backup': str(backup)}
