"""DM 接入相关的纯参数处理，不依赖 LeRobot 或硬件库。"""

from __future__ import annotations

import json
import math
from pathlib import Path

from ...paths import resolve_path

DEFAULT_PLUGIN = "ilbench.hardware.dm_arm"
DM_ROBOT_TYPES = {"ilbench_dm_follower", "dm_follower", "dual_dm_follower"}
DM_TELEOP_TYPES = {"ilbench_dm_leader", "dm_leader", "dual_dm_leader"}
# 6 个关节 + 1 个夹爪，与 MOTOR_LAYOUT 顺序一致。
ACTION_DIM = 7


def plugin_for(config) -> str | None:
    robot_plugin = config.robot.get("plugin")
    teleop_plugin = config.teleoperator.get("plugin")
    if robot_plugin and teleop_plugin and robot_plugin != teleop_plugin:
        raise ValueError("robot.plugin and teleoperator.plugin must match")
    plugin = robot_plugin or teleop_plugin
    if plugin:
        return plugin
    if config.robot.type in DM_ROBOT_TYPES or config.teleoperator.type in DM_TELEOP_TYPES:
        return DEFAULT_PLUGIN
    return None


def camera_devices(config) -> dict:
    devices = config.camera.get("devices") or {}
    if not devices:
        return {}
    keys = list(config.camera["keys"] or [])
    expected = {
        key.removeprefix("observation.images.")
        for key in keys
        if key.startswith("observation.images.")
    }
    if set(devices) != expected:
        raise ValueError(
            "camera.devices names must match camera.keys: "
            f"devices={sorted(devices)}, keys={sorted(expected)}"
        )
    result = {}
    bound = {}
    for name, device in devices.items():
        item = dict(device)
        item.setdefault("type", "opencv")
        if item["type"] == "opencv" and item.get("index_or_path") is not None:
            path = str(item["index_or_path"]).strip()
            if path.isdecimal():
                path = f"/dev/video{int(path)}"
            if Path(path).is_absolute():
                path = str(Path(path).resolve())
            if path in bound:
                raise ValueError(f"相机 {bound[path]} 和 {name} 重复绑定同一设备 {path}")
            bound[path] = name
        for field in ("width", "height", "fps"):
            if field not in item:
                raise ValueError(f"camera.devices.{name}.{field} is required")
        if int(item["fps"]) != int(config.record.fps):
            raise ValueError(
                f"camera.devices.{name}.fps={item['fps']} must equal record.fps={config.record.fps}"
            )
        result[name] = item
    return result


def cli_value(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def safety_limits(config) -> dict[str, list[float]]:
    """读取 safety 组并转成 robot 参数；非 DM 机器人不下发。"""
    if plugin_for(config) != DEFAULT_PLUGIN:
        return {}
    limits = {key: list(config.safety.get(key) or []) for key in ("lower", "upper", "max_delta")}
    if not any(limits.values()):
        return {}
    if not all(limits.values()) or {len(value) for value in limits.values()} != {ACTION_DIM}:
        raise ValueError(
            f"safety.lower/upper/max_delta must all have {ACTION_DIM} values (6 joints + gripper)"
        )
    for lower, upper, delta in zip(limits["lower"], limits["upper"], limits["max_delta"]):
        if not all(math.isfinite(float(x)) for x in (lower, upper, delta)):
            raise ValueError("safety limits must be finite numbers")
        if float(lower) >= float(upper):
            raise ValueError("safety.lower must be smaller than safety.upper for every joint")
        if float(delta) <= 0:
            raise ValueError("safety.max_delta must be positive for every joint")
    return {key: [float(x) for x in value] for key, value in limits.items()}


def follow_lead_limits(config) -> list[float]:
    """额外目标距离仅对跟随六轴有效，单帧撤回量不得超过原步长。"""
    limits = safety_limits(config)
    if not limits:
        raise ValueError('遥操作需要完整的 DM safety 限位')
    steps = limits['max_delta']
    lead = config.safety.get('follow_max_lead_rad')
    if lead is None:
        return steps
    if type(lead) not in (int, float) or not math.isfinite(lead) or lead <= 0:
        raise ValueError('safety.follow_max_lead_rad 必须是有限正数')
    return [min(lead, 3 * step) for step in steps[:6]] + [steps[6]]


def gripper_command_path(config) -> Path | None:
    value = config.record.get("gripper_command_file")
    return resolve_path(value) if value else None


def preflight_ports(config, *, sides: tuple[str, ...] = ("robot", "teleoperator")) -> None:
    if plugin_for(config) != DEFAULT_PLUGIN:
        return
    ports = {}
    for label in sides:
        group = getattr(config, label)
        port = (group.get("args") or {}).get("port")
        if not port:
            raise ValueError(f"{label}.args.port is required")
        ports[label] = str(port)
    missing = [f"{label}={port}" for label, port in ports.items() if port.startswith("/dev/") and not Path(port).exists()]
    if missing:
        available = sorted(str(path) for path in Path("/dev").glob("com-*"))
        hint = f" available: {', '.join(available)}" if available else ""
        raise ValueError("DM serial port(s) not found: " + ", ".join(missing) + hint)
    if len(set(ports.values())) != len(ports):
        raise ValueError("robot and teleoperator must use different serial ports")
