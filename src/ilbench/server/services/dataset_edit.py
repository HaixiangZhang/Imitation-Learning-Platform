"""对单个本地数据集做修复或删除指定轨迹，始终另存为新目录。"""

import hashlib
from pathlib import Path

from ...data.drop_episode import drop_episode
from ...data.episode_video import check_edit, repair_dataset
from ...paths import display_path
from .dataset_merge import DatasetConflict, check_output, local_path, save_dataset, snapshot


def prepare_edit(project: Path, data: Path, source: str, operation: str,
                 episode: int | None = None, output: str = '', revision: str | None = None) -> dict:
    """检查源数据、操作和输出。仅凭与当前状态匹配的预检版本执行。"""
    if operation == 'delete':
        if type(episode) is not int or episode < 1:
            raise ValueError('请选择要删除的轨迹，编号从 1 开始')
        suffix = f'_without_{episode}'
    elif operation == 'repair' and episode is None:
        suffix = '_repaired'
    else:
        raise ValueError('操作无效，修复无需指定轨迹编号')

    root = local_path(project, source)
    if not root.is_dir():
        raise ValueError('请选择已有数据集目录')
    output = output or root.name + suffix
    target = local_path(data / 'recordings' if Path(output).name == output else project, output)
    version, size = snapshot((root,), target)
    token = hashlib.sha256(f'{version}:{operation}:{episode}'.encode()).hexdigest()
    if revision is not None and revision != token:
        raise DatasetConflict('数据集、操作或输出路径已变化，请重新检查')

    summary = check_edit(root, operation, episode)
    # 保留源数据的诊断信息，避免同名目录等输出冲突遮蔽问题。
    if summary['status'] == 'ready':
        try:
            if target.is_relative_to(root):
                raise ValueError('输出目录不能位于源数据集内')
            check_output(data, target, size)
        except (ValueError, OSError) as exc:
            if isinstance(exc, FileExistsError):
                reason = '输出目录已存在，请选择新路径'
            elif isinstance(exc, OSError):
                reason = '输出目录不可用，请检查权限及磁盘空间'
            else:
                reason = str(exc)
            summary = dict(summary, status='blocked', issues=[*summary['issues'], reason])

    report = dict(source=display_path(root, project), operation=operation, episode=episode,
                  output=display_path(target, project), revision=token, **summary)
    if revision is None:
        return report
    if summary['status'] != 'ready':
        raise DatasetConflict('，'.join(summary['issues']) or '预检未通过或无需修复')

    def write(destination: Path) -> None:
        if episode is None:
            repair_dataset(root, destination)
        else:
            drop_episode(root, destination, episode)

    save_dataset(data, (root,), target, version, summary, write)
    return report
