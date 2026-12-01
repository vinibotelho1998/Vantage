"""Captura de FPS no Linux: layer Vulkan em C, leitor por mmap e instalacao."""
import json
import math
import os
import shutil
import statistics
import struct
import subprocess
import sys
import time
from pathlib import Path

import pytest

from vantage.platform import vklayer
from vantage.sensors import fps_linux
from vantage.sensors.fps import FpsEngine

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="captura de FPS do Linux")

RAIZ = Path(__file__).resolve().parent
NATIVO = RAIZ.parent / "src" / "vantage" / "native"
tem_compilador = shutil.which("cc") is not None or shutil.which("gcc") is not None


def _escrever_anel(pasta: Path, pid: int, nome: str, instantes, swap=7, capacidade=8, cabeca=None):
    """Monta um arquivo de quadros do jeito que o layer o grava."""
    cabeca = len(instantes) if cabeca is None else cabeca
    dados = bytearray(fps_linux.TAM_CABECALHO + capacidade * fps_linux.TAM_REGISTRO)
    struct.pack_into("<8sIIIIQ32s", dados, 0, fps_linux.MAGIA, 1, pid, capacidade, 0, cabeca,
                     nome.encode())
    for i, t in enumerate(instantes):
        struct.pack_into("<QQ", dados, fps_linux.TAM_CABECALHO + (i % capacidade) * 16, t, swap)
    pasta.mkdir(parents=True, exist_ok=True)
    (pasta / f"{pid}.frames").write_bytes(bytes(dados))


# ---------------------------------------------------------------- leitor

def test_leitor_converte_instantes_em_frametime(tmp_path):
    ms = 1_000_000
    _escrever_anel(tmp_path, os.getpid(), "jogo.exe", [100 * ms, 106 * ms, 113 * ms], capacidade=16)
    lote = fps_linux.LeitorLinux(tmp_path).varrer()
    assert [round(a[1][1], 3) for a in lote] == [6.0, 7.0]            # o 1o quadro nao tem anterior
    chave, amostra, app, modo, sync = lote[0]
    assert chave == (os.getpid(), "7") and app == "jogo.exe" and sync == -1
    assert amostra[0] == pytest.approx(0.106) and all(math.isnan(x) for x in amostra[2:])


def test_leitor_so_entrega_o_que_e_novo(tmp_path):
    ms = 1_000_000
    leitor = fps_linux.LeitorLinux(tmp_path)
    _escrever_anel(tmp_path, os.getpid(), "jogo", [ms * k for k in (1, 2, 3)], capacidade=16)
    assert len(leitor.varrer()) == 2
    assert leitor.varrer() == []
    _escrever_anel(tmp_path, os.getpid(), "jogo", [ms * k for k in (1, 2, 3, 4, 5)], capacidade=16)
    assert len(leitor.varrer()) == 2                                   # so' o 4 e o 5


def test_leitor_pula_o_que_o_anel_ja_sobrescreveu(tmp_path):
    ms = 1_000_000
    # capacidade 8, 20 quadros escritos: so' os 7 ultimos coerentes sobreviveram
    instantes = [ms * (k + 1) for k in range(20)]
    _escrever_anel(tmp_path, os.getpid(), "jogo", instantes, capacidade=8)
    lote = fps_linux.LeitorLinux(tmp_path).varrer()
    assert 1 <= len(lote) <= 7
    assert all(a[1][1] == pytest.approx(1.0) for a in lote)


def test_leitor_ignora_navegador_e_o_proprio_app(tmp_path):
    ms = 1_000_000
    _escrever_anel(tmp_path, os.getpid(), "chrome", [ms, 2 * ms, 3 * ms], capacidade=16)
    assert fps_linux.LeitorLinux(tmp_path).varrer() == []


def test_leitor_apaga_o_arquivo_de_processo_morto_que_parou_de_gerar_quadros(tmp_path, monkeypatch):
    morto = subprocess.Popen(["true"])
    morto.wait()
    ms = 1_000_000
    _escrever_anel(tmp_path, morto.pid, "jogo", [ms, 2 * ms, 3 * ms], capacidade=16)
    leitor = fps_linux.LeitorLinux(tmp_path)
    assert len(leitor.varrer()) == 2
    agora = time.monotonic()
    monkeypatch.setattr(fps_linux.time, "monotonic", lambda: agora + fps_linux.SEM_QUADROS_ATE_APAGAR_S + 1)
    assert leitor.varrer() == []
    assert not list(tmp_path.glob("*.frames"))


def test_pid_de_dentro_do_conteiner_nao_apaga_o_arquivo_enquanto_houver_quadros(tmp_path, monkeypatch):
    """O PID gravado pelo layer nao existe no sistema, mas o jogo segue gerando quadros."""
    inexistente = 4_000_000                                    # acima do pid_max: nunca existe em /proc
    ms = 1_000_000
    leitor = fps_linux.LeitorLinux(tmp_path)
    instantes = [ms * k for k in range(1, 4)]
    _escrever_anel(tmp_path, inexistente, "jogo.exe", instantes, capacidade=64)
    assert len(leitor.varrer()) == 2
    base = time.monotonic()
    for volta in range(1, 6):                                  # 5 voltas de 10 s, sempre com quadro novo
        monkeypatch.setattr(fps_linux.time, "monotonic", lambda v=volta: base + 10.0 * v)
        instantes += [ms * (3 + volta * 2), ms * (4 + volta * 2)]
        _escrever_anel(tmp_path, inexistente, "jogo.exe", instantes, capacidade=64)
        assert leitor.varrer(), f"volta {volta}: o leitor desistiu de um jogo que continua gerando quadros"
    assert list(tmp_path.glob("*.frames"))


def test_leitor_nao_estoura_com_arquivo_incompleto_ou_estranho(tmp_path):
    (tmp_path / "1234.frames").write_bytes(b"")
    (tmp_path / "5678.frames").write_bytes(b"lixo" * 40)
    (tmp_path / "abc.frames").write_bytes(b"x")
    assert fps_linux.LeitorLinux(tmp_path).varrer() == []
    assert fps_linux.LeitorLinux(tmp_path / "nao-existe").varrer() == []
    assert fps_linux.LeitorLinux(None).varrer() == []


def test_pid_do_proton_e_traduzido_para_o_processo_no_host(tmp_path):
    proc = tmp_path / "proc"
    local_pid, host_pid, inicio = 42, 1234, 98765
    alvo = proc / str(host_pid)
    (alvo / "ns").mkdir(parents=True)
    ns = alvo / "ns/pid"
    ns.touch()
    namespace = ns.stat().st_ino & 0xffffffff
    campos = " ".join(["S", *(["0"] * 18), str(inicio)])
    (alvo / "stat").write_text(f"{host_pid} (meu jogo ) Proteste) {campos}\n")
    (alvo / "status").write_text(f"NSpid:\t{host_pid}\t{local_pid}\n")

    anel = tmp_path / "frames"
    anel.mkdir()
    dados = bytearray(fps_linux.TAM_CABECALHO + 8 * fps_linux.TAM_REGISTRO)
    struct.pack_into("<8sIIIIQQ24s", dados, 0, fps_linux.MAGIA, 2,
                     local_pid, 8, namespace, 3, inicio, b"jogo.exe")
    for i in range(3):
        struct.pack_into("<QQ", dados, fps_linux.TAM_CABECALHO + i * 16, 8_000_000 * (i + 1), 7)
    (anel / f"{local_pid}-{namespace}-{inicio}.frames").write_bytes(dados)

    leitor = fps_linux.LeitorLinux(anel, proc)
    try:
        assert [frame[0] for frame in leitor.varrer()] == [(host_pid, "7"), (host_pid, "7")]
    finally:
        leitor.fechar()


# ---------------------------------------------------------------- engine

def test_engine_transforma_o_lote_do_linux_em_fps(tmp_path):
    ms = 1_000_000
    base = 5_000 * ms
    # 120 quadros de 8 ms: 125 fps
    _escrever_anel(tmp_path, os.getpid(), "jogo.exe", [base + k * 8 * ms for k in range(121)], capacidade=256)
    engine = FpsEngine()
    engine._registrar(fps_linux.LeitorLinux(tmp_path).varrer())
    engine._recompute()
    stream = engine.stream(os.getpid())
    assert stream is not None and stream.app == "jogo.exe"
    assert stream.metrics.fps_avg == pytest.approx(125.0, rel=0.02)


# ---------------------------------------------------------------- instalacao

def test_manifesto_do_layer_e_implicito_e_desligavel(tmp_path, monkeypatch):
    monkeypatch.setenv("VANTAGE_DATA_DIR", str(tmp_path))
    m = vklayer.manifesto(64)["layer"]
    assert m["name"] == "VK_LAYER_VANTAGE_frames"
    assert m["disable_environment"] == {"DISABLE_VANTAGE_LAYER": "1"}      # implicito: so' tem esta saida
    assert "enable_environment" not in m
    assert m["library_path"] == str(tmp_path / "layer" / "libvantage_layer_64.so")
    assert vklayer.manifesto(32)["layer"]["library_arch"] == "32"


def test_preparar_grava_manifesto_e_liga_o_sinal(tmp_path, monkeypatch):
    monkeypatch.setenv("VANTAGE_DATA_DIR", str(tmp_path / "dados"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("VANTAGE_FRAMES_DIR", str(tmp_path / "run" / "vantage-frames"))

    def compilador_falso(bits):
        vklayer.biblioteca(bits).parent.mkdir(parents=True, exist_ok=True)
        vklayer.biblioteca(bits).write_bytes(b"\x7fELF")
        return True

    ok, msg = vklayer.preparar(compilador_falso)
    assert ok, msg
    manifestos = tmp_path / "xdg" / "vulkan" / "implicit_layer.d"
    gravado = json.loads((manifestos / "VantageFrames_x86_64.json").read_text())
    assert gravado["layer"]["name"] == vklayer.NOME_DO_LAYER
    assert (tmp_path / "run" / "vantage-frames" / "ativo").exists()

    vklayer.desativar()
    assert not (tmp_path / "run" / "vantage-frames" / "ativo").exists()


def test_pasta_de_captura_padrao_fica_em_dev_shm_que_o_conteiner_enxerga(monkeypatch):
    monkeypatch.delenv("VANTAGE_FRAMES_DIR", raising=False)
    assert vklayer.pasta_de_trabalho() == Path(f"/dev/shm/vantage-frames-{os.getuid()}")


def test_preparar_recusa_pasta_de_captura_que_e_um_link(tmp_path, monkeypatch):
    alvo = tmp_path / "alheia"
    alvo.mkdir()
    (tmp_path / "run").mkdir()
    (tmp_path / "run" / "vantage-frames").symlink_to(alvo)
    monkeypatch.setenv("VANTAGE_DATA_DIR", str(tmp_path / "dados"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("VANTAGE_FRAMES_DIR", str(tmp_path / "run" / "vantage-frames"))

    def compilador_falso(bits):
        vklayer.biblioteca(bits).parent.mkdir(parents=True, exist_ok=True)
        vklayer.biblioteca(bits).write_bytes(b"\x7fELF")
        return True

    ok, msg = vklayer.preparar(compilador_falso)
    assert not ok and "outro usuário" in msg
    assert not (alvo / "ativo").exists()


def test_preparar_diz_o_motivo_quando_nao_compila(tmp_path, monkeypatch):
    monkeypatch.setenv("VANTAGE_DATA_DIR", str(tmp_path / "dados"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("VANTAGE_FRAMES_DIR", str(tmp_path / "run" / "vantage-frames"))
    ok, msg = vklayer.preparar(lambda bits: False)
    assert not ok and "compilar" in msg
    assert not (tmp_path / "run" / "vantage-frames" / "ativo").exists()   # nao liga o sinal sem layer


def test_preparar_aceita_faltar_so_a_biblioteca_de_32_bits(tmp_path, monkeypatch):
    monkeypatch.setenv("VANTAGE_DATA_DIR", str(tmp_path / "dados"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("VANTAGE_FRAMES_DIR", str(tmp_path / "run" / "vantage-frames"))

    def so_64(bits):
        if bits == 32:
            return False
        vklayer.biblioteca(bits).parent.mkdir(parents=True, exist_ok=True)
        vklayer.biblioteca(bits).write_bytes(b"\x7fELF")
        return True

    ok, _ = vklayer.preparar(so_64)
    assert ok
    assert not (tmp_path / "xdg" / "vulkan" / "implicit_layer.d" / "VantageFrames_i386.json").exists()


# ---------------------------------------------------------------- o layer de verdade

@pytest.fixture(scope="module")
def ferramentas(tmp_path_factory):
    """Compila o layer real e o harness que imita o loader do Vulkan."""
    if not tem_compilador:
        pytest.skip("sem compilador C")
    pasta = tmp_path_factory.mktemp("layer")
    mp = pytest.MonkeyPatch()
    mp.setenv("VANTAGE_DATA_DIR", str(pasta / "dados"))
    try:
        assert vklayer.compilar(64), "o layer nao compilou"
        cc = shutil.which("cc") or shutil.which("gcc")
        harness = pasta / "harness"
        fonte = str(RAIZ / "native" / "harness_loader.c")
        r = subprocess.run([cc, "-O1", "-I", str(NATIVO), "-I", str(NATIVO / "vulkan"), "-o", str(harness),
                            fonte, "-ldl"], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        yield vklayer.biblioteca(64), harness
    finally:
        mp.undo()


def _apresentar(ferramentas, runtime: Path, quadros=1500, espera_us=2000):
    lib, harness = ferramentas
    env = {"VANTAGE_FRAMES_DIR": str(runtime / "vantage-frames")}
    return subprocess.Popen([str(harness), str(lib), str(quadros), str(espera_us)], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, env=env)


def test_layer_real_mede_o_ritmo_dos_quadros_e_repassa_o_resultado(ferramentas, tmp_path):
    pasta = tmp_path / "vantage-frames"
    pasta.mkdir()
    (pasta / "ativo").write_text("1")
    p = _apresentar(ferramentas, tmp_path)
    try:
        assert p.stdout.readline().strip() == b"pronto"           # exit 3 do harness = repasse alterado
        lote = fps_linux.LeitorLinux(pasta).varrer()
    finally:
        p.stdin.close()
        assert p.wait(timeout=10) == 0
    fts = [a[1][1] for a in lote]
    assert len(fts) >= 500
    assert min(fts) >= 2.0                                        # o harness dorme 2 ms entre quadros
    assert statistics.median(fts) < 6.0
    assert {a[0][1] for a in lote} == {str(0xABCD)}               # a swapchain vai junto
    assert {a[0][0] for a in lote} == {p.pid}


def test_layer_real_nao_grava_nada_sem_o_vantage_aberto(ferramentas, tmp_path):
    (tmp_path / "vantage-frames").mkdir()                          # pasta existe, mas sem o arquivo "ativo"
    p = _apresentar(ferramentas, tmp_path, quadros=1200, espera_us=0)
    try:
        assert p.stdout.readline().strip() == b"pronto"
    finally:
        p.stdin.close()
        assert p.wait(timeout=10) == 0
    assert not list((tmp_path / "vantage-frames").glob("*.frames"))


def test_layer_real_para_de_gravar_quando_o_vantage_fecha(ferramentas, tmp_path):
    pasta = tmp_path / "vantage-frames"
    pasta.mkdir()
    (pasta / "ativo").write_text("1")
    p = _apresentar(ferramentas, tmp_path, quadros=3000, espera_us=1000)
    try:
        time.sleep(0.3)
        vklayer_pasta = pasta
        (vklayer_pasta / "ativo").unlink()                         # o Vantage fechou
        assert p.stdout.readline().strip() == b"pronto"
        arquivo = next(pasta.glob("*.frames"))
        cabeca = struct.unpack_from("<Q", arquivo.read_bytes(), 24)[0]
    finally:
        p.stdin.close()
        p.wait(timeout=10)
    assert 0 < cabeca < 3000                                       # parou antes do fim, na proxima checagem
