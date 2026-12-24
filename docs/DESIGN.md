# ILBench 架构、交接与回归入口

## 从入口追到实现

从仓库根目录启动。[环境安装](ENVIRONMENT.md)和[操作手册](USAGE.md)分别维护安装命令与使用步骤。以下 Python 路径相对 `src/ilbench/`，用例相对 `tests/`。

- `pyproject.toml` 注册 `ilbench`、`ilbench-studio` 和 `ilbench-policy-server`。CLI 由 `cli/main.py` 延迟导入模块。Studio 从 `server/app.py` 进入，`server/api/routes_jobs.py` 处理请求与设备互斥，`server/services/job_service.py` 校验并组装参数，`server/jobs/runner.py` 用当前解释器启动模块。
- `commands.py` 维护两端可用命令。标定、复位等 CLI 指令不进入通用作业列表。远程作业对应 `python -m ilbench.remote_inference`。两端一致性见 `server/test_commands.py`。
- `web/src/router.ts` 注册页面。页面通过 `api/`、`stores/studio.ts` 与服务通信，作业页面共用 `composables/useExperiment.ts`，数据集输入、质量、运行详情分别复用 `DatasetFields`、`QualityPanel`、`JobDetail`。前端用例在 `web/tests/unit/` 和 `web/tests/e2e/`。

| 职责 | 调用方与共用实现 | 回归入口 |
| --- | --- | --- |
| 采集 | `/record` 和 `record` → `data/record.py`，采集后调用 `inspect_dataset`。控制和逐条进度由 `runtime/record_*.py` 管理 | `test_record_dataset_name.py`、`test_record_follow.py`、`server/test_camera_handoff.py` |
| 检查 | `/inspect` 和 `inspect` → `data/inspect.py`、`quality.py`、`dataset.split`。只读目录扫描与旧版元数据预览在 `data/catalog.py` | `test_catalog.py`、`test_quality.py`、`server/test_dataset_quality.py` |
| 训练 | `/train` 和 `train` → `train.py` → `policies/registry.py` → BC 训练器或 `policies/native.py` | `test_native_training.py`、`test_workflow.py` |
| 推理 | `/inference` 的本地回放走 `inference.py`。实时本地插件和远程 `RemoteClient` 共用 `runtime/rollout.py`。独立服务见 `policy_server.py` | `test_rollout.py`、`server/test_remote_inference.py`、`server/test_policy_server.py` |
| 评估 | `/evaluate` 和 `evaluate` → `evaluate.py`，仅接受明确的布尔试验结果。作业完成和回放误差均不能代替试验判定 | `test_evaluate.py`、`server/test_job_result.py` |
| 设备与安全 | `/setup`、采集和 CLI 遥操作复用 `hardware/dm_arm/` 的姿态检查、跟随与限位。实时推理还需确认、时效和动作检查 | `test_dm_arm.py`、`test_arm_modules.py`、`server/test_teleop.py`、`test_rollout.py` |

## 数据与扩展边界

1. `config/loader.py` 组合 YAML，`validation.py` 校验，`snapshot.py` 清空敏感字段后落盘。Studio 禁止普通覆盖改写插件、执行确认和令牌。配置、快照及插件回归见 `test_config_validation.py`、`test_core.py` 与 `server/test_config_editor.py`。
2. 检查产出 `quality.json`、`manifest.json`，划分成功才有 `split.json`。指纹覆盖元数据。比较策略时复用同一划分，按 episode 隔离训练和测试。BC 保存 `bc.pt`，原生策略加载整个 `pretrained_model/` 和处理器。
3. 每个 Studio 作业有独立的 `var/jobs/<id>/output/`。`result.py` 统一写结果，`server/jobs/logs.py` 兼容缺失或损坏的历史结果。SSE 重连用日志字节数 `log_size`，不能用尾部文本长度。见 `server/test_job_logs.py`、`server/test_job_result.py`。
4. 新策略增加 `configs/policy/` 组，联动 processor、train、inference、backend。实现 `PolicyPlugin.train(c)` 和 `runtime(c)`，按 `模块:类` 注册。核对动作单位、归一化、相机映射、语言和每轮 reset。新设备遵循 [开发约定](DEVELOPMENT.md)。

## 设备交接

### DM 机械臂控制边界

- `hardware/dm_arm/homing.py` 提供 `validate_hold_config`、`HoldControl.capture/step/cancel_return` 和 `disable/verify_disconnect`。保持、六轴回零、到位判定和失能核验由环境准备、采集和复位工具共用。参数源为 `configs/homing/default.yaml`，由 teleop 组合进原有命名空间。
- `following.py` 实现绝对跟随和逐帧限幅，`motion_safety.py` 校验读数和主从映射，`diagnostics.py` 执行只读检查。采集适配器负责 LeRobot 帧序，遥操作会话负责控制线程。
- `server/services/arm_settings.py` 统一参数版本和保存校验。HTTP 层只向当前设备持有者提交命令。采集使用阶段 token，遥操作使用会话时间和回零轮次。取消后重新读取反馈并保持，旧确认失效。失能优先，不能通过取消恢复跟随。

### 双 USB 通信排障

2026-12-23，主从臂接同一扩展坞时，主臂连续 15 次同步读返回零字节。仅打开主臂串口逐轴读也无响应。断开从臂 USB 后主臂 200/200 成功，从臂接回原接口后双臂 299/299 成功。恢复发生在代码修改前，无法据此确定线缆、供电或转接器中的具体故障点。

主臂每次同步读位置前检查串口接收队列，丢弃已到达的旧字节。此操作不能恢复物理链路，也不能识别发出查询后才到达的旧包。连续收不到状态包时，保留 SDK 报错并按原时限停止。单次无响应实测约 42 ms，三次尝试可能超过 120 ms 总时限。

从臂七电机连发查询时曾出现末位电机反馈滞留，逆序查询时缺失轴也随之改变。排查时记录查询顺序和缺失 ID，单次夹爪超时不足以判定夹爪损坏。

`MotorBus.refresh_positions` 在相邻查询之间等待 0.5 ms，每轴发出查询前先处理已到达的反馈。最后一条查询发出 8 ms 后，对仍缺反馈的轴各补查至多一次。补查共用原反馈超时期限，仍缺反馈则报错。可比较同一总线实例的 `position_retries` 前后差值，按电机 ID 统计补查次数。协议没有查询序号，无法严格区分在查询后才到达的旧回包。只读测试不覆盖运动控制和相机并发负载。

2026-12-17，主臂单接时六轴读取 200/200，接入从臂 USB 后 0/200，拔掉从臂 USB 后恢复 200/200。双接时即使未打开从臂串口也出现短包与 `-3002 Incorrect status packet`。后续已恢复同时读取，根因仍待确认。J3 复核和长期稳定性见[现场记录](TODO.md#teleop-182)。

- 先停止任务、退出 Wizard，核对串口占用和 `lsusb -t` 拓扑。端口别名可能随物理插口变化。按设备规范断电检查供电、共地、数据线与接口方向，单线和双线分别做只读检查，记录原始回包。勿用真机启动或 `DMLeader.connect` 探测。
- 同一连接内比较六轴 200 次读取和从臂七电机反馈，另查各 ID 告警、寄存器 70 和 144。早期告警未稳定复现，不能据此断定欠压。主臂现场记录为六个 XL330-M077，`teleoperator.py` 前四轴声明 M288，换机或标定前复核。原设备主臂夹爪已断开，保留 `has_gripper: false`。
- 相机绑定使用设备名生成 feature，避免把分辨率等标签写入键名。测试从 `conftest.py` 读取当前相机配置。推流模式与令牌见 [API](API.md#视频流)。

## 6.11 清理与恢复

基线 `b3c5b53` 共 320 个跟踪文件，未提交和未跟踪文件均为零。忽略文件 4709 个，逐文件清单与 SHA-256 保存在仓库外的私有备份目录。Git 历史与生成物已分别试恢复。后续清理前应重新盘点，不能沿用旧清单。

| 范围 | 处理与依据 |
| --- | --- |
| 根目录、CI、44 个配置、121 个 Python 源文件、52 个测试目录文件、90 个前端文件 | 保留入口、锁文件和回归用例。四个原生策略虽都导出 Native，YAML 分别动态加载各自的插件路径。硬件诊断脚本供人工使用 |
| 基线 8 份文档与 README | HANDOFF 的现场记录并入本文，STUDIO 的页面索引并入操作手册。旧目录树、伪代码、重复安装步骤和旧测试计数由现行入口替代 |
| 重复逻辑 | CLI 与 Studio 的作业映射移至 commands，路径展示归 paths，数据集扫描、预览和删除版本计算从 routes_data 移至 data/catalog。删除仍由 API 核对权限、版本与锁 |
| 忽略文件 | 保留 models、var、标定、凭据、历史、安装元数据与 node_modules。仅重建 web/dist，清理已备份的 pytest 和 Python 缓存。根目录忽略规则须保留前导斜线，避免误排除 src/ilbench/data |

恢复时先在备份目录运行 `sha256sum -c SHA256SUMS`，再向空目录执行 `git clone base.bundle restored-copy` 和 `tar -xzpf generated.tgz -C restored-copy`。对比后仅取回需要的文件。跟踪文件也可用 `git show b3c5b53:docs/HANDOFF.md` 等命令单独查看。
