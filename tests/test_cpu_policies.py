import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from ilbench.config import load
from ilbench.policies import native
from ilbench.policies.registry import load_plugin


@pytest.mark.parametrize('policy', ['bc', 'act', 'smolvla', 'pi05', 'groot_n15'])
def test_cpu_default_and_explicit_cuda(policy):
    config = load(['policy=' + policy])
    assert config.train.device == config.inference.device == 'cpu'
    explicit = load(['policy=' + policy, 'train.device=cuda', 'inference.device=cuda'])
    assert explicit.train.device == explicit.inference.device == 'cuda'


@pytest.mark.parametrize('policy', ['act', 'smolvla', 'pi05', 'groot_n15'])
def test_native_training_and_inference_cpu_contract(policy, tmp_path, monkeypatch):
    """Exercise adapter contracts without downloading any weights or importing LeRobot."""
    torch = pytest.importorskip('torch')
    config = load(['policy=' + policy, f'inference.checkpoint={tmp_path}'])
    monkeypatch.setattr(native, 'video_backend', lambda: 'pyav')
    args = native.train_args(config, tmp_path, {'train': [1, 2]}, [])
    assert '--policy.device=cpu' in args and '--policy.push_to_hub=false' in args
    cfg = SimpleNamespace(type=config.policy.native_type, device='cuda', input_features={})
    reader = Mock()
    reader.from_pretrained.return_value = cfg
    model = Mock()
    model.to.return_value.eval.return_value = model
    model.select_action.return_value = torch.ones((1, 7))
    factory = Mock()
    factory.get_policy_class.return_value.from_pretrained.return_value = model
    factory.make_pre_post_processors.return_value = (lambda x: x, lambda x: x)
    monkeypatch.setitem(sys.modules, 'lerobot.configs.policies', SimpleNamespace(PreTrainedConfig=reader))
    monkeypatch.setitem(sys.modules, 'lerobot.policies.factory', factory)
    monkeypatch.setattr(native, 'require', lambda *args: None)
    monkeypatch.setattr(native.hub, 'disable', lambda c: None)
    plugin = load_plugin(config)
    runtime = plugin.runtime(config)
    assert runtime({'task': 'demo'}).tolist() == [1.] * 7
    model.to.assert_called_once_with('cpu')
    overrides = factory.make_pre_post_processors.call_args.kwargs['preprocessor_overrides']
    assert overrides['device_processor']['device'] == 'cpu'
    cfg.type = 'incompatible'
    with pytest.raises(ValueError, match='策略类型'):
        plugin.runtime(config)
    factory.get_policy_class.assert_called_once()
