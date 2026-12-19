"""使用真实 HoldControl 和模拟的七轴设备验证采集进程控制协议。"""

import json
from types import SimpleNamespace

import pytest

from ilbench.config import load
from ilbench.hardware.dm_arm.teleop import JOINT_NAMES
from ilbench.runtime import record_control
from ilbench.runtime.record_control import RecordControl, RecordStopped


class FakeFollower:
    def __init__(self, control):
        self.control = control
        self.motors = {name: SimpleNamespace(enabled=True, velocity=0.0) for name in JOINT_NAMES}
        self.actual = [0.05, 0.03, 0.0, -0.05, 0.0, 0.0, 0.3]
        self.sent = []
        self.is_connected = True
        self.disable_failed = False
        self.disconnects = 0

    def get_observation(self):
        self.control.checkpoint(self)
        return {f"{name}.pos": q for name, q in zip(JOINT_NAMES, self.actual)}

    def send_action(self, action, *, velocity_limit):
        self.control.checkpoint(self)
        self.actual = list(action.values())
        self.sent.append(self.actual)

    def disconnect(self):
        self.disconnects += 1
        self.is_connected = False
        for motor in self.motors.values():
            motor.enabled = False
        self.control.finish(self)


@pytest.fixture
def arm(tmp_path):
    return FakeFollower(RecordControl(tmp_path, load([])))


def state(arm):
    return json.loads((arm.control.folder / "control_state.json").read_text())


def command(arm, action, token):
    (arm.control.folder / "control.json").write_text(json.dumps({"action": action, "token": token}))


def test_hold_requires_explicit_return_and_new_token(arm, monkeypatch):
    control = arm.control
    assert not (control.folder / "control_state.json").exists()
    control.checkpoint(arm)
    active = state(arm)
    assert active["phase"] == "active"
    command(arm, "hold", "stale")
    control.checkpoint(arm)
    command(arm, "return", active["token"])
    control.checkpoint(arm)
    assert state(arm) == active and not arm.sent
    command(arm, "hold", active["token"])
    phases = {"active": active["token"]}

    def tick(period):
        assert control.busy
        assert len(arm.sent) < 20
        current = state(arm)
        phase = current["phase"]
        assert phases.setdefault(phase, current["token"]) == current["token"]
        if len(arm.sent) <= 2:
            assert phase == "holding"
            assert arm.sent[0] == arm.sent[-1]
            command(arm, "return", active["token"] if len(arm.sent) == 1 else current["token"])
        else:
            assert phase == "returning"

    monkeypatch.setattr(record_control, "time", SimpleNamespace(sleep=tick))
    with pytest.raises(RecordStopped):
        control.checkpoint(arm)
    assert not control.busy
    assert state(arm)["phase"] == "disabled"
    phases["disabled"] = state(arm)["token"]
    assert len(set(phases.values())) == 4
    assert arm.disconnects == 1
    assert arm.sent[-1] == [0.0] * 6 + [0.3]
    with pytest.raises(RecordStopped):
        control.checkpoint(arm)
    assert arm.disconnects == 1


@pytest.mark.parametrize("kind", ["file", "command", "signal"])
def test_disable_preempts_initial_activation(arm, kind):
    if kind == "file":
        (arm.control.folder / "control.json").write_text("{")
        (arm.control.folder / "disable").touch()
    elif kind == "command":
        command(arm, "disable", "stale")
    else:
        arm.control.request_disable()
    with pytest.raises(RecordStopped):
        arm.control.checkpoint(arm)
    assert arm.disconnects == 1 and not arm.sent
    assert state(arm)["phase"] == "disabled"


@pytest.mark.parametrize("returning", [False, True])
def test_disable_between_feedback_and_send(arm, monkeypatch, returning):
    control = arm.control
    control.checkpoint(arm)
    command(arm, "hold", state(arm)["token"])
    read = arm.get_observation

    def interrupt():
        obs = read()
        if arm.sent:
            if returning:
                assert state(arm)["phase"] == "returning"
                (control.folder / "disable").touch()
            else:
                control.request_disable()
        return obs

    def tick(period):
        assert len(arm.sent) == 1
        if returning:
            command(arm, "return", state(arm)["token"])

    arm.get_observation = interrupt
    monkeypatch.setattr(record_control, "time", SimpleNamespace(sleep=tick))
    with pytest.raises(RecordStopped):
        control.checkpoint(arm)
    assert len(arm.sent) == arm.disconnects == 1
    assert state(arm)["phase"] == "disabled"


def test_capture_failure_is_terminal_and_preserved(arm):
    ctrl = arm.control
    ctrl.checkpoint(arm)
    command(arm, "hold", state(arm)["token"])
    arm.motors["joint_2"].enabled = False
    with pytest.raises(RuntimeError, match="joint_2"):
        ctrl.checkpoint(arm)
    failure = state(arm)
    assert failure["phase"] == "error" and "joint_2" in failure["error"]
    assert arm.disconnects == 1 and not arm.sent
    ctrl.finish(arm)
    assert state(arm) == failure


@pytest.mark.parametrize("manual", [True, False])
def test_failed_disable_not_reported_as_success(arm, manual):
    arm.control.checkpoint(arm)
    arm.disable_failed = True
    with pytest.raises(RuntimeError, match="未确认失能"):
        if manual:
            arm.control.request_disable()
            arm.control.checkpoint(arm)
        else:
            arm.disconnect()
    assert state(arm)["phase"] == "error"


def test_finish_preserves_recording_failure(arm):
    arm.control.checkpoint(arm)
    try:
        raise ValueError("采集异常")
    except ValueError:
        arm.disconnect()
    assert state(arm)["phase"] == "error"
    assert state(arm)["error"] == "采集异常"


def test_normal_finish_disables_only_after_disconnect(arm):
    arm.control.checkpoint(arm)
    arm.disconnect()
    assert state(arm)["phase"] == "disabled"


def test_cancel_recaptures_and_invalidates_previous_confirmation(arm, monkeypatch):
    control = arm.control
    control.checkpoint(arm)
    command(arm, 'hold', control.token)
    history = []

    def tick(period):
        phase, token = control.phase, control.token
        history.append((phase, token))
        if len(history) == 1:
            command(arm, 'return', token)
        elif len(history) == 2:
            assert phase == 'returning'
            arm.actual[0] = 0.037
            command(arm, 'cancel', token)
        elif len(history) == 3:
            assert phase == 'holding' and token != history[0][1]
            assert arm.sent[-1][0] == 0.037
            command(arm, 'return', history[0][1])
        else:
            assert phase == 'holding' and arm.sent[-1][0] == 0.037
            (control.folder / 'disable').touch()

    monkeypatch.setattr(record_control, 'time', SimpleNamespace(sleep=tick))
    with pytest.raises(RecordStopped):
        control.checkpoint(arm)
    assert control.phase == 'disabled' and arm.disconnects == 1
