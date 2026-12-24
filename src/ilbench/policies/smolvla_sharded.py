"""Single-process, two-device SmolVLA training adapter for LeRobot 0.6.0.

Only used from an isolated training subprocess. The native module hierarchy,
optimizer, data loader, training loop and checkpoint format remain unchanged.
"""
import os
from functools import wraps

import torch
from torch import nn


def _cost(module):
    # Weights plus gradients and two Adam moments. Activations are input-dependent.
    return sum(p.numel() * p.element_size() * (4 if p.requires_grad else 1)
               for p in module.parameters())


def _partition(policy, pairs):
    if len(pairs) < 2 or sum(expert is not None for _, expert in pairs) < 2:
        raise ValueError('SmolVLA 双卡分片至少需要两层视觉语言模型和两层动作专家')
    total = _cost(policy)
    tail = 0
    candidates = []
    for index in range(len(pairs) - 1, 0, -1):
        vlm, expert = pairs[index]
        tail += _cost(vlm)
        if expert is not None:
            tail += _cost(expert)
            candidates.append((abs(total - 2 * tail), index))
    return min(candidates)[1]


def _place(policy, second_stage, devices):
    # Move each tensor directly from CPU to its final device before constructing
    # the optimizer. Preserve shared Parameter identity (e.g. tied token weights).
    moved = {}
    for module in policy.modules():
        device = devices[int(module in second_stage)]
        params = module.named_parameters(recurse=False, remove_duplicate=False)
        buffers = module.named_buffers(recurse=False, remove_duplicate=False)
        for name, tensor in [*params, *buffers]:
            if tensor not in moved:
                if tensor.device.type != 'cpu':
                    raise RuntimeError('SmolVLA 分片前必须先在 CPU 加载权重')
                value = tensor.detach().to(device)
                if isinstance(tensor, nn.Parameter):
                    value = nn.Parameter(value, requires_grad=tensor.requires_grad)
                moved[tensor] = device, value
            owner, value = moved[tensor]
            if owner != device:
                raise RuntimeError('SmolVLA 分片边界存在跨卡共享权重')
            setattr(module, name, value)


def _route_attention(core, split, second):
    # LeRobot calls core.forward directly, so a module forward hook cannot
    # intercept it. Copy the full mask and position ids only once per batch.
    forward = core.forward
    metadata = None

    @wraps(forward)
    def routed_forward(*args, **kwargs):
        nonlocal metadata
        try:
            return forward(*args, **kwargs)
        finally:
            metadata = None

    def route(fn):
        @wraps(fn)
        def attention(model_layers, inputs_embeds, layer_idx, position_ids, attention_mask, *args, **kwargs):
            nonlocal metadata
            if layer_idx >= split:
                if metadata is None:
                    metadata = position_ids.to(second), attention_mask.to(second)
                position_ids, attention_mask = metadata
                if layer_idx == split:
                    # LeRobot reads this very list again for both residual adds.
                    for i, hidden in enumerate(inputs_embeds):
                        if hidden is not None:
                            inputs_embeds[i] = hidden.to(second)
            return fn(model_layers, inputs_embeds, layer_idx, position_ids, attention_mask, *args, **kwargs)
        return attention

    core.forward = routed_forward
    core.forward_attn_layer = route(core.forward_attn_layer)
    core.forward_cross_attn_layer = route(core.forward_cross_attn_layer)


def _shard(policy, devices):
    core = policy.model.vlm_with_expert
    models = [core.get_vlm_model().text_model, core.lm_expert]
    pairs = list(zip(*core.get_model_layers(models), strict=True))
    split = _partition(policy, pairs)
    second_stage = {module for pair in pairs[split:] for layer in pair
                    if layer is not None for module in layer.modules()}
    _place(policy, second_stage, devices)
    if torch.device(devices[0]).type == 'cuda' and {p.device for p in policy.parameters() if p.requires_grad} != set(devices):
        raise RuntimeError('SmolVLA 分片失败：两张卡上均需有可训练参数')
    _route_attention(core, split, devices[1])

    def return_to_first(_module, args):
        return (args[0].to(devices[0]),)

    for model in models:
        model.norm.register_forward_pre_hook(return_to_first)
    return split


def _make_policy(factory, cfg, devices, **kwargs):
    if cfg.type != 'smolvla' or cfg.device != 'cuda' or cfg.use_peft or cfg.compile_model:
        raise ValueError('双卡分片仅支持 CUDA SmolVLA，须关闭 PEFT 和模型编译')
    if cfg.push_to_hub:
        raise ValueError('双卡分片仅支持本地保存，请关闭 policy.push_to_hub')
    cfg.device = 'cpu'
    try:
        policy = factory(cfg=cfg, **kwargs)
    finally:
        cfg.device = 'cuda'
    split = _shard(policy, devices)
    print(f'SmolVLA 单进程分片：前 {split} 层在 {devices[0]}，后续层在 {devices[1]}', flush=True)
    return policy


def _train(trainer, cfg, accelerator):
    if (cfg.resume or cfg.peft is not None or cfg.job.is_remote or cfg.is_reward_model_training
            or trainer.parser.get_path_arg('reward_model') or cfg.env is not None
            or cfg.save_checkpoint_to_hub):
        raise ValueError('双卡分片仅支持本地新训练，不支持续训、PEFT、环境评估或上传')
    if accelerator.device_placement:
        raise RuntimeError('Accelerate 自动迁移会破坏模型分片，必须关闭 device_placement')
    factory = trainer.make_policy
    devices = (torch.device('cuda:0'), torch.device('cuda:1'))

    def create(cfg, **kwargs):
        return _make_policy(factory, cfg, devices, **kwargs)

    trainer.make_policy = create
    try:
        trainer.train(cfg, accelerator=accelerator)
    finally:
        trainer.make_policy = factory


def main() -> None:
    import lerobot
    from accelerate import Accelerator, DistributedType
    from lerobot.scripts import lerobot_train as trainer

    if lerobot.__version__ != '0.6.0':
        raise RuntimeError('SmolVLA 双卡分片适配 LeRobot 0.6.0，请核对安装版本')
    if os.getenv('WORLD_SIZE', '1') != '1' or os.getenv('LOCAL_RANK', '-1') != '-1':
        raise RuntimeError('SmolVLA 分片必须使用单进程，不能叠加分布式启动器')
    if not torch.cuda.is_available() or torch.cuda.device_count() != 2:
        raise RuntimeError('SmolVLA 分片需要恰好两张可见 CUDA 卡')

    trainer.register_third_party_plugins()

    @trainer.parser.wrap()
    def run(cfg: trainer.TrainPipelineConfig):
        # Leave model/optimizer placement alone. Native preprocessing moves all
        # observations to cuda:0, including batches from the validation loader.
        accelerator = Accelerator(device_placement=False, step_scheduler_with_optimizer=False)
        if (accelerator.distributed_type != DistributedType.NO or accelerator.num_processes != 1
                or accelerator.device.type != 'cuda' or accelerator.device.index not in (0, None)):
            raise RuntimeError('SmolVLA 分片需要单进程 CUDA，主设备为第一张可见卡')
        _train(trainer, cfg, accelerator)

    run()


if __name__ == '__main__':
    main()
