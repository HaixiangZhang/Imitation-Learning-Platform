import os
import types

import pytest
from fastapi.testclient import TestClient

from ilbench.server.api import routes_docs
from ilbench.server.app import create_app
from ilbench.server.jobs.runner import Runner
from ilbench.server.jobs.store import JobStore
from ilbench.server.services import docs_service
from ilbench.server.services.job_service import JobService

BASE_URL = 'http://127.0.0.1'


@pytest.fixture
def studio(tmp_path, monkeypatch):
    docs = tmp_path / 'docs'
    docs.mkdir()
    (docs / 'B.md').write_text('# b\n', encoding='utf-8')
    (docs / 'API.md').write_text('# api\n', encoding='utf-8')
    (docs / 'notes.txt').write_text('not markdown', encoding='utf-8')
    (docs / 'sub').mkdir()
    (docs / 'sub' / 'inner.md').write_text('# inner\n', encoding='utf-8')
    backups = tmp_path / 'var' / 'docs-backups'
    monkeypatch.setattr(routes_docs, 'DOCS_ROOT', docs)
    monkeypatch.setattr(routes_docs, 'BACKUP_DIR', backups)
    service = JobService(store=JobStore(tmp_path / 'jobs'), runner=Runner())
    client = TestClient(create_app(service), base_url=BASE_URL)
    return types.SimpleNamespace(client=client, docs=docs, backups=backups, tmp=tmp_path)


def test_list_only_markdown_plain_files_sorted(studio):
    data = studio.client.get('/api/docs').json()

    assert [item['name'] for item in data['files']] == ['API.md', 'B.md']
    entry = data['files'][0]
    assert entry['size'] == len('# api\n'.encode())
    assert isinstance(entry['modified'], int)
    assert entry['modified'] == int((studio.docs / 'API.md').stat().st_mtime)


def test_list_without_docs_dir_returns_empty(tmp_path, monkeypatch):
    monkeypatch.setattr(routes_docs, 'DOCS_ROOT', tmp_path / 'missing')
    service = JobService(store=JobStore(tmp_path / 'jobs'), runner=Runner())
    client = TestClient(create_app(service), base_url=BASE_URL)

    assert client.get('/api/docs').json() == {'files': []}


def test_read_doc(studio):
    data = studio.client.get('/api/docs/API.md').json()

    assert data['name'] == 'API.md'
    assert data['content'] == '# api\n'
    assert data['modified'] == int((studio.docs / 'API.md').stat().st_mtime)


def test_read_missing_doc_returns_404(studio):
    response = studio.client.get('/api/docs/MISSING.md')

    assert response.status_code == 404
    assert 'MISSING.md' in response.json()['error']


def test_read_rejects_invalid_names(studio):
    # 带 / 的路径（含 %2F 编码的 ../）不会被 {name} 路由匹配；这里覆盖能进入路由的非法名。
    for name in ('notes.txt', 'no-extension', 'API.md.bak'):
        response = studio.client.get(f'/api/docs/{name}')
        assert response.status_code == 400, name
        assert 'error' in response.json()


def test_service_rejects_traversal_and_non_markdown(tmp_path):
    docs = tmp_path / 'docs'
    docs.mkdir()
    (tmp_path / 'secret.md').write_text('# secret\n')

    for name in ('../secret.md', '../docs/API.md', '/etc/passwd.md', 'docs/../secret.md'):
        with pytest.raises(ValueError):
            docs_service.read_doc(docs, name)
    with pytest.raises(ValueError):
        docs_service.read_doc(docs, 'secret.txt')


def test_service_rejects_symlink_escape(tmp_path):
    docs = tmp_path / 'docs'
    docs.mkdir()
    outside = tmp_path / 'outside'
    outside.mkdir()
    (outside / 'API.md').write_text('# outside\n')
    (docs / 'API.md').symlink_to(outside / 'API.md')

    assert docs_service.list_docs(docs) == []
    with pytest.raises(ValueError, match='docs/'):
        docs_service.read_doc(docs, 'API.md')


def test_save_updates_content_mtime_and_backs_up(studio):
    target = studio.docs / 'API.md'
    os.utime(target, (1600000000, 1600000000))

    response = studio.client.post('/api/docs/API.md', json={'content': '# 新内容\n'})
    assert response.status_code == 200
    data = response.json()

    assert data['ok'] is True
    assert data['name'] == 'API.md'
    assert data['modified'] > 1600000000
    assert target.read_text(encoding='utf-8') == '# 新内容\n'
    assert data['modified'] == int(target.stat().st_mtime)

    backup = studio.backups / os.path.basename(data['backup'])
    assert backup.is_file()
    assert backup.read_text(encoding='utf-8') == '# api\n'
    assert data['backup'].endswith(backup.name)


def test_save_reports_relative_backup_when_under_project_root(studio, monkeypatch):
    monkeypatch.setattr(routes_docs, 'PROJECT_ROOT', studio.tmp)

    data = studio.client.post('/api/docs/B.md', json={'content': '# b2\n'}).json()

    assert data['backup'].startswith('var/docs-backups/B.md.')
    assert (studio.backups / data['backup'].rsplit('/', 1)[1]).is_file()


def test_save_missing_doc_returns_404(studio):
    response = studio.client.post('/api/docs/MISSING.md', json={'content': 'x'})

    assert response.status_code == 404
    assert not (studio.docs / 'MISSING.md').exists()


def test_save_rejects_too_long_content(studio):
    response = studio.client.post('/api/docs/API.md', json={'content': 'x' * (docs_service.MAX_BYTES + 1)})

    assert response.status_code == 400
    assert '512KB' in response.json()['error']
    assert (studio.docs / 'API.md').read_text(encoding='utf-8') == '# api\n'
    assert not studio.backups.exists()


def test_save_rejects_non_string_content(studio):
    response = studio.client.post('/api/docs/API.md', json={'content': 123})

    assert response.status_code == 422
    assert (studio.docs / 'API.md').read_text(encoding='utf-8') == '# api\n'
