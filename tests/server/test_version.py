"""版本号一致性：pyproject、web/package.json 和 /api/version 必须对得上。

前端侧边栏和顶栏显示的是 `web/package.json` 的版本，后端 OpenAPI 和
`/api/version` 用的是 ``ilbench.__version__``；两者不一致时页面会提示
“前端构建与后端版本不一致”，所以三者要在发布时一起改。
"""

import json
import re
from pathlib import Path

from fastapi.testclient import TestClient

import ilbench
from ilbench.server.app import create_app
from ilbench.server.jobs.runner import Runner
from ilbench.server.jobs.store import JobStore
from ilbench.server.services.job_service import JobService

BASE_URL = 'http://127.0.0.1'
# 源码根目录：src/ilbench/__init__.py 的上两级，不受 ILBENCH_HOME 影响。
SOURCE_ROOT = Path(ilbench.__file__).resolve().parents[2]


def _pyproject_version() -> str:
    text = (SOURCE_ROOT / 'pyproject.toml').read_text(encoding='utf-8')
    match = re.search(r'^version = "([^"]+)"', text, re.MULTILINE)
    assert match, 'pyproject.toml 缺少 version'
    return match.group(1)


def test_versions_stay_in_sync():
    pyproject = _pyproject_version()
    frontend = json.loads((SOURCE_ROOT / 'web' / 'package.json').read_text(encoding='utf-8'))
    assert ilbench.__version__ == pyproject
    assert frontend['version'] == pyproject
    lock = json.loads((SOURCE_ROOT / 'web' / 'package-lock.json').read_text(encoding='utf-8'))
    assert frontend['name'] == lock['name'] == lock['packages']['']['name'] == 'ilbench-web'
    assert lock['version'] == lock['packages']['']['version'] == pyproject


def test_version_endpoint_reports_package_version(tmp_path):
    service = JobService(store=JobStore(tmp_path / 'jobs'), runner=Runner())
    client = TestClient(create_app(service), base_url=BASE_URL)

    assert client.app.title == ilbench.PROJECT_NAME == 'ILBench'
    response = client.get('/api/version')

    assert response.status_code == 200
    assert response.json() == {'version': ilbench.__version__}
