# Robot Learning Studio

本地机器人模仿学习工作台。基于 LeRobot 数据集与策略后端，提供 BC、ACT、SmolVLA、π0.5、GR00T N1.5 插件入口，以及 FastAPI 服务和 Vue 前端。

## 快速开始

```bash
conda activate lerobot
pip install -e '.[robot,test,server]'
pytest -q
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

串口、相机、夹爪零位统一在 `configs/robot/dm_follower.yaml`、`configs/teleoperator/dm_leader.yaml`、`configs/camera/dm_arm.yaml` 配置；动作限位在 `configs/safety/dm_arm.yaml`，由从臂驱动强制执行。采集时长、续录、夹爪命令文件和自动检查在 `configs/record/default.yaml`。采集结束后自动生成 `quality.json`、`split.json` 和 `manifest.json`。切换通用设备使用 `robot=default teleoperator=default camera=dual`。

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
├── configs/                  # 实验配置，按 policy 联动
├── docs/                     # 设计、使用说明、服务端说明
├── src/ilbench/
│   ├── config/               # 配置加载与快照
│   ├── data/                 # 数据集读取、划分、采集、检查
│   ├── hardware/dm_arm/      # DM 从臂、Dynamixel 主臂、标定与硬件检查
│   ├── policies/             # 策略插件与注册表
│   ├── runtime/              # 安全门控与控制循环
│   ├── server/               # FastAPI 服务、任务编排、静态资源
│   └── paths.py              # 项目路径解析
├── tests/
├── var/                      # 运行时产物，gitignore
└── web/                      # Vue 前端
```

## 文档

- [开发约定](AGENTS.md)
- [设计说明](docs/DESIGN.md)
- [模型下载与使用教程](docs/MODELS.md)
- [使用说明](docs/USAGE.md)
- [服务端说明](docs/STUDIO.md)
- [API 接口](docs/API.md)

## 说明

本工程默认离线运行：不自动从 Hugging Face Hub 下载模型或数据集，也不上传。默认硬件配置为 DM 单从臂 + Dynamixel 主臂，串口和相机在 `configs/robot/dm_follower.yaml`、`configs/teleoperator/dm_leader.yaml`、`configs/camera/dm_arm.yaml` 中统一管理；切回通用设备使用 `robot=default teleoperator=default camera=dual`。原生模型兼容性、真实数据集和 GPU 仍需在目标环境验证。
