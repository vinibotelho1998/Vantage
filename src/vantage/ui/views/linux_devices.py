"""Telas do compositor e controles do kernel."""

from functools import partial
import shutil
import subprocess

from PySide6.QtCore import QSignalBlocker, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QCheckBox, QComboBox, QGridLayout, QHBoxLayout, QProgressBar,
                               QPushButton, QVBoxLayout)

from ... import theme
from ...platform import kscreen as D
from ...platform import linux_audio, linux_gamepad
from ..components import Card, label
from ..confirm import confirm_or_revert
from ..display_map import ArrangeCanvas
from .base import View, scroll_page


def listar_controles(raiz="/sys/class/input"):
    return [device.name for device in linux_gamepad.list_gamepads(raiz)]


class DisplaysView(View):
    key, title, glyph = "displays", "Telas", "▣"
    subtitle = "Disposição dos monitores e tela para jogar"

    def __init__(self, app):
        super().__init__(app)
        self._outputs = {}
        self._controllable = False
        self._changing = False

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        page, layout = scroll_page()
        root.addWidget(page)

        toolbar = QHBoxLayout()
        self.status = label("", 9, color=theme.MUTE)
        self.status.setWordWrap(True)
        toolbar.addWidget(self.status, 1)
        refresh = QPushButton("Atualizar")
        refresh.clicked.connect(self.reload)
        toolbar.addWidget(refresh)
        commands = (("kcmshell6", "kcm_kscreen"), ("gnome-control-center", "display"),
                    ("xfce4-display-settings",))
        command = next((args for args in commands if shutil.which(args[0])), None)
        if command:
            button = QPushButton("Configurações do sistema")
            button.clicked.connect(partial(self._open_system_settings, command))
            toolbar.addWidget(button)
        layout.addLayout(toolbar)

        self._arrangement = Card("Disposição das telas", theme.FPS)
        self.canvas = ArrangeCanvas(normalize_primary=False)
        self.canvas.setMinimumHeight(theme.scaled(190))
        self.canvas.setAccessibleName("Mapa dos monitores conectados")
        self.canvas.selected.connect(self._select)
        self.canvas.moved.connect(self._arrangement_changed)
        self._arrangement.add(self.canvas)
        arrangement_actions = QHBoxLayout()
        self._map_help = label("", 8.5, color=theme.MUTE)
        self._map_help.setWordWrap(True)
        arrangement_actions.addWidget(self._map_help, 1)
        self._reset = QPushButton("Descartar")
        self._reset.clicked.connect(self.reload)
        self._apply_positions = QPushButton("Aplicar posições")
        self._apply_positions.setObjectName("Accent")
        self._apply_positions.clicked.connect(self._apply_arrangement)
        arrangement_actions.addWidget(self._reset)
        arrangement_actions.addWidget(self._apply_positions)
        self._arrangement.add_layout(arrangement_actions)
        layout.addWidget(self._arrangement)

        gaming = Card("Tela para jogar", theme.OK)
        self._game_target = QComboBox()
        self._game_target.setAccessibleName("Tela padrão para os jogos")
        self._game_target.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._game_target.setMinimumContentsLength(16)
        self._game_target.currentIndexChanged.connect(self._save_game_target)
        gaming.add(self._game_target)
        game_mode_row = QHBoxLayout()
        game_mode_row.addWidget(label("Modo ao jogar", 8.5, color=theme.MUTE))
        self._game_mode = QComboBox()
        self._game_mode.setAccessibleName("Resolução e frequência temporárias ao jogar")
        self._game_mode.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._game_mode.setMinimumContentsLength(18)
        self._game_mode.currentIndexChanged.connect(self._save_game_mode)
        game_mode_row.addWidget(self._game_mode, 1)
        gaming.add_layout(game_mode_row)
        self._game_only = QCheckBox("Usar só a tela de jogo")
        self._game_only.setToolTip("Desliga temporariamente os monitores da mesa e "
                                  "restaura a disposição quando o jogo termina.")
        self._game_only.toggled.connect(self._save_game_only)
        gaming.add(self._game_only)
        self._game_audio = QCheckBox("Enviar só o áudio do jogo à TV (HDMI)")
        self._game_audio.setToolTip("Envia os sons do jogo à tela escolhida quando o HDMI "
                                    "está disponível. O chat continua na saída atual.")
        self._game_audio.toggled.connect(self._save_game_audio)
        gaming.add(self._game_audio)
        self._game_help = label("", 8.5, color=theme.MUTE)
        self._game_help.setWordWrap(True)
        recovery = QHBoxLayout()
        recovery.addWidget(self._game_help, 1)
        self._return_to_desktop = QPushButton("Voltar para a mesa")
        self._return_to_desktop.setToolTip("Restaura a disposição anterior das telas. "
                                           "Atalho do KDE: Super + Ctrl + Shift + T.")
        if return_to_desktop := getattr(app, "return_to_linux_desktop", None):
            self._return_to_desktop.clicked.connect(return_to_desktop)
        recovery.addWidget(self._return_to_desktop)
        gaming.add_layout(recovery)
        layout.addWidget(gaming)

        settings = Card("Tela selecionada", theme.RAM)
        screen_row = QHBoxLayout()
        self._screen = QComboBox()
        self._screen.setAccessibleName("Selecionar monitor")
        self._screen.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._screen.setMinimumContentsLength(16)
        self._screen.currentIndexChanged.connect(self._show_selected)
        screen_row.addWidget(self._screen, 1)
        self._primary = QPushButton("Tornar principal")
        self._primary.ensurePolished()
        self._primary.setMinimumWidth(self._primary.fontMetrics().horizontalAdvance("Tornar principal") + 34)
        self._primary.clicked.connect(self._set_primary)
        screen_row.addWidget(self._primary)
        self._power = QPushButton()
        self._power.clicked.connect(self._toggle_output)
        screen_row.addWidget(self._power)
        settings.add_layout(screen_row)
        mode_row = QHBoxLayout()
        mode_label = label("Resolução e frequência", 8.5, color=theme.MUTE)
        self._mode = QComboBox()
        self._mode.setAccessibleName("Resolução e frequência")
        self._mode.currentIndexChanged.connect(self._mode_changed)
        self._apply_mode = QPushButton("Aplicar modo")
        self._apply_mode.clicked.connect(self._set_mode)
        mode_row.addWidget(mode_label)
        mode_row.addWidget(self._mode, 1)
        mode_row.addWidget(self._apply_mode)
        settings.add_layout(mode_row)
        transform_row = QHBoxLayout()
        self._scale = QComboBox()
        self._scale.setAccessibleName("Escala da interface")
        self._scale.currentIndexChanged.connect(self._transform_changed)
        self._rotation = QComboBox()
        self._rotation.setAccessibleName("Orientação")
        self._rotation.currentIndexChanged.connect(self._transform_changed)
        self._apply_transform = QPushButton("Aplicar")
        self._apply_transform.clicked.connect(self._set_transform)
        transform_row.addWidget(label("Escala", 8.5, color=theme.MUTE))
        transform_row.addWidget(self._scale, 1)
        transform_row.addWidget(label("Orientação", 8.5, color=theme.MUTE))
        transform_row.addWidget(self._rotation, 2)
        transform_row.addWidget(self._apply_transform)
        settings.add_layout(transform_row)
        layout.addWidget(settings)
        layout.addStretch()

        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.timeout.connect(self.reload)
        qt = QGuiApplication.instance()
        qt.screenAdded.connect(self._on_screens_changed)
        qt.screenRemoved.connect(self._on_screens_changed)
        qt.primaryScreenChanged.connect(self._on_screens_changed)
        self._show_selected()
        self._fill_game_target()

    def _on_screens_changed(self, _screen):
        if not self._changing and self.isVisible():
            self._refresh_timer.start(200)

    def reload(self):
        selected = self._screen.currentData()
        self._controllable = D.available()
        if self._controllable:
            try:
                outputs = D.list_displays()
            except RuntimeError as error:
                self._status(str(error), theme.WARN)
                self._controllable = False
            else:
                self._controllable = bool(outputs)
        if not self._controllable:
            outputs = self._qt_outputs()
        self._outputs = {output.monitor_id: output for output in outputs}
        active = sum(output.active for output in outputs)
        self._arrangement.set_hint(f"{active} ativa{'s' if active != 1 else ''} de {len(outputs)}")
        self.canvas.draggable = self._controllable and active > 1
        self.canvas.load(outputs)
        self._map_help.setText("Clique para selecionar. Arraste as telas ligadas para ajustar."
                               if self.canvas.draggable else "Clique em uma tela para ver os detalhes.")
        if not self._controllable:
            self._map_help.setText("Use as configurações do sistema para alterar as telas.")
        self._arrangement_changed()
        with QSignalBlocker(self._screen):
            self._screen.clear()
            for output in outputs:
                self._screen.addItem(self._output_label(output), output.monitor_id)
            index = self._screen.findData(selected)
            if index < 0:
                index = self._screen.findData(self.canvas.primary)
            self._screen.setCurrentIndex(max(0, index))
        self._show_selected()
        self._fill_game_target()

    on_activate = reload

    def on_system(self, _data):
        pending = getattr(self.app, "linux_display_restore_pending", lambda: False)
        self._return_to_desktop.setEnabled(pending())

    @staticmethod
    def _qt_outputs():
        outputs = []
        for index, screen in enumerate(QGuiApplication.screens(), 1):
            name = screen.name() or f"Tela {index}"
            geometry = screen.geometry()
            size = geometry.size() * screen.devicePixelRatio()
            outputs.append(D.Display(
                name=name, device=name, monitor_id=name,
                mode=D.Mode(size.width(), size.height(), screen.refreshRate()), modes=(), active=True,
                primary=screen == QGuiApplication.primaryScreen(),
                position=(geometry.x(), geometry.y()), logical_size=(geometry.width(), geometry.height()),
                rotation=0, native=None, scale=screen.devicePixelRatio(), priority=0, id=index,
            ))
        return outputs

    @staticmethod
    def _output_label(output):
        name = output.name
        if name != output.device:
            name = f"{name} · {output.device}"
        if output.primary:
            return f"{name} · principal"
        if not output.active:
            return f"{name} · desligada"
        return name

    def _select(self, monitor_id):
        index = self._screen.findData(monitor_id)
        if index >= 0:
            self._screen.setCurrentIndex(index)

    def _show_selected(self):
        selected = self._screen.currentData()
        self.canvas.selection = selected or ""
        self.canvas.update()
        output = self._outputs.get(selected)
        active = bool(output and output.active)
        has_other_screen = any(other.active and other is not output for other in self._outputs.values())
        can_change = self._controllable and output is not None
        self._power.setText("Desligar tela" if active else "Ligar tela")
        self._power.setEnabled(can_change and output.can_disable and (not active or has_other_screen))
        self._power.setToolTip("É preciso manter pelo menos uma tela ligada."
                               if can_change and active and not has_other_screen else "")
        self._primary.setText("Tela principal" if output and output.primary else "Tornar principal")
        self._primary.setEnabled(can_change and active and not output.primary and not output.mirror)

        with QSignalBlocker(self._mode):
            self._mode.clear()
            if active:
                current = output.mode
                modes = output.modes or ((current,) if current else ())
                for mode in modes:
                    self._mode.addItem(mode.label, mode)
                if current:
                    for index, mode in enumerate(modes):
                        if mode == current:
                            self._mode.setCurrentIndex(index)
                            break
            if not self._mode.count():
                self._mode.addItem("—")
        self._mode.setEnabled(can_change and active and bool(output.modes))
        self._mode_changed()
        with QSignalBlocker(self._scale), QSignalBlocker(self._rotation):
            self._scale.clear()
            self._rotation.clear()
            if active:
                for scale in sorted({1, 1.25, 1.5, 1.75, 2, 2.25, 2.5, 2.75, 3, output.scale}):
                    self._scale.addItem(f"{scale:.0%}", scale)
                self._scale.setCurrentIndex(self._scale.findData(output.scale))
                for name, degrees in (("Paisagem", 0), ("Retrato à esquerda", 90),
                                      ("Paisagem invertida", 180), ("Retrato à direita", 270)):
                    self._rotation.addItem(name, degrees)
                if output.flipped:
                    self._rotation.addItem("Espelhada", output.flipped)
                self._rotation.setCurrentIndex(self._rotation.findData(output.flipped or output.rotation))
            else:
                self._scale.addItem("—")
                self._rotation.addItem("—")
        self._scale.setEnabled(can_change and active)
        self._rotation.setEnabled(can_change and active)
        self._transform_changed()

    def _transform_changed(self):
        output = self._outputs.get(self._screen.currentData())
        changed = output and (self._scale.currentData() != output.scale
                              or self._rotation.currentData() != (output.flipped or output.rotation))
        self._apply_transform.setEnabled(self._scale.isEnabled() and bool(changed))

    def _set_transform(self):
        output = self._outputs.get(self._screen.currentData())
        if not output or not self._apply_transform.isEnabled():
            return
        desired = {"monitor_id": output.monitor_id, "scale": self._scale.currentData(),
                   "rotation": self._rotation.currentData()}
        self._apply_change(f"Apresentação de {output.name} atualizada", D.apply_profile, [desired])

    def _fill_game_target(self):
        target = self.cfg.linux_game_display
        with (QSignalBlocker(self._game_target), QSignalBlocker(self._game_only),
              QSignalBlocker(self._game_audio)):
            self._game_target.clear()
            self._game_target.addItem("Usar a tela atual", "")
            for output in self._outputs.values():
                self._game_target.addItem(self._output_label(output), output.monitor_id)
            if target and self._game_target.findData(target) < 0:
                self._game_target.addItem("Tela escolhida · desconectada", target)
            self._game_target.setCurrentIndex(self._game_target.findData(target))
            self._game_only.setChecked(self.cfg.linux_game_display_only)
            self._game_audio.setChecked(getattr(self.cfg, "linux_game_audio", False))
        self._game_target.setEnabled(self._controllable)
        self._sync_game_target()

    def _sync_game_target(self):
        target = self.cfg.linux_game_display
        output = self._outputs.get(target)
        saved_mode = getattr(self.cfg, "linux_game_display_mode", [])
        with QSignalBlocker(self._game_mode):
            self._game_mode.clear()
            self._game_mode.addItem("Usar o modo do KDE", [])
            if output:
                for mode in dict.fromkeys(candidate.as_key() for candidate in output.modes):
                    self._game_mode.addItem(D.Mode(*mode).label, list(mode))
            index = self._game_mode.findData(saved_mode)
            if index < 0:
                self._game_mode.addItem(f"{D.Mode(*saved_mode).label} · indisponível", saved_mode)
                index = self._game_mode.count() - 1
            self._game_mode.setCurrentIndex(index)
        self._game_mode.setEnabled(self._controllable and bool(output and output.modes))
        self._game_only.setEnabled(self._controllable and bool(target))
        self._game_audio.setEnabled(self._controllable and target in self._outputs
                                    and linux_audio.available())
        restore_pending = getattr(self.app, "linux_display_restore_pending", lambda: False)
        self._return_to_desktop.setEnabled(restore_pending())
        self.canvas.game_display = target
        self.canvas.update()
        if not self._controllable:
            message = "A troca automática de tela precisa do KDE Plasma e do KScreen."
        elif target:
            message = ("Ao clicar em Jogar, o Vantage liga esta tela se preciso. "
                       "Ao fechar o jogo, restaura a disposição anterior.")
        else:
            message = "Escolha a tela padrão para abrir jogos pelo Vantage."
        self._game_help.setText(message)

    def _save_game_target(self):
        target = self._game_target.currentData() or ""
        if self.cfg.linux_game_display == target:
            return
        self.cfg.linux_game_display = target
        self.cfg.linux_game_display_mode = []
        self.cfg.save()
        self._sync_game_target()

    def _save_game_mode(self):
        self.cfg.linux_game_display_mode = self._game_mode.currentData() or []
        self.cfg.save()

    def _save_game_only(self, checked):
        self.cfg.linux_game_display_only = checked
        self.cfg.save()

    def _save_game_audio(self, checked):
        self.cfg.linux_game_audio = checked
        self.cfg.save()

    def _arrangement_changed(self):
        positions = self.canvas.positions()
        dirty = self.canvas.draggable and any(
            position != self._outputs[key].position for key, position in positions.items()
        )
        self._reset.setVisible(dirty)
        self._apply_positions.setVisible(dirty)

    def _apply_arrangement(self):
        self._apply_change("Posições das telas atualizadas", D.set_positions, self.canvas.positions())

    def _mode_changed(self):
        output = self._outputs.get(self._screen.currentData())
        mode = self._mode.currentData()
        self._apply_mode.setEnabled(self._mode.isEnabled() and mode is not None and mode != output.mode)

    def _set_mode(self):
        output = self._outputs.get(self._screen.currentData())
        mode = self._mode.currentData()
        if output and mode is not None:
            self._apply_change(f"Modo de {output.name} atualizado", D.set_mode, output.device, mode)

    def _set_primary(self):
        output = self._outputs.get(self._screen.currentData())
        if output:
            self._apply_change(f"{output.name} definida como tela principal", D.set_primary, output.device)

    def _toggle_output(self):
        output = self._outputs.get(self._screen.currentData())
        if output:
            state = "desligada" if output.active else "ligada"
            self._apply_change(f"{output.name} {state}", D.set_enabled, output.device, not output.active)

    def _apply_change(self, description, change, *args):
        if not self._controllable or self._changing:
            return
        self._changing = True
        self._refresh_timer.stop()
        try:
            before = D.snapshot()
            ok, error = change(*args)
            if not ok:
                self._status(error, theme.BAD)
                return

            restore_error = ""

            def restore():
                nonlocal restore_error
                success, failure = D.apply_profile(before)
                if not success:
                    restore_error = failure

            seconds = int(self.cfg.display_confirm_seconds or 0)
            kept = confirm_or_revert(description, seconds, restore, self.window())
            if restore_error:
                self._status(f"Falha ao restaurar as telas. {restore_error}", theme.BAD)
            elif kept:
                self._status(description, theme.OK)
            else:
                self._status("Disposição anterior restaurada.", theme.WARN)
        except RuntimeError as error:
            self._status(str(error), theme.BAD)
        finally:
            self._changing = False
            self.reload()

    def _status(self, text, color):
        self.status.setText(text)
        self.status.setStyleSheet(f"background: transparent; color: {color};")

    def _open_system_settings(self, command):
        try:
            subprocess.Popen(command)
        except OSError as error:
            self._status(f"Falha ao abrir as configurações. {error}", theme.BAD)


class GamepadView(View):
    key, title, glyph = "gamepad", "Controle", "✥"
    subtitle = "Conexão e teste de botões e eixos"

    def __init__(self, app):
        super().__init__(app)
        self._devices = []
        self._reader = None
        self._axes = {}
        self._buttons = {}
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        page, layout = scroll_page()
        root.addWidget(page)

        connection = Card("Controle conectado", theme.OK)
        self._select_device = QComboBox()
        self._select_device.setAccessibleName("Controle para testar")
        self._select_device.currentIndexChanged.connect(self._connect_device)
        connection.add(self._select_device)
        self.state = label("", 9, color=theme.MUTE)
        self.state.setWordWrap(True)
        connection.add(self.state)
        layout.addWidget(connection)

        self._axes_card = Card("Eixos", theme.CPU)
        self._axes_grid = QGridLayout()
        self._axes_grid.setColumnStretch(1, 1)
        self._axes_card.add_layout(self._axes_grid)
        layout.addWidget(self._axes_card)
        self._buttons_card = Card("Botões", theme.GPU)
        self._buttons_grid = QGridLayout()
        self._buttons_card.add_layout(self._buttons_grid)
        layout.addWidget(self._buttons_card)
        layout.addStretch(1)
        self._axes_card.hide()
        self._buttons_card.hide()

        self._scan = QTimer(self, interval=1500)
        self._scan.timeout.connect(self._reload_devices)
        self._input = QTimer(self, interval=40)
        self._input.timeout.connect(self._read_device)

    def showEvent(self, event):
        super().showEvent(event)
        self._reload_devices()
        self._scan.start()

    def hideEvent(self, event):
        self._scan.stop()
        self._close_device()
        super().hideEvent(event)

    def _reload_devices(self):
        devices = linux_gamepad.list_gamepads()
        if devices != self._devices or not self._select_device.count():
            previous = self._select_device.currentData()
            self._devices = devices
            with QSignalBlocker(self._select_device):
                self._select_device.clear()
                for device in devices:
                    self._select_device.addItem(f"{device.name} · {device.transport}", device)
                index = next((i for i, device in enumerate(devices)
                              if previous and device.path == previous.path), 0)
                self._select_device.setCurrentIndex(index)
            self._select_device.setEnabled(bool(devices))
            if self._select_device.currentData() != previous:
                self._close_device()
        if self._reader is None:
            self._connect_device()

    def _connect_device(self):
        self._close_device()
        device = self._select_device.currentData()
        if device is None:
            self.state.setText("Nenhum controle detectado. Conecte por USB ou Bluetooth.")
            return
        try:
            self._reader = linux_gamepad.GamepadReader(device.path)
        except PermissionError:
            self.state.setText(f"O Linux detectou o controle. O acesso a {device.path.name} está bloqueado.")
        except OSError:
            self.state.setText("Aguardando o controle responder…")
        else:
            self.state.setText("Mova os eixos e pressione os botões para testar.")
            self._read_device()
            if self._reader is not None:
                self._input.start()

    def _close_device(self):
        self._input.stop()
        if self._reader is not None:
            self._reader.close()
            self._reader = None
        for grid, widgets, card in ((self._axes_grid, self._axes, self._axes_card),
                                    (self._buttons_grid, self._buttons, self._buttons_card)):
            while grid.count():
                grid.takeAt(0).widget().deleteLater()
            widgets.clear()
            card.hide()

    def _read_device(self):
        if self._reader is None:
            return
        try:
            self._reader.poll()
        except OSError:
            self._close_device()
            self.state.setText("Controle desconectado. Aguardando reconexão…")
            return
        for number, value in sorted(self._reader.axes.items()):
            if number not in self._axes:
                name = f"Eixo {number + 1}"
                row = len(self._axes)
                bar = QProgressBar()
                bar.setRange(-100, 100)
                bar.setAccessibleName(name)
                self._axes_grid.addWidget(label(name, 9), row, 0)
                self._axes_grid.addWidget(bar, row, 1)
                self._axes[number] = bar
            bar = self._axes[number]
            if bar.value() != value:
                bar.setValue(value)
                bar.setFormat(f"{value:+d}" if value else "0")
        for number, pressed in sorted(self._reader.buttons.items()):
            if number not in self._buttons:
                badge = label("", 9)
                row, column = divmod(len(self._buttons), 4)
                self._buttons_grid.addWidget(badge, row, column)
                self._buttons[number] = badge
            badge = self._buttons[number]
            caption = f"●  {number + 1}" if pressed else f"○  {number + 1}"
            if badge.text() != caption:
                badge.setText(caption)
                badge.setAccessibleName(f"Botão {number + 1} {'pressionado' if pressed else 'solto'}")
                badge.setStyleSheet(f"color: {theme.OK if pressed else theme.MUTE};")
        self._axes_card.setVisible(bool(self._axes))
        self._buttons_card.setVisible(bool(self._buttons))
