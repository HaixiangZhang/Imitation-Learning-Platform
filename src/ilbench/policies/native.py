import json
import os
import subprocess
import sys
from pathlib import Path

from .base import PolicyPlugin
from .gpu_plan import plan_gpus, visible_devices
from .training_output import new_model_directory
from .. import hub
from ..config import snapshot
from ..config.validation import validate_training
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
    args = [f'--config_path={path}', '--resume=true']
    # LeRobot 保存的是每进程批量。单卡恢复多卡检查点时，不能直接继承该值。
    state = path.parent.parent / 'training_state' / 'training_step.json'
    if state.is_file():
        progress = json.loads(state.read_text(encoding='utf-8'))
        step, processes = progress.get('step'), progress.get('num_processes', 1)
        if type(step) is not int or not 0 <= step < c.train.steps:
            raise ValueError('续训要求有效的已完成步数，且 train.steps 必须大于该步数')
        if type(processes) is not int or processes < 1:
            raise ValueError('检查点中的训练进程数无效')
        if c.train.get('gpu_count', 1) == 1 and processes > 1:
            args.append(f'--batch_size={c.train.batch_size}')
    # 不从导入的检查点继承远程作业或上传设置。
    if (saved.get('job') or {}).get('target'):
        args.append('--job.target=local')
    if saved.get('save_checkpoint_to_hub'):
        args.append('--save_checkpoint_to_hub=false')
    return args


def train_args(c, output, parts, keys):
    # 子进程使用当前 Python，避免启动服务时 PATH 中缺少 conda 的脚本目录。
    validate_training(c)
    sharded = c.train.get('model_sharding', False)
    command = c.backend.train_command
    count = c.train.get('gpu_count', 1)
    if sharded:
        args = [sys.executable, '-m', 'ilbench.policies.smolvla_sharded']
    elif count > 1:
        if command != 'lerobot-train':
            raise ValueError('多卡训练只支持内置 lerobot-train 入口')
        # 子进程已限制 CUDA_VISIBLE_DEVICES，避免本机 Accelerate 配置重新选卡。
        args = [sys.executable, '-m', 'accelerate.commands.launch', '--multi_gpu',
                f'--num_processes={count}', '--num_machines=1', '--machine_rank=0',
                '--main_process_port=0', '--gpu_ids=all', '--module', 'lerobot.scripts.lerobot_train']
    else:
        args = [sys.executable, '-m', 'lerobot.scripts.lerobot_train'] if command == 'lerobot-train' else [command]
    args += [f'--dataset.video_backend={video_backend()}', f'--steps={c.train.steps}',
             f'--output_dir={output}', f'--save_freq={c.train.checkpoint_every}',
             '--policy.push_to_hub=false', f'--policy.device={c.train.device}']
    if count > 1 and not sharded:
        args.append(f'--batch_size={c.train.batch_size // count}')
    elif not c.train.resume:
        args.append(f'--batch_size={c.train.batch_size}')
    if c.train.resume:
        args.extend(_resume_args(c, parts, keys))
    else:
        args += [f'--dataset.repo_id={c.dataset.repo_id}', f'--dataset.episodes={json.dumps(parts["train"])}',
                 f'--policy.optimizer_lr={c.train.lr}', f'--seed={c.seed}']
        if c.dataset.root:
            args.append(f'--dataset.root={hub.local_path(c.dataset.root)}')
        if c.policy.pretrained:
            # 清空预训练样例的输入规格，让 LeRobot make_policy 按实际 metadata 建立视觉和状态输入。
            args.extend([f'--policy.path={hub.local_path(c.policy.pretrained)}', '--policy.input_features=null'])
        else:
            args.append(f'--policy.type={c.policy.native_type}')
    reserved = {a[2:].split('=')[0] for a in args if a.startswith('--')}
    reserved.update({'policy', 'policy.path', 'policy.type', 'config_path', 'resume', 'batch_size',
                     'save_checkpoint_to_hub', 'job', 'job.target'})
    for key, value in c.train.extra.items():
        if not isinstance(key, str) or '=' in key or key in reserved:
            raise ValueError(f'duplicate override {key}')
        args.append(f'--{key}={value}')
    return args


def _isolate_sharded_env(env: dict[str, str]) -> None:
    """清理父进程的分布式启动参数，防止单进程分片加入外部进程组。"""
    # 当前代码可能来自独立工作树，子进程必须优先导入同一份运行时。
    source = str(Path(__file__).resolve().parents[2])
    env['PYTHONPATH'] = os.pathsep.join(filter(None, (source, env.get('PYTHONPATH'))))
    ranks = {'RANK', 'LOCAL_RANK', 'WORLD_SIZE', 'LOCAL_WORLD_SIZE', 'GROUP_RANK', 'ROLE_RANK',
             'ROLE_WORLD_SIZE', 'MASTER_ADDR', 'MASTER_PORT'}
    prefixes = ('ACCELERATE_', 'TORCHELASTIC_', 'OMPI_COMM_WORLD_', 'MV2_COMM_WORLD_', 'PMI_', 'PMIX_')
    for key in list(env):
        if key in ranks or key.startswith(prefixes):
            del env[key]


class Native(PolicyPlugin):
    def train(self, c):
        require(c, 'train')
        devices = plan_gpus(c)
        env = hub.env(c)
        if devices:
            env['CUDA_VISIBLE_DEVICES'] = visible_devices(devices, env)
            # 不继承会强制所有 rank 跑在 CPU 或同一张卡上的环境覆盖。
            if c.train.get('model_sharding'):
                _isolate_sharded_env(env)
                print(f'SmolVLA 单进程模型分片：逻辑 GPU {devices}，全局批量 {c.train.batch_size}', flush=True)
            else:
                env.pop('ACCELERATE_TORCH_DEVICE', None)
                print(f'多卡训练：逻辑 GPU {devices}，每卡批量 {c.train.batch_size // len(devices)}，'
                      f'全局批量 {c.train.batch_size}', flush=True)
            env['ACCELERATE_USE_CPU'] = 'false'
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
        subprocess.run(args, check=True, env=env)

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
            def predict_chunk(self, obs: dict, chunk_size: int):
                predict = getattr(model, 'predict_action_chunk', None)
                if not callable(predict):
                    raise NotImplementedError('模型不支持原生动作序列')
                batch = {k: v for k, v in obs.items() if k.startswith('observation.') or k == 'task'}
                with torch.inference_mode():
                    actions = predict(pre(batch))
                    if actions.ndim != 3 or actions.shape[0] != 1 or actions.shape[1] < 2:
                        raise NotImplementedError('模型没有返回单批次多步动作')
                    # post 接收与 select_action 相同的 [B, D]，逐步还原到真实关节单位。
                    return torch.stack([
                        post(action).reshape(-1) for action in actions[:, :chunk_size].unbind(1)
                    ]).detach().float().cpu().numpy()

            def __call__(self,obs):
                batch={k:v for k,v in obs.items() if k.startswith('observation.') or k=='task'}
                with torch.inference_mode(): return post(model.select_action(pre(batch))).detach().cpu().numpy().reshape(-1)
        return Runtime()
