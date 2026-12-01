"""Biblioteca de jogos: arraste o executável, escolha a tela, clique e jogue.

A ideia e' cortar o ritual de sempre: abrir Configuracoes do Windows, trocar a
primaria para a TV, achar o jogo, jogar, e no fim desfazer tudo na mao. Aqui o
atalho guarda o que fazer com as telas antes de abrir e devolve tudo sozinho
quando o jogo fecha.
"""
from __future__ import annotations

import os
import re
import threading
from pathlib import Path

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from ... import theme
from ...core.session import resolve_shortcut
from ...platform import art
if os.name == "nt":
    from ...platform import displays as D, win
else:
    from ...platform import kscreen
    from ...platform import linux_desktop as D
from ...platform import gamescan
from ...sensors import procs as P
from ..bigpicture import tempo_medido, ultima_sessao
from ..components import (Badge, Card, IconButton, PillButton, divider,
                          elide_label, font, label)
from .base import View, scroll_page

_EXTS = (".exe", ".lnk", ".url", ".bat", ".cmd")


class DropZone(QWidget):
    """Area de arrastar e soltar. Aceita executavel e atalho."""

    def __init__(self, on_files) -> None:
        super().__init__()
        self._on_files = on_files
        self.setAcceptDrops(True)
        self.setFixedHeight(theme.scaled(104))
        lay = QVBoxLayout(self)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.setSpacing(theme.scaled(2))
        self._title = label("Arraste um jogo aqui", 12, QFont.Weight.Bold, theme.MUTE)
        self._title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        # Rodando como administrador, o Windows BLOQUEIA arrastar de um Explorer
        # comum para esta janela (UIPI) e nao avisa ninguem: o arquivo simplesmente
        # nao chega. Dizer isso aqui evita a conclusao de que o app "nao acha" o
        # jogo; e aponta os dois caminhos que funcionam.
        texto = (".exe, atalho .lnk ou .url, ou clique para procurar")
        if os.name != "nt":
            texto = "Executável Linux ou AppImage. Clique para procurar."
        elif win.is_admin():
            texto = ("clique para procurar, arrastar não funciona com o app "
                     "como administrador")
        hint = label(texto, 8.5, color=theme.FAINT)
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self._title)
        lay.addWidget(hint)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._paint(False)

    def _paint(self, hover: bool) -> None:
        cor = theme.FPS if hover else theme.LINE
        self.setStyleSheet(
            f"background: {theme.rgba(theme.FPS, 0.10 if hover else 0.0)};"
            f" border: 1px dashed {cor}; border-radius: {theme.scaled(10)}px;")

    def dragEnterEvent(self, event) -> None:
        if _paths_from(event.mimeData()):
            event.acceptProposedAction()
            self._paint(True)

    def dragLeaveEvent(self, event) -> None:
        self._paint(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:
        self._paint(False)
        arquivos = _paths_from(event.mimeData())
        if arquivos:
            event.acceptProposedAction()
            self._on_files(arquivos)

    def mousePressEvent(self, event) -> None:
        # Abre na area de trabalho: e' de longe onde o jogo recem-baixado esta',
        # e o padrao anterior ("") caia na pasta de trabalho do processo, que com
        # o app elevado e' o System32, um lugar sem jogo nenhum dentro.
        inicio = os.path.expandvars(r"%USERPROFILE%\Desktop")
        escolhido, _ = QFileDialog.getOpenFileName(
            self, "Escolha o jogo", inicio if os.path.isdir(inicio) else "",
            # "Todos os arquivos" fica junto de proposito: um filtro que esconde
            # o arquivo que o usuario esta' vendo na pasta parece defeito do app.
            "Todos os arquivos (*)" if os.name != "nt" else
            "Jogos e atalhos (*.exe *.lnk *.url *.bat *.cmd);;Todos os arquivos (*)")
        if escolhido:
            self._on_files([escolhido])


def _paths_from(mime) -> list[str]:
    if not mime.hasUrls():
        return []
    return [u.toLocalFile() for u in mime.urls()
            if u.isLocalFile() and (os.access(u.toLocalFile(), os.X_OK) if os.name != "nt"
                                    else u.toLocalFile().lower().endswith(_EXTS))]


_COMO_FUNCIONA = """Escolha em que tela o jogo abre, inclusive uma que esteja desligada.

Ao clicar em Jogar, o Vantage liga essa tela se preciso, coloca ela como principal,
abre o jogo e passa a acompanhar o processo. Quando o jogo fecha, as telas voltam
sozinhas para como estavam.

Os outros monitores continuam ligados o tempo todo: só muda quem manda."""


class Capa(QWidget):
    """Miniatura do jogo: a arte da capa, ou as iniciais quando nao ha' nenhuma.

    Nunca fica vazia. Um buraco na lista se le' como erro de carregamento, e a
    linha do jogo perde a ancora visual que faz a lista ser percorrivel de
    relance.
    """

    LARGURA = 132
    ALTURA = 74

    def __init__(self, item: dict, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._nome = item.get("name") or Path(item.get("path", "")).stem
        self.setFixedSize(theme.scaled(self.LARGURA), theme.scaled(self.ALTURA))
        try:
            caminho = art.artwork_path(item)
        except OSError:
            caminho = None
        self._pix = QPixmap(str(caminho)) if caminho is not None else QPixmap()

    def _iniciais(self) -> str:
        partes = [p for p in re.split(r"[\s\-_]+", self._nome) if p]
        return "".join(p[0] for p in partes[:2]).upper() or "?"

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self.rect().adjusted(0, 0, -1, -1)
        raio = theme.scaled(8)
        caminho = QPainterPath()
        caminho.addRoundedRect(QRectF(rect), raio, raio)

        p.fillPath(caminho, QColor(theme.BG_SUNKEN))
        if not self._pix.isNull():
            p.save()
            p.setClipPath(caminho)
            quadrado = abs(self._pix.width() / max(1, self._pix.height()) - 1.0) < 0.15
            if quadrado:
                # Icone quadrado nao pode cobrir um retangulo deitado: ampliaria
                # varias vezes e cortaria o desenho. Cabe inteiro, centralizado.
                lado = int(rect.height() * 0.82)
                esc = self._pix.scaled(lado, lado, Qt.AspectRatioMode.KeepAspectRatio,
                                       Qt.TransformationMode.SmoothTransformation)
            else:
                esc = self._pix.scaled(rect.size(),
                                       Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                       Qt.TransformationMode.SmoothTransformation)
            p.drawPixmap(rect.x() + (rect.width() - esc.width()) // 2,
                         rect.y() + (rect.height() - esc.height()) // 2, esc)
            p.restore()
        else:
            p.setPen(QColor(theme.FAINT))
            p.setFont(font(15, QFont.Weight.Bold))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, self._iniciais())

        p.setPen(QPen(QColor(theme.LINE_HI), 1))
        p.drawPath(caminho)
        p.end()


class EscolherJogos(QDialog):
    """Lista o que a varredura encontrou, para o usuario marcar o que quer.

    Adicionar tudo sozinho seria pior: a varredura acha ferramenta de biblioteca
    (Wallpaper Engine) junto com jogo, e uma lista que se enche sozinha de coisa
    errada custa mais para limpar do que para preencher.
    """

    def __init__(self, achados, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Jogos encontrados")
        self.setMinimumWidth(theme.scaled(620))
        self._caixas: list[tuple[QCheckBox, object]] = []

        col = QVBoxLayout(self)
        col.setContentsMargins(*(theme.scaled(16),) * 4)
        col.setSpacing(theme.scaled(10))
        col.addWidget(label(f"{len(achados)} encontrados fora da sua lista", 11,
                            QFont.Weight.Bold, theme.TXT))
        col.addWidget(label("desmarque o que não for jogo", 8.5, color=theme.FAINT))

        page, lista = scroll_page()
        col.addWidget(page, 1)
        for achado in achados:
            linha = QHBoxLayout()
            linha.setSpacing(theme.scaled(8))
            caixa = QCheckBox(achado.name)
            # Ja' marcado: o caso comum e' querer quase tudo, e desmarcar dois e'
            # menos trabalho que marcar dez.
            caixa.setChecked(True)
            linha.addWidget(caixa)
            linha.addWidget(Badge(achado.source, theme.CPU))
            linha.addStretch(1)
            caminho = label(achado.path, 7.5, color=theme.FAINT)
            caminho.setToolTip(achado.path)
            linha.addWidget(caminho)
            lista.addLayout(linha)
            self._caixas.append((caixa, achado))
        lista.addStretch(1)

        rodape = QHBoxLayout()
        rodape.setSpacing(theme.scaled(8))
        rodape.addStretch(1)
        cancelar = PillButton("Cancelar", theme.MUTE)
        cancelar.clicked.connect(self.reject)
        adicionar = PillButton("Adicionar selecionados", theme.FPS, filled=True)
        adicionar.clicked.connect(self.accept)
        rodape.addWidget(cancelar)
        rodape.addWidget(adicionar)
        col.addLayout(rodape)

    def escolhidos(self) -> list:
        return [achado for caixa, achado in self._caixas if caixa.isChecked()]


def _fmt_duracao(segundos: float) -> str:
    minutos = int(segundos // 60)
    if minutos < 60:
        return f"{minutos} min"
    return f"{minutos // 60} h {minutos % 60:02d} min"


class LauncherView(View):
    key = "launcher"
    title = "Jogos"
    glyph = "▶"
    subtitle = "Sua biblioteca de jogos"

    def __init__(self, app) -> None:
        super().__init__(app)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(theme.scaled(theme.GAP))

        self.status = label("", 9, color=theme.MUTE)
        self.status.setVisible(False)
        self.status.setWordWrap(True)
        root.addWidget(self.status)

        page, self.lay = scroll_page()
        root.addWidget(page, 1)

        barra = QHBoxLayout()
        barra.setSpacing(theme.scaled(8))
        self.btn_bp = PillButton("Abrir Big Picture", theme.FPS, filled=True)
        self.btn_bp.clicked.connect(self._abrir_big_picture)
        self.btn_bp.setToolTip("Tela cheia navegavel so' com o controle. "
                               "Também abre segurando Back por 1 s, ou com Ctrl+Alt+G.")
        barra.addWidget(self.btn_bp)
        # A grade tambem escolhe em que tela abre, como qualquer jogo. Antes ela
        # nascia sempre na tela marcada para ficar apagada; servia para a TV da
        # sala, e quem quisesse a grade no monitor de cima nao tinha onde dizer.
        if os.name == "nt":
            barra.addWidget(label("na tela", 8.5, color=theme.MUTE))
        else:
            self.btn_bp.setToolTip("Abrir o modo Big Picture do cliente Steam.")
        self.bp_tela = QComboBox()
        self.bp_tela.setMinimumWidth(theme.scaled(210))
        # Ligado uma vez so': o preenchimento roda com os sinais bloqueados, e
        # desligar para religar a cada redesenho so' gerava aviso do PySide.
        self.bp_tela.currentIndexChanged.connect(self._trocar_tela_bp)
        self.bp_tela.setVisible(os.name == "nt")
        barra.addWidget(self.bp_tela)
        self.btn_scan = PillButton("Procurar jogos instalados", theme.GPU)
        self.btn_scan.clicked.connect(self._procurar)
        self._varredura: threading.Thread | None = None
        self._resultado_varredura: tuple[list, str] | None = None
        self._espera_varredura = QTimer(self)
        self._espera_varredura.setInterval(150)
        self._espera_varredura.timeout.connect(self._conferir_varredura)
        self.btn_scan.setToolTip("Varre o Steam e as pastas de jogos dos seus discos.")
        if os.name != "nt":
            self.btn_scan.setToolTip("Procurar nas bibliotecas Steam instaladas.")
        barra.addWidget(self.btn_scan)
        barra.addStretch(1)
        self.lay.addLayout(barra)

        self.estado_telas = label("", 8.5, color=theme.MUTE)
        self.estado_telas.setWordWrap(True)
        if os.name == "nt":
            card_como = Card("Como funciona", theme.CPU)
            texto = label(_COMO_FUNCIONA, 9, color=theme.TXT)
            texto.setWordWrap(True)
            card_como.add(texto)
            card_como.add(self.estado_telas)
            self.lay.addWidget(card_como)
        else:
            card_session = Card("Sessão de jogo", theme.OK)
            self._session_title = label("", 11, QFont.Weight.DemiBold, theme.TXT)
            self._session_title.setWordWrap(True)
            card_session.add(self._session_title)
            self._session_status = label("", 9, color=theme.MUTE)
            self._session_status.setWordWrap(True)
            card_session.add(self._session_status)
            controls = QHBoxLayout()
            controls.addWidget(self.estado_telas, 1)
            self._restore_displays = PillButton("Voltar para a mesa", theme.WARN)
            restore = getattr(app, "return_to_linux_desktop", None)
            if restore:
                self._restore_displays.clicked.connect(restore)
            self._restore_displays.hide()
            controls.addWidget(self._restore_displays)
            card_session.add_layout(controls)
            self.lay.addWidget(card_session)

        self.card_list = Card("Meus jogos", theme.DISK)
        self._search = QLineEdit()
        self._search.setAccessibleName("Buscar na biblioteca de jogos")
        self._search.setPlaceholderText("Buscar um jogo")
        self._search.setClearButtonEnabled(True)
        self._search.textChanged.connect(self._filter_visible)
        self.card_list.add(self._search)
        self._rows = []
        self._empty = label("", 9, color=theme.MUTE)
        self.card_list.add(self._empty)
        self.items_box = QVBoxLayout()
        self.items_box.setSpacing(theme.scaled(8))
        self.card_list.add_layout(self.items_box)
        self.lay.addWidget(self.card_list)

        card_drop = Card("Adicionar executável", theme.FPS)
        card_drop.add(DropZone(self._add_files))
        self.lay.addWidget(card_drop)
        self.lay.addStretch(1)

        self._refresh(query_displays=os.name == "nt")
        self._sync_session()

    def _procurar(self) -> None:
        """Varre os discos e oferece o que achou.

        A varredura roda fora da thread da interface: ela desce pelas pastas de
        jogo de cada disco e resolve cada atalho da area de trabalho abrindo um
        PowerShell, segundos de trabalho. Na thread da UI a janela ficava "Nao
        respondendo" ate' o fim, e o proprio aviso de "procurando" nem aparecia.
        """
        if self._varredura is not None and self._varredura.is_alive():
            return
        self.notify("procurando jogos…", theme.MUTE)
        self.btn_scan.setEnabled(False)
        self._resultado_varredura = None
        self._varredura = threading.Thread(
            target=self._varrer, args=([i["path"] for i in self.cfg.launch_items],),
            name="gamescan", daemon=True)
        self._varredura.start()
        self._espera_varredura.start()

    def _varrer(self, conhecidos: list[str]) -> None:
        try:
            self._resultado_varredura = (gamescan.scan(conhecidos), "")
        except Exception as e:                                   # noqa: BLE001
            self._resultado_varredura = ([], f"a varredura falhou: {e}")

    def _conferir_varredura(self) -> None:
        if self._varredura is not None and self._varredura.is_alive():
            return
        self._espera_varredura.stop()
        self._varredura = None
        self.btn_scan.setEnabled(True)
        achados, erro = self._resultado_varredura or ([], "")
        if erro:
            self.notify(erro, theme.BAD)
            return
        # A lista pode ter mudado enquanto a varredura andava: o jogo arrastado
        # nesse meio tempo nao pode entrar de novo pela porta da varredura.
        ja_tenho = {i["path"].lower() for i in self.cfg.launch_items}
        achados = [a for a in achados if a.path.lower() not in ja_tenho]
        if not achados:
            self.notify("nenhum jogo novo encontrado", theme.WARN)
            return
        dialogo = EscolherJogos(achados, self)
        if dialogo.exec() != QDialog.DialogCode.Accepted:
            return
        escolhidos = dialogo.escolhidos()
        if not escolhidos:
            return
        itens = list(self.cfg.launch_items)
        for achado in escolhidos:
            itens.append({"name": achado.name, "path": achado.path, "args": "",
                          "target": "", "restore": True})
        self.cfg.launch_items = itens
        self.cfg.save()
        self._refresh()
        self.notify(f"{len(escolhidos)} jogo(s) adicionado(s)", theme.OK)

    def _abrir_big_picture(self) -> None:
        abrir = getattr(self.app, "big_picture_abrir", None)
        if abrir is None:
            return
        try:
            abrir()
        except Exception as e:                                   # noqa: BLE001
            self.notify(f"não consegui abrir: {e}", theme.BAD)

    def _telas(self):
        if os.name != "nt" and kscreen.available():
            try:
                return kscreen.list_displays(with_modes=False), True
            except (OSError, RuntimeError):
                pass
        try:
            return D.list_displays(with_modes=False), os.name == "nt"
        except Exception:                                    # noqa: BLE001
            return [], os.name == "nt"

    def _descrever_telas(self, telas) -> str:
        """Uma linha dizendo como as telas estao agora."""
        if not telas:
            return ""
        if os.name != "nt":
            jogo = getattr(self.cfg, "linux_game_display", "")
            if jogo:
                tela = next((d for d in telas if d.monitor_id == jogo), None)
                if tela is None:
                    return "A tela de jogo configurada em Telas está desconectada."
                state = "ligada" if tela.active else "liga ao jogar"
                return f"Tela padrão · {tela.name} · {state}"
        partes = []
        for d in telas:
            if d.primary:
                partes.append(f"{d.name} (principal)")
            elif d.active:
                partes.append(d.name)
            else:
                partes.append(f"{d.name} (desligada)")
        return ("Telas · " if os.name != "nt" else "Ao fechar o jogo, volta para:  ") + "   ·   ".join(partes)

    def _targets(self, telas, configuraveis: bool) -> list[tuple[str, str]]:
        """Opcoes de tela para o combo.

        So' telas. Perfil de tela saiu daqui: ele mexe na topologia inteira,
        apaga monitor que ninguem pediu para apagar e faz as tres telas piscarem
        por segundos. O atalho de jogo quer uma coisa so' (abrir naquela tela)
        e isso e' uma troca de primaria, que se desfaz sozinha no fim. Perfil
        continua existindo na aba Telas, para quem precisa mesmo dele.
        """
        opcoes = [("Não mexer nas telas", "")]
        if os.name != "nt":
            if not configuraveis:
                return []
            opcoes = [("Usar tela de jogo padrão", ""), ("Manter as telas como estão", "unchanged")]
        for disp in telas:
            if not disp.monitor_id:
                continue
            # Tela apagada continua na lista: a TV vive desligada e so' acorda
            # para jogar, entao ela e' justamente a escolha mais provavel aqui.
            if not disp.active:
                marca = " (desligada, liga ao abrir)"
            elif disp.primary:
                marca = " (já é a principal)"
            else:
                marca = ""
            opcoes.append((f"Abrir na {disp.name}{marca}", f"primary:{disp.monitor_id}"))
        return opcoes

    def _add_files(self, paths: list[str]) -> None:
        novos = 0
        itens = list(self.cfg.launch_items)
        for bruto in paths:
            alvo = resolve_shortcut(bruto)
            if os.name != "nt" and (not Path(alvo).is_file() or not os.access(alvo, os.X_OK)):
                self.notify("Escolha um arquivo executável Linux.", theme.WARN)
                continue
            if any(os.path.normcase(i["path"]) == os.path.normcase(alvo) for i in itens):
                continue
            itens.append({"name": Path(alvo).stem[:40], "path": alvo, "args": "",
                          "target": "", "restore": True})
            novos += 1
        if not novos:
            self.notify("Nenhum novo executável foi adicionado.", theme.WARN)
            return
        self.cfg.launch_items = itens
        self.cfg.save()
        self._refresh()
        self.notify(f"{novos} jogo(s) adicionado(s)", theme.OK)

    def _save(self) -> None:
        self.cfg.save()

    def _remove(self, index: int) -> None:
        try:
            removido = self.cfg.launch_items.pop(index)
        except IndexError:
            return
        self._save()
        self._refresh()
        self.notify(f"'{removido['name']}' removido", theme.MUTE)

    def on_activate(self) -> None:
        self._refresh()
        self._sync_session()

    def on_system(self, _data) -> None:
        self._sync_session()

    def _sync_session(self) -> None:
        if os.name == "nt":
            return
        status = getattr(self.app, "linux_game_status", None)
        title, details, can_restore = status() if status else ("", "", False)
        caption = title or "Nenhuma sessão acompanhada"
        if self._session_title.text() != caption:
            self._session_title.setText(caption)
        if self._session_status.text() != details:
            self._session_status.setText(details)
        self._session_status.setVisible(bool(details))
        self.estado_telas.setVisible(not title and bool(self.estado_telas.text()))
        if self._restore_displays.isHidden() == can_restore:
            self._restore_displays.setVisible(can_restore)

    def _encher_tela_bp(self, alvos: list[tuple[str, str]]) -> None:
        """Reaproveita a lista de telas dos jogos, trocando so' o prefixo.

        O Big Picture nao troca a primaria (quem manda continua sendo assunto do
        atalho de cada jogo), entao o valor sai como `screen:` e nao `primary:`.
        """
        atual = str(getattr(self.cfg, "bigpicture_target", "") or "")
        self.bp_tela.blockSignals(True)
        self.bp_tela.clear()
        self.bp_tela.addItem("como está (segue a TV de jogo)", "")
        for texto, valor in alvos:
            if not valor.startswith("primary:"):
                continue
            monitor = valor.split(":", 1)[1]
            rotulo = texto.replace("Abrir na ", "").replace(" (já é a principal)", "")
            self.bp_tela.addItem(f"Abrir na {rotulo}", f"screen:{monitor}")
        indice = self.bp_tela.findData(atual)
        self.bp_tela.setCurrentIndex(max(0, indice))
        self.bp_tela.blockSignals(False)

    def _trocar_tela_bp(self) -> None:
        self.cfg.bigpicture_target = self.bp_tela.currentData() or ""
        self.cfg.save()

    def _refresh(self, query_displays=True) -> None:
        _clear(self.items_box)
        self._rows.clear()
        telas, configuraveis = self._telas() if query_displays else ([], False)
        self.estado_telas.setText(self._descrever_telas(telas))
        alvos = self._targets(telas, configuraveis)
        # Antes da saida antecipada de lista vazia: a grade tem tela propria
        # mesmo sem jogo nenhum cadastrado.
        if os.name == "nt":
            self._encher_tela_bp(alvos)

        itens = self.cfg.launch_items
        for index, item in enumerate(itens):
            separator = divider()
            row = self._build_row(index, item, alvos)
            self.items_box.addWidget(separator)
            self.items_box.addWidget(row)
            self._rows.append((item, row, separator))
        self._search.setVisible(bool(itens))
        self._filter_visible()

    def _filter_visible(self) -> None:
        search = self._search.text().strip().casefold()
        matches = 0
        for item, row, separator in self._rows:
            visible = search in item["name"].casefold()
            row.setVisible(visible)
            separator.setVisible(visible and matches > 0)
            matches += visible
        self._empty.setText("Nenhum jogo com esse nome." if self._rows else "Adicione um jogo para começar.")
        self._empty.setVisible(matches == 0)
        self.card_list.set_hint(f"{matches} de {len(self._rows)}" if search else str(matches))

    def _build_row(self, index: int, item: dict, alvos: list[tuple[str, str]]) -> QWidget:
        holder = QWidget()
        raiz = QHBoxLayout(holder)
        raiz.setContentsMargins(0, 0, 0, 0)
        raiz.setSpacing(theme.scaled(12))

        # A capa vem primeiro e manda no reconhecimento: numa lista de dez jogos,
        # o olho acha a arte antes de ler qualquer nome.
        raiz.addWidget(Capa(item), 0, Qt.AlignmentFlag.AlignTop)

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(theme.scaled(4))
        raiz.addLayout(col, 1)

        topo = QHBoxLayout()
        topo.setSpacing(theme.scaled(8))
        nome = QLineEdit(item["name"])
        nome.setMaximumWidth(theme.scaled(220))
        nome.setCursorPosition(0)
        nome.editingFinished.connect(
            lambda i=index, w=nome: self._set(i, "name", w.text().strip()))
        topo.addWidget(nome)

        existe = item["path"].startswith("steam://rungameid/") or Path(item["path"]).is_file()
        topo.addWidget(Badge("pronto" if existe else "arquivo sumiu",
                             theme.OK if existe else theme.BAD))
        topo.addStretch(1)

        jogar = PillButton("Jogar", theme.FPS, filled=True)
        jogar.clicked.connect(lambda i=index: self._play(i))
        topo.addWidget(jogar)
        mais = IconButton(tooltip="ajustes deste jogo", icon="more")
        topo.addWidget(mais)
        col.addLayout(topo)

        col.addLayout(self._faixa_de_desempenho(item))

        # Tudo daqui para baixo e' ajuste: escolhe-se uma vez por jogo e nao se
        # olha mais. Ficava tudo aberto ao mesmo tempo, e cinco jogos viravam uma
        # parede de seletor e caixa de marcar onde a capa e o fps sumiam.
        ajustes = QWidget()
        ajustes.setVisible(False)
        ajustes_col = QVBoxLayout(ajustes)
        ajustes_col.setContentsMargins(0, theme.scaled(4), 0, 0)
        ajustes_col.setSpacing(theme.scaled(4))
        mais.clicked.connect(
            lambda w=ajustes, b=mais: (w.setVisible(not w.isVisible()),
                                       b.set_icon("close" if w.isVisible() else "more")))

        meio = QHBoxLayout()
        meio.setSpacing(theme.scaled(8))
        if alvos:
            meio.addWidget(label("Ao abrir", 8.5, color=theme.MUTE))
        combo = QComboBox()
        combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(10)
        for texto, valor in alvos:
            combo.addItem(texto, valor)
        atual = combo.findData(item.get("target", ""))
        if os.name != "nt" and atual < 0 and item.get("target", "").startswith("primary:"):
            combo.addItem("Tela escolhida (desconectada)", item["target"])
            atual = combo.count() - 1
        combo.setCurrentIndex(max(0, atual))
        combo.currentIndexChanged.connect(
            lambda _i, idx=index, w=combo: self._set(idx, "target", w.currentData()))
        combo.setVisible(bool(alvos))
        meio.addWidget(combo, 1)

        prio = QComboBox()
        prio.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        prio.setMinimumContentsLength(10)
        prio.addItem("Prioridade normal", "")
        for opcao in P.PRIORIDADES:
            if opcao.chave == "normal":
                continue
            marca = " ⚠" if opcao.perigosa else ""
            prio.addItem(f"Prioridade {opcao.rotulo.lower()}{marca}", opcao.chave)
        prio.setCurrentIndex(max(0, prio.findData(item.get("priority", ""))))
        prio.setToolTip("Aplicada ao processo do jogo assim que ele é reconhecido. "
                        "Tempo real coloca o jogo à frente do próprio Windows e pode "
                        "travar a máquina, use com cuidado.")
        prio.currentIndexChanged.connect(
            lambda _i, idx=index, w=prio: self._set(idx, "priority", w.currentData()))
        if os.name != "nt":
            prio.setVisible(not item["path"].startswith("steam://"))
            prio.setToolTip("Define o valor nice do executável lançado. Aumentar a prioridade exige permissão do sistema.")
        meio.addWidget(prio, 1)

        gravar = QCheckBox("gravar métricas da partida")
        gravar.setToolTip("Acompanha o jogo do início ao fim e guarda o resumo em "
                          "Benchmark › Sessões de jogo. Custa uma soma por quadro e "
                          "20 KB fixos; não cresce com a duração da partida.")
        gravar.setChecked(bool(item.get("bench", True)))
        gravar.toggled.connect(lambda on, i=index: self._set(i, "bench", bool(on)))
        opcoes = QVBoxLayout()
        opcoes.setSpacing(theme.scaled(2))
        opcoes.addWidget(gravar)

        bp = QCheckBox("voltar ao Big Picture quando o jogo fechar")
        bp.setToolTip("Em vez da janela normal, a grade de jogos reaparece na "
                      "tela onde você estava jogando. Quem está no sofá não "
                      "alcança o teclado para reabrir.")
        bp.setChecked(bool(item.get("voltar_bp", False)))
        bp.toggled.connect(lambda on, i=index: self._set(i, "voltar_bp", bool(on)))
        opcoes.addWidget(bp)

        voltar = QCheckBox("voltar ao normal quando o jogo fechar")
        voltar.setToolTip("O app acompanha o processo do jogo e desfaz a troca "
                          "sozinho quando ele fecha.")
        voltar.setChecked(bool(item.get("restore", True)))
        voltar.toggled.connect(lambda on, i=index: self._set(i, "restore", bool(on)))
        voltar.setVisible(os.name == "nt")
        opcoes.addWidget(voltar)
        ajustes_col.addLayout(meio)
        ajustes_col.addLayout(opcoes)

        rodape = QHBoxLayout()
        rodape.setSpacing(theme.scaled(8))
        remover = PillButton("Remover", theme.BAD)
        remover.clicked.connect(lambda i=index: self._remove(i))
        caminho = elide_label(item["path"], 8, color=theme.FAINT)
        caminho.setToolTip(item["path"])
        ajustes_col.addWidget(caminho)
        origem = art.origin(item)
        fonte = elide_label(art.ORIGIN_LABEL[origem], 8,
                            color=theme.MUTE if origem in ("escolhida", "steam") else theme.FAINT)
        fonte.setToolTip(fonte.text())
        rodape.addWidget(fonte, 1)
        capa = PillButton("Trocar capa" if origem == "escolhida" else "Escolher capa",
                          theme.MUTE)
        capa.clicked.connect(lambda i=index: self._escolher_capa(i))
        rodape.addWidget(capa)
        if origem == "escolhida":
            auto = PillButton("Usar automática", theme.FAINT)
            auto.clicked.connect(lambda i=index: self._trocar_capa(i, ""))
            rodape.addWidget(auto)
        rodape.addWidget(remover)
        ajustes_col.addLayout(rodape)
        col.addWidget(ajustes)
        return holder

    def _faixa_de_desempenho(self, item: dict) -> QHBoxLayout:
        """O que a maquina fez da ultima vez que rodou este jogo.

        Vem do historico ja' gravado pelo proprio app; nada aqui e' medido de
        novo. E' a informacao que decide se vale mexer em ajuste antes de jogar,
        e ate' agora ela so' existia enterrada na aba Benchmark.
        """
        linha = QHBoxLayout()
        linha.setSpacing(theme.scaled(14))
        historico = getattr(self.app, "session_history", None) or []
        nome = item.get("name") or Path(item.get("path", "")).stem
        ultima = ultima_sessao(historico, nome)

        if ultima is None:
            linha.addWidget(label("sem partida gravada ainda", 8.5, color=theme.FAINT))
            linha.addStretch(1)
            return linha

        def par(rotulo: str, valor: str, cor: str) -> None:
            caixa = QVBoxLayout()
            caixa.setSpacing(0)
            caixa.addWidget(label(valor, 11, QFont.Weight.Bold, cor))
            caixa.addWidget(label(rotulo, 7.5, color=theme.FAINT))
            linha.addLayout(caixa)

        media = ultima.get("fps_avg")
        if media:
            par("fps médio", f"{float(media):.0f}", theme.FPS)
        low = ultima.get("low_1")
        if low:
            # O 1% low e' o numero que explica engasgo; a media sozinha esconde
            # exatamente o que incomoda jogando.
            par("1% low", f"{float(low):.0f}", theme.FRAME)
        stutter = ultima.get("stutter_pct")
        if stutter is not None:
            par("engasgo", f"{float(stutter):.1f}%",
                theme.OK if float(stutter) < 2 else theme.WARN)

        total = tempo_medido(historico, nome)
        if total:
            par("medido", _fmt_duracao(total), theme.MUTE)

        partidas = sum(1 for r in historico
                       if str(r.get("game", "")).strip().lower() == nome.strip().lower())
        if partidas:
            par("partidas", str(partidas), theme.MUTE)

        linha.addStretch(1)
        quando = str(ultima.get("quando", ""))[:16].replace("T", " ")
        if quando:
            linha.addWidget(label(f"última: {quando}", 8, color=theme.FAINT))
        return linha

    def _escolher_capa(self, index: int) -> None:
        try:
            item = self.cfg.launch_items[index]
        except IndexError:
            return
        arquivo, _ = QFileDialog.getOpenFileName(
            self, f"Capa de {item.get('name', 'jogo')}",
            str(Path(item.get("image", "") or item.get("path", "")).parent),
            "Imagens (*.png *.jpg *.jpeg *.webp *.bmp)")
        if arquivo:
            self._trocar_capa(index, arquivo)

    def _trocar_capa(self, index: int, caminho: str) -> None:
        """Grava a capa e redesenha a lista, para o rotulo de origem acompanhar."""
        self._set(index, "image", caminho)
        self._refresh()

    def _set(self, index: int, key: str, value) -> None:
        try:
            self.cfg.launch_items[index][key] = value
        except IndexError:
            return
        self._save()
        if key == "name":
            self._filter_visible()

    def _play(self, index: int) -> None:
        try:
            item = self.cfg.launch_items[index]
        except IndexError:
            return
        ok, msg = self.app.play_item(item)
        if os.name != "nt" and ok and getattr(self.app, "linux_game_status", None):
            self.status.hide()
            self._sync_session()
        else:
            self.notify(msg, theme.OK if ok else theme.BAD)

    def notify(self, text: str, color: str = theme.MUTE) -> None:
        self.status.setText(text)
        self.status.setStyleSheet(f"color: {color}; background: transparent;")
        self.status.setVisible(True)


def _clear(layout) -> None:
    # setParent(None) antes do deleteLater: a exclusao so' acontece na volta do
    # laco de eventos, e ate' la' o widget continuaria desenhado por cima do novo.
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.setParent(None)
            widget.deleteLater()
        elif item.layout():
            _clear(item.layout())
