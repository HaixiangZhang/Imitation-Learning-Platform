# 环境安装与离线检查

从仓库根目录操作。已有环境先运行第 3 节的检查，按需补装。安装包、浏览器和模型需要联网或预先准备离线副本。项目运行时默认离线。

## 1. Python 与 Conda

推荐使用一个名为 `lerobot` 的 Conda 环境。项目要求 Python ≥3.10，本机 LeRobot 0.6.0 的安装元数据要求 Python ≥3.12。以下以 Linux 和 Python 3.12 为例。

```bash
# 先安装 Miniconda 或 Miniforge。已有同名环境时跳过创建。
conda create -n lerobot python=3.12 pip -y
conda activate lerobot
python -m pip install -e '.[server,test]' packaging
```

这一步包含 PyYAML、ruamel.yaml、NumPy、PyTorch、FastAPI、Uvicorn 及测试依赖。仅使用 Studio、配置与评估可去掉 `,test`，此时无需 PyTorch。机器人、独立策略服务和测试依赖组会安装 PyTorch。检查脚本使用 `packaging`，Python 3.10 还需 `python -m pip install tomli`。

按角色追加安装，未用的功能可跳过。下表给出本机环境参考，便于定位版本差异。首次安装优先按下方依赖组执行。

| 组件 | 本机参考版本 |
| --- | --- |
| Python / NumPy / PyTorch | 3.12.13 / 2.2.6 / 2.10.0 |
| FastAPI / Uvicorn | 0.139.2 / 0.51.0 |
| LeRobot / PyAV / pyserial / Dynamixel SDK | 0.6.0 / 15.1.0 / 3.5 / 3.8.4 |
| Node.js | 20.20.2 |

### 按用途安装

| 用途 | 在同一环境执行 |
| --- | --- |
| 采集、数据集、BC / ACT 训练 | `python -m pip install -e '.[robot]' 'lerobot[hardware,training]==0.6.0'` |
| SmolVLA 或 π0.5 | 完成上一行，再按需安装 `python -m pip install 'lerobot[smolvla]==0.6.0'` 或 `python -m pip install 'lerobot[pi]==0.6.0'` |
| 独立策略服务 | `python -m pip install -e '.[inference]'`，另装所用策略的后端依赖 |
| GR00T N1.5 | 另建环境核对旧版 LeRobot 兼容性，见[模型教程](MODELS.md)。请勿在主环境降级 |

`robot` 组含 LeRobot、PyAV、pyserial、Dynamixel SDK。LeRobot 0.6.0 的数据集和训练依赖需通过额外选项安装。该版本是本机参考，项目未锁定全部 Python 依赖。可用 `python -m pip check` 检查依赖冲突。

- Linux 采集前检查串口和视频设备的用户权限，以及 OpenCV 的 `cv2` 模块。TorchCodec 需要匹配 PyTorch 和 FFmpeg 动态库，读取视频时项目可回退到 PyAV。
- GPU 训练另需匹配的显卡驱动和 PyTorch 构建。用 `python -c "import torch; print(torch.__version__, torch.cuda.is_available())"` 单独核实。普通配置检查无需 GPU。

## 2. 前端

安装带 npm 的 Node.js 20.19+（20.x）或 ≥22.12，版本范围来自前端锁文件。Vue、Vite、TypeScript 等由 npm 统一安装。

```bash
cd web
npm ci
npm run build
cd ..
```

构建生成 `web/dist/`，供 `ilbench-studio` 直接提供页面。开发时可在 `web/` 执行 `npm run dev`。仅做端到端测试时需额外在该目录运行 `npx playwright install --with-deps chromium`。

启动时在仓库根目录执行 `ilbench-studio`，浏览器打开 <http://127.0.0.1:8765>。开发服务器默认将 `/api` 转发到本机 8765 端口。

## 3. 检查当前环境

```bash
python scripts/check_env.py
python scripts/check_env.py --web --robot --test
python scripts/check_env.py --policy smolvla
```

默认检查当前解释器、项目命令是否在 PATH 中、基础及 server 包版本和 YAML 组合。独立策略服务的快捷命令缺失只警告，仍可按[部署说明](USAGE.md#6-远程推理)使用模块启动。选项可组合。退出码 0 表示所选检查通过，1 表示有缺项或检查失败，2 表示用法错误。

- `--web` 检查 Node、npm、前端直接依赖目录和构建入口。缺项按第 2 节重装或构建。
- `--robot` 检查采集与训练命令、机器人依赖、OpenCV 和常用数据集包，`--test` 增加 Python 测试依赖。缺项按第 1 节补装。
- `--policy` 按下表选择策略，检查 PyTorch，并优先核对 YAML 的 `policy.pretrained`，未填写时检查约定目录。SmolVLA 外部依赖警告也返回 1。通过后仍需保存未配置的底模路径。

检查不下载、不打开设备、不加载权重。包元数据和文件检查不能验证动态库、实际训练、模型后端兼容性、所有外部分词器或前端构建是否最新。

## 4. 底模速查

联网准备模型时，按来源安装 `python -m pip install modelscope` 或 `python -m pip install huggingface_hub`（提供 `hf` 命令）。只准备所选策略。默认路径相对项目根目录，下载命令、受限仓库许可、缓存迁移与配套路径设置见[模型教程](MODELS.md)。

| 策略 | 仓库 ID | 本地目标 |
| --- | --- | --- |
| `bc` | 从零训练无需底模 | 推理使用训练生成的 `bc.pt` |
| `act` | 默认无策略底模 | 按训练配置另核对视觉骨干缓存 |
| `smolvla` | `lerobot/smolvla_base` | `models/smolvla_base/` |
| ↳ 配套视觉语言模型 | `HuggingFaceTB/SmolVLM2-500M-Video-Instruct` | `models/SmolVLM2-500M-Video-Instruct/` |
| `pi05` | `lerobot/pi05_base` | `models/pi05_base/` |
| ↳ 分词器 | `google/paligemma-3b-pt-224` | HF 缓存，默认 `models/hub/` |
| `groot_n15` | `nvidia/GR00T-N1.5-3B` | `models/GR00T-N1.5-3B/` |
| ↳ 处理器 | `lerobot/eagle2hg-processor-groot-n1p5` | `models/lerobot/lerobot/eagle2hg-processor-groot-n1p5/` |
