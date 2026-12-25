from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

from ...commands import STUDIO_MODULES as MODULES
from ...config import wrap
from ...runtime.record_session import STOPPED, frame_path
from ...hardware.dm_arm.homing import validate_hold_config
from ...data.record import validate_record
from ...paths import PROJECT_ROOT, display_path, resolve_path
from ..jobs.logs import artifacts, log_snapshot, metrics, read_result, training_log_metrics
from ..jobs.metadata import launch_metadata
from ..jobs.runner import Runner
from ..jobs.store import JobStore
from .config_service import resolve
from .training_runs import retain_native_metrics

STATUSES = ('running', 'completed', 'failed', 'stopped', 'interrupted')

TERMINALS = ('x-terminal-emulator', 'gnome-terminal', 'konsole', 'xterm')


def inference_flags(action: str, local_mode: str = 'offline', execute_remote: bool = False,
                    confirm: bool = False) -> list[str]:
    if local_mode not in ('offline', 'preview', 'execute') or (local_mode != 'offline' and action != 'inference'):
        raise ValueError('本地设备模式仅适用于 inference 作业')
    if execute_remote and action != 'remote':
        raise ValueError('仅 remote 任务支持远程执行参数')
    if action not in ('inference', 'remote'):
        return []
    execute = execute_remote is True or local_mode == 'execute'
    if execute and confirm is not True:
        raise ValueError('真机执行需要 confirm=true')
    flag = 'true' if execute else 'false'
    return ['inference.live=' + ('true' if local_mode != 'offline' else 'false'),
            'inference.execute=' + flag, 'inference.confirm_execute=' + flag]


def build_command(action: str, policy: str = 'bc', overrides: dict | None = None,
                  trials: str | None = None) -> tuple[list[str], str]:
    if action == 'evaluate':
        if not trials:
            raise ValueError('trials path is required')
        args = [str(Path(trials).expanduser().resolve())]
    else:
        _, args = resolve(policy, overrides)
        args.extend(inference_flags(action))
    argv = [sys.executable, '-u', '-m', MODULES[action], *args]
    prefix = ['python', '-m', MODULES[action]] if action == 'remote' else ['ilbench', action]
    display = shlex.join([*prefix, *args])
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
        if action == 'record':
            validate_record(wrap(config))
            if config['robot']['type'] == 'ilbench_dm_follower':
                validate_hold_config(wrap(config))
        if action == 'remote' and not str(config['remote'].get('url') or '').strip():
            raise ValueError('请填写 remote.url')

    def launch(self, action: str, policy: str = 'bc', overrides: dict | None = None,
               trials: str | None = None, confirm: bool = False, *,
               execute_remote: bool = False, remote_token: str | None = None,
               local_mode: str = 'offline') -> dict:
        self.check_launch(action, policy, overrides, trials, confirm)

        if action != 'remote' and (execute_remote or remote_token is not None):
            raise ValueError('仅 remote 任务支持远程执行参数')
        config, args = resolve(policy, overrides)
        args.extend(inference_flags(action, local_mode, execute_remote, confirm))
        if action == 'remote':
            if execute_remote and config['remote'].get('preview_low_bandwidth'):
                raise ValueError('低带宽预览仅限只读，无法用于真机执行')
            if remote_token is None and any(k.lstrip('+') == 'remote.url' for k in (overrides or {})):
                remote_token = ''
        ident = uuid.uuid4().hex[:12]
        folder = self.store.folder(ident)
        folder.mkdir(parents=True, exist_ok=True)
        output = folder / 'output'
        args = [arg for arg in args if not arg.startswith('logging.output=')]
        args.append('logging.output=' + display_path(output))
        gripper = None
        if action == 'record':
            # 每个采集任务独立一个夹爪命令文件，Web 按钮写文件，驱动侧轮询执行。
            gripper_path = folder / 'gripper.txt'
            gripper_path.write_text('open\n')
            gripper = display_path(gripper_path)
            args = [
                arg for arg in args if not arg.startswith('record.gripper_command_file=')
            ]
            args.append('record.gripper_command_file=' + gripper)
        if action == 'evaluate':
            # 保留 trials 位置参数，同时显式指定任务输出目录，避免多次评估互相覆盖 result.json。
            args = [str(Path(trials).expanduser().resolve()), 'logging.output=' + display_path(output)]

        job = {
            'id': ident,
            'action': action,
            'policy': policy,
            'status': 'running',
            'created': time.time(),
            'command': [sys.executable, '-u', '-m', MODULES[action], *args],
            'output': display_path(output),
            'gripper': gripper,
            **launch_metadata(action, args),
        }
        if local_mode != 'offline':
            job['local_mode'] = local_mode
        if action == 'record':
            job['teleop_mode'] = config['teleop']['mode']
            job['record_control'] = config['robot']['type'] == 'ilbench_dm_follower'
            job['record_cameras'] = list(config['camera']['devices'] or {}) if config['stream']['enabled'] else []
        self.store.write(job)

        def on_exit(current: dict, code: int) -> None:
            stopped = code < 0 or (code == 143 and action in ('remote', 'inference')) or (current.get('record_control') and code == STOPPED)
            current['status'] = 'stopped' if stopped else ('completed' if code == 0 else 'failed')
            current['returncode'] = code
            if action == 'train' and policy != 'bc' and code == 0:
                retain_native_metrics(resolve_path(config['logging']['train_root']), current, folder / 'console.log')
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

    def record_state(self, ident: str) -> dict:
        job = self.get(ident)
        if job['action'] != 'record':
            raise ValueError('仅数据采集任务支持采集控制')
        if job['status'] != 'running':
            return {'phase': 'ended', 'token': '', 'cameras': []}
        if not job.get('record_control'):
            return {'phase': 'error', 'token': '', 'cameras': [],
                    'error': '当前驱动不支持采集控制，请到运行记录停止进程。'}
        folder = self.store.folder(ident)
        try:
            state = json.loads((folder / 'control_state.json').read_text())
        except FileNotFoundError:
            state = {'phase': 'starting', 'token': ''}
        if state['phase'] == 'active':
            try:
                state['progress'] = json.loads((folder / 'progress.json').read_text())
            except FileNotFoundError:
                pass
        return {**state, 'cameras': job['record_cameras']}

    def control_record(self, ident: str, action: str, token: str, confirm: bool) -> dict:
        folder = self.store.folder(ident)
        if action == 'disable':
            # 独立且不可撤销的标志。即使状态文件损坏或有迟到的回零请求也优先失能。
            job = self.get(ident)
            if job['status'] != 'running' or job['action'] != 'record' or not job.get('record_control'):
                raise ValueError('没有可失能的采集会话')
            (folder / 'disable').touch()
            return {'ok': True}
        state = self.record_state(ident)
        keys = {'next': 'right', 'retry': 'left', 'finish': 'esc'}
        if action in keys:
            progress = state.get('progress', {})
            if (state['phase'] != 'active' or not token or progress.get('token') != token
                    or progress.get('stage') not in ('recording', 'reset', 'retry_reset')
                    or (folder / 'disable').exists() or (folder / 'control.json').exists()):
                raise ValueError('录制阶段已变化，请等待最新进度')
            if progress['stage'] == 'retry_reset' and action == 'retry':
                raise ValueError('当前已请求重录')
            command = dict(key=keys[action], token=token, time=time.time())
            self._write_command(folder / 'episode_command.json', json.dumps(command))
            return {'ok': True}
        required = {'hold': 'active', 'return': 'holding', 'cancel': 'returning'}
        if (action not in required or state['phase'] != required[action] or not token
                or state['token'] != token or (folder / 'disable').exists()):
            raise ValueError('采集控制状态已变化，请刷新后重试')
        if action == 'return' and confirm is not True:
            raise ValueError('请确认回零路径安全')
        self._write_command(folder / 'control.json', json.dumps({'action': action, 'token': token}))
        return {'ok': True}

    def record_frame(self, ident: str, camera: str) -> bytes:
        state = self.record_state(ident)
        if camera not in state['cameras'] or state['phase'] not in ('active', 'holding', 'returning'):
            raise FileNotFoundError
        path = frame_path(self.store.folder(ident), camera)
        if time.time() - path.stat().st_mtime > 2:
            raise FileNotFoundError
        return path.read_bytes()

    def set_gripper(self, ident: str, command: str) -> dict:
        if command not in ('open', 'close', 'toggle'):
            raise ValueError('unsupported gripper command: ' + command)
        return self._record_command(ident, command)

    def keyboard_step(self, ident: str, joint: int, direction: int) -> dict:
        if type(joint) is not int or not 0 <= joint <= 6 or type(direction) is not int or direction not in (-1, 1):
            raise ValueError('无效的关节或步进方向')
        command = json.dumps({'joint': joint, 'direction': direction, 'time': time.time()})
        return self._record_command(ident, command, keyboard=True)

    def _record_command(self, ident: str, command: str, *, keyboard: bool = False) -> dict:
        job = self.get(ident)
        if keyboard and job.get('teleop_mode') != 'keyboard':
            raise ValueError('仅键盘采集任务允许关节步进')
        if job.get('action') != 'record':
            raise ValueError('只有数据采集任务支持夹爪控制，当前任务类型为 ' + str(job.get('action')))
        if job.get('status') != 'running':
            raise ValueError('采集任务已结束（' + str(job.get('status')) + '），无法下发夹爪命令')
        if job.get('record_control'):
            folder = self.store.folder(ident)
            if (self.record_state(ident)['phase'] != 'active' or (folder / 'disable').exists()
                    or (folder / 'control.json').exists()):
                raise ValueError('当前采集阶段禁止手动控制')
        path = job.get('gripper')
        if not path:
            raise ValueError('该任务没有夹爪命令通道，仅数据采集任务支持夹爪控制')
        target = resolve_path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        self._write_command(target, command)
        return {'ok': True, 'command': command, 'file': path}

    @staticmethod
    def _write_command(target: Path, command: str) -> None:
        tmp = target.with_name(uuid.uuid4().hex + '.tmp')
        try:
            tmp.write_text(command + '\n')
            tmp.replace(target)
        finally:
            tmp.unlink(missing_ok=True)

    def detail(self, ident: str) -> dict:
        job = self.get(ident)
        folder = self.store.folder(ident)
        output = resolve_path(job['output'])
        log, offset = log_snapshot(folder / 'console.log')
        points = metrics(output, recent=job['status'] == 'running')
        if not points and job['action'] == 'train':
            points = training_log_metrics(log)
        return {
            'job': job,
            'log': log,
            'log_size': offset,
            'metrics': points,
            'artifacts': artifacts(output),
        }

    def result(self, ident: str) -> dict:
        job = self.get(ident)
        payload, error = read_result(resolve_path(job['output']))
        if payload is None:
            return {'available': False, 'result': None, 'error': error}
        return {'available': True, 'result': payload, 'error': None}
