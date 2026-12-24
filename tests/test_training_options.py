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


SHARDED = ['policy=smolvla', 'train.device=cuda', 'train.gpu_count=2', 'train.model_sharding=true']


@pytest.mark.parametrize('batch', [1, 3, 8])
def test_sharding_is_opt_in_and_preserves_global_batch(batch):
    assert load(['policy=smolvla']).train.model_sharding is False
    c = load([*SHARDED, f'train.batch_size={batch}'])
    assert c.train.model_sharding is True and c.train.batch_size == batch


@pytest.mark.parametrize('override', [
    'train.model_sharding=1', 'train.model_sharding="true"', 'train.model_sharding=null',
    'train.device=cpu', 'train.gpu_count=1', 'train.gpu_count=3', 'train.gpu_count=2.0',
    'train.batch_size=null', 'train.batch_size="1"', 'train.batch_size=0', 'train.batch_size=1.5', 'train.batch_size=true',
    'train.resume=checkpoint/train_config.json', '+train.extra.num_workers=1',
    'train.extra={"policy.device":"cpu"}', 'policy.native_type=act', 'backend.train_command=custom',
])
def test_invalid_sharding_options(override):
    with pytest.raises(ValueError):
        load([*SHARDED, override])


@pytest.mark.parametrize('policy', ['act', 'bc', 'pi05', 'groot_n15'])
def test_sharding_disallowed_on_other_policies(policy):
    with pytest.raises(ValueError, match='SmolVLA'):
        load([f'policy={policy}', 'train.device=cuda', 'train.gpu_count=2', '+train.model_sharding=true'])
