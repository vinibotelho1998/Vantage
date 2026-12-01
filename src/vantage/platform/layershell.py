"""Acesso ao layer-shell do KDE (LayerShellQt) a partir do PySide6.

O `LayerShellQt::Window` e' um QObject com propriedades Qt; so' o `get(QWindow*)`
precisa de chamada direta na biblioteca, e esse e' um ponteiro de ida e outro de volta.
O resto se configura por `setProperty`, sem precisar de binding C++.
"""
from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path

from .. import log

_log = log.get("layershell")

_BIBLIOTECA = "libLayerShellQtInterface.so.6"
_GET = "_ZN12LayerShellQt6Window3getEP7QWindow"
INTEGRACAO = "layer-shell"
CAMADA_OVERLAY = 3
SEM_TECLADO = 0


def _funcao_get():
    lib = ctypes.CDLL(_BIBLIOTECA)
    get = getattr(lib, _GET)
    get.restype = ctypes.c_void_p
    get.argtypes = [ctypes.c_void_p]
    return get


def _plugin_existe() -> bool:
    from PySide6.QtCore import QLibraryInfo
    pasta = Path(QLibraryInfo.path(QLibraryInfo.LibraryPath.PluginsPath))
    return (pasta / "wayland-shell-integration" / "liblayer-shell.so").exists()


def disponivel() -> bool:
    """True numa sessao Wayland com o LayerShellQt instalado e do mesmo Qt do app."""
    if not sys.platform.startswith("linux"):
        return False
    if (os.environ.get("XDG_SESSION_TYPE") or "").lower() != "wayland":
        return False
    try:
        from PySide6.QtGui import QGuiApplication
        if QGuiApplication.platformName() != "wayland":
            return False
        if not _plugin_existe():
            return False
        _funcao_get()
    except (OSError, AttributeError, ImportError):
        return False
    return True


def janela(qwindow):
    """O objeto de configuracao do layer-shell para um QWindow, ou None."""
    import shiboken6
    from PySide6.QtCore import QObject

    try:
        ponteiro = shiboken6.getCppPointer(qwindow)[0]
        bruto = _funcao_get()(ponteiro)
    except (OSError, AttributeError, TypeError):
        return None
    return shiboken6.wrapInstance(bruto, QObject) if bruto else None
