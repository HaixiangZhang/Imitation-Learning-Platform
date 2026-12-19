"""选择 LeRobot 的读取后端，不改变录制编码器或采集设备配置。"""

from functools import lru_cache


@lru_cache(maxsize=1)
def video_backend() -> str:
    """安装了 TorchCodec 的机器也可能无法加载其 PyTorch 或 FFmpeg 动态库。"""
    try:
        from torchcodec.decoders import VideoDecoder  # noqa: F401
    except (ImportError, OSError, RuntimeError, AttributeError):
        return 'pyav'
    return 'torchcodec'
