# 模型下载与使用教程

所有命令都在项目根目录执行。首次使用请按 [USAGE.md](USAGE.md) 第 1 节准备环境。

**已经有 `models/smolvla_base/`，但提示缺少 SmolVLM2？** 在「模型训练 → 底模路径」展开「模型目录结构建议」，点击「打开文件夹」查看运行 Studio 的电脑上的 `models/`。若两个目录已并列存在，直接按第 3.2 节核对两处引用，无需重命名或重新下载。缺少 SmolVLM2 时才执行第 3.1 节第二条命令。

## 1. 模型存放位置

训练底模放在项目根目录的 `models/` 下。项目配置中的相对路径以项目根目录为基准。

```text
RobotWorkStation/
└── models/
    ├── smolvla_base/          # 每个模型一个独立子目录
    │   ├── config.json
    │   ├── model.safetensors
    │   └── ...
    ├── SmolVLM2-500M-Video-Instruct/  # SmolVLA 的视觉语言模型、处理器和分词器
    ├── pi05_base/
    ├── GR00T-N1.5-3B/
    ├── GR00T-N1.7-3B/        # 仅备料，工作台尚无 N1.7 策略
    ├── hub/                   # Hugging Face 分词器和处理器缓存
    └── lerobot/               # LeRobot 本地缓存与标定，不是模型权重
```

约定：

- 一个模型一个子目录，目录名使用简单的英文、数字、下划线或短横线，不要有空格和中文。
- 模型目录必须包含 `config.json`，以及至少一个权重文件：`model.safetensors`、`pytorch_model.bin`，或分片权重索引 `model.safetensors.index.json` / `pytorch_model.bin.index.json`。
- 单文件 checkpoint（例如 BC 的 `bc.pt`）也可以直接放在 `models/` 或任意本地路径，续训检查会读取归档结构和必需字段。
- `models/lerobot/` 是 LeRobot 的本地缓存和机械臂标定目录（`models/lerobot/calibration`）。不要删除或移动，它和模型权重无关。
- `models/` 已写入 `.gitignore`，不会被提交。不要把模型放进 `data/` 或 `var/`。

## 2. 离线运行约定

`configs/hub/default.yaml` 默认设置 `offline: true` 和 `cache_dir: models`。工作台不会自动补下载缺失的模型或数据集。原生训练和采集均关闭上传。请先在联网机器准备文件，再将 `policy.pretrained` 和 `inference.checkpoint` 指向本地路径。

SmolVLA 的策略权重和视觉语言模型分属两个仓库。下载工具只获取指定仓库的文件，不会跟着配置中的模型 ID 下载另一个仓库。当前底模设置了 `load_vlm_weights: true`，因此离线运行还需要 SmolVLM2 的权重、配置、图像处理器和分词器。

## 3. 下载模型

### 3.1 从魔搭社区下载 SmolVLA 和 SmolVLM2

激活项目环境 `conda activate lerobot`。如果没有 `modelscope` 命令，先执行 `python -m pip install modelscope`。

**第一次下载**需要下面两个仓库。已有其中一个时，只下载缺少的那个。

1. [SmolVLA 策略底模](https://modelscope.cn/models/lerobot/smolvla_base)

```bash
modelscope download --model lerobot/smolvla_base --local_dir models/smolvla_base
```

2. [SmolVLM2-500M-Video-Instruct 视觉语言模型](https://modelscope.cn/models/HuggingFaceTB/SmolVLM2-500M-Video-Instruct)

```bash
modelscope download --model HuggingFaceTB/SmolVLM2-500M-Video-Instruct \
  --local_dir models/SmolVLM2-500M-Video-Instruct
```

### 3.2 让 SmolVLA 从本地加载依赖

在「模型训练 → 底模路径 → 模型目录结构建议」核对工作站上的实际目录。两个文件夹应直接放在同一个 `models/` 下。以下只列关键文件，保留下载的其他文件。

```text
models/
├── smolvla_base/                    ← 在训练页选择这个目录
│   ├── config.json                  ← 修改 vlm_model_name
│   ├── policy_preprocessor.json     ← 修改 tokenizer_name
│   └── model.safetensors
└── SmolVLM2-500M-Video-Instruct/    ← 两处字段都指向这个目录
    ├── config.json
    ├── tokenizer.json
    ├── preprocessor_config.json
    └── model.safetensors
```

1. 在训练页选择 `smolvla`，点「扫描底模」并选择 `models/smolvla_base`。初次进入时路径留空。
2. 展开「模型目录结构建议」，在「配套模型路径」点击「填入建议路径」，或填写项目 `models/` 下实际的 SmolVLM2 目录。两个模型都须是该目录的直接子目录，不能是符号链接。
3. 点「保存配套路径」。工作台先检查模型、权重、分词器与图像处理器，再备份有变化的 JSON 到 `var/model-backups/<底模目录名>/`，把下表两处引用同步改成绝对路径，并重新扫描。迁移到另一台电脑后请按新位置重新保存。

「保存底模路径」单独写入策略 YAML。要手动编辑 JSON 时，保留其他字段和 `load_vlm_weights` 的原值。

| 文件 | 要修改的字段 | 用途 |
|---|---|---|
| `config.json` | 顶层 `vlm_model_name` | 加载视觉语言模型和图像处理器 |
| `policy_preprocessor.json` | `steps` 中 `registry_name` 为 `tokenizer_processor` 的步骤下的 `config.tokenizer_name` | 加载任务指令分词器 |

从项目根目录启动工作台和训练命令时，两处也可统一填写相对路径 `models/SmolVLM2-500M-Video-Instruct`。**训练底模路径仍然是 `models/smolvla_base`**。

若已有完整的 Hugging Face 离线缓存，可保留原仓库 ID。项目默认在 `models/hub/` 查找缓存，设置过 `HF_HOME` 或 `HF_HUB_CACHE` 时需核对实际位置。魔搭的 `--local_dir` 不会自动生成这套缓存结构。

### 3.3 π0.5、GR00T N1.5 和 N1.7 的离线依赖

BC 和 ACT 默认从零训练。下列命令按需选择，已有策略权重时跳过各组第一条下载命令。**完整策略权重通常已含骨干参数**，下表列出 LeRobot 加载时仍需单独读取的资源。

| 策略 | 额外准备 | 当前项目支持范围 |
|---|---|---|
| π0.5 | PaliGemma 分词器 | 有 `pi05` 配置，需单独验证训练 |
| GR00T N1.5 | Eagle 处理器和分词器 | 有 `groot_n15` 配置，LeRobot 0.6.0 已移除 N1.5 支持 |
| GR00T N1.7 | Cosmos-Reason2-2B 分词器、图像和视频处理器 | LeRobot 0.6.0 支持，工作台尚未注册 N1.7，不能套用 N1.5 配置 |

在联网机器的项目根目录使用 [Hugging Face CLI](https://huggingface.co/docs/huggingface_hub/en/guides/cli)。先在模型页接受所需许可，受限仓库用 `hf auth login` 登录。仅在下载终端解除离线限制。按仓库 ID 加载的依赖使用 `--cache-dir`，不能用普通同名文件夹代替缓存。

```bash
unset HF_HUB_OFFLINE TRANSFORMERS_OFFLINE
CACHE="${HF_HUB_CACHE:-${HUGGINGFACE_HUB_CACHE:-${HF_HOME:-$PWD/models}/hub}}"
LEROBOT_CACHE="${HF_LEROBOT_HOME:-${HF_HOME:-$PWD/models}/lerobot}"
```

#### π0.5

[策略预处理配置](https://huggingface.co/lerobot/pi05_base/blob/main/policy_preprocessor.json) 引用 [google/paligemma-3b-pt-224](https://huggingface.co/google/paligemma-3b-pt-224)。加载该策略只需额外缓存分词器及相关配置，无需另下载整套 PaliGemma 权重。

```bash
hf download lerobot/pi05_base --local-dir models/pi05_base
hf download google/paligemma-3b-pt-224 --cache-dir "$CACHE" \
  --include 'tokenizer*' --include '*.model' --include '*.json'
```

#### GR00T N1.5

使用单独的兼容环境（如 LeRobot 0.5.1），不要覆盖当前环境。[旧版处理器](https://github.com/huggingface/lerobot/blob/v0.5.1/src/lerobot/policies/groot/processor_groot.py) 在 `HF_LEROBOT_HOME` 下按仓库 ID 寻找 [Eagle 资源](https://huggingface.co/lerobot/eagle2hg-processor-groot-n1p5)。默认路径里连续两层 `lerobot` 是预期结构。模型实现代码由对应版本的 LeRobot 提供。

```bash
hf download nvidia/GR00T-N1.5-3B --local-dir models/GR00T-N1.5-3B
hf download lerobot/eagle2hg-processor-groot-n1p5 \
  --local-dir "$LEROBOT_CACHE/lerobot/eagle2hg-processor-groot-n1p5"
```

#### GR00T N1.7

以下命令仅用于准备 [N1.7 权重](https://huggingface.co/nvidia/GR00T-N1.7-3B) 和 [Cosmos 处理器](https://huggingface.co/nvidia/Cosmos-Reason2-2B/tree/main)。本机 LeRobot 0.6.0 从完整 N1.7 checkpoint 恢复时默认不单独加载骨干权重。若单独初始化骨干并启用 `load_backbone_weights=True`，再去掉第二条命令的 `--include` 限制下载完整 Cosmos。

```bash
hf download nvidia/GR00T-N1.7-3B --local-dir models/GR00T-N1.7-3B
hf download nvidia/Cosmos-Reason2-2B --cache-dir "$CACHE" \
  --include '*.json' --include '*.jinja' --include '*.txt' --include '*.model'
```

迁移时同时复制所选策略目录及对应缓存，保留缓存内部的相对符号链接和 `blobs/`、`refs/`、`snapshots/`。离线端若自定义了缓存环境变量，应指向迁移后的位置。底模快检不验证这些外部处理器能否加载，正式训练前需在对应版本环境离线试加载。

### 3.4 拷贝到离线机器

使用第 3.2 节的相对路径时，两个目录可以一起迁移。先在联网机器的项目根目录打包，`-h` 会把符号链接指向的实际文件打进归档。

```bash
tar -chzf smolvla-offline.tar.gz -C models smolvla_base SmolVLM2-500M-Video-Instruct
```

将归档复制到目标机器的项目根目录，确认同名目录中没有需要保留的修改，再解压并执行第 5 节检查。

```bash
mkdir -p models
tar -xzf smolvla-offline.tar.gz -C models
```

## 4. 在配置中引用本地模型

| 用途 | 配置键 | 配置文件 | 示例 |
|---|---|---|---|
| 训练底模 / 微调起点 | `policy.pretrained` | `configs/policy/<policy>.yaml` | `models/smolvla_base` |
| 离线推理 / 评估 | `inference.checkpoint` | `configs/inference/<policy>.yaml` | `models/smolvla_base` 或训练输出目录 |

SmolVLA 默认使用 `models/smolvla_base`。其他策略的 `policy.pretrained` 默认为 `null`。命令行覆盖只对当次运行生效。要长期使用某个底模，在工作台「模型训练」页点击「保存底模路径」，或在配置中心编辑相应 YAML。推理时在「Checkpoint 路径」填写训练输出目录中的 `pretrained_model/` 或 BC 的 `bc.pt`。

## 5. 检查底模和外部依赖

检查当前配置使用的底模、续训文件及推理 checkpoint，未配置的路径会跳过。

```bash
PYTHONPATH=src python -m ilbench.models policy=smolvla
```

| 结果 | 下一步 |
|---|---|
| `[ok]` 且没有外部依赖警告 | 当前文件通过快检。 |
| `[ok]` 但有 `warning` | 底模通过检查，外部依赖可能仍缺失。核对第 3.2 节两处引用和 SmolVLM2 目录。 |
| `[missing]` | 核对路径、大小写和目录层级。 |
| `[incomplete]` | 根据提示补齐配置、权重分片或处理器文件，核对策略类型。 |



## 7. 常见问题

- **重新下载后又提示缺少 SmolVLM2**，检查下载工具是否覆盖了第 3.2 节修改的两个 JSON 文件。使用旧 checkpoint 推理时，也要检查其中保存的引用。
- **下载中断或返回 401 / 403**，核对网络、磁盘空间、仓库访问权限和许可，再重试原命令。不要删除整个 `models/` 目录，其中可能包含机械臂标定。
- **显存不足**，先减小 `train.batch_size`，再运行第 6.2 节的小步数试跑。
- **找不到 checkpoint**，在 `logging.output/native/checkpoints/` 下查找实际步数目录，替换推理示例中的 `020000`。
