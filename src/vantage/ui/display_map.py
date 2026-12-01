"""Mapa interativo da disposição dos monitores."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QPointF, QRect, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QLinearGradient, QPainter, QPen, QRadialGradient
from PySide6.QtWidgets import QWidget

from .. import theme


_SNAP = 40
"""Distância, em pixels do desktop virtual, para colar uma tela na outra."""


class ArrangeCanvas(QWidget):
    """Mapa das telas conectadas. Telas ligadas se encaixam nas bordas vizinhas."""

    moved = Signal()
    selected = Signal(str)

    def __init__(self, parent: QWidget | None = None, *,
                 normalize_primary: bool = True) -> None:
        super().__init__(parent)
        self.setMinimumHeight(theme.scaled(180))
        self.setMouseTracking(True)
        self.draggable = True
        self.normalize_primary = normalize_primary
        self.selection = ""
        self.game_display = ""
        self.rects: dict[str, QRect] = {}
        self.names: dict[str, str] = {}
        self.resolutions: dict[str, tuple[int, int]] = {}
        self.hz: dict[str, float] = {}
        """Taxa de cada tela. Duas telas de mesma resolucao so' se distinguem por
        ela, e e' o numero que se confere depois de trocar de modo."""
        self.primary: str = ""
        self._drag: str | None = None
        self._drag_origin = QPoint()
        self._grab = QPoint()
        self.apagadas: set[str] = set()
        """Telas conectadas e fora da area de trabalho; ver load."""
        self._proj: tuple[QRect, float, float, float] | None = None
        """Projecao congelada durante o arraste; ver _projection."""

    def load(self, displays: list) -> None:
        """Monta o mapa com TODAS as telas conectadas, ligadas ou nao.

        Antes as apagadas simplesmente sumiam daqui, e sumir e' ambiguo: ninguem
        sabe se a tela esta' desligada, desconectada ou se o app nao a viu. Elas
        aparecem em posicao propria, com contorno tracejado e o rotulo dizendo
        que estao desligadas.
        """
        self.rects.clear()
        self.names.clear()
        self.resolutions.clear()
        self.hz.clear()
        self.apagadas.clear()
        self.primary = ""
        self._drag = None
        self._proj = None
        ligadas = [d for d in displays if d.active and d.mode]
        for disp in ligadas:
            resolution = disp.mode.width, disp.mode.height
            width, height = getattr(disp, "logical_size", None) or resolution
            self.rects[disp.monitor_id] = QRect(*disp.position, width, height)
            self.names[disp.monitor_id] = disp.name
            self.resolutions[disp.monitor_id] = resolution
            self.hz[disp.monitor_id] = disp.mode.refresh
            if disp.primary:
                self.primary = disp.monitor_id

        # A apagada nao tem posicao no desktop: o Windows nao guarda uma para
        # quem esta' fora dele. Entao ela e' encostada a direita do conjunto, so'
        # para existir no mapa; arrastar continua valendo so' para as ligadas.
        borda = max((r.right() for r in self.rects.values()), default=0)
        topo = min((r.top() for r in self.rects.values()), default=0)
        for disp in displays:
            if disp.active or not disp.monitor_id:
                continue
            largura, altura = (disp.native or (1920, 1080))
            borda += int(largura * 0.12)
            self.rects[disp.monitor_id] = QRect(borda, topo, largura, altura)
            self.names[disp.monitor_id] = disp.name
            self.resolutions[disp.monitor_id] = largura, altura
            self.apagadas.add(disp.monitor_id)
            borda += largura
        self.update()

    def _bounds(self) -> QRect:
        if not self.rects:
            return QRect(0, 0, 1, 1)
        todos = list(self.rects.values())
        left = min(r.left() for r in todos)
        top = min(r.top() for r in todos)
        right = max(r.right() for r in todos)
        bottom = max(r.bottom() for r in todos)
        return QRect(left, top, right - left, bottom - top)

    def _scale(self) -> float:
        b = self._bounds()
        margem = theme.scaled(16)
        return min((self.width() - margem * 2) / max(1, b.width()),
                   (self.height() - margem * 2) / max(1, b.height()))

    def _projection(self) -> tuple[QRect, float, float, float]:
        """Limites, escala e deslocamento usados para desenhar.

        Durante o arraste devolve o que foi congelado no clique. Recalcular a
        cada movimento criava um laco: afastar uma tela aumentava os limites, a
        escala encolhia, tudo era redesenhado menor e o retangulo fugia do
        cursor encolhendo, ate' parecer que tinha sumido.
        """
        if self._proj is not None:
            return self._proj
        b, s = self._bounds(), self._scale()
        return b, s, (self.width() - b.width() * s) / 2, (self.height() - b.height() * s) / 2

    def _to_screen(self, r: QRect) -> QRect:
        b, s, ox, oy = self._projection()
        return QRect(int(ox + (r.left() - b.left()) * s), int(oy + (r.top() - b.top()) * s),
                     max(2, int(r.width() * s)), max(2, int(r.height() * s)))

    def _to_desktop(self, ponto: QPoint) -> QPoint:
        """Ponto do widget de volta em coordenadas de area de trabalho."""
        b, s, ox, oy = self._projection()
        s = s or 1
        return QPoint(int(b.left() + (ponto.x() - ox) / s),
                      int(b.top() + (ponto.y() - oy) / s))

    def mousePressEvent(self, event) -> None:
        ponto = event.position().toPoint()
        for key, rect in reversed(list(self.rects.items())):
            if not self._to_screen(rect).contains(ponto):
                continue
            self.selected.emit(key)
            if key in self.apagadas or not self.draggable:
                return
            self._drag = key
            self._drag_origin = rect.topLeft()
            # Congela a projecao pelo arraste inteiro: e' o que mantem a tela
            # embaixo do cursor enquanto ela se afasta das outras.
            b, s = self._bounds(), self._scale()
            self._proj = (b, s, (self.width() - b.width() * s) / 2,
                          (self.height() - b.height() * s) / 2)
            # Guarda onde dentro da tela o clique caiu. Somar deltas a cada
            # movimento acumulava o erro do arredondamento e a tela ia escapando
            # do ponteiro aos poucos.
            self._grab = self._to_desktop(ponto) - rect.topLeft()
            return

    def mouseMoveEvent(self, event) -> None:
        if self._drag is None:
            return
        rect = self.rects[self._drag]
        destino = self._to_desktop(event.position().toPoint()) - self._grab
        rect.moveTo(destino)
        self._snap(self._drag)
        self.update()

    def mouseReleaseEvent(self, event) -> None:
        if self._drag is not None:
            changed = self.rects[self._drag].topLeft() != self._drag_origin
            self._drag = None
            self._proj = None
            if changed:
                if self.normalize_primary:
                    self._normalize()
                self.moved.emit()
            self.update()

    def _snap(self, key: str) -> None:
        alvo = self.rects[key]
        for outro, rect in self.rects.items():
            if outro == key or outro in self.apagadas:
                continue
            for meu, dele in ((alvo.left(), rect.right() + 1), (alvo.right() + 1, rect.left()),
                              (alvo.left(), rect.left()), (alvo.right(), rect.right())):
                if abs(meu - dele) <= _SNAP:
                    alvo.translate(dele - meu, 0)
                    break
            for meu, dele in ((alvo.top(), rect.bottom() + 1), (alvo.bottom() + 1, rect.top()),
                              (alvo.top(), rect.top()), (alvo.bottom(), rect.bottom())):
                if abs(meu - dele) <= _SNAP:
                    alvo.translate(0, dele - meu)
                    break

    def _normalize(self) -> None:
        """A primaria manda em (0,0), entao todo o conjunto anda junto ate' la'."""
        ancora = self.rects.get(self.primary)
        if ancora is None:
            return
        dx, dy = ancora.left(), ancora.top()
        if (dx, dy) == (0, 0):
            return
        for rect in self.rects.values():
            rect.translate(-dx, -dy)

    def positions(self) -> dict[str, tuple[int, int]]:
        # A posicao das apagadas e' so' de desenho: mandar isso para o Windows
        # inventaria um arranjo que ninguem pediu.
        return {k: (r.left(), r.top()) for k, r in self.rects.items()
                if k not in self.apagadas}

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        self._guias(p)
        for key, rect in self.rects.items():
            self._monitor(p, key, rect)
        p.end()

    def _guias(self, p: QPainter) -> None:
        """Linhas de alinhamento enquanto se arrasta uma tela.

        O arraste ja' colava nas vizinhas, mas em silencio: a tela pulava alguns
        pixels e nao havia nada dizendo por que. A guia mostra COM QUEM ela
        alinhou, que e' a informacao que faz o encaixe parecer intencional.
        """
        if self._drag is None:
            return
        movida = self.rects.get(self._drag)
        if movida is None:
            return
        p.setPen(QPen(QColor(theme.FPS), 1, Qt.PenStyle.DashLine))
        for key, outra in self.rects.items():
            if key == self._drag or key in self.apagadas:
                continue
            for a, b in ((movida.left(), outra.left()), (movida.left(), outra.right()),
                         (movida.right(), outra.left()), (movida.right(), outra.right())):
                if a == b:
                    x = self._to_screen(QRect(a, movida.top(), 1, 1)).x()
                    p.drawLine(x, 0, x, self.height())
            for a, b in ((movida.top(), outra.top()), (movida.top(), outra.bottom()),
                         (movida.bottom(), outra.top()), (movida.bottom(), outra.bottom())):
                if a == b:
                    y = self._to_screen(QRect(movida.left(), a, 1, 1)).y()
                    p.drawLine(0, y, self.width(), y)

    def _monitor(self, p: QPainter, key: str, rect: QRect) -> None:
        """Desenha a tela como um monitor: pe', moldura e painel.

        O retangulo chapado de antes obrigava a ler o rotulo para saber o que
        aquilo era. Com pe' e moldura o mapa se reconhece de relance, e a
        diferenca entre ligada e apagada deixa de depender so' do tracejado.
        """
        box = self._to_screen(rect)
        apagada = key in self.apagadas
        principal = key == self.primary and not apagada
        selecionada = key == self.selection
        destaque = key == self.game_display
        cor = QColor(theme.OK if selecionada else theme.FAINT if apagada
                     else theme.RAM if principal else theme.FPS)
        raio = max(3, theme.scaled(5))

        # Pe': so' quando ha' espaco. Em tela pequena no mapa ele viraria um
        # borrao colado embaixo, atrapalhando em vez de ajudar.
        if box.height() > theme.scaled(46):
            largura_pe = max(theme.scaled(16), box.width() // 5)
            pescoco = QRect(box.center().x() - theme.scaled(5), box.bottom(),
                            theme.scaled(10), theme.scaled(7))
            base = QRect(box.center().x() - largura_pe // 2,
                         box.bottom() + theme.scaled(6), largura_pe, theme.scaled(4))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(QColor(theme.LINE_HI if not apagada else theme.LINE)))
            p.drawRect(pescoco)
            p.drawRoundedRect(base, 2, 2)

        if principal:
            # Halo da primaria: e' a unica tela que muda de comportamento, e
            # merece ser achada sem procurar o rotulo.
            halo = QRadialGradient(QPointF(box.center()), box.width() * 0.8)
            halo.setColorAt(0.0, QColor(cor.red(), cor.green(), cor.blue(), 60))
            halo.setColorAt(1.0, QColor(cor.red(), cor.green(), cor.blue(), 0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(halo))
            p.drawEllipse(QPointF(box.center()), box.width() * 0.8, box.width() * 0.8)

        p.save()
        p.translate(0, theme.scaled(3))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(QColor(0, 0, 0, 110)))
        p.drawRoundedRect(box, raio, raio)
        p.restore()

        moldura = QLinearGradient(0, box.top(), 0, box.bottom())
        moldura.setColorAt(0.0, QColor(theme.SURFACE_2))
        moldura.setColorAt(1.0, QColor(theme.BG_SUNKEN))
        p.setBrush(QBrush(moldura))
        caneta = QPen(cor, 2.5 if selecionada else 2 if principal else 1.5)
        if apagada:
            caneta.setStyle(Qt.PenStyle.DashLine)
        p.setPen(caneta)
        p.drawRoundedRect(box, raio, raio)

        # Painel: recuado da moldura, e com luz propria quando esta' ligado.
        recuo = max(2, theme.scaled(3))
        tela = box.adjusted(recuo, recuo, -recuo, -recuo)
        if tela.width() > 6 and tela.height() > 6:
            if apagada:
                p.setBrush(QBrush(QColor(theme.BG)))
            else:
                luz = QLinearGradient(0, tela.top(), 0, tela.bottom())
                luz.setColorAt(0.0, QColor(cor.red(), cor.green(), cor.blue(), 46))
                luz.setColorAt(1.0, QColor(cor.red(), cor.green(), cor.blue(), 12))
                p.setBrush(QBrush(luz))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(tela, max(2, raio - 2), max(2, raio - 2))

        meio = box.center().y()
        linha = theme.scaled(15)
        p.setPen(QPen(QColor(theme.MUTE if apagada else theme.TXT), 1))
        p.setFont(QFont(theme.FONT_UI, 8, QFont.Weight.DemiBold))
        texto = p.fontMetrics().elidedText(self.names.get(key, ""), Qt.TextElideMode.ElideRight,
                                           max(1, box.width() - theme.scaled(6)))
        p.drawText(QRect(box.x(), meio - linha, box.width(), linha), Qt.AlignmentFlag.AlignCenter, texto)

        taxa = self.hz.get(key, 0)
        largura, altura = self.resolutions.get(key, (rect.width(), rect.height()))
        modo = f"{largura} × {altura}"
        if taxa and not apagada:
            modo += f"  ·  {taxa:g} Hz"
        p.setPen(QPen(QColor(theme.FAINT), 1))
        p.setFont(QFont(theme.FONT_UI, 7))
        p.drawText(QRect(box.x(), meio + 1, box.width(), linha),
                   Qt.AlignmentFlag.AlignCenter, modo)

        rodape, cor_rodape = "", theme.RAM
        if destaque:
            rodape, cor_rodape = "jogos", theme.OK
            if apagada:
                rodape += " · desligada"
            elif principal:
                rodape += " · principal"
        elif apagada:
            rodape, cor_rodape = "desligada", theme.FAINT
        elif principal:
            rodape = "principal"
        if rodape and box.height() > theme.scaled(52):
            p.setPen(QPen(QColor(cor_rodape), 1))
            p.setFont(QFont(theme.FONT_UI, 7, QFont.Weight.DemiBold))
            p.drawText(QRect(box.x(), box.bottom() - linha - 4, box.width(), linha),
                       Qt.AlignmentFlag.AlignCenter, rodape)
