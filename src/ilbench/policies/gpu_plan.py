"""单机训练按启动时的空闲显存选择当前进程可见的 CUDA 设备。"""
from ..config import Config
from ..config.validation import validate_training


def plan_gpus(c: Config) -> list[int]:
    """返回逻辑卡号，按空闲显存降序、卡号升序排列。空列表沿用单设备流程。"""
    validate_training(c)
    count = c.train.get('gpu_count', 1)
    if count == 1:
        return []

    import torch

    if not torch.cuda.is_available():
        raise RuntimeError('多卡训练需要可用的 CUDA，请检查驱动和 PyTorch 环境')
    free = [i for i, available, _ in gpu_memory(torch.cuda) if available > 0]
    if len(free) < count:
        raise RuntimeError(f'请求 {count} 张 GPU，但仅有 {len(free)} 张可用，请检查设备可见性和空闲显存')
    return free[:count]


def gpu_memory(cuda) -> list[tuple[int, int, int]]:
    """建议和启动共用逻辑卡排序。按字节排序，避免整 MiB 舍入改变同名卡顺序。"""
    cards = []
    for index in range(cuda.device_count()):
        try:
            free, total = cuda.mem_get_info(index)
        except (RuntimeError, OSError, AssertionError):
            continue
        cards.append((index, free, total))
    return sorted(cards, key=lambda card: (-card[1], card[0]))


def visible_devices(indices: list[int], env: dict[str, str]) -> str:
    """把逻辑卡号还原为父进程的 CUDA 标识，保留容器限制及 UUID。"""
    mask = env.get('CUDA_VISIBLE_DEVICES')
    if mask is None:
        return ','.join(map(str, indices))
    devices = [item.strip() for item in mask.split(',')]
    if any(i >= len(devices) or not devices[i] for i in indices):
        raise RuntimeError('CUDA_VISIBLE_DEVICES 与可见 GPU 不一致，请检查训练环境')
    selected = [devices[i] for i in indices]
    if len(set(selected)) != len(selected):
        raise RuntimeError('CUDA_VISIBLE_DEVICES 中存在重复设备，请检查训练环境')
    return ','.join(selected)
