import json

import torch
from torch.utils.data import DataLoader, Subset

from ...config import snapshot
from ...hub import local_path
from ...data.dataset import camera_keys, dataset, split
from .model import BC


def train(c):
    torch.manual_seed(c.seed)
    ds = dataset(c)
    parts = split(ds, c)
    sample = ds[0]
    keys = camera_keys(ds, sample)
    if not keys and c.camera['keys']:
        raise ValueError('缺少相机 feature：数据集没有 image 或 video 字段')
    dims = (sample['observation.state'].numel(), sample['action'].numel(), keys)
    model = BC(*dims).to(c.train.device)
    optimizer = torch.optim.AdamW(model.parameters(), lr=c.train.lr)

    ids = set(parts['train'])
    indices = [i for i, e in enumerate(ds.hf_dataset['episode_index']) if int(e) in ids]
    loader = DataLoader(Subset(ds, indices), batch_size=c.train.batch_size, shuffle=True)

    step = 0
    model.train()
    path = snapshot(c)
    (path / 'split.json').write_text(json.dumps(parts))

    if c.train.resume:
        checkpoint = torch.load(local_path(c.train.resume), map_location=c.train.device, weights_only=True)
        if checkpoint['dims'] != dims or checkpoint['split'] != parts:
            raise ValueError('resume mismatch')
        model.load_state_dict(checkpoint['weights'])
        optimizer.load_state_dict(checkpoint['optimizer'])
        step = checkpoint['step']

    val_ids = set(parts['val'])
    val = DataLoader(
        Subset(ds, [i for i, e in enumerate(ds.hf_dataset['episode_index']) if int(e) in val_ids]),
        batch_size=c.train.batch_size,
    )

    def save():
        model.eval()
        total = count = 0
        with torch.no_grad():
            for batch in val:
                batch = {key: batch[key].to(c.train.device) for key in ['observation.state', 'action', *keys]}
                total += (model(batch) - batch['action']).square().sum().item()
                count += batch['action'].numel()
        with (path / 'metrics.jsonl').open('a') as file:
            file.write(json.dumps({'step': step, 'val_mse': total / count}) + '\n')
        torch.save(
            {
                'dims': dims,
                'weights': model.state_dict(),
                'optimizer': optimizer.state_dict(),
                'step': step,
                'split': parts,
            },
            path / 'bc.pt',
        )
        model.train()

    while step < c.train.steps:
        for batch in loader:
            batch = {key: batch[key].to(c.train.device) for key in ['observation.state', 'action', *keys]}
            loss = (model(batch) - batch['action']).square().mean()
            optimizer.zero_grad()
            loss.backward()
            optimizer.step()
            step += 1
            if step % 100 == 0:
                print(step, float(loss.detach()))
            if step % c.train.checkpoint_every == 0:
                save()
            if step >= c.train.steps:
                break
    save()
