"""Small offline policies, without any pretrained weights or datasets."""
import os
from copy import deepcopy
from types import SimpleNamespace

import pytest
import torch
from torch import nn

from ilbench.policies import smolvla_sharded as sharded


class TinyCore(nn.Module):
    def get_vlm_model(self):
        return self.vlm.model

    def get_model_layers(self, models):
        return [model.layers for model in models]

    def forward_attn_layer(self, layers, inputs, index, positions, mask):
        return [layers[i][index](value) for i, value in enumerate(inputs)]

    def forward_cross_attn_layer(self, layers, inputs, index, positions, mask):
        return [layers[i][index](value + inputs[1 - i].mean(dim=1, keepdim=True))
                for i, value in enumerate(inputs)]

    def forward(self, inputs_embeds, position_ids, attention_mask, **kwargs):
        models = [self.get_vlm_model().text_model, self.lm_expert]
        layers = self.get_model_layers(models)
        for index in range(self.num_vlm_layers):
            fn = self.forward_attn_layer if index % 2 == 0 else self.forward_cross_attn_layer
            outputs = fn(layers, inputs_embeds, index, position_ids, attention_mask)
            inputs_embeds = [x + y for x, y in zip(inputs_embeds, outputs)]
        return [model.norm(x) for model, x in zip(models, inputs_embeds)], None


def _decoder():
    layer = nn.Module()
    layer.self_attn = nn.Module()
    layer.self_attn.head_dim = 4
    for name in ('q_proj', 'k_proj', 'v_proj', 'o_proj'):
        setattr(layer.self_attn, name, nn.Linear(4, 4))
    layer.input_layernorm = nn.LayerNorm(4)
    layer.post_attention_layernorm = nn.LayerNorm(4)
    layer.mlp = nn.Linear(4, 4)
    return layer


def _policy(real=False):
    if real:
        module = pytest.importorskip('lerobot.policies.smolvla.smolvlm_with_expert')
        cls = module.SmolVLMWithExpertModel
        core = cls.__new__(cls)
        nn.Module.__init__(core)  # bypass all model/tokenizer downloads
    else:
        core = TinyCore()
    core.vlm = nn.Module()
    core.vlm.config = SimpleNamespace(text_config=SimpleNamespace(head_dim=4))
    core.vlm.model = nn.Module()
    core.vlm.model.text_model = nn.Module()
    core.lm_expert = nn.Module()
    core.num_vlm_layers = core.num_expert_layers = 4
    core.self_attn_every_n_layers = 2
    core.num_attention_heads = core.num_key_value_heads = 1
    core.attention_mode = 'cross_attn'
    for model in (core.vlm.model.text_model, core.lm_expert):
        model.layers = nn.ModuleList(_decoder() if real else nn.Linear(4, 4) for _ in range(4))
        model.norm = nn.LayerNorm(4)
    policy = nn.Module()
    policy.model = nn.Module()
    policy.model.vlm_with_expert = core
    policy.head = nn.Linear(4, 1)
    policy.register_buffer('scale', torch.ones(1))
    return policy


def _loss(policy, device):
    outputs, _ = policy.model.vlm_with_expert.forward(
        inputs_embeds=[torch.ones(1, 3, 4, device=device), torch.ones(1, 2, 4, device=device)],
        position_ids=torch.arange(5, device=device)[None, :],
        attention_mask=torch.ones(1, 5, 5, dtype=torch.bool, device=device),
        use_cache=False, fill_kv_cache=False,
    )
    return (policy.head(outputs[1]) * policy.scale).square().mean()


@pytest.mark.parametrize('real', [False, True])
def test_single_example_gradients_and_ordinary_checkpoint(real):
    reference = _policy(real)
    policy = deepcopy(reference)
    cfg = SimpleNamespace(type='smolvla', device='cuda', use_peft=False, compile_model=False, push_to_hub=False)

    def factory(cfg):
        assert cfg.device == 'cpu'
        return policy

    # Indexed CPU destinations exercise the differentiable tensor copies on CPU.
    sharded._make_policy(factory, cfg, ('cpu:0', 'cpu:1'))
    assert cfg.device == 'cuda'
    loss = _loss(policy, 'cpu')
    expected = _loss(reference, 'cpu')
    torch.testing.assert_close(loss, expected)
    loss.backward()
    expected.backward()
    for name, param in policy.named_parameters():
        torch.testing.assert_close(param.grad, reference.get_parameter(name).grad)
    expert = policy.model.vlm_with_expert.lm_expert
    for layer in (expert.layers[0], expert.layers[-1]):
        assert any(p.grad is not None and p.grad.abs().sum() > 0 for p in layer.parameters())
    torch.optim.AdamW(policy.parameters()).step()
    reference.load_state_dict(policy.state_dict(), strict=True)
    torch.testing.assert_close(_loss(policy, 'cpu'), _loss(reference, 'cpu'))


def test_preserves_tied_parameters_and_rejects_cross_stage_aliases():
    policy = _policy()
    policy.other_head = nn.Linear(4, 1)
    policy.other_head.weight = policy.head.weight
    sharded._place(policy, set(), ('cpu:0', 'cpu:1'))
    assert policy.head.weight is policy.other_head.weight
    with pytest.raises(RuntimeError, match='共享'):
        sharded._place(policy, {policy.other_head}, ('cpu:0', 'cpu:1'))


def test_invalid_or_unsupported_config_cannot_fall_back():
    with pytest.raises(ValueError, match='至少'):
        sharded._partition(_policy(), [(nn.Linear(4, 4), nn.Linear(4, 4))])
    with pytest.raises(ValueError, match='续训'):
        sharded._train(None, SimpleNamespace(resume=True), None)
    cfg = SimpleNamespace(type='smolvla', device='cuda', use_peft=False, compile_model=True, push_to_hub=False)
    with pytest.raises(ValueError, match='编译'):
        sharded._make_policy(None, cfg, None)
    cfg.compile_model = False

    def fail(cfg):
        assert cfg.device == 'cpu'
        raise RuntimeError('load failed')

    with pytest.raises(RuntimeError, match='load failed'):
        sharded._make_policy(fail, cfg, None)
    assert cfg.device == 'cuda'


def test_trainer_hook_restored_on_failure():
    cfg = SimpleNamespace(resume=False, peft=None, job=SimpleNamespace(is_remote=False),
                          is_reward_model_training=False, env=None, save_checkpoint_to_hub=False)
    factory = object()

    def train(config, accelerator):
        assert config is cfg and not accelerator.device_placement
        assert trainer.make_policy is not factory
        raise RuntimeError('training failed')

    trainer = SimpleNamespace(make_policy=factory, train=train, parser=SimpleNamespace(get_path_arg=lambda _: None))
    with pytest.raises(RuntimeError, match='device_placement'):
        sharded._train(trainer, cfg, SimpleNamespace(device_placement=True))
    with pytest.raises(RuntimeError, match='training failed'):
        sharded._train(trainer, cfg, SimpleNamespace(device_placement=False))
    assert trainer.make_policy is factory


@pytest.mark.skipif(os.getenv('ILBENCH_TEST_DUAL_CUDA') != '1', reason='需要明确启用双卡测试')
def test_two_cuda_forward_backward_and_cpu_reload():
    assert torch.cuda.device_count() == 2
    policy = _policy(real=True)
    devices = (torch.device('cuda:0'), torch.device('cuda:1'))
    split = sharded._shard(policy, devices)
    core = policy.model.vlm_with_expert
    for model in (core.vlm.model.text_model, core.lm_expert):
        for index, layer in enumerate(model.layers):
            assert all(p.device == devices[int(index >= split)] for p in layer.parameters())
    from accelerate import Accelerator

    accelerator = Accelerator(device_placement=False, step_scheduler_with_optimizer=False)
    policy, optimizer = accelerator.prepare(policy, torch.optim.AdamW(policy.parameters()))
    loss = _loss(policy, devices[0])
    assert loss.device == devices[0]
    accelerator.backward(loss)
    assert {p.grad.device for p in policy.parameters() if p.grad is not None} == set(devices)
    accelerator.clip_grad_norm_(policy.parameters(), 1.0)
    optimizer.step()
    restored = _policy(real=True)
    restored.load_state_dict(policy.state_dict(), strict=True)
    torch.testing.assert_close(_loss(restored, 'cpu'), _loss(policy, devices[0]).cpu(), atol=1e-4, rtol=1e-4)
