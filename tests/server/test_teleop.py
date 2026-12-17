"""遥操作会话接口测试：只用 fake 设备和 dry-run，绝不打开真实串口。"""

import subprocess
import sys
import time

import pytest
from fastapi.testclient import TestClient

from ilbench.config import load
from ilbench.runtime import teleop_session
from ilbench.server.app import create_app
from ilbench.server.jobs.runner import Runner
from ilbench.server.jobs.store import JobStore
from ilbench.server.services import teleop_service
from ilbench.server.services.job_service import JobService

BASE_URL = 'http://127.0.0.1'


def make_config(**teleop):
    """基于默认组构造配置，只覆盖 teleop 组。"""
    config = load([])
    config['teleop'] = {**dict(config['teleop']), **teleop}
    return config


@pytest.fixture
def session():
    return teleop_session.TeleopSession(make_config())


@pytest.fixture
def client(tmp_path, session, monkeypatch):
    monkeypatch.setattr(teleop_service, 'get_session', lambda: session)
    service = JobService(store=JobStore(tmp_path / 'jobs'), runner=Runner())
    return TestClient(create_app(service), base_url=BASE_URL)


class FakeFollower:
    def __init__(self):
        self.observation = {f'{name}.pos': 0.0 for name in teleop_session.JOINT_NAMES}
        self.actions = []
        self.disconnected = False

    def get_observation(self):
        return dict(self.observation)

    def send_action(self, action):
        self.actions.append(dict(action))
        self.observation = dict(action)
        return action

    def disconnect(self):
        self.disconnected = True


class FakeLeader:
    def __init__(self, value=0.01):
        self.value = value
        self.disconnected = False

    def get_action(self):
        return {f'{name}.pos': self.value for name in teleop_session.JOINT_NAMES}

    def connect(self):
        pass

    def disconnect(self):
        self.disconnected = True


def test_start_requires_confirm(client):
    response = client.post('/api/teleop/start', json={'mode': 'keyboard', 'execute': False, 'confirm': False})

    assert response.status_code == 400
    assert 'confirm' in response.json()['error']
    assert client.get('/api/teleop/status').json()['active'] is False


def test_start_stop_status_flow(client):
    response = client.post('/api/teleop/start', json={'mode': 'keyboard', 'execute': False, 'confirm': True})

    assert response.status_code == 200
    payload = response.json()
    assert payload['ok'] is True
    assert payload['active'] is True
    assert payload['mode'] == 'keyboard'
    assert payload['execute'] is False
    assert payload['started_at'] is not None
    assert '未驱动' in payload['message']

    status = client.get('/api/teleop/status').json()
    assert status['active'] is True
    assert status['mode'] == 'keyboard'
    assert status['execute'] is False

    stopped = client.post('/api/teleop/stop')
    assert stopped.status_code == 200
    assert stopped.json() == {'ok': True, 'active': False}

    status = client.get('/api/teleop/status').json()
    assert status['active'] is False
    assert status['mode'] is None
    # 幂等：重复停止不报错
    assert client.post('/api/teleop/stop').json() == {'ok': True, 'active': False}


def test_start_uses_config_mode_when_omitted(client):
    payload = client.post('/api/teleop/start', json={'confirm': True}).json()

    assert payload['mode'] == 'leader'


def test_start_rejects_unknown_mode(client):
    response = client.post('/api/teleop/start', json={'mode': 'gamepad', 'confirm': True})

    assert response.status_code == 422


def test_keyboard_step_increments_and_clips(client):
    client.post('/api/teleop/start', json={'mode': 'keyboard', 'confirm': True})

    first = client.post('/api/teleop/step', json={'joints': {'0': 0.01}})
    assert first.status_code == 200
    assert first.json()['action'][0] == pytest.approx(0.01)

    # 单步超过 teleop.max_delta=0.05 时被裁剪到 0.05
    second = client.post('/api/teleop/step', json={'joints': {'0': 1.0}})
    assert second.json()['action'][0] == pytest.approx(0.06)

    # 夹爪下限来自 configs/safety：0.0
    third = client.post('/api/teleop/step', json={'joints': {'6': -0.5}})
    assert third.json()['action'][6] == pytest.approx(0.0)
    assert len(third.json()['action']) == teleop_session.ACTION_DIM


def test_step_respects_configured_max_delta(tmp_path, monkeypatch):
    session = teleop_session.TeleopSession(make_config(max_delta=0.005))
    monkeypatch.setattr(teleop_service, 'get_session', lambda: session)
    client = TestClient(
        create_app(JobService(store=JobStore(tmp_path / 'jobs'), runner=Runner())),
        base_url=BASE_URL,
    )

    client.post('/api/teleop/start', json={'mode': 'keyboard', 'confirm': True})
    payload = client.post('/api/teleop/step', json={'joints': {'0': 0.2}}).json()

    assert payload['action'][0] == pytest.approx(0.005)


def test_step_requires_active_keyboard_session(client):
    not_started = client.post('/api/teleop/step', json={'joints': {'0': 0.01}})
    assert not_started.status_code == 400
    assert 'not active' in not_started.json()['error']

    client.post('/api/teleop/start', json={'mode': 'leader', 'confirm': True})
    leader_step = client.post('/api/teleop/step', json={'joints': {'0': 0.01}})
    assert leader_step.status_code == 400
    assert 'keyboard' in leader_step.json()['error']


def test_step_rejects_invalid_joint_index(client):
    client.post('/api/teleop/start', json={'mode': 'keyboard', 'confirm': True})

    response = client.post('/api/teleop/step', json={'joints': {'8': 0.01}})
    assert response.status_code == 400
    assert 'invalid joint index' in response.json()['error']

    bad_key = client.post('/api/teleop/step', json={'joints': {'joint_1': 0.01}})
    assert bad_key.status_code == 400


def test_dry_run_never_opens_hardware(client, monkeypatch):
    calls = []

    def boom(*args, **kwargs):
        calls.append(args)
        raise AssertionError('dry-run 不允许打开硬件')

    monkeypatch.setattr(teleop_session, 'preflight_ports', boom)
    monkeypatch.setattr(teleop_session, '_open_follower', boom)
    monkeypatch.setattr(teleop_session, '_open_leader', boom)

    assert client.post('/api/teleop/start', json={'mode': 'leader', 'confirm': True}).status_code == 200
    assert client.post('/api/teleop/step', json={'joints': {'0': 0.01}}).status_code == 400
    assert client.post('/api/teleop/stop').status_code == 200
    assert calls == []


def test_leader_execute_follows_with_fake_devices(monkeypatch):
    config = make_config(execute=True, rate_hz=200.0)
    follower = FakeFollower()
    leader = FakeLeader(value=0.3)
    calls = []

    monkeypatch.setattr(teleop_session, 'preflight_ports', lambda c: calls.append('preflight'))
    monkeypatch.setattr(teleop_session, '_open_follower', lambda c: follower)
    monkeypatch.setattr(teleop_session, '_open_leader', lambda c: leader)

    session = teleop_session.TeleopSession(config)
    session.start('leader', execute=True, confirm=True)
    deadline = time.monotonic() + 3.0
    while not follower.actions and time.monotonic() < deadline:
        time.sleep(0.01)
    session.stop()

    assert calls == ['preflight']
    assert follower.actions
    # 单步被 teleop.max_delta=0.05 裁剪，不会直接跳到主臂的 0.3
    assert follower.actions[0]['joint_1.pos'] == pytest.approx(0.05)
    assert follower.disconnected is True
    assert leader.disconnected is True
    assert session.status()['active'] is False
    assert session.last_error is None


def test_leader_start_failure_never_opens_follower(monkeypatch):

    monkeypatch.setattr(teleop_session, 'preflight_ports', lambda c: None)
    monkeypatch.setattr(teleop_session, '_open_follower', lambda c: pytest.fail('unexpected follower connection'))

    def fail(config):
        raise RuntimeError('leader port busy')

    monkeypatch.setattr(teleop_session, '_open_leader', fail)

    session = teleop_session.TeleopSession(make_config(execute=True))
    with pytest.raises(RuntimeError, match='leader port busy'):
        session.start('leader', execute=True, confirm=True)

    assert session.status()['active'] is False
    assert 'leader port busy' in session.last_error


def test_import_does_not_load_lerobot():
    # lerobot 只在真正驱动硬件时延迟导入，导入会话模块不能碰硬件库
    code = 'import sys, ilbench.runtime.teleop_session; assert "lerobot" not in sys.modules'
    result = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True)

    assert result.returncode == 0, result.stderr


def test_session_reads_step_and_execute_from_config():
    # teleop.step / teleop.execute 曾经没被读取，键盘步长硬编码在前端
    session = teleop_session.TeleopSession(make_config(step=0.07, execute=False))

    session.start(mode='keyboard', confirm=True)
    try:
        status = session.status()
        assert status['execute'] is False
        assert status['step'] == pytest.approx(0.07)
    finally:
        session.stop()


def test_status_step_falls_back_when_config_invalid():
    session = teleop_session.TeleopSession(make_config(step=0))

    assert session.step_size() == pytest.approx(0.02)


def test_start_response_includes_step(client):
    response = client.post('/api/teleop/start', json={'mode': 'keyboard', 'confirm': True})
    assert response.status_code == 200
    assert response.json()['step'] == pytest.approx(0.02)
    assert client.get('/api/teleop/status').json()['step'] == pytest.approx(0.02)


def test_keyboard_preflights_only_follower_and_stops_on_io_error(client, monkeypatch):
    follower = FakeFollower()
    sides_checked = []
    monkeypatch.setattr(teleop_session, 'preflight_ports', lambda c, *, sides: sides_checked.append(sides))
    monkeypatch.setattr(teleop_session, '_open_follower', lambda c: follower)
    monkeypatch.setattr(teleop_session, '_open_leader', lambda c: pytest.fail('unexpected leader connection'))

    def fail(action):
        raise OSError('CAN disconnected')

    follower.send_action = fail
    result = client.post('/api/teleop/start', json={'mode': 'keyboard', 'execute': True, 'confirm': True})
    assert result.status_code == 200
    assert sides_checked == [('robot',)]
    response = client.post('/api/teleop/step', json={'joints': {'0': 0.01}})
    assert response.status_code == 400
    assert 'CAN disconnected' in response.json()['error']
    assert follower.disconnected
    assert client.get('/api/teleop/status').json()['active'] is False


def test_follow_failure_stops_both_devices(session, monkeypatch):
    leader, follower = FakeLeader(), FakeFollower()
    monkeypatch.setattr(teleop_session, 'preflight_ports', lambda c: None)
    monkeypatch.setattr(teleop_session, '_open_follower', lambda c: follower)
    monkeypatch.setattr(teleop_session, '_open_leader', lambda c: leader)

    def fail(action):
        raise OSError('CAN disconnected')

    follower.send_action = fail
    session.start('leader', execute=True, confirm=True)
    deadline = time.monotonic() + 2
    while session.active and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not session.active
    assert follower.disconnected and leader.disconnected
    assert 'CAN disconnected' in session.last_error


def test_invalid_settings_rejected_before_hardware(monkeypatch):
    session = teleop_session.TeleopSession(make_config(rate_hz=float('nan')))
    monkeypatch.setattr(teleop_session, 'preflight_ports', lambda c: pytest.fail('unexpected preflight'))
    with pytest.raises(ValueError, match='rate_hz'):
        session.start('leader', execute=True, confirm=True)
    assert not session.active


def test_read_only_check_per_side(client, monkeypatch):
    from ilbench.hardware.dm_arm import feedback, params

    monkeypatch.setattr(params, 'preflight_ports', lambda config, sides: None)
    monkeypatch.setattr(feedback, 'check_joint_feedback', lambda config: [])
    response = client.post('/api/teleop/check?mode=keyboard')
    assert response.json()['ok'] and len(response.json()['checks']) == 1
    assert client.get('/api/teleop/status').json()['active'] is False
    client.post('/api/teleop/start', json={'mode': 'keyboard', 'confirm': True, 'execute': False})
    assert client.post('/api/teleop/check?mode=leader').status_code == 409
    client.post('/api/teleop/stop')


def test_hybrid_keyboard_only_controls_gripper(client):
    assert client.post('/api/teleop/start', json={'mode': 'hybrid', 'confirm': True, 'execute': False}).is_success
    try:
        for joints in ({'0': 0.01}, {'6': 0.01, '1': 0.01}, {}):
            assert client.post('/api/teleop/step', json={'joints': joints}).status_code == 400
        action = client.post('/api/teleop/step', json={'joints': {'6': 42}}).json()['action']
        assert action == [0.0] * 6 + [load([]).teleop.step]
        assert client.post('/api/teleop/step', json={'joints': {'6': -42}}).json()['action'] == [0.0] * 7
    finally:
        client.post('/api/teleop/stop')


def test_hybrid_six_axes_follow_and_gripper_target_persists(monkeypatch):
    config = make_config(rate_hz=100)
    config.teleoperator.args.has_gripper = True
    follower = FakeFollower()
    flags = []
    def open_leader(c):
        flags.append(c.teleoperator.args.has_gripper)
        return FakeLeader(0.3)
    monkeypatch.setattr(teleop_session, 'preflight_ports', lambda c: None)
    monkeypatch.setattr(teleop_session, '_open_follower', lambda c: follower)
    monkeypatch.setattr(teleop_session, '_open_leader', open_leader)
    session = teleop_session.TeleopSession(config)
    session.start('hybrid', execute=True, confirm=True)
    try:
        assert flags == [False] and config.teleoperator.args.has_gripper is True
        assert session.step({6: 0.02})[-1] == pytest.approx(0.02)
        deadline = time.monotonic() + 2
        while len(follower.actions) < 5 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert len(follower.actions) >= 5
        assert follower.actions[-1]['joint_1.pos'] > 0
        assert follower.actions[-1]['gripper.pos'] == pytest.approx(0.02)
    finally:
        session.stop()
    assert follower.disconnected
