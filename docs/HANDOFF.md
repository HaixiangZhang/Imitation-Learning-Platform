# 项目交接说明（HANDOFF）

> 面向第一次接手本仓库的 AI agent / 开发者。先读本文，再按第 13 节的清单读代码。
> v1.5.1 已补充遥操作只读检查、远程执行门禁和任务追溯，详见 [API.md](API.md) 与 [STUDIO.md](STUDIO.md)。原交接基线为 **v1.5.0**（2026-12-17）的 `release/v1.5.0` 分支；v1.4/v1.5 的功能分支已全部合并，文中不再标注来源分支。

## 当前状态 · 2026-12-18 · v1.8.2

主从臂已恢复同时读取，现场已确认快速跟随滞后解决。J3 完成单姿态静态校准，仍需在行程内复核第二个姿态。详见[本轮修复与待验项](TODO.md#teleop-182)。此前的真机授权已结束，后续运动需另行确认。

## 历史排查 · 2026-12-17 主从臂双 USB 通信

**目标是恢复自定义遥操作（主臂 1–6 轴跟随，O/C 控制从臂夹爪）。双 USB 同接时主臂失联，根因待定位。** 最后一次检测时从臂 USB 已拔掉，主臂未动。用户尚未确认已换另一组 USB 接口。

### 接手边界

- 先读 `AGENTS.md`、`docs/DEVELOPMENT.md`、`configs/config.yaml` 和设备组。当前本地分支 `fix/studio-header-status`，HEAD 为 `1c463cc`（v1.6.2）。两个设备 YAML 和 `docs/API.md` 的串口对调尚未提交，保留工作区改动。用户明确要求暂不推送 GitHub。
- 只做只读诊断。此前一次键盘真机使能授权已用完，当时从臂 7 个电机均确认使能后失能。再次使能、回零、运动须另获明确授权。不要用真机 start 或 DMLeader.connect 做探测，初始化会写寄存器。主臂 7 号夹爪电机烧坏且已断开，保持 `has_gripper: false`。
- 主臂 `configs/teleoperator/dm_leader.yaml` 用 `/dev/com-8-tty`，从臂 `configs/robot/dm_follower.yaml` 用 `/dev/com-7-tty`，均为 115200。同一块板引出两路 USB。别名跟随物理插口，换插口后需重新核对，不能只凭 ttyUSB 编号判断设备。

### 已复现的现象

| 依次进行的实验 | 主臂六轴同步读取 | 其他证据 |
|---|---|---|
| 仅接主臂 | 200/200 | 六轴均为 XL330-M077，型号编号 1190，Protocol 2.0 |
| 保持主臂，接入从臂 | 0/200 | 从臂 7 个控制模式均可读，键盘预检通过，自定义预检 3 次均失败 |
| 只拔从臂 USB | 200/200 | 主臂电压 4.8–4.9 V，六个硬件错误寄存器均为 0 |

双线时即使不打开从臂串口，直接对主臂 ID 1 发 Ping 也只收到 `00`、`00 c0 ff` 等短包，SDK 报 `-3002 Incorrect status packet`。故障可在应用层之外复现。尚不能区分转接板、供电、接地、USB 路径或线缆问题。更早一次曾有 0x80 告警和寄存器 70 值 0x01，后续单线未复现，双线失联时无法读取电压。不要据此断定欠压或电机损坏。

### 故障复现时的只读实验

1. 确认 Wizard 已断开、没有其他程序占用串口。保持主臂和供电不变，由现场人员将从臂接到另一组 USB 接口。用 `lsusb -t` 确认拓扑是否改变。先只读主臂，再打开从臂做预检，分别记录结果。若别名改变，通过 CLI 覆盖实际路径，先确认设备归属。
2. 在仓库根目录的 lerobot 环境运行下列命令。最后一条仅在双臂路径均核对后执行。循环沿用同一个连接，避免把重复开关串口计入误码。

```bash
export PYTHONPATH=src
ls -l /dev/com-*-tty /dev/serial/by-path/*
fuser -v /dev/ttyUSB*
python -m ilbench.hardware.dm_arm.check --side leader
python - <<'PY'
from collections import Counter
from ilbench.config import load
from ilbench.hardware.dm_arm.params import preflight_ports
from ilbench.hardware.dm_arm.teleoperator import DynamixelMotorsBus, leader_motors
c = load([])
preflight_ports(c, sides=("teleoperator",))
a = c.teleoperator.args
bus = DynamixelMotorsBus(port=a.port, motors=leader_motors(False))
counts = Counter()
try:
    bus.connect(handshake=False)
    bus.set_baudrate(a.baudrate)
    for _ in range(200):
        try:
            values = bus.sync_read("Present_Position", normalize=False)
            counts["ok" if all(values.get(k) is not None for k in bus.motors) else "missing"] += 1
        except ConnectionError as exc:
            counts[str(exc)] += 1
    print(counts)
finally:
    if bus.is_connected:
        bus.disconnect(disable_torque=False)
PY
python -c 'from ilbench.server.services.teleop_service import diagnose; print(diagnose("hybrid"))'
```

3. 验收目标为双线同接时六轴稳定 200/200、无硬件告警、从臂七电机均反馈、自定义预检连续通过。同步读取成功不能证明无告警，另查每个 ID 的 Ping 状态和寄存器 70、144。若仍失败，保留单线对照和原始回包，先定位电气或链路问题，勿用无限重试或忽略告警绕过。
4. 独立待核对项为 `src/ilbench/hardware/dm_arm/teleoperator.py` 中前四轴声明 M288，现场六轴均为 M077。两者位置寄存器相同，尚无证据说明该差异导致双线故障。最近一次配置调整后 pytest 327 通过，前端构建通过，前端单测 3 通过。自定义真机联动仍未验收。

## 1. 这是什么

一句话：**本地机器人模仿学习工作台** —— 用 `configs/` 统一驱动「DM 从臂 + Dynamixel 主臂」采集 LeRobot 格式数据，做质量检查、数据划分、训练、推理、评估，并通过 FastAPI + Vue 3 在 `http://127.0.0.1:8765` 提供网页界面。

- 当前版本：**v1.6.2**。版本号三处必须一致：`pyproject.toml` 的 `version`、`src/ilbench/__init__.py` 的 `__version__`、`web/package.json` 的 `version`；`tests/server/test_version.py::test_versions_stay_in_sync` 会校验。
- 适用硬件（默认组）：DM 单从臂（USB-CAN，`configs/robot/dm_follower.yaml`）+ Dynamixel 主臂（`configs/teleoperator/dm_leader.yaml`）+ OpenCV UVC 相机（`configs/camera/dm_arm.yaml`）。通用设备把默认组切成 `robot=default teleoperator=default camera=dual`。
- 适用软件：Python ≥ 3.10（团队用 conda 环境 `lerobot`，实际 3.12）、`lerobot` / `torch`（采集、训练必需）、FastAPI + uvicorn、Vue 3 + TypeScript + Vite + Pinia。
- 默认离线：`configs/hub/default.yaml` 的 `offline: true`，`src/ilbench/hub.py` 在 import `huggingface_hub` / `lerobot` 之前设置离线环境变量，不下载、不上传，采集固定 `--dataset.push_to_hub=false`。

| 已有能力 | 入口 |
|---|---|
| 相机扫描 / 单帧测试 / 绑定 / 解绑 | `/record`、`/inference` 页的「测试相机」弹窗 |
| 采集（预检、续录、夹爪命令、采集后自动检查） | `/record` |
| 数据集检查（质量 + 划分 + manifest） | `/inspect` |
| 训练（BC / ACT / SmolVLA / π0.5 / GR00T N1.5 插件） | `/train` |
| 本地推理、远程推理（HTTP）、真机推理门禁 | `/inference` |
| 实验评估（外部试验结果 JSON） | `/evaluate` |
| 运行记录（日志 SSE、指标、产物、停止、夹爪、批量删除） | `/jobs` |
| 配置中心（参数树 ↔ YAML 源码、保留注释、备份、冲突恢复、影响范围） | `/config` |
| 环境诊断、文档阅读/编辑、主臂/键盘遥操作、快捷命令复制 | `/setup` |

## 2. 5 分钟上手

```bash
cd <repo>
conda activate lerobot
# 国内网络直连 PyPI 慢，用清华源
pip install -e '.[robot,test,server]' -i https://pypi.tuna.tsinghua.edu.cn/simple
ilbench-studio                      # 后端 + 托管 web/dist，默认 http://127.0.0.1:8765
```

```bash
# 前端：开发模式（Vite 5173，/api 代理到 8765，含 WebSocket）
cd web && npm install && npm run dev

# 前端：生产产物（服务端只托管 web/dist，必须手动构建）
cd web && npm ci && npm run build
```

```bash
# 单元测试（PYTHONPATH=src 必须带，pyproject.toml 里没有 pytest 配置段）
PYTHONPATH=src pytest -q
```

- **`web/dist` 是静态产物，服务启动时不会自动重建。** 拉代码后不跑 `npm run build`，界面仍是上一次构建的版本。界面侧栏版本号来自 `web/package.json`（Vite 构建期注入），后端 `GET /api/version` 返回 `src/ilbench/__init__.py` 的版本，两者不一致时版本号标红。
- 根路径解析：`ILBENCH_HOME` > 向上查找 `pyproject.toml` + `configs/config.yaml`（`src/ilbench/paths.py`）。不依赖当前工作目录。
- 常用环境变量（都属于部署参数，不是业务参数）：

| 变量 | 作用 | 默认 |
|---|---|---|
| `ILBENCH_HOME` | 项目根目录，必须含 `configs/config.yaml` | 自动查找 |
| `ILBENCH_VAR_DIR` | 运行时产物根目录 | `<repo>/var` |
| `STUDIO_PORT` | 服务端口（同时影响终端 WS 允许端口） | `8765` |
| `STUDIO_STATIC_DIR` | 覆盖静态目录 | `<repo>/web/dist` |
| `STUDIO_CORS_ORIGINS` | CORS / 终端 WS 允许来源 | `http://localhost:5173,http://127.0.0.1:5173` |
| `STUDIO_ALLOWED_HOSTS` | 追加 TrustedHost | 仅 `127.0.0.1`、`localhost` |
| `STUDIO_TOKEN` | 设置后终端 WS 需 `?token=...` | 空 |

## 3. 目录地图

```text
RobotWorkStation/
├── AGENTS.md                    # 项目负责人职责与总览流程
├── README.md
├── pyproject.toml               # 包元数据与版本号（三处一致之一）
├── configs/                     # 全部可变参数
│   ├── config.yaml              #   只有 defaults 组选择与 seed
│   ├── robot/                   #   dm_follower.yaml（type/plugin/args）
│   ├── teleoperator/            #   dm_leader.yaml（串口、freq、夹爪、方向）
│   ├── camera/                  #   dm_arm.yaml（keys + devices）
│   ├── teleop/                  #   default.yaml（Web 遥操作 mode/step/max_delta）
│   ├── safety/                  #   dm_arm.yaml（lower/upper/max_delta 7 维）
│   ├── task/ record/ dataset/ evaluation/ logging/ hub/ stream/ remote/
│   └── policy/ processor/ train/ inference/ backend/   # 由 policy defaults 联动
├── docs/                        # DESIGN / USAGE / STUDIO / API / MODELS / TODO / HANDOFF
├── src/ilbench/
│   ├── __init__.py              #   __version__
│   ├── paths.py                 #   PROJECT_ROOT / CONFIG_DIR / VAR_DIR / JOBS_DIR
│   ├── hub.py                   #   离线环境变量、local_path
│   ├── result.py                #   统一 result.json 契约
│   ├── models.py                #   models/ 目录检查（ok/incomplete/missing）
│   ├── config/
│   │   ├── loader.py            #   分组组合、点路径覆盖、validate
│   │   ├── validation.py        #   跨字段校验（纯结构）
│   │   ├── source.py            #   保留注释的 YAML 解析与 patch
│   │   ├── camera_binding.py    #   相机绑定/解绑写回
│   │   └── snapshot.py          #   最终配置落盘
│   ├── data/
│   │   ├── dataset.py           #   LeRobotDataset 读取与划分
│   │   ├── inspect.py           #   检查入口（quality/manifest/split/result）
│   │   ├── quality.py           #   质量规则与 meta 指纹
│   │   └── record.py            #   采集流程（校验→预检→反馈→lerobot-record→post）
│   ├── policies/
│   │   ├── base.py registry.py  #   插件协议（train/runtime）与加载
│   │   ├── native.py            #   原生后端命令构造
│   │   ├── bc/                  #   model/trainer/runtime/plugin
│   │   ├── act.py smolvla.py pi05.py groot_n15.py
│   │   └── remote_client.py     #   远端策略服务客户端
│   ├── hardware/
│   │   ├── cameras.py           #   只读枚举、单帧抓取
│   │   └── dm_arm/              #   can/robot/teleoperator/calibration/reset/gripper/
│   │                            #   teleop/check/feedback/params/units/config/runtime
│   ├── runtime/
│   │   ├── safety.py            #   限位与步长校验
│   │   ├── rollout.py           #   真机闭环（execute 默认 false）
│   │   └── teleop_session.py    #   Web 遥操作会话
│   ├── stream/                  #   service/source/frames/remote
│   ├── server/
│   │   ├── app.py               #   中间件、异常映射、路由注册、静态托管
│   │   ├── deps.py runtime_info.py
│   │   ├── api/                 #   routes_*.py + schemas*.py
│   │   ├── services/            #   config/config_editor/camera/preflight/model/docs/teleop/job
│   │   └── jobs/                #   runner/store/logs
│   ├── cli/main.py              #   ilbench <command>
│   └── train.py inference.py remote_inference.py evaluate.py
├── tests/
│   ├── conftest.py              #   相机名从 configs/camera 推导
│   ├── server/                  #   服务端 TestClient 测试
│   └── hardware/                #   手动探针（leader/follower/teleop_probe.py）
├── var/                         # 运行时产物（gitignore）
│   ├── jobs/<id>/               #   job.json、console.log、gripper.txt、output/
│   ├── outputs/                 #   CLI 默认输出
│   ├── config-backups/          #   配置/相机/模型写回前的备份
│   └── docs-backups/            #   文档保存前的备份
└── web/
    ├── src/
    │   ├── api/                 #   client.ts + 各域模块 + types/
    │   ├── composables/         #   useExperiment / useConfigEditor / useToast
    │   ├── lib/                 #   config.ts（useConfigForm）、format.ts
    │   ├── stores/studio.ts     #   策略/配置/任务/健康状态
    │   ├── views/               #   9 个页面
    │   ├── components/          #   通用件 + 业务面板
    │   └── styles/              #   tokens.css / base.css
    └── dist/                    # 构建产物，gitignore
```

| 路径 | 职责 | 改这里要考虑什么 |
|---|---|---|
| `configs/` | 全部可变参数，按组拆分 | 新参数先加 YAML 再改代码；跨字段约束进 `config/validation.py` |
| `configs/config.yaml` | 只放 `defaults` 组选择和 `seed` | 加组要同时建 `configs/<组>/<名>.yaml` |
| `configs/policy/*.yaml` | 策略入口，`defaults` 联动 processor/train/inference/backend | 改联动会改变所有 CLI 与网页行为 |
| `src/ilbench/config/loader.py` | 分组组合与点路径覆盖 | 覆盖只作用于已有键，新键要 `+` 前缀 |
| `src/ilbench/config/validation.py` | 跨字段校验 | 校验分“纯结构”与“摸硬件”两层，别在 config 层开串口 |
| `src/ilbench/data/record.py` | 采集流程 | 输出目录只有 `record.dataset_name` 与 `dataset.root` 两个来源，互斥 |
| `src/ilbench/policies/registry.py` | 插件加载（`模块:类`） | 新策略必须登记 `configs/policy/<name>.yaml` 的 `plugin` |
| `src/ilbench/hardware/dm_arm/` | 从臂、主臂、CAN、标定、遥操作、复位、夹爪、反馈检查 | 真机动作只能显式触发；固定机械限位集中在 `params.py` |
| `src/ilbench/runtime/safety.py` `rollout.py` `teleop_session.py` | 限位、真机闭环、遥操作会话 | 任何下发路径都要过 safety |
| `src/ilbench/stream/` | MJPEG 预览、外部推流、远程转发 | 预览与采集抢相机，采集前必须停预览 |
| `src/ilbench/server/app.py` | 中间件、异常映射、路由注册、静态托管 | 新增 router 要在这里 include |
| `src/ilbench/server/services/` | 业务服务 | 路由只做参数校验与序列化，业务放 service |
| `src/ilbench/result.py` | 统一 `result.json` 契约 | 五类任务共用，改字段要同步文档和前端 |
| `src/ilbench/cli/main.py` | `ilbench <command>` 分发 | 新命令登记进 `COMMANDS` |
| `web/src/` | Vue 3 前端 | 页面只编排，逻辑进 `lib/`、`composables/`、`stores/` |
| `tests/` + `tests/server/` | pytest；服务端用 `TestClient` | 不得开真实串口/电机；`base_url='http://127.0.0.1'` |
| `tests/hardware/*_probe.py` | 手动只读探针 | 文件名故意不以 `test_` 开头 |
| `var/` | 运行时产物（gitignore） | 不进版本库、不进快照 |

## 4. 配置体系

### 4.1 分组

| 组 | 文件 | 内容 |
|---|---|---|
| `config.yaml` | `configs/config.yaml` | `defaults` 组选择、`seed` |
| `robot` | `robot/dm_follower.yaml`、`robot/default.yaml` | 从臂 `type`/`plugin`/`args`（串口、速度缩放、夹爪零位…） |
| `teleoperator` | `teleoperator/dm_leader.yaml` | 主臂 `freq`、串口、夹爪开合、`direction`、`offset`、`keyboard_gripper` |
| `camera` | `camera/dm_arm.yaml`、`camera/dual.yaml` | `keys`（`observation.images.*`）与 `devices`（opencv、`index_or_path`、宽高、fps、backend） |
| `safety` | `safety/dm_arm.yaml`、`safety/default.yaml` | `lower`/`upper`/`max_delta`，7 维（6 关节 + 夹爪） |
| `task` | `task/pick_place.yaml` | `instruction` |
| `record` | `record/default.yaml` | `fps`、`episodes`、`episode_time_s`、`reset_time_s`、`resume`、`dataset_name`、`auto_inspect`、`gripper_command_file`、`operator/scene/notes`、`quality` 阈值 |
| `dataset` | `dataset/default.yaml` | `repo_id`、`root`、`train/val_fraction`、`split_file` |
| `evaluation` | `evaluation/default.yaml` | `trials` |
| `logging` | `logging/default.yaml` | `output`（任务输出根目录） |
| `hub` | `hub/default.yaml` | `offline`、`cache_dir` |
| `stream` | `stream/default.yaml` | `mode`(local/push)、`fps`、`quality`、`max_width`、`ingest_token`、`remote` |
| `remote` | `remote/default.yaml` | 远程推理 `url`/`token`/`timeout_s`/`image_keys` |
| `policy` + `processor` + `train` + `inference` + `backend` | 同名目录 | 由 `policy/*.yaml` 的 `defaults` 联动 |
| `teleop` | `teleop/default.yaml` | `mode`(leader/hybrid/keyboard)、`execute`、`step`、`max_delta` |

### 4.2 联动与覆盖

```yaml
# configs/policy/smolvla.yaml
defaults:
  - /processor@_global_.processor: smolvla
  - /train@_global_.train: smolvla
  - /inference@_global_.inference: smolvla
  - /backend@_global_.backend: lerobot
  - _self_
name: smolvla
plugin: ilbench.policies.smolvla:Plugin
pretrained: models/smolvla_base   # 只能本地目录，不能 Hub repo id
```

- loader 只支持**点路径覆盖已有键**：`train.steps=1000`；新增后端参数用 `+train.extra.key=value`（`+` 前缀允许新建键）。未知键直接 `ValueError: unknown override ...`。
- 覆盖值的解析用 `yaml.safe_load`，所以 `inference.execute=false`、`camera.devices={"USB Camera": {...}}` 这类写法都成立。
- 受保护字段：`policy`、`policy.plugin`（含子键）、`backend.train_command`、`inference.execute`，在 `services/config_service.py` 的 `PROTECTED*` 统一定义，`resolve()` 里直接拒绝，返回 400。

### 4.3 跨字段校验清单（`src/ilbench/config/validation.py`）

| 检查 | 规则 | 错误示例 |
|---|---|---|
| `policy` | 必须有非空 `policy.name` | `policy=None, expected a policy group...` |
| `policy.plugin` 一致性 | `robot.plugin` 与 `teleoperator.plugin` 若都填必须相同 | `teleoperator.plugin=..., expected same as robot.plugin=...` |
| `camera.devices` ↔ `camera.keys` | `devices` 的键集合必须等于 `keys` 去掉 `observation.images.` 前缀后的集合 | `camera.devices=[...], expected names matching camera.keys...` |
| 相机 fps | `camera.fps` 与每个 `camera.devices.<name>.fps` 必须等于 `record.fps` | `camera.fps=15, expected record.fps=30` |
| 串口互斥 | `robot.args.port` 与 `teleoperator.args.port` 不能相同 | `teleoperator.args.port=..., expected a different serial port...` |
| safety 维度 | DM 硬件必须 7 项；非 DM 时三份列表长度一致 | `safety.lower has 6 values, expected 7 values (6 joints + gripper)` |

`validate()` 还检查 `train.steps/batch_size/lr`。采集侧另有 `record.validate_record`：`robot.type`/`teleoperator.type` 必须已配置、`record.fps/episodes/episode_time_s/reset_time_s > 0`、`dataset_name` 合法性及其与 `dataset.root` 的互斥关系。**设备节点是否存在、关节是否有反馈属于「要摸硬件」的检查，放在 `/api/hardware/preflight` 与采集启动前，不能放进 config 层。**

### 4.4 快照与路径

- `snapshot(c)` 把最终配置写到 `logging.output/config.yaml`（`yaml.safe_dump(plain(config))`），任务启动、`result.write()` 都会调用它；新增配置必须保证能落盘（不能有不可序列化对象）。
- 相对路径一律经 `src/ilbench/paths.py::resolve_path` 或 `hub.local_path()` 解析，基准是 `PROJECT_ROOT`。
- `ILBENCH_HOME` 改变 `PROJECT_ROOT`，因此 `configs/`、`var/`、`web/dist`、`data/`、`models/` 全部跟着变；`ILBENCH_VAR_DIR` 只单独改 `var/`（`JOBS_DIR = VAR_DIR/jobs`）。

## 5. 后端

### 5.1 应用结构

`src/ilbench/server/app.py::create_app(job_service=None)`：

1. `app.state.jobs = JobService()`（可注入假实现，测试就靠这个）。
2. 中间件：`CORSMiddleware`（`STUDIO_CORS_ORIGINS`）、`TrustedHostMiddleware`（`TRUSTED_HOSTS = ['127.0.0.1','localhost']` + `STUDIO_ALLOWED_HOSTS`，挡 DNS rebinding）。
3. 12 个 `APIRouter` 挂在 `/api` 前缀下：`routes_config`、`routes_data`、`routes_jobs`、`routes_runtime`、`routes_stream`、`routes_terminal`、`routes_cameras`、`routes_hardware`、`routes_models`、`routes_inference`、`routes_docs`、`routes_teleop`。
4. `GET /api/health`、`GET /api/version`。
5. 异常映射：
   - `ValueError` → `400 {"error": "..."}`（业务里抛 `ValueError` 就是可读错误）。
   - `StarletteHTTPException` → 原状态码 `{"error": detail}`。
   - `RequestValidationError` → `422 {"error": "Invalid request", "errors": [{"loc","msg","type"}]}`。
   - 其他 `Exception` → `500 {"error": "Internal server error", "request_id": "..."}`，详情只写服务端日志。
6. 静态托管：`STUDIO_STATIC_DIR` 或 `web/dist`；命中文件直接返回，否则回 `index.html`（Vue Router history 回退），`api/*` 一律 404。
7. `lifespan` 退出时 `runner.shutdown()`（SIGTERM→5s→SIGKILL）并关闭 `StreamService`。

`main()` 打印地址后 `uvicorn.run(app, host='127.0.0.1', port=STUDIO_PORT)`，只监听本机。

### 5.2 全部接口（v1.5.0 共 47 个 HTTP + 1 个 WebSocket）

| 分组 | 端点 |
|---|---|
| 配置 | `GET /api/policies`、`GET /api/config`、`GET /api/config/workspace`、`POST /api/config/preview`、`POST /api/config/patch`、`POST /api/config/save`、`GET /api/config/impact`、`POST /api/validate` |
| 数据 | `GET /api/dataset/scan`、`POST /api/dataset/preview`、`GET /api/dataset/quality`、`GET /api/artifacts` |
| 任务 | `GET /api/jobs`、`GET /api/jobs/{ident}`、`GET /api/detail`、`POST /api/launch`、`POST /api/command`、`POST /api/terminal`、`POST /api/stop`、`POST /api/jobs/{ident}/stop`、`POST /api/jobs/{ident}/gripper`、`POST /api/jobs/delete`、`GET /api/jobs/{ident}/result`、`GET /api/jobs/{ident}/logs` |
| 相机 | `GET /api/cameras/scan`、`POST /api/cameras/test`、`POST /api/cameras/bind`、`POST /api/cameras/unbind` |
| 硬件 | `POST /api/hardware/preflight` |
| 模型 | `GET /api/models/scan`、`POST /api/models/apply` |
| 推理 | `POST /api/inference/remote/ping`、`POST /api/inference/remote/predict` |
| 视频流 | `GET /api/stream`、`GET /api/stream/{camera}/snapshot`、`GET /api/stream/{camera}/mjpeg`、`POST /api/stream/{camera}/frames` |
| 运行时 | `GET /api/runtime` |
| 文档 | `GET /api/docs`、`GET /api/docs/{name}`、`POST /api/docs/{name}` |
| 遥操作 | `POST /api/teleop/start`、`POST /api/teleop/stop`、`GET /api/teleop/status`、`POST /api/teleop/step` |
| 终端 | `WS /api/terminal/ws`（PTY，Origin+端口或 `STUDIO_TOKEN` 校验；前端已无入口） |
| 健康 | `GET /api/health`、`GET /api/version` |

细节（请求体、响应字段、错误语义）见 `docs/API.md`，那份是接口契约，改接口要同步更新。

### 5.3 服务层

| 模块 | 职责 | 关键点 |
|---|---|---|
| `services/config_service.py` | `resolve(policy, overrides)` → `(完整配置, 点路径 argv)` | 受保护字段、`json.dumps` 传值 |
| `services/config_editor_service.py` | `workspace/preview/patch/save/impact` | ruamel 保注释、`hash` 冲突 409、备份到 `var/config-backups/<时间戳>/`、逐文件 `os.replace` |
| `services/camera_service.py` | `scan/test/bind/unbind` | 失败返回 `ok:false` 而非 500；`bind` 后需重启采集/预览 |
| `services/preflight_service.py` | `preflight(overrides)` | 以磁盘配置为基线，`_expand` 展开点路径，`_merge` 深合并；三项检查 `serial`/`cameras`/`joints` |
| `services/model_service.py` | `scan/apply` | 只读 `models/`，`apply` 复用配置中心 `patch()+save()` 写 `policy.pretrained` |
| `services/job_service.py` | 任务全生命周期 + `build_command` + `open_terminal` | `MODULES` 决定 action→模块；`check_launch` 做启动前只读校验 |
| `services/teleop_service.py` | 进程级单例 `get_session()` | 便于测试 monkeypatch 成 fake 会话 |
| `services/docs_service.py` | `list/read/write` docs 下一层 `.md` | 名字白名单 `[A-Za-z0-9._-]+\.md`、≤512KB、备份 `var/docs-backups/`、临时文件 + `os.replace` |
| `deps.py` | `get_jobs` / `get_stream` | stream 懒加载并挂到 `app.state.stream` |

### 5.4 任务生命周期

```
POST /api/launch
  routes_jobs.launch
    action == 'record' → service.check_launch(...) 先只读校验（失败不停预览）
                       → stream.stop() 释放相机
    JobService.launch(action, policy, overrides, trials, confirm)
      resolve(policy, overrides) → 点路径参数
      id = uuid4().hex[:12]
      var/jobs/<id>/  output=var/jobs/<id>/output
      参数追加 logging.output=<output>；record 额外写 gripper.txt 并覆盖 record.gripper_command_file
      store.write(job.json)  →  Runner.start(Popen, start_new_session, stdout=console.log)
  → 前端 GET /api/jobs/<id>/logs?offset=<log_size>  SSE 增量读
  → 进程退出 on_exit 改 job.json 状态（0=completed，<0=stopped，其他=failed）
  → GET /api/jobs/<id>/result 读 output/result.json
```

- 状态机：`running` / `completed` / `failed` / `stopped` / `interrupted`。服务重启后，`job.json` 里 `running` 但 runner 不再跟踪的任务会被读成 `interrupted`。
- **一次只允许一个任务**：`Runner.start` 发现 `_active` 非空直接 `ValueError('Another job is running; stop or wait first')`。
- `POST /api/stop` 对进程组发 SIGTERM，5s 未退升级 SIGKILL。**这不是硬件急停。**
- SSE：`jobs/logs.py::LogReader` 按字节偏移增量读，增量 UTF-8 解码（跨块中文不乱码），文件被截断时自动回到 0；结束时补发残留并发 `event: end`。
- `JobStore` 单条损坏只跳过并记日志，不影响 `/api/jobs` 整体。

### 5.5 `var/` 用途

| 路径 | 内容 |
|---|---|
| `var/jobs/<id>/job.json` | 任务记录（`id`/`action`/`policy`/`status`/`created`/`command`/`output`/`gripper`/`returncode`） |
| `var/jobs/<id>/console.log` | 子进程 stdout+stderr，SSE 日志源 |
| `var/jobs/<id>/gripper.txt` | 采集任务的夹爪命令文件（驱动逐帧读取） |
| `var/jobs/<id>/output/` | 任务输出：`config.yaml` 快照、`result.json`、`metrics.jsonl`、`predictions.json`、`quality.json`、`manifest.json`、`split.json`、权重 |
| `var/outputs/run/` | `logging.output` 默认值，CLI 直接跑时的输出 |
| `var/config-backups/<时间戳>/` | 配置中心 / 相机绑定 / 模型保存前的备份 |
| `var/docs-backups/` | 文档保存前的备份 |
| `var/record_gripper.txt` | CLI 采集默认夹爪命令文件 |

## 6. 前端

- 技术栈：Vue 3 `<script setup lang="ts">` + Vue Router（history）+ Pinia + Vite + CodeMirror（YAML 编辑）+ 自绘 CSS token（`styles/tokens.css`）。终端 UI 已下线（`TerminalPanel` 与 `@xterm/*` 依赖均已移除，后端 `WS /api/terminal/ws` 保留给外部工具）。
- `App.vue` 负责外壳（`SideNav`、`ToastStack`、离线/错误横幅、版本一致性提示、`/api/health` 与 `/api/version` 探测）；`main.ts` 挂 pinia/router。

### 6.1 路由表（`web/src/router.ts`）

| 路径 | name | 视图 | 职责 |
|---|---|---|---|
| `/` | dashboard | `DashboardView.vue` | 产物卡片（`/api/artifacts`）、流程条 `ExperimentRibbon`、最近运行记录 |
| `/setup` | setup | `EnvironmentView.vue` | `/api/runtime` 诊断（可收起）、文档阅读/编辑、遥操作面板、快捷命令点击复制 |
| `/record` | record | `RecordView.vue` | 相机预览 `CameraStream`、`CameraTestDialog`、采集表单、预检、启动 |
| `/inspect` | inspect | `InspectView.vue` | 数据集扫描/预览、`QualityPanel`、启动 inspect |
| `/train` | train | `TrainView.vue` | 底模扫描/保存、训练表单、命令预览 |
| `/inference` | inference | `InferenceView.vue` | 本地推理与远程推理双模式、ping/predict、真机开关 |
| `/evaluate` | evaluate | `EvaluateView.vue` | trials JSON 路径 + 启动评估 |
| `/jobs` | jobs | `JobsView.vue` | 列表分页筛选、详情、SSE 日志、夹爪、停止、删除、结果卡 |
| `/config` | config | `ConfigView.vue` | 参数树 `ConfigTree` + `YamlEditor` 双向、保存/冲突/影响范围 |

### 6.2 状态与组合式函数

| 名称 | 位置 | 用法 / 职责 |
|---|---|---|
| `useStudio`（Pinia `studio`） | `web/src/stores/studio.ts` | 全局：`policies`/`policy`/`config`/`jobs`/`running`、健康轮询（10s，可见时才查）、`runtime` 状态、`init/loadConfig/setPolicy/loadJobs/launch/stop/setGripper/validate/command/terminal/datasetPreview/scanDatasets/artifacts/detail` |
| `useConfigForm` | `web/src/lib/config.ts` | **不在 `composables/`**。`useConfigForm(fields, computed(() => studio.config))` → `{ values, collect }`；`FieldSpec{key,label,type,options,wide,help,placeholder}`；`collect()` 返回点路径覆盖映射，未改动的键不下发 |
| `useExperiment` | `web/src/composables/useExperiment.ts` | `useExperiment(action)` → `{ studio, busy, message, validate, launch }`；`launch(overrides, { trials, confirm, action })` 启动后 `router.push('/jobs?id=...')` |
| `useConfigEditor` | `web/src/composables/useConfigEditor.ts` | 配置中心全部状态：`params/files/tabs/dirty/modified/conflict`、`load/select/openFile/patchParam/save/fetchSharedImpact/keepMine/resolveConflict` |
| `useToast` | `web/src/composables/useToast.ts` | 全局消息栈，`push('ok' | 'error' | 'info', text)`，`ToastStack.vue` 渲染 |

### 6.3 `api/` 约定

- `api/client.ts` 的 `api.get/post`：默认 `DEFAULT_TIMEOUT_MS = 15000`，`timeoutMs: 0` 表示不限时（遥操作 start/stop 就是这么用的），`silent: true` 表示不弹统一错误 toast（由调用方就地展示）。
- 错误统一是 `ApiError { message, status }`；`TypeError` → 「无法连接本地服务」；超时 → 「请求超时（N 秒）」；同一条错误 4 秒内不重复弹。
- 模块划分：`cameras.ts`（扫描/测试/绑定/预检，20s 超时）、`models.ts`、`inference.ts`（远端 ping/predict，20s）、`jobs.ts`（批量删除）、`stream.ts`（`openJobStream` 封装 EventSource）、`docs.ts`、`teleop.ts`。类型在 `api/types/*.ts`。

### 6.4 页面与组件对照

| 组件 | 被谁使用 | 说明 |
|---|---|---|
| `SideNav.vue` / `PageHeader.vue` / `AppIcon.vue` / `StatusPill.vue` / `ToastStack.vue` | `App.vue` 与各页 | 外壳与通用件 |
| `ExperimentRibbon.vue` | Dashboard | 采集→检查→训练→推理→评估 五步导航 |
| `PolicySelect.vue` | TrainView | 切换全局策略 → `studio.setPolicy` → `loadConfig()`（会丢弃未提交表单） |
| `ConfigForm.vue` | Record / Inspect / Train / Inference | 由 `FieldSpec[]` + `useConfigForm` 驱动的通用字段表单 |
| `CameraStream.vue` | Record / Inference | `/api/stream` 信息 + MJPEG，最多 3 路，`stopAll()`/`refresh()` |
| `CameraTestDialog.vue` | Record / Inference | 扫描→单帧测试→命名/分辨率→绑定/解绑 |
| `ConfigTree.vue` / `YamlEditor.vue` / `FileTabs.vue` | Config | 参数树定位行号、YAML 编辑、多文件标签 |
| `JobList.vue` / `JobDetail.vue` / `LogPanel.vue` / `MetricChart.vue` / `QualityPanel.vue` | Jobs / Inspect | 列表、详情、日志分段、任意数值指标、质量报告 |

## 7. 核心流程

### 7.1 相机扫描 / 测试 / 绑定 / 解绑

| 步骤 | 入口 | 接口 | 后端 | 落盘 |
|---|---|---|---|---|
| 扫描 | `/record`、`/inference` 的「测试相机」 | `GET /api/cameras/scan` | `services/camera_service.scan` → `hardware/cameras.scan_cameras` | 无（只读打开一次即释放） |
| 测试 | 同上 | `POST /api/cameras/test` | `camera_service.test` → `test_camera` | 无，返回 JPEG data URL |
| 绑定 | 弹窗填名字后保存 | `POST /api/cameras/bind` | `camera_service.bind` → `config/camera_binding.bind` | `configs/camera/<group>.yaml`（`devices` + `keys`），备份 `var/config-backups/` |
| 解绑 | 弹窗 | `POST /api/cameras/unbind` | `camera_binding.unbind` | 同上；`stream.reload_cameras()` 立即刷新预览 |

约束：`fps` 必须等于 `record.fps`；`group` 缺省取 `configs/config.yaml` 的 `defaults.camera`；名字只允许字母数字下划线短横线；目标是符号链接或校验失败返回 400 并回滚。绑定后 `restart_required: true`（重启采集或重开预览）。

### 7.2 采集

| 步骤 | 入口 | 接口 | 后端 |
|---|---|---|---|
| 表单 + 现场确认 | `/record` | — | 前端 `confirmed` 必须勾选才允许启动 |
| 硬件预检 | 同上 | `POST /api/hardware/preflight` | `preflight_service.preflight`：串口互斥、相机节点、关节反馈 |
| 启动 | 同上 | `POST /api/launch` (`confirm: true`) | `routes_jobs.launch` → `JobService.launch` |
| 进程 | — | — | `python -u -m ilbench.data.record ...` → `lerobot-record` |
| 夹爪 | `/jobs` 按钮 | `POST /api/jobs/{ident}/gripper` | 写 `var/jobs/<id>/gripper.txt`，驱动逐帧读 |

`data/record.py` 顺序：`hub.disable` → `validate_record`（robot/teleop 已配置、record 数值 > 0、`dataset_name` 合法且与 `dataset.root` 互斥）→ `preflight_ports` → `check_joint_feedback`（无反馈直接报错，提示查 24V 电源 / CAN 线 / 串口 / 电机 ID）→ `check_dataset_root`（`resume=false` 时已存在则拒绝覆盖，`resume=true` 时不存在则报错）→ 写夹爪命令文件 → `subprocess.run(build_record_args(c))` → `post_record` 自动检查。

`record.dataset_name` 语义：**只是 `data/recordings/` 下的目录名**，不是路径；填了它就必须清空 `dataset.root`，实际写入 `data/recordings/<名称>`（`record_root()` 纯推导，`_effective_config()` 把副本的 `dataset.root` 对齐到实际目录，保证 quality/manifest/result 记录的是真实位置）。

采集后 `post_record` → `inspect.inspect_dataset(c, extra=..., with_split=auto_inspect)`，产出 `quality.json`、`manifest.json`（含 operator/scene/notes、fps、episodes、fingerprint）、`split.json`（`auto_inspect` 时），写入 `result.json`；质量不通过时进程返回非零。

### 7.3 数据集检查

`/inspect` → `POST /api/dataset/preview`（结构树）→ `GET /api/dataset/quality`（读 `quality.json`/`manifest.json`/`split.json`，缺哪个就写 `warnings`，不 500）→ 启动 `POST /api/launch`（`action: inspect`）→ `ilbench.data.inspect` → `quality.report`（fps 与 `record.fps`、camera feature 是否存在、episode 长度、NaN/Inf、动作范围、时间间隔、视频解码）+ `fingerprint`（`meta/` 全文件 sha256）→ 落盘 `var/jobs/<id>/output/`。

### 7.4 训练

`/train` → `GET /api/models/scan?policy=`（`models.inspect` 三态 `ok`/`incomplete`/`missing`，只读 `models/`，不联网）→ 需要底模的策略（smolvla/pi05/groot_n15）用「自动检测并保存」→ `POST /api/models/apply` → `config_editor_service.patch()+save()` 写 `configs/policy/<policy>.yaml` 的 `pretrained`（备份 + 整体校验）→ `POST /api/launch`（`action: train`）→ `ilbench.train`：`hub.disable` → `models.require(c,'train')`（底模不完整直接拒绝启动）→ `load_plugin(c).train(c)` → `snapshot` → 读 `metrics.jsonl` 算 `val_mse`/`best_step` → 落 `result.json`。

### 7.5 推理

| 模式 | 入口 | 接口 | 后端 | 说明 |
|---|---|---|---|---|
| 本地 | `/inference`「本地推理」 | `POST /api/launch` (`action: inference`) | `ilbench.inference` | 在测试集帧上算 MSE/延迟，写 `predictions.json`；`inference.execute=true` 会**直接报错**：本地推理不支持真机下发 |
| 远程连通性 | 页面按钮 | `POST /api/inference/remote/ping` / `predict` | `policies/remote_client.py` | 请求体缺省回落 `configs/remote/default.yaml`；`ping` 打 `<url>/health`（url 以 `/predict` 结尾时替换末段） |
| 远程任务 | 页面「开始远程推理」 | `POST /api/launch` (`action: remote`) | `ilbench.remote_inference` | 读观测 → `RemoteClient.predict` → `runtime/rollout.py` 裁剪 → 可选下发 |

远程协议：`POST <url>` 收 `{"observations": {"state": [...], "images": {"observation.images.*": "<base64 jpeg>"}}}`，返回 `{"action": [...]}`（长度 = 7，有限数值）。

真机门禁（三道，缺一不可）：页面勾选「现场安全确认且是真实机械臂」→ 前端传顶层 `execute_remote=true` 和 `confirm=true`，服务端生成对应的 CLI 参数 → 后端 `remote_inference._effective_config` 校验 `remote.url` 非空，`rollout()` 再校验 `execute and confirm`。`execute=false` 是 dry-run，只记录动作。

### 7.6 遥操作

| 动作 | 接口 | 行为 |
|---|---|---|
| 启动 | `POST /api/teleop/start` | 必须 `confirm: true`；`mode` 缺省取 `configs/teleop/default.yaml` 的 `mode`；`execute=false` 只演练（不开串口、不发指令），`true` 才连从臂，`leader` 和 `hybrid` 模式还会连接主臂并起后台跟随线程（`teleoperator.freq`） |
| 状态 | `GET /api/teleop/status` | `active`/`phase`/`mode`/`started_at`/`execute`/`last_action`/`last_error` |
| 解除跟随 | `POST /api/teleop/hold` | 从臂反馈正常时通电保持实测位置。主臂通信超时或重试耗尽也进入此流程，不自动回零 |
| 回零并失能 | `POST /api/teleop/return-zero` | 仅真机保持时接受本次 `started_at` 和 `confirm: true`。六轴限速回零，夹爪保持开度，位置与速度连续达标后尝试失能 |
| 键盘步进 | `POST /api/teleop/step` | `keyboard` 可步进七轴，`hybrid` 仅可步进夹爪。保持和回零时禁止步进。`joints` 是 `{关节索引: 增量}`（0..6，字符串键会被转 int） |
| 停止 | `POST /api/teleop/stop` | 置停事件、join 线程、尽力断开主从臂，清空状态 |

安全裁剪在 `runtime/teleop_session.py::_clip`：单步增量先按 `min(teleop.max_delta, safety.max_delta[i])` 截断，再夹到 `safety.lower/upper`。Web 和 CLI 的主臂绝对跟随共用 `hardware/dm_arm/teleop.py`。解除跟随并保持、人工确认回零仅适用于 Web 真机跟随会话。

### 7.7 运行记录删除、文档阅读编辑

- 删除：`/jobs` 勾选 → `POST /api/jobs/delete {ids}` → `JobService.delete`：先整体校验 id（`[A-Za-z0-9._-]+`、解析后必须直接位于 `var/jobs` 下），运行中的跳过（`reason: running`）、记录缺失的跳过（`reason: missing`），其余 `shutil.rmtree`。**删除整个 `var/jobs/<id>`，不可恢复。**
- 文档：`/setup` 文档面板 → `GET /api/docs`（列出 `docs/*.md`，跳过符号链接）→ `GET /api/docs/{name}` 读取 → `POST /api/docs/{name} {content}` 保存（先备份到 `var/docs-backups/<name>.<时间戳>`，再临时文件 + `os.replace`，>512KB 拒绝）。前端有「未保存切文档/重新加载」确认。

## 8. 安全模型

- **会动真机的操作只有**：`ilbench teleop`、`ilbench reset`、`ilbench record`（驱动从臂）、`ilbench gripper`、`ilbench calibration`、远程推理 `execute=true`、Web 真机遥操作的启动、步进、保持和回零。全部必须显式触发，不允许藏在 import、测试或服务启动里。
- 网页里：采集要勾选现场安全确认 + `confirm: true`；遥操作 `confirm` 必填、`execute` 默认 false（演练）；真机推理要 `execute_remote=true` **且** `confirm=true`。
- 限位：`configs/safety/dm_arm.yaml` 的 `lower/upper/max_delta`（7 维）由从臂驱动强制执行；`runtime/safety.py` 还会拒绝超限/超步长动作。改限位前必须对照实际机械臂行程。
- 断连：`TeleopSession.stop`、`teleop.teardown`、`rollout` 的 `finally` 都会尽力断开设备；`Runner.shutdown` 在服务退出时收尾子进程。
- 预检：硬件入口启动前做 `preflight_ports`；采集额外做关节反馈检查。
- 服务边界：只监听 `127.0.0.1`、`TrustedHostMiddleware`、终端 WS 校验 Origin+端口（或 `STUDIO_TOKEN`）、500 只回 `request_id`。
- **禁止**：在测试里打开真实串口/相机/电机；把 `execute`/`confirm` 默认改成 true；把 `policy.plugin`、`backend.train_command`、`inference.execute` 做成可在线修改；把 `var/`、`data/`、`models/`、`web/dist`、密钥提交进版本库。

## 9. 测试与质量门禁

```bash
PYTHONPATH=src pytest -q          # 本仓库当前 319 passed
cd web && npm run build           # vue-tsc --noEmit && vite build
```

- 结构：`tests/` 放库级测试（config 校验、BC 训练、质量、结果、rollout、stream…）；`tests/server/` 放服务端测试（19 个文件：api、cameras、config_editor、dataset_quality、hardware_preflight、job_flow、job_logs、job_result、jobs_delete、jobs、lifecycle、models、remote_inference、runtime、stream_ingest、terminal_auth、version、teleop、docs）。
- **`TestClient` 必须带 `base_url='http://127.0.0.1'`**，否则 `TrustedHostMiddleware` 会以 400 拒绝 `testserver`。
- 注入假服务：`TestClient(create_app(JobService(store=JobStore(tmp_path/'jobs'), runner=Runner())), base_url=...)`；文件系统一律用 `tmp_path`，`monkeypatch` 改环境变量（`STUDIO_TOKEN`/`STUDIO_PORT`/`STUDIO_CORS_ORIGINS`）。
- fake 设备：不能开真实串口/相机/电机；缺可选依赖时 `pytest.importorskip`（`lerobot`、`torch`、`cv2`、`serial`、`dynamixel_sdk`）。
- `tests/hardware/follower_probe.py`、`leader_probe.py`、`teleop_probe.py` 是**手动**只读探针，文件名故意不带 `test_` 前缀，pytest 不会收集；不要在 pytest 里 import 或执行。
- 版本一致性：`tests/server/test_version.py` 校验 `pyproject.toml` / `__init__.py` / `web/package.json` 三者相同（用源码根目录定位，不受 `ILBENCH_HOME` 影响）。

## 10. 踩过的坑

| 现象 | 原因 | 正确做法 |
|---|---|---|
| `git ls-files src/ilbench/data` 为空，数据相关代码「消失」 | `.gitignore` 里写了 `data/`，把 `src/ilbench/data` 也匹配掉了 | 运行目录必须锚定根：`/data/`、`/var/`、`/models/`、`/outputs/` |
| 换一台机器测试就红，断言相机名对不上 | 测试里写死了 `USB Camera` / `/dev/video6` | 用 `tests/conftest.py` 的 `camera_name()/camera_key()/camera_device()` 从 `configs/camera/dm_arm.yaml` 推导；确需固定名用 `monkeypatch` 造临时配置 |
| 预检/校验里的相机或串口改了却不生效 | 前端提交的是点路径覆盖键（`camera.devices`），后端直接深合并，没展开 | `preflight_service._expand()` 先把点路径展开成嵌套映射再 `_merge`；同时接受已嵌套的映射 |
| 改了前端界面刷新没变化 | 服务端只托管 `web/dist`，不会自动重建 | 拉代码后 `cd web && npm ci && npm run build`；侧栏版本号标红就是产物落后 |
| 绑定相机后数据集 feature 名不可用 | 相机默认名曾用带分辨率和中文的 `label`（如 `video8 640×480@30`），拼成 `observation.images.*` 后带空格/中文 | 用设备节点命名：`/dev/video8` → `video8`（纯数字补 `camera` 前缀），只允许 `[A-Za-z0-9._-]` |
| 采集时 `camera.devices` 形状判断出错 | 早期把映射当列表遍历 | 现在统一 `camera_devices()` 只接受 `{名称: 设备}` 映射，形状不符直接报清晰错误 |
| 日志超过 60KB 后前端重复/乱码 | 曾用 `tail()` 长度当 SSE `offset`，且整块 `decode` | `detail` 返回真实 `log_size` 作为 offset；`LogReader` 用增量 UTF-8 解码器 |

## 11. 分支与发布

- 按 [开发约定](DEVELOPMENT.md) 第 6 节管理版本。日常迭代沿用当前版本，用户明确要求升版或确认发布后，由负责人按整批改动统一升版一次。
- 流程：`<type>/<short-topic>` 分支开发 → 自测 → 推送分支 → 评审 → 合并进 `release/vX.Y.Z` → 验证后合 `main`。**禁止直接 `git push origin main`，禁止 force-push。**
- 日常 commit / PR 标题使用 `<type>(<scope>): <摘要>`，发布时使用 `<type>(<scope>): vX.Y.Z <摘要>`。正文写：改动内容、影响范围、验证命令与结果。
- v1.5.0 现状：`feat/teleop-api`、`feat/docs-editor-api`、`feat/env-docs-teleop-ui` 三条分支已合并进 `release/v1.5.0`，`chore(release)` 已完成三处版本号同步。后续功能分支从 `release/v1.5.0` 切出。
- 推送前检查：`git status` 无 `var/`/`data/`/`models/`/`web/dist/`；无本机绝对路径；无 token；`PYTHONPATH=src pytest -q` 与 `cd web && npm run build` 都通过。

## 12. 已知限制与下一步

| 项 | 现状 | 下一步 |
|---|---|---|
| 本地推理真机下发 | `src/ilbench/inference.py` 明确拒绝：`execute=true` 时报「请使用远程推理」 | 需要时把 `rollout()` 接到本地 plugin runtime |
| 遥操作键盘模式 | 键盘是「一次按键一次 `/api/teleop/step`」的步进，不是连续流控；长按不会自动连发，连续跟随请用主臂模式 | 若要连续控制，需要在前端加按键保持循环或改成 WebSocket 推流 |
| 终端 | `TerminalPanel.vue` 与 `@xterm/xterm`、`@xterm/addon-fit` 依赖均已删除，`/setup` 改为快捷命令点击复制；后端 `WS /api/terminal/ws`、`POST /api/terminal` 保留 | 若要彻底移除，需同时删 ws 路由与 `test_terminal_auth.py`，并更新 `docs/API.md` |
| 配置保存 | 已加进程内锁与两阶段写入（失败回滚），仍无跨进程锁 | 多实例部署时才需要文件锁 |
| `docs/TODO.md` 状态 | v1.5.0 已按代码逐条复核并勾选，部分完成的条目保留 `[ ]` 并注明「已落地 / 仍缺」 | 后续改动完成后同步勾选 |
| 前端体积 | `ConfigView` 构建后偏大（CodeMirror） | 按需加载 / manualChunks |
| 前端测试 | 已有 Vitest、Playwright、任务列表 OpenAPI 类型检查 | 继续扩展页面与接口覆盖 |

## 13. 交接清单

**第一天必读 5 个文件**

1. `AGENTS.md` —— 项目负责人职责与总览流程。开发约定见 [DEVELOPMENT.md](DEVELOPMENT.md)。
2. `configs/config.yaml` + `configs/policy/bc.yaml` —— 配置如何分组联动。
3. `src/ilbench/server/app.py` —— 中间件、异常映射、静态托管、路由注册。
4. `src/ilbench/server/services/job_service.py` —— 任务怎么被拼出来、跑起来、收尾。
5. `web/src/stores/studio.ts` + `web/src/api/client.ts` —— 前端如何调用与容错。

**改动前必看 3 个文件**

1. `src/ilbench/config/validation.py` —— 新参数是否触发跨字段约束。
2. `src/ilbench/paths.py` —— 新路径必须走 `resolve_path`/`local_path`。
3. `docs/API.md` —— 接口契约；改接口要同步这里与前端类型。

**常见任务**

| 任务 | 步骤 |
|---|---|
| 新增一个配置项 | ① 加到对应 `configs/<组>/*.yaml`（带 `# [TUNE]`/`# [POLICY]`/`# [SHARED]` 标记）→ ② 代码里从 `c.<组>.<键>` 读 → ③ 有跨字段约束就加进 `config/validation.py` → ④ 前端表单加 `FieldSpec` → ⑤ 补测试（`tests/test_config_validation.py` 或对应 server 测试）→ ⑥ 更新 `docs/API.md` / `README.md` |
| 新增一个接口 | ① `server/api/schemas*.py` 定义请求模型 → ② `server/api/routes_<域>.py` 加路由，业务写到 `server/services/<域>_service.py` → ③ `server/app.py` 注册 router（新文件才需要）→ ④ 错误用 `ValueError`（自动 400）或 `HTTPException(404)` → ⑤ `tests/server/test_<域>.py` 用 `TestClient(..., base_url='http://127.0.0.1')` → ⑥ `web/src/api/<域>.ts` + `api/types/<域>.ts` → ⑦ 更新 `docs/API.md` |
| 新增一个页面 | ① `web/src/views/XxxView.vue`（`<script setup lang="ts">`，编排为主）→ ② `web/src/router.ts` 加路由与 `meta.title` → ③ `web/src/components/SideNav.vue` 加入口 → ④ 逻辑放 `lib/`/`composables/`/`stores/` → ⑤ `cd web && npm run build` |
| 新增一个策略 | ① `src/ilbench/policies/<name>.py` 实现 `PolicyPlugin`（train/runtime）→ ② `configs/policy/<name>.yaml` + `processor`/`train`/`inference`/`backend` 组 → ③ `models.EXPECTED_PRETRAINED` 视需要补默认目录 → ④ 测试覆盖 registry 与结果写入 |
| 新增硬件插件 | 按 `robot.plugin`/`teleoperator.plugin` 现有方式接入（`configs/<组>/<名>.yaml` 的 `type`+`plugin`+`args`），不要绕开配置、CLI 和任务编排层 |
| 改安全限位/速度 | 只改 `configs/safety/*.yaml` 或设备组；驱动内部固定机械限位集中在 `hardware/dm_arm/params.py` 并注明来源；改完跑 `pytest` |
| 发布一个版本 | ① 合并到 `release/vX.Y.Z` → ② 按协议同步项目版本、锁文件与 README → ③ `PYTHONPATH=src pytest -q` + `cd web && npm run build` → ④ 更新 `README.md`、`docs/`（含 `docs/TODO.md` 勾选与 `docs/HANDOFF.md` 的已知限制）→ ⑤ 推送分支，不直推 `main` |
