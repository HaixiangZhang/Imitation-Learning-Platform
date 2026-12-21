"""Offline installation checks. No device access, package installation or model loading."""

from __future__ import annotations

import argparse
from collections.abc import Iterator
import importlib.metadata as metadata
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def packages(args: argparse.Namespace) -> Iterator[str]:
    from packaging.requirements import Requirement

    if sys.version_info >= (3, 11):
        import tomllib
    else:
        import tomli as tomllib

    project = tomllib.loads((ROOT / 'pyproject.toml').read_text('utf-8'))['project']
    requirements = list(project['dependencies'])
    for extra in ('server', 'robot', 'test'):
        if extra == 'server' or getattr(args, extra):
            requirements.extend(project['optional-dependencies'][extra])
    if args.policy:
        requirements.append('torch')
    for command in project['scripts']:
        if shutil.which(command):
            continue
        if command == 'ilbench-policy-server':
            print('[warn] 未找到独立策略服务命令，可用 python -m ilbench.policy_server 或重新安装 .[inference]')
        else:
            yield f'找不到 {command}，请激活项目环境并执行 python -m pip install -e ".[server]"'
    if args.robot:
        requirements.extend(['datasets', 'pyarrow', 'pandas', 'pynput', 'jsonlines', 'deepdiff'])
        if not importlib.util.find_spec('cv2'):
            yield '缺少 cv2，请检查 OpenCV 安装'
    for raw in dict.fromkeys(requirements):
        req = Requirement(raw)
        try:
            version = metadata.version(req.name)
        except metadata.PackageNotFoundError:
            yield f'缺少 {req}'
            continue
        if not req.specifier.contains(version, prereleases=True):
            yield f'{req.name} {version} 不符合 {req}'
        else:
            print(f'[ok] {req.name} {version}')


def frontend() -> Iterator[str]:
    web = ROOT / 'web'
    if not shutil.which('npm'):
        yield '找不到 npm'
    try:
        version = subprocess.check_output(['node', '--version'], text=True, timeout=5).strip()
        major, minor, patch = map(int, version.lstrip('v').split('.'))
        if not ((major == 20 and minor >= 19) or (major, minor) >= (22, 12)):
            yield f'Node {version} 不满足 Vite 要求（^20.19.0 或 >=22.12.0）'
        else:
            print(f'[ok] Node {version}')
    except (OSError, ValueError, subprocess.SubprocessError):
        yield '无法读取 node --version'
    manifest = json.loads((web / 'package.json').read_text('utf-8'))
    missing = [name for name in manifest['dependencies'] | manifest['devDependencies']
               if not (web / 'node_modules' / name / 'package.json').is_file()]
    if missing:
        yield f'缺少 {", ".join(missing)}，请在 web/ 执行 npm ci'
    if not (web / 'dist/index.html').is_file():
        yield '缺少 web/dist/index.html，请在 web/ 执行 npm run build'


def configuration(policy: str | None, robot: bool) -> Iterator[str]:
    from ilbench.config import load
    from ilbench.models import EXPECTED_PRETRAINED, inspect_pretrained

    config = load([f'policy={policy}'] if policy else [])
    print(f'[ok] 配置 policy={config.policy.name}')
    if robot:
        for command in (config.backend.record_command, config.backend.train_command):
            if not shutil.which(command):
                yield f'找不到 {command}，请核对 LeRobot 安装和 PATH'
    if not policy:
        return
    path = config.policy.pretrained or EXPECTED_PRETRAINED[policy]
    if not path:
        print('[ok] 从零训练无需策略底模')
        return
    result = inspect_pretrained(policy, path)
    if result['status'] != 'ok' or result.get('warning'):
        yield f"{path} 快检未通过，{result['detail']}"
    else:
        print(f'[ok] 底模 {path}')
        if not config.policy.pretrained:
            print('请在训练页保存底模路径后使用')


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='离线检查 Studio 环境，详见 docs/ENVIRONMENT.md')
    parser.add_argument('--web', action='store_true', help='检查 Node、npm、前端依赖及构建入口')
    parser.add_argument('--robot', action='store_true', help='检查机器人和数据集依赖')
    parser.add_argument('--test', action='store_true', help='检查 Python 测试依赖')
    parser.add_argument('--policy', choices=('bc', 'act', 'smolvla', 'pi05', 'groot_n15'),
                        help='检查指定策略配置和本地底模')
    args = parser.parse_args(argv)
    print(f"Python {sys.version.split()[0]} ({sys.executable}) Conda={os.getenv('CONDA_DEFAULT_ENV', '未激活')}")
    if sys.version_info < (3, 10):
        print('[fail] 需要 Python >=3.10')
        return 1
    checks = [('依赖', packages(args)), ('配置与模型', configuration(args.policy, args.robot))]
    if args.web:
        checks.append(('前端', frontend()))
    failures = []
    for name, check in checks:
        try:
            failures.extend(check)
        except ImportError as exc:
            failures.append(f'{name} 缺少模块 {exc.name}')
        except Exception as exc:
            # YAML 异常可能带出原文和令牌。保留异常类别，不打印原始内容。
            failures.append(f'{name} 检查失败 ({type(exc).__name__})，请核对配置及文件权限')
    for error in failures:
        print(f'[fail] {error}')
    print(f'{len(failures)} 项失败，安装与排查见 docs/ENVIRONMENT.md')
    return int(bool(failures))


if __name__ == '__main__':
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(ROOT / 'src'))
    raise SystemExit(main())
