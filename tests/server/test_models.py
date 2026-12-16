import shutil
import types
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ilbench import models, paths
from ilbench.config import load
from ilbench.paths import CONFIG_DIR
from ilbench.server.app import create_app
from ilbench.server.jobs.runner import Runner
from ilbench.server.jobs.store import JobStore
from ilbench.server.services import config_editor_service, model_service
from ilbench.server.services.job_service import JobService

BASE_URL = 'http://127.0.0.1'


def make_model(root, name, config=True, weights=True) -> Path:
    """在 root/models/<name> 造一个模型目录；config/weights 为 False 时留缺失文件。"""
    folder = Path(root) / 'models' / name
    folder.mkdir(parents=True)
    if config:
        (folder / 'config.json').write_text('{}')
    if weights:
        (folder / 'model.safetensors').write_text('weights')
    return folder


@pytest.fixture
def studio(tmp_path, monkeypatch):
    configs = tmp_path / 'configs'
    shutil.copytree(CONFIG_DIR, configs)
    project = tmp_path / 'project'
    (project / 'models').mkdir(parents=True)
    monkeypatch.setattr(paths, 'PROJECT_ROOT', project)
    monkeypatch.setattr(model_service, 'CONFIG_DIR', configs)
    monkeypatch.setattr(model_service, 'PROJECT_ROOT', project)
    monkeypatch.setattr(config_editor_service, 'CONFIG_DIR', configs)
    monkeypatch.setattr(config_editor_service, 'BACKUP_DIR', tmp_path / 'backups')
    service = JobService(store=JobStore(tmp_path / 'jobs'), runner=Runner())
    client = TestClient(create_app(service), base_url=BASE_URL)
    return types.SimpleNamespace(
        client=client,
        configs=configs,
        project=project,
        models_dir=project / 'models',
        backups=tmp_path / 'backups',
    )


def test_scan_lists_installed_models(tmp_path):
    make_model(tmp_path, 'smolvla_base')
    make_model(tmp_path, 'pi05_base', weights=False)
    make_model(tmp_path, 'lerobot')
    make_model(tmp_path, '.hidden')

    data = models.scan('smolvla', 'models/smolvla_base', tmp_path)

    assert data['policy'] == 'smolvla'
    assert data['expected'] == 'models/smolvla_base'
    assert data['needs_pretrained'] is True
    assert data['suggested'] == 'models/smolvla_base'
    assert data['configured']['name'] == 'policy.pretrained'
    assert data['configured']['status'] == 'ok'
    # 按名称排序，跳过 lerobot 缓存目录和 . 开头的目录
    assert [item['name'] for item in data['candidates']] == ['pi05_base', 'smolvla_base']
    assert [item['path'] for item in data['candidates']] == ['models/pi05_base', 'models/smolvla_base']
    assert data['candidates'][0]['status'] == 'incomplete'


def test_scan_without_models_dir_returns_empty(tmp_path):
    data = models.scan('bc', None, tmp_path)

    assert data['candidates'] == []
    assert data['configured'] is None
    assert data['suggested'] is None
    assert data['expected'] is None
    assert data['needs_pretrained'] is False


def test_scan_unknown_policy_raises(tmp_path):
    with pytest.raises(ValueError, match='未知策略'):
        models.scan('unknown_policy', None, tmp_path)


def test_suggested_prefers_configured_model(tmp_path):
    make_model(tmp_path, 'pi05_ft')

    data = models.scan('pi05', 'models/pi05_ft', tmp_path)

    assert data['configured']['status'] == 'ok'
    assert data['suggested'] == 'models/pi05_ft'


def test_suggested_falls_back_to_expected_dir(tmp_path):
    make_model(tmp_path, 'pi05_base')

    data = models.scan('pi05', None, tmp_path)

    assert data['configured'] is None
    assert data['suggested'] == 'models/pi05_base'


def test_suggested_uses_unique_matching_candidate(tmp_path):
    make_model(tmp_path, 'pi05-sft')

    data = models.scan('pi05', None, tmp_path)

    assert data['suggested'] == 'models/pi05-sft'


def test_suggested_none_when_candidates_ambiguous(tmp_path):
    make_model(tmp_path, 'pi05_a')
    make_model(tmp_path, 'pi05_b')

    assert models.scan('pi05', None, tmp_path)['suggested'] is None


def test_scan_endpoint_reports_configured_policy_model(studio):
    make_model(studio.project, 'smolvla_base')
    make_model(studio.project, 'pi05_base', config=False)

    response = studio.client.get('/api/models/scan', params={'policy': 'smolvla'})
    assert response.status_code == 200
    data = response.json()
    assert data['policy'] == 'smolvla'
    assert data['expected'] == 'models/smolvla_base'
    assert data['suggested'] == 'models/smolvla_base'
    assert data['needs_pretrained'] is True
    assert data['configured'] == {
        'name': 'policy.pretrained',
        'path': str(studio.models_dir / 'smolvla_base'),
        'status': 'ok',
        'detail': '本地模型目录包含 config.json 与权重',
    }
    assert [item['name'] for item in data['candidates']] == ['pi05_base', 'smolvla_base']


def test_scan_endpoint_rejects_unknown_policy(studio):
    response = studio.client.get('/api/models/scan', params={'policy': 'unknown_policy'})

    assert response.status_code == 400
    assert '未知策略' in response.json()['error']


def test_apply_without_save_only_inspects(studio):
    make_model(studio.project, 'pi05_base')
    before = (studio.configs / 'policy' / 'pi05.yaml').read_text()

    response = studio.client.post(
        '/api/models/apply',
        json={'policy': 'pi05', 'path': 'models/pi05_base', 'save': False},
    )
    assert response.status_code == 200
    assert response.json() == {
        'ok': True,
        'policy': 'pi05',
        'path': 'models/pi05_base',
        'status': 'ok',
        'detail': '本地模型目录包含 config.json 与权重',
        'saved': False,
        'file': None,
        'backup': None,
    }
    assert (studio.configs / 'policy' / 'pi05.yaml').read_text() == before
    assert not studio.backups.exists()


def test_apply_saves_suggested_path_and_keeps_comments(studio):
    make_model(studio.project, 'pi05_base')

    response = studio.client.post('/api/models/apply', json={'policy': 'pi05'})
    assert response.status_code == 200
    data = response.json()
    assert data['ok'] is True
    assert data['saved'] is True
    assert data['path'] == 'models/pi05_base'
    assert data['status'] == 'ok'
    assert data['file'] == 'configs/policy/pi05.yaml'
    assert data['backup'].startswith(str(studio.backups))

    text = (studio.configs / 'policy' / 'pi05.yaml').read_text()
    assert 'pretrained: models/pi05_base' in text
    assert '# [POLICY] local dir e.g. models/pi05_base, never a hub repo id' in text
    assert 'plugin: ilbench.policies.pi05:Plugin' in text
    assert load(['policy=pi05'], config_dir=studio.configs).policy.pretrained == 'models/pi05_base'


def test_apply_reports_missing_model_without_raising(studio):
    response = studio.client.post(
        '/api/models/apply',
        json={'policy': 'pi05', 'path': 'models/not-downloaded', 'save': False},
    )

    assert response.status_code == 200
    data = response.json()
    assert data['ok'] is False
    assert data['status'] == 'missing'
    assert '不存在' in data['detail']
    assert data['saved'] is False


def test_apply_without_path_or_candidate_returns_400(studio):
    response = studio.client.post('/api/models/apply', json={'policy': 'smolvla'})

    assert response.status_code == 400
    assert 'models/' in response.json()['error']
