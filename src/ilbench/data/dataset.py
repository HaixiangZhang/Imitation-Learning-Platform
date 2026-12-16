import random,json
from pathlib import Path
from ..hub import local_path,disable

def dataset(c, episodes=None):
    disable(c)
    from lerobot.datasets.lerobot_dataset import LeRobotDataset
    kw={'root':str(local_path(c.dataset.root))} if c.dataset.root else {}
    if episodes is not None: kw['episodes']=episodes
    return LeRobotDataset(c.dataset.repo_id,**kw)

def split(ds,c):
    ids=sorted({int(x) for x in ds.hf_dataset['episode_index']})
    if c.dataset.split_file:
        parts=json.loads(local_path(c.dataset.split_file).read_text())
        flat=[i for k in ('train','val','test') for i in parts[k]]
        if sorted(flat)!=ids or any(not parts[k] for k in ('train','val','test')): raise ValueError('invalid split manifest')
        return parts
    random.Random(c.seed).shuffle(ids)
    a=int(len(ids)*c.dataset.train_fraction); b=a+int(len(ids)*c.dataset.val_fraction)
    if not 0<a<b<len(ids): raise ValueError('not enough episodes for split')
    return dict(train=ids[:a],val=ids[a:b],test=ids[b:])
