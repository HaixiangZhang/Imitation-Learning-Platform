import json

from . import result
from .config import load, snapshot
from .data.quality import fingerprint
from .hub import disable, local_path
from .models import require
from .policies.registry import load_plugin
from .policies.training_output import model_directory, saved_weights

MODEL_SUFFIXES = ('.pt', '.safetensors', '.bin')


def read_metrics(path):
    """读取 metrics.jsonl，跳过无法解析的行。"""
    file = path / 'metrics.jsonl'
    if not file.is_file():
        return []
    rows = []
    for line in file.read_text().splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


def best_val(rows):
    """返回 (最小 val_mse, 对应 step)；没有验证记录时返回 (None, None)。"""
    scored = [row for row in rows if isinstance(row.get('val_mse'), (int, float))]
    if not scored:
        return None, None
    best = min(scored, key=lambda row: row['val_mse'])
    return float(best['val_mse']), best.get('step')


def checkpoint(path):
    """返回输出目录里最新的权重文件；原生后端没产出权重时返回 None。"""
    model = model_directory(path)
    if model is None:
        files = [item for item in path.rglob('*') if item.is_file() and item.suffix in MODEL_SUFFIXES]
        return max(files, key=lambda item: item.stat().st_mtime) if files else None
    return next(iter(saved_weights(model)), None)


def main(argv=None):
    c = load(argv)
    disable(c)
    require(c, 'train')
    try:
        load_plugin(c).train(c)
    except Exception as exc:
        result.failed(c, 'train', exc)
        raise

    path = snapshot(c)
    rows = read_metrics(path)
    mse, best_step = best_val(rows)
    steps = rows[-1].get('step') if rows else c.train.steps
    metrics = {'steps': steps}
    if mse is not None:
        metrics['val_mse'] = mse
        metrics['best_step'] = best_step

    artifacts = []
    weights = checkpoint(path)
    if weights is not None:
        artifacts.append(result.artifact('checkpoint', weights, 'model'))
    if rows:
        artifacts.append(result.artifact('metrics', path / 'metrics.jsonl', 'text'))
    if (path / 'split.json').is_file():
        artifacts.append(result.artifact('split', path / 'split.json', 'json'))

    root = local_path(c.dataset.root) if c.dataset.root else None
    if mse is None:
        summary = f'训练完成：{steps} 步'
    else:
        summary = f'训练完成：{steps} 步，best val_mse={mse:.6f} @ step {best_step}'
    result.write(
        c,
        result.payload(
            'train',
            'success',
            summary,
            metrics=metrics,
            artifacts=artifacts,
            dataset=result.dataset_field(c, fingerprint(root) if root else ''),
        ),
    )
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
