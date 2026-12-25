# ILBench API

服务默认监听 `http://127.0.0.1:8765`，所有业务接口位于 `/api`。OpenAPI 文档在 `/docs`，原始 schema 在 `/openapi.json`。

接口清单以当前服务的 OpenAPI 为准。主要分组包括配置、数据集、产物、任务、视频流、相机、模型检测、硬件预检、文档、遥操作、运行时与健康检查。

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

根据策略和覆盖参数生成可复制的 CLI 命令，不启动任务。远程作业的 `display` 使用 `python -m ilbench.remote_inference`。

```json
{"action": "train", "policy": "bc", "overrides": {"train.steps": 1234}}
```

```json
{
  "argv": ["/path/python", "-u", "-m", "ilbench.train", "policy=bc", "train.steps=1234"],
  "display": "ilbench train policy=bc train.steps=1234"
}
```

训练请求还会返回 `multiline`，以 Bash 续行符连接逐项转义的参数，供训练页预览和复制。

### POST /api/terminal

请求体与 `/api/command` 相同。采集和远程推理必须走 `/api/launch`，终端入口对这两种请求返回 400。服务端使用解析后的参数构造命令并在宿主机图形终端中打开；不接受客户端传入的原始命令。找不到可用终端时返回 400。

### WS /api/terminal/ws

保留的交互式终端接口，环境准备页不再使用。服务端在项目根目录启动登录 shell，通过 PTY 转发输入输出。客户端发送 JSON 文本帧：

```json
{"type": "input", "data": "ls -l\n"}
{"type": "resize", "rows": 30, "cols": 120}
```

服务端以文本帧返回终端输出。WebSocket 校验完整 Origin（host + port），只接受本机来源；设置 `STUDIO_TOKEN` 后需在连接 URL 上带 `?token=...`。断开时终止 shell 进程组。快捷命令由前端维护，通过该连接发送，不在服务端执行白名单。

### GET /api/config/workspace?policy=bc

返回配置组合视图，供配置中心定位源码。显式传入空值 `?policy=` 时使用 config.yaml 默认策略，无法组合时尝试首个有效策略。`policy_variants` 按路径返回已保存的策略差异，仅列出值不同或部分策略独有的标量，排除凭据。工作区、预览和影响查询共用按 YAML 文件状态失效的磁盘组合缓存，未保存的草稿单独组合。若其他策略无法组合，`policy_errors` 按策略名返回错误，影响范围仅统计组合成功的策略。直接加载损坏的策略会返回 400。

```json
{
  "policy": "bc",
  "policies": ["act", "bc"],
  "policy_errors": {},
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

### GET /api/dataset/available

返回 `paths` 数组和按路径索引的 `entries`。每项含字符串版本号 `revision` 和 `settings`。成功的质量检查会保存 repo_id、train_fraction、val_fraction 和 split_file，仅检查完整性时设置可能为空。读取 `var/dataset-history.json`，同一路径去重、最近检查在前。项目内使用相对路径，外部导入保留绝对路径。完整性检查和带划分的质量检查写入各自结果，任一已知失败、目录缺失或文件签名变化都会隐藏该项。普通扫描和预览不写入日志。

另返回 `inference`，包含最近保存的推理路径、按策略区分的权重和远程地址历史。

### POST /api/dataset/inference

保存本地 `{root, repo_id, split_file, policy, checkpoint}` 或远程 `{url}`，返回更新后的偏好。仅接受无凭据、查询和片段的 HTTP(S) 地址。偏好共用上述历史文件，不修改检查结果。

### POST /api/dataset/history/delete

提交 `{"path":"data/recordings/example","revision":"从 entries 原样取得","confirm":true}`。版本过期需刷新后重试。仅删除路径日志，不删除数据集目录。repo_id 下拉历史独立保存在浏览器。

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

### POST /api/dataset/edit/check 与 POST /api/dataset/edit

先提交 `{"source":"data/recordings/pick","operation":"repair"}` 或 `{"source":"data/recordings/pick","operation":"delete","episode":2,"output":"pick_filtered"}`。轨迹编号从 1 开始。省略输出时默认另存到 `data/recordings/`，名称追加 `_repaired` 或 `_without_2`。支持与合并接口相同的输出路径规则。

预检返回 `source, operation, episode, output, episodes, frames, fps, status, issues, revision`。修复时 `episode` 为 null。`ready` 表示可执行，数量为预计输出规模。`clean` 表示未发现可处理的尾段。`blocked` 表示无法执行，查看字符串数组 `issues`。预检不写数据。执行时在原请求中增加 `confirm: true` 和原样的 `revision`。成功返回同结构，目标已保存。版本冲突、作业占用或目标不可用时需重新预检。

### POST /api/dataset/merge/check 与 POST /api/dataset/merge

先向 `/api/dataset/merge/check` 提交本地目录和输出名称。两个接口都仅处理本地数据。

```json
{"first":"data/recordings/pick_a","second":"data/recordings/pick_b","output":"pick_all"}
```

预检不创建目标目录。成功返回解析后的路径、预计总量、每秒帧数和版本标识。

```json
{"first":"data/recordings/pick_a","second":"data/recordings/pick_b","output":"data/recordings/pick_all","episodes":50,"frames":21336,"fps":30,"revision":"..."}
```

执行时将原请求加上预检返回的 `revision` 和布尔值 `confirm: true`，提交到 `/api/dataset/merge`。完成后返回同结构结果。输出名称默认解析到 `data/recordings/`，指定路径须位于项目 `data/` 内。服务端重新核对输入、目标与版本，按第一份、第二份的顺序合并，在临时目录校验通过后才发布。失败时读取响应中的 `error`。遇到冲突应重新检查，不能覆盖已有数据集。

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
  "weights": {"path": "outputs/train", "exists": true, "count": 0, "latest": null},
  "jobs": {"path": "var/jobs", "count": 33},
  "configs": {"path": "configs", "files": 25}
}
```

## 任务

### POST /api/launch

本地 `action=inference` 使用顶层 `local_mode`。默认 `offline` 回放数据集，`preview` 只读采样，`execute` 还要求布尔值 `confirm=true`。设备模式需提供 `inference.checkpoint`，与采集、遥操作和远程推理互斥。普通 overrides 不允许设置 `inference.live`、执行确认标志或 `safety.max_action_age_s`。远程沿用 `action=remote` 和 `execute_remote`。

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

### GET /api/training-runs

返回按时间倒序排列的训练作业和模型目录。扫描 `logging.train_root`（默认 `outputs/train`）下直接包含 `checkpoints/` 的一级非隐藏目录，跳过符号链接，不加载模型。通过作业的 `training-output.json` 合并同一模型。未关联的作业保留原 ID，未关联的目录用 `folder:` 前缀生成选择器 ID。

```json
[
  {"id":"ab12","job_id":"ab12","folder":"bc_run","policy":"bc","status":"completed"},
  {"id":"folder:imported","job_id":null,"folder":"imported","policy":"","status":"folder"}
]
```

### GET /api/training-runs/metrics?folder=imported

只接受扫描结果中的模型目录名。读取该目录的 `metrics.jsonl`，返回 `{"metrics":[{"step":1000,"val_mse":0.12}]}`。无文件或无有效行时返回空数组。目录不存在或路径越界返回 404。关联作业有可绘制指标时，前端优先使用作业详情。

### GET /api/jobs

返回按创建时间倒序的任务列表。服务重启后，未被追踪的 `running` 任务显示为 `interrupted`。支持 `action`、`status`、`policy`、`limit`、`offset` 查询参数；不带 `limit`/`offset` 时返回数组，带分页参数时返回：

```json
{"items": [], "total": 0, "limit": 20, "offset": 0}
```

### GET /api/jobs/{id}

新任务在 `job.json` 和 API 的 `job` 对象中记录以下启动信息，旧任务可能没有这些字段。

- `git_commit` 是启动时的 Git HEAD，无法读取时为 `null`。未提交的改动不包含在提交号中。
- `config_hash` 是按最终命令参数解析并脱敏后的配置快照 SHA-256，包含任务专属的输出路径。
- `dataset_fingerprint` 是启动时数据集 `meta/` 的指纹。评估任务记录 trials 文件的 SHA-256。本地设备推理、远程推理或输入不可用时为 `null`。采集完成后的数据指纹见 `result.json` 的 `dataset.fingerprint`。

任务详情示例

```json
{
  "job": {"id": "..."},
  "log": "console.log 尾部内容",
  "log_size": 12345,
  "metrics": [{"step": 100, "val_mse": 0.12}],
  "artifacts": ["outputs/train/bc_example/checkpoints/050000/bc.pt"]
}
```

也可使用兼容路径 `GET /api/detail?id=...`。`log_size` 是本次快照末尾的字节偏移，未写完的 UTF-8 字符留给下次读取。前端用 `log_size` 作为 SSE 的初始 `offset`。

`metrics` 优先读取作业输出的 `metrics.jsonl`，运行中读取最近 60000 字节，结束后读取完整文件。跳过非对象、未写完和包含非有限数的行。仅训练作业没有可用指标时，详情接口从已有的控制台日志末段（最多 60000 字节）提取可识别的 LeRobot 指标，附加 `source: "log"`。例如 `{"loss":0.012,"source":"log"}` 按记录顺序展示，不反推经过缩写的步数。明确记录步数的验证损失保留 `step` 和 `eval_loss`。日志回退不写入文件，也不额外触发 SSE 事件。

### GET /api/jobs/{id}/result

读取任务输出目录下的 `result.json`。存在时返回 `{"available": true, "result": {...}}`，不存在时返回 `{"available": false}`。结果结构包含 `action`、`status`、`summary`、`metrics`、`artifacts`、`quality`、`dataset`、`config`、`versions`。

### POST /api/stop

```json
{"id": "20fe18cd3d09"}
```

向任务进程组发送 SIGTERM。也可使用 `POST /api/jobs/{id}/stop`。这不是硬件急停。

### GET /api/jobs/{id}/logs?offset=0

SSE 日志流。指标文件变化时，`event: metrics` 返回末尾 60,000 字节内可解析的指标数组。结束后通过详情接口读取完整指标。`offset` 是已经读取的字节数，避免重复发送。

```text
data: {"chunk": "..."}

event: end
data: {"status": "completed"}
```

### GET /api/record/settings 与 POST /api/record/settings

GET 返回 `{revision, values, history: {instructions, dataset_names}}`。POST 传 `{revision, changes}`，其中 changes 是采集表单相对共享配置的完整点路径差异，例如 `{"teleop.mode":"keyboard","task.instruction":"抓取方块"}`。返回更新后的同结构数据。历史各保留最近 50 条。版本冲突返回 409，非法参数返回 400。启动任务仍需提交 overrides 并单独确认。

### GET/POST /api/jobs/{id}/record 和 GET /api/jobs/{id}/frame

采集作业的 `GET /api/jobs/{id}/record` 在 active 时附带可选的 `progress`，包括数据集序号 episode、本次 index 与 total、stage、原生监听标志 native 和本阶段 token。序号从 1 开始。stage 为 recording、reset_pending、reset、retry_reset、retry 或 saving。向同一路径 POST next、retry、finish 时使用 progress.token，仅在可交互的录制与恢复阶段有效。控制指令 hold、return、cancel、disable 仍使用原控制协议，独立于逐条进度。

DM 采集状态包含 `phase`、阶段标识 `token`、`cameras` 和可选的 `error`。启动后进入 active，POST 传 `{"action":"hold","token":"当前阶段标识"}`。收到 holding 后使用新标识并显式提交 `action=return`、`confirm=true`。回零途中可提交 `{"action":"cancel","token":"returning 阶段标识"}`，等待 holding 和新 token 才表示已重新保持。确认前取消无需请求。disable 无需标识，优先于其他动作。写入成功不代表设备已经完成动作，继续读取状态。disabled 表示已执行驱动失能流程，需现场核实。

`frame?camera=名称` 返回录制进程最新 JPEG，不会打开相机。无匹配画面或帧已过期时返回 404。

### POST /api/jobs/{id}/step

仅限正在运行的 `teleop_mode=keyboard` 采集任务。请求体示例 `{"joint":0,"direction":-1}`，关节索引 0–6，方向为 ±1。命令经任务独立文件传递，超过 0.5 秒失效，成功仅表示已写入。混合模式通过下方夹爪接口步进。

### POST /api/jobs/{id}/gripper

向正在运行的采集任务发送夹爪命令。服务端把命令写入该任务的 `gripper.txt`，驱动在下一帧读取，不影响 `lerobot-record` 的录制按键。

```json
{"command": "close"}
```

`command` 可取 `open`、`close`、`toggle`。仅对 `action=record` 且 `status=running` 的任务有效；其他任务返回 400，任务不存在返回 404。等价 CLI 命令：

```bash
PYTHONPATH=src python -m ilbench.hardware.dm_arm.gripper close
```

### POST /api/jobs/delete

批量删除运行记录，删除的是整个 `var/jobs/<id>` 目录，不可恢复。

```json
{"ids": ["20261217-101500-record", "20261217-110000-train"]}
```

返回 `{"ok": true, "deleted": ["..."], "skipped": [{"id": "...", "reason": "running"}]}`。运行中的任务会被跳过（`reason=running`），不存在的 id 记为 `reason=missing`；空列表返回 400，id 只允许 `[A-Za-z0-9._-]` 且解析后必须位于 `var/jobs` 内。

### 独立策略服务

[GPU 端部署](USAGE.md#6-远程推理)使用独立端口，以下两个接口均要求 `Authorization: Bearer <ILBENCH_REMOTE_TOKEN>`。

- `GET /health` 返回 ok、policy、device、camera_keys。
- `POST /predict` 接收 `{"observations":{"state":[0,0,0,0,0,0,0],"images":{"observation.images.front":"<base64 JPEG>"}}}`，返回 `{"action":[0,0,0,0,0,0,0]}`。状态和动作均为七个有限数值。
- 连续任务由客户端携带 `X-Ilbench-Session` 与从 0 递增的 `X-Ilbench-Step`，第 0 帧重置策略。不传头部按独立单帧处理。服务只保留一个连续会话，过期或乱序帧返回 409。

### 本机连接管理

- `GET /api/inference/connection` 返回 `{running, ready, role, url, error}`，running 表示进程仍在运行。ready 为 true 表示主机端 SSH 进程已监听本地转发端口，或服务器端已加载模型并响应鉴权请求。false 表示尚未就绪或进程已退出，null 表示无法核实端口归属。该状态不代表主机端已验证服务令牌。
- `POST /api/inference/connection/start` 主机端接受 `{role:"host", target:"user@gpu:2222", local_port:9100}`。可省略 SSH 端口（沿用 SSH 配置），可省略本地端口（沿用 `remote.server.port`），端口范围 1–65535。目标也可用 SSH 别名。转发两端仅限回环地址，返回的 URL 使用本地端口。服务器端接受 `{role:"server", policy, checkpoint, device, token}`。令牌仅传入服务子进程环境，不保存或回显。服务器只监听回环地址。主机以非交互 SSH 连接，必须已信任目标指纹。
- `POST /api/inference/connection/stop` 接受 `{role}`。角色不一致、重复启动、远程作业期间断开隧道都会被拒绝。管理接口限本机，POST 使用 JSON。

### SSH 配对

以下操作均为 `POST /api/inference/pairing/<操作>`，限本机客户端、受信任的本地 Origin 和 JSON。无参数时发送 `{}`。状态包含 `active`、剩余秒数 `seconds`、服务器指纹 `server_fingerprint` 和待授权工作站指纹 `fingerprint`。

- `interfaces` 返回候选私网 IPv4 列表 `addresses` 和运行 Studio 的普通账号 `username`。无可用普通账号时用户名为空。字段 `tailscale_ip` 返回本机 `tailscale0` 的 IPv4，未检测到时为 null。
- `invite` 接收 `{address, ssh_port}`，登录端口默认 22。返回状态和一次性 `code`，限时 180 秒，只在选定 IP 的 TCP 8767 等待配对。请勿记录请求凭据或响应。
- `join` 接收 `{code}`，核验临时 TLS 证书、服务端口和已登记的目标公钥，返回 `{target, fingerprint, server_fingerprint}`。不启动隧道。
- `status` 返回状态，不返回配对码。`approve` 接收人工核对过的 `{fingerprint}`，仅授权当前有效请求。`cancel` 关闭待处理邀请，不撤销已有授权。两者均返回更新后的状态。

### POST /api/inference/remote/ping

探测远端策略服务，请求体字段都可省略，缺省回落到 `configs/remote/default.yaml`。

```json
{"url": "http://192.168.1.20:9000/predict", "token": "", "timeout_s": 10}
```

服务端对 `<url>/health` 发 GET（url 以 `/predict` 结尾时替换末段），返回 `{"ok": true, "status": 200, "latency_ms": 12, "message": "..."}`。

### POST /api/inference/remote/predict

传入 `observations` 时直接转发。页面单帧预测使用 `capture: true`，确认后暂停预览，只读采集关节位置与相机图像并发送至指定地址。不可同时传非空 `observations`。不会执行返回动作。

`capture: true` 时可传布尔值 `preview_low_bandwidth`，省略时沿用 `remote.preview_low_bandwidth`（默认关闭）。开启后以 JPEG 质量 75 编码原始帧，已编码帧不变。只读作业通过 `overrides` 设置 `remote.preview_low_bandwidth`，与 `execute_remote: true` 同时启用会返回 400。

```json
{"url": "http://192.168.1.20:9000/predict", "capture": true}
```

远端协议：`POST <url>` 收到 `{"observations": {...}}`，需返回 `{"action": [...]}`。响应为 `{"ok": true, "action": [0.1, ...], "latency_ms": 42, "message": "...", "raw": {...}}`；超时、连接失败、非 2xx、JSON 非法都返回 `ok: false` 加可读 `message`。

启用异步序列时，在作业 overrides 设置 `remote.async_enabled=true`、`remote.chunk_size`（整数 2–50，默认 16）和 `remote.control_hz`（整数 1–50，默认 30）。主机对策略服务的 `POST /predict` 请求在 `observations` 旁增加 `chunk_size`，沿用鉴权、会话和步号请求头，每次请求从最新观测独立预测。返回 `actions`（2 至请求数量行，每行七个有限数值）和 `step`（本次请求的整数步号，每组加一）。单步请求保持原格式。无原生序列能力返回 501，乱序返回 409。主机拒绝旧服务的单动作响应，不重复下发或自动降级。

远程推理任务通过 `POST /api/launch` 的 `action: "remote"` 启动，实际执行 `python -m ilbench.remote_inference`。默认只读采样，不使能、不回零。仅当请求顶层同时有 `execute_remote: true` 和 `confirm: true` 时允许真机执行。通用 overrides 禁止覆盖 `inference.execute`、`inference.confirm_execute` 和令牌。临时令牌通过顶层 `remote_token` 传入，仅注入该任务子进程，配置快照和命令不记录令牌。覆盖远端 URL 时请显式提供新令牌。已带凭据的本地配置文件在编辑器中隐藏，不能在线覆盖。

## 视频流

配置在 `configs/stream/default.yaml`。默认 `mode: local` 时由工作台直接打开 `camera.devices` 中的相机，输出 MJPEG，不依赖 rerun。

### GET /api/stream

`GET /api/stream` 的 `occupied` 表示采集或远程任务正在占用本机设备。录制期间使用作业帧接口，禁止另开本机预览。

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

## 相机

`src/ilbench/hardware/cameras.py` 负责只读枚举和一次性抓帧：枚举 `/dev/video*` 和 0..9 索引（已被 `/dev/video<N>` 覆盖的序号跳过），打开后只读宽高和帧率并立即释放，不长期占用设备。

### GET /api/cameras/scan

```json
{
  "cameras": [
    {
      "id": "video6",
      "label": "video6 640×480@30",
      "device": "/dev/video6",
      "width": 640,
      "height": 480,
      "fps": 30.0,
      "backend": 200,
      "configured": true
    }
  ],
  "configured": ["USB Camera"],
  "warning": ""
}
```

`configured` 为当前 `configs/camera/<group>.yaml` 中 `devices` 已绑定的相机名；每个相机项的 `configured` 表示该设备是否已绑定。索引设备额外返回 `index`。没有可用相机时 `cameras` 为空数组并给出 `warning`；`cv2` 缺失同样返回空数组和明确 `warning`，不是 500。

### POST /api/cameras/test

```json
{"device": "/dev/video6", "width": 640, "height": 480, "fps": 30}
```

打开设备、设置分辨率和帧率、预热读帧，返回 JPEG data URL：

```json
{
  "ok": true,
  "image": "data:image/jpeg;base64,...",
  "width": 640,
  "height": 480,
  "fps": 30.0,
  "message": ""
}
```

设备被占用、节点不存在或驱动不支持分辨率/帧率组合时返回 `ok: false` 和可读 `message`，HTTP 状态码仍为 200。

采集、设备推理或遥操作期间，绑定和解绑相机均返回 409。

### POST /api/cameras/bind

```json
{
  "name": "UI Camera",
  "device": "/dev/video2",
  "width": 640,
  "height": 480,
  "fps": 30,
  "group": "dm_arm",
  "backend": 200
}
```

`group` 缺省取 `configs/config.yaml` 的 `defaults.camera`，显式传入时只允许字母、数字、下划线和短横线。只修改 `configs/camera/<group>.yaml`：在 `devices` 下新增/更新该相机（`type: opencv`、`index_or_path`、`width`、`height`、`fps`、`backend`），并在 `keys` 中补充 `observation.images.<name>`。写入过程用 ruamel 保留注释和缩进，先备份到 `var/config-backups/`，再原子替换，校验失败回滚。

```json
{
  "ok": true,
  "file": "configs/camera/dm_arm.yaml",
  "name": "UI Camera",
  "keys": ["observation.images.USB Camera", "observation.images.UI Camera"],
  "restart_required": true
}
```

`fps` 必须等于 `record.fps`；组名/相机名非法、camera 组不存在、目标为符号链接或校验失败返回 400。保存后需要重启采集任务或重新打开预览才能生效。

### POST /api/cameras/unbind

```json
{"name": "USB Camera", "group": "dm_arm"}
```

`group` 缺省同 bind，取 `configs/config.yaml` 的 `defaults.camera`。从 `configs/camera/<group>.yaml` 的 `devices` 删除该相机，并从 `keys` 删除 `observation.images.<name>`，写入方式与 bind 一致（保留注释、备份到 `var/config-backups/`、原子替换、整配置校验失败回滚）。

```json
{
  "ok": true,
  "file": "configs/camera/dm_arm.yaml",
  "name": "USB Camera",
  "keys": ["observation.images.UI Camera"],
  "restart_required": true
}
```

名称未在该组绑定时返回 400（`camera 配置里没有该相机`），文件保持不变。同样需要重启采集任务或重新打开预览才能生效。

## 模型检测

`src/ilbench/models.py` 的 `inspect()` 给出 `ok` / `incomplete` / `missing` 三态；扫描只读项目根 `models/` 下的本地目录，不联网、不下载。

### POST /api/models/open-folder

仅接受 JSON 空对象 `{}`，在运行 Studio 的电脑上打开项目固定的 `models/` 目录，成功返回 `{"ok": true}`。不接受路径或查询参数。目录缺失、为符号链接或桌面文件管理器启动失败时返回 400，不创建目录、不修改模型。

### POST /api/models/dependency

提交 `{"base":"models/smolvla_base","dependency":"models/SmolVLM2-500M-Video-Instruct"}`，校验两个本地目录，同步更新视觉模型与分词器引用。返回规范化的绝对路径 `path` 和备份目录 `backup`，无需改动时后者为 null。详见 [模型设置](MODELS.md#32-让-smolvla-从本地加载依赖)。

### POST /api/models/recommend

请求示例 `{"policy":"smolvla","pretrained":"models/smolvla_base","root":"data/recordings/demo","train_fraction":0.8}`。可选的 train_fraction 仅用于估算。返回 `values`（train.* 点路径）、`summary`、`reasons` 和 `warnings`。根据当前设备可用容量、权重大小、底模学习率、策略、图像和帧数估算。不会启动训练。缺少硬件或元数据时给出降级提示。

可选布尔参数 `sharding=true` 只评估双卡分片，`allow_sharding=false` 阻止不兼容的高级覆盖使用分片。默认自动选择。新增返回值 `gpus`（逻辑卡号 index、name、free_mib、total_mib）、`selected_gpus`（建议逻辑卡号）和 `mode`（cpu、single、parallel、sharded、unavailable）。`values` 包含 train.gpu_count 和全局 train.batch_size，SmolVLA 另含 train.model_sharding。不可用时返回空对象供界面禁止应用。

### GET /api/models/checkpoints?policy=bc

返回 `{policy, candidates}`，优先扫描 `logging.train_root` 下的 `<模型运行名>/checkpoints/<步数>/`，再扫描兼容目录，各组按修改时间从新到旧排列。候选项含 name、path、status、detail 和 size_bytes。BC 使用 .pt，原生策略使用 pretrained_model/train_config.json。未通过快检的候选保留原因，不能直接选择。

推理页传入 `inference=true`，原生策略返回 `pretrained_model` 目录，无需续训状态。推理和续训均识别 `checkpoints/last` 实体目录或直接指向同级有效数字步数的链接。链接通过对应模式快检后同时返回别名与原路径。候选中的 `latest` 是界面显示标签。如果 last 缺失或无效，以同一次运行中通过快检的最大数字步数作为备选，仍返回实际数字路径。`unavailable_last` 列出存在 last 但没有可用候选的路径。

### GET /api/models/scan?policy=smolvla

返回的 `models_dir` 是 Studio 所在电脑上项目模型目录的绝对路径。检查结果包括权重大小 `size_bytes`。若本地权重结构正确但缺少外部视觉模型缓存，会另附 `warning`。

```json
{
  "policy": "smolvla",
  "expected": "models/smolvla_base",
  "suggested": "models/smolvla_base",
  "configured": {
    "name": "policy.pretrained",
    "path": "/abs/path/models/smolvla_base",
    "status": "ok",
    "detail": "本地模型目录包含 config.json 与权重"
  },
  "candidates": [
    {"name": "smolvla_base", "path": "models/smolvla_base", "status": "ok", "detail": "本地模型目录包含 config.json 与权重"}
  ],
  "needs_pretrained": true
}
```

- `candidates`：`models/` 下的一级子目录（跳过 `.` 开头的目录和 `lerobot` 缓存目录），只保留 `ok` / `incomplete`，按名称排序；目录不存在时为空数组。
- `configured`：当前策略 `policy.pretrained` 的检查结果，未配置（`null`/空串）时为 `null`。
- `expected`：约定默认目录，`smolvla -> models/smolvla_base`、`pi05 -> models/pi05_base`、`groot_n15 -> models/GR00T-N1.5-3B`，`bc`/`act` 为 `null`。
- `suggested`：优先当前已配置且 `ok` 的值，其次 `expected` 目录（检查为 `ok`），再次唯一一个名称含策略名且 `ok` 的候选，否则 `null`。
- `needs_pretrained`：`smolvla` / `pi05` / `groot_n15` 为 `true`（微调需要底模），`bc` / `act` 为 `false`。

未知策略返回 400。

### POST /api/models/apply

```json
{"policy": "smolvla", "path": "models/smolvla_base", "save": true}
```

`path` 缺省或空串时用 `/api/models/scan` 的 `suggested`；都没有返回 400 并提示把模型放到 `models/` 下。`save=false` 只检查不写盘；`save=true` 用配置中心的 `patch()` 生成保留注释的新文本，再由 `save()` 落盘（备份到 `var/config-backups/` 并做整体校验）。底模路径必须位于项目 models/ 下。快检未通过时不会保存。

```json
{
  "ok": true,
  "policy": "smolvla",
  "path": "models/smolvla_base",
  "status": "ok",
  "detail": "本地模型目录包含 config.json 与权重",
  "saved": true,
  "file": "configs/policy/smolvla.yaml",
  "backup": "/abs/path/var/config-backups/20261216-101500"
}
```

检查结果为 `missing` / `incomplete` 时仍返回 200，`ok` 为 `false`，不改判为异常；只有参数非法或写盘失败才返回 400。`save=false` 时 `saved` 为 `false`，`file` 与 `backup` 为 `null`。

## 硬件预检

### POST /api/hardware/preflight

以磁盘配置为基线，把请求体 `config` 合并后校验，不写盘、不下发动作。`config` 既可以用点路径覆盖键（与 `/api/validate`、CLI 一致，前端表单用的就是这种），也可以传嵌套映射：

```json
{"config": {"robot.args": {"port": "/dev/com-7-tty"}, "camera.devices": {"USB Camera": {"index_or_path": "/dev/video6"}}}}
```

```json
{
  "ok": false,
  "checks": [
    {"name": "serial", "ok": true, "message": "串口可用：robot=/dev/com-7-tty, teleoperator=/dev/com-8-tty"},
    {"name": "cameras", "ok": false, "message": "以下相机节点不存在：USB Camera=/dev/video6", "missing": ["USB Camera=/dev/video6"]},
    {"name": "joints", "ok": false, "message": "无反馈关节：joint_3。请检查 24V 电源、CAN 线、串口和电机 ID", "missing": ["joint_3"]}
  ]
}
```

- `serial`：复用 `preflight_ports`，检查 DM 串口节点是否存在、主从串口是否互斥；非 DM 硬件跳过。
- `cameras`：复用 `camera_devices`，检查 `camera.keys` 与 `devices` 对应关系、fps 是否等于 `record.fps`，以及设备节点是否存在；索引相机无法只读确认。
- `joints`：`check_joint_feedback` 只连接 CAN、刷新状态并读 `CTRL_MODE`，不使能、不切模式、不下发运动；非 DM 硬件返回通过。

单项检查异常（串口打不开、lerobot 缺失等）只把该项标为 `ok: false`；配置本身非法返回 400。

采集任务同样在启动 `lerobot-record` 前做这套关节反馈检查，缺失时直接报错并提示检查 24V 电源、CAN 线、串口和电机 ID；LeRobot 运行期的 “DM follower motor(s) did not respond” 错误不会被吞掉。

## 文档

环境准备页内嵌的文档阅读/编辑器只操作项目根 `docs/` 下一层的 Markdown 文件，不递归子目录，也不写其他路径。`name` 只允许 `[A-Za-z0-9._-]+\.md`，且解析后的绝对路径必须直接位于 `docs/` 内（`../`、绝对路径、指向 `docs/` 外的符号链接都返回 400）。

### GET /api/docs

按文件名排序列出 `docs/*.md`；`size` 为字节数，`modified` 为 epoch 秒。`docs/` 不存在时返回空列表。

```json
{"files": [{"name": "API.md", "size": 1234, "modified": 1797425000}]}
```

### GET /api/docs/{name}

```json
{"name": "API.md", "content": "# ILBench API\n", "modified": 1797425000}
```

文档名非法返回 400，文件不存在返回 404。

### POST /api/docs/{name}

```json
{"content": "# ILBench API\n"}
```

保存前把原文件备份到 `var/docs-backups/<文件名>.<时间戳>`（目录不存在则创建），再用临时文件 + `os.replace` 原子替换，返回新的 `modified`：
```json
{
  "ok": true,
  "name": "API.md",
  "modified": 1797425000,
  "backup": "var/docs-backups/API.md.20261217-101500"
}
```

`content` 不是字符串返回 422，超过 512KB 返回 400，目标文档不存在返回 404（不新建文件）。写入失败时保留原文件不动。


## 遥操作

环境准备页的遥操作会话：`leader`（Dynamixel 主臂跟随）、`hybrid`（六轴跟随加键盘夹爪）和 `keyboard`（键盘步进）三种模式，配置在 `configs/teleop/default.yaml`（`mode`、`step`、`max_delta`）。

> `mode`、`execute` 都可省略：`mode` 取 `teleop.mode`，`execute` 取 `teleop.execute`（默认 `false`，即演练）。键盘单步增量由 `teleop.step` 决定，通过 `start` 与 `status` 返回的 `step` 字段下发给前端，前端不再硬编码。

整个服务进程共用一个会话（`server/services/teleop_service.py`），同一时间只能有一个。

任何 `start` 都必须带 `confirm: true`；`execute` 只是决定是否真的打开串口驱动电机。`execute: false` 是默认的演练模式，只维护会话状态并记录动作，不打开串口、不下发电机指令。

### GET/POST /api/arm/homing/settings

读取保持和回零的可调参数及版本。保存传入 `{revision, changes}`，键名沿用 `teleop.*`，仅允许保持和回零白名单。与遥操作设置共用版本、空闲检查及配置校验，版本变化返回 409。参数写入 `configs/homing/default.yaml`，下次启动生效。

### GET /api/teleop/settings

返回 `{revision, values}`。数值参数使用完整路径，包括 `teleoperator.freq`、`safety.follow_max_lead_rad` 和遥操作面板中的 13 项 `teleop` 参数。六轴启动越界容差仅在配置中心编辑。读取不打开设备。

### POST /api/teleop/settings

提交 `{"revision":"读取时返回的完整摘要","changes":{"teleop.return_speed_rad_s":0.3}}`，只发送修改项。仅空闲时可写，校验后通过配置中心备份并更新 YAML，返回新摘要与参数。会话占用或文件冲突返回 409，请重新读取。保存不启动设备，下次启动时生效。

### POST /api/teleop/check?mode=leader

仅在用户主动点击时探测。返回 `{ok, checks: [{ok, message}]}`。主臂模式依次查询从臂参数、主臂位置，`mode=keyboard` 仅查询从臂。不使能、不回零、不写寄存器。与遥操作、采集和远程推理冲突时返回 409。

主臂和自定义模式在通信检查通过后，追加六轴映射检查。返回最大角差、对应关节及所有越界或角差过大的关节。映射使用主臂方向与软件偏移，排除夹爪。主从角差检查使用 `teleop.startup_max_error_rad`。从臂偏出边界不超过 `teleop.startup_tolerance_rad`（六轴上下界共用，默认 0.03 rad）和该轴单步上限时返回提示，允许启动，首个目标仍限制在行程内。真机启动独立重查，夹爪回零后、首次跟随前再复核。任一检查失败均拒绝跟随。

### POST /api/teleop/start

```json
{"mode": "keyboard", "execute": false, "confirm": true}
```

`mode` 省略时取配置里的 `teleop.mode`；只接受 `leader` / `hybrid` / `keyboard`，其他值返回 422。
```json
{
  "ok": true,
  "active": true,
  "mode": "keyboard",
  "phase": "keyboard",
  "started_at": 1797498116.3550465,
  "execute": false,
  "step": 0.02,
  "message": "keyboard 遥操作演练中，未打开串口、未驱动电机"
}
```

`started_at` 是 Unix 时间戳（秒）。`confirm` 不是 `true` 时返回 400，错误信息会说明该操作会驱动真实机械臂。`execute: true` 时先做 `preflight_ports` 串口预检，再按模式打开设备：`keyboard` 仅连接从臂，`leader` 和 `hybrid` 先核对主臂，再连接从臂。夹爪回零后再次核对双臂角差，按 `teleoperator.freq` 的目标频率（默认 50 Hz）跟随主臂六轴校准后的绝对角度。即使主臂静止，从臂也会主动对齐。相邻指令受 `safety.max_delta` 限制，六轴同向运动时目标与反馈的允许距离逐步增至 `safety.follow_max_lead_rad`，不扩大行程。运行中主臂通信失败最多额外重试 `teleop.leader_read_retries` 次，共用 `teleop.leader_timeout_s` 时限。主臂读取超时或次数耗尽时解除映射，从臂反馈正常则进入位置保持，原因见 `GET /api/teleop/status` 的 `last_error`。串口预检或设备连接失败返回 400/500，会话会先 `stop` 再抛错，尽力失能已连接的电机。

### POST /api/teleop/hold

仅用于正在真机跟随的 `leader` 和 `hybrid` 会话，无需请求体。控制线程解除主臂映射，以从臂新鲜反馈锁定六轴和夹爪目标。成功后返回 `status` 对象，`phase` 为 `holding`。主臂通信重试耗尽或超时也会进入同样的保持流程。此时电机仍有力，主臂恢复不会自动恢复映射。

### POST /api/teleop/cancel-return

传入 `{started_at, generation}`，取自当前状态的 `started_at` 和 `return_generation`。只接受正在回零的同一会话及轮次。控制线程从实时反馈捕获保持位置后返回 holding，轮次递增。未确认保持时请核对状态，必要时立即失能。

### POST /api/teleop/return-zero

同时传入 `generation=status.return_generation`，首轮为 0，可省略。取消后须按新轮次重新确认。

仅接受真机保持状态。操作者确认回程安全后，传入布尔值 `confirm: true` 和本次 `status.started_at` 的原始数值，不得取整或复用上次会话的值。确认缺失、会话过期或重复操作均不能启动回零。

请求成功返回 `phase: "returning"` 的状态对象。请继续查询状态。六轴按限速返回机械零位，期间保持夹爪开度。默认要求六轴各自位置误差不超过 0.02 rad、实测角速度绝对值不超过 0.05 rad/s，连续满足 3 帧后退出并尝试失能。回零不会重新连接或重标定电机。停止命令可中断保持和回零；反馈异常、停滞或超时会停止并尝试失能。

### POST /api/teleop/stop

停止跟随线程、尽力失能电机并断开主从臂串口，幂等。设备仍在退出或从臂失能核验失败时返回 409。请读取状态中的 `disable_error` 并现场确认安全，`active=false` 仅代表软件会话结束。

```json
{"ok": true, "active": false}
```

### GET /api/teleop/status

```json
{"active": false, "phase": "idle", "return_generation": 0, "disable_error": null, "mode": null, "started_at": null, "execute": false, "step": 0.02, "last_action": [0.05, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0], "last_error": null}
```

`follow_metrics` 为最近一个完整跟随窗口的统计，约每秒更新，初始为 null。停止后保留上次结果，下次启动清空。`hz` 和 `frames` 是控制频率和帧数，`read_ms`、`send_ms` 分别是平均双臂读取、计算及发送耗时，`retries` 是本窗口主臂重试次数。按 J1–J6 排列的数组包括单步限幅次数 `step_clips`、行程限幅次数 `travel_clips`、行程内目标与实测位置的最大绝对误差 `peak_error_rad` 及实测角速度绝对峰值 `peak_speed_rad_s`。同一窗口的 `position_mean_speed_rad_s` 用相邻位置差绝对值之和除以采样时长，`feedback_mean_speed_rad_s` 为反馈角速度绝对值的时间加权均值。无有效时间间隔时两者为 null。

`phase` 可取 `idle`、`following`、`keyboard`、`holding`、`returning`。保持和回零期间 `active` 仍为真，拒绝键盘步进和其他硬件任务。

`step` 是键盘单步增量（来自 `teleop.step`），`last_action` 是最近一次成功下发的 7 维动作（`joint_1..6` + `gripper`），`last_error` 是最近一次跟随或断开的错误。服务进程退出时会自动 `stop` 当前会话。

### POST /api/teleop/step

键盘模式可步进七轴，自定义跟随只允许夹爪索引 6。未启动、保持或回零时返回 400。

```json
{"joints": {"0": 0.02, "6": -0.1}}
```

键是 `0..6` 的关节下标（字符串数字），值是该关节的增量。服务端以从臂当前位置（dry-run 用初始零位）为基准，按 `teleop.max_delta`、`safety.max_delta` 和 `safety.lower/upper` 裁剪后下发，返回裁剪后的动作：

```json
{"ok": true, "action": [0.05, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0], "message": "已下发 7 维动作"}
```

非法关节下标（如 `"7"`、`"joint_1"`）返回 400。

### 自定义遥操作

`/api/teleop/check?mode=hybrid` 和启动请求中的 `mode: "hybrid"` 强制跳过主臂 7 号电机，不修改持久配置。`POST /api/teleop/step` 仅接受夹爪增量，例如 `{"joints":{"6":0.02}}`。正值闭合，负值张开。返回目标值，真机由跟随线程按安全限位统一下发。

## 健康检查

`GET /api/health` 返回 `{"ok": true}`。

### GET /api/version

返回后端版本 `{"version": "1.8.7"}`，取自 `src/ilbench/__init__.py` 的 `__version__`。前端只用它做一致性提示：前端构建版本来自 `web/package.json`，两者不同时顶栏版本号标红，说明服务端托管的 `web/dist` 落后于当前代码。`pyproject.toml`、`__init__.py`、`web/package.json` 与 `web/package-lock.json` 的项目版本必须一致（`tests/server/test_version.py` 校验）。

### POST /api/gpu/preview 和 /api/gpu/terminate

仅限回环连接。向 preview 提交 `{}`，返回 `threshold`（MiB）、`processes`（pid、name、mib）与一次性 `ticket`。核对列表并明确确认后向 terminate 提交 `{"ticket":"上次预览返回的值","confirm":true}`。预览 60 秒后过期，新预览令旧凭据失效。后端重新核对进程身份和显存，返回已发送 SIGTERM 的 `sent` 和跳过的 `skipped` 两组 PID，不接受指定 PID。

### GET /api/runtime

返回服务端解释器、Python 版本、项目根、离线状态、关键包、GPU、串口和相机配置。首次调用执行基础环境检查，不打开设备。返回 `checked_at`、`checks`、`binding`，之后读取 `var/runtime.json`。解释器环境目录变化会刷新诊断并保留原绑定。空请求体 POST `/api/runtime/scan` 强制刷新，POST `/api/runtime/bind` 重新绑定当前 conda/venv 并刷新。`torch`/`lerobot` 缺失时对应字段为 `null`。

### 本地删除接口

- `POST /api/dataset/delete` 传扫描结果中的 `path`、以 `delete_revision` 为值的 `revision` 和 `confirm: true`。仅删除项目 data 内已扫描的数据集目录及其内容。作业运行中、目录版本已变化或目标不在扫描结果时返回 409。
- `POST /api/record/history/delete` 传 `revision`、`field`（task.instruction 或 record.dataset_name）、`value` 和 `confirm: true`。返回新的采集设置和历史。删除当前保存的名称时同时关闭续录，不删除数据集目录，不修改共享 YAML。

### 布局与数据集完整性

- `GET /api/layout` 读取 `web/src/layout.defaults.json`，`POST /api/layout` 提交 `{page,width,collapsed,layout:{split,tuningWidth,folded,panels:{卡片标识:{width,height}}},changes:{其他页面:布局}}`。单位为像素，分栏和卡片尺寸可省略。训练页的 tuningWidth 保存中间调参栏宽度，folded 表示调参栏是否收至顶部。仅接受已知页面和受限尺寸，合并调整过的页面，记录启动页 start 并原子替换固定文件。源码缺失、链接或不可写时返回 409。
- `POST /api/dataset/integrity` 接受空对象，返回 `{items:[{root,status,reasons,cleanable,operation}],revision}`。状态为 complete、incomplete 或 unknown。只读检查本地 LeRobot v3 数据，不下载。
- `POST /api/dataset/cleanup` 需要 `{revision,confirm:true}`。服务端重新核对候选集、目录身份与运行状态，变化或占用返回 409。成功返回 `{deleted:[相对路径],quarantined:{原路径:隔离路径}}`。不接受客户端指定删除路径。
