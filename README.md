# Robot Learning Studio

本地机器人模仿学习工作台。基于 LeRobot 数据集与策略后端，提供 BC、ACT、SmolVLA、π0.5、GR00T N1.5 插件入口，以及 FastAPI 服务和 Vue 前端。当前版本 **v1.8.2**。

## v1.8.2 遥操作修复 · 2026-12-18

- Web 与 CLI 统一为六轴绝对跟随，默认 50 Hz。调整快速运动时的追赶距离，保留单帧变化和机械行程限制。启动时从臂会主动对齐，请先核对两臂姿态。
- 主臂读取增加有限重试和超时处理。Web 支持解除跟随并保持当前位置，现场确认后可让六轴回零再失能。
- 六轴共用启动越界容差，默认 0.03 rad，在配置中心编辑 `teleop.startup_tolerance_rad`。保持与回零沿用独立的 0.02 rad 反馈容差。

详见[本轮修复与现场验证](docs/TODO.md#teleop-182)和[遥操作说明](docs/USAGE.md)。

## 能力概览

| 模块 | 能力 |
|---|---|
| 配置 | PyYAML 分组组合（`configs/config.yaml` + 各配置组），`policy=` 联动 processor/train/inference/backend，点路径覆盖、跨字段校验、`snapshot()` 快照 |
| 采集 | DM 从臂 + Dynamixel 主臂遥操作采集；`record.dataset_name` 输出目录名；启动前 `/api/hardware/preflight`（串口、相机节点、关节反馈）；夹爪命令文件；采集后自动质量检查与划分 |
| 相机 | 扫描 `/dev/video*`、单帧测试、绑定/解绑写回 `configs/camera/<组>.yaml`（保留注释、备份、原子替换），绑定后预览即时刷新 |
| 数据 | 质量报告 `quality.json`、划分 `split.json`、清单 `manifest.json`（含 fingerprint、操作者/场景/备注） |
| 训练 | BC 独立训练器 + ACT/SmolVLA/π0.5/GR00T 原生后端；底模自动检测、「自动检测并保存」写回 `policy.pretrained` |
| 推理 | 本地离线回放（MSE/延迟）、本地模型和远程 HTTP 模型实时推理，均支持只读演练与真机双重确认 |
| 评估与记录 | 外部 trials JSON 成功率统计；五类任务统一 `result.json`；SSE 实时日志、指标图表、夹爪控制、批量删除运行记录 |
| 环境准备 | 运行时诊断、文档阅读/编辑、快捷命令点击复制、主臂/键盘遥操作会话 |
| 服务 | FastAPI 52 个 HTTP + 1 个 WebSocket 接口，Vue 3 前端 9 个页面 |

## 快速开始

```bash
conda activate lerobot
pip install -e '.[robot,test,server]'
PYTHONPATH=src pytest -q
ilbench-studio
```

打开 <http://127.0.0.1:8765> 。API 文档在 <http://127.0.0.1:8765/docs> 。

国内网络直连 PyPI 较慢或超时，改用清华源安装（与上面等价）：

```bash
pip install -e '.[robot,test,server]' -i https://pypi.tuna.tsinghua.edu.cn/simple
```

需要长期生效可写入 pip 配置，之后直接跑原命令即可：

```bash
pip config set global.index-url https://pypi.tuna.tsinghua.edu.cn/simple
```

前端开发：

```bash
cd web
npm install
npm run dev
```

生产构建后 `ilbench-studio` 会托管 `web/dist`。

`web/dist` 是静态产物，服务启动时不会自动重新构建。拉取新代码后必须先 `cd web && npm ci && npm run build`，否则界面仍是上一次构建的版本。界面右上角的版本号来自 `web/package.json`，后端 `GET /api/version` 返回 `src/ilbench/__init__.py` 的版本；两者不一致时版本号会标红提示。

服务默认只监听本机。运行记录、训练输出和模型缓存分别写入 `var/jobs`、`var/outputs`、`models`，均不进入版本库。

## DM 机械臂

默认配置为 DM 单从臂 + Dynamixel 主臂。首次接臂按顺序执行：

```bash
ilbench hardware-check --side all
ilbench calibrate --side follower
ilbench calibrate --side leader
ilbench teleop
ilbench reset --speed 0.2
ilbench record
ilbench gripper open   # 录制期间控制夹爪：open / close / toggle
```

串口、相机、夹爪零位统一在 `configs/robot/dm_follower.yaml`、`configs/teleoperator/dm_leader.yaml`、`configs/camera/dm_arm.yaml` 配置；动作限位在 `configs/safety/dm_arm.yaml`，由从臂驱动强制执行。采集时长、续录、输出目录名、夹爪命令文件和自动检查在 `configs/record/default.yaml`。采集结束后自动生成 `quality.json`、`split.json` 和 `manifest.json`。切换通用设备使用 `robot=default teleoperator=default camera=dual`。

只读诊断脚本（手动执行，pytest 不收集）在 `tests/hardware/`：

```bash
PYTHONPATH=src python tests/hardware/leader_probe.py --seconds 5
PYTHONPATH=src python tests/hardware/follower_probe.py --seconds 3
PYTHONPATH=src python tests/hardware/teleop_probe.py --execute --yes --seconds 10
```

先在「环境准备 → 遥操作」点击「只读检查连接」。主臂模式分别检查两条总线，键盘模式只查从臂。演练不打开串口，不能替代连接检查。真机启动会使能从臂并执行夹爪回零。Web 主臂和自定义模式使用六轴绝对跟随，启动时会主动对齐主臂，支持解除跟随并保持当前位置。保持期间电机仍使能，六轴回零需单独确认，详见 [操作说明](docs/USAGE.md)。

Web 侧对应「环境准备」页的「测试主臂 / 测试从臂 / 遥操作」快捷命令（点击复制），以及遥操作面板（主臂跟随 / 主臂加键盘夹爪 / 键盘步进，默认演练）。

## 视频流

不使用 rerun。采集页内置轻量 MJPEG 预览，直接读取 `camera.devices`，最后一路预览关闭后释放相机。配置在 `configs/stream/default.yaml`：

- `mode: local`：工作台打开本机相机；`mode: push`：只接收外部推流
- `fps`、`quality`、`max_width`：预览帧率、JPEG 质量和最大宽度
- `ingest_token`：外部推流的可选校验令牌
- `remote.push_url`：向外转发帧的接口，协议与 `/api/stream/{camera}/frames` 一致

外部或跨机器推帧：

```bash
curl -X POST -H 'Content-Type: image/jpeg' --data-binary @frame.jpg \
  http://127.0.0.1:8765/api/stream/USB%20Camera/frames
```

开始采集前工作台会主动停止预览并释放相机；需要时可用 `mode: push` 由采集端推流。接口细节见 [API 文档](docs/API.md)。

## 目录

```text
RobotWorkStation/
├── AGENTS.md                     # 项目负责人职责与总览流程
├── pyproject.toml                # 包元数据与版本号（三处一致之一）
├── configs/                      # 全部可变参数，按组拆分
│   ├── config.yaml               # 只放 defaults 组选择与 seed
│   ├── robot/                    # dm_follower.yaml、default.yaml：从臂 type/plugin/args
│   ├── teleoperator/             # dm_leader.yaml、default.yaml：主臂串口、夹爪、方向
│   ├── camera/                   # dm_arm.yaml、dual.yaml：keys 与 devices（opencv 设备）
│   ├── teleop/                   # default.yaml：Web 遥操作 mode/step/max_delta
│   ├── safety/                   # dm_arm.yaml、default.yaml：lower/upper/max_delta（7 维）
│   ├── task/ record/ dataset/    # 指令；采集参数；数据集 root 与划分
│   ├── evaluation/ logging/ hub/ # trials；输出根目录；离线开关与模型缓存
│   ├── stream/ remote/           # MJPEG 预览/推流；远程推理 url/token/timeout_s
│   └── policy/ processor/ train/ inference/ backend/   # 由 policy/*.yaml 的 defaults 联动
├── docs/                         # DESIGN / USAGE / STUDIO / API / MODELS / TODO / HANDOFF
├── src/ilbench/
│   ├── __init__.py               # __version__（与 pyproject、web/package.json 一致）
│   ├── paths.py                  # 项目根、配置、var 目录解析（ILBENCH_HOME 优先）
│   ├── hub.py                    # 离线环境变量与本地路径解析
│   ├── result.py                 # 五类任务统一的 result.json 契约
│   ├── config/                   # 配置层
│   │   ├── loader.py             #   分组组合、点路径覆盖、validate
│   │   ├── validation.py         #   跨字段校验（相机键、fps、串口互斥、safety 维度）
│   │   ├── source.py             #   保留注释的 YAML 解析与 patch
│   │   ├── camera_binding.py     #   相机绑定/解绑写回 camera 组
│   │   └── snapshot.py           #   最终配置落盘
│   ├── data/                     # 数据层
│   │   ├── dataset.py            #   LeRobotDataset 读取与划分
│   │   ├── inspect.py            #   检查入口，产出 quality/manifest/split
│   │   ├── quality.py            #   质量规则与 meta 指纹
│   │   └── record.py             #   采集入口：校验、预检、关节反馈、lerobot-record
│   ├── policies/                 # 策略插件
│   │   ├── base.py registry.py   #   插件协议与加载
│   │   ├── native.py             #   原生后端命令构造
│   │   ├── bc/                   #   自定义 BC：model/trainer/runtime/plugin
│   │   ├── act.py smolvla.py pi05.py groot_n15.py
│   │   └── remote_client.py      #   远端策略服务 HTTP 客户端
│   ├── hardware/
│   │   ├── cameras.py            # 相机只读枚举与单帧抓取
│   │   └── dm_arm/               # DM 从臂/Dynamixel 主臂
│   │       ├── can.py            #   DM CAN 协议最小实现
│   │       ├── robot.py teleoperator.py   #   LeRobot 设备实现
│   │       ├── calibration.py reset.py gripper.py teleop.py check.py
│   │       ├── feedback.py       #   只读关节反馈检查
│   │       └── params.py units.py config.py runtime.py  # 参数推导、限位、设备配置
│   ├── runtime/
│   │   ├── safety.py             # 限位/步长校验
│   │   ├── rollout.py            # 真机闭环（dry-run 默认）
│   │   └── teleop_session.py     # Web 遥操作会话（主臂跟随 / 键盘步进）
│   ├── stream/                   # service.py 预览与推流、source.py 采集、frames.py 帧总线、remote.py 转发
│   ├── server/
│   │   ├── app.py deps.py runtime_info.py
│   │   ├── api/                  # routes_*.py 路由层 + schemas*.py 请求模型
│   │   ├── services/             # config/config_editor/camera/preflight/model/docs/teleop/job
│   │   └── jobs/                 # runner.py 子进程、store.py job.json、logs.py 增量日志
│   ├── cli/main.py               # ilbench <command> 分发
│   └── train.py inference.py remote_inference.py evaluate.py models.py
├── tests/
│   ├── server/                   # 服务端 TestClient 测试
│   └── hardware/                 # 手动诊断脚本（文件名不带 test_，pytest 不收集）
├── var/                          # 运行时产物（gitignore）：jobs/、outputs/、config-backups/
└── web/
    └── src/
        ├── api/                  # client.ts + 各域模块 + types/
        ├── composables/          # useExperiment、useConfigEditor、useToast
        ├── lib/                  # config.ts 字段表单、format.ts 格式化
        ├── stores/studio.ts      # 全局策略/配置/任务状态与健康轮询
        ├── views/                # 9 个页面
        └── components/           # 通用组件与业务面板
```

关键文件与改动注意事项：

| 文件 | 职责 | 改它时要考虑什么 |
|---|---|---|
| `configs/config.yaml` | `defaults` 组选择与 `seed` | 加组要同时建 `configs/<组>/<名>.yaml` |
| `configs/policy/<name>.yaml` | 策略入口，`defaults` 联动 processor/train/inference/backend | 改联动会同时影响 CLI 与网页 |
| `src/ilbench/config/validation.py` | 纯结构跨字段校验 | 新约束加在这里，不要开串口/相机 |
| `src/ilbench/config/loader.py` | 分组组合、点路径覆盖 | 覆盖值走 `yaml.safe_load`，未知键直接报错 |
| `src/ilbench/data/record.py` | 采集流程 | 输出目录只有 `record.dataset_name` 与 `dataset.root` 两个来源，互斥 |
| `src/ilbench/hardware/dm_arm/params.py` | 串口/相机/限位参数推导 | 固定机械限位集中在此，注明来源 |
| `src/ilbench/runtime/rollout.py` | 真机闭环与安全裁剪 | 任何下发路径都要过 safety，`execute` 默认 false |
| `src/ilbench/server/services/job_service.py` | 任务全生命周期 | action→模块表 `MODULES`、启动前只读校验 |
| `src/ilbench/server/app.py` | 中间件、异常映射、路由注册、静态托管 | 新增 router 要在这里 include |
| `src/ilbench/result.py` | `result.json` 契约 | 五类任务共用，改字段要同步 API 文档和前端 |
| `web/src/stores/studio.ts` | 前端全局状态 | 页面只编排，逻辑放 `lib/`、`composables/`、`stores/` |
| `web/src/api/client.ts` | 请求封装、超时、统一错误 | 不要绕过它直接 `fetch`，否则丢失错误提示 |

## 文档

- [开发约定](docs/DEVELOPMENT.md)
- [交接说明](docs/HANDOFF.md)
- [设计说明](docs/DESIGN.md)
- [模型下载与使用教程](docs/MODELS.md)
- [使用说明](docs/USAGE.md)
- [服务端说明](docs/STUDIO.md)
- [API 接口](docs/API.md)
- [待办清单](docs/TODO.md)

## 说明

本工程默认离线运行：不自动从 Hugging Face Hub 下载模型或数据集，也不上传。默认硬件配置为 DM 单从臂 + Dynamixel 主臂，串口和相机在 `configs/robot/dm_follower.yaml`、`configs/teleoperator/dm_leader.yaml`、`configs/camera/dm_arm.yaml` 中统一管理；切回通用设备使用 `robot=default teleoperator=default camera=dual`。远程推理只把观测发给[独立 GPU 策略服务](docs/USAGE.md#6-远程推理)，`remote.url` 需显式填写，Web 真机下发要求 `confirm=true`，本地另需 `local_mode=execute`，远程另需 `execute_remote=true`，CLI 要求 `inference.execute=true` 与 `inference.confirm_execute=true`。原生模型兼容性、真实数据集和 GPU 仍需在目标环境验证。
