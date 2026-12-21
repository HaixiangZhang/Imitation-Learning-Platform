"""Avoid loading PyTorch just to rediscover an unavailable device."""
import os
import sys
from pathlib import Path


def cuda_possible() -> bool:
    if os.environ.get('CUDA_VISIBLE_DEVICES') in ('', '-1'):
        return False
    # NVIDIA, ROCm and WSL use distinct device nodes. Let PyTorch decide elsewhere.
    return sys.platform != 'linux' or any(
        Path(node).exists() for node in ('/dev/nvidiactl', '/dev/kfd', '/dev/dxg')
    )
