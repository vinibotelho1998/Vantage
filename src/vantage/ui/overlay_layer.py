"""Processo que mostra o overlay por cima do jogo (layer-shell, camada de overlay).

Roda como `python -m vantage.ui.overlay_layer`, lancado pelo app com
QT_WAYLAND_SHELL_INTEGRATION=layer-shell. Nao decide nada: recebe a imagem pronta e a
posicao pela entrada padrao (ver overlay_protocolo) e as exibe. Janela alguma deste
processo aceita clique ou teclado.
"""
from __future__ import annotations

import os
import sys
import threading

from PySide6.QtCore import QMargins, QObject, Qt, Signal
from PySide6.QtGui import QGuiApplication, QImage, QPainter
from PySide6.QtWidgets import QApplication, QWidget

from ..platform import layershell
from . import overlay_protocolo as proto


class _Entrada(QObject):
    """Le a entrada padrao numa thread e entrega os bytes ao laco do Qt."""

    dados = Signal(bytes)
    fim = Signal()

    def iniciar(self) -> None:
        threading.Thread(target=self._ler, name="overlay-stdin", daemon=True).start()

    def _ler(self) -> None:
        try:
            while True:
                bloco = os.read(0, 1 << 20)
                if not bloco:
                    break
                self.dados.emit(bloco)
        except OSError:
            pass
        self.fim.emit()


class Painel(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Vantage Overlay")
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowTransparentForInput)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self._imagem: QImage | None = None
        self._pixels = None
        self._tela = None
        self._ls = None
        self._pos: dict | None = None
        app = QGuiApplication.instance()
        app.screenAdded.connect(self._aplicar_posicao)
        app.screenRemoved.connect(self._aplicar_posicao)

    def mostrar_quadro(self, largura: int, altura: int, escala: float, pixels) -> None:
        self._pixels = bytes(pixels)
        imagem = QImage(self._pixels, largura, altura, largura * 4,
                        QImage.Format.Format_ARGB32_Premultiplied)
        imagem.setDevicePixelRatio(escala)
        self._imagem = imagem
        self.update()

    def posicionar(self, pos: dict) -> None:
        if pos == self._pos:
            return
        self._pos = pos
        self._aplicar_posicao()

    def esconder(self) -> None:
        self._pos = None
        self.hide()

    def _aplicar_posicao(self) -> None:
        pos = self._pos
        if pos is None:
            return
        tela = next((s for s in QGuiApplication.screens() if s.name() == pos["tela"]), None)
        if tela is None:
            self.hide()
            self._tela = None
            return
        if tela is not self._tela and self.isVisible():
            self.hide()                      # a saida de uma superficie de layer nao muda: recria
        self.setFixedSize(pos["largura"], pos["altura"])
        self.winId()
        qwindow = self.windowHandle()
        qwindow.setScreen(tela)
        self._tela = tela
        if self._ls is None:
            self._ls = layershell.janela(qwindow)
        ls = self._ls
        if ls is not None:
            m = pos["margem"]
            ls.setProperty("layer", layershell.CAMADA_OVERLAY)
            ls.setProperty("keyboardInteractivity", layershell.SEM_TECLADO)
            ls.setProperty("exclusionZone", -1)       # ignora painel e docas: o canto e' o da tela
            ls.setProperty("scope", "vantage-overlay")
            ls.setProperty("anchors", proto.ancoras(pos["canto"]))
            ls.setProperty("margins", QMargins(m, m, m, m))
        if not self.isVisible():
            self.show()

    def paintEvent(self, _evento) -> None:
        if self._imagem is None:
            return
        p = QPainter(self)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        p.drawImage(0, 0, self._imagem)


class Aplicacao:
    def __init__(self, app: QApplication) -> None:
        self.app = app
        self.painel = Painel()
        self.leitor = proto.Leitor()
        self.entrada = _Entrada()
        self.entrada.dados.connect(self._receber)
        self.entrada.fim.connect(app.quit)

    def _receber(self, bloco: bytes) -> None:
        try:
            mensagens = self.leitor.alimentar(bloco)
        except ValueError as erro:
            print(f"overlay: {erro}", file=sys.stderr, flush=True)
            self.app.quit()
            return
        for tipo, conteudo in mensagens:
            try:
                if tipo == proto.POSICAO:
                    self.painel.posicionar(proto.ler_posicao(conteudo))
                elif tipo == proto.QUADRO:
                    self.painel.mostrar_quadro(*proto.ler_quadro(conteudo))
                elif tipo == proto.ESCONDER:
                    self.painel.esconder()
            except Exception as erro:  # noqa: BLE001 - uma mensagem ruim nao derruba o overlay
                print(f"overlay: mensagem {tipo} recusada: {erro}", file=sys.stderr, flush=True)

    def rodar(self) -> int:
        self.entrada.iniciar()
        print("pronto", flush=True)
        return self.app.exec()


def main() -> int:
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    return Aplicacao(app).rodar()


if __name__ == "__main__":
    sys.exit(main())
