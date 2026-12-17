# Robot Learning Studio 使用说明

在原 V1 工程上增加本地 Web 工作台，算法代码保持不变。工作台只负责编排、参数与产物展示，不补齐算法限制。

## 启动

```bash
conda activate lerobot
pip install -e '.[robot,test,server]'
ilbench-studio
```

浏览器打开 http://127.0.0.1:8765 。API 文档在 http://127.0.0.1:8765/docs 。可通过 `STUDIO_PORT` 修改端口。仅监听本机（`TrustedHostMiddleware` 只接受 `127.0.0.1`/`localhost`），不应公开到互联网。Linux/macOS 使用进程组停止任务；Windows 未验证。

## 前端

前端是 `web/` 下的 Vue 3 + TypeScript + Vite 工程。开发时：

```bash
cd web
npm install
npm run dev
```

Vite 在 http://127.0.0.1:5173 启动，并把 `/api` 代理到 8765。生产构建：

```bash
cd web
npm run build
```

`ilbench-studio` 会优先托管 `web/dist`，并支持 Vue Router 的 history fallback。未构建前端时 API 仍可用，但浏览器没有界面。**`web/dist` 是静态产物，服务启动时不会自动重建**：拉代码后必须 `npm ci && npm run build`，否则界面仍是旧版本（顶栏版本号标红即为该情况）。

## 页面清单与职责

| 路径 | 页面 | 职责 |
|---|---|---|
| `/` | 工作台 | 产物卡片（`/api/artifacts`）、采集→检查→训练→推理→评估流程条、最近运行记录 |
| `/setup` | 环境准备 | 运行时/硬件信息（可收起）、文档面板、遥操作面板、快捷命令（点击复制） |
| `/record` | 数据采集 | 采集参数、实时 MJPEG 预览、测试相机、现场确认、硬件预检、启动采集 |
| `/inspect` | 数据集检查 | 数据集扫描/路径预览、结构树、质量面板（`quality.json`/`manifest.json`/`split.json`）、启动 inspect |
| `/train` | 模型训练 | 策略切换、训练参数、底模状态与自动检测保存、命令预览、启动训练 |
| `/inference` | 模型推理 | 本地推理 / 远程推理双模式、远端 ping 与单帧预测、真机下发二次确认 |
| `/evaluate` | 实验评估 | trials JSON 路径 + 启动评估，展示成功率 |
| `/jobs` | 运行记录 | 列表分页与筛选、详情、SSE 日志、结果卡、指标图表、夹爪、停止、批量删除 |
| `/config` | 配置中心 | 参数树 ↔ YAML 源码双向联动、定位行号、冲突恢复、影响范围确认、保存 |

### 环境准备页（v1.5.0 重构）

不再内嵌网页终端（`TerminalPanel` 已删除），整页由四块组成：

1. **运行时 / 硬件信息**：`GET /api/runtime` 返回的解释器、Python 版本、项目根、离线状态、关键包、GPU、串口与相机；默认展开，可一键收起，异常项标红。
2. **文档面板**：列出 `docs/*.md`，点击阅读与纯文本编辑，保存前备份到 `var/docs-backups/`；切文档/重新加载会先确认未保存修改。
3. **遥操作面板**：`leader`（主臂跟随）与 `keyboard`（键盘步进）两种模式；必须勾选现场安全，「演练」默认开启，取消演练需再次确认；面板聚焦时用快捷键步进（每步增量取 `teleop.step`，默认 0.02）。
4. **快捷命令**：Python 环境、硬件检查、模型与底模、项目检查四组命令，**点击即复制**，不执行。

### 遥操作排查与回归检查（v1.5.1）

1. 在「环境准备 → 遥操作」选择模式，点击「只读检查连接」。两路 USB 即使出自同一块转接板也要分别确认。当前配置从臂用 `com-8`，主臂用 `com-7`。换机或重新接线后按实测调整对应 YAML。
2. 从臂检查控制模式反馈。主臂读取 Dynamixel 位置。若出现 `Incorrect status packet`，先停止任务，再按设备规范断电检查主臂通道到首个电机的供电、共地、数据线和接口方向。重新上电后再做只读检查。不要靠反复使能排查。
3. 演练只验证会话与键盘步进，不连接硬件。真机跟随需要主臂反馈完整；键盘真机模式仍会使能从臂并让夹爪回零。
4. 远程推理的只读模式会读取并外发真实观测。单帧预测前应核对接收地址。历史快照如曾含令牌，请在本地检查并轮换相关凭据。

前端在 `web/` 执行 `npm test`、`npm run build` 和 `npm run test:e2e`（需 Playwright Chromium）。`npm run api:check` 需要安装 server 依赖的 Python 环境，检查任务列表生成类型。

## 操作流程

1. **环境准备**：确认解释器与依赖、串口与相机；需要时先跑「测试主臂 / 测试从臂」，再用遥操作面板演练一遍。
2. **数据采集**：填写任务指令、数据集文件名（或本地路径）、续录、采集频率与轨迹数。确认现场安全后点「开始采集」，前端先调 `/api/hardware/preflight`，通过后才启动任务；采集会主动停止预览释放相机。录制中可在运行记录页控制夹爪。
3. **数据集检查**：选择数据集路径，预览结构与质量报告，启动 inspect 生成 `quality.json`、`split.json`、`manifest.json` 与 `result.json`。
4. **模型训练**：选择策略（会重新加载配置并丢弃未提交表单），填写同一数据集与 split.json；需要底模的策略先看右侧「底模状态」，用「自动检测并保存」写入配置；先用少量步数验证链路。高级覆盖是点分键 JSON，例如 `{"+train.extra.num_workers": 2}`。
5. **模型推理**：本地推理填 checkpoint（BC 为 `bc.pt`，原生策略为 `pretrained_model` 目录）与测试帧数；远程推理填远端地址，先做连通性测试，再决定是否勾选真机下发。
6. **实验评估**：填写真实试验结果 JSON 路径，格式见 [USAGE.md](USAGE.md)。
7. **运行记录**：查看状态、日志、结果卡、指标和产物路径；停止按钮终止进程组（不是硬件急停）；可批量删除整条记录。一次仅运行一个任务。
8. **配置中心**：左侧参数树与右侧 YAML 源码双向联动，点击参数定位行号；保存前校验、检测冲突、提示共享文件影响范围，备份到 `var/config-backups/`；受保护字段（`policy`、`policy.plugin`、`backend.train_command`、`inference.execute`）只读。

所有任务输出保存在 `var/jobs/<id>/output`，命令和状态在 `job.json`，日志在 `console.log`，结构化结果在 `result.json`。无模拟数据。原生模型兼容性、真实数据集、GPU 和硬件仍需在目标环境验证。

## 前端约定

- 页面只做编排；API 调用在 `web/src/api/`，格式化在 `lib/format.ts`，字段表单在 `lib/config.ts` 的 `useConfigForm`，跨页状态在 `stores/studio.ts`。
- `api/client.ts` 默认 15s 超时、支持 `AbortController`，错误统一为 `ApiError` 并弹 toast（`silent: true` 时由调用方就地展示）；同一条错误 4 秒内不重复弹。
- 顶栏显示服务连接状态（10s 轮询，页面可见时才查）与前后端版本一致性；服务断开或页面级错误时出现全局 banner，可「重新连接」。

## 接口

服务端按 `api → services → jobs/core` 分层，HTTP 层只做参数校验和序列化。完整接口见 [API.md](API.md)（47 个 HTTP + 1 个 WebSocket）。运行日志通过 `/api/jobs/{id}/logs` 以 SSE 推送，前端只在任务运行时保持连接；SSE 从完整日志文件的字节偏移续读，跨块中文不会乱码。

### 自定义遥操作（v1.6.0）

环境准备 → 遥操作 → 自定义（主臂 + 键盘夹爪）。先做只读检查，再用默认演练测试按键。此模式忽略主臂 7 号电机，真机跟随仍需主臂 1–6 号和从臂全部电机反馈正常。面板聚焦后按 O 张开一步、C 闭合一步，也可点击对应按钮。每次增量取 teleop.step，松开后保持目标。停止会话后目标清除。真机启动仍会使能从臂并让从臂夹爪回零。
