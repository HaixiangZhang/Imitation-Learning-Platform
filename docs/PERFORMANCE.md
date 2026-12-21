# v1.8.6 性能与回归记录

| 负责人 | 拆分任务 | 验证入口 |
| --- | --- | --- |
| BC 子任务 | 检查划分、训练样本和验证损失，校验断点、优化器，原子保存，去掉重复末步保存 | tests/test_bc_integrity.py |
| 控制子任务 | CPU 只读试算、重置队列、逐帧超时、RGB 与 JPEG 缓冲 | tests/test_control_budget.py、tests/test_rollout.py |
| 前端子任务 | 编辑器分包、定位、闲置轮询、隐藏恢复、日志驻留和重连 | web/tests/e2e/resource.spec.ts、web/tests/unit/logTail.test.ts |
| 集成 | CPU 默认、依赖和诊断、原生策略、设备互斥、进程组回收、旧划分、日志轮转、基准对照 | tests/test_cpu_policies.py、tests/server/test_resource_guards.py、tests/server/test_dataset_quality.py、scripts/benchmark_cpu.py |

## 同机 CPU 对照

基线是上一轮未发布的 1.8.41 工作区，已核对文件校验和。两版分别在隔离目录使用相同的 1.8.6 基准脚本、Linux、Core Ultra 7 255HX、Python 3.12.13、PyTorch 2.10.0、Node 20.20.2。每次新建进程，交替执行 5 轮，取中位数。脚本隐藏 CUDA，限定单线程，使用临时输出和模拟设备，不启动真实采集程序。

在相应版本的根目录执行下列命令。基线没有该脚本，需将命令末尾的脚本路径改为新版本的脚本路径，仍保留当前目录的 `PYTHONPATH=src`。CPU 2 是本机可用逻辑核。

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src taskset -c 2 python scripts/benchmark_cpu.py studio
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src taskset -c 2 python scripts/benchmark_cpu.py pipeline
```

模拟采集使用 seed 42、10 条轨迹，每条 10 帧，单路 64×64 RGB 和七维状态、动作。执行采集后检查，复用 8/1/1 划分，BC 训练 8 步，batch 4，每 4 步存盘。重载后回放留出的 10 帧，用独立的两条布尔记录验证评估。两版回放 MSE 均为 0.0003026143，评估输出 0.5 仅用于校验计算。

| 指标 | 1.8.41 | 1.8.6 |
| --- | ---: | ---: |
| 导入并构造 Studio 应用，ms | 229.57 | 230.54 |
| 应用构造至完成首次环境诊断的总计，ms | 826.25 | 236.71 |
| 含首次诊断的峰值 RSS，MiB | 534.52 | 64.17 |
| 含首次诊断的进程 CPU，单核百分比 | 99.78 | 99.83 |
| BC 模拟流程总计（含图像转换基准），ms | 1117.04 | 1128.09 |
| BC 模拟流程峰值 RSS，MiB | 653.73 | 663.11 |
| BC 模拟流程 CPU，单核百分比 | 99.87 | 99.82 |
| 回放策略每帧中位延迟，ms | 0.2273 | 0.2279 |
| 640×480 全零 RGB 转换，100 次均值，ms/帧 | 0.2148 | 0.2525 |
| 640×480 随机 RGB 独立复测，ms/帧 | 0.2216 | 0.1840 |
| 追加模拟流程时全卡利用率、显存 | 0%、162 MiB | 0%、162 MiB |

启动口径不含 Uvicorn 监听或浏览器渲染。首次诊断在无可见加速设备时跳过 torch，峰值 RSS 降低约 88%。应用构造本身约慢 1 ms。CPU 为进程累计 CPU 时间除以墙钟时间，单核满载时接近 100%。主机 RTX 5060 Laptop 的 `nvidia-smi` 每 250 ms 采样，显存包含桌面和其他进程，沙箱内无法直接读取驱动。

**回退与波动**。本轮 BC 总耗时约增加 1%，峰值增加 9.38 MiB。保留断点校验和原子写入。全零图像短测出现回退，再用 NumPy seed 42 的固定随机 uint8 帧，预热 50 次，单独调用 `policy_inputs` 每轮 2000 次，交替 3 轮取中位数。常规帧省掉一次 921600 字节复制，耗时收益随样本波动。只读及负步长帧仍需复制。

## 体积与前端

两版均在独立目录构建。使用 `python -m pip wheel --no-build-isolation --no-index --no-deps .`、`npm ci --offline` 和 `npm run build`。源码与静态资源按文件字节求和，不计缓存。node_modules 用 `du -sb`，含安装脚本产物，在运行测试前测量。wheel 展开大小按归档内文件求和，不含依赖和解释器。

| 字节 | 1.8.41 | 1.8.6 |
| --- | ---: | ---: |
| src/ilbench | 451032 | 460721 |
| web/src | 402174 | 405189 |
| wheel 压缩 / 展开 | 189891 / 463270 | 193721 / 473089 |
| web/node_modules | 113483554 | 113339094 |
| web/dist | 1126018 | 1109007 |
| 全部 JS / 分文件 gzip 后合计 | 753174 / 270335 | 736162 / 264433 |
| 配置页入口 JS | 452216 | 21786 |
| 独立 YAML 编辑器 JS | 已含在入口 | 412824 |

配置页参数树可在编辑器下载前使用。进入配置页仍会请求编辑器，两个分包合计 434610 字节，较原来少 17606 字节。按需组合编辑器扩展，保留搜索、折叠、补全与撤销，移除聚合包和未启用的 lint 依赖。依赖从 148 包减至 146 包。

源码及 wheel 因增加保护和校验而增大。纯 `.[server]` 不再强制安装 torch，本机 torch 自身文件约 1.76 GB（按安装清单统计，排除 pyc），不代表所有平台的净节省。完整训练与测试环境仍需要它。

## 策略验证与适用范围

所有策略默认训练、推理设备为 CPU。使用加速器需显式选择设备，应用训练建议也需核对设备字段。五种策略均核验配置，四个原生策略均用模拟工厂验证训练参数、推理设备和错误类型拦截。

| 策略 | CPU 实测 | 限制 |
| --- | --- | --- |
| BC | 模拟采集至评估全流程、续训、只读与下发模拟通过 | 真实传感器和控制周期需要现场另验 |
| ACT | LeRobot 0.6.0 原生 ACT，随机初始化 ResNet18，单路 64×64，单步更新后首个七维动作约 10.7 ms | 未使用预训练视觉权重，未验收真实训练集 |
| SmolVLA | 本地底模及 SmolVLM2，按原输入规格单步更新，首次六维动作约 2.24 s | 该底模三相机、六维状态与动作，与本机七维不符。推理超过 0.5 s，禁止直接用于当前控制。需适配、微调并评估加速设备 |
| π0.5 | 仅模拟适配器 | 缺少本地策略权重，另需分词器。CPU、GPU 实际吞吐待测 |
| GR00T N1.5 | 仅模拟适配器 | 缺少权重、处理器及兼容环境。不得用 N1.7 代替。GPU 需求待测 |

ACT 与 SmolVLA 单独使用 CPU 四线程、seed 42、batch 1、零值图像与状态、全长零动作，SmolVLA 输入四个模拟 token。执行一次前向、反传和 SGD 更新（学习率 1e-5），切换 eval 并 reset 后调用一次 select_action，核对结果有限。更新仅在内存中。数值不含传感器、网络或外部处理器耗时，不可作为真机频率承诺。

## 故障复现与回归

| 级别 | 复现条件 | 处置与用例 |
| --- | --- | --- |
| P0 | 本地 CPU 首次预测已超过动作时限 | 使能前只读试算，丢弃动作并重置策略，运行期间逐帧复查。test_control_budget、test_rollout |
| P0 | 设备占用期间绑定相机，或直接由外部终端启动采集、远程任务 | 使用同一硬件锁，拒绝占用时写配置，设备作业统一走 launch。test_resource_guards |
| P0 | BC 保存途中磁盘写入失败，训练或验证出现 NaN | 写入临时文件并原子替换，保留原断点。test_bc_integrity |
| P1 | 含重复、布尔或非法 episode ID，检查目录残留旧 split | 严格核验三组划分，当前清单未生成划分或与文件冲突时拒绝展示旧划分。test_bc_integrity、test_dataset_quality |
| P1 | 错用策略、相机或优化器状态，续训目标步数无效 | 加载前核对，异常中止。test_cpu_policies、test_native_training、test_bc_integrity |
| P1 | 主进程先退出，子进程忽略 TERM | 继续检查作业进程组，超时升级 KILL，退出回调结束后释放槽位。test_lifecycle、test_resource_guards |
| P1 | 日志跨 UTF-8 边界写入、换文件、SSE 断开 | 同一描述符取得快照和偏移，检测 inode 替换，重连先取新快照。test_job_logs、test_resource_guards、resource.spec.ts |
| P2 | 长时间查看作业、隐藏相机页、编辑器慢加载 | 日志尾部限制 60000 个 UTF-16 码元，关闭预览后轮询从 2 秒改为 15 秒，隐藏暂停，编辑器独立加载。logTail.test.ts、resource.spec.ts |

日志读写另做 100 次替换及 10100 次打开、读取、关闭测试，进程描述符在第 100 次与第 10100 次均为 4。该压力测试不覆盖整夜视频流、实物 USB 或后台进程逃离进程组的情况。
