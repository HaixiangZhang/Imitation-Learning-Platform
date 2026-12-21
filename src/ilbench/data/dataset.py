import json
import operator
import random

from ..hub import disable, local_path
from .video import video_backend


def camera_keys(ds, sample: dict | None = None) -> list[str]:
    """遵循 LeRobot 的视觉字段定义，保留元数据顺序和原始相机名。"""
    features = getattr(ds, 'features', None)
    if features is None:
        return [key for key in sample or {} if key.startswith('observation.images.')]
    return [key for key, feature in features.items() if feature.get('dtype') in ('image', 'video')]


def dataset(c, episodes=None):
    disable(c)
    from lerobot.datasets.lerobot_dataset import LeRobotDataset

    kw = {'root': str(local_path(c.dataset.root))} if c.dataset.root else {}
    if episodes is not None:
        kw['episodes'] = episodes
    return LeRobotDataset(c.dataset.repo_id, video_backend=video_backend(), **kw)


def validate_split(parts: dict, ids: set[int]) -> None:
    """每个 episode 必须恰好属于一个分组，拒绝可与整数相等的布尔值和浮点数。"""
    groups = ('train', 'val', 'test')
    if not isinstance(parts, dict) or set(parts) != set(groups):
        raise ValueError('invalid split manifest: 需要 train、val、test 三组')
    seen = set()
    for group in groups:
        values = parts[group]
        if not isinstance(values, list) or not values:
            raise ValueError(f'invalid split manifest: {group} 应为非空列表')
        for value in values:
            if type(value) is not int or value < 0 or value in seen:
                raise ValueError(f'invalid split manifest: {group} 包含非法或重复的 episode ID')
            seen.add(value)
    if seen != ids:
        raise ValueError('invalid split manifest: episode ID 与数据集不一致')


def split(ds, c) -> dict[str, list[int]]:
    ids = set()
    for value in ds.hf_dataset['episode_index']:
        try:
            episode = operator.index(value)
        except TypeError as exc:
            raise ValueError('episode_index 必须为非负整数') from exc
        if episode < 0 or isinstance(value, bool) or str(getattr(value, 'dtype', '')) in ('bool', 'torch.bool'):
            raise ValueError('episode_index 必须为非负整数')
        ids.add(episode)
    if c.dataset.split_file:
        try:
            parts = json.loads(local_path(c.dataset.split_file).read_text())
        except (OSError, ValueError) as exc:
            raise ValueError('invalid split manifest: 无法读取数据划分文件') from exc
        validate_split(parts, ids)
        return parts

    ordered = sorted(ids)
    random.Random(c.seed).shuffle(ordered)
    a = int(len(ids) * c.dataset.train_fraction)
    b = a + int(len(ids) * c.dataset.val_fraction)
    if not 0 < a < b < len(ids):
        raise ValueError('not enough episodes for split')
    return dict(train=ordered[:a], val=ordered[a:b], test=ordered[b:])
