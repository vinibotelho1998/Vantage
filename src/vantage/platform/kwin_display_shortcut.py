"""Atalho global do Plasma para devolver os monitores à configuração de mesa."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, Slot
from PySide6.QtDBus import QDBusConnection

from .. import log, paths
from . import kwin

_log = log.get("kwin.telas")
SERVICE = "org.vantage.Displays"
OBJECT = "/Displays"
SCRIPT = "vantage-voltar-para-mesa"
KEY = "Meta+Ctrl+Shift+T"


class DisplayShortcut(QObject):
    def __init__(self, restore: Callable[[], None]) -> None:
        super().__init__()
        self._restore = restore
        self._registered = False

    @Slot()
    def restoreDesktop(self) -> None:
        self._restore()

    @Slot(bool)
    def shortcutRegistered(self, registered: bool) -> None:
        if not registered:
            _log.warning("O KWin não registrou o atalho global de recuperação das telas.")

    def _script(self) -> Path:
        script = paths.data_dir() / "kwin-voltar-para-mesa.js"
        script.write_text(
            f'var ok = registerShortcut("VantageRestoreDesktop", "Vantage: Voltar para a mesa", "{KEY}", function () {{\n'
            f'    callDBus("{SERVICE}", "{OBJECT}", "{SERVICE}", "restoreDesktop");\n'
            '});\n'
            f'callDBus("{SERVICE}", "{OBJECT}", "{SERVICE}", "shortcutRegistered", ok);\n',
            encoding="utf-8",
        )
        return script

    def start(self) -> bool:
        bus = QDBusConnection.sessionBus()
        if not bus.registerService(SERVICE):
            return False
        if not bus.registerObject(OBJECT, SERVICE, self, QDBusConnection.RegisterOption.ExportAllSlots):
            bus.unregisterService(SERVICE)
            return False
        self._registered = True
        try:
            script = self._script()
            kwin._chamar_dbus("/Scripting", "org.kde.kwin.Scripting", "unloadScript", SCRIPT)
            ident = kwin._chamar_dbus("/Scripting", "org.kde.kwin.Scripting", "loadScript", str(script), SCRIPT)
            if type(ident) is int and ident >= 0:
                if kwin._chamar_dbus(f"/Scripting/Script{ident}", "org.kde.kwin.Script", "run"):
                    return True
        except OSError as exc:
            _log.warning("Não consegui iniciar o atalho de recuperação das telas: %s", exc)
        self.stop()
        return False

    def stop(self) -> None:
        if self._registered:
            kwin._chamar_dbus("/Scripting", "org.kde.kwin.Scripting", "unloadScript", SCRIPT)
            bus = QDBusConnection.sessionBus()
            bus.unregisterObject(OBJECT)
            bus.unregisterService(SERVICE)
            self._registered = False
