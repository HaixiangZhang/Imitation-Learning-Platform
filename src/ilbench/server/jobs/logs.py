import codecs
import json
import math
import os
import re
from pathlib import Path

from ...metrics import parse_metrics, read_metrics
from ...paths import PROJECT_ROOT, display_path

TAIL_BYTES = 60000
READ_CHUNK = 65536


def log_snapshot(path: Path, limit: int = TAIL_BYTES) -> tuple[str, int]:
    """从同一文件描述符取得尾部与续读位置，避免并发追加时跳字。"""
    try:
        with path.open('rb') as file:
            start = max(0, os.fstat(file.fileno()).st_size - limit)
            file.seek(start)
            data = file.read(limit)
            if start:
                for _ in range(3):
                    if not data or not 0x80 <= data[0] < 0xc0:
                        break
                    data = data[1:]
            decoder = codecs.getincrementaldecoder('utf-8')(errors='replace')
            text = decoder.decode(data, final=False)
            return text, file.tell() - len(decoder.getstate()[0])
    except FileNotFoundError:
        return '', 0


def tail(path: Path, limit: int = TAIL_BYTES) -> str:
    return log_snapshot(path, limit)[0]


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
            try:
                stat = self.path.stat()
            except FileNotFoundError:
                self._reset()
                break
            if self._handle and not os.path.samestat(stat, os.fstat(self._handle.fileno())):
                self._reset()
            size = stat.st_size
            if size < self.offset:
                self._reset()
                continue
            if size <= self.offset:
                break
            if self._handle is None:
                try:
                    self._handle = self.path.open('rb')
                except FileNotFoundError:
                    break
            self._handle.seek(self.offset)
            data = self._handle.read(self.limit)
            if not data:
                break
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


_COUNTER = r'[0-9]{1,16}(?:\.[0-9]+)?[KMBTQ]?'
_LOSS = r'[-+]?[0-9]+(?:\.[0-9]+)?(?:[eE][-+]?[0-9]+)?'
_TRAIN_LINE = re.compile(
    rf'(?<!\S)step:{_COUNTER} +smpl:{_COUNTER} +ep:{_COUNTER} +epch:[0-9]+(?:\.[0-9]+)? +loss:({_LOSS})(?=\s|$)'
)
_EVAL_LINE = re.compile(rf'(?<!\S)step ([0-9]{{1,15}}): eval_loss=({_LOSS})\s*$')


def training_log_metrics(log: str) -> list[dict]:
    """仅取 LeRobot 日志快照中可识别的值。训练步数会被舍入成 1K 等，不推断步数。"""
    rows = []
    for line in log.splitlines():
        if match := _TRAIN_LINE.search(line):
            loss = float(match[1])
            if math.isfinite(loss):
                rows.append({'loss': loss, 'source': 'log'})
        elif match := _EVAL_LINE.search(line):
            loss = float(match[2])
            if math.isfinite(loss):
                rows.append({'step': int(match[1]), 'eval_loss': loss, 'source': 'log'})
    return rows


def metrics(output: Path, *, recent: bool = False) -> list[dict]:
    if not recent:
        return read_metrics(output)
    path = output / 'metrics.jsonl'
    if path.is_symlink() or not path.is_file():
        return []
    return parse_metrics(tail(path).splitlines())


def artifacts(output: Path, limit: int = 300) -> list[str]:
    if not output.exists():
        return []
    result = []
    payload, _ = read_result(output)
    if payload and payload.get('action') == 'train' and isinstance(payload.get('artifacts'), list):
        for item in payload['artifacts']:
            if isinstance(item, dict) and item.get('name') == 'checkpoint' and isinstance(item.get('path'), str):
                result.append(display_path(Path(item['path'])))
    for path in output.rglob('*'):
        if path.is_file():
            try:
                result.append(str(path.relative_to(PROJECT_ROOT)))
            except ValueError:
                result.append(str(path))
            if len(result) >= limit:
                break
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
