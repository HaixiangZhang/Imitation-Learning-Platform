"""单集编辑 API，模拟视频处理并验证事务边界。"""

import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from ilbench.server.api import routes_data
from ilbench.server.app import create_app
from ilbench.server.services import dataset_edit, dataset_merge

EDIT = '/api/dataset/edit'
CHECK = EDIT + '/check'
REPAIR = {'source': 'data/input', 'operation': 'repair'}
DELETE = {'source': 'data/input', 'operation': 'delete', 'episode': 2}


def info(folder, episodes):
    (folder / 'meta').mkdir(parents=True)
    payload = dict(total_episodes=episodes, total_frames=episodes * 10, fps=30)
    (folder / 'meta/info.json').write_text(json.dumps(payload))


@pytest.fixture
def studio(tmp_path, monkeypatch):
    data = tmp_path / 'data'
    source = data / 'input'
    info(source, 3)
    monkeypatch.setattr(routes_data, 'PROJECT_ROOT', tmp_path)
    monkeypatch.setattr(routes_data, 'DATA_DIR', data)
    running, calls = [], []
    app = create_app(SimpleNamespace(list=lambda **kwargs: running))
    client = TestClient(app, base_url='http://127.0.0.1')

    def check(root, operation, episode):
        assert root == source
        episodes = 2 if operation == 'delete' else 3
        return dict(episodes=episodes, frames=10 * episodes, fps=30, status='ready', issues=['诊断'])

    def write(root, destination, episode=None):
        assert root == source and not list(destination.iterdir())
        calls.append(episode)
        info(destination, 3 if episode is None else 2)

    monkeypatch.setattr(dataset_edit, 'check_edit', check)
    monkeypatch.setattr(dataset_edit, 'repair_dataset', write)
    monkeypatch.setattr(dataset_edit, 'drop_episode', write)
    monkeypatch.setattr(dataset_merge, 'inspect_datasets', lambda data, roots: ({'items': []}, {}))
    return SimpleNamespace(client=client, data=data, root=source, running=running, calls=calls)


@pytest.mark.parametrize('body, name', [
    (REPAIR, 'recordings/input_repaired'), (dict(DELETE, output=''), 'recordings/input_without_2'),
    (dict(REPAIR, output='custom'), 'recordings/custom'), (dict(DELETE, output='data/copy'), 'copy'),
])
def test_edit_only_publishes_confirmed_copy(studio, body, name):
    report = studio.client.post(CHECK, json=body).json()
    target = studio.data / name
    assert report['status'] == 'ready' and report['output'] == 'data/' + name
    assert report['episode'] == body.get('episode')
    assert not target.exists() and not studio.calls
    request = dict(body, revision=report['revision'])
    assert studio.client.post(EDIT, json=request).status_code == 400
    assert studio.client.post(EDIT, json=dict(request, confirm=1)).status_code == 422
    assert studio.client.post(EDIT, json=dict(request, confirm=True)).json() == report
    assert studio.calls == [body.get('episode')]
    assert json.loads((target / 'meta/info.json').read_text())['total_frames'] == report['frames']
    assert json.loads((studio.root / 'meta/info.json').read_text())['total_frames'] == 30


@pytest.mark.parametrize('status', ['clean', 'blocked'])
def test_edit_noop_or_blocked_cannot_execute(studio, monkeypatch, status):
    summary = dict(episodes=3, frames=30, fps=30, status=status, issues=['无需修复或源损坏'])
    monkeypatch.setattr(dataset_edit, 'check_edit', lambda *args: summary)
    report = studio.client.post(CHECK, json=REPAIR).json()
    assert report['status'] == status and report['issues'] == summary['issues']
    req = dict(REPAIR, confirm=True, revision=report['revision'])
    assert studio.client.post(EDIT, json=req).status_code == 409
    assert not studio.calls


def test_edit_keeps_diagnosis_on_collision_and_rechecks_output(studio):
    report = studio.client.post(CHECK, json=REPAIR).json()
    target = studio.data / 'recordings/input_repaired'
    target.mkdir(parents=True)
    blocked = studio.client.post(CHECK, json=REPAIR).json()
    assert blocked['status'] == 'blocked' and '诊断' in blocked['issues']
    assert '已存在' in blocked['issues'][-1]
    req = dict(REPAIR, confirm=True, revision=report['revision'])
    assert studio.client.post(EDIT, json=req).status_code == 409
    assert not studio.calls and not list(target.iterdir())


def test_edit_binds_operation_episode_output_and_source(studio):
    body = dict(DELETE, output='fixed')
    report = studio.client.post(CHECK, json=body).json()
    req = dict(body, confirm=True, revision=report['revision'])
    for change in ({'episode': 1}, {'operation': 'repair', 'episode': None}, {'output': 'changed'}):
        assert studio.client.post(EDIT, json={**req, **change}).status_code == 409
    studio.running.append({})
    assert studio.client.post(EDIT, json=req).status_code == 409
    studio.running.clear()
    (studio.root / 'changed').touch()
    assert studio.client.post(EDIT, json=req).status_code == 409
    assert not studio.calls


def test_edit_guards_paths_and_episode(studio):
    (studio.data / 'alias').symlink_to(studio.root, target_is_directory=True)
    for output in ('outside/out', 'data/input/nested'):
        assert studio.client.post(CHECK, json=dict(REPAIR, output=output)).json()['status'] == 'blocked'
    for change in ({'output': 'data/../out'}, {'output': 'data/alias/out'}, {'source': 'data/alias'},
                   {'episode': 0}, {'episode': None}):
        assert studio.client.post(CHECK, json={**DELETE, **change}).status_code == 400
    assert studio.client.post(CHECK, json=dict(DELETE, episode=True)).status_code == 422
    assert not studio.calls


def test_edit_incomplete_copy_is_not_published(studio, monkeypatch):
    report = studio.client.post(CHECK, json=DELETE).json()
    item = dict(root='结果', status='incomplete', reasons=['缺少视频'])
    monkeypatch.setattr(dataset_merge, 'inspect_datasets', lambda data, roots: ({'items': [item]}, {}))
    req = dict(DELETE, confirm=True, revision=report['revision'])
    assert studio.client.post(EDIT, json=req).status_code == 400
    assert not list((studio.data / 'recordings').iterdir())
