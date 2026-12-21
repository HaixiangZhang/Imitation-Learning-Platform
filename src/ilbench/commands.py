"""按入口限定可分发的模块名，避免加载未使用的业务和硬件依赖。"""

_SHARED = {
    'record': 'ilbench.data.record',
    'inspect': 'ilbench.data.inspect',
    'train': 'ilbench.train',
    'inference': 'ilbench.inference',
    'evaluate': 'ilbench.evaluate',
}

CLI_COMMANDS = {
    **_SHARED,
    'teleop': 'ilbench.hardware.dm_arm.teleop',
    'calibrate': 'ilbench.hardware.dm_arm.calibration',
    'reset': 'ilbench.hardware.dm_arm.reset',
    'hardware-check': 'ilbench.hardware.dm_arm.check',
    'gripper': 'ilbench.hardware.dm_arm.gripper',
}

STUDIO_MODULES = {
    **_SHARED,
    'remote': 'ilbench.remote_inference',
}
