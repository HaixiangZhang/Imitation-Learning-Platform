import json
import sys
from pathlib import Path

from . import result
from .config import load


def summarize(rows):
    if not rows or any(type(row['success']) is not bool for row in rows):
        raise ValueError('explicit boolean trial outcomes required')
    return {'trials': len(rows), 'success_rate': sum(row['success'] for row in rows) / len(rows)}


def run(path, c):
    summary = summarize(json.loads(Path(path).read_text()))
    result.write(
        c,
        result.payload(
            'evaluate',
            'success',
            f"评估 {summary['trials']} 次，成功率 {summary['success_rate']:.2%}",
            metrics=summary,
            artifacts=[result.artifact('trials', path)],
        ),
    )
    return summary


def main(argv=None):
    args = sys.argv[1:] if argv is None else list(argv)
    if not args:
        raise SystemExit('usage: python -m ilbench.evaluate <trials.json> [config overrides]')
    c = load(args[1:])
    try:
        summary = run(args[0], c)
    except Exception as exc:
        result.failed(c, 'evaluate', exc)
        raise
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
