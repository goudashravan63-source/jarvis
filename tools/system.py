"""System information, volume and media keys, brightness, lock and sleep."""

import ctypes
import os

import psutil

from tools import desktop, youtube
from tools._ps import powershell
from tools.registry import Risk, Tool, schema

_MEDIA = {
    "volume_up": 0xAF,
    "volume_down": 0xAE,
    "mute": 0xAD,
    "play_pause": 0xB3,
    "next": 0xB0,
    "previous": 0xB1,
}


def system_info() -> str:
    memory = psutil.virtual_memory()
    disk = psutil.disk_usage(os.environ.get("SystemDrive", "") + os.sep)
    battery = psutil.sensors_battery()
    gb = 1024**3
    power = (
        f"{battery.percent:.0f}% ({'charging' if battery.power_plugged else 'on battery'})"
        if battery
        else "none"
    )
    return (
        f"CPU {psutil.cpu_percent(interval=0.1):.0f}%. "
        f"RAM {memory.percent:.0f}% used of {memory.total / gb:.1f} GB. "
        f"Battery {power}. "
        f"Disk {disk.free / gb:.0f} GB free of {disk.total / gb:.0f} GB."
    )


_PLAYER = ("skip_ad", "full_screen", "exit_full_screen")  # on the open YouTube video


def media(action: str, times: int = 1) -> str:
    if action in _PLAYER:
        return youtube.player(action)
    if action not in _MEDIA:
        raise ValueError(f"Unknown media action: {action}")
    for _ in range(max(1, min(times, 50))):
        desktop.press([_MEDIA[action]])
    return f"Done: {action.replace('_', ' ')}."


def brightness(level: int) -> str:
    if isinstance(level, bool) or not isinstance(level, int):
        raise ValueError("Brightness must be a whole number from 0 to 100.")
    level = max(0, min(level, 100))
    powershell(
        "$ErrorActionPreference='Stop'\n"
        "Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods | "
        "Invoke-CimMethod -MethodName WmiSetBrightness "
        f"-Arguments @{{Timeout=1;Brightness={level:d}}} | Out-Null"
    )
    return f"Brightness set to {level}%."


def power(action: str) -> str:
    if action == "lock":
        if not ctypes.windll.user32.LockWorkStation():
            raise OSError("Windows would not lock.")
        return "Locked."
    if action == "sleep":
        if not ctypes.windll.powrprof.SetSuspendState(0, 0, 0):
            raise OSError("Windows would not sleep.")
        return "Going to sleep."
    raise ValueError(f"Unknown power action: {action}")


TOOLS = [
    Tool(
        name="system_info",
        description="CPU, RAM, battery, disk.",
        parameters=schema({}),
        run=system_info,
        risk=lambda a: Risk.SAFE,
        summary=lambda a: "Check the system",
        read_only=lambda a: True,
    ),
    Tool(
        name="media",
        description="Volume (step 2%), playback, YouTube ad skip and full screen.",
        parameters=schema(
            {
                "action": {"type": "string", "enum": [*_MEDIA, *_PLAYER]},
                "times": {"type": "integer"},
            },
            "action",
        ),
        run=media,
        risk=lambda a: Risk.SAFE,
        summary=lambda a: f"Media: {a.get('action', '').replace('_', ' ')}",
    ),
    Tool(
        name="brightness",
        description="Set screen brightness 0-100.",
        parameters=schema({"level": {"type": "integer"}}, "level"),
        run=brightness,
        risk=lambda a: Risk.SAFE,
        summary=lambda a: f"Set brightness to {a.get('level')}",
    ),
    Tool(
        name="power",
        outward=True,
        description="Lock the screen or sleep.",
        parameters=schema({"action": {"type": "string", "enum": ["lock", "sleep"]}}, "action"),
        run=power,
        risk=lambda a: Risk.SAFE if a.get("action") == "lock" else Risk.RISKY,
        summary=lambda a: "Lock the laptop" if a.get("action") == "lock" else "Put it to sleep",
    ),
]
