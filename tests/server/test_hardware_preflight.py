import pytest
from fastapi.testclient import TestClient

from conftest import camera_name
from ilbench.config import load, wrap
from ilbench.hardware.dm_arm import feedback
from ilbench.paths import CONFIG_DIR
from ilbench.server.app import create_app
from ilbench.server.jobs.runner import Runner
from ilbench.server.jobs.store import JobStore
from ilbench.server.services import preflight_service
from ilbench.server.services.job_service import JobService

BASE_URL = 'http://127.0.0.1'
CAMERA = camera_name()


@pytest.fixture
def client(tmp_path):
    service = JobService(store=JobStore(tmp_path / 'jobs'), runner=Runner())
    return TestClient(create_app(service), base_url=BASE_URL)


def checks_of(payload):
    return {item['name']: item for item in payload['checks']}


def test_check_joint_feedback_only_reads(monkeypatch):
    pytest.importorskip('lerobot')
    from ilbench.hardware.dm_arm import can, robot

    buses = []

    class FakeBus:
        def __init__(self, port, baudrate=921600):
            self.port = port
            self.baudrate = baudrate
            self.calls = []
            self.closed = False
            buses.append(self)

        def connect(self):
            self.calls.append('connect')

        def close(self):
            self.closed = True

        def add_motor(self, motor):
            self.calls.append('add_motor')

        def refresh_motor_status(self, motor):
            self.calls.append('refresh')

        def read_motor_param(self, motor, param):
            self.calls.append('read')
            return None if motor == 'joint_5' else 2

    monkeypatch.setattr(can, 'MotorBus', FakeBus)
    monkeypatch.setattr(robot, 'follower_motors', lambda: {'joint_1': 'joint_1', 'joint_5': 'joint_5'})

    missing = feedback.check_joint_feedback(load([]))

    assert missing == ['joint_5']
    assert len(buses) == 1
    assert buses[0].port == load([]).robot.args.port
    assert buses[0].closed is True
    # 只连接、刷新状态和读参数；没有使能、切模式或下发运动
    assert set(buses[0].calls) <= {'connect', 'add_motor', 'refresh', 'read'}
    assert 'read' in buses[0].calls


def test_check_joint_feedback_skips_non_dm():
    config = wrap(
        {
            'robot': {'type': 'so100'},
            'teleoperator': {'type': 'so100'},
            'record': {'fps': 30},
        }
    )
    assert feedback.check_joint_feedback(config) == []


def test_preflight_reports_all_checks(client, monkeypatch):
    monkeypatch.setattr(preflight_service, 'check_joint_feedback', lambda config: [])

    response = client.post('/api/hardware/preflight', json={})
    assert response.status_code == 200
    payload = response.json()
    assert [item['name'] for item in payload['checks']] == ['serial', 'cameras', 'joints']
    assert checks_of(payload)['joints']['ok'] is True


def test_preflight_ok_with_valid_overrides(client, monkeypatch, tmp_path):
    monkeypatch.setattr(preflight_service, 'check_joint_feedback', lambda config: [])
    port_a = tmp_path / 'portA'
    port_a.touch()
    port_b = tmp_path / 'portB'
    port_b.touch()
    video = tmp_path / 'video6'
    video.touch()

    response = client.post(
        '/api/hardware/preflight',
        json={
            'config': {
                'robot': {'args': {'port': str(port_a)}},
                'teleoperator': {'args': {'port': str(port_b)}},
                'camera': {'devices': {CAMERA: {'index_or_path': str(video)}}},
            }
        },
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload['ok'] is True
    assert 'portA' in checks_of(payload)['serial']['message']
    assert str(video) not in checks_of(payload)['cameras'].get('missing', [])


def test_preflight_accepts_dot_path_overrides(client, monkeypatch, tmp_path):
    """前端表单提交的是 camera.devices 这种点路径覆盖键，必须和嵌套写法等价。"""
    monkeypatch.setattr(preflight_service, 'check_joint_feedback', lambda config: [])
    port_a = tmp_path / 'portA'
    port_a.touch()
    port_b = tmp_path / 'portB'
    port_b.touch()
    video = tmp_path / 'video6'
    video.touch()

    response = client.post(
        '/api/hardware/preflight',
        json={
            'config': {
                'robot.args': {'port': str(port_a)},
                'teleoperator.args': {'port': str(port_b)},
                'camera.devices': {CAMERA: {'index_or_path': str(video)}},
            }
        },
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload['ok'] is True
    assert 'portA' in checks_of(payload)['serial']['message']
    assert str(video) not in checks_of(payload)['cameras'].get('missing', [])


def test_preflight_reports_missing_joints(client, monkeypatch):
    monkeypatch.setattr(preflight_service, 'check_joint_feedback', lambda config: ['joint_3', 'gripper'])

    payload = client.post('/api/hardware/preflight', json={}).json()
    joints = checks_of(payload)['joints']
    assert payload['ok'] is False
    assert joints['ok'] is False
    assert joints['missing'] == ['joint_3', 'gripper']
    assert '24V' in joints['message']


def test_preflight_joint_error_returns_check_not_500(client, monkeypatch):
    def boom(config):
        raise RuntimeError('cannot open /dev/com-7-tty')

    monkeypatch.setattr(preflight_service, 'check_joint_feedback', boom)

    response = client.post('/api/hardware/preflight', json={})
    assert response.status_code == 200
    joints = checks_of(response.json())['joints']
    assert joints['ok'] is False
    assert 'cannot open' in joints['message']


def test_preflight_reports_missing_camera_node(client, monkeypatch, tmp_path):
    monkeypatch.setattr(preflight_service, 'check_joint_feedback', lambda config: [])
    missing = tmp_path / 'video9'

    payload = client.post(
        '/api/hardware/preflight',
        json={'config': {'camera': {'devices': {CAMERA: {'index_or_path': str(missing)}}}}},
    ).json()
    cameras = checks_of(payload)['cameras']
    assert cameras['ok'] is False
    assert cameras['missing'] == [f'{CAMERA}={missing}']
    assert payload['ok'] is False


def test_preflight_rejects_invalid_config(client, monkeypatch):
    monkeypatch.setattr(preflight_service, 'check_joint_feedback', lambda config: [])

    response = client.post(
        '/api/hardware/preflight',
        json={
            'config': {
                'camera': {
                    'devices': {
                        'extra': {'index_or_path': '/dev/video9', 'width': 640, 'height': 480, 'fps': 30}
                    }
                }
            }
        },
    )
    assert response.status_code == 400
    assert 'camera.devices' in response.json()['error']


def test_preflight_does_not_write_config(client, monkeypatch):
    monkeypatch.setattr(preflight_service, 'check_joint_feedback', lambda config: [])
    camera_file = CONFIG_DIR / 'camera' / 'dm_arm.yaml'
    before = camera_file.read_bytes()

    client.post(
        '/api/hardware/preflight',
        json={'config': {'camera': {'devices': {CAMERA: {'width': 1280}}}}},
    )
    assert camera_file.read_bytes() == before


def test_record_aborts_before_subprocess_when_joint_missing(monkeypatch):
    from ilbench.data import record

    monkeypatch.setattr(record, 'check_joint_feedback', lambda config: ['joint_2'])
    monkeypatch.setattr(record.hub, 'disable', lambda config: None)
    runs = []
    monkeypatch.setattr(record.subprocess, 'run', lambda *args, **kwargs: runs.append(args))

    with pytest.raises(ValueError, match='joint_2') as excinfo:
        record.main(['robot.args.port=portA', 'teleoperator.args.port=portB'])

    assert '24V' in str(excinfo.value)
    assert runs == []


def test_keyboard_record_preflight_skips_leader(monkeypatch):
    checked = []
    monkeypatch.setattr(preflight_service, 'preflight_ports', lambda config, *, sides: checked.append(sides))
    monkeypatch.setattr(preflight_service, 'check_joint_feedback', lambda config: [])
    result = preflight_service.preflight({'teleop.mode': 'keyboard'})
    assert checked == [('robot',)]
    assert 'teleoperator=' not in checks_of(result)['serial']['message']
