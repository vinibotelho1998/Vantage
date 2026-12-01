from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from vantage import app as appmod
from vantage.config import Settings

pytestmark = pytest.mark.skipif(appmod.os.name == "nt", reason="KScreen only")


@pytest.fixture
def game_display(monkeypatch, tmp_path):
    before = [
        {"monitor_id": "desk", "device": "DP-3", "name": "Monitor", "active": True, "primary": True},
        {"monitor_id": "tv", "device": "HDMI-A-1", "name": "Beyond TV", "active": False, "primary": False},
    ]
    commands = Mock(return_value=(True, ""))
    monkeypatch.setattr(appmod.kscreen, "available", lambda: True)
    monkeypatch.setattr(appmod.kscreen, "snapshot", lambda: deepcopy(before))
    monkeypatch.setattr(appmod.kscreen, "apply_profile", commands)

    session = Mock()
    session.start.return_value = True, ""
    session.running.return_value = False
    monkeypatch.setattr(appmod, "GameSession", Mock(return_value=session))

    app = appmod.App.__new__(appmod.App)
    app.settings = Settings(linux_game_display="tv")
    app.window = SimpleNamespace(reload_displays=Mock())
    app._session = app._session_restore = app._overlay_vigia = None
    app._linux_game_target = app._linux_game_audio = None
    app._linux_display_recovery = appmod.DisplayRecovery(tmp_path / "restore.json")
    app._session_primary = app._session_off = ""
    app._follow_game_server = app._adopt_game_process = app._close_session_bench = Mock()
    app._start_linux_session_recording = app.notify = Mock()
    return app, before, commands, session


def test_ativar_tv_de_jogo_e_restaurar_quando_sessao_termina(game_display):
    app, before, commands, _ = game_display

    ok, _ = app.play_item({"path": "steam://rungameid/1"})
    assert ok
    commands.assert_called_once_with([{"monitor_id": "tv", "active": True, "primary": True}])

    app._tick_session()
    assert commands.call_args.args == (before,)
    assert not app.linux_display_restore_pending()


def test_falha_no_lancamento_restabelece_os_monitores_da_mesa(game_display):
    app, before, commands, session = game_display
    app.settings.linux_game_display_only = True
    session.start.return_value = False, "falha de teste"

    ok, _ = app.play_item({"path": "/jogo"})

    assert not ok
    requested = commands.call_args_list[0].args[0]
    assert not requested[0]["active"]
    assert requested[1]["primary"] and requested[1]["position"] == [0, 0]
    assert commands.call_args.args == (before,)


def test_jogo_pode_manter_as_telas_mesmo_com_tv_padrao(game_display):
    app, _, commands, _ = game_display

    ok, _ = app.play_item({"path": "/jogo", "target": "unchanged"})

    assert ok
    commands.assert_not_called()


def test_persiste_arranjo_antes_de_mudar_e_recupera_depois_de_reabrir(game_display, tmp_path):
    app, before, commands, _ = game_display

    def apply(entries):
        assert app.linux_display_restore_pending()
        assert app._linux_display_recovery.load() == before
        return True, ""

    commands.side_effect = apply
    assert app.play_item({"path": "/jogo"})[0]

    reopened = appmod.App.__new__(appmod.App)
    reopened._linux_display_recovery = appmod.DisplayRecovery(tmp_path / "restore.json")
    reopened.window = app.window
    assert reopened._restore_linux_game_display()
    assert commands.call_args.args == (before,)
    assert not reopened.linux_display_restore_pending()


def test_sem_salvar_recuperacao_abre_jogo_sem_mudar_telas(game_display, monkeypatch):
    app, _, commands, _ = game_display
    failure = Mock(side_effect=OSError("disco cheio"))
    monkeypatch.setattr(app._linux_display_recovery, "save", failure)

    ok, message = app.play_item({"path": "/jogo"})

    assert ok and "não consegui salvar" in message
    commands.assert_not_called()


def test_voltar_para_mesa_restaura_sem_encerrar_jogo(game_display):
    app, before, commands, session = game_display
    assert app.play_item({"path": "/jogo"})[0]
    audio = Mock()
    app._linux_game_audio = audio

    app.return_to_linux_desktop()

    assert app._session is session
    assert app._linux_game_target is None
    audio.stop.assert_called_once()
    assert commands.call_args.args == (before,)
    assert not app.linux_display_restore_pending()


def test_so_move_janela_que_pertence_a_sessao(game_display, monkeypatch):
    app, _, _, session = game_display
    assert app.play_item({"path": "/jogo"})[0]
    monkeypatch.setattr(appmod, "_process_name", lambda pid: "jogo.exe")
    app._overlay_vigia = SimpleNamespace(pid=23, tela="DP-3", move_game_window=Mock())
    session.confirm_linux_game.return_value = False
    app._place_linux_game_window()
    app._overlay_vigia.move_game_window.assert_not_called()

    session.confirm_linux_game.return_value = True
    app._place_linux_game_window()
    app._overlay_vigia.move_game_window.assert_called_once_with("HDMI-A-1", 23)


def test_seleciona_modo_temporario_da_tv_sem_desligar_monitor(game_display, monkeypatch):
    app, before, commands, session = game_display
    session.ever_started = False
    mode = appmod.kscreen.Mode(3840, 2160, 120, "42")
    app.settings.linux_game_display_mode = list(mode.as_key())
    monkeypatch.setattr(appmod.kscreen, "list_displays",
                        lambda: [SimpleNamespace(monitor_id="tv", modes=(mode,))])

    assert app.play_item({"name": "Jogo", "path": "/jogo"})[0]
    commands.assert_called_once_with([{"monitor_id": "tv", "active": True, "primary": True, "mode": mode}])
    assert app.linux_game_status()[0] == "Jogo · Aguardando o jogo abrir"
    session.ever_started = True
    assert app.linux_game_status()[0] == "Jogo · Em jogo"
    app._tick_session()
    assert commands.call_args.args == (before,)


def test_monitor_ainda_abre_quando_modo_salvo_nao_existe(game_display, monkeypatch):
    app, _, commands, _ = game_display
    app.settings.linux_game_display_mode = [3840, 2160, 144]
    monkeypatch.setattr(appmod.kscreen, "list_displays",
                        lambda: [SimpleNamespace(monitor_id="tv", modes=())])
    ok, message = app.play_item({"path": "/jogo"})

    assert ok and "modo de jogo salvo indisponível" in message
    assert "modo de jogo salvo indisponível" in app.linux_game_status()[1]
    commands.assert_called_once_with([{"monitor_id": "tv", "active": True, "primary": True}])
