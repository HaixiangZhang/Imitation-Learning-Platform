"""主臂限时读取与 DM 从臂只读反馈检查。

用于采集启动前和 ``POST /api/hardware/preflight`` 提前发现掉线的电机，
运行期仍由 LeRobot 自身的报错负责；非 DM 硬件直接返回空列表。
"""

from __future__ import annotations

import logging
import math
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from typing import TypeVar

logger = logging.getLogger(__name__)
T = TypeVar('T')
REFRESH_ATTEMPTS = 3


class LeaderReadFailure(RuntimeError):
    """主臂同步读位置连续失败，区别于动作、配置或从臂错误。"""


def read_leader_frame(bus) -> dict[str, int]:
    """同步查询前丢弃串口中已排队的旧字节，避免短包污染下一轮。"""
    # Dynamixel SDK 的 clearPort() 只 flush 发送队列，不清理接收队列。
    serial = getattr(getattr(bus, 'port_handler', None), 'ser', None)
    if serial is not None and serial.in_waiting:
        serial.reset_input_buffer()
    return bus.sync_read(data_name='Present_Position', normalize=False)


class LeaderReader:
    """每次调用只返回本轮成功的新数据，重试共享单调时钟期限。"""

    def __init__(self, config: dict):
        group = config['teleop']
        self.retries = group.get('leader_read_retries')
        self.timeout = group.get('leader_timeout_s')
        if type(self.retries) is not int or self.retries < 0:
            raise ValueError('teleop.leader_read_retries 必须是非负整数')
        if type(self.timeout) not in (float, int) or not math.isfinite(self.timeout) or self.timeout <= 0:
            raise ValueError('teleop.leader_timeout_s 必须是有限正数')
        self.retry_count = 0
        self.recoveries = 0

    def read(self, sample: Callable[[], T], deadline: float | None = None) -> T:
        if deadline is None:
            deadline = time.monotonic() + self.timeout
        last_error = None
        for attempt in range(self.retries + 1):
            if time.monotonic() >= deadline:
                break
            if attempt:
                self.retry_count += 1
            try:
                result = sample()
            except (ConnectionError, TimeoutError) as exc:
                last_error = exc
                if time.monotonic() >= deadline:
                    break
                if attempt == self.retries:
                    raise LeaderReadFailure(f'主臂位置连续读取失败 {attempt + 1} 次，请检查 USB 和供电：{exc}') from exc
                continue
            if time.monotonic() >= deadline:
                break
            if attempt:
                self.recoveries += 1
                logger.debug('主臂位置读取重试 %d 次后恢复', attempt)
            return result
        message = f'主臂位置读取超时（{self.timeout:g} 秒），丢弃本轮反馈'
        if last_error is not None:
            message += f'。最近一次通信错误：{last_error}。请检查供电并对比单、双 USB 连接'
        raise TimeoutError(message) from last_error

    def bounded_read(self, pool: ThreadPoolExecutor, sample: Callable[[], T], deadline: float) -> T:
        # 同一时刻仅有一次读取在途。即使 SDK 阻塞，控制线程也能退出并失能从臂。
        pending = pool.submit(self.read, sample, deadline)
        try:
            return pending.result(timeout=max(0.0, deadline - time.monotonic()))
        except FutureTimeout as exc:
            if pending.done() and pending.exception() is exc:
                # Python 3.11 起 FutureTimeout 与内层 TimeoutError 是同一个类型。
                raise
            pending.cancel()
            raise TimeoutError(f'主臂位置读取超时（{self.timeout:g} 秒），停止跟随') from exc


def check_joint_feedback(config) -> list[str]:
    """返回无反馈的关节名列表；全部在线时返回空列表。"""
    from .params import DEFAULT_PLUGIN, plugin_for

    if plugin_for(config) != DEFAULT_PLUGIN:
        return []

    from .can import MotorBus, MotorParam

    try:
        from .robot import follower_motors
    except ImportError as exc:
        raise RuntimeError(f'关节反馈检查需要 lerobot：{exc}') from exc

    port = config.robot.args.port
    baudrate = int(config.robot.args.baudrate)
    missing: list[str] = []
    bus = MotorBus(port, baudrate)
    try:
        bus.connect()
        for name, motor in follower_motors().items():
            bus.add_motor(motor)
            for _ in range(REFRESH_ATTEMPTS):
                bus.refresh_motor_status(motor)
            if bus.read_motor_param(motor, MotorParam.CTRL_MODE) is None:
                missing.append(name)
    finally:
        bus.close()
    return missing
