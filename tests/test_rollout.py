import base64
import io
import json
import urllib.error
import urllib.request
from types import SimpleNamespace

import pytest

from ilbench.config import load
from ilbench.runtime import rollout as rollout_module
from ilbench.runtime.rollout import rollout

from conftest import camera_key, camera_name

JOINTS = ('joint_1', 'joint_2', 'joint_3', 'joint_4', 'joint_5', 'joint_6', 'gripper')
FRAME = b'\xff\xd8\xff\xd9'


class FakeArm:
    def __init__(self, state=None):
        self.state = list(state or [0.0] * len(JOINTS))
        self.frame = FRAME
        self.sent = []
        self.disconnected = False

    def get_observation(self):
        observation = {f'{name}.pos': value for name, value in zip(JOINTS, self.state)}
        observation[camera_name()] = self.frame
        return observation

    def send_action(self, action):
        self.sent.append(action)
        self.state = [action[f'{name}.pos'] for name in JOINTS]
        return action

    def disconnect(self):
        self.disconnected = True


@pytest.fixture
def arm(monkeypatch):
    fake = FakeArm()
    opened = []

    def open_arm(config, *, read_only):
        opened.append(read_only)
        return fake

    monkeypatch.setattr(rollout_module, '_open_arm', open_arm)
    monkeypatch.setattr(rollout_module, '_joint_names', lambda: JOINTS)
    fake.opened = opened
    return fake


@pytest.fixture(params=[False, True], ids=['remote', 'local'])
def local(request, arm):
    if request.param:
        pytest.importorskip('torch')
        import numpy as np
        arm.frame = np.zeros((8, 8, 3), dtype=np.uint8)
    return request.param


def config_for(tmp_path):
    return load([f'logging.output={tmp_path}', 'inference.max_steps=2'])


def test_dry_run_records_actions_without_sending(tmp_path, arm):
    config = config_for(tmp_path)
    seen = []

    def policy(observations):
        seen.append(observations)
        return [0.05] * len(JOINTS)

    report = rollout(policy, config, steps=2)

    assert arm.opened == [True]
    assert report['executed'] is False
    assert report['steps'] == 2
    assert len(report['latencies']) == 2
    assert arm.sent == []
    assert arm.disconnected is True
    assert seen[0]['state'] == [0.0] * len(JOINTS)
    assert seen[0]['images'] == {
        camera_key(): base64.b64encode(FRAME).decode('ascii')
    }
    written = json.loads((tmp_path / 'predictions.json').read_text())
    assert written['steps'] == 2
    assert written['executed'] is False
    assert written['actions'] == report['actions']


def test_execute_requires_explicit_confirm(tmp_path, arm, local):
    config = config_for(tmp_path)

    with pytest.raises(ValueError, match='confirm'):
        rollout(lambda observations: [0.0] * len(JOINTS), config, steps=1, execute=True, local=local)

    assert arm.opened == []
    assert not (tmp_path / 'predictions.json').exists()


def test_execute_clips_actions_to_safety_limits(tmp_path, arm, local):
    config = config_for(tmp_path)

    report = rollout(
        lambda observations: [99.0] * len(JOINTS),
        config,
        steps=2,
        execute=True,
        confirm=True,
        local=local,
    )

    assert arm.opened == ([True, False] if local else [False])
    assert report['executed'] is True
    assert len(arm.sent) == 2
    assert arm.disconnected
    # safety.max_delta=0.1：即使策略输出 99，单步也只能走 0.1。
    assert report['actions'][0] == pytest.approx([0.1] * len(JOINTS))
    assert arm.sent[0]['joint_1.pos'] == pytest.approx(0.1)
    assert arm.sent[0]['gripper.pos'] == pytest.approx(0.1)
    assert json.loads((tmp_path / 'predictions.json').read_text())['executed'] is True


def test_policy_output_must_match_action_dimension(tmp_path, arm):
    config = config_for(tmp_path)

    with pytest.raises(ValueError, match='策略输出'):
        rollout(lambda observations: [0.0, 0.0], config, steps=1)

def test_single_observation_is_read_only_and_always_released(tmp_path, arm):
    config = config_for(tmp_path)
    assert rollout_module.read_observation(config)['state'] == arm.state
    assert arm.opened == [True]
    assert arm.disconnected and not arm.sent
    arm.disconnected = False
    config.remote['image_keys'] = ['observation.images.missing']
    with pytest.raises(ValueError, match='missing'):
        rollout_module.read_observation(config)
    assert arm.disconnected

def test_clipped_boundary_passes_driver_safety_check(tmp_path):
    import numpy as np
    from ilbench.runtime.safety import Safety

    safety = Safety(config_for(tmp_path).safety)
    current = np.full(7, 0.2)
    clipped = rollout_module._clip(np.full(7, 0.9), current, safety)
    safety.check(clipped, current)
    with pytest.raises(ValueError, match='unsafe action'):
        safety.check(clipped + 1e-6, current)


def test_local_bc_live_preview_and_execute(tmp_path, arm):
    torch = pytest.importorskip('torch')
    import numpy as np
    from ilbench.inference import run
    from ilbench.policies.bc.model import BC

    dims = (7, 7, ['observation.images.training_camera'])
    model = BC(*dims)
    with torch.no_grad():
        for p in model.parameters():
            p.zero_()
        model.head[-1].bias.fill_(0.04)
    path = tmp_path / 'local.pt'
    torch.save({'dims': dims, 'weights': model.state_dict()}, path)
    config = config_for(tmp_path)
    config.inference.update(checkpoint=str(path), live=True, max_steps=1)
    frame = np.zeros((32, 32, 3), dtype=np.uint8)
    frame[:, :, 0] = 255
    raw = arm.get_observation()
    arm.get_observation = lambda: {**raw, camera_name(): frame}
    inputs = rollout_module.policy_inputs({'state': arm.state, 'images': {camera_key(): frame}}, config)
    assert inputs[camera_key()][:, 0, 0].tolist() == [1., 0., 0.]
    assert inputs['task'] == config.task.instruction
    assert not run(config)['executed']
    assert json.loads((tmp_path / 'predictions.json').read_text())['camera_aliases'] == {
        camera_key(): 'observation.images.training_camera'}
    assert not arm.sent and arm.disconnected
    config.inference['execute'] = True
    with pytest.raises(ValueError, match='confirm'):
        run(config)
    config.inference['confirm_execute'] = True
    config.safety['max_action_age_s'] = 10
    assert run(config)['executed']
    assert arm.opened == [True, True, False]
    assert list(arm.sent[0].values()) == pytest.approx([.04] * 7)


def test_remote_loopback_protocol_and_bad_response(tmp_path, arm):
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from threading import Thread
    from ilbench.policies.remote_client import RemoteClient
    from ilbench.remote_inference import run

    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200 if self.path == '/health' else 404)
            self.end_headers()

        def do_POST(self):
            requests.append((self.path, json.loads(self.rfile.read(int(self.headers['Content-Length'])))))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps({'action': [.03] * (7 if len(requests) <= 2 else 6)}).encode())

    config = config_for(tmp_path)
    config.inference['max_steps'] = 1
    with HTTPServer(('127.0.0.1', 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            config.remote["url"] = f'http://127.0.0.1:{server.server_port}/predict'
            assert RemoteClient(config.remote.url).ping()['ok']
            assert not run(config)['executed'] and not arm.sent
            assert requests[0] == ('/predict', {'observations': {
                'state': [0.] * 7, 'images': {camera_key(): base64.b64encode(FRAME).decode()},
            }})
            config.inference.update(execute=True, confirm_execute=True)
            assert run(config)['executed']
            with pytest.raises(ValueError, match='策略输出'):
                run(config)
            assert len(arm.sent) == 1 and arm.disconnected
        finally:
            server.shutdown()
            thread.join()


@pytest.mark.parametrize('status, latency, message', [(401, 10, '令牌'), (200, 501, '501.0 ms')])
def test_remote_preflight_before_arm(tmp_path, monkeypatch, status, latency, message):
    from ilbench import remote_inference

    config = config_for(tmp_path)
    config.remote['url'] = 'http://policy.invalid/predict'
    config.safety['max_action_age_s'] = 0.5
    config.inference.update(execute=True, confirm_execute=True)
    monkeypatch.setattr(remote_inference.RemoteClient, 'ping', lambda self: {
        'ok': status == 200, 'status': status, 'latency_ms': latency, 'message': f'HTTP {status}',
    })
    monkeypatch.setattr(remote_inference, 'run_live', lambda *a, **kw: pytest.fail('opened arm'))
    with pytest.raises(RuntimeError, match=f'真机预检失败.*{message}'):
        remote_inference.run(config)


def test_remote_failure_after_first_send_stops_execution(tmp_path, arm, monkeypatch):
    from ilbench.remote_inference import run

    config = config_for(tmp_path)
    config.remote['url'] = 'http://policy.invalid/predict'
    config.inference.update(execute=True, confirm_execute=True, max_steps=3)
    timeouts = []

    def open_request(request, timeout):
        timeouts.append(timeout)
        if len(timeouts) == 1:
            assert request.full_url == 'http://policy.invalid/health'
            return io.BytesIO(b'{}')
        if len(timeouts) == 2:
            return io.BytesIO(json.dumps({'action': [0.03] * len(JOINTS)}).encode())
        raise urllib.error.URLError('offline')

    monkeypatch.delenv('ILBENCH_REMOTE_TOKEN', raising=False)
    monkeypatch.setattr(urllib.request, 'urlopen', open_request)
    with pytest.raises(RuntimeError, match='远端推理失败.*连接失败'):
        run(config)

    assert timeouts == [min(config.remote.timeout_s, config.safety.max_action_age_s)] * 3
    assert len(arm.sent) == 1 and arm.disconnected
    assert not (tmp_path / 'predictions.json').exists()


@pytest.mark.parametrize('invalid', [float('nan'), float('inf'), -float('inf')])
def test_nonfinite_action_is_rejected_before_clipping(tmp_path, arm, local, invalid):
    action = [0.0] * len(JOINTS)
    action[-1] = invalid
    with pytest.raises(ValueError, match='有限数值'):
        rollout(lambda obs: action, config_for(tmp_path), steps=1, execute=True, confirm=True, local=local)
    assert arm.disconnected and not arm.sent


def test_discard_stale_action_and_release(tmp_path, arm, monkeypatch, local):
    config = config_for(tmp_path)
    ticks = iter([0., config.safety.max_action_age_s + 1])
    clock = SimpleNamespace(monotonic=lambda: next(ticks), perf_counter=rollout_module.time.perf_counter)
    monkeypatch.setattr(rollout_module, 'time', clock)
    with pytest.raises(TimeoutError, match='过期'):
        rollout(lambda obs: [.1] * 7, config, steps=1, execute=True, confirm=True, local=local)
    assert arm.disconnected and not arm.sent


def test_bad_feedback_never_reaches_policy(tmp_path, arm):
    arm.state[0] = float('nan')
    with pytest.raises(ValueError, match='非有限'):
        rollout(lambda obs: pytest.fail('不应预测'), config_for(tmp_path), steps=1, execute=True, confirm=True)
    assert arm.disconnected and not arm.sent


def test_ambiguous_cameras_fail_before_connecting(tmp_path, arm):
    def policy(obs):
        pytest.fail('不应预测')
    policy.camera_keys = ('observation.images.left', 'observation.images.right')
    with pytest.raises(ValueError, match='相机键'):
        rollout(policy, config_for(tmp_path), local=True, execute=True, confirm=True)
    assert not arm.opened


def test_termination_releases_arm(tmp_path, arm, local):
    import signal
    original = signal.getsignal(signal.SIGTERM)

    def stop(obs):
        signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)

    config = config_for(tmp_path)
    config.inference.update(execute=True, confirm_execute=True)
    with pytest.raises(SystemExit) as exc:
        rollout_module.run_live(stop, config, local=local)
    assert exc.value.code == 143 and arm.disconnected and not arm.sent
    assert signal.getsignal(signal.SIGTERM) == original


def test_remote_jpeg_optimized_without_changing_pixels():
    import numpy as np

    cv2 = pytest.importorskip('cv2')
    frame = np.random.default_rng(11).integers(100, 125, size=(240, 320, 3), dtype=np.uint8)
    _, original = cv2.imencode('.jpg', cv2.cvtColor(frame, cv2.COLOR_RGB2BGR))
    optimized = np.frombuffer(base64.b64decode(rollout_module._encode(frame)), dtype=np.uint8)
    assert optimized.size < original.size
    np.testing.assert_array_equal(cv2.imdecode(original, 1), cv2.imdecode(optimized, 1))
    low = np.frombuffer(base64.b64decode(rollout_module._encode(frame, low_bandwidth=True)), dtype=np.uint8)
    assert low.size < optimized.size
    assert cv2.imdecode(low, 1).shape == frame.shape


def test_low_bandwidth_preview_never_opens_writable_arm(tmp_path, arm):
    config = config_for(tmp_path)
    config.remote['preview_low_bandwidth'] = True
    with pytest.raises(ValueError, match='低带宽预览仅限只读'):
        rollout(lambda _: [0.] * 7, config, steps=1, execute=True, confirm=True)
    assert arm.opened == []


def sequence_config(tmp_path):
    config = config_for(tmp_path)
    config.remote.update(async_enabled=True, chunk_size=6, control_hz=30)
    return config


def test_sequence_worker_replans_with_bounded_actions(tmp_path, arm):
    import threading

    config = sequence_config(tmp_path)
    calls = []
    owner = threading.get_ident()

    def model(obs, size):
        calls.append((threading.get_ident(), obs['state']))
        return {'ok': True, 'actions': [[.02 * len(calls)] * 7 for _ in range(size)]}

    report = rollout(model, config, steps=9, execute=True, confirm=True)
    assert arm.opened == [True, False] and arm.disconnected
    assert arm.sent[0]['joint_1.pos'] == .04  # First (probe) plan discarded.
    assert len(arm.sent) == report['steps'] == 9
    assert calls[0][0] == owner and all(t != owner for t, _ in calls[1:])
    assert len(calls) >= 3 and calls[2][1][0] > 0
    assert max(report['action_age_ms']) < 500 and not report['stale_chunks']


def test_sequence_stale_probe_never_enables(tmp_path, arm):
    import time

    config = sequence_config(tmp_path)
    config.safety['max_action_age_s'] = 0.05

    def slow(obs, size):
        time.sleep(.06)
        return {'ok': True, 'actions': [[.02] * 7] * size}

    with pytest.raises(TimeoutError, match='预检'):
        rollout(slow, config, steps=1, execute=True, confirm=True)
    assert arm.opened == [True] and arm.disconnected and not arm.sent
    preview = rollout(slow, config, steps=2)
    assert preview['stale_chunks'] == 1 and not preview['executed'] and not arm.sent


def test_sequence_timeout_disconnects_before_pending_network_returns(tmp_path, arm):
    from threading import Event

    config = sequence_config(tmp_path)
    disconnected = Event()
    arm.disconnect = disconnected.set
    requests = []

    def model(obs, size):
        requests.append(obs)
        if len(requests) == 2:
            disconnected.clear()
        if len(requests) == 3:
            assert disconnected.wait(2)
        return {'ok': True, 'actions': [[.03] * 7] * size}

    with pytest.raises(TimeoutError, match='过期'):
        rollout(model, config, steps=10, execute=True, confirm=True)
    assert len(requests) == 3 and disconnected.is_set()
    assert 1 <= len(arm.sent) <= 6


@pytest.mark.parametrize('bad', ['async_enabled=1', 'chunk_size=1', 'chunk_size=51', 'control_hz=0', 'control_hz=1.1'])
def test_sequence_params_reject_invalid_inputs(bad):
    with pytest.raises(ValueError):
        load(['remote.' + bad])
