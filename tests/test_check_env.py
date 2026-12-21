"""离线检查只使用模拟包元数据、临时前端和模型目录。"""

import importlib.util
from pathlib import Path

import pytest

from ilbench import models

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/check_env.py'


@pytest.fixture
def checker(monkeypatch):
    spec = importlib.util.spec_from_file_location('check_env', SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    versions = {'pyserial': '3.5', 'dynamixel-sdk': '3.8'}
    monkeypatch.setattr(module.metadata, 'version', lambda name: versions.get(name, '100'))
    monkeypatch.setattr(module.shutil, 'which', lambda name: name)
    return module


def test_studio_no_optional_dependencies(checker, capsys):
    assert checker.main([]) == 0
    output = capsys.readouterr().out
    assert '[ok] lerobot ' not in output and '[ok] torch ' not in output


def test_bc_requires_torch_but_no_base_model(checker, capsys):
    assert checker.main(['--policy', 'bc']) == 0
    output = capsys.readouterr().out
    assert '无需策略底模' in output and '[ok] torch ' in output


def test_reports_all_package_errors(checker, monkeypatch, capsys):
    def version(name):
        if name == 'pytest':
            raise checker.metadata.PackageNotFoundError(name)
        return '4.0' if name == 'pyserial' else '100'

    monkeypatch.setattr(checker.metadata, 'version', version)
    assert checker.main(['--test', '--robot']) == 1
    output = capsys.readouterr().out
    assert '缺少 pytest' in output and 'pyserial 4.0 不符合' in output


def test_model_missing_and_dependency_warning(checker, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(models, 'PROJECT_ROOT', tmp_path)
    assert checker.main(['--policy', 'pi05']) == 1
    assert 'models/pi05_base' in capsys.readouterr().out
    monkeypatch.setattr(models, 'inspect_pretrained', lambda *args: {
        'status': 'ok', 'warning': '缺少处理器', 'detail': '缺少处理器',
    })
    assert checker.main(['--policy', 'smolvla']) == 1
    assert '缺少处理器' in capsys.readouterr().out


def test_web_requirements(checker, monkeypatch, tmp_path):
    monkeypatch.setattr(checker, 'ROOT', tmp_path)
    web = tmp_path / 'web'
    web.mkdir()
    (web / 'package.json').write_text('{"dependencies":{},"devDependencies":{"vite":"7"}}')
    monkeypatch.setattr(checker.shutil, 'which', lambda name: name)
    monkeypatch.setattr(checker.subprocess, 'check_output', lambda *a, **kw: 'v20.18.0')
    errors = list(checker.frontend())
    assert len(errors) == 3
    assert '20.18' in errors[0] and 'vite' in errors[1] and 'build' in errors[2]
    for name in ('node_modules/vite/package.json', 'dist/index.html'):
        path = web / name
        path.parent.mkdir(parents=True)
        path.touch()
    monkeypatch.setattr(checker.subprocess, 'check_output', lambda *a, **kw: 'v22.12.0')
    assert not list(checker.frontend())


def test_config_errors_hide_raw_secrets(checker, monkeypatch, capsys):
    def broken(args):
        raise ValueError('secret-value')

    monkeypatch.setattr('ilbench.config.load', broken)
    assert checker.main([]) == 1
    assert 'secret-value' not in capsys.readouterr().out


def test_missing_entry_points(checker, monkeypatch, capsys):
    monkeypatch.setattr(checker.shutil, 'which', lambda name: None)
    assert checker.main(['--robot']) == 1
    errors = capsys.readouterr().out
    assert '找不到 ilbench-studio' in errors
    assert '找不到 lerobot-record' in errors
    assert '找不到 lerobot-train' in errors


def test_standalone_server_is_optional(checker, monkeypatch, capsys):
    monkeypatch.setattr(checker.shutil, 'which', lambda name: None if name == 'ilbench-policy-server' else name)
    assert checker.main([]) == 0
    assert 'python -m ilbench.policy_server' in capsys.readouterr().out
