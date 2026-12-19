# Modular Robot Learning Framework

> 基于 LeRobot 的可插拔真机模仿学习框架：BC / ACT / SmolVLA / π0.5 / GR00T N1.5 / 自定义策略
>
> **文档定位**：第 1–3 节描述**当前 v1.5.0 的实际架构**（配置加载器、目录、插件接口）；第 4–12 节保留首版设计参考与实验方案，其中旧路径与官方 CLI 示例以当前代码和 `configs/` 为准。当前实现用 **PyYAML loader**（`src/ilbench/config/`）做分组组合与点路径覆盖，**不是 Hydra**：YAML 里的 `defaults:` 只是本项目的组合约定，由 loader 自己解析，不需要 `@hydra.main`。

## 1. 目标与架构

第一阶段实现 BC、ACT、SmolVLA，后续策略通过插件接入。DM 为首个硬件适配目标，不限制其他机械臂。所有策略共享原始数据、任务、评估协议与安全控制；模型专属的数据转换、训练后端及推理运行时独立实现。

```mermaid
flowchart TD
 A[PyYAML 配置中心<br/>configs/ 分组 + 点路径覆盖] --> B[硬件与遥操作<br/>DM 从臂 / Dynamixel 主臂 / Web 遥操作会话]
 B --> C[统一 LeRobotDataset]
 C --> D[数据检查与划分<br/>quality / manifest / split]
 A --> E[Policy Registry<br/>policy.plugin=模块:类]
 D --> E
 E --> F[BC / ACT / SmolVLA / π0.5 / GR00T N1.5]
 F --> G[训练后端与 checkpoint]
 G --> H[统一推理运行时<br/>本地离线推理 / 远程 HTTP 推理]
 H --> I[安全门控与真机<br/>runtime/safety.py + rollout.py]
 I --> J[统一结果与评估<br/>result.json / evaluate]
 K[FastAPI + Vue 工作台] --> A
 K --> B
 K --> H
```

三条贯穿全仓库的主线：

1. **参数只有一处来源**：所有可变参数在 `configs/`，代码里只读配置对象；CLI、网页、任务 runner 走同一套 `resolve(policy, overrides)`。
2. **危险动作必须显式 opt-in**：真机运动只在显式命令/接口里发生，网页默认 dry-run，且要 `confirm`。
3. **产物结构化**：五类任务都写 `result.json`，运行记录页不靠解析日志判断结果。

## 2. 策略与扩展边界

| 插件 | 输入 | 后端 | 状态 |
|---|---|---|---|
| bc | RGB、状态 | 自定义 PyTorch CNN+MLP（`policies/bc/`） | 已实现，离线推理可用 |
| act | RGB、状态 | LeRobot 原生 CLI | 已接入，需目标环境验证 |
| smolvla | RGB、状态、语言 | LeRobot 原生 CLI | 已接入，需底模与目标环境验证 |
| pi05 | 视觉、状态、语言 | 兼容版本 LeRobot 或独立后端 | 仅适配，待验证 |
| groot_n15 | 视觉、状态、语言、embodiment | NVIDIA 官方兼容后端或适配器 | 仅适配，待验证 |

BC/ACT 不接收语言，公平主实验使用单任务；VLA 预训练优势单独报告。不同后端可能需要独立环境，不能假设所有模型均可直接使用同一个 LeRobot 版本或同一套训练 CLI。

## 3. 工程目录（v1.5.0 实际结构）

```text
RobotWorkStation/
├── pyproject.toml                  # 包元数据与版本号
├── AGENTS.md README.md
├── configs/                        # 实验配置，按组拆分，policy 联动
│   ├── config.yaml                 # 只有 defaults 与 seed
│   ├── robot/ teleoperator/ camera/ teleop/ safety/
│   ├── task/ record/ dataset/ evaluation/ logging/ hub/
│   ├── stream/ remote/
│   └── policy/ processor/ train/ inference/ backend/
├── src/ilbench/
│   ├── paths.py hub.py result.py
│   ├── config/                     # loader / validation / source / camera_binding / snapshot
│   ├── data/                       # dataset / inspect / quality / record
│   ├── policies/                   # base / registry / native / bc/ / act / smolvla / pi05 / groot_n15 / remote_client
│   ├── hardware/
│   │   ├── cameras.py              # 只读枚举与单帧抓取
│   │   └── dm_arm/                 # CAN / 从臂 / 主臂 / 标定 / 复位 / 夹爪 / 遥操作 / 反馈检查 / 参数
│   ├── runtime/                    # safety / rollout / teleop_session
│   ├── stream/                     # service / source / frames / remote
│   ├── server/                     # app / deps / runtime_info
│   │   ├── api/                    # routes_*.py + schemas*.py
│   │   ├── services/               # config / config_editor / camera / preflight / model / docs / teleop / job
│   │   └── jobs/                   # runner / store / logs
│   ├── cli/main.py                 # ilbench 命令入口
│   └── train.py inference.py remote_inference.py evaluate.py models.py
├── web/                            # Vue 3 + TypeScript + Vite
│   └── src/{api,composables,lib,stores,views,components,styles}
├── tests/                          # 库级测试；server/ 服务端测试；hardware/ 手动探针
├── docs/                           # DESIGN / USAGE / STUDIO / API / MODELS / TODO / HANDOFF
└── var/                            # 运行时产物，gitignore
    ├── jobs/<id>/                  # job.json、console.log、gripper.txt、output/
    ├── outputs/                    # CLI 默认输出
    ├── config-backups/             # 配置/相机/模型写回前的备份
    └── docs-backups/               # 文档保存前的备份
```

分层约束：`api → services → jobs/core`，路由只做参数校验与序列化；`hardware/` 不依赖 `server/`；`config/` 只做纯结构校验，不打开设备。

### 3.1 配置组合与参数标记

🔴 `[POLICY]` 策略专属，自动随策略切换；🟠 `[TUNE]` 需要检查或调优；🔵 `[SHARED]` 实验共享，不应随策略任意修改。标记使用 YAML 注释，不作为传给模型的参数。

`configs/config.yaml`（当前实际内容）：

```yaml
defaults:
  - robot: dm_follower
  - camera: dm_arm
  - teleoperator: dm_leader
  - teleop: default
  - task: pick_place
  - record: default
  - dataset: default
  - evaluation: default
  - safety: dm_arm
  - logging: default
  - hub: default
  - stream: default
  - remote: default
  - policy: bc # [POLICY] 唯一策略选择入口
  - _self_
seed: 42
```

`configs/policy/smolvla.yaml`（其他策略结构相同）：

```yaml
defaults:
  - /processor@_global_.processor: smolvla
  - /train@_global_.train: smolvla
  - /inference@_global_.inference: smolvla
  - /backend@_global_.backend: lerobot
  - _self_
name: smolvla # [POLICY]
plugin: ilbench.policies.smolvla:Plugin # [POLICY]
pretrained: models/smolvla_base # [POLICY] 只接受本地目录
native_type: smolvla # [POLICY] 需与已安装后端一致
```

loader 的规则（`src/ilbench/config/loader.py`）：

1. 读 `config.yaml`，把 `defaults` 里的 `{组: 名}` 展开成 `configs/<组>/<名>.yaml`；
2. `policy` 组里的 `defaults` 再按 `组@目标: 名` 的形式把 processor/train/inference/backend 挂到全局同名键（`@_global_` 只是书写约定，loader 取 `@` 前的组名）；
3. 命令行/接口的 `key=value` 覆盖只作用于已有键，新增后端参数用 `+train.extra.key=value`；
4. 覆盖值用 `yaml.safe_load` 解析，所以 `inference.execute=false`、`camera.devices={"USB Camera": {...}}` 都成立；
5. 最后 `validate()`：先查 `train.steps/batch_size/lr`，再跑 `validation.py` 的跨字段校验。

各组文件示例（当前实际字段）：

```yaml
# processor/bc.yaml
image_size: 128                      # 🔴 [POLICY] 仅 BC 使用
# train/bc.yaml
batch_size: 8                        # 🟠 [TUNE]
steps: 50000                         # 🟠 [TUNE]
lr: 0.0001                           # 🟠 [TUNE]
device: cuda                         # 🟠 [TUNE]
checkpoint_every: 1000               # 🟠 [TUNE]
resume: null                         # 🟠 [TUNE]
extra: {}                            # 🔴 [POLICY] 原生 CLI 透传
# inference/bc.yaml
checkpoint: null                     # 🔴 [POLICY] 真机推理必须显式指定
max_steps: 300                       # 🟠 [TUNE]
execute: false                       # 🔵 [SHARED] 显式 opt-in
confirm_execute: false               # 🔵 [SHARED] 真机下发二次确认
device: cpu                          # 🟠 [TUNE]
split: test                          # 🔵 [SHARED]
# dataset/default.yaml
repo_id: local/pick_place
root: data/recordings/pick_place     # 🔵 [SHARED]
train_fraction: 0.8
val_fraction: 0.1
split_file: null
# safety/dm_arm.yaml（7 维：6 关节 + 夹爪）
lower: [-2.094, 0.0, 0.0, -1.571, -1.571, -3.142, 0.0]
upper: [2.094, 3.142, 4.712, 1.571, 1.571, 3.142, 1.0]
max_delta: [0.1, 0.1, 0.1, 0.1, 0.1, 0.1, 0.1]
```

其他独立配置的字段约定：robot（`type`/`plugin`/`args`：串口、波特率、速度缩放、夹爪零位与力矩）；teleoperator（串口、`freq`、夹爪开合、`direction`/`offset`、`keyboard_gripper`）；camera（`keys` 与 `devices`，含 `index_or_path`、宽高、fps、backend）；task（`instruction`）；record（episodes、fps、单条/复位时长、`resume`、`dataset_name`、`auto_inspect`、夹爪命令文件、元数据、质量阈值）；evaluation（`trials`）；logging（`output`）；hub（`offline`、`cache_dir`）；stream（`mode`/`fps`/`quality`/`max_width`/`ingest_token`/`remote`）；remote（`url`/`token`/`timeout_s`/`image_keys`）；teleop（`mode`/`execute`/`step`/`max_delta`）；backend（`train_command`/`record_command`）。

| 参数 | BC | ACT | SmolVLA | π0.5 / GR00T N1.5 |
|---|---|---|---|---|
| 🔴 权重 | 无 | 无 | `models/smolvla_base` | 对应官方权重，待验证 |
| 🔴 语言 | 否 | 否 | 是 | 是 |
| 🔴 动作块 | 1 | 依 checkpoint | 依 checkpoint | 依 checkpoint |
| 🔴 预处理 | 自定义 | 官方 processor | 官方 processor | 官方适配 |
| 🟠 batch / LR / precision | 独立 | 独立 | 独立 | 按显存及官方配置 |
| 🟠 执行步数 | 1 | 依 checkpoint | 按模型验证 | 按模型验证 |
| 🔵 原始数据、任务、安全 | 共用 | 共用 | 共用 | 共用 |

配置校验现状：`loader.validate()` 只检查 `train.steps/batch_size/lr` 与 `config/validation.py` 的跨字段约束（`policy.name`、robot/teleoperator 插件一致性、`camera.devices ↔ camera.keys`、相机 fps 与 `record.fps`、主从串口互斥、safety 维度）；**设备节点存在性与关节反馈属于“要摸硬件”的检查**，放在 `/api/hardware/preflight` 和采集/推理启动前。`snapshot(c)` 把最终配置写到 `logging.output/config.yaml`，`result.json` 再记录该文件的 sha256 与 Python/ilbench 版本。Git commit 与依赖锁尚未纳入结果，见 `docs/TODO.md` 3.3。

### 3.2 插件接口与注册代码

```python
# policies/base.py（当前实现，只有两个抽象方法）
from abc import ABC, abstractmethod

class PolicyPlugin(ABC):
    @abstractmethod
    def train(self, c): ...      # 返回 checkpoint 路径
    @abstractmethod
    def runtime(self, c): ...    # 返回可调用对象，可选提供 reset()

# policies/registry.py（当前实现）
from importlib import import_module
from .base import PolicyPlugin

def load_plugin(c):
    module, name = c.policy.plugin.split(':')
    obj = getattr(import_module(module), name)()
    if not isinstance(obj, PolicyPlugin):
        raise TypeError('invalid plugin')
    return obj
```

插件契约（实际约束，比首版设计更窄但更硬）：

- `plugin` 必须是 `模块:类`，类实例必须 `isinstance(obj, PolicyPlugin)`；训练/推理入口不出现 `if policy == ...`。
- `train(c)` 返回 checkpoint 路径，`runtime(c)` 返回 `predict(observation)`（BC 额外提供 `reset()`）；`inference.py` 会在 `c.inference.execute=true` 时直接报错，本地推理不下发真机动作。
- 原生后端（`policies/native.py`）把配置翻译成 `backend.train_command` 的命令行参数，避免让 YAML 键名直接冒充官方 CLI；`train.extra` 是显式透传口。
- 远端推理走 `policies/remote_client.py`，把网络错误/非 2xx/非法 JSON 统一转成 `ok: false` + 可读 message。

```python
# train.py 核心流程（实际结构）
c = load(argv)
disable(c)                      # 离线开关
require(c, 'train')             # 底模检查，不通过直接拒绝启动
plugin = load_plugin(c)
checkpoint = plugin.train(c)    # 内部自行 snapshot(c)
# 读 metrics.jsonl 汇总 val_mse / best_step，写 result.json
```

### 3.3 数据与推理契约

原始 LeRobotDataset 保存 RGB、关节状态、动作、时间戳、episode、任务文本；固定关节顺序和物理单位。各插件可生成独立派生视图（图像重排、tokenization、embodiment 映射、action horizon），不得覆盖原始数据或改变共享划分。归一化仅使用训练集统计或 checkpoint 明确要求的统计。GR00T 的 embodiment 与 π0.5 的动作空间映射必须验证，不匹配时拒绝部署。

运行时统一接收带时间戳的 observation，返回物理单位的动作。硬件层独立执行限位、速度限制、急停；模型不得绕过安全层。先离线回放、再低速受控真机验证。

`runtime/rollout.py` 是当前唯一的真机闭环入口：读从臂位置与相机帧 → 策略函数（本地插件或远端 HTTP）→ `runtime/safety.py` 裁剪 → `execute=True` 时才下发，且必须同时 `confirm=True`；两种模式都写 `predictions.json`。

### 3.4 切换策略及新增插件

CLI 入口是 `ilbench <command>`（等价 `python -m ilbench.<module>`），覆盖沿用点路径语法：

```bash
ilbench train policy=bc
ilbench train policy=act train.batch_size=16
ilbench train policy=smolvla
ilbench inference policy=act inference.checkpoint=/path/to/checkpoint
ilbench record record.dataset_name=pick_place_v2 dataset.root=null
# 远程推理：先填 remote.url，真机下发还要两个确认
python -m ilbench.remote_inference remote.url=http://192.168.1.20:9000/predict
python -m ilbench.remote_inference remote.url=... inference.execute=true inference.confirm_execute=true
# 以下待插件、环境和权重验证完成后才可执行
ilbench train policy=pi05
ilbench train policy=groot_n15
```

新增策略：实现 `PolicyPlugin.train/runtime`；添加 `configs/policy/<name>.yaml` 及 processor/train/inference/backend 组；必要时补 `models.EXPECTED_PRETRAINED` 的默认目录；验证数据契约、checkpoint 往返、动作反归一化、离线推理与安全门控；通过测试后才允许真机运行。无需修改主训练入口、采集代码或安全控制器。

### 3.5 v1.4/v1.5 的架构变化

| 变化 | 落点 | 设计意图 |
|---|---|---|
| 统一结果模型 | `src/ilbench/result.py`、`GET /api/jobs/{id}/result` | 五类任务都写 `result.json`，前端按 action 渲染结果卡，失败也留结构化原因 |
| 远程推理 | `policies/remote_client.py`、`remote_inference.py`、`/api/inference/remote/*` | 把策略服务放到有 GPU 的另一台机器；`action=remote` 走同一套 runner 与 `rollout()` |
| Web 遥操作会话 | `runtime/teleop_session.py`、`services/teleop_service.py`、`/api/teleop/*`、`configs/teleop/default.yaml` | 进程级单例会话，主臂跟随与键盘步进共用 `_clip`；`execute=false` 默认演练 |
| 文档中心 | `services/docs_service.py`、`/api/docs*` | 只操作 `docs/` 下一层 `.md`，名字白名单、≤512KB、备份后原子替换 |
| 相机绑定 | `config/camera_binding.py`、`services/camera_service.py`、`/api/cameras/*` | 扫描-测试-绑定闭环，写回 YAML 时保留注释并整体复校验 |
| 采集前预检 | `services/preflight_service.py`、`hardware/dm_arm/feedback.py` | 把“摸硬件”的检查从配置校验里分离出来，只读、不下发动作 |
| 配置校验下沉 | `config/validation.py` | 跨字段约束在加载/预览/保存/启动四处共用，避免只在前端拦 |
| 保存两阶段 + 锁 | `config_editor_service.py` | 并发保存只有一个成功，写入失败回滚，不留半套配置 |
| 前端错误与超时 | `api/client.ts`、`stores/studio.ts`、`App.vue` | `AbortController` 超时、统一 `ApiError`、健康轮询与全局 banner |

以下第 4–12 节保留首版采集、训练、推理与评估细节作为实现参考；其中旧路径和直接官方 CLI 示例应由新版插件及配置翻译层接管，具体 CLI 以锁定版本的帮助信息为准。

## 4. 环境搭建

建议 Ubuntu + Conda + NVIDIA CUDA。先根据显卡驱动与官方安装文档确定兼容版本，再锁定 LeRobot commit、PyTorch、CUDA、视频解码依赖。不要混用不同版本的数据集 API。

```bash
conda create -n lerobot python=3.12 -y
conda activate lerobot
pip install -e '.[robot,test,server]'
lerobot-train --help
lerobot-record --help
python -c 'import torch; print(torch.cuda.is_available())'
pip freeze > requirements-lock.txt
```

`pyproject.toml` 的 extras：`robot`（lerobot / torch / pyserial / dynamixel-sdk）、`test`（pytest）、`server`（fastapi / uvicorn）。国内网络慢时加 `-i https://pypi.tuna.tsinghua.edu.cn/simple`。官方命令参数以锁定版本的 `--help` 为准。GPU 建议从 12–24 GB 显存规划，SmolVLA 先做小 batch 冒烟测试；实际显存取决于图像尺寸、模型配置与精度。

## 5. 硬件接入与安全

建议双视角 RGB（固定相机 + 腕部相机）、机械臂、夹爪、主臂或手柄、独立急停。关节数 N、夹爪控制单位、CAN 设备和电机协议由实际设备确定。DM USB-CAN 若采用厂商串口协议，不能假设是 SocketCAN 或 SLCAN。

> 现状对照：本节提到的 `scan.py`/`dm_driver.py` 在实现中合并为 `hardware/dm_arm/`——`can.py`（DM CAN 协议）、`robot.py`（`DMFollower`）、`teleoperator.py`（`DMLeader`）、`check.py`（只读硬件检查）、`params.py`（串口/相机/限位推导）；只读设备枚举在 `hardware/cameras.py` 与 `/api/cameras/scan`，没有单独的“扫描写配置”脚本。

`scan.py` 只做无运动探测，枚举串口、CAN、相机，确认设备身份后保存配置。`dm_driver.py` 复用官方 SDK，负责状态读取和位置控制，不包含模型逻辑。`robot.py` 按选定 LeRobot 版本实现 Robot 接口，包括 `connect`、`disconnect`、`get_observation`、`send_action`、`observation_features`、`action_features`，以及版本要求的标定和配置方法。通过该版本支持的插件机制注册机器人类型，或在自定义入口显式实例化。`teleoperator.py` 输出与机器人一致的关节目标。

配置示意（不是真机可直接使用的参数）：

```yaml
robot:
  type: dm_custom
  transport: vendor_serial_can
  port: /dev/serial/by-id/REPLACE_ME
  can_bitrate: 500000 # 候选值，必须核对设备
  joint_names: []    # 标定后填写，禁止空配置使能
  calibration_file: configs/calibration.json
  control_fps: 30
  action_mode: joint_position_absolute
  units: rad
  limits: {}        # 必须填写每个关节的真实限制
  watchdog_ms: 200  # 候选值，实测验证后确定
```

安全模块必须独立于模型：检查 NaN、维度、关节位置、速度、每步变化量、反馈时效、碰撞风险及通信超时。异常时按设备安全策略停止或保持，不自动重新使能。首次执行采用低速、小范围、人工监督，保持独立物理急停可用。扫描与离线推理默认不使能电机。

## 6. 数据采集

### 6.1 数据契约

统一采用选定版本的 LeRobotDataset（建议 v3），由官方 writer 生成文件与元数据，不手工拼装 Parquet。每一帧对应同一控制周期内的观测和实际下发的专家动作。

| 字段 | 形状/类型 | 含义 |
|---|---|---|
| observation.images.front | H×W×3 RGB | 固定相机 |
| observation.images.wrist | H×W×3 RGB | 腕部相机 |
| observation.state | [D] float32 | 实际关节位置及夹爪状态 |
| action | [D] float32 | 安全检查后实际发送的关节目标 |
| task | string（逻辑字段） | 自然语言指令，由 writer 映射任务索引 |
| timestamp | float | episode 内时间 |
| episode_index / frame_index | int | 轨迹与帧编号 |

D 由机器人自由度和夹爪决定。RGB 存储与模型张量布局不同，转换交给 processor。关节顺序、单位、相机命名和动作语义在训练与推理中必须完全一致。额外记录专家原始动作、时间偏差、故障、成功标签到独立日志；不把未来状态误当当前动作。

### 6.2 采集计划

- 试采 5–10 条，检查视频、关节方向、时间同步与回放。
- 正式采集建议 150 条成功示范，每条约 10–20 秒，目标 30 Hz（以实际硬件吞吐为准）。约 45,000–90,000 帧。
- 随机化物体初始位置、姿态和允许范围内的光照；保留采集批次、操作者与场景编号。
- 每条 episode 独立复位，明确开始和结束；失败示范另存，不混入首轮成功 BC 训练集。
- 建议按 episode 划分 120/15/15 条训练/验证/离线测试，固定随机种子；同一连续轨迹及近重复场景不得跨集合泄漏。泛化场景另外留出。

### 6.3 采集代码职责

`record.py` 不自己写 LeRobot 文件：它校验配置、做串口预检与关节反馈检查、准备夹爪命令文件，然后用 `subprocess` 调 `lerobot-record`（`build_record_args` 负责把 `configs/` 翻译成官方 CLI 参数），结束后 `post_record` 做质量检查并写 `result.json`。首版设计的行内 writer 循环如下，仅作数据契约参考：

```python
# 伪代码：writer 和硬件接口按锁定版本实现
while episode_active:
    obs = robot.get_observation()
    expert_action = teleop.get_action()
    safe_action = safety.validate(expert_action, obs)
    sent_action = robot.send_action(safe_action)
    writer.add_frame(build_frame(obs, sent_action, task))
    rate.sleep()
writer.save_episode()
```

异常 episode 标记无效，不静默补帧。`inspect.py` 检查空帧、重复图像、丢帧、时间戳单调性、关节突变、动作范围和任务标签；`replay.py` 默认只显示轨迹，真机回放需要显式授权及安全检查。`split.py` 使用版本匹配的数据集工具导出独立 train/val/test 数据集，训练统计量只由 train 计算，验证和测试沿用训练归一化。

## 7. 模型训练（首批插件的实现参考）

### 7.1 BC（自定义）

每个视角使用 CNN（例如 ResNet18）提取特征，与关节状态拼接后进入 MLP，输出单步 D 维动作。基线可使用随机初始化视觉编码器；如使用 ImageNet 权重，必须记录预训练来源。

```python
# model.py 核心示意，非完整实现
import torch
from torch import nn
from torchvision.models import resnet18

class BC(nn.Module):
    def __init__(self, state_dim, action_dim, views=2):
        super().__init__()
        self.encoders = nn.ModuleList()
        for _ in range(views):
            net = resnet18(weights=None)
            net.fc = nn.Identity()
            self.encoders.append(net)
        self.head = nn.Sequential(
            nn.Linear(512 * views + state_dim, 256), nn.ReLU(),
            nn.Linear(256, 256), nn.ReLU(), nn.Linear(256, action_dim))

    def forward(self, images, state):
        features = [enc(img) for enc, img in zip(self.encoders, images)]
        return self.head(torch.cat([*features, state], dim=-1))
```

`dataset.py` 从 LeRobotDataset 读取样本；`processor.py` 处理 RGB、resize、状态与动作标准化并保存训练统计量；`train.py` 实现 DataLoader、AdamW、MSE、验证、checkpoint、随机种子及断点恢复。保存模型权重、优化器状态、processor、特征定义和配置。BC 不假定存在官方 `--policy.type=bc`；首版采用独立训练器，之后可注册自定义 LeRobot policy。

### 7.2 ACT（官方）

ACT 预测未来一段动作序列，通过 Transformer 和 CVAE 学习示范中的动作分布。使用官方 trainer，不重写损失与 padding mask。动作块长度和执行步数需要协调，必要时对 temporal ensemble 单独做消融。

```bash
export TRAIN_ID=local/pick_place_train
export TRAIN_ROOT="$PWD/data/processed/train"
lerobot-train \
  --dataset.repo_id="$TRAIN_ID" --dataset.root="$TRAIN_ROOT" \
  --policy.type=act --policy.device=cuda \
  --policy.repo_id=local/act_pick_place --policy.push_to_hub=false \
  --output_dir=var/outputs/train/act/seed42 --job_name=act_seed42 \
  --batch_size=16 --steps=50000 --seed=42 --wandb.enable=false
```

### 7.3 SmolVLA（官方）

使用 `lerobot/smolvla_base` 微调，保留自然语言指令。模型使用视觉语言编码与动作专家，采用 flow matching 动作学习。相机名称和数量可能需要按预训练配置进行映射，检查 checkpoint 的输入特征、状态/动作维度和 processor；禁止仅为了匹配形状而随意交换相机。

```bash
lerobot-train \
  --dataset.repo_id="$TRAIN_ID" --dataset.root="$TRAIN_ROOT" \
  --policy.path=lerobot/smolvla_base --policy.device=cuda \
  --policy.repo_id=local/smolvla_pick_place --policy.push_to_hub=false \
  --output_dir=var/outputs/train/smolvla/seed42 --job_name=smolvla_seed42 \
  --batch_size=8 --steps=50000 --seed=42 --wandb.enable=false
```

上述命令为待版本验证的模板，未在用户环境执行。若显存不足，降低 batch；梯度累积、混合精度、冻结模块等选项以该版本实际支持为准。

### 7.4 初始超参数

| 参数 | BC | ACT | SmolVLA |
|---|---:|---:|---:|
| Batch size | 32 | 16 | 8 |
| 更新步数 | 50k | 50k | 50k |
| 学习率 | 3e-4 | 官方默认起步 | 官方微调默认起步 |
| 动作块长度 | 1 | 50（候选） | 50（候选，优先保持预训练配置） |
| 执行步数 | 1 | 10（候选） | 10（候选） |
| 随机种子 | 42/43/44 | 42/43/44 | 42/43/44 |

先运行 100–500 steps 验证训练、保存、加载与推理，再正式训练。不同 batch 下相同步数并不等于相同数据曝光量或计算预算，报告训练样本数、GPU 时间，必要时增加等数据曝光对照。验证集选择 checkpoint；离线测试集仅用于最终报告。官方 trainer 的独立验证功能因版本而异，若不支持，则在保存的 checkpoint 上运行自定义离线验证脚本，不假设存在通用 val CLI。

## 8. 推理与部署（实现参考）

`runtime.py` 定义统一接口：`load(checkpoint)`、`reset()`、`predict(observation, task)`。BC 加载自定义权重与统计量；ACT/SmolVLA 加载官方 checkpoint 及对应 pre/post processor，使用 `select_action` 或版本对应接口。官方策略内部若已有动作队列，不再重复缓存动作块。

> 现状对照：统一运行时就是插件 `runtime(c)` 返回的 `predict(observation)`（可选 `reset()`）；真机部署由 `runtime/rollout.py` 承担（读从臂位置与相机帧 → 策略函数 → `safety` 裁剪 → `execute`/`confirm` 都成立才下发），`result.json` 与 `predictions.json` 由它写出。

```python
# inference.py 伪代码
policy.reset()
while not stop_requested():
    obs = robot.get_observation()
    with torch.inference_mode():
        action = policy.predict(obs, task)
    command = safety.validate(action, obs)
    robot.send_action(command)
    rate.sleep()
```

每个 episode 重置模型队列和机器人状态。推理使用训练时相同的图像、状态、归一化和动作反归一化；模型输出必须转换为真实关节单位后才进入安全模块。同步推理若无法满足控制周期，先测量延迟并调整频率；异步动作块推理作为后续优化，需防止陈旧动作和队列超时。

实施顺序：离线样本预测 → 不下发动作的在线观测测试 → 低速单步执行 → 短轨迹 → 完整任务。官方策略也可使用 `lerobot-record --policy.path=<checkpoint>` 录制评估轨迹，前提是自定义机器人已正确注册并通过安全验证。

计划中的统一命令（首版设计）；**当前实际命令**见下方「现状对照」：

```bash
python -m ilbench.hardware.scan --config configs/robot/dm.yaml
python -m ilbench.data.record --task pick_place --episodes 150
python -m ilbench.data.inspect --dataset data/raw/pick_place
python -m ilbench.data.split --seed 42
python -m ilbench.train --policy bc --seed 42
python -m ilbench.train --policy act --seed 42
python -m ilbench.train --policy smolvla --seed 42
python -m ilbench.inference --policy act --checkpoint PATH --dry-run
python -m ilbench.evaluate --policy act --checkpoint PATH --episodes 30 --execute
```

现状对照（v1.5.0，全部走 `configs/` 而不是命令行 flag）：

| 目的 | 实际命令 |
|---|---|
| 硬件只读检查 | `ilbench hardware-check --side all` |
| 标定 | `ilbench calibrate --side follower` / `--side leader` |
| 遥操作（CLI 直连） | `ilbench teleop` |
| 复位 | `ilbench reset --speed 0.2` |
| 采集 | `ilbench record`（或 `ilbench record record.dataset_name=...`） |
| 数据集检查 | `ilbench inspect`，或 `python -m ilbench.data.inspect` |
| 训练 | `ilbench train policy=act` |
| 本地推理 | `ilbench inference policy=act inference.checkpoint=...` |
| 远程推理 | `python -m ilbench.remote_inference remote.url=...` |
| 评估 | `ilbench evaluate var/trials/xxx.json` |
| 夹爪 | `ilbench gripper open`（open / close / toggle） |
| 工作台 | `ilbench-studio` |

## 9. 实验评估

固定任务时限、机器人、控制频率、相机、起始条件与成功标准。建议每个模型种子在相同的 30 个预定义初始场景上测试，另外设置 20 个未见位置或光照的泛化场景；执行顺序随机化，避免电机温度和场景变化偏差。成功定义为物体完整进入目标区域且稳定停留至少 2 秒（候选标准）。人工干预、安全停止与超时计为失败并记录原因。

| 指标 | 计算方式 |
|---|---|
| 成功率 | 成功 episode / 总尝试次数 |
| 完成时间 | 成功 episode 的平均时间，同时报告超时数 |
| 动作误差 | 离线测试集反归一化后的 MAE / RMSE |
| 推理延迟 | 端到端 P50/P95，区分动作块生成与单步取出 |
| 控制频率 | 实际下发动作数 / 时间 |
| 资源开销 | 峰值显存、训练 GPU 小时、参数量 |
| 安全指标 | 限位拒绝、急停、超时、人工干预次数 |

动作误差不能替代真机成功率，且三种模型训练损失的数值不可直接横向比较。报告各随机种子结果、均值和不确定性（如按场景/种子分组 bootstrap）。

输出 `episodes.csv`（policy, seed, scene_id, success, duration_s, failure_reason, latency_ms）、`summary.json`、成功率图、延迟图和评估视频。训练日志记录数据集版本、split hash、Git commit、依赖、超参数、权重来源及 GPU 型号。

## 10. 开发顺序与验收

| 阶段 | 任务 | 验收条件 |
|---|---|---|
| P0 | 环境与硬件 | 扫描、标定、急停、反馈读取通过 |
| P1 | 遥操作和采集 | 10 条试采可读取，时间同步与回放通过 |
| P2 | 数据处理 | 固定划分，无泄漏，统计量可复现 |
| P3 | BC | 小数据过拟合测试、checkpoint 重载、离线推理通过 |
| P4 | ACT | 官方训练冒烟测试、动作块推理通过 |
| P5 | SmolVLA | 权重加载、语言和相机映射、微调通过 |
| P6 | 真机部署 | 三策略统一接口、安全故障注入测试通过 |
| P7 | 科研评估 | 固定场景对照实验及报告可复现 |

优先完成 P0–P3，再扩展 ACT 和 SmolVLA。硬件未通过安全验收前不得进入真机模型控制。

## 11. 已确认与待确认事项

已确认（对应 `configs/` 默认组）：

- 机械臂：DM 单从臂（USB-CAN 串口协议，`configs/robot/dm_follower.yaml`）+ Dynamixel 主臂（`configs/teleoperator/dm_leader.yaml`），7 维动作 = 6 关节 + 夹爪。
- 遥操作：主臂跟随（`ilbench teleop` 或 Web 遥操作会话）与键盘步进（Web 会话，步长取 `teleop.step`）；相机为 OpenCV UVC 设备。
- 数据与产物：`data/recordings/<名称>`、`var/jobs/<id>/output`、`models/`。

待确认：

- GPU 型号、显存、CUDA 版本与 LeRobot 版本锁。
- 最终任务、物体、场景范围及成功判定标准。
- 各原生模型的实际可持续控制频率与动作块执行步数。

第 4–12 节中出现的候选硬件参数、超参数与命令是首版设计参考，实际值以当前 `configs/` 与目标环境实测为准。

## 12. 官方参考

- LeRobot: https://github.com/huggingface/lerobot
- Documentation: https://huggingface.co/docs/lerobot/index
- Imitation learning: https://huggingface.co/docs/lerobot/il_robots
- SmolVLA base checkpoint: https://huggingface.co/lerobot/smolvla_base
- SmolVLA paper: https://arxiv.org/abs/2506.01844
- ACT paper: https://arxiv.org/abs/2304.13705

### DM 机械臂控制边界

- `hardware/dm_arm/homing.py` 提供 `validate_hold_config`、`HoldControl.capture/step/cancel_return` 和 `disable/verify_disconnect`。保持、六轴回零、到位判定和失能核验由环境准备、采集和复位工具共用。参数源为 `configs/homing/default.yaml`，由 teleop 组合进原有命名空间。
- `following.py` 实现绝对跟随和逐帧限幅，`motion_safety.py` 校验读数和主从映射，`diagnostics.py` 执行只读检查。采集适配器负责 LeRobot 帧序，遥操作会话负责控制线程。
- `server/services/arm_settings.py` 统一参数版本和保存校验。HTTP 层只向当前设备持有者提交命令。采集使用阶段 token，遥操作使用会话时间和回零轮次。取消后重新读取反馈并保持，旧确认失效。失能优先，不能通过取消恢复跟随。
