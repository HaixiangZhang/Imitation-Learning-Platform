# RobotWorkStation 待办清单

> 基线版本：**v1.1.0**（2026-12-11）；集成版本：**v1.2.0**（2026-12-13）
> 本轮验证：`PYTHONPATH=src pytest -q` → **163 passed**；`cd web && npm run build` → **构建通过**。
> 发布规则：见 [AGENTS.md](../AGENTS.md) 第 6 节。日常改动推送到 `feat/`、`fix/`、`docs/` 等分支，不直接推送 `main`；每次推送注明版本号和改动内容。
>
> v1.2.0 进展：P0 2.1–2.8 已完成；3.1、3.2、3.4、3.5、3.6 已完成；4.1–4.3、5.1、5.4 已完成。剩余项继续按里程碑推进。

状态图例：`[x]` 已完成，`[ ]` 待办。

## 1. 当前状态

### 1.1 已具备的能力

- 9 个前端页面：工作台、环境准备、数据采集、数据集检查、训练、推理、评估、运行记录、配置中心。
- 5 类任务：`record`、`inspect`、`train`、`inference`、`evaluate`，统一由单任务 runner 执行，SSE 推送日志。
- 配置中心：参数树与 YAML 源码双向联动，保留注释、定位行号、保存前校验、冲突检测、备份到 `var/config-backups/`。
- 数据质量：采集后自动生成 `quality.json`、`split.json`、`manifest.json`，记录数据集 fingerprint 和操作者/场景/备注。
- 视频流：本机 MJPEG 预览、外部推流、可选 ingest token、远程转发接口。
- 硬件：DM 从臂、Dynamixel 主臂、标定、遥操作、只读硬件检查、采集夹爪命令通道。

### 1.2 本轮新增并已验证

- [x] `src/ilbench/data/quality.py`：fps、camera feature、episode 长度、NaN/Inf、动作范围、时间间隔、视频文件/解码检查，生成 `meta/` 指纹。
- [x] `inspect_dataset` 统一产出 `quality.json`、`split.json`、`manifest.json`；split 失败时保留质量报告并给出 warning。
- [x] 采集后自动检查：`record.auto_inspect`，质量不通过时进程返回非零。
- [x] 采集元数据：`record.operator`、`record.scene`、`record.notes` 写入 manifest。
- [x] 采集夹爪控制：`POST /api/jobs/{id}/gripper`、`JobService.set_gripper`、运行记录页按钮。
- [x] 视频流 ingest token、`mode: push`、远程转发入口。
- [x] 配置中心服务端测试：workspace、patch 注释保留、preview 非法草稿、save 备份/冲突、路径逃逸、impact。
- [x] 文档同步：README、STUDIO、API、USAGE 已补充质量检查、夹爪、推流和自动检查说明。

## 2. P0：正确性与安全

### [ ] 2.1 修复运行日志流的 offset 与 UTF-8 截断

- 问题：`detail` 只返回 `tail()` 的最后 60KB，前端却用这段 tail 的长度作为 SSE `offset`；日志超过 60KB 时会从文件中段重读，造成重复或错位。SSE 按字节切片后整体 `decode(errors='replace')`，中文跨块会乱码。
- 位置：[JobsView.vue](../web/src/views/JobsView.vue#L61-L83)、[logs.py](../src/ilbench/server/jobs/logs.py#L7-L12)、[routes_jobs.py](../src/ilbench/server/api/routes_jobs.py#L85-L99)。
- 方案：`detail` 返回真实 `log_size`，SSE 从完整文件的正确 offset 开始；使用增量 UTF-8 解码或按完整行发送；前端日志缓冲设置上限。
- 验收：超过 60KB 的中文日志无重复、无乱码；断开重连后从正确位置继续。

### [ ] 2.2 配置加载阶段补齐跨字段校验

- 现状：`validate()` 只检查 `train.steps/batch_size/lr`。数据集检查阶段已经检查 fps 和 camera feature，但配置加载、保存和“校验配置”阶段仍不检查 `camera.keys` 与 `camera.devices` 的对应关系、主从串口互斥、safety 限位维度。
- 位置：[loader.py](../src/ilbench/config/loader.py#L32-L39)、[params.py](../src/ilbench/hardware/dm_arm/params.py#L26-L81)、[quality.py](../src/ilbench/data/quality.py#L95-L135)。
- 方案：把纯配置校验下沉到 config 层，`/api/validate`、`/api/config/preview`、`save`、`launch` 共用；串口/相机节点存在性仍留在硬件启动阶段，避免校验时打开设备。
- 验收：错误的 `camera.keys`、相机 fps、主从串口相同、safety 维度不匹配能在“校验配置”阶段直接报出，且不触碰硬件。

### [ ] 2.3 配置保存原子性、并发锁和受保护字段统一

- 现状：逐文件 `os.replace`，第二个文件失败会留下半套配置；没有并发锁，两个标签页可能同时通过 hash 检查；`config_service` 与 `config_editor_service` 的受保护字段口径不一致。
- 位置：[config_editor_service.py](../src/ilbench/server/services/config_editor_service.py#L283-L317)、[config_service.py](../src/ilbench/server/services/config_service.py#L6-L17)。
- 方案：进程内锁；保存前全量预校验；先写所有临时文件再统一替换；只允许保存当前 workspace 引用到的文件；统一 `PROTECTED_FIELDS`。
- 验收：并发保存只有一个成功或明确返回 409；任一文件写入失败后磁盘内容不变；受保护字段在 validate/preview/save 三处行为一致。

### [ ] 2.4 任务与服务生命周期收尾

- 现状：服务退出没有停止子进程和相机；`stop` 只发送 SIGTERM，没有 SIGKILL 升级；`JobStore.all()` 遇到一个损坏的 `job.json` 会让整个 `/api/jobs` 返回 500。
- 位置：[app.py](../src/ilbench/server/app.py#L27-L69)、[runner.py](../src/ilbench/server/jobs/runner.py#L15-L49)、[store.py](../src/ilbench/server/jobs/store.py#L28-L32)。
- 方案：应用 lifespan shutdown 时关闭 stream 和 runner；SIGTERM 等待超时后 SIGKILL；store 单条容错，坏记录跳过并记录日志。
- 验收：Ctrl+C 退出后无残留任务进程和相机占用；损坏一个 `job.json` 不影响其他运行记录。

### [ ] 2.5 收紧本地服务信任边界

- 现状：500 错误直接回传 `str(exc)`；422 只返回 “Invalid request”；终端 WebSocket 只校验 hostname，任意 localhost 端口的页面都能连接；推流 ingest token 已实现但默认留空。
- 位置：[app.py](../src/ilbench/server/app.py#L54-L69)、[routes_terminal.py](../src/ilbench/server/api/routes_terminal.py#L49-L52)、[stream/service.py](../src/ilbench/stream/service.py#L139-L150)。
- 方案：增加 `TrustedHostMiddleware`；终端 WS 校验完整 Origin/端口或一次性 token；推流默认要求 token，或明确只允许本机 Origin；500 返回 request id 并写服务端日志；422 返回字段级错误。
- 验收：其他 localhost 端口无法连接终端 WS；非本机 Host 被拒绝；错误响应不泄露本机路径。

### [ ] 2.6 最小依赖下测试可收集

- 现状：`tests/test_stream.py` 顶部直接 `import fastapi`，`tests/test_workflow.py` 顶部直接 `import torch`；只装基础依赖时 pytest 在 collection 阶段失败。
- 位置：[test_stream.py](../tests/test_stream.py#L2)、[test_workflow.py](../tests/test_workflow.py#L1)、[pyproject.toml](../pyproject.toml#L10-L15)。
- 方案：可选依赖入口改为 `pytest.importorskip`；CI 分 base/server/robot 三档。
- 验收：未安装 server/robot 依赖时测试显示 skip，而不是 collection error。

### [ ] 2.7 采集确认校验先于停止预览

- 现状：`/api/launch` 在 `record` 分支先 `stream.stop()`，再进 `JobService.launch` 校验 `confirm`；未确认的请求也会停掉相机预览。
- 位置：[routes_jobs.py](../src/ilbench/server/api/routes_jobs.py#L33-L41)。
- 方案：先校验 `confirm` 和参数，再停止预览。
- 验收：未确认请求返回 400，且预览连接保持。

### [ ] 2.8 夹爪命令只允许运行中的采集任务

- 现状：`set_gripper` 只检查 `job.gripper` 字段；已完成或失败的采集任务仍可写入 `gripper.txt`，非采集任务返回 400 但错误信息不够明确。
- 位置：[job_service.py](../src/ilbench/server/services/job_service.py#L142-L152)。
- 方案：校验 `action == 'record'` 且 `status == 'running'`；非运行任务返回明确错误。
- 验收：已完成/失败/非采集任务都不能写夹爪命令。

## 3. P1：结果闭环与可观测性

### [ ] 3.1 统一任务结果模型

- 现状：`quality.json` 和 `manifest.json` 已经生成，但运行记录页只展示日志、metrics 和文件路径；数据集检查页不读取质量报告；评估只打印成功率；推理只写 `predictions.json`。
- 位置：[job_service.py](../src/ilbench/server/services/job_service.py#L154-L163)、[JobDetail.vue](../web/src/components/JobDetail.vue#L78-L108)、[quality.py](../src/ilbench/data/quality.py#L154-L209)、[inference.py](../src/ilbench/inference.py#L9-L24)、[evaluate.py](../src/ilbench/evaluate.py#L12-L17)。
- 方案：定义统一的 `output/result.json`（action、summary、metrics、artifacts、quality、split、fingerprint、config、版本信息）；新增 `GET /api/jobs/{id}/result`；前端按 action 渲染结果卡。
- 验收：`record`/`inspect`/`train`/`inference`/`evaluate` 五类任务都有结构化摘要；质量错误/warning、episodes、fingerprint、split 可直接查看。

### [ ] 3.2 指标图表支持多策略

- 现状：`JobDetail` 的指标表已经按实际 key 渲染，但 `MetricChart` 仍硬编码 `val_mse`，原生 ACT/SmolVLA 的指标无法绘图。
- 位置：[MetricChart.vue](../web/src/components/MetricChart.vue#L8-L43)、[JobDetail.vue](../web/src/components/JobDetail.vue#L20-L23)。
- 方案：允许选择任意数值型 metric；原生策略统一写 `metrics.jsonl` 或 `result.metrics`。
- 验收：至少能切换 `val_mse`、`loss`、`success_rate`、`latency_ms` 等指标。

### [ ] 3.3 任务元数据可复现

- 现状：`job.json` 只有 command/output；数据集 fingerprint 已写入 manifest，但没有进入任务记录；配置快照、Git commit、Python/包版本没有统一记录。
- 位置：[job_service.py](../src/ilbench/server/services/job_service.py#L114-L124)、[quality.py](../src/ilbench/data/quality.py#L184-L209)、[snapshot.py](../src/ilbench/config/snapshot.py)。
- 方案：任务创建时记录 resolved config hash、dataset fingerprint、git commit、Python/关键包版本；结果页展示并在结果 JSON 中保留。
- 验收：任一运行记录能回答“用了哪份配置、哪版数据、哪版代码”。

### [ ] 3.4 运行记录列表与日志性能

- 现状：`/api/jobs` 每次读取所有 `job.json`；JobsView 同时有 5 秒列表轮询、3 秒详情轮询和 SSE；SSE 生成器使用同步文件 IO；前端 `streamedLog` 无上限。
- 位置：[store.py](../src/ilbench/server/jobs/store.py#L28-L32)、[JobsView.vue](../web/src/views/JobsView.vue#L61-L170)、[routes_jobs.py](../src/ilbench/server/api/routes_jobs.py#L85-L99)。
- 方案：分页和筛选（action/status/policy）；SSE 收敛为单通道；前端页面隐藏时暂停轮询；日志缓冲限长。
- 验收：数百条运行记录下列表仍可快速加载；长时间训练不会让前端内存持续增长。

### [ ] 3.5 运行时诊断与健康状态

- 现状：环境准备页快捷命令硬编码 `python`，可能和服务端不是同一个环境；`/api/health` 只返回 `{ok: true}`。
- 位置：[EnvironmentView.vue](../web/src/views/EnvironmentView.vue#L11-L117)、[app.py](../src/ilbench/server/app.py#L50-L52)。
- 方案：新增 `/api/runtime`，返回服务端解释器、Python 版本、关键包版本、CUDA/GPU、项目根、离线状态、串口/相机探测；环境页显示服务端解释器并提供对应命令。
- 验收：用户能确认“网页执行的 Python”和“服务端运行的 Python”是否一致。

### [ ] 3.6 全局错误、连接状态和请求超时

- 现状：`studio.error` 没有被页面消费，服务未启动时页面可能空白；`client.ts` 没有超时和 abort。
- 位置：[studio.ts](../web/src/stores/studio.ts#L25-L46)、[client.ts](../web/src/api/client.ts#L1-L12)。
- 方案：顶部显示健康状态和全局错误 banner；fetch 加 `AbortController` 超时；统一错误 toast。
- 验收：服务断开时页面有明确提示，请求不会无限挂起。

## 4. P1：配置中心体验

### [ ] 4.1 保存共享文件前展示影响范围

- 后端已有 `/api/config/impact`，前端尚未调用。保存共享文件前应展示受影响的策略列表并要求确认。
- 位置：[routes_config.py](../src/ilbench/server/api/routes_config.py#L47-L49)、[ConfigView.vue](../web/src/views/ConfigView.vue#L61-L135)。

### [ ] 4.2 保存冲突恢复与编辑保护

- 现状：409 只弹 toast，没有“重新加载/保留我的修改/查看差异”；保存成功后整页 reload 会丢当前位置；没有 Ctrl+S 和未保存离开提示。
- 位置：[useConfigEditor.ts](../web/src/composables/useConfigEditor.ts#L176-L203)、[ConfigView.vue](../web/src/views/ConfigView.vue#L126-L132)。

### [ ] 4.3 参数树搜索、过滤和折叠

- 现状：完整平铺树，参数多时难定位。建议增加搜索、按 tag/文件过滤、只看已修改、全部折叠/展开。
- 位置：[ConfigTree.vue](../web/src/components/ConfigTree.vue#L91-L154)。

### [ ] 4.4 组合与影响计算缓存

- 现状：`_usage()` 每次 workspace/preview 都重新组合所有策略；任何一个策略配置损坏会让配置中心整体不可用。
- 位置：[config_editor_service.py](../src/ilbench/server/services/config_editor_service.py#L176-L228)。
- 方案：按文件 mtime 缓存组合结果；单个策略失败只影响该策略并给出提示。

### [ ] 4.5 YAML 最小 diff 回归测试与 per-file undo

- 现状：`source.patch` 解析整份文档再 dump；已有注释保留测试，但缺少“只改目标行、其余文本不变”的回归测试；切换文件会重建编辑器状态，undo 历史丢失。
- 位置：[source.py](../src/ilbench/config/source.py#L91-L112)、[YamlEditor.vue](../web/src/components/YamlEditor.vue#L115-L130)。

## 5. P2：前端工程化与功能补全

### [ ] 5.1 终端组件升级

- 现状：`TerminalPanel` 会剥掉 ANSI，输入只支持单行，也从不发送 resize，但后端已经支持 resize。
- 位置：[TerminalPanel.vue](../web/src/components/TerminalPanel.vue#L21-L119)、[routes_terminal.py](../src/ilbench/server/api/routes_terminal.py#L108-L113)。
- 方案：xterm.js + fit addon，支持多行、粘贴、Unicode 和窗口尺寸同步。

### [ ] 5.2 API 类型生成与前端测试

- 从 `/openapi.json` 生成 `api/types.ts`，避免手工类型漂移。
- 增加 vitest 覆盖 composables/stores，Playwright 覆盖主流程 smoke；CI 跑 `pytest + npm run build`。

### [ ] 5.3 构建体积与文档一致性

- `ConfigView` 构建后约 440KB，主要是 CodeMirror；可考虑按需加载或 manualChunks。
- `docs/DESIGN.md` 仍写 Hydra，实际是 PyYAML loader；建议标注“设计参考”或更新为当前实现。
- `record.post_record` 在 `auto_inspect=false` 时提示“仅生成 manifest.json”，实际也会写 `quality.json`，需要修正文案。

### [ ] 5.4 数据集质量面板

- 现有 `quality.json` 已包含 episodes、bad、errors、warnings、fingerprint，但前端没有展示。建议在数据集检查页或运行结果页增加质量面板和 episode 表。
- 位置：[quality.py](../src/ilbench/data/quality.py#L154-L175)、[InspectView.vue](../web/src/views/InspectView.vue#L209-L254)。

### [x] 5.5 采集前预检接口

- 新增只读 `/api/hardware/preflight`：检查串口存在性、主从串口互斥、相机节点、关节反馈，不下发动作；RecordView 在 `/api/jobs` 启动前调用，失败时阻止采集并展示每条 `checks`。
- 采集任务 `record.main` 也在启动 `lerobot-record` 前做同样的关节反馈检查，缺失电机直接报错并提示检查 24V 电源、CAN 线、串口和电机 ID；LeRobot 运行期报错不吞掉。
- 位置：[preflight_service.py](../src/ilbench/server/services/preflight_service.py)、[feedback.py](../src/ilbench/hardware/dm_arm/feedback.py)、[record.py](../src/ilbench/data/record.py)。

### [x] 5.7 相机扫描、测试与绑定

- 新增 `GET /api/cameras/scan`、`POST /api/cameras/test`、`POST /api/cameras/bind`；绑定写入 `configs/camera/<group>.yaml`，保留注释、备份后原子替换，fps 必须与 `record.fps` 一致。
- RecordView 实时画面常显，新增「测试相机」按钮打开 `CameraTestDialog`：自动扫描、单帧预览、填写名称/分辨率/fps/设备后绑定保存。
- 位置：[cameras.py](../src/ilbench/hardware/cameras.py)、[camera_binding.py](../src/ilbench/config/camera_binding.py)、[CameraTestDialog.vue](../web/src/components/CameraTestDialog.vue)。

### [ ] 5.6 运行对比与多 seed 实验

- 按策略/seed 汇总成功率、MSE、延迟，导出 CSV/Markdown；对齐 DESIGN 第 9 节。
- 多 seed 批量实验依赖统一结果模型和任务队列，建议在 3.1 完成后再做。

## 6. 验证命令

```bash
PYTHONPATH=src pytest -q
cd web && npm run build
```

涉及硬件或真实数据集时额外执行目标环境验证；单元测试不得打开真实串口或驱动电机。

## 7. 建议里程碑

1. **M1 稳定性**：完成 P0 2.1–2.8，补对应测试。
2. **M2 结果闭环**：完成 3.1–3.4，让五类任务都有可读结果。
3. **M3 配置与可观测性**：完成 3.5–3.6、4.1–4.5。
4. **M4 工程化与功能**：完成 5.1–5.6，并把前端测试纳入 CI。

每次推进按 [AGENTS.md](../AGENTS.md) 第 6 节发布：独立分支、版本号、改动说明，不直接推送 `main`。
