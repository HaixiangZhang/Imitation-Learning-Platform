"""仅在本项目采集进程内补齐 LeRobot 非流式视频的重录清理。"""

from contextlib import ExitStack
from functools import wraps
import os
from pathlib import Path
import stat
from types import ModuleType


def _discard_frames(root: Path, camera: str, episode: int, frames: list[str]) -> None:
    if not camera or camera in ('.', '..') or '/' in camera or '\\' in camera:
        raise ValueError('视频字段名称无效，停止重录')
    # 只处理本轮缓冲区登记的帧。按层固定目录，避免递归删除和跟随链接。
    folder = root / 'images' / camera / f'episode-{episode:06d}'
    with ExitStack() as stack:
        fd = None
        try:
            for part in folder.absolute().parts:
                if part == '..':
                    raise ValueError('临时视频路径包含上级目录，停止重录')
                fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                stack.callback(os.close, fd)
        except FileNotFoundError:
            return  # SDK 已清理
        for index, item in enumerate(frames):
            path = Path(item)
            if path.parent != folder or path.name not in (f'frame-{index:06d}.png', f'frame-{index:06d}.tiff'):
                raise ValueError('临时视频帧路径与当前轨迹不符，停止重录')
            try:
                mode = os.stat(path.name, dir_fd=fd, follow_symlinks=False).st_mode
                if not stat.S_ISREG(mode):
                    raise ValueError('临时视频帧不是普通文件，停止重录')
                os.unlink(path.name, dir_fd=fd)
            except FileNotFoundError:
                continue


def run_record(module: ModuleType) -> None:
    # 只拦截录制脚本主动丢弃轨迹的入口。保存成功后的 writer.clear_episode_buffer
    # 仍由 SDK 管理，以保留批量编码所需的已录制图片。
    dataset = module.LeRobotDataset
    original = dataset.clear_episode_buffer

    @wraps(original)
    def discard(self, delete_images=True):
        writer = getattr(self, 'writer', None)
        if not delete_images or writer is None or writer._streaming_encoder is not None:
            return original(self, delete_images)
        buffer = writer.episode_buffer
        episode = buffer['episode_index']
        if type(episode) is not int or episode < 0 or episode != self.meta.total_episodes:
            raise ValueError('无法确认当前未保存的轨迹编号，停止重录')
        pending = {key: list(buffer[key]) for key in self.meta.video_keys if buffer[key]}
        # 原方法等待异步图片写入结束并重置缓冲区，但仅删除 image_keys。
        original(self, delete_images)
        for camera, frames in pending.items():
            _discard_frames(Path(self.root), camera, episode, frames)

    dataset.clear_episode_buffer = discard
    try:
        module.main()
    finally:
        dataset.clear_episode_buffer = original


if __name__ == '__main__':
    from lerobot.scripts import lerobot_record

    run_record(lerobot_record)
