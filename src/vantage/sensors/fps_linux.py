"""Leitura dos quadros que o layer Vulkan do Vantage grava no Linux.

Cada processo Vulkan grava um anel de (instante, swapchain) em
`/dev/shm/vantage-frames-<uid>/*.frames`. Aqui so' se le' esse anel por mmap e
se converte em amostras do mesmo formato que o PresentMon alimenta no Windows, entao
toda a estatistica (1% low, frametime, grafico) e' a mesma.
"""
from __future__ import annotations

import mmap
import os
import struct
import time
from pathlib import Path

from .. import log

_log = log.get("fps.linux")

MAGIA = b"VNTGFPS1"
TAM_CABECALHO = 64
TAM_REGISTRO = 16
_CABECALHO = struct.Struct("<8sIIIIQ32s")
_CABECALHO_IDENTIDADE = struct.Struct("<8sIIIIQQ24s")
_REGISTRO = struct.Struct("<QQ")
NAN = float("nan")
HISTORICO_NA_PRIMEIRA_LEITURA = 600
"""Quadros aproveitados quando o app abre com o jogo ja' rodando."""

SEM_QUADROS_ATE_APAGAR_S = 15.0
"""Processo que nao existe no sistema e parou de gerar quadros ha' tanto tempo morreu."""

IGNORADOS = frozenset({
    "chrome", "chromium", "firefox", "brave", "vivaldi", "opera", "plasmashell", "kwin_wayland",
    "kwin_x11", "steamwebhelper", "electron", "code", "slack", "discord", "spotify", "telegram-desktop",
    "obs", "konsole", "warp-terminal", "python", "python3", "loom", "vantage",
})
"""Quem apresenta quadros mas nunca e' o jogo (a versao Linux da lista do PresentMon)."""


class _Anel:
    """Um arquivo de quadros aberto: guarda onde a leitura parou."""

    def __init__(self, caminho: Path, pid: int) -> None:
        self.caminho = caminho
        self.pid = pid
        self._arquivo = open(caminho, "rb")
        self._mapa = None
        try:
            self._mapa = mmap.mmap(self._arquivo.fileno(), 0, access=mmap.ACCESS_READ)
            magia, versao, pid_gravado, self.capacidade, namespace, cabeca, nome = _CABECALHO.unpack_from(self._mapa, 0)
            self.inicio = 0
            self.versao = versao
            self.namespace = 0
            if versao == 2:
                self.inicio, nome = _CABECALHO_IDENTIDADE.unpack_from(self._mapa, 0)[-2:]
                self.namespace = namespace
            if (magia != MAGIA or versao not in (1, 2) or pid_gravado != pid
                    or not 0 < self.capacidade <= 1 << 20
                    or len(self._mapa) < TAM_CABECALHO + self.capacidade * TAM_REGISTRO):
                raise ValueError("arquivo de quadros invalido")
            # Associações não verificadas são separadas dos PIDs do host.
            self.pid_host = pid if versao == 1 else 0
            self.pid_temporario = -os.fstat(self._arquivo.fileno()).st_ino
            self.tentar_pid_em = 0.0
        except (OSError, ValueError, struct.error):
            self.fechar()
            raise ValueError("arquivo de quadros invalido") from None
        self.nome = nome.split(b"\0", 1)[0].decode("utf-8", "replace").strip()
        self.lido = max(0, cabeca - HISTORICO_NA_PRIMEIRA_LEITURA)
        self.anterior: dict[int, int] = {}
        self.avancou_em = time.monotonic()
        """Ultima vez que chegou quadro novo."""

    def novos(self, ler_quadros: bool = True) -> list[tuple[int, int]]:
        cabeca = struct.unpack_from("<Q", self._mapa, 24)[0]
        if cabeca <= self.lido:
            return []
        inicio = max(self.lido, cabeca - self.capacidade + 1)   # ficou para tras: pula o que foi sobrescrito
        self.lido = cabeca
        self.avancou_em = time.monotonic()
        saida = []
        if ler_quadros:
            for i in range(inicio, cabeca):
                posicao = TAM_CABECALHO + (i % self.capacidade) * TAM_REGISTRO
                instante, swap = _REGISTRO.unpack_from(self._mapa, posicao)
                saida.append((instante, swap))
        return saida

    def fechar(self) -> None:
        try:
            if self._mapa is not None:
                self._mapa.close()
        finally:
            self._arquivo.close()


def _vivo(pid: int) -> bool:
    return os.path.exists(f"/proc/{pid}")


def _mesmo_processo(pasta: Path, pid: int, namespace: int, inicio: int) -> bool:
    try:
        campos = (pasta / "stat").read_text(errors="replace").rsplit(")", 1)[-1].split()
        if int(campos[19]) != inicio or ((pasta / "ns/pid").stat().st_ino & 0xffffffff) != namespace:
            return False
        status = (pasta / "status").read_text(errors="replace")
        nspid = next((line.split()[-1] for line in status.splitlines() if line.startswith("NSpid:")), "")
        return nspid == str(pid)
    except (OSError, IndexError, ValueError):
        return False


def _pid_deste_anel(proc: Path, anel: _Anel) -> int:
    if not anel.inicio or not anel.namespace:
        return 0
    def corresponde(path: Path) -> bool:
        return _mesmo_processo(path, anel.pid, anel.namespace, anel.inicio)

    if corresponde(proc / str(anel.pid)):
        return anel.pid
    return next((int(path.name) for path in proc.iterdir()
                 if path.name.isdecimal() and corresponde(path)), 0)


class LeitorLinux:
    """Varre a pasta de captura e devolve lotes prontos para o FpsEngine."""

    def __init__(self, pasta: Path | None, proc: Path = Path("/proc")) -> None:
        self._pasta = pasta
        self._proc = proc
        self._aneis: dict[Path, _Anel] = {}

    def varrer(self) -> list[tuple]:
        """Um lote de (chave, amostra, app, modo, sync), no formato de FpsEngine._registrar."""
        if self._pasta is None or not self._pasta.is_dir():
            return []
        lote: list[tuple] = []
        existentes = set()
        for caminho in self._pasta.glob("*.frames"):
            existentes.add(caminho)
            anel = self._aneis.get(caminho)
            if anel is None:
                anel = self._abrir(caminho)
                if anel is None:
                    continue
            ignorado = anel.nome.lower() in IGNORADOS
            novos = anel.novos(ler_quadros=not ignorado)
            agora = time.monotonic()
            parado = agora - anel.avancou_em > SEM_QUADROS_ATE_APAGAR_S
            if ignorado and not parado:
                continue
            if anel.versao == 2 and not anel.pid_host and agora >= anel.tentar_pid_em:
                anel.pid_host = _pid_deste_anel(self._proc, anel)
                anel.tentar_pid_em = agora + 2.0
            # A perda do PID não basta se o produtor ainda está escrevendo.
            if parado and not _vivo(anel.pid_host):
                self._soltar(caminho)
                caminho.unlink(missing_ok=True)
                continue
            for instante, swap in novos:
                anterior = anel.anterior.get(swap)
                anel.anterior[swap] = instante
                if anterior is None or instante <= anterior:
                    continue
                ft = (instante - anterior) / 1e6
                if ft > 10_000.0:
                    continue
                amostra = (instante / 1e9, ft, NAN, NAN, NAN, NAN, NAN, NAN)
                pid = anel.pid_host or anel.pid_temporario
                lote.append(((pid, str(swap)), amostra, anel.nome or str(anel.pid), "|Vulkan", -1))
        for caminho in [c for c in self._aneis if c not in existentes]:
            self._soltar(caminho)
        return lote

    def _abrir(self, caminho: Path) -> _Anel | None:
        try:
            pid = int(caminho.stem.split("-", 1)[0])
            anel = _Anel(caminho, pid)
        except (ValueError, OSError):
            return None
        self._aneis[caminho] = anel
        return anel

    def _soltar(self, caminho: Path) -> None:
        anel = self._aneis.pop(caminho, None)
        if anel is not None:
            anel.fechar()

    def fechar(self) -> None:
        for caminho in list(self._aneis):
            self._soltar(caminho)
