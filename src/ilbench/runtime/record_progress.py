"""Bridge the two LeRobot record_loop phases in the isolated Studio job process."""

from contextlib import contextmanager
import json
from pathlib import Path
import secrets
import time


class RecordProgress:
    def __init__(self, folder: Path, config):
        self.folder = folder
        self.keyboard = config.teleop.mode == 'keyboard'
        self.total = int(config.record.episodes)
        self.first = None
        self.number = 0
        self.native = False
        self.events = None
        self.token = ''

    def _publish(self, stage: str):
        self.token = secrets.token_hex(16)
        state = dict(stage=stage, episode=self.number, index=self.number - self.first + 1,
                     total=self.total, native=self.native, token=self.token)
        tmp = self.folder / '.progress.tmp'
        tmp.write_text(json.dumps(state))
        tmp.replace(self.folder / 'progress.json')

    def check_keys(self):
        if self.events is None:
            return
        path = self.folder / 'episode_command.json'
        if not path.exists():
            return
        command = json.loads(path.read_text())
        path.unlink(missing_ok=True)
        if command['token'] != self.token or not 0 <= time.time() - command['time'] <= 1:
            return
        from lerobot.utils.keyboard_input import apply_recording_control

        apply_recording_control(command['key'], self.events)

    @contextmanager
    def observe(self, module):
        # LeRobot 0.6 calls the same loop with a dataset to record and without one to reset.
        # Keep its original encoding, episode buffer, timers and save ordering intact.
        original_loop = module.record_loop
        original_listener = module.init_keyboard_listener

        def listener():
            if self.keyboard:
                # 全局方向键和 Q 会截获关节步进，键盘模式由页面独占按键。
                return None, dict(exit_early=False, rerecord_episode=False, stop_recording=False)
            handle, events = original_listener()
            self.native = handle is not None
            return handle, events

        def loop(*args, **kwargs):
            dataset = kwargs.get('dataset')
            events = kwargs['events']
            if dataset is not None:
                self.number = int(dataset.num_episodes) + 1
                if self.first is None:
                    self.first = self.number
                stage = 'recording'
            else:
                stage = 'retry_reset' if events['rerecord_episode'] else 'reset'
            self._publish(stage)
            self.events = events
            try:
                result = original_loop(*args, **kwargs)
            finally:
                self.events = None
            if events['rerecord_episode']:
                self._publish('retry')
            elif dataset is None or events['stop_recording'] or self.number - self.first + 1 == self.total:
                self._publish('saving')
            else:
                self._publish('reset_pending')
            return result

        module.record_loop, module.init_keyboard_listener = loop, listener
        try:
            yield
        finally:
            module.record_loop, module.init_keyboard_listener = original_loop, original_listener
