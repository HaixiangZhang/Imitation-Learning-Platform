import json

from ...config import load
from ...config.snapshot import redact, secret_key
from ...paths import CONFIG_DIR

PROTECTED = {'policy', 'policy.plugin', 'backend.train_command', 'inference.live', 'safety.max_action_age_s', 'inference.execute', 'inference.confirm_execute',
             'remote.token', 'stream.ingest_token', 'stream.remote.token'}
PROTECTED_PREFIXES = ('policy.plugin.', 'backend.train_command.')


def resolve(policy: str, overrides: dict | None = None):
    args = ['policy=' + policy]
    for key, value in (overrides or {}).items():
        path = key.lstrip('+')
        if ('=' in key or path in PROTECTED or path.startswith(PROTECTED_PREFIXES)
                or secret_key(path) or redact(value) != value or path in {'inference', 'remote', 'stream'}):
            raise ValueError('Protected field: ' + key)
        args.append(key + '=' + json.dumps(value, ensure_ascii=False))
    return redact(load(args, config_dir=CONFIG_DIR)), args
