"""Posiciona e prende no topo o painel flutuante quando a sessao e' KDE Plasma (Wayland).

No Wayland uma janela comum nao escolhe onde aparece nem fica por cima de um jogo em
tela cheia: o compositor decide, e o Qt ignora `move()` e `WindowStaysOnTopHint`. O
KWin, porem, aceita scripts pelo D-Bus da sessao, e um script de janela pode marcar
"manter acima", tirar do alternador de tarefas e mudar a geometria. E' o mesmo caminho
de ferramentas como o kdotool, sem pedir privilegio nenhum.

O script casa a janela pelo titulo e vale so' enquanto o painel esta' aberto: ao
esconder o painel (ou fechar o app) ele e' descarregado, e o KWin devolve as janelas
ao normal. Fora do KWin nada daqui faz efeito.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from .. import log, paths

_log = log.get("kwin")

TITULO = "Vantage Overlay"
NOME_DO_SCRIPT = "vantage-overlay"
_SERVICO = "org.kde.KWin"


JS_JOGO = """\
    // O app confirma se a janela ativa pertence a um jogo.
    function jogo() {
        var j = workspace.activeWindow;
        if (!j || !j.normalWindow || j.minimized || j.deleted || j.caption === alvo || !j.output) return null;
        return ignorar.indexOf(j.pid) < 0 ? j : null;
    }
"""

_MODELO = """\
(function () {
    var alvo = @TITULO@;
    var ignorar = [];
    var canto = @CANTO@;
    var fator = @FATOR@;
    var padrao = { x: @X@, y: @Y@, width: @L@, height: @A@ };

@JOGO@
    function posicao() {
        var j = jogo();
        if (!j) return padrao;
        var t = j.output.geometry;
        var m = Math.max(8, Math.floor(t.height * fator));
        var partes = canto.split("-");
        var x = partes[1] === "right" ? t.x + t.width - padrao.width - m : t.x + m;
        var y = partes[0] === "bottom" ? t.y + t.height - padrao.height - m : t.y + m;
        return { x: x, y: y, width: padrao.width, height: padrao.height };
    }
    function ajustar(w) {
        if (!w || w.caption !== alvo) return;
        w.keepAbove = true;
        w.skipTaskbar = true;
        w.skipPager = true;
        w.skipSwitcher = true;
        w.noBorder = true;
        w.frameGeometry = posicao();
    }
    function reposicionar() {
        workspace.windowList().forEach(ajustar);
    }
    function acompanhar(w) {
        if (!w || w.caption === alvo) return;
        w.outputChanged.connect(reposicionar);
    }
    workspace.windowList().forEach(acompanhar);
    reposicionar();
    workspace.windowAdded.connect(function (w) { acompanhar(w); ajustar(w); });
    workspace.windowActivated.connect(reposicionar);
    workspace.windowRemoved.connect(reposicionar);
})();
"""


def gerar_script(titulo: str, x: int, y: int, largura: int, altura: int,
                 canto: str = "top-left", fator: float = 0.012) -> str:
    """O JavaScript que o KWin roda: acha a janela pelo titulo e a fixa na posicao.

    O script recalcula o canto na tela da janela ativa. `x` e `y` são o
    posicionamento inicial recebido do aplicativo.
    """
    return (_MODELO
            .replace("@JOGO@", JS_JOGO)
            .replace("@TITULO@", json.dumps(titulo))
            .replace("@CANTO@", json.dumps(canto))
            .replace("@FATOR@", repr(float(fator)))
            .replace("@X@", str(int(x))).replace("@Y@", str(int(y)))
            .replace("@L@", str(int(largura))).replace("@A@", str(int(altura))))


def _chamar_dbus(caminho: str, interface: str, metodo: str, *args):
    """Chamada com prazo curto ao KWin, sem introspecção síncrona."""
    from PySide6.QtDBus import QDBus, QDBusConnection, QDBusMessage

    bus = QDBusConnection.sessionBus()
    if not bus.isConnected():
        return None
    mensagem = QDBusMessage.createMethodCall(_SERVICO, caminho, interface, metodo)
    mensagem.setArguments(list(args))
    resposta = bus.call(mensagem, QDBus.CallMode.Block, 1000)
    if resposta.type() == QDBusMessage.MessageType.ErrorMessage:
        return None
    valores = resposta.arguments()
    # Dependendo da versão do QtDBus, uma resposta void vem como [None].
    return valores[0] if valores and valores[0] is not None else True


def _kwin_no_barramento() -> bool:
    try:
        from PySide6.QtDBus import QDBusConnection

        bus = QDBusConnection.sessionBus()
        return bus.isConnected() and bus.interface().isServiceRegistered(_SERVICO).value()
    except Exception:  # noqa: BLE001 - sem QtDBus ou sem barramento: simplesmente nao ha' KWin
        return False


def disponivel() -> bool:
    """True numa sessao Wayland do Plasma, onde o KWin responde a scripts."""
    if not sys.platform.startswith("linux"):
        return False
    if (os.environ.get("XDG_SESSION_TYPE") or "").lower() != "wayland":
        return False
    return _kwin_no_barramento()


class Fixador:
    """Mantem o script do painel carregado e so' o recarrega quando a geometria muda."""

    def __init__(self, chamar=_chamar_dbus, pasta: Path | None = None) -> None:
        self._chamar = chamar
        self._pasta = pasta
        self._ultima: tuple | None = None
        self._carregado = False

    def _arquivo(self) -> Path:
        pasta = self._pasta or paths.data_dir()
        return pasta / "kwin-overlay.js"

    def aplicar(self, x: int, y: int, largura: int, altura: int,
                canto: str = "top-left", fator: float = 0.012) -> bool:
        """Devolve True se o KWin aceitou o script (ou se ele ja' estava assim)."""
        geometria = (int(x), int(y), int(largura), int(altura), canto, float(fator))
        if self._carregado and geometria == self._ultima:
            return True
        arquivo = self._arquivo()
        try:
            arquivo.parent.mkdir(parents=True, exist_ok=True)
            arquivo.write_text(gerar_script(TITULO, *geometria), encoding="utf-8")
        except OSError as erro:
            _log.warning("nao consegui gravar o script do KWin: %s", erro)
            return False
        self.remover()
        identificador = self._chamar("/Scripting", "org.kde.kwin.Scripting", "loadScript",
                                     str(arquivo), NOME_DO_SCRIPT)
        if identificador is None or (isinstance(identificador, int) and identificador < 0):
            _log.warning("o KWin recusou o script do painel (retorno %r)", identificador)
            return False
        self._chamar(f"/Scripting/Script{identificador}", "org.kde.kwin.Script", "run")
        self._ultima, self._carregado = geometria, True
        return True

    def remover(self) -> None:
        """Descarrega o script; a janela volta ao comportamento normal do KWin."""
        try:
            self._chamar("/Scripting", "org.kde.kwin.Scripting", "unloadScript", NOME_DO_SCRIPT)
        except Exception:  # noqa: BLE001 - encerrando; nada daqui pode quebrar o fechamento
            _log.debug("unloadScript falhou", exc_info=True)
        self._carregado = False
        self._ultima = None
