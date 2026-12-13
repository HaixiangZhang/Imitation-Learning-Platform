import json
import logging
from pathlib import Path

from ...paths import JOBS_DIR

logger = logging.getLogger('ilbench.server.store')

REQUIRED_FIELDS = ('id', 'action', 'status', 'created', 'output')


class JobStore:
    def __init__(self, root: Path | None = None):
        self.root = Path(root or JOBS_DIR)
        self.root.mkdir(parents=True, exist_ok=True)

    def folder(self, ident: str) -> Path:
        if not ident or ident in ('.', '..') or '/' in ident or '\\' in ident:
            raise ValueError('invalid job id')
        return self.root / ident

    def write(self, job: dict) -> None:
        folder = self.folder(job['id'])
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / 'job.json'
        tmp = path.with_suffix('.tmp')
        tmp.write_text(json.dumps(job, ensure_ascii=False, indent=2))
        tmp.replace(path)

    def read(self, ident: str) -> dict:
        path = self.folder(ident) / 'job.json'
        try:
            raw = path.read_text()
        except FileNotFoundError as exc:
            raise FileNotFoundError(f'job {ident} has no job.json') from exc
        try:
            job = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise RuntimeError(f'job {ident} record is not valid JSON: {exc}') from exc
        if not isinstance(job, dict):
            raise RuntimeError(f'job {ident} record must be a JSON object')
        missing = [key for key in REQUIRED_FIELDS if key not in job]
        if missing:
            raise RuntimeError(f'job {ident} record is missing fields: {", ".join(missing)}')
        if not isinstance(job['created'], (int, float)) or isinstance(job['created'], bool):
            raise RuntimeError(f'job {ident} record has invalid created timestamp')
        return job

    def all(self) -> list[dict]:
        jobs = []
        for path in self.root.glob('*/job.json'):
            try:
                job = self.read(path.parent.name)
            except (FileNotFoundError, RuntimeError, ValueError, OSError) as exc:
                logger.warning('skip unreadable job record %s: %s', path, exc)
                continue
            jobs.append(job)
        return sorted(jobs, key=lambda job: job['created'], reverse=True)
