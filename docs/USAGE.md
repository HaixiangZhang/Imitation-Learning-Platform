# Robot Learning Studio v1.5.1 使用说明

本文依据当前源码编写，区分已实现功能和待开发功能。默认接入 DM 单从臂 + Dynamixel 主臂；其他硬件通过切换 `robot`、`teleoperator` 配置组接入，真机在线控制仍以显式 opt-in 为前提。页面与接口细节见 [STUDIO.md](STUDIO.md)、[API.md](API.md)。

## 1. 安装与检查

解压源码，在项目根目录执行：

```bash
conda create -n lerobot python=3.12 -y
conda activate lerobot
pip install -e '.[robot,test,server]'
PYTHONPATH=src pytest -q          # 当前 319 passed
lerobot-record --help
lerobot-train --help
python -c 'import torch; print(torch.cuda.is_available())'
pip freeze > requirements-lock.txt
```

`PYTHONPATH=src` 必须带：`pyproject.toml` 没有配 pytest 段，否则会 import 不到 `ilbench`。

当前依赖未锁定 LeRobot 版本；安装成功不代表所有策略兼容。先验证目标版本 CLI、模型依赖及 processor API，再锁定环境。不同模型可使用独立环境。

## 2. 配置中心

无需固定工作目录：路径由 `src/ilbench/paths.py` 解析，优先 `ILBENCH_HOME`，其次向上查找 `pyproject.toml` 与 `configs/config.yaml`。配置加载器是 `src/ilbench/config/loader.py` 的 PyYAML 实现（不是 Hydra），`defaults` 由 loader 自己展开。`policy=act` 联动选择 policy、processor、train、inference、backend 配置。点路径覆盖已有键；`+train.extra.some_key=value` 添加后端参数。也可使用 `ilbench train ...`、`ilbench inference ...` 等命令。

Web 配置中心直接编辑 `configs/` 源文件：左侧参数树点击后自动打开对应 YAML 并定位行号，右侧编辑器保留注释；保存前校验组合结果、检查 hash 冲突、展示共享文件影响范围，并备份到 `var/config-backups/`。命令行覆盖仍只作用于单次运行。

| 配置组 | 内容 | 标记 |
|---|---|---|
| config.yaml | 默认组选择、seed | POLICY/TUNE |
| robot, teleoperator | LeRobot 已注册设备及 args | SHARED |
| camera | 图像 keys 与采集相机 devices | SHARED |
| teleop | Web 遥操作 mode、rate_hz、max_delta | SHARED |
| task, record | 指令、采集频率、轨迹数、时长、续录、输出目录名、自动检查 | SHARED |
| dataset | repo_id、root、划分 | SHARED |
| policy | 插件、预训练权重 | POLICY |
| processor | 预处理配置（仅 BC 使用 image_size） | POLICY |
| train | batch_size、steps、lr、device、resume、checkpoint_every | TUNE |
| inference | checkpoint、device、split、max_steps、execute | POLICY/TUNE |
| backend | 原生训练/采集命令 | POLICY |
| stream, remote | MJPEG 预览与推流；远程推理地址与超时 | SHARED |
| evaluation, safety, logging, hub | 评估、安全限位、输出路径、离线开关 | SHARED |

注意 processor/image_size 当前只对 BC 生效；原生模型读取 checkpoint 里的 processor。`safety` 组会下发到 DM 从臂驱动，超出限位或单步变化过大的动作会被拒绝；限位仍需按实际机械臂核对。跨字段约束（`camera.keys ↔ devices`、相机 fps 与 `record.fps`、主从串口互斥、safety 维度）在 `src/ilbench/config/validation.py` 里统一校验，加载、预览、保存、启动都会执行。

## 3. 数据准备

已有 LeRobotDataset 可直接使用；修改 configs/dataset/default.yaml：

```yaml
repo_id: local/pick_place
root: /absolute/path/to/dataset
train_fraction: 0.8
val_fraction: 0.1
split_file: null
```

如需采集，先确认 `configs/robot/dm_follower.yaml`、`configs/teleoperator/dm_leader.yaml` 的串口和参数，以及 `configs/camera/dm_arm.yaml` 的相机设备。相机参数统一放在 `camera.devices`，`camera.keys` 必须与设备名对应；`record.fps` 必须等于相机 fps。`configs/record/default.yaml` 控制单条时长、复位时长、续录、夹爪命令文件和自动检查阈值；`configs/safety/dm_arm.yaml` 的限位会下发到从臂驱动，超出范围的动作会被拒绝。配置 task 指令及 record.fps、record.episodes 后执行：

```bash
ilbench hardware-check --side all
ilbench calibrate --side follower
ilbench calibrate --side leader
ilbench teleop
ilbench reset --speed 0.2
ilbench record
```

`episode_time_s` / `reset_time_s` 直接映射到 `lerobot-record` 的录制与复位时长。`dataset.root` 已有数据时，新采集会报错；续录需设置 `record.resume=true`。采集期间主臂键盘夹爪被关闭，改用命令文件控制：

```bash
ilbench gripper open     # 或 close / toggle
```

Web 工作台在运行记录页提供同样的夹爪按钮。采集结束后 `record.auto_inspect=true` 会自动生成 `quality.json`、`split.json` 和 `manifest.json`；质量检查不通过时进程返回非零，便于发现坏 episode。

### 3.1 数据集输出目录名（record.dataset_name）

采集页的「数据集文件名」对应 `record.dataset_name`：只填目录名，采集写入项目根下的 `data/recordings/<名称>`。

```yaml
# configs/record/default.yaml
dataset_name: pick_place_v2   # 采集写入 data/recordings/pick_place_v2
```

```bash
ilbench record record.dataset_name=pick_place_v2 dataset.root=null
```

- 名称只允许 `[A-Za-z0-9._-]`，长度 1–64，不能含 `/`、`\`、`..`、空格或中文；非法名称在启动采集前报错。
- 与 `dataset.root` 互斥：两者同时设置会直接报错，必须二选一。采集页在填了数据集文件名时会自动清空「本地路径」输入框，避免提交一个必然失败的组合。
- 留空时行为与改动前完全一致，仍然只用 `dataset.root`。训练、推理、inspect 命令读的是 `dataset.root`，复用这批数据时把它指向同一目录。
- 采集结束后的 `quality.json`、`manifest.json`、`result.json` 记录的是实际写入目录（`record_root()` 推导），不会出现两套根目录。

切回通用设备：

```bash
ilbench record robot=default teleoperator=default camera=dual
```

先试采 5–10 条，检查视频、动作单位、状态维度、时间同步、任务标签和成功轨迹，再正式采集。BC 需要 observation.state、action 和 camera.keys 对应的 CHW 图像。VLA 还需语言任务及模型所需字段。inspect 会检查 fps、相机 feature、episode 帧数、NaN/Inf、动作范围和视频文件，并给出 meta 指纹与每段 episode 的帧数。

```bash
python -m ilbench.data.inspect logging.output=var/outputs/splits
```

保存 split.json；所有策略和随机种子复用它。不要重新划分或在训练中使用测试集。当前清单校验 episode ID 覆盖及重叠；数据版本用 `manifest.json` 中的 `dataset.fingerprint`（meta 目录哈希）固定。默认 80/10/10，150 条约为 120/15/15。

## 4. 训练

先用真实小数据做 BC CPU 冒烟测试：

```bash
python -m ilbench.train policy=bc train.steps=100 train.batch_size=4 train.device=cpu dataset.split_file=var/outputs/splits/split.json logging.output=var/outputs/bc_smoke
```

正式训练：

```bash
python -m ilbench.train policy=bc dataset.split_file=var/outputs/splits/split.json logging.output=var/outputs/bc
python -m ilbench.train policy=act dataset.split_file=var/outputs/splits/split.json logging.output=var/outputs/act
python -m ilbench.train policy=smolvla dataset.split_file=var/outputs/splits/split.json logging.output=var/outputs/smolvla
```

BC 默认 50000 步、batch 8、lr 0.0001、CUDA；仅为初始参数。ACT/SmolVLA 原生后端传入 train episode 列表、batch、steps、optimizer.lr、device、seed 等，实际 CLI 参数须验证。SmolVLA 默认底模为本地目录 `models/smolvla_base`（离线模式不会自动下载，见 [MODELS.md](MODELS.md)）。pi05/groot_n15 仅通用适配，未验收，不应直接用于正式实验。

需要底模的策略在工作台「模型训练」页有两条捷径：`GET /api/models/scan?policy=` 扫描 `models/` 并把建议路径自动填进「底模路径」；点「自动检测并保存」调用 `POST /api/models/apply`，通过配置中心写回 `configs/policy/<policy>.yaml` 的 `pretrained`（保留注释、备份、整体校验）。训练启动前 `models.require(c, 'train')` 会再查一次，底模不完整直接拒绝运行。

BC 产物：config.yaml、split.json、bc.pt、metrics.jsonl。bc.pt 为最新权重而非最佳验证权重。每次保存记录 val_mse。原生训练输出在 logging.output/native 下；实际 checkpoint 目录由 LeRobot 决定。

BC 续训示例（steps 是总目标步数）：

```bash
python -m ilbench.train policy=bc train.resume=var/outputs/bc/bc.pt train.steps=60000 dataset.split_file=var/outputs/splits/split.json logging.output=var/outputs/bc_resume
```

恢复模型、优化器和步数，不保证逐位确定性；优化器恢复可能覆盖新 lr。原生 resume 当前明确不支持，须使用官方接口。

## 5. 离线推理

```bash
python -m ilbench.inference policy=bc inference.checkpoint=var/outputs/bc/bc.pt inference.device=cpu inference.max_steps=100000 dataset.split_file=var/outputs/splits/split.json logging.output=var/outputs/bc_test
```

原生策略使用相同命令，替换 policy 与实际 pretrained_model 路径，必要时设置 inference.device=cuda。原生 processor 与 select_action 尚未实际验证；按 episode reset。默认 split=test、max_steps=300，正式评估必须覆盖全部测试帧（100000 仅示例，按数据量调整）。输出 predictions.json，含 episode、index、action、target、mse、latency_ms。终端输出均值。检查帧数及动作形状。延迟包含当前调用过程，不代表完整机器人控制延迟；GPU 基准需额外规范同步与预热。本地推理**不支持真机下发**：`inference.execute=true` 会直接报错并提示改用远程推理（见第 6 节）。

## 6. 远程推理

策略跑在另一台有 GPU 的机器上时，用远程推理：本机读观测 → HTTP 远端策略服务 → 安全裁剪 → 可选真机下发。

```yaml
# configs/remote/default.yaml
url: http://192.168.1.20:9000/predict
token: ""            # 可空
timeout_s: 10.0
image_keys: []       # 留空表示发送 camera.keys 里的全部相机
```

远端协议：`POST <url>` 收到 `{"observations": {"state": [...], "images": {"observation.images.*": "<base64 jpeg>"}}}`，返回 `{"action": [...]}`（长度 7，有限数值）。

```bash
# dry-run：只记录动作，不下发
python -m ilbench.remote_inference remote.url=http://192.168.1.20:9000/predict inference.max_steps=50

# 真机下发：两个确认都要显式打开，缺一启动即报错
python -m ilbench.remote_inference \
  remote.url=http://192.168.1.20:9000/predict \
  inference.execute=true inference.confirm_execute=true inference.max_steps=50
```

工作台「模型推理」页切到「远程推理」后可先点「连通性测试」（`POST /api/inference/remote/ping`，按 `<url>/health` 探测）和「单帧预测」（`POST /api/inference/remote/predict`，确认后只读采集真实关节和图像并发给远端，不驱动机械臂），确认无误再用 `action=remote` 启动任务。`remote.url` 未配置、或 `execute=true` 但缺 `confirm_execute=true` 都会在启动前被拒绝。产物与本地推理一致：`predictions.json` + `result.json`。

## 7. 遥操作（主臂 / 键盘）

两种入口，互不替代：

**CLI 直连（不经过服务）**

```bash
ilbench teleop --freq 100        # 主臂带动从臂，Ctrl+C 退出
```

启动前做串口预检，动作超限会被驱动拒绝并保持上一个安全目标，退出时断开主从臂。这条命令**会驱动真实机械臂**，执行前确认急停可用。

**Web 遥操作会话（环境准备页）**

- 模式：`leader`（主臂跟随，`teleop.rate_hz` 频率的后台线程）/ `keyboard`（键盘步进）。
- 必须勾选「我已确认现场安全、急停可用」；`演练` 默认勾选，表示不开串口、不下发电机指令。
- 取消演练（真机执行）需要再点一次「确认要驱动真实机械臂」。
- `keyboard` 模式下面板聚焦时可用快捷键，每步增量来自 `configs/teleop/default.yaml` 的 `teleop.step`（默认 0.02），由 `/api/teleop/status` 的 `step` 下发给前端：

| 关节 | 快捷键 | 关节 | 快捷键 |
|---|---|---|---|
| 关节 1 | `←` / `→` | 关节 5 | `Q` / `E` |
| 关节 2 | `↑` / `↓` | 关节 6 | `Z` / `X` |
| 关节 3 | `A` / `D` | 夹爪 | `[` / `]` |
| 关节 4 | `W` / `S` | | |

安全裁剪统一在 `runtime/teleop_session.py::_clip`：单步增量先按 `min(teleop.max_delta, safety.max_delta[i])` 截断，再夹到 `safety.lower/upper`。整服务同一时间只能有一个会话，服务退出时自动停止。

## 8. 文档阅读与编辑（工作台）

「环境准备」页左侧文档面板直接读写项目根 `docs/` 下一层的 `.md`：

- 列表按文件名排序，显示大小；点击文件名打开，编辑区是纯文本 Markdown。
- 「保存」前有未保存标记；切文档或重新加载会先确认，可保存并切换 / 放弃修改 / 取消。
- 保存时先备份到 `var/docs-backups/<文件名>.<时间戳>`，再临时文件 + `os.replace` 原子替换；>512KB 或文件名非法会被拒绝，不新建文件。
- 只接受 `docs/` 下一层，不递归子目录；对应接口是 `GET /api/docs`、`GET /api/docs/{name}`、`POST /api/docs/{name}`。

## 9. 运行记录删除

「运行记录」页勾选任务后批量删除，删除的是整个 `var/jobs/<id>` 目录，**不可恢复**。

```bash
curl -X POST http://127.0.0.1:8765/api/jobs/delete \
  -H 'Content-Type: application/json' \
  -d '{"ids": ["20fe18cd3d09"]}'
```

- 运行中的任务跳过（`reason: running`），不存在的 id 记为 `reason: missing`，其余真正删除。
- 空列表返回 400；id 只允许 `[A-Za-z0-9._-]` 且解析后必须位于 `var/jobs` 内。
- 想保留日志/产物时先复制目录，删除后日志、指标、`result.json` 一并消失。

## 10. 外部实验评估

外部机器人程序执行模型并记录结果；本版本 inference.execute=true 会拒绝执行。不能将离线 MSE 当成任务成功率。

trials.json 示例：

```json
[{"success":true},{"success":false},{"success":true}]
```

```bash
python -m ilbench.evaluate trials.json
```

输出 trials 和 success_rate；如需保存可重定向到 JSON 文件。正式实验建议相同初始条件、每策略三个 seed、每 seed 30 次试验，另设泛化场景。记录任务、场景、seed、checkpoint、数据版本、硬件和失败原因；现有统计器只读取 success 布尔值。

## 11. 新策略接入

新增 configs/policy/new.yaml、processor/new.yaml、train/new.yaml、inference/new.yaml，按需要新增 backend；参考现有 policy defaults 联动配置。实现 src/ilbench/policies/new.py 中 PolicyPlugin.train(c) 和 runtime(c)，后者返回 callable，可提供 reset。policy.plugin 指向模块:类。新增插件无需修改主训练入口。检查动作空间、单位、相机映射、语言、归一化、chunk、依赖和权重许可。先做离线契约测试，再小规模训练和加载测试。

## 12. 后续开发与验收

| 优先级 | 工作 | 验收 |
|---|---|---|
| P0 | 锁定 LeRobot 及模型依赖 | 可重复安装、CLI 验证 |
| P0 | 数据校验、版本指纹（基础版已实现） | 检查缺帧、NaN、字段、动作单位、划分一致性 |
| P0 | BC 归一化 | 仅训练集拟合，checkpoint 保存，推理反归一化 |
| P0 | ACT/SmolVLA 端到端 | 真实数据训练、保存、加载、推理 |
| P0 | 原生数据划分验证 | 实际训练 episode 与清单一致 |
| P1 | 最佳 checkpoint、原生验证及续训 | 验证集选择、优化器恢复 |
| P1 | pi05/GR00T | 独立环境、数据映射、训练推理验证 |
| P1 | 通用在线接口 | 外部观测/动作契约、超时及安全责任明确 |
| P1 | 多 seed 批量实验 | 固定划分、独立输出、失败可追踪 |
| P2 | 日志、图表、报告 | TensorBoard/WandB、CSV/Markdown 对比报告 |
| P2 | 插件模板和 CI | 新策略契约测试、自动回归 |

建议顺序：BC 真实数据冒烟 → BC 归一化 → ACT → SmolVLA → 固定测试集对比 → 扩展模型。正式科研结论应在 P0 完成之后产生。

## 13. 常见问题

- 找不到 ilbench：激活正确环境并在根目录 pip install -e .。
- CUDA 不可用：检查驱动与 PyTorch 构建；先用 CPU 测 BC。
- 数据字段缺失：检查 inspect 输出与 camera.keys、state/action 字段。
- split invalid：核对数据集 episode ID；不要为单个模型重新随机划分。
- 原生 CLI 参数错误：对照已安装版本 --help，修正 native.py 或后端适配，不要盲目升级。
- 推理形状错误：核对 checkpoint、动作空间、processor、batch 维度及映射。
- OOM：降低 batch，按模型官方方式配置精度或梯度累积。

## 14. 当前限制

本文根据源码检查编写，没有重新执行 GPU 或真机实验。当前回归测试（319 passed）通过，但不能替代真实 LeRobot 数据和原生模型验证。已接入 DM 机械臂驱动、标定、CLI 与 Web 遥操作、只读硬件检查、采集前预检、安全限位、夹爪命令通道、采集后自动质量检查、相机扫描/绑定、统一 `result.json`、远程推理与真机下发门禁。

仍未实现：BC 归一化、原生统一验证/续训、自动实验报告、本地推理的真机下发（只有远程推理支持 `execute`）、运行对比与多 seed 批量实验。本文的建议参数及未来功能不代表已经实现。

## 15. 机械臂手动测试脚本

`tests/hardware/` 下的三个程序是**手动执行**的硬件诊断脚本，不是单元测试：文件名不带 `test_` 前缀，pytest 不会收集，也不要在其他测试文件里 import。环境准备页的「测试主臂 / 测试从臂 / 遥操作」对应这三条命令，建议顺序为先主臂、再从臂、最后遥操作。

```bash
PYTHONPATH=src python tests/hardware/leader_probe.py --seconds 5
PYTHONPATH=src python tests/hardware/follower_probe.py --seconds 3
PYTHONPATH=src python tests/hardware/teleop_probe.py --execute --yes --seconds 10 --scale 0.5
```

| 脚本 | 作用 | 参数 |
|---|---|---|
| `leader_probe.py` | 测试主臂：按 5Hz 只读打印 Dynamixel 关节位置，结束时汇总最小/最大值 | `--port` / `--baudrate`（默认取 `configs/teleoperator/dm_leader.yaml` 的 `args`）、`--seconds`（默认 5） |
| `follower_probe.py` | 测试从臂：只读检查每个 DM 电机是否在线、`CTRL_MODE` 与位置，打印表格并单独汇总无反馈关节 | `--port` / `--baudrate`（默认取 `configs/robot/dm_follower.yaml` 的 `args`）、`--seconds`（默认 3，位置采样时长） |
| `teleop_probe.py` | 遥操作：默认 dry-run 只读主臂、打印将要下发的从臂动作；`--execute --yes` 才真实闭环 | `--execute`、`--yes`、`--seconds`（默认 10）、`--scale`（默认 1.0，以起始位姿为基准缩放主臂偏移） |

安全与退出码：

- 主臂、从臂探测只读，不使能电机、不写寄存器、不切控制模式、不下发运动；串口打不开时打印可读错误并返回非零码。
- 遥操作必须同时给 `--execute` 和 `--yes`；缺 `--yes` 会打印「会驱动真实机械臂，请追加 --yes 确认」并以非零码退出。
- 真实执行先做串口预检，连接前打印串口与安全提示；速度与限位来自 `configs/safety/*.yaml`、`configs/robot/dm_follower.yaml`，脚本内不硬编码。
- 异常或 Ctrl-C 时尽力失能从臂电机并 `disconnect()`；运行时保持急停可用、机械臂活动范围内无人。
- 缺少 `lerobot` / `serial` 等依赖时只打印「缺少依赖：… 请先 pip install -e .[robot]」，不抛 traceback；`--help` 在无硬件环境同样可用。
- 三个脚本都支持点路径覆盖，例如 `robot.args.port=/dev/ttyACM1`。
