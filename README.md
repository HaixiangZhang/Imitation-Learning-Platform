# ILBench · 机器人模仿学习实验平台

Robot Imitation Learning Platform · v1.8.7

ILBench 在本机完成机械臂数据采集、质量检查、策略训练、推理和实验评估。FastAPI 与 Vue 3 提供 Studio 界面，CLI 复用相同的业务模块。默认使用 DM 从臂、Dynamixel 主臂和 OpenCV 相机。

[v1.8.7 改动记录](CHANGELOG.md) · 训练权重按模型运行保存到 `outputs/train/<模型运行名>/checkpoints/<步数>/`。实验评估可扫描模型目录并查看训练曲线，远程推理支持双端连接。操作见[训练与推理](docs/USAGE.md)。默认使用 CPU。体积对照、策略实测与未验收项见[性能与回归记录](docs/PERFORMANCE.md)。

## 快速开始

首次安装先看[环境安装与底模速查](docs/ENVIRONMENT.md)，按用途创建 Conda 环境、安装依赖并构建前端。已有环境从仓库根目录运行：

```bash
conda activate lerobot
python scripts/check_env.py --web
ilbench-studio
```

打开 [Studio](http://127.0.0.1:8765) 或 [API 预览](http://127.0.0.1:8765/docs)。服务监听本机，端口可用 `STUDIO_PORT` 调整。拉取前端更新后执行 `(cd web && npm ci && npm run build)`，服务不会自行重建静态页面。

使用设备前核对串口、相机、标定与限位。真机跟随会主动对齐，保持期间仍使能。先做只读检查，运动需现场确认。远程只读推理也会发送观测。

## 按任务查阅

| 任务 | 文档 |
| --- | --- |
| 创建环境、检查安装、查询模型 ID | [环境](docs/ENVIRONMENT.md) |
| 下载、迁移底模及配套资源 | [模型](docs/MODELS.md) |
| 采集、检查、训练、部署策略服务、推理、评估与遥操作 | [操作手册](docs/USAGE.md) |
| 查询接口与请求示例 | [ILBench API](docs/API.md) |
| 查找模块、回归用例、双 USB 排障与清理记录 | [架构与交接](docs/DESIGN.md) |
| 开发、验证与发布 | [开发约定](docs/DEVELOPMENT.md) · [待办与现场验收](docs/TODO.md) |
