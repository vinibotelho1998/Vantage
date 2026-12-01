"""Instala o layer Vulkan que mede os quadros no Linux.

O PresentMon so' existe no Windows. No Linux quem enxerga cada apresentacao de
quadro de um jogo e' o proprio Vulkan, e o jeito de ouvir isso sem mexer nas opcoes
de lancamento de cada jogo e' um layer implicito: o loader o carrega sozinho em todo
processo Vulkan (Proton e DXVK incluidos). O codigo C esta' em `native/`.

O layer so' grava enquanto o arquivo `ativo` existir na pasta de trabalho. O Vantage
cria esse arquivo ao abrir e o apaga ao fechar, entao fora do app o layer nao faz nada.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from .. import log, paths

_log = log.get("vklayer")

NOME_DO_LAYER = "VK_LAYER_VANTAGE_frames"
VARIAVEL_PARA_DESLIGAR = "DISABLE_VANTAGE_LAYER"
ARQUIVOS_DO_MANIFESTO = {64: "VantageFrames_x86_64.json", 32: "VantageFrames_i386.json"}


def disponivel() -> bool:
    return sys.platform.startswith("linux")


def pasta_de_trabalho() -> Path:
    """Onde o layer escreve os quadros. Precisa ser igual ao que o layer calcula.

    E' /dev/shm porque o contêiner do Steam o compartilha com o sistema; o resto de
    /run/user ele esconde, e o layer nao enxergaria nem o sinal "ativo".
    """
    forcada = os.environ.get("VANTAGE_FRAMES_DIR")
    return Path(forcada) if forcada else Path(f"/dev/shm/vantage-frames-{os.getuid()}")


def _fonte() -> Path:
    return Path(__file__).resolve().parents[1] / "native"


def _pasta_dos_manifestos() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share"
    return Path(base) / "vulkan" / "implicit_layer.d"


def biblioteca(bits: int) -> Path:
    return paths.data_dir() / "layer" / f"libvantage_layer_{bits}.so"


def manifesto(bits: int) -> dict:
    layer = {
        "name": NOME_DO_LAYER,
        "type": "GLOBAL",
        "library_path": str(biblioteca(bits)),
        "api_version": "1.4.0",
        "implementation_version": "1",
        "description": "Vantage: instante de cada quadro apresentado",
        "functions": {
            "vkNegotiateLoaderLayerInterfaceVersion": "vkNegotiateLoaderLayerInterfaceVersion",
        },
        "disable_environment": {VARIAVEL_PARA_DESLIGAR: "1"},
    }
    if bits == 32:
        layer["library_arch"] = "32"
    return {"file_format_version": "1.2.0", "layer": layer}


def _comando(bits: int, saida: Path) -> list[str]:
    fonte = _fonte()
    cc = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang") or "cc"
    return [cc, "-O2", f"-m{bits}", "-fPIC", "-shared", "-fvisibility=hidden",
            "-I", str(fonte), "-I", str(fonte / "vulkan"),
            "-o", str(saida), str(fonte / "vantage_layer.c"), "-lpthread"]


def _desatualizada(bits: int) -> bool:
    lib = biblioteca(bits)
    if not lib.exists():
        return True
    return lib.stat().st_mtime < (_fonte() / "vantage_layer.c").stat().st_mtime


def compilar(bits: int, rodar=subprocess.run) -> bool:
    """Gera a biblioteca; falhar na de 32 bits e' normal (falta a glibc de 32)."""
    saida = biblioteca(bits)
    saida.parent.mkdir(parents=True, exist_ok=True)
    temp = saida.with_name(saida.name + ".tmp")
    try:
        r = rodar(_comando(bits, temp), capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as erro:
        _log.warning("nao consegui compilar o layer de %d bits: %s", bits, erro)
        return False
    if r.returncode != 0:
        _log.warning("compilacao do layer de %d bits falhou: %s", bits, (r.stderr or "").strip()[-300:])
        temp.unlink(missing_ok=True)
        return False
    os.replace(temp, saida)
    return True


def _gravar_manifesto(bits: int) -> None:
    pasta = _pasta_dos_manifestos()
    pasta.mkdir(parents=True, exist_ok=True)
    destino = pasta / ARQUIVOS_DO_MANIFESTO[bits]
    texto = json.dumps(manifesto(bits), indent=2) + "\n"
    if destino.exists() and destino.read_text(encoding="utf-8") == texto:
        return
    destino.write_text(texto, encoding="utf-8")


def preparar(compilador=compilar) -> tuple[bool, str]:
    """Deixa o layer pronto e sinaliza que o Vantage esta' aberto.

    Devolve (ok, mensagem). O layer so' vale para jogos abertos DEPOIS de instalado:
    quem ja' estava rodando nao carrega layer novo.
    """
    if not disponivel():
        return False, "captura de FPS indisponível nesta plataforma"
    trabalho = pasta_de_trabalho()
    if not (_fonte() / "vantage_layer.c").exists():
        return False, "layer de FPS ausente nesta instalação"

    instalados = []
    for bits in (64, 32):
        if _desatualizada(bits) and not compilador(bits):
            if bits == 64:
                return False, "não consegui compilar o layer de FPS (falta compilador C?)"
            continue
        try:
            _gravar_manifesto(bits)
        except OSError as erro:
            _log.warning("manifesto do layer de %d bits: %s", bits, erro)
            if bits == 64:
                return False, "não consegui registrar o layer de FPS no Vulkan"
            continue
        instalados.append(bits)

    try:
        trabalho.mkdir(mode=0o700, parents=True, exist_ok=True)
        # /dev/shm e' de todos: so' vale uma pasta que e' nossa, senao outro usuario a
        # teria criado antes e receberia os quadros dos jogos.
        if trabalho.stat().st_uid != os.getuid() or trabalho.is_symlink():
            return False, "a pasta de captura em /dev/shm pertence a outro usuário"
        trabalho.chmod(0o700)
        (trabalho / "ativo").write_text(str(os.getpid()), encoding="utf-8")
    except OSError as erro:
        return False, f"não consegui abrir a pasta de captura: {erro}"
    return True, "layer de FPS instalado (vale para jogos abertos a partir de agora)"


def desativar() -> None:
    """Apaga o sinal: a partir daqui o layer volta a nao gravar nada."""
    trabalho = pasta_de_trabalho()
    try:
        (trabalho / "ativo").unlink(missing_ok=True)
    except OSError:
        _log.debug("nao consegui apagar o sinal do layer", exc_info=True)
