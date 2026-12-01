import os
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from vantage import app as application
from vantage.config import Settings
from vantage.core import frames as fr
from vantage.sensors.fps import FpsEngine
from vantage.ui.views.benchmark import _texto_relatorio

pytestmark = pytest.mark.skipif(os.name == "nt", reason="benchmark Vulkan e foco do Plasma")


def _stream(pid, name, count):
    return fr.FrameStream(pid=pid, app=name, metrics=fr.FrameMetrics(frames=count))


@pytest.fixture
def desktop(monkeypatch):
    app = application.App.__new__(application.App)
    app.settings = Settings()
    app._linux_last_renderer = 0
    app._session = None
    app._overlay = None
    app._overlay_vigia = SimpleNamespace(pid=123, tela="DP-1", fullscreen=True)
    streams = {124: _stream(124, "jogo.exe", 100), 456: _stream(456, "outro.exe", 1000)}
    app.fps = SimpleNamespace(snapshot=lambda: streams, session_follow=Mock())
    monkeypatch.setattr(application, "_process_name", lambda pid: {123: "jogo.exe", 12: "firefox"}.get(pid, ""))
    monkeypatch.setattr(application, "linux_steam_app_id", lambda pid: "300" if pid in (123, 124) else "")
    return app, streams


def test_kde_associa_janela_e_renderizador_pelo_appid_e_respeita_tela_cheia(desktop):
    app, streams = desktop
    app.settings.fps_only_fullscreen = True

    assert app.game_in_focus()
    assert app._select_stream() is streams[124]
    app._overlay_vigia.fullscreen = False
    assert app._select_stream() is None
    assert app.overlay_stream() is None


def test_overlay_segue_o_jogo_em_foco_e_preserva_o_processo_fixado_no_painel(desktop):
    app, streams = desktop
    app.settings.fps_pin = "outro.exe"

    assert app._select_stream() is streams[456]
    assert app.overlay_stream() is streams[124]
    app._overlay_vigia.pid = 12
    assert app.overlay_stream() is None
    assert not app.game_in_focus()


def test_benchmark_segue_jogo_identificado_sem_adotar_o_processo_fixado(desktop):
    app, streams = desktop
    app.settings.fps_pin = "outro.exe"
    assert app._select_stream() is streams[456]
    assert app.benchmark_target() is streams[124]

    app._overlay_vigia.pid = 12
    assert app.benchmark_target() is streams[124]
    streams.pop(124)
    assert app.benchmark_target() is None


def test_steam_preserva_ram_e_grava_so_o_renderizador_da_sessao(desktop):
    app, _ = desktop
    app._session = SimpleNamespace(owns_linux_window=lambda pid: pid in (123, 124),
                                   confirm_linux_game=Mock(), native_pid=None)
    app._session_bench_pid = 0
    app._session_bench = True
    app._session_priority = ""
    app._bench_active = False
    app.collector = SimpleNamespace(set_game_pid=Mock())
    app.window = SimpleNamespace(isVisible=lambda: False)
    app._apply_launch_priority = Mock()

    app._tick_fast()
    app._session.confirm_linux_game.assert_called_once_with(124)

    app.collector.set_game_pid.assert_called_once_with(124)
    app.fps.session_follow.assert_called_once_with(124)
    app._apply_launch_priority.assert_called_once_with(124)


def test_benchmark_vulkan_grava_resultado_e_omite_quadros_descartados(monkeypatch):
    app = application.App.__new__(application.App)
    app.settings = Settings(bench_autosave=False)
    app.benchmark_target = lambda: _stream(101, "jogo", 120)
    app.fps = FpsEngine()
    app._bench_active = False
    app._bench_rev = 0
    app.bench_history = []
    app.notify = Mock()
    app.show_view = Mock()
    monkeypatch.setattr(application, "_save_last_bench", Mock())
    monkeypatch.setattr(application, "_save_bench_history", Mock())

    app.benchmark_start(30)
    app.fps._registrar([
        ((101, "a"), (i * 0.01, 10.0, *((fr.NAN,) * 6)), "jogo", "|Vulkan", -1)
        for i in range(60)
    ])
    app.benchmark_stop()

    metrics = app.benchmark_last()["metrics"]
    assert metrics.fps_avg == pytest.approx(100.0)
    assert metrics.low_1 == pytest.approx(100.0)
    assert metrics.dropped_pct is None
    assert metrics.render_latency is None
    assert app.benchmark_last()["source"] == "Vulkan"
    relatorio = _texto_relatorio(app.benchmark_last())
    assert "Vulkan" in relatorio and relatorio.count("indisponível nesta captura") == 2
    assert app.bench_history[0]["game"] == "jogo"
    application._save_last_bench.assert_called_once()
