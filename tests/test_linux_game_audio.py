from copy import deepcopy
from threading import Event
from unittest.mock import Mock

import pytest

from vantage.platform import linux_audio


TV = {"index": 8, "name": "tv-hdmi", "active_port": "hdmi-output-0", "properties": {"device.id": "5"}}
HEADSET = {"index": 2, "name": "headset"}
EXTERNAL = {"index": 3, "name": "external-speaker"}
PROFILE = "output:hdmi-stereo"


def _stream(index, pid, *, role="game", sink=2):
    return {"index": index, "sink": sink, "client": index + 100,
            "properties": {"application.process.id": str(pid), "media.role": role,
                           "object.serial": str(index + 200)}}


class _Audio:
    def __init__(self):
        self.commands = []
        self.inputs = []
        self.default = "headset"
        self.default_changes_to_hdmi = False
        self.card = {"name": "gpu-hdmi", "index": 5, "active_profile": "off",
                     "ports": {"hdmi-output-0": {"availability": "available", "profiles": [PROFILE],
                                                 "properties": {"device.product.name": "Beyond TV"}},
                               "hdmi-output-1": {"availability": "available", "profiles": [PROFILE],
                                                 "properties": {"device.product.name": "LG UltraGear"}}}}

    def list(self, kind):
        sinks = [HEADSET, EXTERNAL] + ([TV] if self.card["active_profile"] != "off" else [])
        return deepcopy({"cards": [self.card], "sinks": sinks, "sink-inputs": self.inputs}[kind])

    def pactl(self, *args):
        if args == ("get-default-sink",):
            return self.default
        self.commands.append(args)
        if args[0] == "set-card-profile":
            self.card["active_profile"] = args[2]
            if self.default_changes_to_hdmi:
                self.default = "headset" if args[2] == "off" else "tv-hdmi"
        if args[0] == "move-sink-input":
            sink = next(item for item in self.list("sinks") if item["name"] == args[2])
            next(stream for stream in self.inputs if stream["index"] == int(args[1]))["sink"] = sink["index"]
        return ""


@pytest.fixture
def audio(monkeypatch):
    audio = _Audio()
    monkeypatch.setattr(linux_audio, "_list", audio.list)
    monkeypatch.setattr(linux_audio, "_pactl", audio.pactl)
    return audio


def test_encaminha_apenas_sons_do_jogo_e_devolve_tudo(audio):
    audio.inputs = [_stream(19, 100), _stream(20, 200), _stream(21, 100, role="Communication")]
    audio.inputs[0]["properties"]["pipewire.sec.pid"] = "150"
    router = linux_audio._Router("Beyond TV", lambda pid: pid == 100)

    router.poll()
    router.poll()
    router.poll()
    assert [stream["sink"] for stream in audio.inputs] == [8, 2, 2]
    router.restore()

    assert audio.commands == [("set-card-profile", "gpu-hdmi", PROFILE),
                              ("move-sink-input", "19", "tv-hdmi"),
                              ("move-sink-input", "19", "headset"),
                              ("set-card-profile", "gpu-hdmi", "off")]
    assert audio.default == "headset"


def test_sem_stream_do_jogo_ou_tv_identificavel_nao_troca_perfil(audio):
    router = linux_audio._Router("Beyond TV", lambda pid: pid == 100)
    audio.inputs = [_stream(20, 200)]
    router.poll()
    assert not audio.commands

    audio.inputs.append(_stream(19, 100))
    audio.card["ports"]["hdmi-output-2"] = deepcopy(audio.card["ports"]["hdmi-output-0"])
    router.poll()
    assert not audio.commands


def test_preserva_perfil_quando_outro_app_esta_usando_tv(audio):
    audio.inputs = [_stream(19, 100)]
    router = linux_audio._Router("Beyond TV", lambda pid: pid == 100)
    router.poll()
    router.poll()
    audio.inputs.append(_stream(20, 200, sink=8))

    router.restore()

    assert [stream["sink"] for stream in audio.inputs] == [2, 8]
    assert audio.card["active_profile"] == PROFILE


def test_preserva_movimento_manual_do_audio_do_jogo(audio):
    audio.card["active_profile"] = PROFILE
    audio.inputs = [_stream(19, 100)]
    router = linux_audio._Router("Beyond TV", lambda pid: True)
    router.poll()
    audio.inputs[0]["sink"] = EXTERNAL["index"]
    router.poll()
    router.restore()

    assert audio.commands == [("move-sink-input", "19", "tv-hdmi")]
    assert audio.inputs[0]["sink"] == EXTERNAL["index"]


def test_reverte_hdmi_se_wireplumber_mudar_saida_padrao(audio):
    audio.inputs = [_stream(19, 100)]
    audio.default_changes_to_hdmi = True
    router = linux_audio._Router("Beyond TV", lambda pid: True)
    router.poll()
    router.poll()
    router.poll()

    assert audio.commands == [("set-card-profile", "gpu-hdmi", PROFILE),
                              ("set-card-profile", "gpu-hdmi", "off")]
    assert audio.default == "headset"


def test_preserva_hdmi_escolhido_como_padrao_pelo_usuario(audio):
    audio.inputs = [_stream(19, 100)]
    router = linux_audio._Router("Beyond TV", lambda pid: True)
    router.poll()
    router.poll()

    audio.default = "tv-hdmi"
    audio.inputs.clear()
    router.restore()

    assert audio.card["active_profile"] == PROFILE
    assert audio.default == "tv-hdmi"


def test_novo_roteamento_espera_a_recuperacao_da_sessao_anterior(monkeypatch):
    waiting, release, polled = Event(), Event(), Event()
    router = Mock()
    router.poll.side_effect = polled.set
    monkeypatch.setattr(linux_audio, "_Router", Mock(return_value=router))

    def previous_wait():
        waiting.set()
        release.wait(2)

    previous = Mock()
    previous.wait.side_effect = previous_wait
    game_audio = linux_audio.GameAudio("Beyond TV", lambda _pid: True, previous=previous)
    try:
        assert waiting.wait(2)
        router.poll.assert_not_called()
        game_audio.stop()
        release.set()
        game_audio.wait(2)
        assert not polled.is_set()
        router.restore.assert_called_once_with()
    finally:
        game_audio.stop()
        release.set()
        game_audio.wait(2)


def test_reencaminha_depois_de_recriar_saida_hdmi_sem_perder_origem(audio, monkeypatch):
    audio.card["active_profile"] = PROFILE
    audio.inputs = [_stream(19, 100)]
    router = linux_audio._Router("Beyond TV", lambda pid: True)
    router.poll()

    monkeypatch.setitem(TV, "index", 91)
    audio.inputs[0]["sink"] = EXTERNAL["index"]
    router.poll()
    assert audio.inputs[0]["sink"] == 91
    assert router.status == "Áudio do jogo em HDMI"

    router.restore()
    assert audio.inputs[0]["sink"] == HEADSET["index"]
