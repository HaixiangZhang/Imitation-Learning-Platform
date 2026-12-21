"""Linux CPU benchmark. Run in a fresh interpreter with PYTHONPATH=src."""
import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import resource
import sys
import tempfile
import time
from unittest.mock import patch


def studio() -> dict:
    from ilbench.server.app import app
    from ilbench.server.runtime_info import runtime_info

    if not app.routes:
        raise RuntimeError("empty Studio app")
    ready = time.perf_counter()
    runtime_info()
    return {'factory_ms': (ready - START) * 1000, 'torch_loaded': 'torch' in sys.modules}


def pipeline(root: Path) -> dict:
    import numpy as np
    import torch

    from ilbench import evaluate, inference, train
    from ilbench.config import load
    from ilbench.data import inspect, record
    from ilbench.policies.bc import trainer
    from ilbench.policies.observations import policy_inputs

    torch.set_num_threads(1)
    args = ['policy=bc', 'seed=42', 'train.device=cpu', 'inference.device=cpu',
            'train.steps=8', 'train.checkpoint_every=4', 'train.batch_size=4',
            f'dataset.root={root}/data']
    config = load(args + [f'logging.output={root}/inspect'])
    key = config.camera['keys'][0]
    data = root / 'data'
    def capture(command, **kwargs):
        if '--dataset.push_to_hub=false' not in command or '--dataset.num_episodes=10' not in command:
            raise RuntimeError('unexpected recording command')
        (data / 'meta').mkdir(parents=True)
        (data / 'meta/info.json').write_text('{"total_episodes":10,"total_frames":100}')

    frames = np.random.default_rng(42).integers(256, size=(100, 64, 64, 3), dtype=np.uint8)
    states = np.linspace(0, .05, 700, dtype=np.float32).reshape(100, 7)

    class Recording:
        fps = config.record.fps
        meta = None
        features = {key: {'dtype': 'image'}}
        root = data
        hf_dataset = {'episode_index': np.repeat(np.arange(10), 10),
                      'observation.state': states, 'action': states}

        def __getitem__(self, index):
            state = torch.from_numpy(states[index])
            return {'observation.state': state, 'action': state,
                    key: torch.from_numpy(frames[index]).permute(2, 0, 1).float() / 255}

    # Mock hardware and acquisition backend. Never launch an external recorder.
    ds = Recording()
    with patch.object(inspect, 'dataset', return_value=ds), patch.object(trainer, 'dataset', return_value=ds), \
            patch.object(inference, 'dataset', return_value=ds):
        with patch.object(record, 'preflight_ports'), patch.object(record, 'check_joint_feedback', return_value=[]), \
                patch.object(record, 'subprocess') as recorder:
            recorder.run.side_effect = capture
            if record.main(args + ['teleop.mode=keyboard', 'record.episodes=10', 'record.resume=false',
                                   'record.dataset_name=null', 'record.auto_inspect=true',
                                   f'record.gripper_command_file={root}/gripper.txt',
                                   f'logging.output={root}/inspect']):
                raise RuntimeError('synthetic recording failed quality checks')
            recorder.run.assert_called_once()
        args.append(f'dataset.split_file={root}/inspect/split.json')
        train.main(args + [f'logging.output={root}/train'])
        inference.main(args + [f'logging.output={root}/infer', f'inference.checkpoint={root}/train/bc.pt'])
    rows = json.loads((root / 'infer/predictions.json').read_text())
    trials = root / 'trials.json'
    trials.write_text('[{"success":true},{"success":false}]')
    summary = evaluate.run(trials, load(args + [f'logging.output={root}/eval']))
    if len(rows) != 10 or summary['success_rate'] != .5:
        raise RuntimeError('invalid replay or evaluation')
    image = {'state': states[0], 'images': {key: np.zeros((480, 640, 3), dtype=np.uint8)}}
    for _ in range(5):
        policy_inputs(image, config)
    start = time.perf_counter()
    for _ in range(100):
        policy_inputs(image, config)
    return {'rgb_ms': (time.perf_counter() - start) * 10,
            'replay_ms': np.median([r['latency_ms'] for r in rows]),
            'mse': np.mean([r['mse'] for r in rows]), 'frames': len(rows)}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('case', choices=['studio', 'pipeline'])
    case = parser.parse_args().case
    with tempfile.TemporaryDirectory() as folder:
        os.environ.pop('ILBENCH_RECORD_JOB', None)
        os.environ.update(CUDA_VISIBLE_DEVICES='', HF_HUB_OFFLINE='1', ILBENCH_VAR_DIR=folder,
                          HF_HOME=folder, OMP_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1')
        START = time.perf_counter()
        cpu = time.process_time()
        with contextlib.redirect_stdout(io.StringIO()):
            report = studio() if case == 'studio' else pipeline(Path(folder))
        elapsed = time.perf_counter() - START
        print(json.dumps(dict(report, total_ms=elapsed * 1000, cpu_pct=(time.process_time()-cpu)*100/elapsed,
                              rss_mib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024)))
