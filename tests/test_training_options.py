import pytest

from ilbench.config import load
from ilbench.models import check


@pytest.mark.parametrize('policy', ['bc', 'act', 'pi05', 'smolvla', 'groot_n15'])
def test_training_device_defaults_and_global_batch(policy):
    assert load(['policy=' + policy]).train.gpu_count == 1
    c = load(['policy=' + policy, 'train.device=cuda', 'train.gpu_count=2', 'train.batch_size=16'])
    assert c.train.batch_size == 16 and c.train.gpu_count == 2


@pytest.mark.parametrize('args', [
    ['train.gpu_count=true'], ['train.gpu_count=0'], ['train.gpu_count=2'],
    ['train.device=cuda', 'train.gpu_count=3', 'train.batch_size=8'],
    ['train.distill_weight=.nan'], ['train.distill_weight=0'], ['train.distill_weight=1.1'],
    ['train.distill_teacher=teacher.yaml'], ['policy=act', '+train.distill_teacher=teacher.pt'],
])
def test_training_options_reject_invalid(args):
    with pytest.raises(ValueError):
        load(args)


def test_missing_distillation_teacher_blocks_training(tmp_path):
    c = load([f'train.distill_teacher={tmp_path}/absent.pt'])
    report = check(c, 'train')
    assert not report['ok']
    assert report['checks'][0]['name'] == 'train.distill_teacher'
