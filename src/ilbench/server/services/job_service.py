from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

from ...paths import PROJECT_ROOT, resolve_path
from ..jobs.logs import artifacts, file_size, metrics, read_result, tail
from ..jobs.metadata import launch_metadata
from ..jobs.runner import Runner
from ..jobs.store import JobStore
from .config_service import resolve

MODULES = {
    'record': 'ilbench.data.record',
    'inspect': 'ilbench.data.inspect',
    'train': 'ilbench.train',
    'inference': 'ilbench.inference',
    'remote': 'ilbench.remote_inference',
    'evaluate': 'ilbench.evaluate',
}

STATUSES = ('running', 'completed', 'failed', 'stopped', 'interrupted')

TERMINALS = ('x-terminal-emulator', 'gnome-terminal', 'konsole', 'xterm')


def build_command(action: str, policy: str = 'bc', overrides: dict | None = None,
                  trials: str | None = None) -> tuple[list[str], str]:
    if action == 'evaluate':
        if not trials:
            raise ValueError('trials path is required')
        args = [str(Path(trials).expanduser().resolve())]
    else:
        _, args = resolve(policy, overrides)
        if action == 'remote':
            args.extend(['inference.execute=false', 'inference.confirm_execute=false'])
    argv = [sys.executable, '-u', '-m', MODULES[action], *args]
    display = ' '.join(['ilbench', action, *(shlex.quote(arg) for arg in args)])
    return argv, display


def open_terminal(argv: list[str]) -> str:
    for name in TERMINALS:
        path = shutil.which(name)
        if not path:
            continue
        command = (
            f'cd {shlex.quote(str(PROJECT_ROOT))} && '
            f'PYTHONPATH=src {shlex.join(argv)}; exec bash'
        )
        subprocess.Popen(
            [path, '--' if name == 'gnome-terminal' else '-e', 'bash', '-lc', command],
            cwd=PROJECT_ROOT,
            env={**os.environ, 'PYTHONPATH': 'src'},
            start_new_session=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return name
    raise ValueError('未找到可用终端，请安装 x-terminal-emulator、gnome-terminal、konsole 或 xterm。')


def _relative(path: Path) -> str:
    try:
        return str(path.relative_to(PROJECT_ROOT))
    except ValueError:
        return str(path)


class JobService:
    def __init__(self, store: JobStore | None = None, runner: Runner | None = None):
        self.store = store or JobStore()
        self.runner = runner or Runner()

    def list(self, action: str | None = None, status: str | None = None,
             policy: str | None = None) -> list[dict]:
        if action and action not in MODULES:
            raise ValueError(f'未知任务类型：{action}')
        if status and status not in STATUSES:
            raise ValueError(f'未知任务状态：{status}')
        result = []
        for job in self.store.all():
            if job['status'] == 'running' and not self.runner.is_active(job['id']):
                job['status'] = 'interrupted'
            if action and job['action'] != action:
                continue
            if status and job['status'] != status:
                continue
            if policy and job.get('policy') != policy:
                continue
            result.append(job)
        return result

    def get(self, ident: str) -> dict:
        job = self.store.read(ident)
        if job['status'] == 'running' and not self.runner.is_active(ident):
            job['status'] = 'interrupted'
        return job

    def check_launch(self, action: str, policy: str = 'bc', overrides: dict | None = None,
                     trials: str | None = None, confirm: bool = False) -> None:
        """启动前的只读校验，用于在停止相机预览等副作用之前先拒绝非法请求。"""
        if action not in MODULES:
            raise ValueError(f'未知任务类型：{action}')
        if action == 'record' and not confirm:
            raise ValueError('Confirm real hardware recording first')
        if action == 'evaluate' and not trials:
            raise ValueError('trials path is required')
        config, _ = resolve(policy, overrides)
        if action == 'remote' and not str(config['remote'].get('url') or '').strip():
            raise ValueError('请填写 remote.url')

    def launch(self, action: str, policy: str = 'bc', overrides: dict | None = None,
               trials: str | None = None, confirm: bool = False, *,
               execute_remote: bool = False, remote_token: str | None = None) -> dict:
        self.check_launch(action, policy, overrides, trials, confirm)

        if action != 'remote' and (execute_remote or remote_token is not None):
            raise ValueError('仅 remote 任务支持远程执行参数')
        if execute_remote and confirm is not True:
            raise ValueError('远程真机执行需要 confirm=true')
        _, args = resolve(policy, overrides)
        if action == 'remote':
            # Always override disk defaults, including for a dry run.
            flag = 'true' if execute_remote is True else 'false'
            args.extend(['inference.execute=' + flag, 'inference.confirm_execute=' + flag])
            if remote_token is None and any(k.lstrip('+') == 'remote.url' for k in (overrides or {})):
                remote_token = ''
        ident = uuid.uuid4().hex[:12]
        folder = self.store.folder(ident)
        folder.mkdir(parents=True, exist_ok=True)
        output = folder / 'output'
        args = [arg for arg in args if not arg.startswith('logging.output=')]
        args.append('logging.output=' + _relative(output))
        gripper = None
        if action == 'record':
            # 每个采集任务独立一个夹爪命令文件，Web 按钮写文件，驱动侧轮询执行。
            gripper_path = folder / 'gripper.txt'
            gripper_path.write_text('open\n')
            gripper = _relative(gripper_path)
            args = [
                arg for arg in args if not arg.startswith('record.gripper_command_file=')
            ]
            args.append('record.gripper_command_file=' + gripper)
        if action == 'evaluate':
            # 保留 trials 位置参数，同时显式指定任务输出目录，避免多次评估互相覆盖 result.json。
            args = [str(Path(trials).expanduser().resolve()), 'logging.output=' + _relative(output)]

        job = {
            'id': ident,
            'action': action,
            'policy': policy,
            'status': 'running',
            'created': time.time(),
            'command': [sys.executable, '-u', '-m', MODULES[action], *args],
            'output': _relative(output),
            'gripper': gripper,
            **launch_metadata(action, args),
        }
        self.store.write(job)

        def on_exit(current: dict, code: int) -> None:
            current['status'] = 'stopped' if code < 0 else ('completed' if code == 0 else 'failed')
            current['returncode'] = code
            self.store.write(current)

        try:
            if remote_token is None:
                self.runner.start(job, folder, on_exit)
            else:
                self.runner.start(job, folder, on_exit, remote_token=remote_token)
        except Exception:
            job['status'] = 'failed'
            self.store.write(job)
            raise
        return job

    def stop(self, ident: str) -> None:
        self.runner.stop(ident)

    def delete(self, ids: list[str]) -> dict:
        """删除运行记录；运行中的任务跳过，缺失的记录计入 skipped。"""
        if not ids:
            raise ValueError('ids 不能为空')
        # 先整体校验 id 合法性，避免删掉一半才报错。
        for ident in ids:
            self.store.folder(ident)
        deleted, skipped = [], []
        for ident in ids:
            try:
                self.store.read(ident)
            except FileNotFoundError:
                skipped.append({'id': ident, 'reason': 'missing'})
                continue
            except (RuntimeError, ValueError, OSError):
                # 记录损坏也要允许删除，否则坏目录会一直占着列表。
                pass
            if self.runner.is_active(ident):
                skipped.append({'id': ident, 'reason': 'running'})
                continue
            try:
                self.store.delete(ident)
            except FileNotFoundError:
                skipped.append({'id': ident, 'reason': 'missing'})
                continue
            deleted.append(ident)
        return {'ok': True, 'deleted': deleted, 'skipped': skipped}

    def set_gripper(self, ident: str, command: str) -> dict:
        if command not in ('open', 'close', 'toggle'):
            raise ValueError('unsupported gripper command: ' + command)
        job = self.get(ident)
        if job.get('action') != 'record':
            raise ValueError('只有数据采集任务支持夹爪控制，当前任务类型为 ' + str(job.get('action')))
        if job.get('status') != 'running':
            raise ValueError('采集任务已结束（' + str(job.get('status')) + '），无法下发夹爪命令')
        path = job.get('gripper')
        if not path:
            raise ValueError('该任务没有夹爪命令通道，仅数据采集任务支持夹爪控制')
        target = resolve_path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(command + '\n')
        return {'ok': True, 'command': command, 'file': path}

    def detail(self, ident: str) -> dict:
        job = self.get(ident)
        folder = self.store.folder(ident)
        output = resolve_path(job['output'])
        log_path = folder / 'console.log'
        return {
            'job': job,
            'log': tail(log_path),
            'log_size': file_size(log_path),
            'metrics': metrics(output),
            'artifacts': artifacts(output),
        }

    def result(self, ident: str) -> dict:
        job = self.get(ident)
        payload, error = read_result(resolve_path(job['output']))
        if payload is None:
            return {'available': False, 'result': None, 'error': error}
        return {'available': True, 'result': payload, 'error': None}
