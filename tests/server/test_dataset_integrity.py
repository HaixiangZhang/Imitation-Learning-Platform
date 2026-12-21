import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from ilbench.server.api import routes_data
from ilbench.server.app import create_app
from ilbench.server.deps import get_jobs
from ilbench.server.services.dataset_integrity import inspect_datasets, remove_empty


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr('ilbench.paths.VAR_DIR', tmp_path / 'var')
    monkeypatch.setattr('ilbench.paths.PROJECT_ROOT', tmp_path)
    monkeypatch.setattr(routes_data, 'PROJECT_ROOT', tmp_path)
    monkeypatch.setattr(routes_data, 'DATA_DIR', tmp_path / 'data')
    app = create_app(SimpleNamespace(list=lambda **kwargs: []))
    return TestClient(app, base_url='http://127.0.0.1')


def recording(tmp_path, name='sample', episodes=0, frames=0):
    root = tmp_path / 'data' / 'recordings' / name
    (root / 'meta').mkdir(parents=True)
    info = {
        'codebase_version': 'v3.0', 'total_episodes': episodes, 'total_frames': frames,
        'fps': 30, 'features': {'episode_index': {'dtype': 'int64'}, 'cam': {'dtype': 'video'}},
    }
    (root / 'meta/info.json').write_text(json.dumps(info))
    return root


def test_cleanup_only_removes_confirmed_empty_skeletons(client, tmp_path):
    empty = [recording(tmp_path, name) for name in ('empty1', 'empty2')]
    partial = recording(tmp_path, 'partial')
    (partial / '.keep').write_text('unrecognized file')
    damaged = recording(tmp_path, 'damaged', 1, 4)
    unknown = recording(tmp_path, 'unknown')
    (unknown / 'meta/info.json').write_text('{')
    nested = recording(tmp_path, 'parent/child')
    alias = partial.parent / 'alias'
    alias.symlink_to(nested, target_is_directory=True)
    report = client.post('/api/dataset/integrity', json={}).json()
    items = {item['root']: item for item in report['items']}
    assert items['data/recordings/damaged']['status'] == 'incomplete'
    assert items['data/recordings/unknown']['status'] == 'unknown'
    expected = [str(root.relative_to(tmp_path)) for root in empty]
    assert [name for name, item in items.items() if item['operation'] == 'delete'] == expected
    body = {'revision': report['revision']}
    assert client.post('/api/dataset/cleanup', json=body).status_code == 400
    assert client.post('/api/dataset/cleanup', json={**body, 'confirm': 'true'}).status_code == 422
    assert all(root.exists() for root in empty)
    body['confirm'] = True
    result = client.post('/api/dataset/cleanup', json=body).json()
    assert result['deleted'] == expected
    saved = tmp_path / result['quarantined']['data/recordings/damaged']
    assert (saved / 'meta/info.json').is_file() and not damaged.exists()
    assert not any('.incomplete' in item['root'] for item in client.post('/api/dataset/integrity').json()['items'])
    assert not any(root.exists() for root in empty)
    assert all(root.exists() for root in (partial, unknown, alias, nested))


def test_cleanup_rejects_running_jobs_and_changed_files(client, tmp_path):
    root = recording(tmp_path)
    report = client.post('/api/dataset/integrity', json={}).json()
    body = {'revision': report['revision'], 'confirm': True}
    jobs = [{'status': 'running'}]
    client.app.dependency_overrides[get_jobs] = lambda: SimpleNamespace(list=lambda **kwargs: jobs)
    assert client.post('/api/dataset/cleanup', json=body).status_code == 409
    jobs.clear()
    (root / 'new.mp4').write_bytes(b'video')
    assert client.post('/api/dataset/cleanup', json=body).status_code == 409
    assert (root / 'new.mp4').read_bytes() == b'video'
    assert (root / 'meta/info.json').is_file()


def test_cleanup_detects_replaced_meta_after_recheck(tmp_path):
    root = recording(tmp_path)
    data = tmp_path / 'data'
    _, candidates = inspect_datasets(data, {'sample': root})
    saved = root / 'meta-backup'
    (root / 'meta').rename(saved)
    (root / 'meta').symlink_to(saved)
    with pytest.raises((ValueError, OSError)):
        remove_empty(root, data, candidates['sample'])
    assert (saved / 'info.json').is_file()


def test_integrity_cross_checks_episode_shards_and_video(client, tmp_path):
    pa = pytest.importorskip('pyarrow')
    pq = pytest.importorskip('pyarrow.parquet')
    root = recording(tmp_path, episodes=1, frames=2)

    def write(name, columns):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        pq.write_table(pa.table(columns), path)

    def check():
        return client.post('/api/dataset/integrity', json={}).json()['items'][0]

    write('meta/tasks.parquet', {'task_index': [0]})
    write('meta/episodes/chunk-000/file-000.parquet', {
        'episode_index': [0], 'length': [2], 'data/chunk_index': [0], 'data/file_index': [0],
        'videos/cam/chunk_index': [0], 'videos/cam/file_index': [1],
    })
    data = 'data/chunk-000/file-000.parquet'
    write(data, {'episode_index': [0, 0]})
    assert '视频' in check()['reasons'][0]
    video = root / 'videos/cam/chunk-000/file-001.mp4'
    video.parent.mkdir(parents=True)
    av = pytest.importorskip('av')
    video.write_bytes(b'nonempty')
    assert check()['status'] == 'incomplete'
    with av.open(str(video), 'w') as output:
        stream = output.add_stream('mpeg4', rate=30)
        stream.width = stream.height = 32
        for _ in range(2):
            output.mux(stream.encode(av.VideoFrame(32, 32, 'yuv420p')))
        output.mux(stream.encode())
    assert check()['status'] == 'complete'
    write(data, {'episode_index': [0, 1]})
    assert check()['status'] == 'incomplete'
    assert check()['operation'] == 'quarantine'
    revision = client.post('/api/dataset/integrity').json()['revision']
    write(data, {'episode_index': [0, 0]})
    assert client.post('/api/dataset/cleanup', json={'revision': revision, 'confirm': True}).status_code == 409
    assert check()['status'] == 'complete'


def test_available_after_integrity_checks_and_changes(client, tmp_path, monkeypatch):
    from ilbench.data import history

    first = recording(tmp_path, 'first', 10, 20)
    second = recording(tmp_path, 'second', 12, 30)
    monkeypatch.setattr(routes_data, 'inspect_datasets', lambda data, roots: ({
        'items': [{'root': key, 'status': 'complete'} for key in sorted(roots)],
    }, {}))
    def available():
        return client.get('/api/dataset/available').json()['paths']

    assert not available()
    for _ in range(2):
        assert client.post('/api/dataset/integrity').status_code == 200
    assert available() == ['data/recordings/second', 'data/recordings/first']
    assert (tmp_path / 'var/dataset-history.json').exists()
    history.record({first: False}, 'quality')
    client.post('/api/dataset/integrity')
    assert available() == ['data/recordings/second']
    history.record({first: True}, 'quality')
    assert available()[0] == 'data/recordings/first'
    (first / 'meta/info.json').write_text('{}')
    second.rename(tmp_path / 'gone')
    assert not available()


def test_checked_settings_and_history_only_deletion(client, tmp_path):
    from ilbench.data import history

    root = recording(tmp_path, 'selected', 20, 200)
    settings = dict(repo_id='local/example', train_fraction=.65, val_fraction=.2, split_file=None)
    history.record({root: True}, 'quality', settings)
    path = 'data/recordings/selected'
    entry = client.get('/api/dataset/available').json()['entries'][path]
    assert entry['settings'] == settings
    url = '/api/dataset/history/delete'
    body = {'path': path, 'revision': entry['revision']}
    assert client.post(url, json=body).status_code == 400
    assert client.post(url, json={**body, 'confirm': True, 'revision': 'old'}).status_code == 400
    assert client.post(url, json={**body, 'confirm': True}).status_code == 200
    assert not history.available()
    assert (root / 'meta/info.json').exists()


def test_inference_preferences_are_not_dataset_checks(client, tmp_path):
    endpoint = '/api/dataset/inference'
    local = dict(root='unchecked', policy='bc', checkpoint='models/a.pt')
    assert client.post(endpoint, json=local).status_code == 200
    url = 'http://127.0.0.1:9000/predict'
    for _ in range(2):
        assert client.post(endpoint, json={'url': url}).status_code == 200
    for bad in ({'url': url, 'token': 'secret'}, {'url': url + '?token=secret'},
                {'url': 'https://secret@host/predict'}, {**local, 'policy': '../../bad'}):
        assert client.post(endpoint, json=bad).status_code >= 400
    assert 'secret' not in (tmp_path / 'var/dataset-history.json').read_text()
    data = client.get('/api/dataset/available').json()
    assert data['paths'] == []
    assert data['inference'] == dict(root='unchecked', repo_id='', split_file='', checkpoints={'bc': 'models/a.pt'}, url=url, urls=[url])
