import json

import pytest
from fastapi.testclient import TestClient

from ilbench.server.api import routes_layout
from ilbench.server.app import create_app


@pytest.fixture
def layout(tmp_path, monkeypatch):
    monkeypatch.setattr(routes_layout, 'PROJECT_ROOT', tmp_path)
    path = tmp_path / 'web/src/layout.defaults.json'
    path.parent.mkdir(parents=True)
    path.write_text('{"width":232,"collapsed":false,"pages":{}}')
    client = TestClient(create_app(), base_url='http://127.0.0.1')
    return client, path


def test_layout_saved_to_source_and_merged(layout):
    client, path = layout
    payload = dict(page='/inspect', width=248, collapsed=True,
                   layout={'split': 380, 'panels': {'preview': {'height': 317}}})
    assert client.post('/api/layout', json=payload).status_code == 200
    assert client.post('/api/layout', json={**payload, 'page': '/record', 'width': 264}).is_success
    saved = json.loads(path.read_text())
    assert saved['width'] == 264
    assert saved['pages'] == {'/inspect': payload['layout'], '/record': payload['layout']}
    assert client.get('/api/layout').json()['pages']['/inspect']['split'] == 380


def test_layout_rejects_invalid_input_and_symlink(layout):
    client, path = layout
    before = path.read_bytes()
    body = dict(page='/inspect', width=250, collapsed=False, layout={'panels': {}})
    for extra in ({'page': '../'}, {'width': 5}, {'path': 'foo'}, {'collapsed': 'true'},
                  {'layout': {'panels': {'bad;': {}}}}):
        assert client.post('/api/layout', json={**body, **extra}).status_code == 422
    target = path.rename(path.with_suffix('.other'))
    path.symlink_to(target)
    assert client.post('/api/layout', json=body).status_code == 409
    assert target.read_bytes() == before


def test_save_layout_keeps_other_pages_and_start_after_restart(layout):
    client, path = layout
    record = {'folded': True, 'split': 400, 'panels': {'record-parameters': {'width': 350}}}
    body = dict(page='/inspect', width=277, collapsed=True, layout={'panels': {}}, changes={'/record': record})
    assert client.post('/api/layout', json=body).is_success
    reopened = TestClient(create_app(), base_url='http://127.0.0.1').get('/api/layout').json()
    assert reopened['start'] == '/inspect'
    assert reopened['pages']['/record']['folded']
    assert reopened['pages']['/record']['split'] == 400
    assert json.loads(path.read_text())['pages']['/record'] == record


def test_training_split_saved_independently(layout):
    client, path = layout
    train = {'split': 340, 'tuningWidth': 376, 'folded': True, 'panels': {}}
    payload = dict(page='/train', width=232, collapsed=False, layout=train)
    assert client.post('/api/layout', json=payload).is_success
    assert json.loads(path.read_text())['pages']['/train'] == train
    train['tuningWidth'] = 0
    assert client.post('/api/layout', json=payload).status_code == 422
