import codecs
import json
from pathlib import Path

from ...paths import PROJECT_ROOT

TAIL_BYTES = 60000
READ_CHUNK = 65536


def tail(path: Path, limit: int = TAIL_BYTES) -> str:
    if not path.exists():
        return ''
    with path.open('rb') as file:
        file.seek(max(0, path.stat().st_size - limit))
        return file.read().decode(errors='replace')


def file_size(path: Path) -> int:
    try:
        return path.stat().st_size
    except FileNotFoundError:
        return 0


class LogReader:
    """按字节偏移增量读取追加写日志。

    使用增量 UTF-8 解码器，多字节字符被切在两个读取块之间时不会产生乱码；
    日志被重写或轮转（文件比偏移短）时自动从头重新读取。
    """

    def __init__(self, path: Path, offset: int = 0, limit: int = READ_CHUNK):
        self.path = path
        self.offset = max(0, offset)
        self.limit = limit
        self._decoder = codecs.getincrementaldecoder('utf-8')(errors='replace')
        self._handle = None

    def read(self) -> str:
        parts = []
        while True:
            size = file_size(self.path)
            if size < self.offset:
                self._reset()
                continue
            if size <= self.offset:
                break
            if self._handle is None:
                self._handle = self.path.open('rb')
            self._handle.seek(self.offset)
            data = self._handle.read(self.limit)
            self.offset += len(data)
            parts.append(self._decoder.decode(data, final=False))
            if parts[-1]:
                break
        return ''.join(parts)

    def finish(self) -> str:
        """结束前补发解码器残留，避免最后一行被截断时丢字符。"""
        pending = self._decoder.decode(b'', final=True)
        self._decoder = codecs.getincrementaldecoder('utf-8')(errors='replace')
        return pending

    def close(self) -> None:
        if self._handle is not None:
            self._handle.close()
            self._handle = None

    def _reset(self) -> None:
        self.close()
        self.offset = 0
        self._decoder = codecs.getincrementaldecoder('utf-8')(errors='replace')


def metrics(output: Path, *, recent: bool = False) -> list[dict]:
    path = output / 'metrics.jsonl'
    if not path.exists():
        return []
    result = []
    text = tail(path) if recent else path.read_text()
    for line in text.splitlines():
        try:
            result.append(json.loads(line))
        except ValueError:
            pass
    return result


def artifacts(output: Path, limit: int = 300) -> list[str]:
    if not output.exists():
        return []
    result = []
    for path in output.rglob('*'):
        if path.is_file():
            try:
                result.append(str(path.relative_to(PROJECT_ROOT)))
            except ValueError:
                result.append(str(path))
    return result[:limit]


def read_result(output: Path) -> tuple[dict | None, str | None]:
    """读取任务统一的 output/result.json。

    返回 (payload, error)；文件不存在或不是合法 JSON 对象时 payload 为 None。
    """
    path = output / 'result.json'
    if not path.is_file():
        return None, None
    try:
        data = json.loads(path.read_text())
    except (ValueError, UnicodeDecodeError) as exc:
        return None, f'result.json 解析失败：{exc}'
    if not isinstance(data, dict):
        return None, 'result.json 顶层必须是 JSON 对象'
    return data, None
