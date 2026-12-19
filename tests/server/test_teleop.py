"""遥操作会话接口测试：只用 fake 设备和 dry-run，绝不打开真实串口。"""

import subprocess
import sys
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from ilbench.config import load
from ilbench.hardware.dm_arm import teleop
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


@pytest.fixture(autouse=True)
def fake_mapping(monkeypatch):
    monkeypatch.setattr(teleop, 'read_follower_angles', lambda c: [0.0] * 6)
    monkeypatch.setattr(teleop, 'read_mapped_angles', lambda c: [0.0] * 6)


@pytest.fixture
def session():
    # 键盘裁剪用例使用固定输入，独立于现场面板保存的步长。
    return teleop_session.TeleopSession(make_config(step=0.02, max_delta=0.05))


@pytest.fixture
def client(tmp_path, session, monkeypatch):
    monkeypatch.setattr(teleop_service, 'get_session', lambda: session)
    service = JobService(store=JobStore(tmp_path / 'jobs'), runner=Runner())
    return TestClient(create_app(service), base_url=BASE_URL)


class FakeFollower:
    def __init__(self):
        self.observation = {f'{name}.pos': 0.0 for name in teleop_session.JOINT_NAMES}
        self.motors = {name: SimpleNamespace(enabled=True, status_code=1, velocity=0.0) for name in teleop_session.JOINT_NAMES}
        self.actions = []
        self.disconnected = False
        self.is_connected = True

    def get_observation(self):
        return dict(self.observation)

    def send_action(self, action, *, velocity_limit=None, follow_previous=None):
        self.actions.append(dict(action))
        self.observation = dict(action)
        return action

    def disconnect(self):
        self.disconnected = True
        self.is_connected = False
        for motor in self.motors.values():
            motor.enabled = False


def wait_actions(follower, count):
    deadline = time.monotonic() + 2
    while len(follower.actions) < count and time.monotonic() < deadline:
        time.sleep(0.005)
    assert len(follower.actions) >= count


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
    config = make_config(execute=True)
    follower = FakeFollower()
    leader = FakeLeader(value=0.03)
    calls = []

    monkeypatch.setattr(teleop_session, 'preflight_ports', lambda c: calls.append('preflight'))
    monkeypatch.setattr(teleop_session, '_open_follower', lambda c: follower)
    monkeypatch.setattr(teleop_session, '_open_leader', lambda c: leader)

    session = teleop_session.TeleopSession(config)
    follower.observation['joint_1.pos'] = -0.04
    session.start('leader', execute=True, confirm=True)
    try:
        wait_actions(follower, 2)
        assert calls == ['preflight']
        assert follower.actions[0]['joint_1.pos'] == pytest.approx(0.03)
        assert follower.actions[1]['joint_2.pos'] == pytest.approx(0.03)
        leader.value += 0.08
        wait_actions(follower, len(follower.actions) + 3)
        assert follower.actions[-1]['joint_1.pos'] == pytest.approx(0.11)
        assert follower.actions[-1]['joint_2.pos'] == pytest.approx(0.11)
    finally:
        session.stop()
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

    def fail(action, *, follow_previous):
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
    config = make_config()
    config.teleoperator['freq'] = float('nan')
    session = teleop_session.TeleopSession(config)
    monkeypatch.setattr(teleop_session, 'preflight_ports', lambda c: pytest.fail('unexpected preflight'))
    with pytest.raises(ValueError, match='teleoperator.freq'):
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


def test_hybrid_keyboard_only_controls_gripper(client, session):
    assert client.post('/api/teleop/start', json={'mode': 'hybrid', 'confirm': True, 'execute': False}).is_success
    try:
        for joints in ({'0': 0.01}, {'6': 0.01, '1': 0.01}, {}):
            assert client.post('/api/teleop/step', json={'joints': joints}).status_code == 400
        action = client.post('/api/teleop/step', json={'joints': {'6': 42}}).json()['action']
        assert action == [0.0] * 6 + [session.settings()['step']]
        assert client.post('/api/teleop/step', json={'joints': {'6': -42}}).json()['action'] == [0.0] * 7
    finally:
        client.post('/api/teleop/stop')


def test_hybrid_six_axes_follow_and_gripper_target_persists(monkeypatch):
    config = make_config()
    config.teleoperator.args.has_gripper = True
    follower = FakeFollower()
    flags = []
    leader = FakeLeader(0.03)
    def open_leader(c):
        flags.append(c.teleoperator.args.has_gripper)
        return leader
    monkeypatch.setattr(teleop_session, 'preflight_ports', lambda c: None)
    monkeypatch.setattr(teleop_session, '_open_follower', lambda c: follower)
    monkeypatch.setattr(teleop_session, '_open_leader', open_leader)
    session = teleop_session.TeleopSession(config)
    session.start('hybrid', execute=True, confirm=True)
    try:
        assert flags == [False] and config.teleoperator.args.has_gripper is True
        leader.value += 0.2
        assert session.step({6: 0.02})[-1] == pytest.approx(0.02)
        wait_actions(follower, len(follower.actions) + 5)
        assert follower.actions[-1]['joint_1.pos'] > 0
        assert follower.actions[-1]['gripper.pos'] == pytest.approx(0.02)
    finally:
        session.stop()
    assert follower.disconnected


def test_absolute_follow_uses_latest_target_across_restarts():
    import threading
    from ilbench.hardware.dm_arm.teleop import AbsoluteFollow, follow_rate

    config = load([])
    leader, follower = FakeLeader(0.06), FakeFollower()
    rate = follow_rate(config)
    assert rate == config.teleoperator.freq
    assert follow_rate(config, 50) == 50
    stop = threading.Event()
    run = AbsoluteFollow(leader, follower, config, rate).run(stop, lambda: 0.0)
    assert next(run) == [0.06] * 6 + [0.0]
    leader.value += 0.4
    assert next(run)[0] == pytest.approx(0.06 + config.safety.max_delta[0])
    leader.value = 0.08
    assert next(run)[0] == pytest.approx(0.08)
    stop.set()
    assert list(run) == []
    leader.value = -0.03
    restarted = AbsoluteFollow(leader, follower, config, rate).run(threading.Event())
    assert next(restarted)[0] == pytest.approx(-0.02)
    assert next(restarted)[0] == pytest.approx(-0.03)
    leader.value = 3.14
    with pytest.raises(ValueError, match='跳变'):
        next(restarted)
    assert len(follower.actions) == 5


def test_follow_rejects_initial_position_outside_limits():
    from ilbench.hardware.dm_arm.teleop import AbsoluteFollow
    config = load([])
    follower = FakeFollower()
    follower.observation['joint_2.pos'] = config.safety.lower[1] - 0.2
    with pytest.raises(ValueError, match='joint_2'):
        AbsoluteFollow(FakeLeader(), follower, config, config.teleoperator.freq)
    assert not follower.actions


@pytest.mark.parametrize('mode', ['leader', 'hybrid'])
@pytest.mark.parametrize('q, mapped, reason', [
    (-0.031, 0.0, '超出安全范围'),
    (0.1, 0.35, '角差'),
    (0.0, float('nan'), '非有限'),
])
def test_start_blocks_before_hardware(session, monkeypatch, mode, q, mapped, reason):
    monkeypatch.setattr(teleop_session, 'preflight_ports', lambda c: None)
    monkeypatch.setattr(teleop, 'read_follower_angles', lambda c: [0, 0, q, 0, 0, 0])
    monkeypatch.setattr(teleop, 'read_mapped_angles', lambda c: [0, 0, mapped, 0, 0, 0])
    for name in ('_open_leader', '_open_follower'):
        monkeypatch.setattr(teleop_session, name, lambda c: pytest.fail('unexpected hardware init'))
    with pytest.raises(ValueError, match=f'joint_3.*{reason}'):
        session.start(mode, execute=True, confirm=True)
    assert not session.active


def test_mapping_diagnostic_rechecked_at_start(client, monkeypatch):
    from ilbench.hardware.dm_arm import feedback, params
    monkeypatch.setattr(params, 'preflight_ports', lambda c, sides: None)
    monkeypatch.setattr(teleop_session, 'preflight_ports', lambda c: None)
    monkeypatch.setattr(feedback, 'check_joint_feedback', lambda c: [])
    monkeypatch.setattr(teleop_session, '_open_leader', lambda c: pytest.fail('unexpected hardware init'))
    endpoint = '/api/teleop/check?mode=hybrid'
    assert client.post(endpoint).json()['ok']
    monkeypatch.setattr(teleop, 'read_mapped_angles', lambda c: [0.0] * 5 + [0.9])
    res = client.post('/api/teleop/start', json={'mode': 'hybrid', 'execute': True, 'confirm': True})
    assert res.status_code == 400 and 'joint_6' in res.json()['error']
    result = client.post(endpoint).json()
    assert not result['ok'] and 'joint_6' in result['checks'][-1]['message']


def test_alignment_threshold_and_encoder_mapping():
    from ilbench.hardware.dm_arm.units import leader_angles
    c = load([])
    args = c.teleoperator.args
    args['direction'] = [-1] + [1] * 5
    args['offset'] = [0.1] + [0] * 5
    raw = {f'joint_{i}': 2048 for i in range(1, 7)}
    raw['joint_1'] += 1024
    import math
    mapped = leader_angles(raw, args)
    assert mapped[0] == pytest.approx(0.1 - math.pi / 2)
    assert '最大角差' in teleop.check_alignment([0.1]*6, [0]*6, c.safety, (0.1, 0.0))
    for invalid in [0, -1, float('nan'), True, 4]:
        c.teleop['startup_max_error_rad'] = invalid
        with pytest.raises(ValueError, match='startup_max_error_rad'):
            teleop.startup_limit(c)


def test_post_homing_pose_change_stops_before_first_action(session, monkeypatch):
    leader, follower = FakeLeader(0.5), FakeFollower()
    monkeypatch.setattr(teleop_session, 'preflight_ports', lambda c: None)
    monkeypatch.setattr(teleop_session, '_open_leader', lambda c: leader)
    monkeypatch.setattr(teleop_session, '_open_follower', lambda c: follower)
    with pytest.raises(ValueError, match='角差'):
        session.start('hybrid', execute=True, confirm=True)
    assert not follower.actions and follower.disconnected and leader.disconnected


def test_joint3_measured_start_near_limit(monkeypatch):
    import threading
    c = make_config(startup_max_error_rad=0.2, startup_tolerance_rad=0.02)
    follower = FakeFollower()
    follower.observation['joint_3.pos'] = -0.015831
    leader = FakeLeader(0.0)
    monkeypatch.setattr(teleop, 'read_follower_angles', lambda c: teleop.positions(follower.observation)[:6])
    assert '偏出边界' in teleop.preflight_mapping(c)
    follow = teleop.AbsoluteFollow(leader, follower, c, c.teleoperator.freq)
    actions = follow.run(threading.Event())
    assert next(actions)[2] == 0.0
    leader.value = 0.01
    assert next(actions)[2] == pytest.approx(0.01)


def test_startup_limits_are_independent():
    c = make_config(startup_max_error_rad=0.2, startup_tolerance_rad=0.02)
    limits = teleop.startup_limit(c)
    teleop.check_alignment([0.2]*6, [0]*6, c.safety, limits)
    with pytest.raises(ValueError, match='角差'):
        teleop.check_alignment([0.201]*6, [0]*6, c.safety, limits)
    with pytest.raises(ValueError, match='超出安全范围'):
        teleop.check_alignment([0]*6, [0, -0.021, 0, 0, 0, 0], c.safety, limits)
    c.teleop['startup_tolerance_rad'] = float('nan')
    with pytest.raises(ValueError, match='startup_tolerance_rad'):
        teleop.startup_limit(c)


def test_retry_sends_only_fresh_target():
    import threading
    config = make_config(leader_read_retries=2, leader_timeout_s=1.0)
    leader, follower = FakeLeader(0.0), FakeFollower()
    follow = teleop.AbsoluteFollow(leader, follower, config, config.teleoperator.freq)
    attempts = []

    def unstable():
        attempts.append(1)
        assert not follower.actions
        if len(attempts) < 3:
            raise ConnectionError('Incorrect status packet')
        return FakeLeader(0.04).get_action()

    leader.get_action = unstable
    actions = follow.run(threading.Event())
    assert next(actions)[0] == pytest.approx(0.04)
    actions.close()
    assert len(follower.actions) == 1
    assert (follow.reader.retry_count, follow.reader.recoveries) == (2, 1)


@pytest.mark.parametrize('blocked', [False, True])
def test_communication_failure_holds_without_replay(monkeypatch, blocked):
    import threading
    leader, follower = FakeLeader(), FakeFollower()
    session = teleop_session.TeleopSession(make_config(leader_read_retries=2, leader_timeout_s=0.12))
    monkeypatch.setattr(teleop_session, 'preflight_ports', lambda c: None)
    monkeypatch.setattr(teleop_session, '_open_leader', lambda c: leader)
    monkeypatch.setattr(teleop_session, '_open_follower', lambda c: follower)
    release = threading.Event()
    attempts = []

    def read():
        if not follower.actions:
            return FakeLeader().get_action()
        attempts.append(1)
        if blocked:
            release.wait(3)
            return FakeLeader(0.07).get_action()
        raise ConnectionError('no status packet')

    leader.get_action = read
    follower.observation['joint_1.pos'] = 0.065
    follower.observation['gripper.pos'] = 0.45
    try:
        session.start('hybrid', execute=True, confirm=True)
        wait_phase(session, 'holding')
        assert session.active and not follower.disconnected
        assert len(attempts) == (1 if blocked else 3)
        assert ('超时' if blocked else '连续读取失败 3 次') in session.last_error
        release.set()
        wait_actions(follower, len(follower.actions) + 3)
        assert all(action['joint_1.pos'] == 0.01 and action['gripper.pos'] == 0.45
                   for action in follower.actions)
        assert session.phase == 'holding'
    finally:
        release.set()
        session.stop()
    assert follower.disconnected and leader.disconnected


def test_retry_deadline_is_shared_and_invalid_data_is_not_retried(monkeypatch):
    from ilbench.hardware.dm_arm import feedback
    reader = feedback.LeaderReader(make_config(leader_read_retries=2, leader_timeout_s=0.12))
    clock = iter([0.0, 0.0, 0.08, 0.08, 0.14])
    monkeypatch.setattr(feedback, 'time', type('Clock', (), {'monotonic': lambda: next(clock)}))
    calls = []

    def late():
        calls.append(1)
        if len(calls) == 1:
            raise ConnectionError('lost')
        return 123

    with pytest.raises(TimeoutError, match='超时'):
        reader.read(late)
    assert len(calls) == 2 and reader.recoveries == 0
    clock = iter([0.0, 0.0])
    with pytest.raises(ValueError, match='invalid'):
        reader.read(lambda: (_ for _ in ()).throw(ValueError('invalid')))


@pytest.mark.parametrize('options', [
    {'leader_read_retries': -1}, {'leader_read_retries': True},
    {'leader_timeout_s': 0}, {'leader_timeout_s': float('nan')},
])
def test_invalid_communication_options(options):
    with pytest.raises(ValueError, match='teleop.leader'):
        teleop.LeaderReader(make_config(**options))


def wait_phase(session, phase, timeout=2.0):
    deadline = time.monotonic() + timeout
    while session.status()['phase'] != phase and time.monotonic() < deadline:
        time.sleep(0.005)
    assert session.status()['phase'] == phase, session.status()


@pytest.fixture
def live_fakes(monkeypatch, session):
    leader, follower = FakeLeader(0.07), FakeFollower()
    follower.observation['joint_1.pos'] = 0.07
    follower.observation['gripper.pos'] = 0.4
    monkeypatch.setattr(teleop_session, 'preflight_ports', lambda c: None)
    monkeypatch.setattr(teleop_session, '_open_leader', lambda c: leader)
    monkeypatch.setattr(teleop_session, '_open_follower', lambda c: follower)
    try:
        yield leader, follower
    finally:
        session.stop()


def test_hold_requires_current_session_confirm_to_return(client, session, live_fakes):
    leader, follower = live_fakes
    start = client.post('/api/teleop/start', json={'mode': 'hybrid', 'confirm': True, 'execute': True}).json()
    assert start['phase'] == 'following'
    body = {'confirm': True, 'started_at': start['started_at']}
    endpoint = '/api/teleop/return-zero'
    assert client.post(endpoint, json=body).status_code == 400
    wait_actions(follower, 1)
    held = client.post('/api/teleop/hold').json()
    assert held['phase'] == 'holding' and held['active']
    leader.value = 0.6
    wait_actions(follower, len(follower.actions) + 3)
    assert follower.actions[-1]['joint_1.pos'] == pytest.approx(0.07)
    assert client.post('/api/teleop/step', json={'joints': {'6': 0.01}}).status_code == 400
    assert client.post('/api/teleop/check?mode=leader').status_code == 409
    assert client.post(endpoint, json={**body, 'confirm': False}).status_code == 400
    assert client.post(endpoint, json={**body, 'confirm': 'true'}).status_code == 422
    assert client.post(endpoint, json={**body, 'started_at': body['started_at'] - 1}).status_code == 400
    assert session.phase == 'holding'
    assert client.post(endpoint, json=body).json()['phase'] == 'returning'
    assert client.post(endpoint, json=body).status_code == 400
    assert client.post('/api/teleop/step', json={'joints': {'6': 0.01}}).status_code == 400
    wait_phase(session, 'idle')
    assert follower.disconnected and leader.disconnected
    assert session.last_error is None
    assert abs(follower.actions[-1]['joint_1.pos']) <= session.settings()['return_tolerance_rad']
    assert all(a['gripper.pos'] == 0.4 for a in follower.actions)
    assert client.post(endpoint, json=body).status_code == 400


def test_stop_interrupts_return(session, live_fakes):
    leader, follower = live_fakes
    session.start('hybrid', execute=True, confirm=True)
    session.hold()
    session.return_zero(True, session.started_at)
    session.stop()
    count = len(follower.actions)
    time.sleep(0.05)
    assert len(follower.actions) == count
    assert follower.disconnected and leader.disconnected
    assert session.phase == 'idle' and follower.actions[-1]['joint_1.pos'] > 0


def test_follower_fault_while_holding_never_returns(session, live_fakes):
    leader, follower = live_fakes
    session.start('hybrid', execute=True, confirm=True)
    session.hold()
    follower.motors['joint_2'].enabled = False
    follower.motors['joint_2'].status_code = 8
    wait_phase(session, 'idle')
    assert follower.disconnected and leader.disconnected and session.last_error
    assert all(a['joint_1.pos'] == 0.07 for a in follower.actions)


@pytest.mark.parametrize('mode', ['leader', 'keyboard', 'hybrid'])
def test_dry_run_forbids_hold_and_return(session, mode):
    session.start(mode, execute=False, confirm=True)
    with pytest.raises(ValueError):
        session.hold()
    with pytest.raises(ValueError):
        session.return_zero(True, session.started_at)
    session.stop()


def test_settings_locked_while_active(client, session):
    session.start('keyboard', False, True)
    try:
        result = client.post('/api/teleop/settings', json={
            'revision': 'a' * 64, 'changes': {'teleop.return_speed_rad_s': 0.3},
        })
        assert result.status_code == 409
    finally:
        session.stop()


def test_follow_metrics_distinguish_step_and_travel(monkeypatch):
    import threading

    config = make_config()
    leader, follower = FakeLeader(0), FakeFollower()
    follow = teleop.AbsoluteFollow(leader, follower, config, config.teleoperator.freq)
    follower.motors['joint_1'].velocity = -1.5
    leader.get_action = lambda: {**FakeLeader(0).get_action(), 'joint_1.pos': 0.4, 'joint_2.pos': -0.3}
    clock = [time.monotonic()]
    monkeypatch.setattr(teleop, 'time', SimpleNamespace(monotonic=lambda: clock[0]))
    stop = threading.Event()
    def advance(delay):
        clock[0] += max(delay, 0.02)
    stop.wait = advance
    actions = follow.run(stop)
    for _ in range(52):
        next(actions)
    actions.close()
    stats = follow.metrics
    assert stats['step_clips'][0] == 3
    assert stats['travel_clips'][1] == stats['frames']
    assert stats['step_clips'][1] == 0
    assert stats['peak_error_rad'][:2] == [0.4, 0.0]
    assert stats['peak_speed_rad_s'][0] == 1.5
    assert stats['feedback_mean_speed_rad_s'][0] == 1.5
    assert stats['position_mean_speed_rad_s'][0] == pytest.approx(0.4, abs=0.01)
    assert stats['position_mean_speed_rad_s'][1] == 0
    assert len(follower.actions) == 52


def test_follow_chases_moving_leader_and_revokes_extra_lead_on_retry(monkeypatch):
    import threading

    c = load([])
    leader, follower = FakeLeader(0), FakeFollower()
    follow = teleop.AbsoluteFollow(leader, follower, c, c.teleoperator.freq)
    t = [time.monotonic()]
    stop = threading.Event()
    monkeypatch.setattr(teleop, 'time', SimpleNamespace(monotonic=lambda: t[0]))
    stop.wait = lambda delay: t.__setitem__(0, t[0] + follow.period)
    commands = follow.run(stop)
    previous = 0.0
    actual = 0.0
    last_speed = 0.0
    # J1 两次限幅试验中，持续受限时的峰值速度约为目标距离的 5 倍每秒。
    for frame in range(51):
        leader.value = frame * follow.period * 0.8
        follower.observation['joint_1.pos'] = actual
        follower.motors['joint_1'].velocity = last_speed
        target = next(commands)[0]
        assert abs(target - previous) <= 0.1000001
        assert 0 <= target - actual <= 0.2000001
        assert target <= leader.value
        last_speed = 5 * (target - actual)
        previous = target
        actual += last_speed * follow.period
    assert 0.1 < target - actual < 0.2
    assert leader.value - actual < 0.18
    follower.observation['joint_1.pos'] = actual
    leader.value += 0.02
    read = leader.get_action
    attempts = []
    def retry():
        attempts.append(1)
        if len(attempts) == 1:
            raise ConnectionError('retry')
        return read()
    leader.get_action = retry
    assert next(commands)[0] == pytest.approx(actual + 0.1)
    commands.close()


def test_follow_conflicting_bounds_hold_without_moving_to_old_target(client, session, live_fakes):
    _, follower = live_fakes
    client.post('/api/teleop/start', json={'mode': 'hybrid', 'confirm': True, 'execute': True})
    wait_actions(follower, 2)
    follower.observation['joint_1.pos'] = 0.41
    wait_phase(session, 'holding')
    assert '上一指令' in session.last_error
    assert follower.actions[-1]['joint_1.pos'] == pytest.approx(0.41)


def test_absolute_start_matches_observed_joint3_without_negative_command():
    import threading
    import math

    c = load([])
    follower = FakeFollower()
    follower.observation['joint_3.pos'] = math.radians(-1.519)
    leader = FakeLeader(0.0064)
    follow = teleop.AbsoluteFollow(leader, follower, c, c.teleoperator.freq)
    actions = follow.run(threading.Event())
    assert next(actions)[2] == pytest.approx(0.0064)
    leader.value = -0.01
    assert next(actions)[2] == 0.0
    actions.close()


def test_startup_tolerance_does_not_relax_hold():
    follower = FakeFollower()
    follower.observation['joint_3.pos'] = -0.025
    with pytest.raises(RuntimeError, match='joint_3 从臂反馈超出允许范围'):
        teleop.HoldControl(load([]), follower).capture()
    assert not follower.actions


@pytest.mark.parametrize('index', range(6))
@pytest.mark.parametrize('side,sign', [('lower', -1), ('upper', 1)])
@pytest.mark.parametrize('distance,allowed', [(0.03, True), (0.0301, False)])
def test_shared_startup_tolerance(index, side, sign, distance, allowed):
    offset = sign * distance
    c = load([])
    mapped = [0.] * 6
    mapped[index] = c.safety[side][index]
    current = mapped.copy()
    current[index] += offset
    if allowed:
        assert '启动容差' in teleop.check_alignment(mapped, current, c.safety, teleop.startup_limit(c))
    else:
        with pytest.raises(ValueError, match='超出安全范围'):
            teleop.check_alignment(mapped, current, c.safety, teleop.startup_limit(c))


def test_cancel_return_requires_new_confirm_generation(client, session, live_fakes):
    _, follower = live_fakes
    session.start('hybrid', execute=True, confirm=True)
    session.settings()['return_speed_rad_s'] = 0.01
    session.hold()
    body = {'started_at': session.started_at}
    cancel = '/api/teleop/cancel-return'
    assert client.post(cancel, json=body).status_code == 400
    session.return_zero(True, session.started_at)
    assert client.post(cancel, json={'started_at': session.started_at - 1}).status_code == 400
    held = client.post(cancel, json=body).json()
    assert held['phase'] == 'holding' and held['return_generation'] == 1
    assert held['last_action'][0] > 0 and not follower.disconnected
    with pytest.raises(ValueError):
        session.return_zero(True, session.started_at)
    session.return_zero(True, session.started_at, 1)
    assert client.post(cancel, json=body).status_code == 400
    assert client.post(cancel, json={**body, 'generation': 1}).json()['return_generation'] == 2


def test_stop_does_not_claim_success_when_disable_unverified(client, session, live_fakes):
    _, follower = live_fakes
    session.start('hybrid', execute=True, confirm=True)
    follower.disable_failed = True
    response = client.post('/api/teleop/stop')
    assert response.status_code == 409
    assert '未确认失能' in session.status()['disable_error']
    assert not session.active
