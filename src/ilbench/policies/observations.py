"""实体设备与远程服务共用的策略输入转换。"""
import numpy as np


def camera_aliases(keys, policy_fn) -> dict:
    actual = list(keys)
    expected = list(getattr(policy_fn, 'camera_keys', actual))
    if set(expected) <= set(actual):
        return {}
    if len(expected) == len(actual) == 1:
        return {actual[0]: expected[0]}
    raise ValueError(f'模型相机键 {expected} 与设备 {actual} 不匹配，请核对相机绑定')


def policy_inputs(observation, config, aliases=None):
    """与 LeRobotDataset 一致，RGB HWC uint8 转 CHW float32。"""
    import torch

    batch = {'observation.state': torch.tensor(observation['state'], dtype=torch.float32),
             'task': config.task.instruction}
    for key, frame in observation['images'].items():
        frame = np.asarray(frame)
        if frame.dtype != np.uint8 or frame.ndim != 3 or frame.shape[-1] != 3 or not frame.size:
            raise ValueError(f'{key} 需要 RGB uint8 图像')
        # float() 创建独立张量，常规 RGB 帧无需另拷贝 uint8 缓冲。
        if not frame.flags.writeable or any(stride < 0 for stride in frame.strides):
            frame = frame.copy()
        batch[(aliases or {}).get(key, key)] = torch.from_numpy(frame).permute(2, 0, 1).float().div_(255)
    return batch
