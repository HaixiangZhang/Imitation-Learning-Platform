import hashlib
import os
import shutil
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ilbench.paths import CONFIG_DIR
from ilbench.server.api.schemas import ConfigSaveFile
from ilbench.server.app import create_app
from ilbench.server.jobs.runner import Runner
from ilbench.server.jobs.store import JobStore
from ilbench.server.services import config_editor_service, config_service
from ilbench.server.services.config_service import resolve
from ilbench.server.services.job_service import JobService


@pytest.fixture
def client(tmp_path, monkeypatch):
    configs = tmp_path / 'configs'
    shutil.copytree(CONFIG_DIR, configs)
    monkeypatch.setattr(config_editor_service, 'CONFIG_DIR', configs)
    monkeypatch.setattr(config_editor_service, 'BACKUP_DIR', tmp_path / 'backups')
    service = JobService(store=JobStore(tmp_path / 'jobs'), runner=Runner())
    return TestClient(create_app(service), base_url="http://127.0.0.1")


def test_workspace_maps_sources(client):
    data = client.get('/api/config/workspace', params={'policy': 'bc'}).json()
    params = {item['path']: item for item in data['params']}

    port = params['robot.args.port']
    assert port['file'] == 'configs/robot/dm_follower.yaml'
    assert port['local_path'] == 'args.port'
    assert port['line'] == 4
    assert port['value'] == resolve('bc')[0]['robot']['args']['port']
    assert port['shared'] is True

    assert params['train.steps']['file'] == 'configs/train/bc.yaml'
    assert params['train.steps']['shared'] is False
    assert params['inference.execute']['protected'] is True

    files = {item['path']: item for item in data['files']}
    assert 'configs/config.yaml' in files
    assert files['configs/config.yaml']['content'].startswith('defaults:')
    assert len(files['configs/config.yaml']['hash']) == 64


def test_workspace_matches_runtime_loader():
    for name in ('act', 'bc', 'pi05'):
        assert config_editor_service.workspace(name)['config'] == resolve(name)[0]


def test_patch_preserves_comments(client):
    path = 'configs/robot/dm_follower.yaml'
    content = (CONFIG_DIR / 'robot' / 'dm_follower.yaml').read_text()
    response = client.post(
        '/api/config/patch',
        json={'file': path, 'path': 'args.baudrate', 'value': 1000000, 'content': content},
    )
    assert response.status_code == 200
    updated = response.json()['content']
    assert 'baudrate: 1000000' in updated
    assert 'gripper_closed_pos: -5.23' in updated


def test_preview_reports_invalid_draft(client):
    content = (CONFIG_DIR / 'train' / 'bc.yaml').read_text()
    broken = content.replace('steps: 50000', 'steps: 0')

    ok = client.post('/api/config/preview', json={'policy': 'bc', 'files': {}}).json()
    assert ok['ok'] is True

    bad = client.post(
        '/api/config/preview',
        json={'policy': 'bc', 'files': {'configs/train/bc.yaml': broken}},
    ).json()
    assert bad['ok'] is False
    assert 'invalid training settings' in bad['error']


def test_save_writes_backup_and_detects_conflict(client, tmp_path):
    workspace = client.get('/api/config/workspace', params={'policy': 'bc'}).json()
    files = {item['path']: item for item in workspace['files']}
    target = files['configs/train/bc.yaml']
    updated = target['content'].replace('steps: 50000', 'steps: 1234')

    saved = client.post(
        '/api/config/save',
        json={
            'policy': 'bc',
            'files': [{'path': target['path'], 'content': updated, 'hash': target['hash']}],
        },
    )
    assert saved.status_code == 200
    assert saved.json()['config']['train']['steps'] == 1234
    assert (config_editor_service.CONFIG_DIR / 'train' / 'bc.yaml').read_text() == updated

    backup = (tmp_path / 'backups').glob('*/train/bc.yaml')
    assert next(backup).read_text() == target['content']

    conflict = client.post(
        '/api/config/save',
        json={
            'policy': 'bc',
            'files': [{'path': target['path'], 'content': updated, 'hash': target['hash']}],
        },
    )
    assert conflict.status_code == 409
    assert 'configs/train/bc.yaml' in conflict.json()['error']


def test_protected_fields_match_config_service(client):
    data = client.get('/api/config/workspace', params={'policy': 'bc'}).json()
    params = {item['path']: item for item in data['params']}

    assert config_editor_service.PROTECTED == config_service.PROTECTED
    assert config_editor_service.PROTECTED_PREFIXES == config_service.PROTECTED_PREFIXES
    assert params['inference.execute']['protected'] is True
    assert params['backend.train_command']['protected'] is True
    assert params['policy.plugin']['protected'] is True
    assert params['policy.name']['protected'] is False


def test_save_multiple_files(client, tmp_path):
    workspace = client.get('/api/config/workspace', params={'policy': 'bc'}).json()
    files = {item['path']: item for item in workspace['files']}
    root = config_editor_service.CONFIG_DIR
    config_file = files['configs/config.yaml']
    train_file = files['configs/train/bc.yaml']

    response = client.post(
        '/api/config/save',
        json={
            'policy': 'bc',
            'files': [
                {
                    'path': config_file['path'],
                    'content': config_file['content'].replace('seed: 42', 'seed: 7'),
                    'hash': config_file['hash'],
                },
                {
                    'path': train_file['path'],
                    'content': train_file['content'].replace('steps: 50000', 'steps: 2048'),
                    'hash': train_file['hash'],
                },
            ],
        },
    )
    assert response.status_code == 200
    assert response.json()['config']['seed'] == 7
    assert response.json()['config']['train']['steps'] == 2048
    assert 'seed: 7' in (root / 'config.yaml').read_text()
    assert 'steps: 2048' in (root / 'train' / 'bc.yaml').read_text()

    backup = Path(response.json()['backup'])
    assert backup.parent == tmp_path / 'backups'
    assert (backup / 'config.yaml').read_text() == config_file['content']
    assert (backup / 'train' / 'bc.yaml').read_text() == train_file['content']
    assert not list(root.rglob('.config-*.yaml'))


def test_save_rejects_file_outside_workspace(client):
    workspace = client.get('/api/config/workspace', params={'policy': 'bc'}).json()
    assert 'configs/train/act.yaml' not in {item['path'] for item in workspace['files']}
    content = (config_editor_service.CONFIG_DIR / 'train' / 'act.yaml').read_text()

    response = client.post(
        '/api/config/save',
        json={
            'policy': 'bc',
            'files': [
                {
                    'path': 'configs/train/act.yaml',
                    'content': content,
                    'hash': hashlib.sha256(content.encode('utf-8')).hexdigest(),
                }
            ],
        },
    )
    assert response.status_code == 400
    assert 'workspace' in response.json()['error']


def test_save_rejects_symlink(client):
    root = config_editor_service.CONFIG_DIR
    link = root / 'train' / 'bc-link.yaml'
    link.symlink_to(root / 'train' / 'bc.yaml')
    content = link.read_text()

    response = client.post(
        '/api/config/save',
        json={
            'policy': 'bc',
            'files': [
                {
                    'path': 'configs/train/bc-link.yaml',
                    'content': content,
                    'hash': hashlib.sha256(content.encode('utf-8')).hexdigest(),
                }
            ],
        },
    )
    assert response.status_code == 400
    assert '符号链接' in response.json()['error']


def test_save_validates_every_dirty_file_before_writing(client):
    workspace = client.get('/api/config/workspace', params={'policy': 'bc'}).json()
    files = {item['path']: item for item in workspace['files']}
    root = config_editor_service.CONFIG_DIR
    config_file = files['configs/config.yaml']
    train_file = files['configs/train/bc.yaml']
    before = {rel: (root / rel).read_text() for rel in ('config.yaml', 'train/bc.yaml')}

    response = client.post(
        '/api/config/save',
        json={
            'policy': 'bc',
            'files': [
                {
                    'path': config_file['path'],
                    'content': config_file['content'].replace('seed: 42', 'seed: 7'),
                    'hash': config_file['hash'],
                },
                {'path': train_file['path'], 'content': 'steps: [oops', 'hash': train_file['hash']},
            ],
        },
    )
    assert response.status_code == 400
    assert {rel: (root / rel).read_text() for rel in before} == before


def test_save_rolls_back_when_replace_fails(client, monkeypatch):
    workspace = client.get('/api/config/workspace', params={'policy': 'bc'}).json()
    files = {item['path']: item for item in workspace['files']}
    root = config_editor_service.CONFIG_DIR
    config_file = files['configs/config.yaml']
    train_file = files['configs/train/bc.yaml']
    before = {rel: (root / rel).read_text() for rel in ('config.yaml', 'train/bc.yaml')}

    replace = os.replace
    failed = []

    def flaky(source, destination):
        if not failed and Path(destination).name == 'bc.yaml':
            failed.append(destination)
            raise OSError('disk full')
        return replace(source, destination)

    monkeypatch.setattr(config_editor_service.os, 'replace', flaky)
    with pytest.raises(OSError):
        config_editor_service.save(
            'bc',
            [
                ConfigSaveFile(
                    path=config_file['path'],
                    content=config_file['content'].replace('seed: 42', 'seed: 7'),
                    hash=config_file['hash'],
                ),
                ConfigSaveFile(
                    path=train_file['path'],
                    content=train_file['content'].replace('steps: 50000', 'steps: 2048'),
                    hash=train_file['hash'],
                ),
            ],
        )

    assert {rel: (root / rel).read_text() for rel in before} == before
    assert not list(root.rglob('.config-*.yaml'))


def test_concurrent_save_only_one_wins(client, monkeypatch):
    workspace = client.get('/api/config/workspace', params={'policy': 'bc'}).json()
    files = {item['path']: item for item in workspace['files']}
    target = files['configs/train/bc.yaml']
    updated = target['content'].replace('steps: 50000', 'steps: 1234')

    backup = config_editor_service._backup

    def slow(entries):
        time.sleep(0.1)
        return backup(entries)

    monkeypatch.setattr(config_editor_service, '_backup', slow)
    results = []

    def worker():
        try:
            config_editor_service.save(
                'bc',
                [ConfigSaveFile(path=target['path'], content=updated, hash=target['hash'])],
            )
            results.append('saved')
        except config_editor_service.ConfigConflict:
            results.append('conflict')

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sorted(results) == ['conflict', 'saved']
    assert (config_editor_service.CONFIG_DIR / 'train' / 'bc.yaml').read_text() == updated


def test_rejects_path_escape(client):
    response = client.post(
        '/api/config/patch',
        json={'file': '../secrets.yaml', 'path': 'a', 'value': 1},
    )
    assert response.status_code == 400
    assert '非法配置路径' in response.json()['error']


def test_impact(client):
    data = client.get('/api/config/impact', params={'path': 'configs/dataset/default.yaml'}).json()
    assert data['shared'] is True
    assert 'bc' in data['policies']


@pytest.mark.parametrize('content, path, value, expected', [
    ('# 说明\nsteps:   50   # keep\nlist: [1,2,3]', 'steps', 500, 'steps:   500   # keep'),
    ("name: 'old'  # 保留\r\nitems: [x,y]\r\n", 'name', 'new', "name: 'new'  # 保留"),
    ('items: [old,next]\n', 'items.0', 'a,b', 'items: ["a,b",next]'),
    ('items: [1,2,  3]  # keep\nname: "x"\n', 'items.1', 42, 'items: [1,42,  3]  # keep'),
])
def test_patch_changes_only_target_scalar(client, content, path, value, expected):
    updated = config_editor_service.patch('train/bc.yaml', path, value, content)['content']
    original = next(line for line in content.splitlines() if line.startswith(path.split('.')[0] + ':'))
    assert updated == content.replace(original, expected)


def test_workspace_cache_and_failure_isolation(client, monkeypatch):
    editor = config_editor_service
    calls = []
    compose = editor._compose

    def counted(policy, drafts):
        calls.append(policy)
        return compose(policy, drafts)

    monkeypatch.setattr(editor, '_compose', counted)
    first = editor.workspace('bc')
    first['config']['train']['steps'] = -1
    assert editor.preview('bc')['config']['train']['steps'] > 0
    assert editor.impact('dataset/default.yaml')['shared']
    assert calls == editor.policies()
    path = editor.CONFIG_DIR / 'train' / 'act.yaml'
    original = path.read_text()
    path.write_text('steps: [')
    data = editor.workspace('bc')
    assert 'train/act.yaml' in data['policy_errors']['act']
    assert 'act' not in editor.impact('dataset/default.yaml')['policies']
    assert editor.preview('bc')['policy_errors'] == data['policy_errors']
    with pytest.raises(ValueError, match='act'):
        editor.workspace('act')
    path.write_text(original)
    assert not editor.workspace('act')['policy_errors']
    assert 'act' in editor.impact('dataset/default.yaml')['policies']
    assert len(calls) == 3 * len(editor.policies())


def test_workspace_hides_credentials_and_blocks_raw_execution_changes(client):
    remote = config_editor_service.CONFIG_DIR / 'remote/default.yaml'
    remote.write_text(remote.read_text().replace('token: ""', 'token: fixture-sensitive'))
    response = client.get('/api/config/workspace')
    assert response.status_code == 200
    assert 'fixture-sensitive' not in response.text
    assert 'fixture-sensitive' not in client.post('/api/config/preview', json={}).text
    files = {f['path']: f for f in response.json()['files']}
    item = files['configs/inference/bc.yaml']
    item['content'] = item['content'].replace('execute: false', 'execute: true')
    assert client.post('/api/config/save', json={'files': [item]}).status_code == 400


def test_teleop_settings(client):
    url = '/api/teleop/settings'
    data = client.get(url).json()
    assert len(data['values']) == 15
    assert 'teleop.startup_tolerance_rad' not in data['values']
    revision = data['revision']
    for changes in ({'safety.follow_max_lead_rad': 0}, {'teleop.startup_tolerance_rad': 0.025},
                    {'teleop.execute': 1}, {'teleop.return_settle_frames': 1},
                    {'teleop.leader_read_retries': 1.5}, {'teleop.return_stall_s': 99},
                    {'teleop.return_speed_rad_s': 0}, {'teleoperator.freq': -1}):
        assert client.post(url, json={'revision': revision, 'changes': changes}).status_code == 400
    assert client.get(url).json() == data
    changes = {'teleop.return_speed_rad_s': 0.3, 'teleoperator.freq': 55, 'teleop.leader_read_retries': 0,
               'safety.follow_max_lead_rad': 0.25}
    body = {'revision': revision, 'changes': changes}
    saved = client.post(url, json=body)
    assert saved.status_code == 200, saved.text
    assert saved.json()['values'] == {**data['values'], **changes}
    assert client.get(url).json() == saved.json()
    assert client.post(url, json=body).status_code == 409
    assert 'offset:' in (config_editor_service.CONFIG_DIR / 'teleoperator/dm_leader.yaml').read_text()


def test_shared_tolerance_in_config_center(client):
    workspace = client.get('/api/config/workspace').json()
    param = next(p for p in workspace['params'] if p['path'] == 'teleop.startup_tolerance_rad')
    assert param['editable'] and param['value'] == 0.03
    item = next(f for f in workspace['files'] if f['path'] == param['file'])
    original = item['content']
    for value, status in [(-0.1, 400), (0.025, 200)]:
        item['content'] = original.replace('startup_tolerance_rad: 0.03', f'startup_tolerance_rad: {value}')
        response = client.post('/api/config/save', json={'files': [item]})
        assert response.status_code == status, response.text
    group = client.get('/api/config/workspace').json()['config']['teleop']
    assert group['startup_tolerance_rad'] == 0.025
    assert group['hold_joint_tolerance_rad'] == 0.02


def test_homing_settings_are_shared_and_revision_checked(client):
    url = '/api/arm/homing/settings'
    data = client.get(url).json()
    assert all(k.startswith(('teleop.hold_', 'teleop.return_')) for k in data['values'])
    body = {'revision': data['revision'], 'changes': {'teleop.step': 0.04}}
    assert client.post(url, json=body).status_code == 400
    body['changes'] = {'teleop.return_speed_rad_s': 0.34}
    saved = client.post(url, json=body)
    assert saved.status_code == 200, saved.text
    assert 'return_speed_rad_s: 0.34' in (config_editor_service.CONFIG_DIR / 'homing/default.yaml').read_text()
    assert client.get('/api/teleop/settings').json()['values']['teleop.return_speed_rad_s'] == 0.34
    assert client.post(url, json=body).status_code == 409


def test_default_workspace_compares_only_policy_differences(client):
    config = config_editor_service.CONFIG_DIR / 'config.yaml'
    config.write_text(config.read_text().replace('policy: bc', 'policy: act'))
    data = client.get('/api/config/workspace?policy=').json()
    assert data['policy'] == 'act'
    variants = data['policy_variants']
    assert variants['policy.name']['bc'] == 'bc'
    assert variants['policy.name']['act'] == 'act'
    assert 'bc' not in variants['policy.native_type']
    assert 'seed' not in variants and 'robot.args.port' not in variants
    assert 'configs/train/bc.yaml' not in {item['path'] for item in data['files']}
    (config.parent / 'policy/act.yaml').write_text('broken: [')
    data = client.get('/api/config/workspace?policy=').json()
    assert data['policy'] != 'act' and 'act' in data['policy_errors']
