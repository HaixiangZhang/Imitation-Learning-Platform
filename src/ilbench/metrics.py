"""作业详情、日志事件和训练摘要共用同一份指标读取规则。"""
import json
from collections.abc import Iterable
from pathlib import Path


def parse_metrics(lines: Iterable[str | bytes]) -> list[dict]:
    """跳过未写完、非对象或不能安全传输为 JSON 的行，保留原顺序。"""
    rows = []
    for line in lines:
        try:
            row = json.loads(line)
            if not isinstance(row, dict):
                continue
            # loads 接受 NaN、Infinity，超大指数也能变成 inf；这些值不能用于 HTTP 响应。
            json.dumps(row, allow_nan=False, ensure_ascii=False).encode('utf-8')
        except (ValueError, RecursionError):
            continue
        rows.append(row)
    return rows


def read_metrics(output: Path) -> list[dict]:
    """读取指定作业或模型目录的指标文件，不跟随文件链接。"""
    path = output / 'metrics.jsonl'
    if path.is_symlink() or not path.is_file():
        return []
    try:
        with path.open('rb') as lines:
            return parse_metrics(lines)
    except FileNotFoundError:
        return []
