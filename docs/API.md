# Studio API

服务默认监听 `http://127.0.0.1:8765`，所有业务接口位于 `/api`。OpenAPI 文档在 `/docs`，原始 schema 在 `/openapi.json`。

错误统一返回：

```json
{"error": "错误说明"}
```

## 配置

### GET /api/policies

返回可用策略名，来自 `configs/policy/*.yaml`。

```json
["act", "bc", "groot_n15", "pi05", "smolvla"]
```

### GET /api/config?policy=bc

返回按 `policy` 联动后的完整配置。字段与 YAML 结构一致。

### POST /api/validate

```json
{
  "policy": "bc",
  "overrides": {"train.steps": 100}
}
```

成功返回解析后的配置；未知字段、受保护字段或非法值返回 400。受保护字段包括 `policy.plugin`、`backend.train_command`、`inference.execute` 及其子字段。

### POST /api/command

根据策略和覆盖参数生成可复制的 CLI 命令，不启动任务：

```json
{"action": "train", "policy": "bc", "overrides": {"train.steps": 1234}}
```

```json
{
  "argv": ["/path/python", "-u", "-m", "ilbench.train", "policy=bc", "train.steps=1234"],
  "display": "ilbench train policy=bc train.steps=1234"
}
```

### POST /api/terminal

请求体与 `/api/command` 相同。服务端使用解析后的参数构造命令并在宿主机图形终端中打开；不接受客户端传入的原始命令。找不到可用终端时返回 400。

### WS /api/terminal/ws

环境准备页使用的交互式终端。服务端在项目根目录启动登录 shell，通过 PTY 转发输入输出。客户端发送 JSON 文本帧：

```json
{"type": "input", "data": "ls -l\n"}
{"type": "resize", "rows": 30, "cols": 120}
```

服务端以文本帧返回终端输出。WebSocket 校验完整 Origin（host + port），只接受本机来源；设置 `STUDIO_TOKEN` 后需在连接 URL 上带 `?token=...`。断开时终止 shell 进程组。快捷命令由前端维护，通过该连接发送，不在服务端执行白名单。

### GET /api/config/workspace?policy=bc

返回配置组合视图，供配置中心定位源码：

```json
{
  "policy": "bc",
  "policies": ["act", "bc"],
  "config": {},
  "params": [
    {
      "path": "train.steps",
      "file": "configs/train/bc.yaml",
      "local_path": "steps",
      "line": 2,
      "column": 8,
      "value": 50000,
      "kind": "number",
      "tag": "tune",
      "editable": true,
      "protected": false,
      "shared": false,
      "used_by": ["bc"]
    }
  ],
  "files": [
    {"path": "configs/config.yaml", "name": "config.yaml", "content": "...", "hash": "sha256"}
  ]
}
```

`line` / `column` 为 1-based；`shared` 表示该文件被多个策略共用；`protected` 字段在参数树中只读。

### POST /api/config/preview

```json
{"policy": "bc", "files": {"configs/train/bc.yaml": "steps: 100\n"}}
```

用草稿内容组合并校验配置，成功返回 `{"ok": true, "config": {}, "params": []}`，失败返回 `{"ok": false, "error": "..."}`。

### POST /api/config/patch

```json
{
  "file": "configs/robot/dm_follower.yaml",
  "path": "args.port",
  "value": "/dev/com-8",
  "content": "当前文件草稿"
}
```

`path` 为文件内点路径。返回保留注释的 `content` 与更新后的 `line` / `column`。

### POST /api/config/save

```json
{
  "policy": "bc",
  "files": [
    {"path": "configs/train/bc.yaml", "content": "steps: 1234\n", "hash": "sha256"}
  ]
}
```

写入前校验组合结果并备份到 `var/config-backups/<时间戳>/`。`hash` 与服务端文件不一致时返回 409，表示文件已被其他修改。

### GET /api/config/impact?path=configs/dataset/default.yaml

返回该文件被哪些策略使用：

```json
{"path": "configs/dataset/default.yaml", "policies": ["act", "bc"], "shared": true}
```

## 数据集

### POST /api/dataset/preview

```json
{"policy": "bc", "root": "data/recordings/pick_place"}
```

`root` 省略时读取配置中的 `dataset.root`。返回数据集的 `stats`、`features`、`tasks` 和三层以内的目录树：

```json
{
  "exists": true,
  "path": ".../data/recordings/pick_place",
  "stats": [{"label": "episodes", "value": "3"}],
  "features": [{"key": "observation.images.top", "dtype": "video", "shape": "480 × 640 × 3"}],
  "tasks": ["把方块放进盒子"],
  "tree": [{"name": "meta", "type": "dir", "children": []}],
  "truncated": false
}
```

路径不存在或未配置时返回 `exists: false` 和 `message`，不会创建目录。

### GET /api/dataset/scan

扫描项目根目录下的 `data/`，返回包含 `meta/info.json` 的数据集（最多三层）：

```json
{
  "root": "data",
  "relative_root": "data",
  "exists": true,
  "datasets": [
    {
      "name": "pick_place",
      "path": "data/recordings/pick_place",
      "episodes": 3,
      "frames": 900,
      "fps": 30,
      "robot_type": "dm_arm",
      "updated": 1765340000.0
    }
  ]
}
```

`data/` 不存在时返回 `exists: false` 和空列表，不报错。

### GET /api/dataset/quality?path=...&policy=bc

读取数据集目录下的 `quality.json`、`manifest.json`、`split.json`，供数据检查页展示质量状态。`path` 缺省时回落到当前策略的 `dataset.root` 或最近一次 inspect 任务输出。缺失或损坏的文件返回 `null` 并写入 `warnings`，不会返回 500。

```json
{
  "exists": true,
  "path": "data/recordings/pick_place",
  "quality": {"ok": true, "episodes": {"count": 3}, "errors": [], "warnings": []},
  "manifest": {"fingerprint": "...", "split": {}},
  "split": {"train": [0, 1], "val": [2]},
  "warnings": []
}
```

## 产物

### GET /api/artifacts?policy=bc

汇总工作台产物位置，供工作台卡片展示：

```json
{
  "dataset": {"path": "data/recordings/pick_place", "exists": false, "episodes": null, "frames": null},
  "weights": {"path": "var/jobs", "exists": true, "count": 0, "latest": null},
  "jobs": {"path": "var/jobs", "count": 33},
  "configs": {"path": "configs", "files": 25}
}
```

## 任务

### POST /api/launch

```json
{
  "action": "train",
  "policy": "bc",
  "overrides": {"train.steps": 100},
  "confirm": false
}
```

`action` 可取 `record`、`inspect`、`train`、`inference`、`evaluate`。`record` 必须传 `confirm: true`。`evaluate` 必须传 `trials`，值为试验结果 JSON 路径。一次只允许一个运行中的任务。

返回任务对象：

```json
{
  "id": "20fe18cd3d09",
  "action": "train",
  "policy": "bc",
  "status": "running",
  "created": 1765340000.0,
  "command": ["python", "-u", "-m", "ilbench.train", "policy=bc"],
  "output": "var/jobs/20fe18cd3d09/output"
}
```

### GET /api/jobs

返回按创建时间倒序的任务列表。服务重启后，未被追踪的 `running` 任务显示为 `interrupted`。支持 `action`、`status`、`policy`、`limit`、`offset` 查询参数；不带 `limit`/`offset` 时返回数组，带分页参数时返回：

```json
{"items": [], "total": 0, "limit": 20, "offset": 0}
```

### GET /api/jobs/{id}

返回任务详情：

```json
{
  "job": {"id": "..."},
  "log": "console.log 尾部内容",
  "log_size": 12345,
  "metrics": [{"step": 100, "val_mse": 0.12}],
  "artifacts": ["var/jobs/.../output/bc.pt"]
}
```

也可使用兼容路径 `GET /api/detail?id=...`。`log_size` 是完整日志的字节数，前端用它作为 SSE 的初始 `offset`。

### GET /api/jobs/{id}/result

读取任务输出目录下的 `result.json`。存在时返回 `{"available": true, "result": {...}}`，不存在时返回 `{"available": false}`。结果结构包含 `action`、`status`、`summary`、`metrics`、`artifacts`、`quality`、`dataset`、`config`、`versions`。

### POST /api/stop

```json
{"id": "20fe18cd3d09"}
```

向任务进程组发送 SIGTERM。也可使用 `POST /api/jobs/{id}/stop`。这不是硬件急停。

### GET /api/jobs/{id}/logs?offset=0

SSE 日志流。`offset` 是已经读取的字节数，避免重复发送。

```text
data: {"chunk": "..."}

event: end
data: {"status": "completed"}
```

### POST /api/jobs/{id}/gripper

向正在运行的采集任务发送夹爪命令。服务端把命令写入该任务的 `gripper.txt`，驱动在下一帧读取，不影响 `lerobot-record` 的录制按键。

```json
{"command": "close"}
```

`command` 可取 `open`、`close`、`toggle`。仅对 `action=record` 且 `status=running` 的任务有效；其他任务返回 400，任务不存在返回 404。等价 CLI 命令：

```bash
PYTHONPATH=src python -m ilbench.hardware.dm_arm.gripper close
```

## 视频流

配置在 `configs/stream/default.yaml`。默认 `mode: local` 时由工作台直接打开 `camera.devices` 中的相机，输出 MJPEG，不依赖 rerun。

### GET /api/stream

返回启用的相机、预览帧率、状态、最近帧时间和远程转发状态。

### GET /api/stream/{camera}/mjpeg

MJPEG 流，`multipart/x-mixed-replace`。`{camera}` 是 `camera.devices` 中的名称，需要 URL 编码。最后一个预览断开后自动释放相机。

### GET /api/stream/{camera}/snapshot

返回最新一帧 JPEG，适合缩略图或前端降级预览。

### POST /api/stream/{camera}/frames

外部推流接口。请求体为 JPEG 原始字节，`Content-Type: image/jpeg`；配置了 `stream.ingest_token` 时需带 `X-Stream-Token`。token 为空时仅接受本机 Origin 或无 Origin 的非浏览器客户端，远程 Origin 返回 400。用于 `mode: push`、跨机器采集，或采集任务占用相机时由采集进程推帧。

```bash
curl -X POST -H 'Content-Type: image/jpeg' \
  --data-binary @frame.jpg \
  http://127.0.0.1:8765/api/stream/USB%20Camera/frames
```

### 远程转发

`stream.remote.enabled=true` 且填写 `push_url` 后，本地帧会以后台队列方式 POST 到该地址，协议与上面的推流接口一致，可直接指向另一台工作台。需要 WebRTC、RTSP 或 WebSocket 时，实现 `src/ilbench/stream/remote.py` 中的 `RemoteLink` 协议即可。

## 健康检查

`GET /api/health` 返回 `{"ok": true}`。

### GET /api/runtime

返回服务端解释器、Python 版本、项目根、离线状态、关键包、GPU、串口和相机配置。只做只读探测，不打开设备；`torch`/`lerobot` 缺失时对应字段为 `null`。
