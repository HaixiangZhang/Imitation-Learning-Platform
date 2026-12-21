import pytest

pytest.importorskip('torch')

import json

import torch

from ilbench.config import load
from ilbench.policies import bc
from ilbench.policies.training_output import model_directory
from ilbench.policies.bc import trainer
from ilbench import inference
from conftest import camera_key
class Fixture:
    hf_dataset={'episode_index':[i//2 for i in range(10)]}
    def __len__(self): return 10
    def __getitem__(self,i):
        return {'observation.state':torch.tensor([i/10]),'action':torch.tensor([i/10]),'observation.images.front':torch.zeros(3,16,16),'observation.images.wrist':torch.zeros(3,16,16),camera_key():torch.zeros(3,16,16)}
def test_workflow(tmp_path,monkeypatch):
    torch.set_num_threads(1)
    monkeypatch.setattr(trainer,'dataset',lambda c:Fixture()); monkeypatch.setattr(inference,'dataset',lambda c:Fixture())
    args=['train.device=cpu','train.steps=2','train.batch_size=2','train.checkpoint_every=1','dataset.train_fraction=0.6','dataset.val_fraction=0.2',f'logging.output={tmp_path}',f'logging.train_root={tmp_path}/outputs/train']
    c=load(args); bc.Plugin().train(c)
    model = model_directory(tmp_path)
    assert model.parent == tmp_path / 'outputs/train' and model.name.startswith('bc_')
    assert (model / 'checkpoints/000001/bc.pt').is_file()
    checkpoint = model / 'checkpoints/000002/bc.pt'
    assert checkpoint.is_file()
    c=load(args+[f'inference.checkpoint={checkpoint}']); inference.run(c)
    assert len(json.loads((tmp_path/'predictions.json').read_text()))==2
