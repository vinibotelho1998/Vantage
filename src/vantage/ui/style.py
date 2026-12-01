"""Folha de estilo global (QSS) derivada dos tokens de tema."""
from __future__ import annotations

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPalette, QPen, QPolygonF

from .. import log, paths, theme

_log = log.get("style")


def _indicador(forma: str, cor: str) -> str:
    """Grava o símbolo do controle em PNG para uso no QSS."""
    try:
        pasta = paths.data_dir() / "ui"
        pasta.mkdir(parents=True, exist_ok=True)
        arquivo = pasta / f"indicador-{forma}-{cor.lstrip('#').lower()}.png"
        if not arquivo.exists():
            img = QImage(20, 20, QImage.Format.Format_ARGB32_Premultiplied)
            img.fill(Qt.GlobalColor.transparent)
            p = QPainter(img)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            if forma == "check":
                pen = QPen(QColor(cor), 2.7, Qt.PenStyle.SolidLine,
                           Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
                p.setPen(pen)
                p.drawPolyline(QPolygonF([QPointF(4, 10), QPointF(8, 14), QPointF(16, 6)]))
            else:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(cor))
                base, ponta = (14, 6) if forma == "cima" else (6, 14)
                p.drawPolygon(QPolygonF([QPointF(3, base), QPointF(17, base), QPointF(10, ponta)]))
            p.end()
            if not img.save(str(arquivo), "PNG"):
                return ""
        return arquivo.as_posix()
    except OSError as e:
        _log.debug("sem símbolo nos controles: %s", e)
        return ""


def _imagem(caminho: str) -> str:
    return f'image: url("{caminho}");' if caminho else "image: none;"


def build_palette(accent_key: str) -> QPalette:
    """Paleta escura para o que o QSS nao alcanca.

    O QSS pinta todo texto de claro, mas o fundo de alguns widgets sai da paleta
    do sistema: a pagina de cada aba das Configuracoes (o QScrollArea liga o
    preenchimento automatico nela) e o relatorio do benchmark. Com o Windows em
    modo claro, que e' o padrao de fabrica, isso virava texto quase branco em
    cima de fundo quase branco. Com a paleta do app por baixo, o que escapar do
    QSS cai no mesmo tema escuro.
    """
    a = QColor(theme.accent_color(accent_key))
    pal = QPalette()
    for papel, cor in (
            (QPalette.ColorRole.Window, theme.BG),
            (QPalette.ColorRole.WindowText, theme.TXT),
            (QPalette.ColorRole.Base, theme.SURFACE),
            (QPalette.ColorRole.AlternateBase, theme.SURFACE_2),
            (QPalette.ColorRole.Text, theme.TXT),
            (QPalette.ColorRole.Button, theme.SURFACE_3),
            (QPalette.ColorRole.ButtonText, theme.TXT),
            (QPalette.ColorRole.BrightText, theme.TXT),
            (QPalette.ColorRole.PlaceholderText, theme.FAINT),
            (QPalette.ColorRole.ToolTipBase, theme.SURFACE_3),
            (QPalette.ColorRole.ToolTipText, theme.TXT),
            (QPalette.ColorRole.HighlightedText, theme.BG)):
        pal.setColor(papel, QColor(cor))
    pal.setColor(QPalette.ColorRole.Highlight, a)
    for papel in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text,
                  QPalette.ColorRole.ButtonText):
        pal.setColor(QPalette.ColorGroup.Disabled, papel, QColor(theme.FAINT))
    return pal


def build_qss(accent_key: str) -> str:
    a = theme.accent_color(accent_key)
    r = theme.scaled(theme.RADIUS)
    rs = theme.scaled(theme.RADIUS_SM)
    rx = theme.scaled(theme.RADIUS_XS)
    text_size = theme.scaled(12)
    baixo = _indicador("baixo", theme.MUTE)
    baixo_off = _indicador("baixo", theme.FAINT)
    cima = _indicador("cima", theme.MUTE)
    check = _indicador("check", theme.BG)
    return f"""
* {{
    font-family: "{theme.FONT_UI}";
    color: {theme.TXT};
    outline: none;
}}
QWidget#Root {{
    background: {theme.BG};
    border: 1px solid {theme.LINE_HI};
    border-radius: {r}px;
}}
QWidget#RootMax {{
    background: {theme.BG};
    border: none;
    border-radius: 0px;
}}
QWidget#TitleBar {{
    background: {theme.BG}; border-bottom: 1px solid {theme.LINE};
    border-top-right-radius: {r}px;
}}
QWidget#Sidebar {{
    background: {theme.SIDEBAR};
    border-right: 1px solid {theme.LINE};
    border-top-left-radius: {r}px; border-bottom-left-radius: {r}px;
}}
QWidget#RootMax QWidget#TitleBar, QWidget#RootMax QWidget#Sidebar {{ border-radius: 0; }}
QWidget#Content, QWidget#ViewRoot {{ background: transparent; }}

QFrame#Card {{
    background: {theme.SURFACE};
    border: 1px solid {theme.LINE};
    border-radius: {r}px;
}}
QFrame#Tile {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                               stop:0 {theme.SURFACE_2}, stop:1 {theme.SURFACE});
    border: 1px solid {theme.LINE};
    border-radius: {rs}px;
}}
QFrame#Divider {{ background: {theme.LINE}; border: none; }}

QFrame#NavButton {{
    background: transparent; border-radius: {rs}px; border: 1px solid transparent;
    border-left-width: 3px;
}}
QFrame#NavButton:hover {{ background: {theme.SURFACE_2}; }}
QFrame#NavButton[active="true"] {{
    background: {theme.mix(theme.SURFACE_2, a, 0.12)};
    border: 1px solid {theme.mix(theme.LINE, a, 0.22)};
    border-left: 3px solid {a};
}}
QFrame#NavButton:focus {{ border-color: {a}; }}

QLabel {{ background: transparent; }}

QScrollArea {{ background: transparent; border: none; }}
QScrollBar:vertical {{ background: transparent; width: 9px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {theme.LINE_HI}; border-radius: 5px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: {a}; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {theme.LINE_HI}; border-radius: 5px; min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

QTableWidget {{
    background: transparent;
    alternate-background-color: {theme.SURFACE_2};
    border: none;
    gridline-color: transparent;
    selection-background-color: {theme.rgba(a, 0.22)};
    selection-color: {theme.TXT};
}}
QTableWidget::item {{ padding: {theme.scaled(4)}px {theme.scaled(8)}px; border: none; }}
QHeaderView::section {{
    background: {theme.SURFACE};
    color: {theme.FAINT};
    border: none;
    border-bottom: 1px solid {theme.LINE};
    padding: {theme.scaled(6)}px {theme.scaled(8)}px;
    font-size: {theme.scaled(11)}px;
    font-weight: 700;
}}
QTableCornerButton::section {{ background: {theme.SURFACE}; border: none; }}

QDialog, QWidget#SettingsRoot {{ background: {theme.BG}; }}

QPushButton {{
    background: {theme.SURFACE_3};
    color: {theme.TXT};
    border: 1px solid {theme.LINE_HI};
    border-radius: {rs}px;
    padding: {theme.scaled(7)}px {theme.scaled(16)}px;
    font-size: {text_size}px;
}}
QPushButton:hover {{ background: {theme.LINE_HI}; border-color: {theme.FAINT}; }}
QPushButton:pressed {{ background: {theme.SURFACE}; }}
QPushButton:focus {{ border-color: {a}; }}
QPushButton:disabled {{ color: {theme.FAINT}; background: {theme.SURFACE}; }}
QPushButton#Accent {{ background: {a}; color: {theme.BG}; font-weight: 700; border: 1px solid {a}; }}
QPushButton#Accent:hover {{ background: {theme.mix(a, "#FFFFFF", 0.15)}; }}
QPushButton#Accent:focus {{ border-color: {theme.TXT}; }}
QPushButton#Accent:disabled {{ background: {theme.SURFACE_2}; color: {theme.FAINT}; border-color: {theme.LINE}; }}
QPushButton#Danger {{
    background: {theme.rgba(theme.BAD, 0.16)}; color: {theme.BAD};
    border: 1px solid {theme.rgba(theme.BAD, 0.4)};
}}

/* Duas pistas de estado, nao uma. Numa grade de vinte opcoes em tema escuro,
   quadradinho cheio contra quadradinho vazio some; os dois viram "um quadrado".
   O texto apagado quando desmarcado da' a leitura de relance, e o preenchimento
   confirma de perto. */
QCheckBox, QRadioButton {{
    color: {theme.MUTE}; font-size: {text_size}px; spacing: {theme.scaled(8)}px; background: transparent;
}}
QCheckBox:checked, QRadioButton:checked {{ color: {theme.TXT}; }}
QCheckBox::indicator, QRadioButton::indicator {{
    width: {theme.scaled(16)}px; height: {theme.scaled(16)}px;
}}
QCheckBox::indicator {{
    border: 2px solid {theme.LINE_HI}; border-radius: 4px; background: transparent;
}}
QCheckBox::indicator:checked {{ background: {a}; border-color: {a}; {_imagem(check)} }}
QCheckBox::indicator:disabled {{ border-color: {theme.LINE}; background: {theme.SURFACE}; }}
QCheckBox::indicator:checked:disabled {{
    border-color: {theme.LINE_HI}; background: {theme.LINE_HI}; {_imagem(check)}
}}
QCheckBox::indicator:hover {{ border-color: {a}; }}
QCheckBox:focus, QRadioButton:focus {{ color: {a}; }}
QRadioButton::indicator {{
    border: 1px solid {theme.LINE_HI}; border-radius: 8px; background: {theme.SURFACE};
}}
QRadioButton::indicator:checked {{ background: {a}; border: 4px solid {theme.SURFACE}; }}

QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox {{
    background: {theme.SURFACE};
    border: 1px solid {theme.LINE_HI};
    border-radius: {rx}px;
    padding: {theme.scaled(6)}px {theme.scaled(9)}px;
    color: {theme.TXT};
    font-size: {text_size}px;
    min-height: {theme.scaled(16)}px;
}}
QComboBox:hover, QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover {{ border-color: {theme.FAINT}; }}
QComboBox:focus, QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {{ border-color: {a}; }}
/* Desligado tem de parecer desligado: com a mesma cara do ativo, a TV apagada
   mostrava resolucao e taxa prontas para aplicar, e nada respondia ao clique. */
QComboBox:disabled, QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {{
    color: {theme.FAINT}; background: {theme.BG_SUNKEN}; border-color: {theme.LINE};
}}
QComboBox::drop-down {{ border: none; width: 22px; }}
/* A seta some quando o drop-down ganha estilo sem ela, e o seletor passa por
   campo de texto: ninguem descobre que da' para trocar a resolucao ou o
   servidor. */
QComboBox::down-arrow {{ {_imagem(baixo)} width: 10px; height: 10px; }}
QComboBox::down-arrow:disabled {{ {_imagem(baixo_off)} }}
QSpinBox::up-button, QSpinBox::down-button {{
    background: transparent; border: none; width: 18px;
}}
QSpinBox::up-arrow {{ {_imagem(cima)} width: 9px; height: 9px; }}
QSpinBox::down-arrow {{ {_imagem(baixo)} width: 9px; height: 9px; }}
QPlainTextEdit {{
    background: {theme.BG_SUNKEN}; color: {theme.TXT};
    border: 1px solid {theme.LINE}; border-radius: {rx}px;
    selection-background-color: {theme.rgba(a, 0.35)};
}}
QComboBox QAbstractItemView {{
    background: {theme.SURFACE_2};
    border: 1px solid {theme.LINE_HI};
    border-radius: {rx}px;
    selection-background-color: {a};
    selection-color: {theme.BG};
    padding: 4px;
}}

QSlider::groove:horizontal {{ height: 4px; background: {theme.LINE}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {a}; border-radius: 2px; }}
QSlider::handle:horizontal {{
    background: {theme.TXT}; width: 14px; height: 14px; margin: -6px 0; border-radius: 7px;
}}

QTabWidget::pane {{ border: none; background: transparent; }}
QTabBar::tab {{
    background: transparent; color: {theme.MUTE};
    padding: {theme.scaled(9)}px {theme.scaled(18)}px;
    border-bottom: 2px solid transparent; font-size: {text_size}px;
}}
QTabBar::tab:selected {{ color: {theme.TXT}; border-bottom: 2px solid {a}; }}
QTabBar::tab:hover {{ color: {theme.TXT}; }}

QMenu {{
    background: {theme.SURFACE_2}; border: 1px solid {theme.LINE_HI};
    border-radius: {rs}px; padding: 5px;
}}
QMenu::item {{ padding: 7px 24px; border-radius: {rx}px; color: {theme.TXT}; }}
QMenu::item:selected {{ background: {theme.rgba(a, 0.22)}; }}
QMenu::separator {{ height: 1px; background: {theme.LINE}; margin: 5px 8px; }}

QToolTip {{
    background: {theme.SURFACE_3}; color: {theme.TXT};
    border: 1px solid {theme.LINE_HI}; border-radius: {rx}px; padding: 5px 9px;
}}

QProgressBar {{
    background: {theme.LINE}; border: none; border-radius: 4px;
    height: 8px; text-align: center; color: transparent;
}}
QProgressBar::chunk {{ background: {a}; border-radius: 4px; }}
"""
