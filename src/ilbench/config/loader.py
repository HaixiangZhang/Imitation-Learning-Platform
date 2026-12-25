import math
from pathlib import Path
import re
import sys
import yaml

from ..paths import CONFIG_DIR
from .validation import validate_cross_fields


class Config(dict):
    def __getattr__(self, key):
        try:
            return self[key]
        except KeyError as exc:
            raise AttributeError(key) from exc


def wrap(value):
    if isinstance(value, dict):
        return Config({key: wrap(item) for key, item in value.items()})
    if isinstance(value, list):
        return [wrap(item) for item in value]
    return value


def plain(value):
    if isinstance(value, dict):
        return {key: plain(item) for key, item in value.items()}
    if isinstance(value, list):
        return [plain(item) for item in value]
    return value


def validate(config):
    try:
        train = config['train']
        steps, batch_size, lr = train['steps'], train['batch_size'], train['lr']
    except (KeyError, TypeError) as exc:
        raise ValueError('missing training settings: train.steps/train.batch_size/train.lr') from exc
    if (type(steps) is not int or steps < 1 or type(batch_size) is not int or batch_size < 1
            or type(lr) not in (int, float) or lr <= 0 or not math.isfinite(lr)):
        raise ValueError('invalid training settings')
    validate_cross_fields(config)


def merge_fields(group, fields):
    """@_here_ 引入的参数归入当前组，禁止静默覆盖已有安全配置。"""
    duplicate = group.keys() & fields.keys()
    if duplicate:
        raise ValueError(f'配置参数重复：{sorted(duplicate)}')
    group.update(fields)


def load(args=None, config_dir=None):
    root = Path(config_dir) if config_dir is not None else CONFIG_DIR
    read = lambda path: yaml.safe_load(path.read_text())
    base = read(root / 'config.yaml')
    groups = {k: v for d in base.pop('defaults') if isinstance(d, dict) for k, v in d.items()}
    overrides = dict(a.split('=', 1) for a in (sys.argv[1:] if args is None else args))
    for key in list(overrides):
        if key in groups:
            groups[key] = overrides.pop(key)
    config = base
    for key, value in groups.items():
        if not str(value).replace('_', '').replace('-', '').isalnum():
            raise ValueError('invalid config group')
        group = read(root / key / f'{value}.yaml')
        for entry in group.pop('defaults', []):
            if isinstance(entry, dict):
                for child, name in entry.items():
                    child, _, package = child.strip('/').partition('@')
                    if not all(str(part).replace('_', '').replace('-', '').isalnum() for part in (child, name)):
                        raise ValueError('invalid config group')
                    fields = read(root / child / f'{name}.yaml')
                    if package == '_here_':
                        merge_fields(group, fields)
                    else:
                        config[child] = fields
        config[key] = group
    for key, value in overrides.items():
        parts = key.lstrip('+').split('.')
        node = config
        for part in parts[:-1]:
            node = node[part]
        if parts[-1] not in node and not key.startswith('+'):
            raise ValueError(f'unknown override {key}')
        # JSON emits e.g. 1e-05 without a decimal point. PyYAML treats this as text.
        if parts == ['train', 'lr'] and re.fullmatch(r'[+-]?[0-9]+[eE][+-]?[0-9]+', value):
            node[parts[-1]] = float(value)
        else:
            node[parts[-1]] = yaml.safe_load(value)
    validate(config)
    return wrap(config)
