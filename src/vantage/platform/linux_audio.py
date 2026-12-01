"""Envia os streams de uma sessão de jogo à saída HDMI no PipeWire."""
from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from threading import Event, Thread

from .. import log

_log = log.get("linux.audio")
_COMMUNICATION = {"communication", "phone", "notification", "event", "accessibility"}


def available() -> bool:
    return bool(shutil.which("pactl"))


def _pactl(*args: str) -> str:
    result = subprocess.run(["pactl", *args], capture_output=True, text=True, errors="replace",
                            timeout=1.5, check=True)
    return result.stdout.strip()


def _list(kind: str) -> list[dict]:
    rows = json.loads(_pactl("--format=json", "list", kind))
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError(f"Resposta inválida do pactl para {kind}.")
    return rows


def _ports(card: dict) -> dict:
    ports = card.get("ports") or {}
    return ports if isinstance(ports, dict) else {port["name"]: port for port in ports}


def _monitor_key(name: str) -> str:
    return " ".join(name.casefold().split())


def _find_port(cards: list[dict], monitor: str) -> tuple[dict, str, dict] | None:
    candidates = []
    for card in cards:
        for name, port in _ports(card).items():
            props = port.get("properties") or {}
            if not (name.startswith("hdmi-") or props.get("port.type") == "hdmi"):
                continue
            label = _monitor_key(props.get("device.product.name") or "")
            if monitor and label == monitor and port.get("availability") != "not available":
                candidates.append((card, name, port))
    return candidates[0] if len(candidates) == 1 else None


def _on_card(sink: dict, card: dict) -> bool:
    properties = sink.get("properties") or {}
    device = sink.get("card")
    if device is None:
        device = properties.get("device.id")
    if device is not None and str(device) == str(card.get("index")):
        return True
    path = (card.get("properties") or {}).get("device.bus_path")
    return bool(path and path == properties.get("device.bus_path"))


def _stream_key(stream: dict) -> tuple:
    props = stream.get("properties") or {}
    return (stream["index"], stream.get("client"), props.get("object.serial"),
            props.get("application.process.id"))


@dataclass(frozen=True)
class _Profile:
    card: str
    mode: str
    default: str


@dataclass(frozen=True)
class _Move:
    source: str
    target: str
    generation: tuple


class _Router:
    def __init__(self, monitor_name: str, matches_pid, cancelled=lambda: False) -> None:
        self.monitor = _monitor_key(monitor_name)
        self.matches_pid = matches_pid
        self.cancelled = cancelled
        self.moves: dict[tuple, _Move] = {}
        self.destination_generation = None
        self.status = "Aguardando áudio do jogo"
        self.profile: _Profile | None = None
        self.attempted_profile = False
        self.check_default = False
        self.routing_blocked = False

    def poll(self) -> None:
        if self.routing_blocked:
            return
        inputs = _list("sink-inputs")
        present = {_stream_key(stream) for stream in inputs}
        self.moves = {key: route for key, route in self.moves.items() if key in present}
        games = [stream for stream in inputs if self._belongs_to_game(stream)]
        if self.cancelled():
            return
        if not games:
            self.status = "Aguardando áudio do jogo"
            return
        target = _find_port(_list("cards"), self.monitor)
        if target is None:
            self._destination_lost()
            return
        card, port_name, port = target
        sinks = _list("sinks")
        destination = next((sink for sink in sinks if sink.get("active_port") == port_name
                            and _on_card(sink, card)), None)
        if destination is None:
            self._destination_lost()
            self._enable_stereo(card, port)
            return
        self.destination_generation = (destination["index"],
                                       (destination.get("properties") or {}).get("object.serial"))
        generation = self.destination_generation
        if self.check_default and self.profile:
            default = _pactl("get-default-sink")
            self.check_default = False
            if default != self.profile.default:
                # Um perfil novo pode subir na prioridade automática do WirePlumber.
                self.routing_blocked = True
                self.status = "Áudio HDMI indisponível sem alterar a saída padrão"
                self.restore()
                return
        if self.cancelled():
            return
        names = {sink["index"]: sink["name"] for sink in sinks}
        routed = 0
        for stream in games:
            if self.cancelled():
                break
            key = _stream_key(stream)
            source = names.get(stream.get("sink"))
            previous = self.moves.get(key)
            if source == destination["name"]:
                routed += 1
                continue
            if not source or (previous and previous.generation == generation):
                continue
            # Uma renegociação do HDMI pode recriar o sink no PipeWire. Mantém
            # a saída original para a restauração mesmo depois da reconexão.
            move = _Move(previous.source if previous else source, destination["name"], generation)
            try:
                _pactl("move-sink-input", str(stream["index"]), destination["name"])
            except subprocess.TimeoutExpired:
                self.moves[key] = move
                raise
            except subprocess.CalledProcessError as error:
                _log.debug("não foi possível mover o stream %s: %s", stream["index"], error)
            else:
                self.moves[key] = move
                routed += 1
        self.status = ("Áudio do jogo em HDMI" if routed == len(games) else
                       "Áudio do jogo em mais de uma saída" if routed else "Áudio do jogo na outra saída")

    def _destination_lost(self) -> None:
        self.status = "Aguardando saída HDMI da tela de jogo"
        if self.destination_generation is not None:
            self.destination_generation = None
            self.attempted_profile = False

    def _belongs_to_game(self, stream: dict) -> bool:
        props = stream.get("properties") or {}
        if str(props.get("media.role", "")).casefold() in _COMMUNICATION:
            return False
        try:
            # Nos clientes PulseAudio, pipewire.sec.pid pode ser o do próprio
            # servidor de compatibilidade, em vez do processo do jogo.
            pid = int(props.get("application.process.id") or props.get("pipewire.sec.pid") or 0)
        except (TypeError, ValueError):
            return False
        return pid > 0 and self.matches_pid(pid)

    def _enable_stereo(self, card: dict, port: dict) -> None:
        if self.attempted_profile or card.get("active_profile") != "off":
            return
        mode = next((name for name in port.get("profiles", ())
                     if name.startswith("output:hdmi-stereo")), None)
        if not mode or self.cancelled():
            return
        default = _pactl("get-default-sink")
        if not default or self.cancelled():
            return
        self.attempted_profile = True
        self.profile = _Profile(card["name"], mode, default)
        self.check_default = True
        _pactl("set-card-profile", card["name"], mode)

    def restore(self) -> None:
        if not self.moves and not self.profile:
            return
        sinks = _list("sinks")
        names = {sink["index"]: sink["name"] for sink in sinks}
        for stream in _list("sink-inputs"):
            key = _stream_key(stream)
            move = self.moves.get(key)
            if move and move.source in names.values() and names.get(stream.get("sink")) == move.target:
                try:
                    _pactl("move-sink-input", str(stream["index"]), move.source)
                except subprocess.SubprocessError as error:
                    _log.debug("não foi possível mover o stream %s de volta: %s", stream["index"], error)
        self.moves.clear()
        profile = self.profile
        if profile is None:
            return
        card = next((item for item in _list("cards") if item["name"] == profile.card), None)
        if card is None or card.get("active_profile") != profile.mode:
            self.profile = None
            return
        card_sinks = {sink["index"]: sink["name"] for sink in sinks if _on_card(sink, card)}
        if not self.routing_blocked and not self.check_default and card_sinks:
            if _pactl("get-default-sink") in card_sinks.values():
                self.profile = None
                return
        if not any(stream.get("sink") in card_sinks for stream in _list("sink-inputs")):
            _pactl("set-card-profile", profile.card, "off")
            self.profile = None


class GameAudio:
    """Roteia o áudio em segundo plano e desfaz apenas as mudanças da sessão."""

    def __init__(self, monitor_name: str, matches_pid, *, previous: GameAudio | None = None) -> None:
        self._stop = Event()
        self._router = _Router(monitor_name, matches_pid, self._stop.is_set)
        self._thread = Thread(target=self._run, args=(previous,), name="vantage-game-audio", daemon=True)
        self._thread.start()

    @property
    def status(self) -> str:
        return self._router.status

    def stop(self) -> None:
        self._stop.set()

    def wait(self, timeout: float | None = None) -> None:
        self._thread.join(timeout)

    def _run(self, previous: GameAudio | None) -> None:
        if previous is not None:
            previous.wait()
        try:
            while not self._stop.is_set():
                try:
                    self._router.poll()
                except (OSError, AttributeError, KeyError, TypeError, ValueError, subprocess.SubprocessError) as error:
                    self._router.status = "Aguardando o servidor de áudio responder"
                    _log.debug("roteamento de áudio indisponível: %s", error)
                self._stop.wait(1.2)
        finally:
            try:
                self._router.restore()
            except (OSError, AttributeError, KeyError, TypeError, ValueError, subprocess.SubprocessError) as error:
                _log.warning("não foi possível devolver o áudio da sessão: %s", error)
