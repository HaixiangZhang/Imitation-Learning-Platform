from pathlib import Path

import yaml

from ..paths import resolve_path


def secret_key(key: str) -> bool:
    name = key.rsplit('.', 1)[-1].lower()
    return name in {'token', 'secret', 'password', 'api_key', 'authorization'} or name.endswith('_token')


def redact(value):
    """Return plain, independent data without credentials, retaining the configuration shape."""
    if isinstance(value, dict):
        return {key: '' if secret_key(str(key)) else redact(item) for key, item in value.items()}
    if isinstance(value, list):
        return [redact(item) for item in value]
    return value


def snapshot(config) -> Path:
    path = resolve_path(config.logging.output)
    path.mkdir(parents=True, exist_ok=True)
    (path / 'config.yaml').write_text(yaml.safe_dump(redact(config), sort_keys=False))
    return path
