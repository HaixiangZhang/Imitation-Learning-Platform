"""达妙（DM）电机 CAN 协议的最小实现。

只保留 DM 机械臂实际用到的控制模式与参数读写，接口按本项目风格使用
snake_case；协议帧格式与原厂 DM_CAN 保持一致。
"""

from __future__ import annotations

import os
import select
import struct
import time
from enum import IntEnum

import numpy as np


class MotorType(IntEnum):
    DM4310 = 0
    DM4310_48V = 1
    DM4340 = 2
    DM4340_48V = 3
    DM6006 = 4
    DM8006 = 5
    DM8009 = 6
    DM10010L = 7
    DM10010 = 8
    DMH3510 = 9
    DMH6215 = 10
    DMG6220 = 11


class ControlMode(IntEnum):
    MIT = 1
    POS_VEL = 2
    VEL = 3
    TORQUE_POS = 4


class MotorParam(IntEnum):
    UV_VALUE = 0
    KT_VALUE = 1
    OT_VALUE = 2
    OC_VALUE = 3
    ACC = 4
    DEC = 5
    MAX_SPD = 6
    MST_ID = 7
    ESC_ID = 8
    TIMEOUT = 9
    CTRL_MODE = 10
    DAMP = 11
    INERTIA = 12
    HW_VER = 13
    SW_VER = 14
    SN = 15
    NPP = 16
    RS = 17
    LS = 18
    FLUX = 19
    GR = 20
    PMAX = 21
    VMAX = 22
    TMAX = 23
    I_BW = 24
    KP_ASR = 25
    KI_ASR = 26
    KP_APR = 27
    KI_APR = 28
    OV_VALUE = 29
    GREF = 30
    DETA = 31
    V_BW = 32
    IQ_C1 = 33
    VL_C1 = 34
    CAN_BR = 35
    SUB_VER = 36
    U_OFF = 50
    V_OFF = 51
    K1 = 52
    K2 = 53
    M_OFF = 54
    DIR = 55
    P_M = 80
    XOUT = 81


class Motor:
    """单个 DM 电机的状态与配置。"""

    def __init__(self, motor_type: MotorType, slave_id: int, master_id: int):
        self.motor_type = motor_type
        self.slave_id = slave_id
        self.master_id = master_id
        self.feedback_count = 0
        self.position = 0.0
        self.velocity = 0.0
        self.feedback_vmax: float | None = None
        self.torque = 0.0
        self.status_code: int | None = None
        self.mode = ControlMode.MIT
        self.params: dict[int, float] = {}

    @property
    def enabled(self) -> bool:
        # DM4310/4340 反馈 D[0] 高四位：0 失能，1 使能，其余按异常处理。
        return self.status_code == 1

    def update_state(self, position: float, velocity: float, torque: float) -> None:
        self.feedback_count += 1
        self.position = position
        self.velocity = velocity
        self.torque = torque


class MotorBus:
    """通过 USB-CAN 适配器访问 DM 电机总线。"""

    # DM USB-CAN 连发时末帧偶尔滞留。错开发送，正常回包窗口后只补查一次。
    QUERY_GAP_S = 0.0005
    REQUERY_AFTER_S = 0.008

    LIMITS = {
        MotorType.DM4310: (12.5, 30.0, 10.0),
        MotorType.DM4310_48V: (12.5, 50.0, 10.0),
        MotorType.DM4340: (12.5, 8.0, 28.0),
        MotorType.DM4340_48V: (12.5, 10.0, 28.0),
        MotorType.DM6006: (12.5, 45.0, 20.0),
        MotorType.DM8006: (12.5, 45.0, 40.0),
        MotorType.DM8009: (12.5, 45.0, 54.0),
        MotorType.DM10010L: (12.5, 25.0, 200.0),
        MotorType.DM10010: (12.5, 20.0, 200.0),
        MotorType.DMH3510: (12.5, 280.0, 1.0),
        MotorType.DMH6215: (12.5, 45.0, 10.0),
        MotorType.DMG6220: (12.5, 45.0, 10.0),
    }

    def __init__(self, port: str, baudrate: int = 921600, timeout: float = 0.5):
        self.port = port
        self.baudrate = baudrate
        self.timeout = timeout
        self.motors: dict[int, Motor] = {}
        self.position_retries: dict[int, int] = {}
        self._serial = None
        self._buffer = b""
        # DM USB-CAN 适配器 30 字节帧：DLC 在 18，数据在 21..28，末字节保留。
        self._frame = np.array(
            [0x55, 0xAA, 0x1E, 0x03, 0x01, 0x00, 0x00, 0x00, 0x0A,
             0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x08,
             0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
             0x00, 0x00],
            np.uint8,
        )

    @property
    def is_open(self) -> bool:
        return self._serial is not None and self._serial.is_open

    def connect(self) -> None:
        if self.is_open:
            return
        import serial

        self._serial = serial.Serial(self.port, self.baudrate, timeout=self.timeout)
        time.sleep(0.5)

    def close(self) -> None:
        if self._serial is not None:
            try:
                self._serial.close()
            finally:
                self._serial = None

    def add_motor(self, motor: Motor) -> None:
        self.motors[motor.slave_id] = motor
        if motor.master_id:
            self.motors[motor.master_id] = motor

    def control_pos_vel(self, motor: Motor, position: float, velocity: float) -> None:
        self._send(0x100 + motor.slave_id, *float_bytes(position), *float_bytes(velocity))
        self.receive()

    def control_vel(self, motor: Motor, velocity: float) -> None:
        self._send(0x200 + motor.slave_id, *float_bytes(velocity))
        self.receive()

    def control_pos_force(self, motor: Motor, position: float, velocity: float, current: float) -> None:
        self._send(
            0x300 + motor.slave_id,
            *float_bytes(position),
            *struct.pack("<HH", int(velocity), int(current)),
        )
        self.receive()

    def enable(self, motor: Motor) -> None:
        self._control_cmd(motor, 0xFC)
        time.sleep(0.1)
        self.receive()
        self.refresh_positions({f"ID {motor.slave_id}": motor})
        if not motor.enabled:
            raise RuntimeError(
                f"从臂 ID {motor.slave_id} 未确认使能，状态码 {motor.status_code!r}，请检查电机故障与供电"
            )

    def disable(self, motor: Motor) -> None:
        self._control_cmd(motor, 0xFD)
        time.sleep(0.1)
        self.receive()
        motor.status_code = None

    def set_zero_position(self, motor: Motor) -> None:
        self._control_cmd(motor, 0xFE)
        time.sleep(0.1)
        self.receive()

    def switch_control_mode(self, motor: Motor, mode: ControlMode) -> bool:
        # 已处于目标模式时不重复写。部分固件不回送同值写入的确认。
        if self.read_motor_param(motor, MotorParam.CTRL_MODE) == int(mode):
            return True
        motor.params.pop(int(MotorParam.CTRL_MODE), None)
        self._write_param(motor, MotorParam.CTRL_MODE, np.uint8(mode))
        for _ in range(20):
            time.sleep(0.1)
            self.receive_param()
            value = motor.params.get(int(MotorParam.CTRL_MODE))
            if value is not None:
                if value == int(mode):
                    return True
                break
        # 不能仅凭写应答缺失判定失败，也不能未经核对就继续使能。
        return self.read_motor_param(motor, MotorParam.CTRL_MODE) == int(mode)

    def change_motor_param(self, motor: Motor, param: MotorParam, value: float) -> bool:
        # 同值写入有些固件不应答。写回显也不能证明参数已生效，单独查询确认。
        current = self.read_motor_param(motor, param)
        if current is None:
            return False
        if abs(current - value) < 0.1:
            return True
        self._write_param(motor, param, value)
        time.sleep(0.05)
        self.receive_param()
        current = self.read_motor_param(motor, param)
        return current is not None and abs(current - value) < 0.1

    def read_motor_param(self, motor: Motor, param: MotorParam):
        motor.params.pop(int(param), None)
        self._read_param(motor, param)
        for _ in range(20):
            time.sleep(0.05)
            self.receive_param(read_only=True)
            if int(param) in motor.params:
                return motor.params[int(param)]
        return None

    def refresh_motor_status(self, motor: Motor) -> None:
        self._send(0x7FF, motor.slave_id & 0xFF, (motor.slave_id >> 8) & 0xFF,
                   0xCC, 0, 0, 0, 0)
        self.receive()

    def refresh_positions(self, motors: dict[str, Motor]) -> None:
        """等到本轮各电机均有反馈，避免把默认零值或过期位置当作实测值。"""
        previous = {}
        for name, motor in motors.items():
            if previous:
                time.sleep(self.QUERY_GAP_S)
            # 发往其他轴的查询也可能带出上轮控制反馈，逐轴清理后再记基线。
            self.receive()
            previous[name] = motor.feedback_count
            self.refresh_motor_status(motor)
        sent = time.monotonic()
        deadline = sent + self.timeout
        wake = min(deadline, sent + self.REQUERY_AFTER_S)
        while missing := [name for name, m in motors.items() if m.feedback_count == previous[name]]:
            now = time.monotonic()
            if now >= deadline:
                raise RuntimeError("DM 关节位置反馈超时，请检查供电和 CAN 接线：" + ", ".join(missing))
            if now >= wake:
                wake = deadline
                self._requery_missing(motors, previous, missing, deadline)
                continue
            if os.name == "posix" and hasattr(self._serial, "fileno"):
                # 串口可读时立即处理，避免固定轮询间隔增加每帧延迟。
                select.select([self._serial], [], [], max(0.0, wake - time.monotonic()))
            else:
                time.sleep(min(0.001, wake - now))
            self.receive()

    def _requery_missing(self, motors, previous, missing, deadline) -> None:
        for index, name in enumerate(missing):
            if index:
                time.sleep(self.QUERY_GAP_S)
            self.receive()
            if time.monotonic() >= deadline:
                return
            motor = motors[name]
            if motor.feedback_count == previous[name]:
                mid = motor.slave_id
                self.position_retries[mid] = self.position_retries.get(mid, 0) + 1
                self.refresh_motor_status(motor)

    def receive(self) -> None:
        data = self._buffer + self._read_available()
        packets = self._extract_packets(data)
        for packet in packets:
            payload = packet[7:15]
            can_id = (packet[6] << 24) | (packet[5] << 16) | (packet[4] << 8) | packet[3]
            self._process_packet(payload, can_id, packet[1])

    def receive_param(self, *, read_only: bool = False) -> None:
        data = self._buffer + self._read_available()
        packets = self._extract_packets(data)
        for packet in packets:
            payload = packet[7:15]
            can_id = (packet[6] << 24) | (packet[5] << 16) | (packet[4] << 8) | packet[3]
            # 延迟到达的写应答 (0x55) 不得充当参数查询 (0x33) 的实测值。
            if not read_only or payload[2] == 0x33:
                self._process_param_packet(payload, can_id, packet[1])

    def _read_available(self) -> bytes:
        if self._serial is None:
            return b""
        if hasattr(self._serial, "read_all"):
            return self._serial.read_all()
        return self._serial.read(self._serial.in_waiting or 1)

    def _control_cmd(self, motor: Motor, command: int) -> None:
        self._send(motor.slave_id, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, command)

    def _send(self, can_id: int, *payload: int) -> None:
        if not self.is_open:
            raise RuntimeError(f"DM bus is not connected: {self.port}")
        data = np.zeros(8, np.uint8)
        values = np.asarray(payload, np.uint8).reshape(-1)
        data[: min(8, values.size)] = values[:8]
        self._frame[13] = can_id & 0xFF
        self._frame[14] = (can_id >> 8) & 0xFF
        self._frame[21:29] = data
        self._serial.write(self._frame.tobytes())

    def _read_param(self, motor: Motor, param: MotorParam) -> None:
        self._send(0x7FF, motor.slave_id & 0xFF, (motor.slave_id >> 8) & 0xFF,
                   0x33, int(param), 0, 0, 0, 0)

    def _write_param(self, motor: Motor, param: MotorParam, value) -> None:
        raw = int_bytes(int(value)) if _is_int_param(int(param)) else float_bytes(float(value))
        self._send(0x7FF, motor.slave_id & 0xFF, (motor.slave_id >> 8) & 0xFF,
                   0x55, int(param), *raw)

    def _process_packet(self, payload: bytes, can_id: int, command: int) -> None:
        if command != 0x11:
            return
        motor = self.motors.get(can_id)
        if motor is None and can_id == 0:
            motor = self.motors.get(payload[0] & 0x0F)
        if motor is None:
            return
        motor.status_code = payload[0] >> 4
        q_raw = (payload[1] << 8) | payload[2]
        dq_raw = (payload[3] << 4) | (payload[4] >> 4)
        tau_raw = ((payload[4] & 0x0F) << 8) | payload[5]
        q_max, dq_max, tau_max = self.LIMITS[motor.motor_type]
        # 通用 DM_CAN 表是型号默认值，同型号不同固件的 VMAX 可能不同。
        if motor.feedback_vmax is not None:
            dq_max = motor.feedback_vmax
        motor.update_state(
            _uint_to_float(q_raw, -q_max, q_max, 16),
            _uint_to_float(dq_raw, -dq_max, dq_max, 12),
            _uint_to_float(tau_raw, -tau_max, tau_max, 12),
        )

    def _process_param_packet(self, payload: bytes, can_id: int, command: int) -> None:
        if command != 0x11 or payload[2] not in (0x33, 0x55):
            return
        slave_id = (payload[1] << 8) | payload[0]
        motor = self.motors.get(can_id) or self.motors.get(slave_id)
        if motor is None or motor.slave_id != slave_id:
            return
        param = payload[3]
        raw = payload[4:8]
        value = _bytes_to_int(raw) if _is_int_param(param) else _bytes_to_float(raw)
        motor.params[param] = value

    def _extract_packets(self, data: bytes) -> list[bytes]:
        frames = []
        offset = 0
        while offset <= len(data) - 16:
            if data[offset] == 0xAA and data[offset + 15] == 0x55:
                frames.append(data[offset:offset + 16])
                offset += 16
            else:
                offset += 1
        self._buffer = data[offset:]
        return frames


def _is_int_param(param: int) -> bool:
    return 7 <= param <= 10 or 13 <= param <= 16 or 35 <= param <= 36


def float_bytes(value: float) -> tuple[int, ...]:
    return struct.unpack("4B", struct.pack("f", float(value)))


def int_bytes(value: int) -> tuple[int, ...]:
    if not 0 <= value <= 0xFFFFFFFF:
        raise ValueError("integer parameter out of uint32 range")
    return struct.unpack("4B", struct.pack("I", value))


def _bytes_to_int(raw: bytes) -> int:
    return struct.unpack("<I", raw)[0]


def _bytes_to_float(raw: bytes) -> float:
    return struct.unpack("<f", raw)[0]


def _float_to_uint(value: float, minimum: float, maximum: float, bits: int) -> int:
    value = min(max(value, minimum), maximum)
    normalized = (value - minimum) / (maximum - minimum)
    return int(normalized * ((1 << bits) - 1))


def _uint_to_float(value: int, minimum: float, maximum: float, bits: int) -> float:
    normalized = value / ((1 << bits) - 1)
    return normalized * (maximum - minimum) + minimum
