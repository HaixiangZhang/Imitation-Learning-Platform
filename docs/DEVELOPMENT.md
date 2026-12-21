# 开发约定协议

本文件适用于所有参与本项目的开发者和编码代理。开始修改前先读本文件、`configs/config.yaml` 和对应配置组。有不确定的问题先提问再动手。

## 1. 当前项目风格

- Python 3.10+，`src/` 布局，包名 `ilbench`；后端 FastAPI，前端 Vue 3 + TypeScript。
- 模块保持小而直接：纯逻辑用函数，有状态才用类；不做没有复用场景的抽象。
- 公开接口写类型注解；内部实现不过度注解。错误使用 `ValueError` / `RuntimeError`，消息要能指导排查。
- 命名使用 `snake_case`；常量用 `UPPER_SNAKE_CASE`。不强制引号风格，但同一文件保持一致。
- 可选重依赖（`lerobot`、`torch`、`serial`、`dynamixel_sdk`）尽量延迟导入，保证无硬件环境也能加载配置和执行单元测试。
- 业务库代码尽量不 `print`；CLI、标定和硬件交互提示可以输出到终端。敏感信息不上传、不写入配置快照。
- 前端使用 `<script setup lang="ts">`；页面负责编排，API 调用、格式化、状态逻辑放到 `web/src/lib/`、`composables/`、`stores/`。
- 修改行为时优先编辑现有文件，不新建平行实现；不保留无用的兼容分支。

## 2. 统一参数管理

### 2.1 参数只放在 `configs/`

可变运行参数必须落在 `configs/` 的 YAML 组里，代码中只通过配置对象读取：

- 串口、相机索引、分辨率、fps、速度缩放、夹爪零位、关节限位；
- 数据集路径、输出路径、训练超参、随机种子、设备类型；
- 硬件类型、插件路径、安全范围。

禁止在代码里硬编码 `/dev/com-*`、相机编号、训练步数、输出目录等机器相关参数。CAN 帧格式、电机 ID、协议常量属于驱动内部常量，应集中定义，不散落。

### 2.2 配置分组

- `configs/config.yaml` 只放默认组选择和 `seed`。
- 每个组只负责自己的参数：`robot`、`teleoperator`、`camera`、`safety`、`record`、`dataset`、`task`、`train`、`inference`、`backend` 等。
- `policy=bc|act|smolvla|pi05|groot_n15` 通过 `policy/*.yaml` 的 `defaults` 联动选择 processor、train、inference、backend。
- 第三方硬件使用 `type` + `plugin` + `args`，例如 `robot.plugin: ilbench.hardware.dm_arm`。
- 不允许再引入 `arm.yaml`、`config_path` 这类与配置组重复的第二套参数源。

### 2.3 覆盖与校验

- CLI 使用点路径覆盖已有键：`train.steps=1000`；新增后端参数使用 `+train.extra.key=value`。
- 新参数先加到对应 YAML 组，再在代码中读取；不要用环境变量承载普通可调参数。
- 跨字段约束必须在加载或启动阶段校验并给出明确错误，例如：
  - `camera.devices` 名称必须等于 `camera.keys` 去掉 `observation.images.` 后的名称；
  - 相机 `fps` 必须等于 `record.fps`；
  - 从臂和主臂串口不能相同；
  - `safety` 限位长度必须与动作维度一致。
- 最终配置必须能通过 `snapshot(c)` 落盘；新增配置不得破坏快照。

### 2.4 路径与离线

- 所有相对路径通过 `src/ilbench/paths.py` 或 `hub.local_path()` 解析，禁止依赖当前工作目录。
- 默认离线：不自动从 Hugging Face Hub 下载，也不上传。
- 采集固定 `push_to_hub=false`；新增数据/模型流程同样不得默认联网。

## 3. 代码分层

- `src/ilbench/config/`：配置加载、快照。
- `src/ilbench/data/`：数据集读写、采集、检查。
- `src/ilbench/policies/`：策略插件、训练、推理。
- `src/ilbench/hardware/dm_arm/`：DM 从臂、Dynamixel 主臂、标定、遥操作、硬件检查。
- `src/ilbench/runtime/`：安全门控与控制循环。
- `src/ilbench/server/`：FastAPI 路由、服务、任务 runner、静态资源。
- `web/`：Vue 前端。
- `tests/`：pytest；服务端测试放 `tests/server/`。

新增硬件或策略按现有插件方式接入，不绕开配置、CLI 和任务编排层。

## 4. 安全与硬件

- 任何会让真实机械臂运动的操作都必须显式触发，不能隐藏在导入、测试或服务启动中。
- 推理默认 `execute=false`；真机执行必须显式 opt-in。
- 硬件入口启动前做串口预检；断开时必须尽力失能电机。
- 单元测试不得打开真实串口或驱动电机；使用 fake 设备，缺少可选依赖时 `pytest.importorskip`。
- 可调安全限位、速度缩放、夹爪力矩等参数必须来自 `configs/safety/` 或对应设备组；驱动内部的固定机械限位必须集中为常量，并注明来源和适用范围。

## 5. 修改流程与完成标准

1. 先读 `configs/config.yaml`、相关配置组、最近似模块和测试。
2. 先确定参数归属，再改代码；不要先写死再补配置。
3. 保持改动范围最小，不重构无关代码。
4. 新增/修改行为要补测试；涉及前端要跑前端构建。
5. 配置组、CLI 或接口变化时同步更新 `README.md` 或 `docs/`。

提交前至少执行：

```bash
PYTHONPATH=src pytest -q
cd web && npm run build
```

完成标准：测试通过、前端可构建、配置快照完整、无真实硬件副作用、无密钥或本机绝对路径进入版本库。

## 6. 自动审批、分支与发布

1. 常规改动默认自动审批：代理完成修改后自行检查 diff、运行相关测试和前端构建，不再逐步等待人工确认；涉及真实机械臂运动、删除数据、修改受保护配置、推送 `main` 等高风险操作仍需显式确认。
2. 每次改动完成后推送到 GitHub 分支，不直接推送到 `main`。分支名使用 `<type>/<short-topic>`，例如 `feat/job-result`、`fix/sse-log-offset`、`docs/todo`。
3. **按发布批次统一升版**。日常开发、调试、参数调整、修复、补测试和文档更新均沿用当前版本。提交、推送分支、创建 PR 或测试通过均不自动触发升版。
   - 仅在用户明确要求升版或确认发布时，由项目负责人汇总本批次改动并统一更新一次。子 Agent 不自行升版。同一批次的后续修正沿用已确定的版本号。
   - 以最近正式发布版本为基准，按整批改动中影响最大的变更应用 SemVer。破坏性变更升 major，兼容的功能新增升 minor，仅修复升 patch。纯文档和内部维护默认不单独发版。
   - 升版时同步更新 `pyproject.toml`、`src/ilbench/__init__.py`、`web/package.json`、`web/package-lock.json` 的项目版本及 README 版本说明，执行版本一致性测试和第 5 节的验证。
   - 日常 commit / PR 标题使用 `<type>(<scope>): <摘要>`，发布时使用 `<type>(<scope>): vX.Y.Z <摘要>`。正文列出改动内容、影响范围、验证命令与结果。
4. `main` 只接受已验证分支的合并，禁止直接 `git push origin main`。初始基线可由用户明确指定后直接建立 `main`。
5. 推送前确认无密钥、无本机绝对路径、无 `var/`、`data/`、`models/`、`web/dist/` 等运行时产物。

## 前端删除与折叠交互

- 删除入口统一复用 `DeleteButton.vue`，单项仅显示小叉，批量清理须同时标明范围并在确认框列出路径。通过 `label` 指明对象，`message` 写清目标和影响范围。取消不得发送请求，等待期间防止重复提交，服务端确认成功后再更新列表。禁止将删除按钮嵌入另一个按钮。
- 文件夹删除必须展示完整目标路径并说明不可恢复。历史项删除须说明仅影响记录，不得联动删除数据文件。后端独立检查权限范围、对象版本和作业状态。
- 折叠控件使用 `AppIcon` 的 `chevron` 两段线图标，通过方向区分状态。保留 `aria-expanded`、可读名称、键盘焦点和足够点击范围。
- 采集终端独立于参数表单。失败时保留末尾日志与退出码，用户再次打开参数也不得销毁日志。

- 可调整的卡片使用 `v-panel-size` 和页内唯一、稳定的 `data-layout-id`。保存仅写入布局 JSON，禁止将任意 CSS、脚本或用户指定的文件路径写入前端源码。

### 工作区布局

浅色主题下主工作区使用纯白 `--workspace`，侧边栏使用 `--rail`，深色主题按同名变量切换。每页保留 `PageHeader` 和卡片内操作，不添加全局顶栏、底栏。主按钮、输入框及面板内边距复用 `--control-height` 和 `--panel-padding`。视频区域只显示设备实际画面或操作提示，不填充示意图。

### 参数卡片模板

新建或调整参数区时复用 `web/src/components/FoldPanel.vue`。传入 `title`、`v-model:open`、`v-panel-size` 和唯一的 `data-layout-id`。正文自行包裹 `.panel-body`，右上角操作放入 `#actions`。收起时保留靠左的标题和箭头，可用 `summary` 提供当前非敏感参数摘要，禁止回显令牌、连接地址和本地路径。保持按钮的无障碍名称稳定，使用 `v-show` 保留输入和草稿。终端、预览和停止操作须独立于参数卡。测试应覆盖键盘切换、折叠后状态保留及安全确认。
