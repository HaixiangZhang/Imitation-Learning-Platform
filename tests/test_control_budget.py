"""本地 CPU 推理在使能前用只读连接试算，控制循环仍逐步校验动作时效。"""
from types import SimpleNamespace

import numpy as np
import pytest

from ilbench.config import load
from ilbench.policies.observations import policy_inputs
from ilbench.runtime import rollout as control

torch = pytest.importorskip('torch')


@pytest.fixture
def rig(tmp_path, monkeypatch):
    config = load([f'logging.output={tmp_path}', 'inference.device=cpu'])
    names = tuple(f'joint_{i}' for i in range(len(config.safety.lower)))
    events = []
    clock = SimpleNamespace(now=0., perf_counter=control.time.perf_counter)
    clock.monotonic = lambda: clock.now

    def connect(config, *, read_only):
        events.append(('open', read_only))
        sample = {f'{key}.pos': 0. for key in names}
        for key in config.camera['keys']:
            sample[key.removeprefix('observation.images.')] = np.zeros((8, 8, 3), dtype=np.uint8)
        return SimpleNamespace(
            get_observation=lambda: sample,
            disconnect=lambda: events.append('close'),
            send_action=lambda action: events.append(('send', list(action.values()))),
        )

    monkeypatch.setattr(control, 'time', clock)
    monkeypatch.setattr(control, '_joint_names', lambda: names)
    monkeypatch.setattr(control, '_open_arm', connect)
    return config, events, clock


@pytest.mark.parametrize('slow_frame', [1, 2])
def test_over_budget_before_enable_or_before_send(rig, slow_frame):
    config, events, clock = rig
    calls = 0

    def predict(inputs):
        nonlocal calls
        calls += 1
        if calls == slow_frame:
            clock.now += config.safety.max_action_age_s + .01
        return np.zeros(len(inputs['observation.state']))

    predict.reset = lambda: events.append('reset')
    with pytest.raises(TimeoutError, match='CPU.*拒绝使能' if slow_frame == 1 else '过期'):
        control.rollout(predict, config, steps=1, local=True, execute=True, confirm=True)
    expected = [('open', True), 'close', 'reset']
    if slow_frame == 2:
        expected += [('open', False), 'close']
    assert events == expected


def test_discard_probe_action_and_clear_queue_before_enable(rig):
    config, events, _ = rig
    queued = []

    def predict(inputs):
        assert not queued
        queued.append('pending')
        return np.full(len(inputs['observation.state']), .03 if 'reset' in events else .08)

    def reset():
        events.append('reset')
        queued.clear()

    predict.reset = reset
    report = control.rollout(predict, config, steps=1, local=True, execute=True, confirm=True)
    action = [.03] * len(config.safety.lower)
    assert events == [('open', True), 'close', 'reset', ('open', False), ('send', action), 'close']
    assert report['actions'] == [action]
    assert len(report['latencies']) == 1


@pytest.mark.parametrize('layout', ['regular', 'negative', 'readonly'])
def test_rgb_conversion_keeps_source_unchanged(layout, monkeypatch):
    frame = np.arange(24, dtype=np.uint8).reshape(2, 4, 3)
    if layout == 'negative':
        frame = frame[:, ::-1]
    if layout == 'readonly':
        frame.flags.writeable = False
    before = frame.copy()
    from_numpy = torch.from_numpy

    def convert(array):
        assert np.shares_memory(array, frame) == (layout == 'regular')
        assert array.flags.writeable and min(array.strides) >= 0
        return from_numpy(array)

    monkeypatch.setattr(torch, 'from_numpy', convert)
    batch = policy_inputs({'state': [0.], 'images': {'camera': frame}}, load([]))
    image = batch['camera']
    assert image.dtype == torch.float32
    np.testing.assert_allclose(image.numpy(), before.transpose(2, 0, 1) / 255)
    image.zero_()
    np.testing.assert_array_equal(frame, before)
