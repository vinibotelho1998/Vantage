"""Inventário e leitura passiva dos controles do kernel Linux."""
from __future__ import annotations

import os
import struct
from dataclasses import dataclass
from pathlib import Path

_EVENT = struct.Struct("=IhBB")
_BUTTON = 1
_AXIS = 2
_INITIAL = 0x80


@dataclass(frozen=True)
class GamepadDevice:
    name: str
    path: Path
    transport: str


def has_gamepad_buttons(entry: Path) -> bool:
    """O kernel também cria jsN para alguns ponteiros e teclados virtuais."""
    try:
        words = (entry / "device/capabilities/key").read_text().split()
        bits = int("".join(f"{int(word, 16):0{struct.calcsize('L') * 2}x}" for word in words), 16)
    except (OSError, ValueError):
        return False
    return bool((bits >> 0x120) & ((1 << 64) - 1))


def list_gamepads(sysfs=Path("/sys/class/input"), devices=Path("/dev/input")) -> list[GamepadDevice]:
    found = []
    for entry in sorted(Path(sysfs).glob("js[0-9]*")):
        if not entry.name[2:].isdecimal() or not has_gamepad_buttons(entry):
            continue
        try:
            name = (entry / "device/name").read_text().strip()
        except OSError:
            continue
        try:
            bus = int((entry / "device/id/bustype").read_text().strip(), 16)
        except (OSError, ValueError):
            bus = 0
        transport = {3: "USB", 5: "Bluetooth", 6: "Virtual"}.get(bus, "Linux")
        found.append(GamepadDevice(name or entry.name, Path(devices) / entry.name, transport))
    return found


class GamepadReader:
    """Cada leitor recebe seus próprios eventos do joystick, sem tomar o controle do jogo."""

    def __init__(self, path: Path) -> None:
        self._fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
        self.axes: dict[int, int] = {}
        self.buttons: dict[int, bool] = {}

    def poll(self) -> None:
        # O limite por leitura impede um controle ruidoso de ocupar a interface.
        try:
            raw = os.read(self._fd, _EVENT.size * 128)
        except BlockingIOError:
            return
        if not raw:
            raise OSError("O controle foi desconectado.")
        for _, value, kind, number in _EVENT.iter_unpack(raw):
            kind &= ~_INITIAL
            if kind == _BUTTON:
                self.buttons[number] = bool(value)
            elif kind == _AXIS:
                self.axes[number] = max(-100, min(100, round(value * 100 / 32767)))

    def close(self) -> None:
        os.close(self._fd)
