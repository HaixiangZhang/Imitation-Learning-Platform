"""模块边界和手动回零中断，全部使用内存反馈。"""

from threading import Event
from types import SimpleNamespace

import pytest

from ilbench.config import load
from ilbench.hardware.dm_arm import following, homing, motion_safety, teleop


@pytest.fixture
def arm():
    names = motion_safety.JOINT_NAMES
    values = [0.4, 0.1, 0.0, -0.05, 0.0, 0.0, 0.3]
    commands = []
    return SimpleNamespace(
        values=values,
        motors={name: SimpleNamespace(enabled=True, velocity=0.0) for name in names},
        get_observation=lambda: {f'{k}.pos': q for k, q in zip(names, values)},
        send_action=lambda action, *, velocity_limit: commands.append((list(action.values()), velocity_limit)),
        commands=commands,
    )


def test_legacy_entry_uses_shared_implementations(monkeypatch):
    assert teleop.check_alignment is motion_safety.check_alignment
    assert teleop._follow_target is following.follow_target
    assert teleop.TrackingConflict is following.TrackingConflict
    assert teleop.validate_hold_config is homing.validate_hold_config
    assert teleop.AbsoluteFollow.run is following.AbsoluteFollow.run
    assert teleop.HoldControl.cancel_return is homing.HoldControl.cancel_return
    monkeypatch.setattr(teleop, 'time', SimpleNamespace(monotonic=lambda: 42.0))
    assert teleop.AbsoluteFollow._now() == teleop.HoldControl._now() == 42.0


def test_cancel_recaptures_measured_pose_and_restarts_return_timers(arm, monkeypatch):
    config = load([])
    control = homing.HoldControl(config, arm)
    now = [0.0]
    monkeypatch.setattr(control, '_now', lambda: now[0])
    control.capture()
    assert not control.step(True)[1]
    arm.values[:6] = [0.0] * 6
    assert not control.step(True)[1]
    assert control.settled == 1
    arm.values[0] = 0.05
    arm.values[-1] = 0.37
    fixed = control.cancel_return()
    assert fixed == arm.values
    assert arm.commands[-1] == (fixed, config.teleop.return_speed_rad_s)
    assert control.started is None and not control.best and not control.progress_at
    assert control.settled == 0
    now[0] += 2 * config.teleop.return_timeout_s
    arm.values[0] += 0.005
    assert control.step(False) == (fixed, False)
    assert not control.step(True)[1]
    assert control.started == now[0]


@pytest.mark.parametrize('fault', ['feedback', 'timeout', 'disable', 'send'])
def test_cancel_never_reuses_old_target_on_fault(arm, fault, monkeypatch):
    config = load([])
    stop = Event()
    control = homing.HoldControl(config, arm, stop)
    control.capture()
    control.step(True)
    if fault == 'feedback':
        arm.motors['joint_4'].enabled = False
    elif fault == 'timeout':
        clock = iter([0.0, 2 * config.teleop.hold_feedback_timeout_s])
        monkeypatch.setattr(control, '_now', lambda: next(clock))
    elif fault == 'disable':
        stop.set()
    else:
        def fail(*args, **kwargs):
            raise RuntimeError('总线断开')
        arm.send_action = fail
    with pytest.raises((RuntimeError, TimeoutError)):
        control.cancel_return()
    assert control.target is None and len(arm.commands) == 2
    with pytest.raises(RuntimeError, match='请先捕获'):
        control.step(False)


@pytest.mark.parametrize('fault', ['connected', 'driver', 'bus', 'motor'])
def test_disconnect_requires_all_clear(arm, fault):
    arm.is_connected = False
    arm.disable_failed = False
    arm.bus = SimpleNamespace(is_open=False)
    for motor in arm.motors.values():
        motor.enabled = False
    homing.verify_disconnect(arm)
    if fault == 'connected':
        arm.is_connected = True
    elif fault == 'driver':
        arm.disable_failed = True
    elif fault == 'bus':
        arm.bus.is_open = True
    else:
        arm.motors['gripper'].enabled = True
    with pytest.raises(RuntimeError, match='未确认失能'):
        homing.verify_disconnect(arm)


def test_reset_caps_motion_and_checks_gripper_feedback(arm):
    control = homing.HoldControl(load([]), arm)
    control.capture()
    target, reached = control.step(True, step_cap=0.002, gripper_goal=0.0)
    assert not reached and target[0] == pytest.approx(0.398)
    assert 0 < arm.values[6] - target[6] <= control.limits['max_delta'][6]
    arm.values[:6] = [0.0] * 6
    for _ in range(4):
        assert not control.step(True, gripper_goal=0.0)[1]
    arm.values[6] = 0.0
    for _ in range(control.settings['return_settle_frames']):
        _, reached = control.step(True, gripper_goal=0.0)
    assert reached
