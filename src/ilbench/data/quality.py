"""数据集质量检查、版本指纹与采集清单。"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

import numpy as np

from ..config import snapshot
from ..hub import local_path
from .dataset import camera_keys
from .video import video_backend


def fingerprint(root) -> str:
    """对 meta/ 下所有文件做 sha256，用于固定数据版本。"""
    meta = Path(root) / 'meta'
    if not meta.is_dir():
        return ''
    digest = hashlib.sha256()
    for path in sorted(item for item in meta.rglob('*') if item.is_file()):
        digest.update(str(path.relative_to(meta)).encode())
        with path.open('rb') as handle:
            for chunk in iter(lambda: handle.read(1 << 20), b''):
                digest.update(chunk)
    return digest.hexdigest()


def _column(ds, name):
    try:
        values = ds.hf_dataset[name]
    except (KeyError, TypeError, ValueError):
        return None
    try:
        return np.asarray(values, dtype=float)
    except (TypeError, ValueError):
        return None


def _episode_lengths(ds) -> dict[int, int]:
    episodes = list(getattr(ds.meta, 'episodes', None) or [])
    if episodes:
        return {
            int(episode.get('episode_index', index)): int(episode.get('length', 0))
            for index, episode in enumerate(episodes)
        }
    indexes = _column(ds, 'episode_index')
    if indexes is None:
        return {}
    unique, counts = np.unique(indexes.astype(int), return_counts=True)
    return {int(index): int(count) for index, count in zip(unique, counts)}


def _check_videos(ds, episodes: dict[int, int], errors: list[str]) -> None:
    keys = list(getattr(ds.meta, 'video_keys', None) or [])
    if not keys or not episodes:
        return
    root = Path(ds.root)
    for index in sorted(episodes):
        for key in keys:
            try:
                path = root / ds.meta.get_video_file_path(index, key)
            except (KeyError, IndexError) as exc:
                errors.append(f'episode {index} 缺少 {key} 视频索引：{exc}')
                continue
            if not path.is_file():
                errors.append(f'episode {index} 视频不存在：{path}')
            elif path.stat().st_size == 0:
                errors.append(f'episode {index} 视频为空文件：{path}')


def _check_decoding(ds, episodes: dict[int, int], warnings: list[str]) -> None:
    """抽第一段视频解一帧，确认编码可读；缺少解码器时降级为警告。"""
    keys = list(getattr(ds.meta, 'video_keys', None) or [])
    if not keys or not episodes:
        return
    try:
        from lerobot.datasets.video_utils import decode_video_frames
    except ImportError as exc:
        warnings.append(f'未安装视频解码依赖，跳过解码检查：{exc}')
        return
    index = min(episodes)
    for key in keys:
        try:
            path = Path(ds.root) / ds.meta.get_video_file_path(index, key)
            frames = decode_video_frames(path, [0.0], tolerance_s=1e-4, backend=video_backend())
        except Exception as exc:
            warnings.append(f'{key} 第 1 帧解码失败：{exc}')
            continue
        if getattr(frames, 'shape', (0,))[0] == 0:
            warnings.append(f'{key} 第 1 帧解码结果为空')


def report(c, ds) -> dict:
    errors: list[str] = []
    warnings: list[str] = []

    fps = int(getattr(ds, 'fps', 0) or getattr(ds.meta, 'fps', 0) or 0)
    record_fps = int(c.record.fps)
    if fps != record_fps:
        errors.append(f'数据集 fps={fps} 与 record.fps={record_fps} 不一致')

    keys = camera_keys(ds)
    if not keys and c.camera['keys']:
        errors.append('缺少相机 feature：数据集没有 image 或 video 字段')

    episodes = _episode_lengths(ds)
    min_frames = int(c.record.quality.min_episode_frames)
    bad_episodes = sorted(index for index, length in episodes.items() if length < min_frames)
    if not episodes:
        errors.append('数据集中没有 episode')
    if bad_episodes:
        errors.append(
            f'帧数少于 {min_frames} 的 episode: ' + ', '.join(str(index) for index in bad_episodes)
        )

    max_abs = float(c.record.quality.max_action_abs)
    for name in ('action', 'observation.state'):
        values = _column(ds, name)
        if values is None:
            if name == 'action':
                errors.append(f'缺少 {name} 列')
            else:
                warnings.append(f'缺少 {name} 列，跳过数值检查')
            continue
        if not np.isfinite(values).all():
            errors.append(f'{name} 含 NaN 或 Inf')
        elif values.size and float(np.abs(values).max()) > max_abs:
            errors.append(
                f'{name} 绝对值超过 quality.max_action_abs={max_abs}：'
                f'max={float(np.abs(values).max()):.4f}'
            )

    timestamps = _column(ds, 'timestamp')
    indexes = _column(ds, 'episode_index')
    gap_ratio = float(c.record.quality.max_gap_ratio)
    if timestamps is not None and indexes is not None and fps > 0 and timestamps.size > 1:
        expected = 1.0 / fps
        gaps = np.diff(timestamps)
        resets = np.diff(indexes) != 0
        gaps[resets] = expected
        worst = float(gaps.max()) / expected
        if worst > gap_ratio:
            warnings.append(
                f'相邻帧最大时间间隔是 {worst:.2f} 倍标称周期，超过 quality.max_gap_ratio={gap_ratio}'
            )

    _check_videos(ds, episodes, errors)
    _check_decoding(ds, episodes, warnings)

    return {
        'ok': not errors,
        'checked_at': time.time(),
        'root': str(local_path(c.dataset.root)) if c.dataset.root else None,
        'camera_keys': keys,
        'fps': {
            'dataset': fps,
            'record': record_fps,
            'cameras': {
                key.removeprefix('observation.images.'): (ds.features[key].get('info') or {}).get('video.fps', fps)
                for key in keys
            },
        },
        'episodes': {
            'count': len(episodes),
            'lengths': {str(index): length for index, length in sorted(episodes.items())},
            'bad': bad_episodes,
            'min_frames': min_frames,
        },
        'fingerprint': fingerprint(ds.root),
        'errors': errors,
        'warnings': warnings,
    }


def write(c, payload, name: str = 'quality.json') -> Path:
    path = snapshot(c) / name
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2))
    return path


def manifest(c, quality: dict, extra: dict | None = None) -> dict:
    payload = {
        'dataset': {
            'repo_id': c.dataset.repo_id,
            'root': str(local_path(c.dataset.root)) if c.dataset.root else None,
            'fingerprint': quality.get('fingerprint'),
            'episodes': quality.get('episodes', {}).get('count'),
            'camera_keys': quality.get('camera_keys', []),
        },
        'task': {'instruction': c.task.instruction},
        'record': {
            'fps': c.record.fps,
            'episodes': c.record.episodes,
            'episode_time_s': c.record.episode_time_s,
            'reset_time_s': c.record.reset_time_s,
            'resume': bool(c.record.get('resume')),
            'operator': c.record.get('operator') or '',
            'scene': c.record.get('scene') or '',
            'notes': c.record.get('notes') or '',
        },
        'quality': {
            'ok': quality.get('ok'),
            'errors': quality.get('errors', []),
            'warnings': quality.get('warnings', []),
        },
        'created_at': time.time(),
    }
    if extra:
        payload.update(extra)
    return payload
