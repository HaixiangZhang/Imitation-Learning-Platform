import json,time
import numpy as np
from . import result
from .config import load,snapshot
from .hub import disable
from .models import require
from .policies.registry import load_plugin
from .data.dataset import dataset,split
from .data.quality import fingerprint

def run(c):
    disable(c); require(c,'infer')
    if c.inference.execute: raise ValueError('hardware execution is outside this hardware-independent release')
    ds=dataset(c); ids=set(split(ds,c)[c.inference.split]); predict=load_plugin(c).runtime(c)
    rows=[]; previous=None
    for i,e in enumerate(ds.hf_dataset['episode_index']):
        e=int(e)
        if e not in ids: continue
        if e!=previous and hasattr(predict,'reset'): predict.reset()
        previous=e; obs=ds[i]; t=time.perf_counter(); a=np.asarray(predict(obs)); elapsed=time.perf_counter()-t
        target=np.asarray(obs['action']);
        if a.shape!=target.shape or not np.isfinite(a).all(): raise ValueError('invalid prediction')
        rows.append({'episode':e,'index':i,'action':a.tolist(),'target':target.tolist(),'mse':float(np.mean((a-target)**2)),'latency_ms':elapsed*1000})
        if len(rows)>=c.inference.max_steps: break
    if not rows: raise ValueError('no evaluation frames')
    mse=float(np.mean([r['mse'] for r in rows])); latency=float(np.mean([r['latency_ms'] for r in rows]))
    p=snapshot(c); (p/'predictions.json').write_text(json.dumps(rows,indent=2))
    print(json.dumps({'frames':len(rows),'mse':mse,'latency_ms':latency}))
    root=getattr(ds,'root','')
    result.write(c,result.payload(
        'inference','success',
        f"推理 {len(rows)} 帧，mse={mse:.6f}，latency={latency:.3f}ms",
        metrics={'frames':len(rows),'mse':mse,'latency_ms':latency},
        artifacts=[result.artifact('predictions',p/'predictions.json')],
        dataset=result.dataset_field(c,fingerprint(root) if root else ''),
    ))

def main(argv=None):
    c=load(argv)
    try: run(c)
    except Exception as exc:
        result.failed(c,'inference',exc)
        raise
    return 0

if __name__=='__main__': raise SystemExit(main())
