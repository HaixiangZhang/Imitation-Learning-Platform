import json
from types import SimpleNamespace

import pytest

from ilbench.config import load
from ilbench.runtime.record_progress import RecordProgress


def test_resume_retry_reset_and_save_report_real_dataset_index(tmp_path):
    progress = RecordProgress(tmp_path, load(['record.episodes=2']))
    events = dict(rerecord_episode=False, stop_recording=False)
    dataset = SimpleNamespace(num_episodes=7)

    def state():
        return json.loads((tmp_path / 'progress.json').read_text())

    def run(**kwargs):
        return state()

    native = lambda: (object(), events)
    module = SimpleNamespace(record_loop=run, init_keyboard_listener=native)
    with progress.observe(module):
        module.init_keyboard_listener()
        first = module.record_loop(dataset=dataset, events=events)
        assert first['native'] and first['episode'] == 8 and first['index'] == 1
        assert first['total'] == 2 and first['stage'] == 'recording'
        assert state()['stage'] == 'reset_pending'
        events['rerecord_episode'] = True
        assert module.record_loop(events=events)['stage'] == 'retry_reset'
        assert state()['stage'] == 'retry'
        events['rerecord_episode'] = False
        repeat = module.record_loop(dataset=dataset, events=events)
        assert repeat['episode'] == 8 and repeat['token'] != first['token']
        assert module.record_loop(events=events)['stage'] == 'reset'
        assert state()['stage'] == 'saving'
        dataset.num_episodes += 1
        last = module.record_loop(dataset=dataset, events=events)
        assert last['episode'] == 9 and last['index'] == 2
        assert state()['stage'] == 'saving'
    assert module.record_loop is run and module.init_keyboard_listener is native


def test_keyboard_mode_avoids_global_listener_and_restores_on_error(tmp_path):
    progress = RecordProgress(tmp_path, load(['teleop.mode=keyboard']))
    def fail(**kwargs):
        raise RuntimeError('motor error')

    module = SimpleNamespace(record_loop=fail, init_keyboard_listener=lambda: pytest.fail('global listener'))
    with pytest.raises(RuntimeError, match='motor error'), progress.observe(module):
        handle, events = module.init_keyboard_listener()
        assert handle is None and not any(events.values())
        module.record_loop(dataset=SimpleNamespace(num_episodes=0), events=events)
    assert module.record_loop is fail and progress.events is None


@pytest.mark.parametrize('key,flag', [('right', 'exit_early'), ('left', 'rerecord_episode'), ('esc', 'stop_recording')])
def test_browser_commands_use_lerobot_events_once(tmp_path, key, flag):
    import time
    pytest.importorskip('lerobot.utils.keyboard_input')
    progress = RecordProgress(tmp_path, load([]))
    progress.events = {}
    progress.token = 'now'
    path = tmp_path / 'episode_command.json'
    for token, age in [('old', 0), ('now', 2), ('now', 0)]:
        path.write_text(json.dumps(dict(key=key, token=token, time=time.time() - age)))
        progress.check_keys()
        assert not path.exists()
        assert bool(progress.events.get(flag)) == (token == 'now' and age == 0)
