"""Regressões na adaptação das APIs do Windows para Linux."""
import os
import sys
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="integrações Linux")


def test_executavel_com_argumentos_roda_sem_shell(tmp_path):
    from vantage.core.session import GameSession

    result = tmp_path / "argumentos.txt"
    script = tmp_path / "jogo com espaços"
    script.write_text("#!/bin/sh\nprintf '%s\\n' \"$@\" > argumentos.txt\n")
    script.chmod(0o700)
    session = GameSession(str(script), '"uma fase" "$(echo injetado)"', start_grace=0, exit_grace=0)
    assert session.start() == (True, "ok")
    assert session._proc.wait(timeout=5) == 0
    assert not session.running()
    assert result.read_text().splitlines() == ["uma fase", "$(echo injetado)"]


def test_arquivo_comum_nao_inicia(tmp_path):
    from vantage.core.session import GameSession

    doc = tmp_path / "texto"
    doc.write_text("conteúdo")
    assert not GameSession(str(doc)).start()[0]


def test_varredura_e_sessao_do_steam_seguem_mesmo_appid(tmp_path, monkeypatch):
    from PySide6.QtGui import QDesktopServices
    from vantage.core.session import GameSession
    from vantage.platform import art, gamescan
    import psutil

    steamapps = tmp_path / "steamapps"
    (steamapps / "common" / "Um Jogo").mkdir(parents=True)
    (steamapps / "appmanifest_42.acf").write_text('"name" "Um Jogo"\n"installdir" "Um Jogo"')
    monkeypatch.setattr(art, "_steam_roots", lambda: [tmp_path])
    [game] = gamescan.scan()
    requests = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: requests.append(url.toString()) or True)
    app = GameSession(game.path)
    assert app.start() == (True, "ok")
    assert requests == ["steam://rungameid/42"]
    reaper = SimpleNamespace(info={"name": "reaper", "uids": SimpleNamespace(real=os.getuid())},
                             cmdline=lambda: ["reaper", "SteamLaunch", "AppId=420"], is_running=lambda: True)
    monkeypatch.setattr(psutil, "process_iter", lambda attrs: [reaper])
    assert not app._steam_running()
    reaper.cmdline = lambda: ["reaper", "SteamLaunch", "AppId=42"]
    assert app._steam_running()


def test_steam_espera_a_janela_mesmo_que_o_processo_de_preparacao_saia(monkeypatch):
    from vantage.core import session

    game = session.GameSession("steam://rungameid/42", start_grace=180, exit_grace=6)
    game._steam_id = "42"
    game.started_at = 10.0
    now = 11.0
    launcher_alive = True
    monkeypatch.setattr(session.time, "monotonic", lambda: now)
    monkeypatch.setattr(game, "_alive", lambda: launcher_alive)
    monkeypatch.setattr(game, "owns_linux_window", lambda pid: pid == 123)
    monkeypatch.setattr(session.psutil, "Process", lambda pid: SimpleNamespace(pid=pid))

    assert game.running()
    assert not game.ever_started
    launcher_alive = False
    now = 21.0
    assert game.running()
    assert not game.confirm_linux_game(456)
    assert game.confirm_linux_game(123)
    assert game.ever_started
    now = 28.0
    assert not game.running()


def test_autostart_xdg_sem_dependencia_do_diretorio_atual(tmp_path, monkeypatch):
    from vantage.platform import linux_desktop
    from vantage import paths

    project = tmp_path / 'Apps com espaço e 100%'
    project.mkdir()
    (project / 'Vantage.sh').touch()
    monkeypatch.setattr(paths, "base_dir", lambda: project)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    linux_desktop.set_autostart(True)
    entry = tmp_path / "config/autostart/vantage.desktop"
    assert f'Exec="{str(project).replace("%", "%%")}/Vantage.sh"' in entry.read_text().splitlines()
    linux_desktop.set_autostart(False)
    assert not entry.exists()


def test_acao_de_processo_preserva_pid_uno():
    from vantage.sensors.procs import bloqueio_encerrar

    assert bloqueio_encerrar("systemd", 1)
    assert bloqueio_encerrar("vantage", os.getpid())
    assert not bloqueio_encerrar("jogo", 424242)


def test_varredura_multiplas_instalacoes_exclui_componentes_steam(tmp_path, monkeypatch):
    from vantage.platform import art, gamescan

    native, flatpak = tmp_path / "native", tmp_path / "flatpak"
    monkeypatch.setattr(art, "_linux_steam_candidates", lambda: (native, flatpak, native))
    for root, appid, title in ((native, 42, "Operation Update"),
                               (native, 1493710, "Proton Experimental"),
                               (native, 4183110, "Steam Linux Runtime 4.0"),
                               (flatpak, 43, "Segundo jogo")):
        steamapps = root / "steamapps"
        (steamapps / "common" / title).mkdir(parents=True)
        (steamapps / f"appmanifest_{appid}.acf").write_text(f'"name" "{title}"\n"installdir" "{title}"')

    assert art._steam_roots() == [native, flatpak]
    assert [game.name for game in gamescan.scan()] == ["Operation Update", "Segundo jogo"]
