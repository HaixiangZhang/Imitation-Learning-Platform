"""CLI 与 Studio 的分发契约。拦截模块加载与子进程，禁止启动设备。"""

import shlex
import sys
from unittest.mock import Mock

import pytest

from ilbench.cli import main as cli
from ilbench.server.jobs.store import JobStore
from ilbench.server.services.job_service import JobService, build_command


@pytest.mark.parametrize(('action', 'module'), [
    ('record', 'ilbench.data.record'),
    ('inspect', 'ilbench.data.inspect'),
    ('train', 'ilbench.train'),
    ('inference', 'ilbench.inference'),
    ('evaluate', 'ilbench.evaluate'),
])
def test_cli_and_studio_dispatch_same_module(action, module, tmp_path, monkeypatch):
    trials = tmp_path / 'trial results.json'
    trials.write_text('[]')
    preview, _ = build_command(action, trials=str(trials))
    runner = Mock()
    service = JobService(store=JobStore(tmp_path / 'jobs'), runner=runner)
    service.launch(action, trials=str(trials), confirm=action == 'record')
    command = runner.start.call_args.args[0]['command']
    assert command[:4] == preview[:4] == [sys.executable, '-u', '-m', module]

    importer = Mock()
    monkeypatch.setattr(cli, 'importlib', importer)
    entry = importer.import_module.return_value.main
    entry.return_value = 7
    assert cli.main([action, *command[4:]]) == 7
    importer.import_module.assert_called_once_with(module)
    entry.assert_called_once_with(command[4:])


@pytest.mark.parametrize('action', ['teleop', 'calibrate', 'reset', 'hardware-check', 'gripper'])
def test_device_commands_are_cli_only(action, tmp_path):
    assert action in cli.COMMANDS
    runner = Mock()
    service = JobService(store=JobStore(tmp_path / 'jobs'), runner=runner)
    with pytest.raises(ValueError, match='未知任务类型'):
        service.launch(action, confirm=True)
    runner.start.assert_not_called()


def test_remote_is_not_a_cli_subcommand(monkeypatch):
    importer = Mock()
    monkeypatch.setattr(cli, 'importlib', importer)
    with pytest.raises(SystemExit) as error:
        cli.main(['remote'])
    assert error.value.code == 2
    importer.import_module.assert_not_called()
    command, display = build_command('remote')
    assert shlex.split(display) == ['python', '-m', *command[3:]]
    assert command[3] == 'ilbench.remote_inference'
    assert 'inference.execute=false' in command
