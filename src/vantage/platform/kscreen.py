"""Gerenciamento de saídas ativas e inativas pelo KScreen no Plasma Wayland."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import shutil
import subprocess


_DRM = Path("/sys/class/drm")
_ROTATION = {1: 0, 2: 90, 4: 180, 8: 270, 16: 0, 32: 90, 64: 180, 128: 270}
_ORIENTATION = {0: "none", 90: "left", 180: "inverted", 270: "right",
                "flipped": "flipped", "flipped90": "flipped90",
                "flipped180": "flipped180", "flipped270": "flipped270"}
_FLIPPED = {16: "flipped", 32: "flipped90", 64: "flipped180", 128: "flipped270"}


@dataclass(frozen=True)
class Mode:
    width: int
    height: int
    refresh: float
    id: str = ""

    @property
    def label(self) -> str:
        return f"{self.width} × {self.height} · {self.refresh:g} Hz"

    def as_key(self) -> tuple[int, int, float]:
        return self.width, self.height, self.refresh


@dataclass(frozen=True)
class Display:
    device: str
    name: str
    monitor_id: str
    active: bool
    primary: bool
    mode: Mode | None
    position: tuple[int, int]
    rotation: int
    native: tuple[int, int] | None
    modes: tuple[Mode, ...]
    scale: float
    logical_size: tuple[int, int]
    priority: int
    id: int
    mirror: str = ""
    flipped: str = ""
    can_disable: bool = True


def available() -> bool:
    desktop = (os.environ.get("XDG_CURRENT_DESKTOP") or "").lower().split(":")
    kde = "kde" in desktop or os.environ.get("KDE_FULL_SESSION") == "true"
    wayland = (os.environ.get("XDG_SESSION_TYPE") == "wayland"
               or bool(os.environ.get("WAYLAND_DISPLAY")))
    return kde and wayland and bool(shutil.which("kscreen-doctor"))


def _doctor(*args: str) -> str:
    try:
        proc = subprocess.run(["kscreen-doctor", *args], capture_output=True, text=True,
                              errors="replace", timeout=5, check=False)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("O KScreen demorou para responder.") from exc
    except OSError as exc:
        raise RuntimeError("Não foi possível abrir o KScreen.") from exc
    if proc.returncode:
        detail = (proc.stderr.strip() or proc.stdout.strip()).splitlines()
        message = "O KScreen não conseguiu concluir a operação."
        raise RuntimeError(f"{message} {detail[-1]}" if detail else message)
    return proc.stdout


def _edid(connector: str) -> tuple[str, str]:
    for path in _DRM.iterdir() if _DRM.is_dir() else ():
        if path.name.partition("-")[2] != connector:
            continue
        try:
            data = (path / "edid").read_bytes()
        except OSError:
            continue
        if len(data) < 128 or data[:8] != b"\x00\xff\xff\xff\xff\xff\xff\x00":
            continue
        name = ""
        for offset in range(54, 126, 18):
            descriptor = data[offset:offset + 18]
            if descriptor[:5] == b"\x00\x00\x00\xfc\x00":
                name = descriptor[5:].split(b"\n", 1)[0].decode("ascii", "ignore").strip(" \x00")
                break
        identity = sha256(data[8:16]).hexdigest()[:16]
        return name, f"{connector}-{identity}"
    return "", connector


def _size(values: dict) -> tuple[int, int]:
    return int(values.get("width", 0)), int(values.get("height", 0))


def _display(raw: dict, connectors: dict[int, str], with_modes: bool) -> Display:
    device = raw["name"]
    name, monitor_id = _edid(device)
    modes = tuple(
        Mode(*_size(mode["size"]), round(float(mode["refreshRate"]), 3), str(mode["id"]))
        for mode in raw.get("modes", [])
    )
    by_id = {mode.id: mode for mode in modes}
    preferred = [by_id[str(mid)] for mid in raw.get("preferredModes", []) if str(mid) in by_id]
    native_mode = max(preferred, key=Mode.as_key, default=None)
    current = by_id.get(str(raw.get("currentModeId", "")))
    size = _size(raw.get("size", {}))
    native = (native_mode.width, native_mode.height) if native_mode else None
    pos = raw.get("pos", {})
    scale = float(raw.get("scale") or 1.0)
    rotation = raw.get("rotation", 1)
    degrees = _ROTATION.get(rotation, 0)
    width, height = size if all(size) else (native or (0, 0))
    if current:
        width, height = current.width, current.height
    if degrees in (90, 270):
        width, height = height, width
    priority = int(raw.get("priority") or 0)
    active = bool(raw.get("enabled", True))
    return Display(device, name or raw.get("model") or device, monitor_id, active,
                   active and (priority == 1 or bool(raw.get("primary"))), current,
                   (int(pos.get("x", 0)), int(pos.get("y", 0))), degrees, native,
                   tuple(sorted(modes, key=Mode.as_key, reverse=True)) if with_modes else (),
                   scale, (round(width / scale), round(height / scale)), priority,
                   int(raw["id"]), connectors.get(raw.get("replicationSource"), ""),
                   _FLIPPED.get(rotation, ""), "enabled" in raw)


def list_displays(with_modes: bool = True) -> list[Display]:
    """Inclui as saídas conectadas que o compositor deixou fora do desktop."""
    response = _doctor("-j")
    try:
        connected = [raw for raw in json.loads(response)["outputs"] if raw.get("connected")]
        connectors = {int(raw["id"]): raw["name"] for raw in connected}
        return [_display(raw, connectors, with_modes) for raw in connected]
    except (TypeError, ValueError, KeyError, AttributeError, OSError) as exc:
        raise RuntimeError("O KScreen não retornou uma lista de telas válida.") from exc


def snapshot() -> list[dict]:
    """Registra as escolhas do compositor antes de uma troca temporária."""
    return [
        {"device": d.device, "monitor_id": d.monitor_id, "name": d.name,
         "active": d.active, "primary": d.primary, "position": list(d.position),
         "mode": list(d.mode.as_key()) if d.mode else None,
         "rotation": d.flipped or d.rotation, "scale": d.scale,
         "priority": d.priority, "mirror": d.mirror}
        for d in list_displays(with_modes=False)
    ]


def _match_mode(d: Display, requested: Mode | list | tuple) -> Mode:
    key = requested.as_key() if isinstance(requested, Mode) else tuple(requested)
    if d.mode and d.mode.as_key() == key:
        return d.mode
    if isinstance(requested, Mode) and requested.id:
        exact = next((mode for mode in d.modes if mode.id == requested.id and mode.as_key() == key), None)
        if exact:
            return exact
    candidates = [mode for mode in d.modes if (mode.width, mode.height) == key[:2]]
    found = min(candidates, key=lambda m: abs(m.refresh - key[2]), default=None)
    # Aceita a taxa arredondada de um perfil salvo com Hz inteiros.
    if found is None or abs(found.refresh - key[2]) >= 1:
        raise ValueError(f"O modo escolhido não está disponível em {d.name}.")
    return found


def _ref(d: Display) -> str:
    # O kscreen-doctor usa pontos como separadores. Aceita o id numérico legado.
    return str(d.id) if "." in d.device else d.device


def _beside(position: tuple[int, int], size: tuple[int, int],
            other_position: tuple[int, int], other_size: tuple[int, int]) -> bool:
    x, y = position
    width, height = size
    ox, oy = other_position
    ow, oh = other_size
    shared_x = x < ox + ow and ox < x + width
    shared_y = y < oy + oh and oy < y + height
    return ((shared_y and (x == ox + ow or x + width == ox))
            or (shared_x and (y == oy + oh or y + height == oy)))


def _positions(displays: list[Display], entries: dict[str, dict], enabled: dict[str, bool],
               mirrors: dict[str, str]) -> dict[str, tuple[int, int]]:
    positions = {d.device: tuple(entries.get(d.device, {}).get("position", d.position))
                 for d in displays}
    independent = [d for d in displays if enabled[d.device] and not mirrors[d.device]]
    placed = [d for d in independent if d.active or "position" in entries.get(d.device, {})]
    for d in independent:
        if d in placed:
            continue
        position = positions[d.device]
        if not placed:
            positions[d.device] = (0, 0)
        elif min(position) < 0 or not any(
            _beside(position, d.logical_size, positions[other.device], other.logical_size)
            for other in placed
        ):
            right = max(positions[other.device][0] + other.logical_size[0] for other in placed)
            top = min(positions[other.device][1] for other in placed)
            positions[d.device] = (right, top)
        placed.append(d)
    # O Wayland do Plasma exige coordenadas >= 0 para telas ligadas.
    dx = min([0, *(positions[d.device][0] for d in independent)])
    dy = min([0, *(positions[d.device][1] for d in independent)])
    if dx or dy:
        for d in independent:
            x, y = positions[d.device]
            positions[d.device] = (x - dx, y - dy)
    return positions


def _changes(d: Display, entry: dict, position: tuple[int, int], active: bool,
             mirror: str, by_connector: dict[str, Display]) -> list[str]:
    prefix = f"output.{_ref(d)}."
    args = []
    if active != d.active:
        if not d.can_disable:
            raise ValueError(f"O compositor não permite desligar {d.name}.")
        args.append(prefix + ("enable" if active else "disable"))
    if position != d.position and not mirror:
        args.append(prefix + f"position.{int(position[0])},{int(position[1])}")
    if (requested := entry.get("mode")) is not None:
        mode = _match_mode(d, requested)
        if mode != d.mode:
            args.append(prefix + f"mode.{mode.id}")
    if "scale" in entry:
        scale = float(entry["scale"])
        if not math.isfinite(scale) or scale <= 0:
            raise ValueError("Escala de tela inválida.")
        if scale != d.scale:
            args.append(prefix + f"scale.{scale:g}")
    rotation = d.flipped or d.rotation
    requested_rotation = entry.get("rotation", rotation)
    if requested_rotation != rotation:
        if requested_rotation not in _ORIENTATION:
            raise ValueError("Orientação de tela inválida.")
        args.append(prefix + f"rotation.{_ORIENTATION[requested_rotation]}")
    if mirror != d.mirror:
        args.append(prefix + f"mirror.{_ref(by_connector[mirror]) if mirror else 'none'}")
    return args


def _priority_changes(displays: list[Display], entries: dict[str, dict],
                      active: dict[str, bool], mirrors: dict[str, str]) -> list[str]:
    current = sorted((d for d in displays if active[d.device] and not mirrors[d.device]),
                     key=lambda d: (not d.active, d.priority or 100, d.id))
    requested = [d for d in current if entries.get(d.device, {}).get("primary")]
    if len(requested) > 1:
        raise ValueError("Escolha uma única tela principal.")
    desired = sorted(current, key=lambda d: (
        d not in requested, entries.get(d.device, {}).get("priority") or d.priority or 100,
    ))
    if not desired:
        raise ValueError("Mantenha pelo menos uma tela ligada e sem espelhamento.")
    if any(entries.get(d.device, {}).get("primary") for d in displays if d not in current):
        raise ValueError("A tela principal precisa estar ligada e sem espelhamento.")
    if desired == current and (not requested or requested[0].primary):
        return []
    if desired == [desired[0], *(d for d in current if d != desired[0])]:
        return [f"output.{_ref(desired[0])}.primary"]
    # Cada comando move uma saída para o início. Do fim para o início, a
    # prioridade final corresponde à ordem guardada no perfil.
    return [f"output.{_ref(d)}.primary" for d in reversed(desired)]


def apply_profile(entries: list[dict], topology: str = "") -> tuple[bool, str]:
    """Aplica apenas as mudanças pedidas, em uma transação do compositor."""
    try:
        displays = list_displays()
        by_connector = {d.device: d for d in displays}
        by_id = {d.monitor_id: d for d in displays}
        requested = {}
        for entry in entries:
            monitor_id = entry.get("monitor_id")
            d = by_id.get(monitor_id) if monitor_id else by_connector.get(entry.get("device"))
            if d:
                requested[d.device] = entry
        if not requested:
            return False, "As telas escolhidas não estão conectadas."
        enabled = {d.device: requested.get(d.device, {}).get("active", d.active) for d in displays}
        if not any(enabled.values()):
            return False, "Mantenha pelo menos uma tela ligada."
        mirrors = {d.device: requested.get(d.device, {}).get("mirror", d.mirror) for d in displays}
        if topology == "clone":
            anchor = next((d for d in displays if enabled[d.device] and
                           requested.get(d.device, {}).get("primary")), None)
            if anchor is None:
                return False, "Escolha uma tela principal para o espelhamento."
            mirrors = {d.device: anchor.device if d != anchor and enabled[d.device] else ""
                       for d in displays}
        for connector, source in mirrors.items():
            if source and source not in by_connector:
                mirrors[connector] = ""
            elif source and enabled[connector] and (not enabled[source] or mirrors[source] or source == connector):
                if requested.get(connector, {}).get("mirror"):
                    raise ValueError("A origem do espelhamento precisa estar ligada e independente.")
                mirrors[connector] = ""
        positions = _positions(displays, requested, enabled, mirrors)
        args = []
        for d in displays:
            args.extend(_changes(d, requested.get(d.device, {}), positions[d.device],
                                 enabled[d.device], mirrors[d.device], by_connector))
        args.extend(_priority_changes(displays, requested, enabled, mirrors))
        if args:
            _doctor(*args)
    except (RuntimeError, ValueError, TypeError, IndexError, OverflowError) as exc:
        return False, str(exc)
    return True, ""


def set_enabled(device: str, active: bool) -> tuple[bool, str]:
    return apply_profile([{"device": device, "active": active}])


def set_primary(device: str) -> tuple[bool, str]:
    return apply_profile([{"device": device, "primary": True}])


def set_mode(device: str, mode: Mode) -> tuple[bool, str]:
    return apply_profile([{"device": device, "mode": mode}])


def set_rotation(device: str, degrees: int) -> tuple[bool, str]:
    return apply_profile([{"device": device, "rotation": degrees}])


def set_scale(device: str, scale: float) -> tuple[bool, str]:
    return apply_profile([{"device": device, "scale": scale}])


def set_positions(positions: dict[str, tuple[int, int]]) -> tuple[bool, str]:
    return apply_profile([{"monitor_id": mid, "position": point} for mid, point in positions.items()])
