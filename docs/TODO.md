# RobotWorkStation 待办清单

> 基线版本：**v1.5.0**（2026-12-17）
> 本轮验证：`PYTHONPATH=src pytest -q` → **289 passed**；`cd web && npm run build` → **构建通过**。
> 发布规则：见 [AGENTS.md](../AGENTS.md) 第 6 节。日常改动推送到 `feat/`、`fix/`、`docs/` 等分支，不直接推送 `main`；每次推送注明版本号和改动内容。
>
> 状态口径：勾选表示**已在本仓库代码中落地并有测试覆盖**；只完成一部分的条目保持 `[ ]`，并在条目下用「已落地 / 仍缺」写明边界。

状态图例：`[x]` 已完成，`[ ]` 待办。

## 1. 当前状态

### 1.1 已具备的能力

- 9 个前端页面：工作台、环境准备、数据采集、数据集检查、训练、推理、评估、运行记录、配置中心。
- 6 类任务：`record`、`inspect`、`train`、`inference`、`remote`、`evaluate`，统一由单任务 runner 执行，SSE 推送日志。
- 配置中心：参数树与 YAML 源码双向联动，保留注释、定位行号、保存前校验、冲突检测与恢复、共享文件影响范围确认、备份到 `var/config-backups/`。
- 数据质量：采集后自动生成 `quality.json`、`split.json`、`manifest.json`，记录数据集 fingerprint 和操作者/场景/备注。
- 视频流：本机 MJPEG 预览、外部推流、可选 ingest token、远程转发接口。
- 硬件：DM 从臂、Dynamixel 主臂、标定、遥操作（CLI + Web 会话）、只读硬件检查、采集夹爪命令通道、采集前硬件预检。
- 相机：扫描、单帧测试、绑定/解绑写回配置，绑定后预览即时刷新。
- 推理：本地离线推理（MSE/延迟）、远程推理（HTTP 远端策略服务）、真机下发二次确认。
- 运行记录：统一 `result.json` 结果卡、任意数值指标图表、夹爪控制、批量删除。

### 1.2 历史里程碑（v1.1.0 / v1.2.0）

- [x] 数据质量检查 `src/ilbench/data/quality.py`：fps、camera feature、episode 长度、NaN/Inf、动作范围、时间间隔、视频文件/解码检查，生成 `meta/` 指纹。
- [x] `inspect_dataset` 统一产出 `quality.json`、`split.json`、`manifest.json`；split 失败时保留质量报告并给出 warning。
- [x] 采集后自动检查：`record.auto_inspect`，质量不通过时进程返回非零。
- [x] 采集元数据：`record.operator`、`record.scene`、`record.notes` 写入 manifest。
- [x] 采集夹爪控制：`POST /api/jobs/{id}/gripper`、`JobService.set_gripper`、运行记录页按钮。
- [x] 视频流 ingest token、`mode: push`、远程转发入口。
- [x] 配置中心服务端测试：workspace、patch 注释保留、preview 非法草稿、save 备份/冲突、路径逃逸、impact。
- [x] 文档同步：README、STUDIO、API、USAGE 已补充质量检查、夹爪、推流和自动检查说明。

## 2. P0：正确性与安全

### [x] 2.1 修复运行日志流的 offset 与 UTF-8 截断

- 已落地：`JobService.detail` 返回完整日志字节数 `log_size`；前端 `JobsView` 用它作为 SSE 初始 `offset`；`jobs/logs.py::LogReader` 改为按字节偏移 + 增量 UTF-8 解码（跨块中文不乱码），文件被截断时自动回到 0，结束时 `finish()` 补发残留并 `event: end`；前端日志缓冲 `LOG_LIMIT` 限长。
- 依据：`src/ilbench/server/jobs/logs.py`、`src/ilbench/server/services/job_service.py::detail`、`web/src/views/JobsView.vue`、`tests/server/test_job_logs.py`。

### [x] 2.2 配置加载阶段补齐跨字段校验

- 已落地：新增 `src/ilbench/config/validation.py`，纯结构校验 `camera.devices ↔ camera.keys`、相机 fps 与 `record.fps`、主从串口互斥、`safety` 7 维/等长；`loader.validate()`、`/api/validate`、`/api/config/preview`、`/api/config/save`、`/api/launch` 共用同一入口。设备节点是否存在、关节是否有反馈仍留在 `/api/hardware/preflight` 与采集启动前，校验阶段不碰硬件。
- 依据：`src/ilbench/config/loader.py::validate`、`src/ilbench/config/validation.py`、`tests/test_config_validation.py`。

### [x] 2.3 配置保存原子性、并发锁和受保护字段统一

- 已落地：`config_editor_service.SAVE_LOCK` 进程内锁；`_prepare` 先做 workspace 允许范围、YAML 结构、hash 冲突与整体校验；`_commit` 两阶段写入（先写全部临时文件并备份，再逐个 `os.replace`，失败回滚已替换文件）；`PROTECTED`/`PROTECTED_PREFIXES` 由 `config_service` 统一定义并被编辑器复用。
- 依据：`src/ilbench/server/services/config_editor_service.py`、`tests/server/test_config_editor.py`（含 `test_save_rolls_back_when_replace_fails`、`test_concurrent_save_only_one_wins`、`test_protected_fields_match_config_service`）。

### [x] 2.4 任务与服务生命周期收尾

- 已落地：`app.lifespan` 退出时依次停止遥操作会话、`runner.shutdown()`（SIGTERM→5s→SIGKILL）并关闭 `StreamService`；`JobStore.all()` 单条记录损坏只跳过并写日志。
- 依据：`src/ilbench/server/app.py::_shutdown`、`src/ilbench/server/jobs/runner.py`、`src/ilbench/server/jobs/store.py::all`、`tests/server/test_lifecycle.py`。

### [x] 2.5 收紧本地服务信任边界

- 已落地：`TrustedHostMiddleware`（仅 `127.0.0.1`/`localhost`，可用 `STUDIO_ALLOWED_HOSTS` 追加）；终端 WebSocket 校验完整 Origin（scheme + 回环 host + 端口集合），设置 `STUDIO_TOKEN` 后需带 `?token=` 并用 `hmac.compare_digest` 比对；500 只返回 `request_id`，详情写服务端日志；422 返回字段级 `errors`。
- 依据：`src/ilbench/server/app.py`、`src/ilbench/server/api/routes_terminal.py`、`tests/server/test_terminal_auth.py`。

### [x] 2.6 最小依赖下测试可收集

- 已落地：`tests/test_stream.py` 顶部 `pytest.importorskip('fastapi')`，`tests/test_workflow.py` 顶部 `pytest.importorskip('torch')`；缺可选依赖时显示 skip 而不是 collection error。
- 依据：`tests/test_stream.py`、`tests/test_workflow.py`。

### [x] 2.7 采集确认校验先于停止预览

- 已落地：`routes_jobs.launch` 在 `action == 'record'` 时先调 `JobService.check_launch`（未知 action、未 `confirm`、参数非法都在此拒绝），通过后才 `stream.stop()`。
- 依据：`src/ilbench/server/api/routes_jobs.py::launch`、`src/ilbench/server/services/job_service.py::check_launch`。

### [x] 2.8 夹爪命令只允许运行中的采集任务

- 已落地：`JobService.set_gripper` 依次校验命令白名单、`action == 'record'`、`status == 'running'`、任务带 `gripper` 通道，错误信息直接说明当前 action/status。
- 依据：`src/ilbench/server/services/job_service.py::set_gripper`。

## 3. P1：结果闭环与可观测性

### [x] 3.1 统一任务结果模型

- 已落地：`src/ilbench/result.py` 定义 `result.json`（`action`/`status`/`summary`/`metrics`/`artifacts`/`quality`/`dataset`/`split`/`config`/`versions`），五类任务共用；`GET /api/jobs/{id}/result` 读取；运行记录页 `JobDetail` 渲染结果卡（summary/metrics/quality/artifacts），任务失败也写结构化结果。
- 依据：`src/ilbench/result.py`、`src/ilbench/server/api/routes_jobs.py::job_result`、`web/src/components/JobDetail.vue`、`tests/test_result.py`、`tests/server/test_job_result.py`。

### [x] 3.2 指标图表支持多策略

- 已落地：`MetricChart` 从 `metrics` 里收集全部数值型键，默认优先 `val_mse`、`loss`、`success_rate`、`latency_ms`，并提供下拉切换。
- 依据：`web/src/components/MetricChart.vue`。

### [ ] 3.3 任务元数据可复现

- 已落地：`result.json` 记录配置快照路径与 sha256（`config`）、Python 与 ilbench 版本（`versions`）、数据集 root 与 fingerprint（`dataset`）。
- 仍缺：`job.json` 里没有 Git commit，也没有 resolved config hash，运行记录页无法回答“用了哪版代码”。
- 位置：[job_service.py](../src/ilbench/server/services/job_service.py)、[result.py](../src/ilbench/result.py)。
- 验收：任一运行记录能回答“用了哪份配置、哪版数据、哪版代码”。

### [ ] 3.4 运行记录列表与日志性能

- 已落地：`GET /api/jobs` 支持 `action`/`status`/`policy` 过滤与 `limit`/`offset` 分页（`{items,total,limit,offset}`）；`JobsView` 按页拉取、SSE 日志缓冲限长。
- 仍缺：列表轮询（5s）、详情轮询（3s）与 SSE 三路并存；页面隐藏时未暂停轮询。
- 位置：[store.py](../src/ilbench/server/jobs/store.py)、[JobsView.vue](../web/src/views/JobsView.vue)。
- 验收：数百条运行记录下列表仍可快速加载；长时间训练不会让前端内存持续增长。

### [x] 3.5 运行时诊断与健康状态

- 已落地：`GET /api/runtime` 返回服务端解释器、Python 版本、项目根、离线状态、关键包版本、GPU、串口与相机配置（只读探测，缺 `torch`/`lerobot` 时字段为 `null`）；环境准备页展示这些信息并提供可复制的快捷命令，不再假设网页与终端是同一个 Python。
- 依据：`src/ilbench/server/runtime_info.py`、`src/ilbench/server/api/routes_runtime.py`、`web/src/views/EnvironmentView.vue`、`tests/server/test_runtime.py`。

### [x] 3.6 全局错误、连接状态和请求超时

- 已落地：`api/client.ts` 默认 15s 超时并支持 `AbortController`（`timeoutMs: 0` 不限时），错误统一成 `ApiError` 且 4 秒内不重复弹 toast；`App.vue` 顶栏显示服务连接状态，`studio.error`/离线时出现全局 banner 并可「重新连接」；健康检查 10s 轮询且仅在页面可见时执行。
- 依据：`web/src/api/client.ts`、`web/src/stores/studio.ts`、`web/src/App.vue`。

## 4. P1：配置中心体验

### [x] 4.1 保存共享文件前展示影响范围

- 已落地：`ConfigView` 保存前调用 `GET /api/config/impact`，弹出影响范围确认框，列出被多个策略引用的文件与引用数量。
- 依据：`web/src/views/ConfigView.vue`、`web/src/composables/useConfigEditor.ts::fetchSharedImpact`。

### [x] 4.2 保存冲突恢复与编辑保护

- 已落地：409 冲突列出冲突文件并提供「保留我的修改 / 重新加载」；`Ctrl/Cmd+S` 保存、`beforeunload` 与路由离开前拦截未保存修改；每个文件独立编辑器状态，切换标签不丢草稿。
- 依据：`web/src/views/ConfigView.vue`、`web/src/composables/useConfigEditor.ts`、`web/src/components/YamlEditor.vue`。

### [x] 4.3 参数树搜索、过滤和折叠

- 已落地：`ConfigTree` 支持关键字搜索、按 tag 过滤、只看已修改、容器节点折叠/展开。
- 依据：`web/src/components/ConfigTree.vue`、`web/src/lib/config.ts::filterParams`。

### [ ] 4.4 组合与影响计算缓存

- 现状：`_usage()` 每次 workspace/preview 都重新组合所有策略；任何一个策略配置损坏会让配置中心整体不可用。
- 位置：[config_editor_service.py](../src/ilbench/server/services/config_editor_service.py)。
- 方案：按文件 mtime 缓存组合结果；单个策略失败只影响该策略并给出提示。

### [ ] 4.5 YAML 最小 diff 回归测试与 per-file undo

- 已落地：`source.patch` 保留注释（`test_patch_preserves_comments`）；`YamlEditor` 每个文件保留独立 `EditorState`，切换标签后 undo/redo 历史仍可用。
- 仍缺：「只改目标行、其余文本不变」的最小 diff 回归测试。
- 位置：[source.py](../src/ilbench/config/source.py)、[YamlEditor.vue](../web/src/components/YamlEditor.vue)。

## 5. P2：前端工程化与功能补全

### [x] 5.1 终端组件下线

- 已落地：`TerminalPanel.vue` 与 xterm 相关前端代码已删除，`@xterm/xterm`、`@xterm/addon-fit` 依赖也已移除；环境准备页改为「快捷命令点击复制」，不再在网页里执行 shell。后端 `WS /api/terminal/ws`、`POST /api/terminal` **保留**（外部工具仍可用，`tests/server/test_terminal_auth.py` 覆盖鉴权）。
- 后续若要彻底移除：同时删 ws 路由、依赖与测试，并更新 [API.md](API.md)。

### [ ] 5.2 API 类型生成与前端测试

- 从 `/openapi.json` 生成 `api/types.ts`，避免手工类型漂移。
- 增加 vitest 覆盖 composables/stores，Playwright 覆盖主流程 smoke；CI 跑 `pytest + npm run build`。

### [ ] 5.3 构建体积与文档一致性

- `ConfigView` 构建后约 451KB（gzip 150KB），主要是 CodeMirror；可考虑按需加载或 manualChunks。
- ~~`docs/DESIGN.md` 仍写 Hydra~~：v1.5.0 文档已改为 PyYAML loader 的实际实现，并标注哪些是设计参考。
- 仍缺：`record.post_record` 在 `auto_inspect=false` 时提示“仅生成 manifest.json”，实际也会写 `quality.json` 和 `result.json`，文案需要修正。
- 位置：[record.py](../src/ilbench/data/record.py)。

### [x] 5.4 数据集质量面板

- 已落地：数据集检查页 `QualityPanel` 展示 `quality.json`/`manifest.json`/`split.json` 的 ok、errors、warnings、episodes、fingerprint，缺文件时只写 `warnings` 不报 500。
- 依据：`web/src/components/QualityPanel.vue`、`web/src/views/InspectView.vue`、`tests/server/test_dataset_quality.py`。

### [x] 5.5 相机扫描、测试与绑定

- 已落地：`GET /api/cameras/scan`、`POST /api/cameras/test`、`POST /api/cameras/bind`、`POST /api/cameras/unbind`；绑定/解绑写入 `configs/camera/<group>.yaml`，保留注释、备份后原子替换，fps 必须与 `record.fps` 一致，保存成功后 `stream.reload_cameras()` 立即刷新预览。
- 依据：`src/ilbench/hardware/cameras.py`、`src/ilbench/config/camera_binding.py`、`src/ilbench/server/services/camera_service.py`、`web/src/components/CameraTestDialog.vue`、`tests/server/test_cameras.py`。

### [x] 5.6 采集前预检接口

- 已落地：只读 `POST /api/hardware/preflight` 检查串口存在性与主从互斥、相机节点与 fps、关节反馈，不下发动作；采集页在启动前调用，失败时阻止采集并展示每条 `checks`。`record.main` 启动 `lerobot-record` 前也做同样的关节反馈检查。
- 依据：`src/ilbench/server/services/preflight_service.py`、`src/ilbench/hardware/dm_arm/feedback.py`、`src/ilbench/data/record.py`、`tests/server/test_hardware_preflight.py`。

### [ ] 5.7 运行对比与多 seed 实验

- 按策略/seed 汇总成功率、MSE、延迟，导出 CSV/Markdown；对齐 DESIGN 第 9 节。
- 多 seed 批量实验依赖统一结果模型和任务队列，建议在 3.3 完成后再做。

## 6. v1.4.0 / v1.5.0 已完成项

### 6.1 采集

- [x] 采集页参数重排：常用参数（任务指令、数据集文件名、续录、本地路径）固定在顶部操作区之后，其余参数收进「共用配置」。
- [x] `record.dataset_name`：只填 `data/recordings/` 下的目录名，与 `dataset.root` 互斥，非法字符/长度在启动前报错；采集页填写文件名时会自动清空本地路径。
- [x] 采集前调用 `POST /api/hardware/preflight`，未通过时阻止采集并逐条展示 `checks`。
- [x] 采集启动前做关节反馈检查（`check_joint_feedback`），缺失电机直接报错并提示 24V 电源、CAN 线、串口和电机 ID。

### 6.2 相机

- [x] 扫描、单帧测试、绑定、解绑四个接口与「测试相机」弹窗。
- [x] 绑定后 `stream.reload_cameras()` + 前端 `refresh()`，实时画面即时刷新。

### 6.3 训练

- [x] 底模自动检测：`GET /api/models/scan` 三态 `ok`/`incomplete`/`missing`，`suggested` 自动填入表单。
- [x] 「自动检测并保存」：`POST /api/models/apply` 通过配置中心 `patch()+save()` 写回 `policy.pretrained`（保留注释、备份、整体校验）。
- [x] 右侧「底模状态」面板展示路径、期望位置与详情，缺底模时提供「去环境准备下载底模」跳转。

### 6.4 推理

- [x] 远程推理：`POST /api/inference/remote/ping`、`POST /api/inference/remote/predict`、`policies/remote_client.py`、`ilbench.remote_inference`，页面用 `action=remote` 启动任务。
- [x] 真机推理二次确认：页面勾选现场安全 → 下发 `inference.execute=true` 与 `inference.confirm_execute=true` → 后端 `_effective_config` 与 `rollout()` 双重校验。
- [x] 本地推理保持 `execute=true` 直接报错，提示改用远程推理。

### 6.5 环境准备

- [x] 去掉网页内终端，改为快捷命令点击复制（支持 `navigator.clipboard` 失败时降级到 `execCommand`）。
- [x] 文档面板：`GET /api/docs`、`GET /api/docs/{name}`、`POST /api/docs/{name}`，列表/阅读/编辑/保存，未保存切换有确认，备份到 `var/docs-backups/`。
- [x] 硬件信息面板可收起，默认展开；串口/相机/包/GPU 用 chip 展示，异常项标红。
- [x] 遥操作面板：主臂跟随与键盘步进，默认演练；`confirm` 必填，取消演练需再确认一次；键盘步长取 `teleop.step`（默认 0.02），由后端随 `start`/`status` 下发。

### 6.6 运行记录

- [x] 勾选批量删除：`POST /api/jobs/delete`，运行中跳过（`reason=running`）、缺失跳过（`reason=missing`），删除整个 `var/jobs/<id>`。

### 6.7 工程

- [x] 版本号三处一致校验：`pyproject.toml`、`src/ilbench/__init__.py`、`web/package.json`，由 `tests/server/test_version.py` 守护。
- [x] 测试不再硬编码相机名：`tests/conftest.py` 的 `camera_name()/camera_key()/camera_device()` 从 `configs/camera/dm_arm.yaml` 推导。
- [x] `tests/hardware/` 手动诊断脚本：`leader_probe.py`、`follower_probe.py`、`teleop_probe.py`，文件名不带 `test_`，pytest 不收集。

## 7. 验证命令

```bash
PYTHONPATH=src pytest -q
cd web && npm run build
```

涉及硬件或真实数据集时额外执行目标环境验证；单元测试不得打开真实串口或驱动电机。

## 8. 建议里程碑

1. **M1 结果闭环补完**：完成 3.3（Git commit / config hash 进 `job.json`）、3.4（SSE 单通道、隐藏页暂停轮询）。
2. **M2 配置中心收尾**：完成 4.4、4.5。
3. **M3 工程化**：完成 5.2（类型生成 + 前端测试）、5.3（构建体积与文案）。
4. **M4 实验能力**：完成 5.7 运行对比与多 seed。

每次推进按 [AGENTS.md](../AGENTS.md) 第 6 节发布：独立分支、版本号、改动说明，不直接推送 `main`。
