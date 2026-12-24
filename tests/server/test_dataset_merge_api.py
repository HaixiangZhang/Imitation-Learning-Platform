"""Merge API guards, independent of optional Parquet/video dependencies."""

import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from ilbench.server.api import routes_data
from ilbench.server.app import create_app
from ilbench.server.services import dataset_merge as service

MERGE = '/api/dataset/merge'
CHECK = MERGE + '/check'
PATHS = {'first': 'data/a', 'second': 'data/b', 'output': 'combined'}


def write_info(root, frames=5, episodes=1):
    (root / 'meta').mkdir(parents=True)
    info = dict(total_frames=frames, total_episodes=episodes, fps=30)
    (root / 'meta/info.json').write_text(json.dumps(info))


@pytest.fixture
def studio(tmp_path, monkeypatch):
    data = tmp_path / 'data'
    monkeypatch.setattr(routes_data, 'PROJECT_ROOT', tmp_path)
    monkeypatch.setattr(routes_data, 'DATA_DIR', data)
    running = []
    app = create_app(SimpleNamespace(list=lambda **kwargs: running))
    client = TestClient(app, base_url='http://127.0.0.1')
    write_info(data / 'a')
    write_info(data / 'b')

    def merge(a, b, target):
        assert (a, b) == (data / 'a', data / 'b')
        assert not list(target.iterdir())
        write_info(target, frames=10, episodes=2)

    monkeypatch.setattr(service, 'validate_pair', lambda a, b: dict(episodes=2, frames=10, fps=30))
    monkeypatch.setattr(service, 'merge_pair', merge)
    monkeypatch.setattr(service, 'inspect_datasets', lambda data, roots: ({'items': []}, {}))
    return SimpleNamespace(client=client, data=data, target=data / 'recordings/combined', running=running)


def confirmed(studio):
    res = studio.client.post(CHECK, json=PATHS)
    assert res.status_code == 200
    return dict(PATHS, revision=res.json()['revision'], confirm=True)


def test_merge_creates_new_dataset_only_after_confirmation(studio):
    client = studio.client
    body = confirmed(studio)
    assert not studio.target.parent.exists()
    assert client.post(MERGE, json={**body, 'confirm': False}).status_code == 400
    assert client.post(MERGE, json={**body, 'confirm': 'true'}).status_code == 422
    assert not studio.target.exists()
    result = client.post(MERGE, json=body)
    assert result.status_code == 200
    assert result.json() == dict(first='data/a', second='data/b', output='data/recordings/combined',
                                 episodes=2, frames=10, fps=30, revision=body['revision'])
    assert (studio.target / 'meta/info.json').is_file()
    assert client.post(MERGE, json=body).status_code == 409
    assert not list(studio.target.parent.glob('.merge-*'))


def test_merge_absolute_source_and_explicit_destination(studio):
    body = dict(PATHS, first=str(studio.data / 'a'), output=str(studio.data / 'new/out'))
    report = studio.client.post(CHECK, json=body).json()
    assert report['first'] == 'data/a' and report['output'] == 'data/new/out'
    assert not (studio.data / 'new').exists()


@pytest.mark.parametrize('change', [
    {'first': 'data/b'}, {'first': 'data/missing'}, {'output': 'data/a/child'},
    {'output': 'data/other/child'}, {'output': 'elsewhere/out'}, {'output': 'data/../data/out'},
    {'output': 'data/link/out'}, {'first': 'data/link'}, {'output': ''},
])
def test_invalid_merge_paths(studio, change):
    write_info(studio.data / 'other')
    (studio.data / 'link').symlink_to(studio.data / 'other', target_is_directory=True)
    assert studio.client.post(CHECK, json={**PATHS, **change}).status_code == 400


def test_merge_rechecks_job_revision_and_space(studio, monkeypatch):
    body = confirmed(studio)
    studio.running.append({})
    assert studio.client.post(MERGE, json=body).status_code == 409
    studio.running.clear()
    assert studio.client.post(MERGE, json=dict(body, output='changed')).status_code == 409
    (studio.data / 'a/added').write_text('x')
    assert studio.client.post(MERGE, json=body).status_code == 409
    monkeypatch.setattr(service.shutil, 'disk_usage', lambda path: SimpleNamespace(free=0))
    assert studio.client.post(CHECK, json=PATHS).status_code == 400
    assert not studio.target.exists()


def test_merge_rejects_links_and_incomplete_sources(studio, monkeypatch):
    link = studio.data / 'a/media'
    link.symlink_to(studio.data / 'b', target_is_directory=True)
    assert studio.client.post(CHECK, json=PATHS).status_code == 400
    link.unlink()
    item = dict(root='数据集 B', status='incomplete', reasons=['缺少视频'])
    monkeypatch.setattr(service, 'inspect_datasets', lambda data, roots: ({'items': [item]}, {}))
    response = studio.client.post(CHECK, json=PATHS)
    assert response.status_code == 400 and '缺少视频' in response.json()['error']
    assert not studio.target.exists()


@pytest.mark.parametrize('failure', ['io', 'counts', 'changed', 'exists'])
def test_merge_discards_partial_result(studio, monkeypatch, failure):
    def interrupted(a, b, dest):
        merge(a, b, dest)
        if failure == 'io':
            raise OSError('disk full')
        if failure == 'counts':
            (dest / 'meta/info.json').write_text('{}')
        if failure == 'changed':
            (a / 'external-update').touch()
        if failure == 'exists':
            studio.target.mkdir()
            (studio.target / 'original').touch()

    merge = service.merge_pair
    monkeypatch.setattr(service, 'merge_pair', interrupted)
    res = studio.client.post(MERGE, json=confirmed(studio))
    assert res.status_code == (409 if failure in ('changed', 'exists') else 400)
    if failure == 'exists':
        assert (studio.target / 'original').is_file()
    else:
        assert not studio.target.exists()
    assert not list(studio.target.parent.glob('.merge-*'))
    for source in ('a', 'b'):
        assert json.loads((studio.data / source / 'meta/info.json').read_text())['total_frames'] == 5
