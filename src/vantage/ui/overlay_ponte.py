"""Lado do app na conversa com o processo que mostra o overlay (ver overlay_protocolo)."""
from __future__ import annotations

import os
import sys
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, Signal
from PySide6.QtGui import QImage

from .. import log, paths
from ..platform import layershell
from . import overlay_protocolo as proto

_log = log.get("overlay.ponte")

TETO_PENDENTE = 8 * 1024 * 1024
"""Se o auxiliar atrasar a ponto de acumular isto, os quadros novos sao descartados."""


class PonteLayer(QObject):
    caiu = Signal()
    """O auxiliar morreu sem ter sido mandado parar."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._proc: QProcess | None = None
        self._parando = False
        self._ultima_posicao = b""
        self._ultimo_quadro: tuple[int, int, float, bytes] | None = None

    @property
    def pid(self) -> int:
        return int(self._proc.processId()) if self._proc is not None else 0

    @property
    def viva(self) -> bool:
        return self._proc is not None and self._proc.state() == QProcess.ProcessState.Running

    def iniciar(self) -> bool:
        if self.viva:
            return True
        proc = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        env.insert("QT_WAYLAND_SHELL_INTEGRATION", layershell.INTEGRACAO)
        env.insert("QT_QPA_PLATFORM", "wayland")
        src = str(Path(__file__).resolve().parents[2])
        antigo = env.value("PYTHONPATH", "")
        env.insert("PYTHONPATH", src + (os.pathsep + antigo if antigo else ""))
        proc.setProcessEnvironment(env)
        proc.setProgram(sys.executable)
        proc.setArguments(["-m", "vantage.ui.overlay_layer"])
        proc.setStandardOutputFile(QProcess.nullDevice())
        proc.setStandardErrorFile(str(paths.logs_dir() / "overlay-layer.log"))
        proc.finished.connect(self._terminou)
        self._parando = False
        self._proc = proc
        self._ultima_posicao = b""
        self._ultimo_quadro = None
        proc.start()
        if not proc.waitForStarted(3000):
            _log.warning("nao consegui iniciar o processo do overlay: %s", proc.errorString())
            self._proc = None
            return False
        return True

    def _terminou(self, codigo: int, _estado) -> None:
        if self._parando:
            return
        _log.warning("o processo do overlay terminou sozinho (codigo %s)", codigo)
        self._proc = None
        self.caiu.emit()

    def _enviar(self, mensagem: bytes) -> bool:
        if not self.viva or self._proc.bytesToWrite() > TETO_PENDENTE:
            return False
        self._proc.write(mensagem)
        return True

    def posicionar(self, tela: str, canto: str, margem: int, largura: int, altura: int) -> None:
        mensagem = proto.posicao(tela, canto, margem, largura, altura)
        if mensagem != self._ultima_posicao and self._enviar(mensagem):
            self._ultima_posicao = mensagem

    def quadro(self, imagem: QImage) -> None:
        """Manda a imagem; quadro igual ao anterior nao vai de novo."""
        imagem = imagem.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
        largura, altura = imagem.width(), imagem.height()
        pixels = bytes(imagem.constBits())
        if imagem.bytesPerLine() != largura * 4:
            return
        quadro = (largura, altura, imagem.devicePixelRatio(), pixels)
        if quadro == self._ultimo_quadro:
            return
        if self._enviar(proto.quadro(*quadro)):
            self._ultimo_quadro = quadro

    def esconder(self) -> None:
        if self._ultima_posicao and self._enviar(proto.empacotar(proto.ESCONDER)):
            self._ultima_posicao = b""

    def parar(self) -> None:
        proc, self._proc = self._proc, None
        if proc is None:
            return
        self._parando = True
        proc.closeWriteChannel()
        if not proc.waitForFinished(800):
            proc.kill()
            proc.waitForFinished(500)
