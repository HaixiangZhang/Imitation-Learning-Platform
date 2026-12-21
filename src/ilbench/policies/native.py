import json
import subprocess
import sys

from .base import PolicyPlugin
from .training_output import new_model_directory
from .. import hub
from ..config import snapshot
from ..data.dataset import camera_keys, dataset, split
from ..data.video import video_backend
from ..models import require


def _resume_args(c, parts, keys):
    path = hub.local_path(c.train.resume)
    saved = json.loads(path.read_text(encoding='utf-8'))
    data = saved.get('dataset') or {}
    if data.get('root') and c.dataset.root:
        if hub.local_path(data['root']).resolve() != hub.local_path(c.dataset.root).resolve():
            raise ValueError('恢复权重的数据集路径与当前路径不一致')
    elif data.get('repo_id') != c.dataset.repo_id or bool(data.get('root')) != bool(c.dataset.root):
        raise ValueError('恢复权重的数据集与当前数据集不一致')
    if data.get('episodes') != parts['train']:
        raise ValueError('恢复权重的训练集划分不一致，请使用原训练的固定划分文件')
    inputs = (saved.get('policy') or {}).get('input_features') or {}
    expected = {key for key, spec in inputs.items() if spec.get('type') == 'VISUAL'}
    if expected and not expected.issubset(keys):
        raise ValueError('恢复权重的相机与当前数据集不一致，请检查原始训练配置')
    return [f'--config_path={path}', '--resume=true']


def train_args(c, output, parts, keys):
    # 子进程使用当前 Python，避免启动服务时 PATH 中缺少 conda 的脚本目录。
    command = c.backend.train_command
    args = [sys.executable, '-m', 'lerobot.scripts.lerobot_train'] if command == 'lerobot-train' else [command]
    args += [f'--dataset.video_backend={video_backend()}', f'--steps={c.train.steps}',
             f'--output_dir={output}', f'--save_freq={c.train.checkpoint_every}',
             '--policy.push_to_hub=false', f'--policy.device={c.train.device}']
    if c.train.resume:
        args.extend(_resume_args(c, parts, keys))
    else:
        args += [f'--dataset.repo_id={c.dataset.repo_id}', f'--dataset.episodes={json.dumps(parts["train"])}',
                 f'--batch_size={c.train.batch_size}', f'--policy.optimizer_lr={c.train.lr}', f'--seed={c.seed}']
        if c.dataset.root:
            args.append(f'--dataset.root={hub.local_path(c.dataset.root)}')
        if c.policy.pretrained:
            # 清空预训练样例的输入规格，让 LeRobot make_policy 按实际 metadata 建立视觉和状态输入。
            args.extend([f'--policy.path={hub.local_path(c.policy.pretrained)}', '--policy.input_features=null'])
        else:
            args.append(f'--policy.type={c.policy.native_type}')
    reserved = {a[2:].split('=')[0] for a in args if a.startswith('--')}
    for key, value in c.train.extra.items():
        if key in reserved or key in {'policy.path', 'policy.type', 'config_path', 'resume'}:
            raise ValueError(f'duplicate override {key}')
        args.append(f'--{key}={value}')
    return args


class Native(PolicyPlugin):
    def train(self, c):
        require(c, 'train')
        output = snapshot(c)
        ds = dataset(c)
        parts = split(ds, c)
        keys = camera_keys(ds)
        if not keys and c.camera['keys']:
            raise ValueError('数据集没有可用的视觉字段')
        model_dir = new_model_directory(c, output)
        args = train_args(c, model_dir, parts, keys)
        print(f'训练相机 {keys}，视频解码 {video_backend()}', flush=True)
        (output / 'split.json').write_text(json.dumps(parts))
        subprocess.run(args, check=True, env=hub.env(c))

    def runtime(self,c):
        require(c,'infer'); hub.disable(c)
        import torch
        from lerobot.configs.policies import PreTrainedConfig
        from lerobot.policies.factory import get_policy_class,make_pre_post_processors
        path=str(hub.local_path(c.inference.checkpoint))
        cfg = PreTrainedConfig.from_pretrained(path)
        if cfg.type != c.policy.native_type:
            raise ValueError(f'checkpoint 策略类型 {cfg.type} 与 {c.policy.native_type} 不匹配')
        cfg.device = c.inference.device
        model=get_policy_class(cfg.type).from_pretrained(path,config=cfg).to(cfg.device).eval()
        pre,post=make_pre_post_processors(cfg,pretrained_path=path,preprocessor_overrides={'device_processor':{'device':cfg.device}})
        class Runtime:
            camera_keys = tuple(key for key in (cfg.input_features or {}) if key.startswith('observation.images.'))

            def reset(self): model.reset()
            def __call__(self,obs):
                batch={k:v for k,v in obs.items() if k.startswith('observation.') or k=='task'}
                with torch.inference_mode(): return post(model.select_action(pre(batch))).detach().cpu().numpy().reshape(-1)
        return Runtime()
