# 机械臂手动测试脚本

本目录下的三个程序是**手动执行**的硬件诊断工具，不是自动化测试：

- `leader_probe.py`：测试主臂（Dynamixel），只读打印关节位置；
- `follower_probe.py`：测试从臂（达妙 DM + USB-CAN），只读检查电机在线状态与位置；
- `teleop_probe.py`：遥操作，默认 dry-run 只读主臂，`--execute --yes` 才真实闭环驱动从臂。

文件名故意不带 `test_` 前缀，也没有任何 `test_*` 函数，pytest 不会收集它们。
**不要在 `tests/` 的其他文件里 import 或执行这些脚本**：它们会打开真实串口，属于手动硬件操作。
pytest 的默认规则只收集 `test_*.py` / `*_test.py`，所以本目录对回归测试没有任何副作用。

## 运行方式

在仓库根目录执行（依赖 `.[robot]` 环境，含 lerobot / pyserial / dynamixel-sdk）：

```bash
PYTHONPATH=src python tests/hardware/leader_probe.py --help
PYTHONPATH=src python tests/hardware/leader_probe.py --seconds 5
PYTHONPATH=src python tests/hardware/follower_probe.py --seconds 3
PYTHONPATH=src python tests/hardware/teleop_probe.py --seconds 10
PYTHONPATH=src python tests/hardware/teleop_probe.py --execute --yes --seconds 10 --scale 0.5
```

参数：

| 脚本 | 参数 | 说明 |
|---|---|---|
| `leader_probe.py` | `--port` / `--baudrate` / `--seconds` | 串口与波特率默认取 `configs/teleoperator/dm_leader.yaml` 的 `args`；`--seconds` 默认 5，按 5Hz 打印 |
| `follower_probe.py` | `--port` / `--baudrate` / `--seconds` | 串口与波特率默认取 `configs/robot/dm_follower.yaml` 的 `args`；`--seconds` 默认 3，为位置采样时长 |
| `teleop_probe.py` | `--execute` / `--yes` / `--seconds` / `--scale` | `--seconds` 默认 10；`--scale` 默认 1.0，以起始位姿为基准缩放主臂偏移 |

三个脚本都支持点路径覆盖，例如 `robot.args.port=/dev/ttyACM1`、`teleoperator.args.baudrate=1000000`。

## 安全约束

- 主臂、从臂探测脚本只读：不使能电机、不写寄存器、不切控制模式、不下发运动。
- `teleop_probe.py` 默认 dry-run：只连主臂读位置，不连从臂、不使能；打印的“下发”只是将要发送的动作。
- 真实闭环必须同时给出 `--execute` 和 `--yes`，缺 `--yes` 会打印“会驱动真实机械臂，请追加 --yes 确认”并以非零码退出。
- 真实执行先做串口预检（`preflight_ports`），连接前打印串口与安全限位；限位和速度来自 `configs/safety/*.yaml` 与 `configs/robot/dm_follower.yaml`，不在脚本里硬编码。
- 异常或 Ctrl-C 时尽力失能从臂电机再 `disconnect()`；运行时请保持急停可用、机械臂活动范围内无人。
- 缺少 `lerobot` / `serial` 等依赖时，脚本只打印“缺少依赖：… 请先 pip install -e .[robot]”，不会抛 traceback；`--help` 在无硬件、无依赖环境同样可用。
