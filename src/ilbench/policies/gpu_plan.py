"""单机训练按启动时的空闲显存选择当前进程可见的 CUDA 设备。"""
from ..config import Config


def plan_gpus(c: Config) -> list[int]:
    """返回逻辑卡号，按空闲显存降序、卡号升序排列。空列表沿用单设备流程。"""
    count = c.train.get('gpu_count', 1)
    if type(count) is not int or count < 1:
        raise ValueError('train.gpu_count 必须是正整数')
    if count == 1:
        return []
    if c.train.device != 'cuda':
        raise ValueError('多卡训练需要 train.device=cuda')
    batch = c.train.batch_size
    if type(batch) is not int or batch < count or batch % count:
        raise ValueError('全局 train.batch_size 必须是正整数且能被 train.gpu_count 整除')

    import torch

    if not torch.cuda.is_available():
        raise RuntimeError('多卡训练需要可用的 CUDA，请检查驱动和 PyTorch 环境')
    free = {}
    for index in range(torch.cuda.device_count()):
        try:
            available, _ = torch.cuda.mem_get_info(index)
        except RuntimeError:
            # 占用独占设备或设备异常时，不将不可读取显存的卡分配给训练。
            continue
        if available > 0:
            free[index] = available
    if len(free) < count:
        raise RuntimeError(f'请求 {count} 张 GPU，但仅有 {len(free)} 张可用，请检查设备可见性和空闲显存')
    return sorted(free, key=lambda i: (-free[i], i))[:count]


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
