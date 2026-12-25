# ILBench 操作手册

## 1. 安装与检查

工作台和实验页使用纯文字子侧栏。数据集检查在「数据集来源」中设置参数，在「数据预览」中查看目录结构。「工具」分组提供合并、修复与删除轨迹。实验评估的输入格式示例位于「评估输入」中。运行记录和配置中心不设子侧栏，分别并排显示任务列表与详情、参数树与 YAML 编辑器。

两个侧栏可独立收起。桌面同时收起后，主区按两列排列，例如训练左侧为数据集与调参，右侧为建议与命令行。宽度不足时改成上下排列。拖动子栏边缘或聚焦后按左右键可调宽，双击或按 Home 恢复默认宽度。桌面子栏宽度和收起状态自动保存在当前浏览器，窄屏默认收起。恢复默认布局也会重置子栏。

点击 ILBench 右侧的侧栏图标可隐藏或恢复导航文字，收起后仍可用图标跳转。参数区直接展开，切换子页面会保留当前草稿。侧边栏底部的外观按钮可选浅色、深色、青柠晨光或跟随系统，偏好保存在当前浏览器中。恢复默认布局会还原上次保存的侧栏和当前页面尺寸。配置中心直接显示默认策略的完整参数树，各组初始收起，搜索时展开。展开「策略差异」可对比已保存的值，点击某一策略的值定位其 YAML。

按[环境指南](ENVIRONMENT.md)安装并检查依赖，在项目根目录执行 `ilbench-studio`，打开 <http://127.0.0.1:8765>。快捷命令只复制文本。请求字段与错误处理见 [API](API.md)。

| 路径 | 页面 | 职责 |
|---|---|---|
| `/` | 工作台 | 首次使用指南（先进入环境准备）、产物卡片（`/api/artifacts`）、采集→检查→训练→推理→评估流程条、最近运行记录 |
| `/setup` | 工作台 → 环境准备 | 默认显示环境与硬件，页内可切换文档、遥操作和快捷命令。检查日志自动换行，硬件扫描需手动触发 |
| `/record` | 数据采集 | 采集参数、实时 MJPEG 预览、测试相机、现场确认、硬件预检、启动采集 |
| `/inspect` | 数据集检查 | 数据集扫描、路径预览、合并另存、结构树、质量面板（`quality.json`/`manifest.json`/`split.json`）、启动 inspect |
| `/train` | 模型训练 | 策略切换、训练参数、底模目录指引、扫描与保存、命令预览、启动训练 |
| `/inference` | 模型推理 | 离线回放、本地设备与远程推理、远端 ping 与单帧预测、真机下发二次确认 |
| `/evaluate` | 实验评估 | 查看训练结果曲线，或提交 trials JSON 计算成功率 |
| `/jobs` | 运行记录 | 列表分页与筛选，按日志、结果、指标、文件和配置查看详情，支持夹爪控制、停止和批量删除 |
| `/config` | 配置中心 | 参数树 ↔ YAML 源码双向联动、定位行号、冲突恢复、影响范围确认、保存 |

## 2. 配置中心

无需固定工作目录：路径由 `src/ilbench/paths.py` 解析，优先 `ILBENCH_HOME`，其次向上查找 `pyproject.toml` 与 `configs/config.yaml`。配置加载器是 `src/ilbench/config/loader.py` 的 PyYAML 实现（不是 Hydra），`defaults` 由 loader 自己展开。`policy=act` 联动选择 policy、processor、train、inference、backend 配置。点路径覆盖已有键；`+train.extra.some_key=value` 添加后端参数。也可使用 `ilbench train ...`、`ilbench inference ...` 等命令。

Web 配置中心直接编辑 `configs/` 源文件：左侧参数树点击后自动打开对应 YAML 并定位行号，右侧编辑器保留注释；保存前校验组合结果、检查 hash 冲突、展示共享文件影响范围，并备份到 `var/config-backups/`。命令行覆盖仍只作用于单次运行。

| 配置组 | 内容 | 标记 |
|---|---|---|
| config.yaml | 默认组选择、seed | POLICY/TUNE |
| robot, teleoperator | LeRobot 已注册设备及 args | SHARED |
| camera | 图像 keys 与采集相机 devices | SHARED |
| teleop | Web 遥操作 mode、step、max_delta | SHARED |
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

如需采集，先确认 `configs/robot/dm_follower.yaml`、`configs/teleoperator/dm_leader.yaml` 的串口和参数，以及 `configs/camera/dm_arm.yaml` 的相机设备。相机参数统一放在 `camera.devices`，`camera.keys` 必须与设备名对应；`record.fps` 必须等于相机 fps。`configs/record/default.yaml` 控制单条时长、复位时长、续录、夹爪命令文件和自动检查阈值；`configs/safety/dm_arm.yaml` 的限位会下发到从臂驱动，超出范围的动作会被拒绝。配置 task 指令及 record.fps、record.episodes。以下为独立命令，逐项按需选择。标定会写设备，遥操作、复位和采集可能驱动真机，须先确认现场安全。只读探测见[手动诊断](../tests/hardware/README.md)。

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

### 采集页保存与遥操作

采集只录制操作者的演示，运行记录不显示默认策略。点击「保存参数」将相对共享 YAML 的差异写入本机工作台的 `var/record_settings.json`，不会启动设备、修改训练配置或保存安全确认。刷新后恢复。点击「任务指令」或「数据集文件名」可选择最近保存的 50 条去重记录，也可直接输入。开始采集使用当前表单，未保存的修改只用于本次。

- 主臂模式沿用已配置的主臂和夹爪。混合模式只读主臂六轴，在采集页或运行记录中聚焦键盘控制区后用 O/C 步进夹爪。启动前确保主从臂对齐。
- 键盘模式只连接 DM 从臂，按实测位置保持。聚焦采集终端的键盘控制区，用 ←/→、↑/↓、A/D、W/S、Q/E、Z/X 控制关节 1–6，用 [ 和 ] 控制夹爪。每次按键一步，长按不重复。失焦停止接收新按键，**不会失能**。命令文件仅保留最新一步，请等待动作完成再按下一次。
- 采集以工作台当前 Python 运行 `python -m lerobot.scripts.lerobot_record`，不依赖终端能否找到 `lerobot-record`。可先用同一解释器加 `--help` 检查入口。

### 采集中监控与停止

在「参数 → 相机画面」检查预览。右上角提供「保存参数」和「校验配置」。选择子栏「开始采集」可查看现场确认、待启动终端和实时画面。进入该页不会启动录制。核对现场条件后勾选确认，再点击右上角「开始采集」进行硬件预检。相机测试仅在采集待机、本地接入设备或远程推理主机端提供。

录制开始后自动收起子侧栏并锁定参数，左侧显示采集终端与停止控制，右侧显示录制画面。窄屏上下排列。运行中可手动展开子栏，结束时恢复先前的侧栏偏好。DM 相机画面从录制进程的缓存读取，掉线时只重试取帧。预览不可用时不要另开相机。刷新采集页可重新接入运行中的任务。

「解除跟随并保持」结束遥操作并保持当前姿态，不再继续采集。确认回程路径安全后才可点「回零并失能」。确认前点「取消」会继续保持。回零途中点「取消回零」会根据当前实测位置重新保持，仍然使能，不恢复跟随或录制。需要再次确认才能回零。遇险使用硬件急停。两种结束方式都可能丢弃未完成的轨迹。软件失能需要控制进程和设备通信正常，无法代替硬件急停，请现场确认设备状态。

桌面端可拖动侧边栏右缘、两栏分隔线及卡片右下角，侧栏顶部可折叠，底部图标恢复默认布局。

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

先试采 5–10 条，检查视频、动作单位、状态维度、时间同步、任务标签和成功轨迹，再正式采集。检查和训练从数据集元数据读取 image/video 字段，保留相机原名及顺序。BC 需要 observation.state、action 和 CHW 图像。TorchCodec 动态库无法加载时使用 PyAV，原始视频和采集设备配置保持不变。VLA 还需语言任务及模型所需字段。inspect 会检查 fps、相机 feature、episode 帧数、NaN/Inf、动作范围和视频文件，并给出 meta 指纹与每段 episode 的帧数。

```bash
python -m ilbench.data.inspect logging.output=var/outputs/splits
```

保存 split.json；所有策略和随机种子复用它。不要重新划分或在训练中使用测试集。当前清单校验 episode ID 覆盖及重叠；数据版本用 `manifest.json` 中的 `dataset.fingerprint`（meta 目录哈希）固定。默认 80/10/10，150 条约为 120/15/15。

### 检查重录残留或删除一条轨迹

在「数据集检查」页选择源目录，选择修复或删除操作，填写可选的输出名称或路径，先预检再确认。两种操作都另存为新数据集，不会覆盖或删除原目录。训练前请重新检查质量和生成划分。

- 修复会核对本地 LeRobot v3.0 轨迹、帧号、时间戳和视频分片。仅在视频区间长于记录、动作结束处有明显画面跳变且能无损裁剪时，才建议去除尾段。跳变是判断线索，请结合重录历史核对。缺帧、时间轴不连续或无法确定边界时停止。保存前逐帧核对裁剪后保留的像素。
- 删除时输入从 1 开始的序号。例如第 2 条对应 `episode_index=1`。仅副本省略该轨迹，并更新分片、时间戳、任务和统计。不能删除唯一轨迹。视频已错位时先另存修复副本，再从副本删除。
- 工作台和项目 CLI 在放弃本轮并重录时会等待写图完成，清理本次非流式视频的临时帧。直接运行第三方 `lerobot-record` 不经过此处理。

### 将两个数据集合并另存

在「数据集检查」页展开合并卡片，选择或填写两个本地 LeRobot v3.0 数据集目录。目录应直接包含 `meta/info.json`。按输入顺序合并，第二份的轨迹接在第一份之后，源目录保持不变。

仅安装 Studio 服务端时，可在项目根目录运行 `python -m pip install -e '.[merge]'` 补齐 PyArrow、pandas 和 PyAV。合并复制视频文件，不重新编码。保存到新目录需要系统支持禁止覆盖的原子重命名，当前支持 Linux（需 `renameat2`）和 Windows。

1. 填写两个输入路径，如 `data/recordings/pick_a` 和 `data/recordings/pick_b`。相对路径从项目根目录算起。
2. 输入新名称 `pick_all` 可保存到 `data/recordings/pick_all`，也可直接填写项目 `data/` 内尚不存在的目标路径。不能覆盖已有目录或写入另一份数据集内部。
3. 先检查兼容性，核对目标路径、轨迹总数、总帧数和帧率。两份数据的帧率、机器人类型和特征定义须一致，包括相机字段名、尺寸和关节顺序。检查失败时按提示修正，修改任一输入后重新检查。
4. 确认后执行合并。合并期间请勿改动源目录。完成后对新数据集运行质量检查并重新生成训练划分。原数据集的质量报告和划分不适用于新索引。

若预检提示视频与记录不匹配，请按提示核对原视频和对应轨迹。提示从第 1 条开始计数。合并不会自动截掉多余帧或填补缺帧，以免改变图像与动作的对应关系。

### 采集故障、布局和空目录清理

- DM 主臂与混合模式在使能前只读核对主从姿态，首帧再次检查。角差过大时先停止并核对零位、映射和姿态。日志中的 joint_1 至 joint_6 使用弧度，gripper 是归一化开度。采集与环境准备共用 safety.max_delta 和 safety.follow_max_lead_rad。六轴单帧指令最多变化 0.1 rad，仅在连续新鲜反馈确认同向运动时允许目标逐步领先实测位置，最多 0.30 rad。夹爪仍按实测开度限幅。
- 启动采集会等待预览线程释放设备。采集期间只展示作业提供的帧，结束或失败后自动恢复预览，手动关闭的相机保持关闭。若仍被外部程序占用，请关闭该程序并检查设备绑定。
- 侧栏底部的保存图标把侧栏宽度、折叠状态、以及各页调整过的分栏、卡片尺寸写入项目的 `web/src/layout.defaults.json`。再次从工作台根地址打开会进入上次保存的页面，直接访问特定页面会使用该页布局。恢复按钮先恢复初始尺寸，再点保存即可覆盖已保存的布局。
- 在“数据集检查”点击“检查完整性”，查看项目 data 目录中的 LeRobot v3 数据集。检查逐集帧数、字段、分片、任务及视频引用，核对视频容器可用的帧数并试解码首帧，不逐帧判定画质。缺依赖或格式未知时显示“无法判定”。
- “一键清理不完整数据集”先显示待清理路径。确认后只永久移除 data/recordings 直属、零集零帧且仅有 meta/info.json 的采集目录。明确不完整且含标准数据文件的直属采集目录会整体移入 `data/recordings/.incomplete/<唯一编号>/`，可从提示路径移回空闲的原位置。未知格式、含链接、额外非数据文件或嵌套数据集的目录留在原位。

### 逐条采集进度和快捷键

进度从第 1 条开始。续录沿用已有数据集编号，旁边的计数只统计本次任务。恢复场景时本条尚未写入完成，等待“正在保存”结束后再判断是否落盘。重录会清空本条缓冲区并沿用编号。

- 主臂和混合模式启用 LeRobot 本机监听时，按 → 提前完成本条，恢复场景时按 → 跳过剩余等待。按 ← 重录本条，按 Esc 正常结束采集。也可点击进度下方的对应按钮。
- 纯键盘模式或无本机监听时，点击键盘控制区，用 N、R、Esc 执行上述操作。方向键和 Q 保留给关节步进。移开焦点后页面不再处理快捷键。
- 正常结束仍需等待编码和写盘。解除跟随、失能或急停与正常结束的用途不同，危险时请立即使用硬件急停。
- 采集页默认沿用共享设备配置，已有的旧版设备覆盖项可继续编辑。操作者、场景和备注收纳在“采集备注”中。

## 4. 训练

「训练参数建议」列出本机进程可见且能读取显存的 GPU。点击「重新估算」刷新空闲显存，点击「应用建议」才会写入表单。默认比较逻辑卡 0 和多卡数据并行，按最小可用显存计算每卡批量，优先选择全局批量较大、相同批量用卡较少的方案。卡号只代表估算时的选择，启动前会重新读取显存。

如果常规方案无法容纳一个样本，且已选可用的 SmolVLA 底模，系统会进一步评估双卡分片。手动勾选「模型分片」也可以单独估算。默认每卡按完整模型状态的 60%、一份完整样本激活及框架开销预留，再以空闲显存的 80% 为预算。该比例是估算余量，实际按层切分。若没有可用方案，请查看提示再调整。

- 在「训练调参」中选择 cuda 并填写 GPU 数量。默认单卡。多卡数据并行时，全局 Batch size 必须能被卡数整除。例如设置 `train.device=cuda train.gpu_count=2 train.batch_size=16`，每张卡每个完整批次分到 8 个样本。启动时在当前进程可见的卡中按空闲显存降序选取，数量不足会报错。可用显存随其他作业变化，选卡不保证模型能装入显存。
- **单个样本放不下时**，选择 SmolVLA 和 cuda，勾选「模型分片」，将 Batch size 设为 1。等效参数为 `policy=smolvla train.device=cuda train.model_sharding=true train.gpu_count=2 train.batch_size=1`。系统按空闲显存选两张卡，先在 CPU 加载模型，再按参数、梯度和 Adam 状态的估计占用切分视觉语言层与动作专家层。一个样本依次通过两张卡，保留全局批量。请预留 CPU 内存。视觉编码、激活和临时张量仍可能导致单卡显存不足。
- 分片为实验功能，适配 LeRobot 0.6.0 的内置 SmolVLA 本地新训练。需要两张可见 CUDA 卡，关闭续训、高级覆盖、PEFT 和模型编译。建议先用一个训练步验证前向、反向和保存。双卡机器可设置 `ILBENCH_TEST_DUAL_CUDA=1` 并运行 `pytest tests/test_smolvla_sharded.py` 验证小模型。
- BC 使用 PyTorch DataParallel。原生策略的数据并行通过当前环境的 Accelerate 和内置 LeRobot 入口运行单机多进程训练，需安装对应依赖并确认模型支持分布式训练。自定义训练入口不支持多卡。建议先小批量试跑。
- 「续训」选择 BC 的 `bc.pt` 或原生策略的 `pretrained_model/train_config.json`，沿用原数据划分并把总步数设得大于已完成步数。切换卡数可能改变采样顺序。
- 「蒸馏」仅支持同构 BC 教师和学生。填写可信本地 `train.distill_teacher`，要求状态、动作维度、相机及数据划分匹配。请自行核对数据集来源，旧检查点没有完整数据集指纹。教师被冻结，学生训练损失为真实动作均方误差乘以 (1 − w)，加上教师动作均方误差乘以 w。参数 `train.distill_weight` 默认为 0.5，范围为 (0, 1]。验证始终对照真实动作。可与 BC 续训并用，清空教师路径即可关闭。蒸馏不改变学生结构。

先用真实小数据做 BC CPU 冒烟测试：

```bash
python -m ilbench.train policy=bc train.steps=100 train.batch_size=4 train.device=cpu dataset.split_file=var/outputs/splits/split.json logging.output=var/outputs/bc_smoke
```

所有策略默认使用 CPU。需要 GPU 时显式设置 `train.device=cuda` 或 `inference.device=cuda`，先核对模型依赖和显存。应用训练建议前也要检查设备选项。

正式训练：

```bash
python -m ilbench.train policy=bc dataset.split_file=var/outputs/splits/split.json logging.output=var/outputs/bc
python -m ilbench.train policy=act dataset.split_file=var/outputs/splits/split.json logging.output=var/outputs/act
python -m ilbench.train policy=smolvla dataset.split_file=var/outputs/splits/split.json logging.output=var/outputs/smolvla
```

BC 默认 50000 步、batch 8、lr 0.0001、CPU；仅为初始参数。ACT/SmolVLA 原生后端传入 train episode 列表、batch、steps、policy.optimizer_lr、device、seed 等。SmolVLA 默认底模为本地目录 `models/smolvla_base`（离线模式不会自动下载，见 [MODELS.md](MODELS.md)）。pi05/groot_n15 仅通用适配，未验收，不应直接用于正式实验。

在「数据集检查」运行「检查完整性」，或完成「检查数据集」并成功生成划分。结果保存在 `var/dataset-history.json`。直接进入检查、训练和本地推理页面时，数据集标识与路径默认留空。点击「本地路径」可从已检查记录中选择或手动输入。训练底模、恢复权重及推理检查点也需主动选择或填写。文件变动后需重新检查。完整性通过只表示文件结构可用，正式训练前还应检查质量和划分。

「数据集检查」和「模型训练」共用一组参数。`repo_id` 是 LeRobot 数据集标识，例如 `local/pick_place`。填写本地路径时直接从该目录读数据，路径留空时由 LeRobot 按标识查找本地缓存。点击两项输入框可选历史，标识保存在当前浏览器，路径保存在工作站。下拉列表的删除只移除记录。「数据集来源」中的目录删除和清理会操作磁盘，请注意区分。

「检查数据集」提交时已校验配置，还会读取数据并生成质量报告与划分。「导入到模型训练」只传递标识、路径、训练比例、验证比例和固定划分文件，不会启动训练。选择已有质量检查记录可恢复对应参数。手动改换路径会清空旧划分文件。

新训练按 `seed` 打乱完整 episode，训练和验证数量分别向下取整，剩余用于测试，三组都须非空。例如 14 条按 0.8 和 0.1 划分为 11、1、2 条。BC 用训练集更新参数、验证集计算误差，LeRobot 原生训练通过 `--dataset.episodes` 只接收训练集。填写固定 `split.json` 时以文件为准，复现实验请显式选用检查生成的文件。训练建议按所填训练比例估算帧数，固定划分时采用默认比例估算。点击「应用建议」后再短跑检查显存。

需要底模时，在「模型训练」点击「扫描底模」，选中与策略匹配的权重目录。视觉语言模型可能还需要独立的处理器或配套模型，详见 [MODELS.md](MODELS.md)。

训练页选择「训练调参」即可同时查看参数和建议。拖动两者之间的分隔线可调整列宽，双击恢复默认比例。「保存当前布局」会记住栏宽。在「重新估算」左侧点「应用建议」填入参数。建议下方的命令框可直接编辑。点右上角「复制」获取完整文本，激活安装了 ilbench 的环境后，从项目根目录粘贴到 Bash 执行。CLI 日志默认输出到 `var/outputs/run`。如需保留历史记录，可在复制前将 ` logging.output=var/outputs/leaves_01` 追加到最后一行，使用新的目录名。手动编辑后，表单变化会保留命令草稿。点「恢复表单命令」可重新同步。「开始训练」始终使用表单参数。启动前先填写 repo_id 并核对数据来源。

训练权重默认写到项目根目录的 `outputs/train/<策略>_<日期>_<时间>_<运行ID>/checkpoints/<步数>/`。根目录可在 `configs/logging/default.yaml` 的 `train_root` 调整。每次新训练或续训创建独立目录。BC 每个保存步保留一份 `bc.pt`，按需要检查磁盘余量。原生推理选 `pretrained_model/`，续训选其中的 `train_config.json`。自动扫描优先显示新目录，旧作业中的权重仍可选择。没有自动搬移旧文件。

作业日志目录保留配置、划分、指标和结果，`training-output.json` 的 `path` 指向本次模型目录。删除 Studio 作业不会删除模型目录中的权重和已保留的指标。下例先设置实际的 BC 路径，替换示例运行名和步数。

```bash
BC_WEIGHT=outputs/train/bc_example/checkpoints/050000/bc.pt
```

BC 续训示例（steps 是总目标步数）：

```bash
python -m ilbench.train policy=bc train.resume="$BC_WEIGHT" train.steps=60000 dataset.split_file=var/outputs/splits/split.json logging.output=var/outputs/bc_resume
```

恢复模型、优化器和步数，不保证逐位确定性；优化器恢复可能覆盖新 lr。原生续训选择检查点中的 pretrained_model/train_config.json，沿用存档的批量、优化器和原训练集划分。请使用相同数据集、划分和更大的目标总步数，结果写入新作业目录。

## 5. 本地推理

```bash
python -m ilbench.inference policy=bc inference.checkpoint="$BC_WEIGHT" inference.device=cpu inference.max_steps=100000 dataset.split_file=var/outputs/splits/split.json logging.output=var/outputs/bc_test
```

原生策略使用相同命令，替换 policy 与实际 pretrained_model 路径，必要时设置 inference.device=cuda。原生 processor 与 select_action 尚未实际验证；按 episode reset。默认 split=test、max_steps=300，正式评估必须覆盖全部测试帧（100000 仅示例，按数据量调整）。输出 predictions.json，含 episode、index、action、target、mse、latency_ms。终端输出均值。检查帧数及动作形状。延迟包含当前调用过程，不代表完整机器人控制延迟；GPU 基准需额外规范同步与预热。

在「本地推理」选择训练策略并填写 checkpoint，勾选「接入从臂和相机」切换到实时观测。先运行只读演练，核对模型与相机视角、关节顺序、预测和延迟。单相机名称差异记录在 `predictions.json` 的 `camera_aliases`，多相机按键匹配。CLI 在上面的命令中增加 `inference.live=true` 切换到只读设备模式。

本地 CPU 真机执行前先用只读连接试算一帧，超出 `safety.max_action_age_s` 拒绝使能。试算动作会丢弃，正式执行仍逐帧检查时效。

本地与远程均只在显式开启真机并确认现场安全后下发。CLI 另需同时指定 `inference.execute=true inference.confirm_execute=true`。真机连接会使能电机并让夹爪回零。每步校验七维动作、限位和单步变化，采样至下发超过 `safety.max_action_age_s`（默认 0.5 秒）时丢弃动作并退出。在运行记录中可停止作业。软件停止不能替代现场急停。

## 6. 远程推理

工作站采集关节状态和相机图像，经 SSH 隧道发送给 GPU 电脑。独立策略服务在启动时加载一个训练好的模型，逐帧返回七维动作。工作站负责限幅、时效检查和可选下发。GPU 端无需连接机械臂，也无需运行 Studio。

### 扫描 last 权重

选择对应的训练策略，点击「扫描权重」。`last → 021336` 表示该链接指向同级的 `021336`。复制训练结果到其他机器时请一并复制所指向的数字目录。若链接缺失或不可用，选择标有「最新可用步数」的数字路径即可，扫描不会重建链接。推理使用 `pretrained_model`，续训还需 `train_config.json` 及同一步的完整 `training_state`。两种扫描结果可能不同。

### 双端界面

两台机器分别启动 ILBench，在「模型推理」子栏选择「远程推理」。收起子栏时可在页头切换本地与远程模式。点击输入区下方的「如何…」可查看或收起填写说明。使用相同的 `remote.server.port`。界面和终端脚本任选一种方式启动，避免重复占用端口。

1. 服务器端选择策略、本机训练权重与设备，在网页生成并复制服务令牌，通过可信渠道交给工作站操作者，点「一键启动服务」。仅从请求读取观测，无需连接本地设备。
2. 主机端首次按下节配对，或使用已有密钥登录配置。确认自动填入的目标，或输入 `user@GPU_HOST[:端口]` 或 SSH 别名，按需填写本地转发端口，点「一键连接」。地址自动填入后，在「远程推理」填写相同令牌，到「推理确认」测试连接。主机端确认 SSH 转发端口已监听后提示「SSH 隧道连接成功」。服务器端加载模型并响应健康接口的鉴权请求后提示「策略服务启动成功」。仍需在主机端测试服务令牌和端到端连通性。

**异步动作序列与主机本地控制**

两端需更新到支持动作序列的版本，并重启工作台和 GPU 策略服务。推荐先用支持原生多步预测的 SmolVLA，在「推理确认」开启「异步动作序列与主机本地控制」。默认关闭。每组默认请求 16 个动作，主机默认 30 Hz，请按训练数据的动作频率填写。先测试连接、单帧预测和只读演练。单帧接口仍只测一个动作，只有启动异步演练才能验证模型的多步能力。旧服务、单步策略或无效序列会报错退出。

主机只保留当前计划和一个在途请求，约在有效窗口过半时预取下一组。每次依据本地反馈检查限位和最大步长。只读演练会按接收时间模拟，即使网络慢也能查看结果。`predictions.json` 的 `latencies` 在异步模式下按组记录从采样至收到序列的毫秒数，`action_age_ms` 记录每步距采样的毫秒数，`stale_chunks` 为收到时已过期的组数。只读结果不代表能够真机执行。

真机在健康检查后还要只读试算一组。两倍试算耗时加一个控制周期必须小于实际序列时长和安全时限中的较小值。试算动作全部丢弃。真机按原始采样时间跳过错过的动作，序列耗尽、超时或异常会停止并断开设备。增加动作数不会延长 500 ms 默认时限。秒级网络延迟下请使用只读演练或在主机运行本地模型。

通过本机 SSH 隧道连续推理时，ILBench 在单次作业内复用 HTTP 连接。首帧仍需建立转发通道，后续请求在服务允许保持连接时省去重复握手。网络中断会停止任务，不自动重发预测。相机画面仍使用原分辨率和 JPEG 质量，优化编码以减少传输量。单次「测试连接」和「单帧预测」是独立请求。带宽较低时可在「推理确认」勾选「低带宽预览」（CLI 使用 `remote.preview_low_bandwidth=true`），将原始相机帧的 JPEG 质量降至 75，不缩放画面，已编码的字节帧原样传输。画面细节和预测可能改变，仅限单帧和只读演练，真机执行前必须关闭。先在只读演练的 `predictions.json` 中核对 `latencies`（每帧策略调用毫秒数，不含相机采样和 JPEG 编码）。如果仅网络往返就接近或超过动作时限，请使用本地推理或改善网络后再考虑真机执行。

遇到 HTTP 401 时，点「填写访问令牌」，输入服务器本次启动前复制的令牌，再点「测试连接」。重连 SSH、更换地址或刷新页面后需要重新填写。若延迟过高，在两端分别执行 `tailscale netcheck` 和 `tailscale ping 对端的Tailscale地址`，检查是否仍经 DERP 中继。在同一可信局域网内可直接使用服务器的局域网 SSH 地址。
3. 先停止远程推理作业，再断开隧道、停止策略服务。关闭网页不会自动关闭进程，退出 Studio 后端会清理其启动的进程。终端手动启动的进程用 Ctrl+C 停止。

### 首次配置 SSH

两端在同一 Tailscale 网络时，在 GPU 电脑的「服务器端」点击「显示 SSH 地址」，再点击「复制地址」，把 `用户名@Tailscale地址` 粘贴到主机端的「SSH 目标」。地址使用运行 Studio 的普通账号，不包含端口。此操作不启动配对或推理服务。若 SSH 端口不是 22，请在地址后补上实际端口，例如 `:2222`。

已有密钥登录时，可在 GPU 电脑展开「服务器端 → SSH 配对」，选好主机端可达的 IP 和 SSH 登录端口后点击「复制 SSH 目标」。复制不会发起配对。默认使用运行 Studio 的账号。也可以在 GPU 电脑终端用 `whoami` 和 `hostname -I` 查询当前账号与 IP，多网卡时用 `ip -br -4 addr` 核对网卡，按 `账号@地址:登录端口` 填写。SSH 默认端口为 22，本地转发端口另填。

若看到 HTTP 405，请先确认两台机器的 Studio 后端均已升级至 v1.8.9 或以上并重启，再刷新浏览器。若经过反向代理，检查其是否转发配对接口的 POST 请求。此状态与模型权重路径无关。SmolVLA 推理使用服务器本地的 `pretrained_model` 目录，若粘贴目录内的 `train_config.json`，新版推理界面会自动改用上级目录。

两台机器用普通账号打开各自本机的 Studio，在「模型推理 → 远程推理」中选择对应角色。服务器需已启动支持公钥登录及转发的 OpenSSH 服务，使用标准 Ed25519 主机公钥和 OpenSSL。工作站需安装 OpenSSH 客户端及 ssh-keygen。两端的 `remote.server.port` 必须一致。配对不会安装服务或改动防火墙。

1. GPU 电脑展开「SSH 配对」，选工作站可达的局域网或私有组网 IPv4，确认 SSH 端口，点击「生成配对码」。仅在可信网络使用。临时 TLS 监听仅绑定所选地址的 TCP 8767，收到有效申请、取消或 180 秒超时后关闭。
2. 通过可信渠道把配对码交给工作站，粘贴到「SSH 配对」并点「申请配对」。配对码包含临时证书和一次性凭据，不要公开。程序核验证书，自动交换公钥、计算指纹并填写 SSH 目标。浏览器仅记住配对目标，不保存配对码和服务令牌。
3. 对照两屏的服务器和工作站指纹，双方一致再由服务器点击「授权工作站」。如不一致请取消并排查。启动策略服务后，工作站点「一键连接」，填入独立的服务令牌并测试连接。
4. 工作站的专用密钥和主机记录位于 `~/.ssh/ilbench/`，私钥不离开本机。同一目标指纹变化会拒绝覆盖。服务器只在确认后向当前用户的 `~/.ssh/authorized_keys` 追加带转发限制和禁用命令的 `ilbench-forward` 条目。配对过期不撤销授权。撤销时先断开现有隧道，再由服务器账号移除对应公钥的这一行，保留其他条目。

#### 可选的命令行方式

已有 SSH 别名、自定义密钥等配置时也可使用原脚本。命令中的 2222 是 SSH 登录端口，9100 是工作站本地端口，9000 是 GPU 电脑的策略服务端口。

1. 工作站执行 `bash scripts/ssh-setup.sh host -t robot@gpu:2222 -L 9100:9000`。优先使用已有 OpenSSH 身份，缺少密钥时提示生成。仅在核对服务器主机指纹后接受首次连接。若尚未授权，首次登录可能失败，先完成下一步。
2. 在 GPU 电脑的目标账号下执行 `bash scripts/ssh-setup.sh server`。粘贴工作站显示的单行公钥，与工作站公钥指纹核对一致后确认。已有同一公钥会保留原授权限制。不要传输私钥。
3. 工作站执行 `bash scripts/ssh-setup.sh verify -t robot@gpu:2222 -L 9100:9000`。验收使用严格主机校验，成功绑定本机端口后关闭临时隧道。策略服务已启动时可追加 `--health`，按提示输入服务令牌验证 `/health`。不要把令牌写进命令。
4. 在工作站用同样的目标和本地端口点「一键连接」。加密私钥需事先在运行 Studio 的环境加载到 ssh-agent。自定义身份文件可在 OpenSSH 别名中设置，确保脚本和 Studio 使用相同身份。

运行 `bash scripts/ssh-setup.sh --help` 查看选项。各角色可加 `--dry-run` 离线预览。脚本不写项目状态文件，不自动替换旧主机密钥，不开放非回环转发。主机密钥变化时先向服务器管理员核实。

### 在 GPU 电脑上部署

将同版本项目的 `src/`、`scripts/`、不含凭据的 `configs/` 和 `pyproject.toml` 放到同一目录。在该目录激活与训练时匹配的 CUDA 版 PyTorch 环境。仅加载自己信任的训练产物。

```bash
python -m pip install -e '.[inference]'
python -c "import torch; print(torch.cuda.is_available())"
```

确认输出为 `True`。以第 4 节的 BC 为例，把工作站选中的 `bc.pt` 复制到 GPU 项目下的 `models/run/bc.pt`。按脚本提示输入一串随机的无空白 ASCII 令牌，保留终端运行。

```bash
python scripts/serve_remote.py --policy bc --checkpoint models/run/bc.pt --device cuda
```

如使用 ACT、SmolVLA 等原生策略，请安装训练时相同版本的 LeRobot 和策略依赖，复制对应步骤的整个 `pretrained_model/` 目录，包括权重、配置及处理器。按训练配置同步所需离线底模和分词器，核对 GPU 端的 `task.instruction`。例如 SmolVLA 改用以下启动命令。

```bash
python scripts/serve_remote.py --policy smolvla --checkpoint models/run/pretrained_model --device cuda
```

### 从工作站连接并验收

在运行 Studio 后端的电脑上执行以下命令，替换 SSH 用户名和主机地址，保持连接。服务默认仅监听 GPU 电脑的回环地址。端口和请求上限见 `configs/remote/default.yaml` 的 `server` 部分。

```bash
python scripts/bind_remote.py user@GPU_HOST
```

1. 在「模型推理 → 远程推理 → 连接服务器」展开「从工作站连接」，点「填入隧道地址」或填写 `http://127.0.0.1:9000/predict`，输入同一令牌。先点「测试连接」，只请求 `/health`。
2. 核对目标机器、相机绑定及关节顺序。确认后点「单帧预测」，会外发真实观测，不驱动机械臂。再跑只读任务，检查 `predictions.json`、`result.json`、动作范围和延迟。单相机可自动匹配，多相机须覆盖模型要求的键。
3. 每个服务同一时间只运行一个任务。新任务或单帧预测会重置模型状态。确认只读结果和现场条件后，才可勾选真机下发并二次确认。真机任务在连接机械臂前先请求 `GET /health`，第三方服务也需要支持此接口。预检失败或耗时达到请求超时与 `safety.max_action_age_s` 中的较小值时退出。健康检查通过并不保证带图像的预测能及时返回。遇到超时先检查网络延迟和服务负载。若提交后页面加载失败，刷新运行记录查看原任务，避免重复启动。

也可在工作站另开 Bash 终端用 CLI 只读验证。该命令同样需要本地设备。

```bash
read -rsp 'Token: ' ILBENCH_REMOTE_TOKEN
export ILBENCH_REMOTE_TOKEN
python -m ilbench.remote_inference remote.url=http://127.0.0.1:9000/predict inference.max_steps=50 inference.execute=false
unset ILBENCH_REMOTE_TOKEN
```

连接失败先检查 SSH 隧道和服务启动日志。HTTP 401 请核对令牌，409 请停止冲突任务后重新启动推理，413 请减小图像请求，422 请检查状态维度和相机键、JPEG 格式与分辨率。协议见 [API.md](API.md#独立策略服务)。

## 7. 遥操作（主臂、自定义与键盘）

先在环境准备页只读检查连接。键盘真机模式只连接从臂，确认使能后仍会执行夹爪回零。自定义模式忽略主臂第七电机，面板聚焦后用 O 张开、C 闭合。遇到短包请参阅[双 USB 排障](DESIGN.md#双-usb-通信排障)。

Web 和 CLI 共用 `hardware/dm_arm/following.py` 的六轴绝对跟随循环。真机使能和夹爪回零期间保持主臂静止。初始化结束后，六轴目标直接取校准后的主臂角度。主臂即使不动，从臂也会在行程和步长限制内主动对齐。启动前请先对齐两臂、清空运动路径并确认急停可用。夹爪单独控制。

Web 主臂、自定义和 CLI 跟随目标频率统一取 `teleoperator.freq`（默认 50 Hz），旧的 `teleop.rate_hz` 覆盖请迁移到该键。实际频率受反馈和发送耗时限制。每轮读取最新反馈，按 `safety` 限位和单步上限下发。主臂相邻采样跳变超过半圈时停止，检查编码器和零位后再启动。

主臂位置读取遇到通信错误或超时时，按 `teleop.leader_read_retries` 最多额外重试 2 次。运行中单轮读取和重试共用 `teleop.leader_timeout_s`（默认 0.12 秒），不重放上轮动作。Web 主臂通信超时或重试耗尽后解除跟随，从臂状态正常时继续保持位置。CLI 遇到失联仍停止并尝试失能。下发前若从臂反馈等待导致本轮目标过期，也会丢弃并停止。超时值不代表机械臂完成制动的时间。频繁丢包时应检查线缆、供电及 USB 连接，勿靠持续加大重试次数绕过故障。

**六轴启动检查**：Web 主臂、自定义和 CLI 遥操作在使能前读取从臂角度与主臂映射角度。每轴绝对差不得超过 `teleop.startup_max_error_rad`（当前 0.2 rad，约 11.46°）。在「配置中心 → teleop → startup_tolerance_rad」设置六轴共用的启动越界容差，默认 0.03 rad（约 1.72°），上下界均适用，且不超过对应轴的单步限制。保持和回零使用独立的 `teleop.hold_joint_tolerance_rad`（默认 0.02 rad）。下发目标仍受原行程限制。夹爪不参与比较。回零后、首条跟随动作前再检查一次。键盘模式不依赖主臂，DM 主臂采集复用同一姿态检查。角差过大时核对两臂姿态、方向及偏移。从臂越界时先核对从臂实际姿态与机械零位，修改主臂偏移不能消除从臂越界。不要反复使能排查。

**主臂零位核对**：在已知参考姿态读取六轴原始计数，按 `(计数 - 2048) × 2π / 4096 × direction + offset` 换算弧度。先确认运动方向，再按 `新 offset = 旧 offset + 参考角度 - 当前映射角度` 逐轴修正 `configs/teleoperator/dm_leader.yaml` 的 `args.offset`，保留机构所需偏置。用第二个已知姿态复核。固定偏移直接影响绝对跟随和采集。硬件标定会写 Homing_Offset，不能把任意静止姿态当作零位。

**CLI 直连（不经过服务）**

```bash
ilbench teleop --freq 100        # 主臂带动从臂，Ctrl+C 退出
```

启动前做串口预检，跟随目标受限，驱动拒绝动作时停止会话，退出时断开主从臂。这条命令**会驱动真实机械臂**，执行前确认急停可用。

**Web 遥操作参数**

在「环境准备 → 遥操作 → 遥操作参数」展开表单，空闲时可修改跟随频率、启动角差、主臂重试与超时、键盘步长、保持和回零参数。保存写入共享配置，下次启动生效。仅需加快回零时调整 `teleop.return_speed_rad_s`，保留到位判定和跟随频率。改变速度前先评估负载、路径和制动距离。

对比延迟时，先结束 Web 会话并确认设备释放，在项目根目录的机器人环境中执行 `PYTHONPATH=src python -m ilbench.hardware.dm_arm.teleop --freq 50`。该命令直接启动真机。请确保主从姿态对齐、夹爪回零空间安全、急停可用。CLI 退出或失联时会尝试直接失能，不进入 Web 保持流程。

**六轴快速跟随**

Web 主臂、自定义和 CLI 共用相同限制。相邻目标变化不超过各轴 `safety.max_delta`（当前 0.10 rad）。首帧目标距离实测位置也不超过此值。主从同向运动时，程序按从臂已完成的位移逐步增加允许距离，最大为 `configs/safety/dm_arm.yaml` 的 `follow_max_lead_rad`（当前 0.30 rad）和单步限制三倍中的较小值。目标仍受机械行程限制。主臂停止或反向、从臂停滞或本轮重试时，按单步限制逐帧收回额外距离。指令变化和反馈距离无法同时满足时，Web 解除跟随并尝试保持，CLI 退出并尝试失能。

较大的目标距离会增加停止前可能继续移动的距离。首次测试请预留空间并保持急停可用。夹爪、键盘、保持、回零、采集和推理不使用该扩展。要恢复原目标距离，可将 `follow_max_lead_rad` 调回 0.10。

**快速跟随排查**

从臂已失能、串口空闲时可运行 `ilbench hardware-check --side follower --motion-params`，只读核对七轴 PMAX、VMAX、TMAX、固件及控制参数。每次连接由驱动读取各自的 VMAX 解码速度，读取失败时取消连接。VMAX 是反馈量程，不改变跟随速度指令。

真机跟随时展开「跟随监测」，或查看 CLI 每秒输出的 `follow`。监测复用控制线程的反馈，不额外访问串口。单步限幅表示行程内目标受到相邻指令变化或目标与实测位置距离的限制，行程限幅表示目标越过关节边界。单步限幅也可能是电机跟不上造成的结果，需要同时看实际频率、峰值速度和误差。发送耗时不包含电机完成动作的时间。CLI 和状态接口还提供相同窗口的位置差分均速与电机反馈均速。匀速段可交叉检查两者，换向和静止时注意采样与量化误差。

从臂启动在使能前检查各电机模式和原有的前三轴加减速、位置环及夹爪增益设置。参数不一致时写入并读回，无法确认则中止。空闲时读取到的参数不代表跟随时已应用的值。

**Web 保持与回零**

1. 真机主臂跟随或自定义模式中，主动解除跟随，或在主臂通信失败后查看保持状态。保持使用从臂最新实测位置，随后固定目标。主臂恢复不会重新接管。保持期间电机仍使能，禁止手动拖动或无人值守。
2. 确认回程无障碍、零位可达、急停可用，且失能后机构和负载有支撑，再点击回零并二次确认。系统不会检测障碍物。六个关节回到 0 rad，夹爪在回程中保持开度。失能后无法保证夹持或支撑力。
3. 保持和回零期间都可以立即停止并尝试失能。网页断线、关闭标签页均不能代替停止。遇到危险使用现场硬件急停。
4. 从臂失联、反馈异常或电机故障时无法可靠保持，不自动回零。回零超时或卡住时中止并尝试失能。排查后需要重新启动会话。

保持与回零参数位于 `configs/homing/default.yaml`，配置路径沿用 `teleop.*`。回零限速 `return_speed_rad_s`，到位位置容差 `return_tolerance_rad`，到位实测角速度上限 `return_settle_speed_rad_s`，连续到位帧数 `return_settle_frames`，总时限 `return_timeout_s`，单轴无进展时限 `return_stall_s`。保持与回零均检查反馈时效 `hold_feedback_timeout_s` 和夹爪边界容差 `hold_gripper_tolerance`。

**Web 遥操作会话（环境准备页）**

- 模式：`leader`（六轴绝对跟随）/ `hybrid`（六轴绝对跟随加键盘夹爪）/ `keyboard`（键盘步进）。
- 必须勾选「我已确认现场安全、急停可用」；`演练` 默认勾选，表示不开串口、不下发电机指令。
- 取消演练（真机执行）需要再点一次「确认要驱动真实机械臂」。
- `keyboard` 模式下面板聚焦时可用快捷键，每步增量来自 `configs/teleop/default.yaml` 的 `teleop.step`，由 `/api/teleop/status` 的 `step` 下发给前端：

| 关节 | 快捷键 | 关节 | 快捷键 |
|---|---|---|---|
| 关节 1 | `←` / `→` | 关节 5 | `Q` / `E` |
| 关节 2 | `↑` / `↓` | 关节 6 | `Z` / `X` |
| 关节 3 | `A` / `D` | 夹爪 | `[` / `]` |
| 关节 4 | `W` / `S` | | |

键盘步进和自定义夹爪的裁剪在 `runtime/teleop_session.py::_clip`：单步增量先按 `min(teleop.max_delta, safety.max_delta[i])` 截断，再夹到 `safety.lower/upper`。整服务同一时间只能有一个会话，服务退出时自动停止。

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

## 10. 训练结果与外部实验评估

进入「实验评估」时自动扫描训练作业和 `outputs/train/<模型运行名>/checkpoints/`。自定义目录使用 `logging.train_root`。每个模型目录只列一项，按 `training-output.json` 与作业关联。复制模型目录后点击「刷新训练结果」重新扫描。没有作业记录时，仍可选择目录并读取与 `checkpoints/` 同级的 `metrics.jsonl`。

新 BC 训练每次保存检查点时同时写入模型目录的指标文件。Studio 原生训练成功结束时，如后端未生成该文件，则从日志末段保留能识别的损失值。已有文件不会被覆盖，不会另存原始日志。旧模型目录不会自动补写。

在「训练任务」下拉列表中选择模型目录或作业即可查看训练曲线。BC 在保存检查点时记录验证均方误差（`val_mse`）。仅有权重文件时无法还原历史指标。曲线使用作业数据，与试验结果 JSON 独立，训练损失不能替代任务成功率。

若没有可用的结构化指标，Studio 会尝试从 LeRobot 控制台日志最后 60000 字节提取损失。训练损失按采样顺序显示，保留日志精度。带明确训练步数的验证损失使用真实步数。可手动刷新当前任务，并用鼠标或方向键查看各点。

本地或远程执行后，单独记录每次试验的布尔结果。不能将离线 MSE 当成任务成功率。

trials.json 示例：

```json
[{"success":true},{"success":false},{"success":true}]
```

```bash
python -m ilbench.evaluate trials.json
```

终端输出 trials 和 success_rate，并在作业输出目录写入 `result.json`。正式实验建议相同初始条件、每策略三个 seed、每 seed 30 次试验，另设泛化场景。记录任务、场景、seed、checkpoint、数据版本、硬件和失败原因；现有统计器只读取 success 布尔值。

## 11. 常见问题

- 找不到 ilbench：激活正确环境并在根目录 pip install -e .。
- CUDA 不可用：检查驱动与 PyTorch 构建；先用 CPU 测 BC。
- 数据字段缺失：检查 inspect 输出与 camera.keys、state/action 字段。
- split invalid：核对数据集 episode ID；不要为单个模型重新随机划分。
- 原生 CLI 参数错误：对照已安装版本 --help，修正 native.py 或后端适配，不要盲目升级。
- 推理形状错误：核对 checkpoint、动作空间、processor、batch 维度及映射。
- OOM：降低 batch，按模型官方方式配置精度或梯度累积。

### Studio 的本机记录

从目标 conda 或 venv 启动 Studio，首次进入环境准备页自动记录当前环境。切换环境后请重启 Studio，核对提示并点「绑定当前环境」。绑定用于核对运行环境，不会切换已启动进程。安装依赖或更换设备后点「手动扫描」。串口、相机和 GPU 缺失不影响基础环境检查，需要设备的任务仍有独立预检。

训练和本地推理先选策略。划分比例在数据集检查页设置，选择检查过的路径即可复用。推理页优先恢复手动保存的路径，否则读取最近有设置的检查记录。权重按策略保存，远程地址可单独保存，令牌每次自行输入。实时画面是手动开启的相机预览，与离线回放数据集分开。扫描结果和路径历史分别保存在本机 `var/runtime.json`、`var/dataset-history.json`，均不提交。
