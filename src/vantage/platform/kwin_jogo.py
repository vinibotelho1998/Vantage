"""Acompanha o processo e a tela da janela ativa do Plasma.

Um script do KWin avisa o Vantage por D-Bus quando a janela ativa muda.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from string import Template
from tempfile import NamedTemporaryFile
from uuid import uuid4

from PySide6.QtCore import QObject, QTimer, Signal, Slot
from PySide6.QtDBus import QDBusConnection

from .. import log, paths
from . import kwin

_log = log.get("kwin.jogo")

SERVICO = "org.vantage.Overlay"
OBJETO = "/Overlay"
INTERFACE = "org.vantage.Overlay"
NOME_DO_SCRIPT = "vantage-jogo"

_MAX_TENTATIVAS = 5
_TEMPO_CONFIRMACAO_S = 1.0
_TEMPO_ACOMODACAO_S = 2.0
_PULSO_MS = 1200
_TEMPO_SEM_PULSO_S = 4.5
_RECARREGAR_MIN_S = 2.0
_RECARREGAR_MAX_S = 24.0


@dataclass(frozen=True)
class _Pedido:
    janela: str
    destino: str
    token: str
    prazo: float

    @property
    def chave(self) -> tuple[str, str]:
        return self.janela, self.destino

_MODELO = """\
var vigiaVantage = (function () {
    var alvo = @TITULO@;
    var ignorar = @PIDS@;
    var ultimoPid = null;
    var ultimaTela = null;
    var ultimaJanela = null;
    var ultimoFullscreen = null;
    var ultimaPrincipal = null;
@JOGO@
    // A principal do KDE (a de prioridade 1), que nao e' a "primaria" que o Qt enxerga.
    function principal() {
        var ordem = workspace.screenOrder;
        return ordem && ordem.length ? ordem[0].name : "";
    }
    function publicar(pulso) {
        var p = principal();
        var j = jogo();
        var pid = j ? j.pid : 0;
        var tela = j ? j.output.name : "";
        var janela = j ? String(j.internalId) : "";
        var fullscreen = j ? !!j.fullScreen : false;
        if (!pulso && pid === ultimoPid && tela === ultimaTela && janela === ultimaJanela &&
            fullscreen === ultimoFullscreen && p === ultimaPrincipal) return;
        ultimoPid = pid;
        ultimaTela = tela;
        ultimaJanela = janela;
        ultimoFullscreen = fullscreen;
        ultimaPrincipal = p;
        callDBus(@SERVICO@, @OBJETO@, @INTERFACE@, "estadoAtivo",
                 @GERACAO@, String(pid), tela, janela, fullscreen, p);
    }
    function avisar() { publicar(false); }
    function acompanhar(w) {
        if (!w) return;
        if (w.minimizedChanged) w.minimizedChanged.connect(avisar);
        if (w.outputChanged) w.outputChanged.connect(avisar);
        if (w.fullScreenChanged) w.fullScreenChanged.connect(avisar);
    }
    workspace.windowList().forEach(acompanhar);
    workspace.windowAdded.connect(function (w) { acompanhar(w); avisar(); });
    workspace.windowActivated.connect(avisar);
    workspace.windowRemoved.connect(avisar);
    if (workspace.screensChanged) workspace.screensChanged.connect(avisar);
    publicar(true);
    var pulso = new QTimer();
    pulso.timeout.connect(function () { publicar(true); });
    pulso.start(@PULSO@);
    return pulso;
})();
"""

_MOVER = Template("""\
(function () {
    var w = workspace.activeWindow;
    var destino = $destino;
    function resultado(estado, tela) {
        callDBus($servico, $objeto, $interface, "resultadoMover", $token, estado, tela || "");
    }
    // O foco pode ter mudado enquanto o script era carregado pelo compositor.
    if (!w || w.pid !== $pid || String(w.internalId) !== $janela ||
        !w.normalWindow || w.minimized || w.deleted || !w.output) {
        resultado("janela indisponível", "");
        return;
    }
    if (w.output.name === destino) {
        resultado("na tela de jogo", destino);
        return;
    }
    if (w.move || w.resize || !w.moveableAcrossScreens) {
        resultado("janela temporariamente indisponível para mudança de tela", w.output.name);
        return;
    }
    var telas = workspace.screens || [];
    for (var i = 0; i < telas.length; ++i) {
        if (telas[i].name === destino) {
            try {
                workspace.sendClientToScreen(w, telas[i]);
                resultado("enviado", w.output ? w.output.name : "");
            } catch (erro) {
                resultado(String(erro), "");
            }
            return;
        }
    }
    resultado("saída de vídeo indisponível", w.output.name);
})();
""")


def gerar_script(titulo: str, ignorar_pids: list[int], geracao: str = "") -> str:
    return (_MODELO
            .replace("@JOGO@", kwin.JS_JOGO)
            .replace("@TITULO@", json.dumps(titulo))
            .replace("@PIDS@", json.dumps([int(p) for p in ignorar_pids]))
            .replace("@GERACAO@", json.dumps(geracao))
            .replace("@PULSO@", str(_PULSO_MS))
            .replace("@SERVICO@", json.dumps(SERVICO))
            .replace("@OBJETO@", json.dumps(OBJETO))
            .replace("@INTERFACE@", json.dumps(INTERFACE)))


class Vigia(QObject):
    """Recebe a janela ativa e pede ao KWin para posicionar jogos identificados."""

    janela_mudou = Signal()

    def __init__(self, chamar=kwin._chamar_dbus, pasta: Path | None = None) -> None:
        super().__init__()
        self._chamar = chamar
        self._pasta = pasta
        self.pid = 0
        self.tela = ""
        self.janela_id = ""
        self.fullscreen = False
        self.principal = ""
        self._registrado = False
        self._ignorar_pids: list[int] = []
        self._geracao = ""
        self._ultimo_pulso: float | None = None
        self._proxima_carga = 0.0
        self._intervalo_retentativa = _RECARREGAR_MIN_S
        self._supervisor = QTimer(self)
        self._supervisor.setInterval(1000)
        # Um callable separado mantém o supervisor fora da interface D-Bus.
        self._supervisor.timeout.connect(lambda: self._supervisionar())
        self._tentativa: _Pedido | None = None
        self._tentativas: dict[tuple[str, str], int] = {}
        self._acomodar_ate: dict[tuple[str, str], float] = {}
        self._serial = 0

    @Slot(str, str, str, str, bool, str)
    def estadoAtivo(self, geracao: str, processo: str, tela: str, janela: str,
                    fullscreen: bool, principal: str) -> None:
        if not self._registrado or geracao != self._geracao:
            return
        self._ultimo_pulso = time.monotonic()
        self._intervalo_retentativa = _RECARREGAR_MIN_S
        self.principal = principal
        self.janelaAtiva(processo, tela, janela, fullscreen)

    def janelaAtiva(self, processo: str, tela: str, janela: str, fullscreen: bool) -> None:
        pid = int(processo) if processo.isdecimal() else 0
        estado = pid, tela, janela, fullscreen
        if estado == (self.pid, self.tela, self.janela_id, self.fullscreen):
            return
        self.pid, self.tela, self.janela_id, self.fullscreen = estado
        pedido = self._tentativa
        if pedido is not None:
            if janela != pedido.janela:
                self._tentativa = None
            elif tela == pedido.destino:
                self._confirmar(pedido.chave)
        self.janela_mudou.emit()

    @Slot(str, str, str)
    def resultadoMover(self, token: str, estado: str, tela: str) -> None:
        pedido = self._tentativa
        if pedido is None or pedido.token != token:
            return
        if tela == pedido.destino:
            self._confirmar(pedido.chave)
        elif estado != "enviado":
            self._falhou(pedido, estado)

    def _confirmar(self, chave: tuple[str, str]) -> None:
        self._tentativa = None
        if chave not in self._acomodar_ate:
            self._acomodar_ate[chave] = time.monotonic() + _TEMPO_ACOMODACAO_S
            _log.info("janela do jogo posicionada na saída %s", chave[1])

    def _falhou(self, pedido: _Pedido, motivo: str) -> None:
        self._tentativa = None
        escrever = (_log.warning if self._tentativas[pedido.chave] >= _MAX_TENTATIVAS
                    else _log.debug)
        escrever("não consegui mover a janela do jogo para %s: %s", pedido.destino, motivo)

    def move_game_window(self, target_connector: str, verified_pid: int) -> bool:
        """Pede a mudança de saída só para a janela atual do processo confirmado pelo app."""
        janela = self.janela_id
        if (not self._registrado or not target_connector or not janela or not self.pid
                or self.pid != verified_pid):
            return False
        chave = janela, target_connector
        agora = time.monotonic()
        if limite := self._acomodar_ate.get(chave):
            if agora >= limite:
                return False
        if self.tela == target_connector:
            self._confirmar(chave)
            return True

        pendente = self._tentativa
        if pendente is not None:
            if agora < pendente.prazo:
                return False
            self._falhou(pendente, "o compositor não confirmou a mudança de tela")
        if self._tentativas.get(chave, 0) >= _MAX_TENTATIVAS:
            return False

        self._serial += 1
        pedido = _Pedido(janela, target_connector, str(self._serial), agora + _TEMPO_CONFIRMACAO_S)
        self._tentativa = pedido
        self._tentativas[chave] = self._tentativas.get(chave, 0) + 1
        codigo = _MOVER.substitute(destino=json.dumps(target_connector), pid=int(verified_pid),
                                   janela=json.dumps(janela), servico=json.dumps(SERVICO),
                                   objeto=json.dumps(OBJETO), interface=json.dumps(INTERFACE),
                                   token=json.dumps(pedido.token))
        try:
            with NamedTemporaryFile(mode="w", encoding="utf-8", prefix="vantage-mover-", suffix=".js",
                                    dir=self._pasta or paths.data_dir()) as arquivo:
                arquivo.write(codigo)
                arquivo.flush()
                nome = Path(arquivo.name).stem
                ident = self._chamar("/Scripting", "org.kde.kwin.Scripting", "loadScript", arquivo.name, nome)
                if type(ident) is int and ident >= 0:
                    try:
                        if self._chamar(f"/Scripting/Script{ident}", "org.kde.kwin.Script", "run") is not None:
                            return True
                    finally:
                        self._descarregar(nome)
        except OSError as erro:
            _log.warning("não consegui preparar o script para mover a janela: %s", erro)
        if self._tentativa == pedido:
            self._falhou(pedido, "o KWin não executou o script de posicionamento")
        return False

    def reset_placement(self) -> None:
        self._tentativa = None
        self._tentativas.clear()
        self._acomodar_ate.clear()

    def iniciar(self, ignorar_pids: list[int]) -> bool:
        """Registra o serviço D-Bus e começa a acompanhar o compositor."""
        bus = QDBusConnection.sessionBus()
        if not self._registrado:
            if not bus.registerService(SERVICO):
                _log.warning("nome D-Bus %s ja' em uso; sem acompanhar a tela do jogo", SERVICO)
                return False
            if not bus.registerObject(OBJETO, INTERFACE, self, QDBusConnection.RegisterOption.ExportAllSlots):
                bus.unregisterService(SERVICO)
                return False
            self._registrado = True
        self._ignorar_pids = list(ignorar_pids)
        self._supervisionar()
        self._supervisor.start()
        return True

    def _carregar(self) -> bool:
        self._geracao = uuid4().hex
        arquivo = (self._pasta or paths.data_dir()) / "kwin-jogo.js"
        try:
            arquivo.write_text(gerar_script(kwin.TITULO, self._ignorar_pids, self._geracao), encoding="utf-8")
        except OSError as erro:
            _log.warning("nao consegui gravar o script do KWin: %s", erro)
            return False
        self._descarregar()
        identificador = self._chamar("/Scripting", "org.kde.kwin.Scripting", "loadScript",
                                     str(arquivo), NOME_DO_SCRIPT)
        if type(identificador) is not int or identificador < 0:
            return False
        return self._chamar(f"/Scripting/Script{identificador}", "org.kde.kwin.Script", "run") is not None

    def _supervisionar(self) -> None:
        agora = time.monotonic()
        if self._ultimo_pulso is not None:
            if agora - self._ultimo_pulso < _TEMPO_SEM_PULSO_S:
                return
            _log.debug("sem atualização da janela ativa pelo KWin")
            self._ultimo_pulso = None
            self._geracao = ""
            self.principal = ""
            self.janelaAtiva("0", "", "", False)
        if agora < self._proxima_carga:
            return
        espera = self._intervalo_retentativa
        self._intervalo_retentativa = min(espera * 2, _RECARREGAR_MAX_S)
        if self._carregar():
            espera = max(espera, _TEMPO_SEM_PULSO_S)
        self._proxima_carga = time.monotonic() + espera

    def _descarregar(self, nome: str | None = None) -> None:
        try:
            self._chamar("/Scripting", "org.kde.kwin.Scripting", "unloadScript", nome or NOME_DO_SCRIPT)
        except Exception:  # noqa: BLE001 - encerrando; nada daqui pode quebrar o fechamento
            _log.debug("unloadScript falhou", exc_info=True)

    def parar(self) -> None:
        self._supervisor.stop()
        if self._registrado:
            self._descarregar()
            bus = QDBusConnection.sessionBus()
            bus.unregisterObject(OBJETO)
            bus.unregisterService(SERVICO)
            self._registrado = False
        self.pid = 0
        self.tela = self.principal = self.janela_id = ""
        self.fullscreen = False
        self._ultimo_pulso = None
        self._geracao = ""
        self._proxima_carga = 0.0
        self._intervalo_retentativa = _RECARREGAR_MIN_S
        self.reset_placement()
