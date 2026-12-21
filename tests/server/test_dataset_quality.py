import json

from fastapi.testclient import TestClient

from ilbench.server.app import create_app
from ilbench.server.jobs.runner import Runner
from ilbench.server.jobs.store import JobStore
from ilbench.server.services.job_service import JobService

SPLIT = {'train': [0], 'val': [1], 'test': [1]}


def client_for(tmp_path):
    service = JobService(store=JobStore(tmp_path / 'jobs'), runner=Runner())
    return TestClient(create_app(service), base_url="http://127.0.0.1")


def make_dataset(tmp_path, name='dataset'):
    root = tmp_path / name
    (root / 'meta').mkdir(parents=True)
    (root / 'meta' / 'info.json').write_text(json.dumps({'total_episodes': 2, 'fps': 30}))
    return root


def make_artifacts(root, output, ok=True, owner=None):
    output.mkdir(parents=True, exist_ok=True)
    quality = {
        'ok': ok,
        'checked_at': 1700000000.0,
        'root': str(owner or root),
        'fps': {'dataset': 30, 'record': 30, 'cameras': {'top': 30}},
        'episodes': {'count': 2, 'lengths': {'0': 120, '1': 60}, 'bad': [1], 'min_frames': 90},
        'fingerprint': 'a1b2c3d4e5f6',
        'errors': [] if ok else ['帧数少于 90 的 episode: 1'],
        'warnings': ['相邻帧最大时间间隔是 2.00 倍标称周期'],
    }
    (output / 'quality.json').write_text(json.dumps(quality))
    (output / 'manifest.json').write_text(json.dumps({
        'dataset': {'root': str(owner or root), 'episodes': 2},
        'quality': {'ok': ok},
        'split': dict(SPLIT),
    }))
    (output / 'split.json').write_text(json.dumps(SPLIT))
    return quality


def pin_output(monkeypatch, root, output):
    monkeypatch.setattr(
        'ilbench.server.api.routes_data.resolve',
        lambda policy: ({'dataset': {'root': str(root)}, 'logging': {'output': str(output)}}, []),
    )


def test_quality_reads_report_from_logging_output(tmp_path, monkeypatch):
    root = make_dataset(tmp_path)
    output = tmp_path / 'run'
    make_artifacts(root, output)
    pin_output(monkeypatch, root, output)
    before = sorted(item.name for item in output.iterdir())

    client = client_for(tmp_path)
    response = client.get('/api/dataset/quality', params={'path': str(root)})
    data = response.json()

    assert response.status_code == 200
    assert data['exists'] is True
    assert data['source'] == str(output)
    assert data['quality']['episodes']['count'] == 2
    assert data['quality']['episodes']['bad'] == [1]
    assert data['quality']['errors'] == []
    assert data['quality']['fingerprint'] == 'a1b2c3d4e5f6'
    assert data['manifest']['quality']['ok'] is True
    assert data['split'] == SPLIT
    assert data['warnings'] == []
    assert sorted(item.name for item in output.iterdir()) == before


def test_quality_falls_back_to_configured_dataset_root(tmp_path, monkeypatch):
    root = make_dataset(tmp_path)
    output = tmp_path / 'run'
    make_artifacts(root, output)
    pin_output(monkeypatch, root, output)

    data = client_for(tmp_path).get('/api/dataset/quality').json()
    assert data['path'] == str(root)
    assert data['quality']['ok'] is True


def test_quality_reads_artifacts_from_given_directory(tmp_path, monkeypatch):
    root = make_dataset(tmp_path)
    output = tmp_path / 'output'
    make_artifacts(root, output)
    pin_output(monkeypatch, root, tmp_path / 'unused')

    data = client_for(tmp_path).get('/api/dataset/quality', params={'path': str(output)}).json()
    assert data['source'] == str(output)
    assert data['quality']['episodes']['lengths'] == {'0': 120, '1': 60}


def test_quality_missing_artifacts_returns_warnings(tmp_path, monkeypatch):
    root = make_dataset(tmp_path)
    pin_output(monkeypatch, root, tmp_path / 'empty')

    response = client_for(tmp_path).get('/api/dataset/quality', params={'path': str(root)})
    data = response.json()

    assert response.status_code == 200
    assert data['exists'] is True
    assert data['source'] is None
    assert data['quality'] is None
    assert data['manifest'] is None
    assert data['split'] is None
    assert any('quality.json' in item and 'inspect' in item for item in data['warnings'])


def test_quality_skips_report_for_other_dataset(tmp_path, monkeypatch):
    root = make_dataset(tmp_path)
    output = tmp_path / 'run'
    make_artifacts(root, output, owner=tmp_path / 'other')
    pin_output(monkeypatch, root, output)

    data = client_for(tmp_path).get('/api/dataset/quality', params={'path': str(root)}).json()
    assert data['quality'] is None
    assert any('其他数据集' in item for item in data['warnings'])


def test_quality_reports_split_from_manifest_when_file_missing(tmp_path, monkeypatch):
    root = make_dataset(tmp_path)
    output = tmp_path / 'run'
    make_artifacts(root, output)
    (output / 'split.json').unlink()
    pin_output(monkeypatch, root, output)

    data = client_for(tmp_path).get('/api/dataset/quality', params={'path': str(root)}).json()
    assert data['split'] == SPLIT
    assert not any('split.json' in item for item in data['warnings'])


def test_quality_corrupt_report_does_not_crash(tmp_path, monkeypatch):
    root = make_dataset(tmp_path)
    output = tmp_path / 'run'
    make_artifacts(root, output)
    (output / 'quality.json').write_text('{not json')
    pin_output(monkeypatch, root, output)

    client = client_for(tmp_path)
    response = client.get('/api/dataset/quality', params={'path': str(root)})
    data = response.json()

    assert response.status_code == 200
    assert data['quality'] is None
    assert any('无法解析' in item for item in data['warnings'])
    assert data['manifest']['quality']['ok'] is True


def test_quality_rejects_invalid_path(tmp_path):
    client = client_for(tmp_path)
    assert client.get('/api/dataset/quality', params={'path': '  '}).status_code == 400
    assert client.get('/api/dataset/quality', params={'path': '../../etc'}).status_code == 400


def test_quality_missing_directory(tmp_path, monkeypatch):
    pin_output(monkeypatch, tmp_path / 'dataset', tmp_path / 'run')
    data = client_for(tmp_path).get(
        '/api/dataset/quality', params={'path': str(tmp_path / 'nope')}
    ).json()
    assert data['exists'] is False
    assert data['message']


def test_old_split_cannot_override_current_failed_split(tmp_path, monkeypatch):
    root = make_dataset(tmp_path)
    output = tmp_path / 'run'
    make_artifacts(root, output)
    pin_output(monkeypatch, root, output)
    manifest = output / 'manifest.json'
    current = json.loads(manifest.read_text())
    for split in (None, {**SPLIT, 'test': [2]}):
        manifest.write_text(json.dumps({**current, 'split': split}))
        data = client_for(tmp_path).get('/api/dataset/quality', params={'path': str(root)}).json()
        assert data['split'] is None
        assert any('重新检查' in warning for warning in data['warnings'])
    assert json.loads((output / 'split.json').read_text()) == SPLIT
