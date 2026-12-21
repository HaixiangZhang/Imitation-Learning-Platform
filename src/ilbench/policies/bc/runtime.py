import pickle

import torch

from ...hub import local_path
from .model import BC


def load_checkpoint(path, device: str) -> dict:
    """推理兼容仅含 dims 与 weights 的 BC 权重，续训字段另行校验。"""
    try:
        checkpoint = torch.load(local_path(path), map_location=device, weights_only=True)
    except (EOFError, pickle.UnpicklingError, RuntimeError, OSError) as exc:
        raise ValueError('无法读取 BC checkpoint，请核对文件完整性与加载设备') from exc
    dims = checkpoint.get('dims') if isinstance(checkpoint, dict) else None
    if (not isinstance(dims, (tuple, list)) or len(dims) != 3
            or any(type(n) is not int or n <= 0 for n in dims[:2])
            or not isinstance(dims[2], (tuple, list))
            or any(not isinstance(key, str) or not key for key in dims[2])
            or len(set(dims[2])) != len(dims[2])):
        raise ValueError('BC checkpoint 维度或相机列表无效')
    weights = checkpoint.get('weights')
    if not isinstance(weights, dict) or not weights:
        raise ValueError('BC checkpoint 缺少权重')
    if any(not torch.is_tensor(v) or not torch.isfinite(v).all() for v in weights.values()):
        raise ValueError('BC checkpoint 权重无效或包含非有限值')
    checkpoint['dims'] = (*dims[:2], list(dims[2]))
    return checkpoint


def load_runtime(c):
    checkpoint = load_checkpoint(c.inference.checkpoint, c.inference.device)
    model = BC(*checkpoint['dims']).to(c.inference.device)
    model.load_state_dict(checkpoint['weights'])
    model.eval()

    def predict(observation):
        with torch.inference_mode():
            batch = {
                key: torch.as_tensor(observation[key], device=c.inference.device).unsqueeze(0)
                for key in ['observation.state', *model.cameras]
            }
            return model(batch)[0].cpu().numpy()

    predict.camera_keys = tuple(model.cameras)
    return predict
