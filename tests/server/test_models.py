import json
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
        (folder / 'config.json').write_text(json.dumps({'type': 'pi05' if name.startswith('pi05') else 'smolvla'}))
    if weights:
        header = b'{"w":{"dtype":"F32","shape":[1],"data_offsets":[0,4]}}'.ljust(64)
        (folder / 'model.safetensors').write_bytes(len(header).to_bytes(8, 'little') + header + bytes(4))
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
    monkeypatch.setattr(model_service, 'VAR_DIR', project / 'var')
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
    assert data['models_dir'] == str(studio.models_dir)
    assert data['policy'] == 'smolvla'
    assert data['expected'] == 'models/smolvla_base'
    assert data['suggested'] == 'models/smolvla_base'
    assert data['needs_pretrained'] is True
    assert data['configured'] == {
        'name': 'policy.pretrained',
        'size_bytes': 76,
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


def test_incomplete_or_outside_model_never_saved(studio):
    folder = make_model(studio.project, 'pi05_base')
    (folder / 'model.safetensors').write_bytes(b'version https://git-lfs.github.com/spec/v1\n')
    file = studio.configs / 'policy/pi05.yaml'
    before = file.read_bytes()
    for path in ['models/pi05_base', 'models/../outside']:
        result = studio.client.post('/api/models/apply', json={'policy': 'pi05', 'path': path, 'save': True})
        assert result.status_code == 200
        assert not result.json()['saved'] and not result.json()['ok']
    assert file.read_bytes() == before and not studio.backups.exists()


def test_checkpoint_service_checks_known_roots(studio):
    folder = studio.project / 'var/jobs/abc/output'
    folder.mkdir(parents=True)
    (folder / 'bc.pt').write_bytes(b'bad')
    response = studio.client.get('/api/models/checkpoints?policy=bc')
    assert response.status_code == 200
    [candidate] = response.json()['candidates']
    assert candidate['path'] == 'var/jobs/abc/output/bc.pt'
    assert candidate['status'] == 'incomplete'
    assert studio.client.get('/api/models/checkpoints?policy=unknown').status_code == 400


def test_open_models_only_fixed_folder(studio, monkeypatch):
    calls = []
    monkeypatch.setattr(model_service.subprocess, 'run', lambda args, **kw: calls.append(args))
    url = '/api/models/open-folder'
    assert studio.client.post(url, json={'path': '/tmp'}).status_code == 400
    assert studio.client.post(url + '?path=/tmp', json={}).status_code == 400
    assert studio.client.post(url, content='{}').status_code in (415, 422)
    assert not calls
    assert studio.client.post(url, json={}).json() == {'ok': True}
    assert calls == [['open' if model_service.sys.platform == 'darwin' else 'xdg-open', str(studio.models_dir)]]
    studio.models_dir.rmdir()
    assert studio.client.post(url, json={}).status_code == 400
    studio.models_dir.symlink_to(studio.project)
    assert studio.client.post(url, json={}).status_code == 400
    assert len(calls) == 1


def test_open_models_desktop_unavailable(studio, monkeypatch):
    def unavailable(*args, **kwargs):
        raise OSError('no display')

    monkeypatch.setattr(model_service.subprocess, 'run', unavailable)
    response = studio.client.post('/api/models/open-folder', json={})
    assert response.status_code == 400
    assert '手动打开' in response.json()['error']


def test_save_vision_pair_and_rollback(studio, monkeypatch):
    base = make_model(studio.project, 'smolvla_base')
    companion = make_model(studio.project, 'vision with spaces')
    (companion / 'config.json').write_text('{"model_type":"smolvlm"}')
    (companion / 'tokenizer.json').write_text('{}')
    (companion / 'processor_config.json').write_text('{}')
    cfg, proc = base / 'config.json', base / 'policy_preprocessor.json'
    cfg.write_text('{"type":"smolvla","vlm_model_name":"org/vision","other":true}')
    proc.write_text('{"steps":[{"registry_name":"tokenizer_processor","config":{"tokenizer_name":"old"}}]}')
    originals = [cfg.read_text(), proc.read_text()]
    payload = {'base': 'models/smolvla_base', 'dependency': str(companion)}
    url = '/api/models/dependency'
    for bad in ('models/../models/vision with spaces', str(studio.project), 'models/smolvla_base'):
        assert studio.client.post(url, json={**payload, 'dependency': bad}).status_code == 400
    replace = config_editor_service.os.replace

    def fail_second(src, target):
        if target == proc:
            raise OSError('模拟写入失败')
        replace(src, target)

    with monkeypatch.context() as patch:
        patch.setattr(config_editor_service.os, 'replace', fail_second)
        with pytest.raises(OSError):
            model_service.save_dependency(**payload)
    assert [cfg.read_text(), proc.read_text()] == originals
    response = studio.client.post(url, json=payload)
    assert response.status_code == 200
    backup = Path(response.json()['backup'])
    assert [(backup / p.name).read_text() for p in (cfg, proc)] == originals
    assert json.loads(cfg.read_text()) == {'type': 'smolvla', 'vlm_model_name': str(companion), 'other': True}
    assert json.loads(proc.read_text())['steps'][0]['config']['tokenizer_name'] == str(companion)
    assert studio.client.post(url, json=payload).json()['backup'] is None
