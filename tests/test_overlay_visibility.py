import os
from types import SimpleNamespace

import pytest

from vantage import app as application

pytestmark = pytest.mark.skipif(os.name == "nt", reason="detecção de janela no Plasma")


class Overlay:
    def __init__(self):
        self.visible = False

    def isVisible(self):
        return self.visible

    def show(self):
        self.visible = True

    def hide(self):
        self.visible = False


def test_overlay_acompanha_apenas_a_janela_do_jogo(monkeypatch):
    app = application.App.__new__(application.App)
    streams = {20: object(), 30: object()}
    nomes = {10: "steam", 20: "jogo", 30: "firefox", 40: "jogo-opengl"}
    monkeypatch.setattr(application, "_process_name", lambda pid: nomes.get(pid, ""))
    app.fps = SimpleNamespace(snapshot=lambda: streams)
    app._overlay = Overlay()
    app._overlay_vigia = SimpleNamespace(pid=0, tela="")
    app._session = SimpleNamespace(owns_linux_window=lambda pid: pid in {10, 40})

    app._sync_overlay_visibility()
    assert not app._overlay.isVisible()

    for pid, tela, deve_aparecer in (
        (10, "DP-2", False),       # Steam ainda carregando
        (20, "HDMI-A-1", True),   # Vulkan em foco
        (30, "DP-2", False),      # Alt+Tab para o navegador
        (40, "HDMI-A-1", True),   # jogo sem Vulkan aberto pelo app
        (0, "", False),          # fechou a janela; restaram quadros coletados
    ):
        app._overlay_vigia.pid, app._overlay_vigia.tela = pid, tela
        app._sync_overlay_visibility()
        assert app._overlay.isVisible() is deve_aparecer


def test_sem_vigia_o_overlay_fica_escondido():
    app = application.App.__new__(application.App)
    app._overlay = Overlay()
    app._overlay_vigia = None
    app._sync_overlay_visibility()
    assert not app._overlay.isVisible()
