# 模型下载与使用教程

本文说明如何把本地模型放到项目根目录的 `models/`，如何让训练和推理引用这些模型，以及从模型准备到离线推理的完整操作流程。命令均在项目根目录执行。

## 1. 模型存放位置

所有模型统一放在项目根目录的 `models/` 下。相对路径由 `src/ilbench/paths.py` 解析，永远以项目根目录为基准，与当前工作目录无关。

```text
RobotWorkStation/
└── models/
    ├── smolvla_base/          # 每个模型一个独立子目录
    │   ├── config.json
    │   ├── model.safetensors
    │   └── ...
    ├── pi05_base/
    ├── GR00T-N1.5-3B/
    └── lerobot/               # LeRobot 本地缓存与标定，不是模型权重
```

约定：

- 一个模型一个子目录，目录名使用简单的英文、数字、下划线或短横线，不要有空格和中文。
- 模型目录必须包含 `config.json`，以及至少一个权重文件：`model.safetensors`、`pytorch_model.bin`，或分片权重索引 `model.safetensors.index.json` / `pytorch_model.bin.index.json`。
- 单文件 checkpoint（例如 BC 的 `bc.pt`）也可以直接放在 `models/` 或任意本地路径，检查逻辑只要求文件存在。
- `models/lerobot/` 是 LeRobot 的本地缓存和机械臂标定目录（`models/lerobot/calibration`）。不要删除或移动，它和模型权重无关。
- `models/` 已写入 `.gitignore`，不会被提交。不要把模型放进 `data/` 或 `var/`。

## 2. 为什么必须手动下载

`configs/hub/default.yaml` 默认：

```yaml
offline: true
cache_dir: models
```

程序启动时会调用 `src/ilbench/hub.py`，在导入 `huggingface_hub` / `lerobot` 之前设置离线变量；未显式设置 `HF_HOME` 时，默认指向 `models`：

```text
HF_HUB_OFFLINE=1
HF_DATASETS_OFFLINE=1
TRANSFORMERS_OFFLINE=1
HF_HOME=models
```

因此：

- 工作台和 `ilbench` 命令不会自动从 Hugging Face Hub 下载模型或数据集。
- 原生训练固定带 `--policy.push_to_hub=false`，采集固定带 `--dataset.push_to_hub=false`，不会上传。
- 下载必须在命令行手动完成，再把配置指向本地目录。
- 配置里的 `policy.pretrained`、`inference.checkpoint` 应填写本地路径，不要填写 `org/repo` 形式的 Hub 仓库 ID。

## 3. 下载模型

### 3.1 准备 Hugging Face CLI

在项目使用的 conda 环境中安装或升级 Hugging Face CLI：

```bash
conda activate lerobot
pip install -U "huggingface_hub[cli]"
huggingface-cli --help
```

较新版本也提供新的 `hf` 命令，两种写法等价：

```bash
hf download --help
```

### 3.2 从 Hugging Face 下载

通用格式：

```bash
huggingface-cli download <仓库ID> --local-dir models/<模型目录名>
```

SmolVLA 底模（配置默认引用这个目录）：

```bash
huggingface-cli download lerobot/smolvla_base --local-dir models/smolvla_base
```

π0.5 底模：

```bash
huggingface-cli download lerobot/pi05_base --local-dir models/pi05_base
```

GR00T N1.5：

```bash
huggingface-cli download nvidia/GR00T-N1.5-3B --local-dir models/GR00T-N1.5-3B
```

说明：

- 以上仓库 ID 是配置注释中的示例，官方发布名称可能调整。下载前先在 Hugging Face 对应页面确认仓库 ID；若不同，替换命令中的仓库 ID 和 `--local-dir` 目录名，并同步修改配置。
- 部分模型（例如 NVIDIA 系列）需要先在模型页面接受许可，并执行 `huggingface-cli login` 登录后再下载。
- BC 和 ACT 默认从零训练，`policy.pretrained: null`，不需要下载预训练权重。ACT 如要微调，再按同样方式下载并填写本地目录。
- 模型体积从数 GB 到数十 GB，下载前确认磁盘空间。

### 3.3 从魔搭 ModelScope 下载

ModelScope 是国内可直连的模型社区，网络通常比 Hugging Face 稳定。下载的是同一套 Hugging Face 格式权重，放回 `models/` 后用法完全一致。

安装 ModelScope CLI：

```bash
conda activate lerobot
pip install -U modelscope
modelscope --help
```

在 <https://modelscope.cn/models?name=smolvla> 搜索模型，打开模型页，复制页面上显示的模型 ID。当前已验证存在以下镜像：

| 模型 | ModelScope 模型 ID | 本地目录 |
|---|---|---|
| SmolVLA 底模 | `lerobot/smolvla_base` | `models/smolvla_base` |
| π0.5 底模 | `lerobot/pi05_base` | `models/pi05_base` |

下载 SmolVLA：

```bash
modelscope download --model lerobot/smolvla_base --local_dir models/smolvla_base
```

下载 π0.5：

```bash
modelscope download --model lerobot/pi05_base --local_dir models/pi05_base
```

需要登录的模型先获取 SDK 令牌（<https://modelscope.cn/my/myaccesstoken>），再执行：

```bash
modelscope login --token <你的SDK令牌>
```

也可以用 Python SDK 下载：

```bash
python - <<'PY'
from modelscope import snapshot_download

snapshot_download('lerobot/smolvla_base', local_dir='models/smolvla_base')
PY
```

注意：

- ModelScope 的目录参数是 `--local_dir`（下划线），Hugging Face 是 `--local-dir`（短横线），不要混用。
- 下载目录会额外出现 `configuration.json`、`.gitattributes` 等文件，属于魔搭元数据，不影响 LeRobot 读取；关键仍是 `config.json` 和 `model.safetensors`。
- 当前 ModelScope 未找到 `nvidia/GR00T-N1.5-3B` 的镜像，GR00T 请走 3.4 的 Hugging Face 镜像路线。
- ModelScope 镜像可能滞后于 Hugging Face 官方仓库；需要固定某次发布时，以官方 revision 为准。
- 下载中断后重新执行同一条命令即可续传。

### 3.4 国内网络加速（Hugging Face 镜像）

无法直连 Hugging Face 时，临时使用镜像下载：

```bash
HF_ENDPOINT=https://hf-mirror.com huggingface-cli download lerobot/smolvla_base --local-dir models/smolvla_base
```

当前 shell 长期生效：

```bash
export HF_ENDPOINT=https://hf-mirror.com
```

镜像只影响下载过程。程序运行时的离线设置由 `hub.py` 强制生效，不需要额外配置。

### 3.5 断点续传与失败重试

下载中断后，原样重新执行同一条命令即可续传，已完成的文件不会重复下载。失败时优先检查：

- 网络或镜像是否可达；
- 是否需要登录或接受模型许可；
- 磁盘剩余空间是否足够；
- `models/<目录名>` 是否残留不完整文件，必要时删除该目录后重新下载。

### 3.6 离线机器拷贝

在可联网机器上完成下载后，把目录打包拷贝到目标机器：

```bash
tar czf smolvla_base.tar.gz -C models smolvla_base
```

目标机器项目根目录解压：

```bash
mkdir -p models
tar xzf smolvla_base.tar.gz -C models
```

如果打包前发现文件是指向 `~/.cache/huggingface` 的符号链接，先复制为实体文件再打包：

```bash
cp -rL models/smolvla_base models/smolvla_base_real
mv models/smolvla_base_real models/smolvla_base
```

### 3.7 一键检查脚本

仓库提供两个独立脚本，分别检查两条下载路线。脚本只做检查，不自动下载；全部通过时退出码为 `0`，存在 `[fail]` 时退出码为 `1`。

| 脚本 | 检查内容 |
|---|---|
| `scripts/check_model_hf.sh` | Hugging Face CLI、仓库可访问性、本地模型文件、项目配置 |
| `scripts/check_model_modelscope.sh` | ModelScope CLI、仓库可访问性、本地模型文件、项目配置 |

默认检查 SmolVLA：

```bash
bash scripts/check_model_hf.sh
bash scripts/check_model_modelscope.sh
```

检查其他模型或自定义目录：

```bash
bash scripts/check_model_hf.sh \
  --repo lerobot/pi05_base \
  --model-dir models/pi05_base \
  --policy pi05

bash scripts/check_model_modelscope.sh \
  --repo lerobot/pi05_base \
  --model-dir models/pi05_base \
  --policy pi05
```

输出使用三种前缀：

- `[ok]`：检查通过；
- `[warn]`：不影响本地文件，但需要留意，例如网络不可达、镜像滞后、缺少 `curl`；
- `[fail]`：必须修正，例如模型目录缺失、`config.json` 或权重缺失、CLI 未安装、项目配置未指向该模型。

脚本会调用 `python -m ilbench.models` 验证项目配置，因此建议先 `pip install -e .`，或在已安装 `PyYAML` 的环境中运行。

## 4. 在配置中引用本地模型

| 用途 | 配置键 | 配置文件 | 示例 |
|---|---|---|---|
| 训练底模 / 微调起点 | `policy.pretrained` | `configs/policy/<policy>.yaml` | `models/smolvla_base` |
| 离线推理 / 评估 | `inference.checkpoint` | `configs/inference/<policy>.yaml` | `models/smolvla_base` 或训练输出目录 |

当前默认值：

- `configs/policy/smolvla.yaml`：`pretrained: models/smolvla_base`
- `configs/policy/pi05.yaml`：`pretrained: null`，微调前必须填写本地底模目录
- `configs/policy/groot_n15.yaml`：`pretrained: null`，微调前必须填写本地底模目录
- `configs/policy/bc.yaml`、`configs/policy/act.yaml`：`pretrained: null`，从零训练

修改配置，或只在单次命令中覆盖：

```bash
python -m ilbench.train policy=smolvla policy.pretrained=models/smolvla_base ...
python -m ilbench.inference policy=smolvla inference.checkpoint=models/smolvla_base ...
```

Web 工作台中的做法：

- 训练页：在“高级覆盖”填写 `{"policy.pretrained": "models/smolvla_base"}`，表单字段优先于高级覆盖。
- 推理页：直接在“Checkpoint 路径”填写本地模型目录或训练产出的 `pretrained_model` 目录。
- 配置中心：直接编辑 `configs/policy/*.yaml` 或 `configs/inference/*.yaml`，保存后会备份到 `var/config-backups/`。

## 5. 检查模型是否可用

检查命令通过模块方式运行（CLI 暂无 `models` 子命令）：

```bash
python -m ilbench.models policy=smolvla
```

输出示例：

```text
policy = smolvla
hub.offline = True | hub.cache_dir = models
[ok] policy.pretrained -> /path/to/RobotWorkStation/models/smolvla_base: 本地模型目录包含 config.json 与权重
```

状态含义：

| 状态 | 含义 | 处理 |
|---|---|---|
| `ok` | 文件存在，目录含 `config.json` 和权重 | 可以使用 |
| `missing` | 路径不存在 | 检查目录名；若是 Hub 仓库 ID，先下载并改为本地路径 |
| `incomplete` | 目录存在但缺 `config.json` 或权重 | 重新下载或补齐缺失文件 |

该命令会同时检查当前策略的 `policy.pretrained` 和 `inference.checkpoint`，两者都通过才返回 `ok`。训练和推理入口在启动前会再次检查；检查不通过会直接阻止运行并打印缺失项。

## 6. 使用教程：从下载到离线推理

以下以 SmolVLA 为例。BC 流程相同，只是不需要下载底模，`inference.checkpoint` 指向 `bc.pt`。

### 步骤 0：准备环境

```bash
conda activate lerobot
pip install -e '.[robot,test,server]'
pytest -q
```

### 步骤 1：下载底模并检查

```bash
huggingface-cli download lerobot/smolvla_base --local-dir models/smolvla_base
python -m ilbench.models policy=smolvla
```

确认输出为 `[ok]`。

说明：下载只依赖 `huggingface_hub`，可以在步骤 0 安装项目依赖时用另一个终端并行执行，甚至更早完成；`python -m ilbench.models` 依赖项目环境（`PyYAML`、`src/`），必须在步骤 0 之后运行。教程把它放在步骤 1 只是推荐顺序，下载本身不依赖数据集是否就绪。

### 步骤 2：准备数据集

使用已采集的 LeRobot 数据集，修改 `configs/dataset/default.yaml`：

```yaml
repo_id: local/pick_place
root: data/recordings/pick_place
split_file: var/outputs/splits/split.json
```

也可以只在命令中覆盖。没有数据时先按 [USAGE.md](USAGE.md) 采集，并生成固定的 `split.json`。

### 步骤 3：小步数冒烟测试

先用少量步数确认模型能加载、数据字段能对齐：

```bash
python -m ilbench.train policy=smolvla \
  train.steps=100 \
  train.batch_size=2 \
  train.device=cuda \
  logging.output=var/outputs/smolvla_smoke
```

BC 的 CPU 冒烟测试：

```bash
python -m ilbench.train policy=bc \
  train.steps=100 \
  train.batch_size=4 \
  train.device=cpu \
  logging.output=var/outputs/bc_smoke
```

训练日志和命令在 `var/jobs/` 或 `logging.output` 下；原生后端的产物在 `logging.output/native`。

### 步骤 4：正式训练

```bash
python -m ilbench.train policy=smolvla \
  dataset.repo_id=local/pick_place \
  dataset.root=data/recordings/pick_place \
  dataset.split_file=var/outputs/splits/split.json \
  train.steps=20000 \
  train.batch_size=8 \
  train.device=cuda \
  logging.output=var/outputs/smolvla
```

训练产出的 checkpoint 由 LeRobot 决定，通常在：

```text
var/outputs/smolvla/native/checkpoints/<step>/pretrained_model/
```

以实际生成目录为准。该目录同样应包含 `config.json` 与权重文件。

### 步骤 5：离线推理

```bash
python -m ilbench.inference policy=smolvla \
  inference.checkpoint=var/outputs/smolvla/native/checkpoints/020000/pretrained_model \
  inference.device=cuda \
  inference.split=test \
  inference.max_steps=300 \
  dataset.repo_id=local/pick_place \
  dataset.root=data/recordings/pick_place \
  dataset.split_file=var/outputs/splits/split.json \
  logging.output=var/outputs/smolvla_eval
```

推理结果写入 `logging.output` 下的 `predictions.json`，包含每条样本的 episode、动作预测、目标动作、MSE 和延迟；终端会打印平均 MSE 与平均延迟。

默认 `inference.execute: false`。本版本不向真实硬件下发动作，真机执行不在当前离线推理流程内。

### 步骤 6：用 Web 工作台操作

```bash
ilbench-studio
```

浏览器打开 <http://127.0.0.1:8765>：

1. “模型训练”页选择策略、填写数据集和 `split.json`，先小步数训练。
2. “模型推理”页填写 checkpoint 路径（BC 为 `bc.pt`，原生策略为 `pretrained_model` 目录），选择测试划分后运行。
3. “运行记录”页查看状态、日志、指标和产物路径。
4. “配置中心”页可直接把 `policy.pretrained`、`inference.checkpoint` 改成 `models/` 下的本地路径。

### 步骤 7：复用训练结果

需要长期保留某个训练结果时，把 `pretrained_model` 目录复制到 `models/` 下并命名，之后直接把它作为推理 checkpoint 或下一次训练的底模：

```bash
cp -r var/outputs/smolvla/native/checkpoints/020000/pretrained_model models/smolvla_pick_place_020000
python -m ilbench.models policy=smolvla inference.checkpoint=models/smolvla_pick_place_020000
```

## 7. 常见问题

- **提示这是 Hugging Face 仓库 ID，不会自动下载**：配置里写了 `org/repo`。先下载到 `models/<name>`，再把配置改成该本地目录。
- **状态为 missing**：核对目录大小写和层级，模型文件应直接位于 `models/<name>/`，不要多套一层 `snapshots/`。
- **状态为 incomplete**：缺少 `config.json` 或权重。重新执行下载命令；只拷贝了索引文件但没拷贝分片权重也会出现该状态。
- **下载很慢或超时**：使用 `HF_ENDPOINT=https://hf-mirror.com`，中断后重跑同一条命令续传。
- **401 / 403**：模型需要登录或接受许可，执行 `huggingface-cli login` 并在模型页面确认访问权限。
- **显存不足**：降低 `train.batch_size`，先用 `train.steps=100` 验证链路；BC 可用 `train.device=cpu`。
- **不起作用地修改了配置**：命令行覆盖只对本次运行生效；要长期生效需修改 `configs/` 源文件或在配置中心保存。
- **训练后找不到 checkpoint**：检查 `logging.output/native` 下的 LeRobot 输出目录，不要假设文件名固定。
- **pi05 / GR00T 是否能直接用于正式实验**：当前仅做通用适配，未完成验收，优先使用 BC 或 SmolVLA 跑通流程。
