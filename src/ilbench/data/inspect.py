import json

from pathlib import Path

from . import history, quality
from .dataset import dataset, split
from .. import result
from ..config import load
from ..hub import disable


def inspect_dataset(c, ds=None, extra: dict | None = None, with_split: bool = True) -> dict:
    ds = ds if ds is not None else dataset(c)
    report = quality.report(c, ds)

    parts = None
    split_error = None
    if with_split:
        try:
            parts = split(ds, c)
        except ValueError as exc:
            split_error = str(exc)
            report['warnings'].append('数据划分未生成：' + split_error)

    output = quality.write(c, report)
    if parts is not None:
        (output.parent / 'split.json').write_text(json.dumps(parts, indent=2))

    manifest = quality.manifest(c, report, extra)
    manifest['split'] = parts
    quality.write(c, manifest, 'manifest.json')

    episodes = report['episodes']
    artifacts = [
        result.artifact('quality', output),
        result.artifact('manifest', output.parent / 'manifest.json'),
    ]
    if parts is not None:
        artifacts.append(result.artifact('split', output.parent / 'split.json'))
    result.write(
        c,
        result.payload(
            'inspect',
            'success' if report['ok'] else 'failed',
            f"检查 {episodes['count']} 集，错误 {len(report['errors'])} 项，"
            f"warning {len(report['warnings'])} 项，fingerprint={report['fingerprint'][:12] or '-'}",
            metrics={
                'episodes': episodes['count'],
                'fps': report['fps']['dataset'],
                'bad_episodes': len(episodes['bad']),
            },
            artifacts=artifacts,
            quality=result.quality_field(report),
            dataset=result.dataset_field(c, report['fingerprint']),
            split=parts,
        ),
    )

    if with_split and c.dataset.root:
        history.record({Path(ds.root): bool(report['ok'] and parts)}, 'quality', c.dataset)
    return {
        'quality': report,
        'split': parts,
        'split_error': split_error,
        'output': str(output.parent),
        'fingerprint': report['fingerprint'],
    }


def main(argv=None):
    c = load(argv)
    disable(c)
    found = inspect_dataset(c)
    report = found['quality']
    print(
        f"episodes={report['episodes']['count']} fps={report['fps']['dataset']} "
        f"fingerprint={report['fingerprint'][:12] or '-'}"
    )
    print('dataset cameras:', report['camera_keys'])
    for item in report['errors']:
        print(f'[error] {item}')
    for item in report['warnings']:
        print(f'[warn] {item}')
    print('split:', found['split'])
    print('output:', found['output'])
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
