import shutil
import sys
import types

import pytest
from fastapi.testclient import TestClient

from ilbench.config import camera_binding, load
from ilbench.hardware import cameras as camera_hardware
from ilbench.paths import CONFIG_DIR
from ilbench.server.app import create_app
from ilbench.server.jobs.runner import Runner
from ilbench.server.jobs.store import JobStore
from ilbench.server.services import camera_service
from ilbench.server.services.job_service import JobService

BASE_URL = 'http://127.0.0.1'
JPEG = b'\xff\xd8fake-jpeg\xff\xd9'


class FakeImage:
    shape = (480, 640, 3)


class FakeBuffer:
    def tobytes(self):
        return JPEG


def install_fake_cv2(monkeypatch, opened, readable=None):
    """替换 sys.modules['cv2']：只有 opened 里的设备能打开，readable 里的能读帧。"""
    opened = {str(item) for item in opened}
    readable = opened if readable is None else {str(item) for item in readable}
    attempted = []

    class FakeCapture:
        def __init__(self, target, backend=None):
            self.target = str(target)
            self.values = {3: 640, 4: 480, 5: 30.0}
            attempted.append(self.target)

        def isOpened(self):
            return self.target in opened

        def get(self, prop):
            return self.values.get(prop, 0)

        def set(self, prop, value):
            self.values[prop] = value
            return True

        def read(self):
            return self.target in readable, FakeImage()

        def release(self):
            pass

    module = types.ModuleType('cv2')
    module.CAP_PROP_FRAME_WIDTH = 3
    module.CAP_PROP_FRAME_HEIGHT = 4
    module.CAP_PROP_FPS = 5
    module.CAP_V4L2 = 200
    module.IMWRITE_JPEG_QUALITY = 1
    module.VideoCapture = FakeCapture
    module.imencode = lambda ext, image, params=None: (True, FakeBuffer())
    monkeypatch.setitem(sys.modules, 'cv2', module)
    return attempted


@pytest.fixture
def studio(tmp_path, monkeypatch):
    configs = tmp_path / 'configs'
    shutil.copytree(CONFIG_DIR, configs)
    video = tmp_path / 'dev'
    video.mkdir()
    monkeypatch.setattr(camera_service, 'CONFIG_DIR', configs)
    monkeypatch.setattr(camera_service, 'BACKUP_DIR', tmp_path / 'backups')
    monkeypatch.setattr(camera_hardware, 'VIDEO_DIR', video)
    service = JobService(store=JobStore(tmp_path / 'jobs'), runner=Runner())
    client = TestClient(create_app(service), base_url=BASE_URL)
    return types.SimpleNamespace(
        client=client,
        configs=configs,
        video=video,
        camera_file=configs / 'camera' / 'dm_arm.yaml',
        backups=tmp_path / 'backups',
    )


def camera_body(**overrides):
    body = {'name': 'UI Camera', 'device': '/dev/video2', 'width': 640, 'height': 480, 'fps': 30}
    body.update(overrides)
    return body


def test_scan_lists_devices_and_skips_covered_index(studio, monkeypatch):
    node = studio.video / 'video6'
    node.touch()
    other = studio.video / 'video8'
    other.touch()
    install_fake_cv2(monkeypatch, {str(node), str(other), '1'})

    response = studio.client.get('/api/cameras/scan')
    assert response.status_code == 200
    data = response.json()
    assert data['configured'] == ['USB Camera']
    assert data['warning'] == ''

    found = {item['device']: item for item in data['cameras']}
    # 索引 6、8 已由 /dev/video6、/dev/video8 覆盖，不再按索引重复探测
    assert set(found) == {str(node), str(other), '1'}
    assert found[str(node)]['width'] == 640
    assert found[str(node)]['height'] == 480
    assert found[str(node)]['fps'] == 30.0
    assert found[str(node)]['backend'] == 200
    assert found[str(node)]['configured'] is False
    assert found['1']['index'] == 1


def test_scan_marks_configured_device(monkeypatch, tmp_path):
    node = tmp_path / 'video0'
    node.touch()
    monkeypatch.setattr(camera_hardware, 'VIDEO_DIR', tmp_path)
    install_fake_cv2(monkeypatch, {str(node)})

    found = camera_hardware.scan_cameras({'USB Camera': {'index_or_path': str(node)}})
    assert [item['configured'] for item in found] == [True]


def test_scan_without_opencv_returns_warning(studio, monkeypatch):
    monkeypatch.setitem(sys.modules, 'cv2', None)

    response = studio.client.get('/api/cameras/scan')
    assert response.status_code == 200
    data = response.json()
    assert data['cameras'] == []
    assert 'opencv' in data['warning']


def test_scan_without_camera_returns_empty_list(studio, monkeypatch):
    install_fake_cv2(monkeypatch, set())

    data = studio.client.get('/api/cameras/scan').json()
    assert data['cameras'] == []
    assert '未检测到可用相机' in data['warning']


def test_camera_test_returns_jpeg_data_url(studio, monkeypatch):
    node = studio.video / 'video2'
    node.touch()
    install_fake_cv2(monkeypatch, {str(node)})

    response = studio.client.post(
        '/api/cameras/test',
        json={'device': str(node), 'width': 640, 'height': 480, 'fps': 30},
    )
    assert response.status_code == 200
    data = response.json()
    assert data['ok'] is True
    assert data['image'].startswith('data:image/jpeg;base64,')
    assert (data['width'], data['height'], data['fps']) == (640, 480, 30.0)
    assert data['message'] == ''


def test_camera_test_reports_busy_device(studio, monkeypatch):
    install_fake_cv2(monkeypatch, set())
    node = studio.video / 'video2'
    node.touch()

    data = studio.client.post('/api/cameras/test', json={'device': str(node)}).json()
    assert data['ok'] is False
    assert '占用' in data['message']


def test_camera_test_reports_missing_device(studio, monkeypatch):
    install_fake_cv2(monkeypatch, set())
    missing = studio.video / 'video99'

    data = studio.client.post('/api/cameras/test', json={'device': str(missing)}).json()
    assert data['ok'] is False
    assert '不存在' in data['message']


def test_camera_test_reports_read_failure(studio, monkeypatch):
    node = studio.video / 'video2'
    node.touch()
    install_fake_cv2(monkeypatch, {str(node)}, readable=set())

    data = studio.client.post('/api/cameras/test', json={'device': str(node)}).json()
    assert data['ok'] is False
    assert '读取帧失败' in data['message']


def test_bind_writes_camera_group(studio):
    response = studio.client.post('/api/cameras/bind', json=camera_body())
    assert response.status_code == 200
    data = response.json()
    assert data == {
        'ok': True,
        'file': 'configs/camera/dm_arm.yaml',
        'name': 'UI Camera',
        'keys': ['observation.images.USB Camera', 'observation.images.UI Camera'],
        'restart_required': True,
    }

    text = studio.camera_file.read_text()
    assert 'USB Camera' in text
    assert 'index_or_path: /dev/video2' in text
    assert 'observation.images.UI Camera' in text
    assert list(studio.backups.rglob('dm_arm.yaml'))

    config = load([], config_dir=studio.configs)
    assert sorted(config.camera['devices']) == ['UI Camera', 'USB Camera']
    assert config.camera['devices']['UI Camera']['backend'] == 200


def test_bind_and_unbind_refresh_stream_cameras(studio, monkeypatch):
    from ilbench.stream import service as stream_service

    client = studio.client
    client.get('/api/stream')

    monkeypatch.setattr(stream_service, 'camera_devices', lambda config: {})
    assert client.post('/api/cameras/bind', json=camera_body()).status_code == 200
    assert client.get('/api/stream').json()['cameras'] == []

    fake = {'UI Camera': {'index_or_path': '/dev/video2', 'width': 640, 'height': 480, 'fps': 30}}
    monkeypatch.setattr(stream_service, 'camera_devices', lambda config: fake)
    assert client.post('/api/cameras/unbind', json={'name': 'UI Camera'}).status_code == 200
    assert [camera['name'] for camera in client.get('/api/stream').json()['cameras']] == ['UI Camera']


def test_bind_keeps_existing_entry_and_keys(studio):
    response = studio.client.post(
        '/api/cameras/bind',
        json=camera_body(name='USB Camera', device='/dev/video9', width=1280, height=720),
    )
    assert response.status_code == 200
    assert response.json()['keys'] == ['observation.images.USB Camera']

    text = studio.camera_file.read_text()
    assert 'index_or_path: /dev/video9' in text
    assert text.count('observation.images.USB Camera') == 1
    config = load([], config_dir=studio.configs)
    assert config.camera['devices']['USB Camera']['width'] == 1280


def test_bind_preserves_yaml_comments(studio):
    studio.camera_file.write_text('# 采集相机：USB 摄像头\n' + studio.camera_file.read_text())

    response = studio.client.post('/api/cameras/bind', json=camera_body())
    assert response.status_code == 200
    assert studio.camera_file.read_text().startswith('# 采集相机：USB 摄像头')


@pytest.mark.parametrize(
    'body,expected',
    [
        (camera_body(fps=15), 'record.fps'),
        (camera_body(group='../camera'), 'camera 组名'),
        (camera_body(group='/etc/camera'), 'camera 组名'),
        (camera_body(group='missing-group'), 'camera 组不存在'),
        (camera_body(name='../escape'), '相机名'),
        (camera_body(name=''), '相机名'),
        (camera_body(device=''), '相机设备'),
        (camera_body(width=0), '相机宽度'),
    ],
)
def test_bind_rejects_invalid_payload(studio, body, expected):
    before = studio.camera_file.read_text()

    response = studio.client.post('/api/cameras/bind', json=body)
    assert response.status_code == 400
    assert expected in response.json()['error']
    assert studio.camera_file.read_text() == before


def test_bind_rejects_symlink_target(studio):
    link = studio.configs / 'camera' / 'link.yaml'
    link.symlink_to(studio.camera_file)

    response = studio.client.post('/api/cameras/bind', json=camera_body(group='link'))
    assert response.status_code == 400
    assert '符号链接' in response.json()['error']


def test_bind_rolls_back_when_validation_fails(studio, monkeypatch):
    before = studio.camera_file.read_text()

    def boom(*args, **kwargs):
        raise ValueError('配置校验失败')

    monkeypatch.setattr(camera_binding, '_validate', boom)
    response = studio.client.post('/api/cameras/bind', json=camera_body())
    assert response.status_code == 400
    assert '配置校验失败' in response.json()['error']
    assert studio.camera_file.read_text() == before


def test_unbind_removes_camera_and_key(studio):
    response = studio.client.post('/api/cameras/unbind', json={'name': 'USB Camera'})
    assert response.status_code == 200
    assert response.json() == {
        'ok': True,
        'file': 'configs/camera/dm_arm.yaml',
        'name': 'USB Camera',
        'keys': [],
        'restart_required': True,
    }

    text = studio.camera_file.read_text()
    assert 'USB Camera' not in text
    assert list(studio.backups.rglob('dm_arm.yaml'))
    config = load([], config_dir=studio.configs)
    assert config.camera['devices'] == {}
    assert config.camera['keys'] == []


def test_unbind_keeps_other_cameras_and_keys(studio):
    studio.client.post('/api/cameras/bind', json=camera_body())

    response = studio.client.post('/api/cameras/unbind', json={'name': 'UI Camera', 'group': 'dm_arm'})
    assert response.status_code == 200
    assert response.json()['keys'] == ['observation.images.USB Camera']

    config = load([], config_dir=studio.configs)
    assert sorted(config.camera['devices']) == ['USB Camera']
    assert config.camera['keys'] == ['observation.images.USB Camera']


def test_unbind_rejects_unknown_name(studio):
    before = studio.camera_file.read_text()

    response = studio.client.post('/api/cameras/unbind', json={'name': 'Ghost Camera'})
    assert response.status_code == 400
    assert '没有该相机' in response.json()['error']
    assert studio.camera_file.read_text() == before


def test_unbind_rejects_invalid_group(studio):
    before = studio.camera_file.read_text()

    response = studio.client.post('/api/cameras/unbind', json={'name': 'USB Camera', 'group': '../camera'})
    assert response.status_code == 400
    assert 'camera 组名' in response.json()['error']
    assert studio.camera_file.read_text() == before


def test_unbind_rolls_back_when_validation_fails(studio, monkeypatch):
    before = studio.camera_file.read_text()

    def boom(*args, **kwargs):
        raise ValueError('配置校验失败')

    monkeypatch.setattr(camera_binding, '_validate', boom)
    response = studio.client.post('/api/cameras/unbind', json={'name': 'USB Camera'})
    assert response.status_code == 400
    assert '配置校验失败' in response.json()['error']
    assert studio.camera_file.read_text() == before
