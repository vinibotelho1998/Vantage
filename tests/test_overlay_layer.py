"""Overlay por cima do jogo no Wayland: protocolo, vigia da tela e o painel em modo remoto."""
import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from vantage.platform import kwin, kwin_jogo  # noqa: E402
from vantage.ui import overlay as ov  # noqa: E402
from vantage.ui import overlay_layer, overlay_ponte  # noqa: E402
from vantage.ui import overlay_protocolo as proto  # noqa: E402

from test_overlay_arranjo import _Ctl, _snapshot, _Stream  # noqa: E402

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="overlay do Wayland")
_app = QApplication.instance() or QApplication([])


# ---------------------------------------------------------------- protocolo

def test_quadro_vai_e_volta_inteiro():
    pixels = bytes(range(256)) * 4 * 3            # 3 x 256 pixels de 4 bytes
    leitor = proto.Leitor()
    (tipo, conteudo), = leitor.alimentar(proto.quadro(256, 3, 1.5, pixels))
    assert tipo == proto.QUADRO
    largura, altura, escala, dados = proto.ler_quadro(conteudo)
    assert (largura, altura, escala, bytes(dados)) == (256, 3, 1.5, pixels)


def test_leitor_junta_mensagem_picada_e_separa_as_coladas():
    a, b = proto.posicao("DP-3", "top-left", 17, 472, 247), proto.empacotar(proto.ESCONDER)
    leitor = proto.Leitor()
    fluxo = a + b
    saida = []
    for i in range(0, len(fluxo), 5):             # 5 bytes por vez
        saida += leitor.alimentar(fluxo[i:i + 5])
    assert [t for t, _ in saida] == [proto.POSICAO, proto.ESCONDER]
    assert proto.ler_posicao(saida[0][1]) == {"tela": "DP-3", "canto": "top-left", "margem": 17,
                                              "largura": 472, "altura": 247}


def test_leitor_recusa_fluxo_corrompido_e_mensagem_gigante():
    with pytest.raises(ValueError):
        proto.Leitor().alimentar(b"lixo" * 8)
    gigante = proto._CABECALHO.pack(proto.MAGIA, proto.QUADRO, proto.LIMITE + 1)
    with pytest.raises(ValueError):
        proto.Leitor().alimentar(gigante)


def test_quadro_com_pixels_a_menos_e_recusado():
    with pytest.raises(ValueError):
        proto.quadro(10, 10, 1.0, b"\0" * 399)
    with pytest.raises(ValueError):
        proto.ler_quadro(proto._QUADRO.pack(10, 10, 1.0) + b"\0" * 399)


def test_ancoras_de_cada_canto():
    assert proto.ancoras("top-left") == 1 | 4
    assert proto.ancoras("top-right") == 1 | 8
    assert proto.ancoras("bottom-left") == 2 | 4
    assert proto.ancoras("bottom-right") == 2 | 8


# ---------------------------------------------------------------- vigia da tela do jogo

def test_script_do_vigia_avisa_por_dbus_e_ignora_os_pids():
    texto = kwin_jogo.gerar_script("Vantage Overlay", [111, 222], "geracao-ativa")
    assert "var ignorar = [111, 222];" in texto
    assert '"estadoAtivo"' in texto and '"geracao-ativa", String(pid), tela, janela, fullscreen, p' in texto
    assert "workspace.activeWindow" in texto and "workspace.windowActivated.connect(avisar)" in texto
    assert "w.minimizedChanged.connect(avisar)" in texto and "w.fullScreenChanged.connect(avisar)" in texto
    assert "@" not in texto


def test_pulso_do_compositor_reenvia_o_estado_e_recupera_sinal_de_foco_perdido():
    from PySide6.QtQml import QJSEngine

    engine = QJSEngine()
    engine.evaluate('''var historico = [], pulso, intervalo;
        var sinal = {connect: function () {}};
        function QTimer() {
            this.timeout = {connect: function (callback) { pulso = callback; }};
            this.start = function (ms) { intervalo = ms; };
        }
        function callDBus(s, o, i, m, token, pid, tela) { historico.push([m, token, pid, tela]); }
        var workspace = {
            activeWindow: {pid: 321, normalWindow: true, internalId: "game", output: {name: "DP-3"}},
            windowList: function () { return [this.activeWindow]; },
            windowAdded: sinal, windowRemoved: sinal, windowActivated: sinal
        };
    ''')
    assert not engine.evaluate(kwin_jogo.gerar_script("Vantage Overlay", [], "nova")).isError()
    assert engine.evaluate("intervalo").toInt() == kwin_jogo._PULSO_MS
    engine.evaluate('pulso(); workspace.activeWindow = null; pulso();')
    assert engine.evaluate("historico").toVariant() == [
        ["estadoAtivo", "nova", "321", "DP-3"], ["estadoAtivo", "nova", "321", "DP-3"],
        ["estadoAtivo", "nova", "0", ""],
    ]


def test_vigia_avisa_quando_muda_o_processo_a_tela_a_janela_ou_tela_cheia():
    vigia = kwin_jogo.Vigia(chamar=lambda *a: 1)
    avisos = []
    vigia.janela_mudou.connect(lambda: avisos.append((vigia.pid, vigia.tela, vigia.janela_id, vigia.fullscreen)))
    vigia.janelaAtiva("321", "DP-3", "a", False)
    vigia.janelaAtiva("321", "DP-3", "a", False)
    vigia.janelaAtiva("321", "DP-3", "b", False)
    vigia.janelaAtiva("321", "DP-3", "b", True)
    vigia.janelaAtiva("321", "HDMI-A-1", "b", True)
    vigia.janelaAtiva("0", "", "", False)
    assert avisos == [(321, "DP-3", "a", False), (321, "DP-3", "b", False),
                      (321, "DP-3", "b", True), (321, "HDMI-A-1", "b", True), (0, "", "", False)]


@pytest.fixture
def barramento_do_vigia(monkeypatch):
    bus = type("Barramento", (), {
        "registerService": lambda *args: True,
        "registerObject": lambda *args: True,
        "unregisterObject": lambda *args: True,
        "unregisterService": lambda *args: True,
    })()
    monkeypatch.setattr(kwin_jogo.QDBusConnection, "sessionBus", staticmethod(lambda: bus))


def test_vigia_carrega_o_script_no_kwin(tmp_path, barramento_do_vigia):
    chamadas = []

    def chamar(caminho, interface, metodo, *args):
        chamadas.append(metodo)
        return 9 if metodo == "loadScript" else True

    vigia = kwin_jogo.Vigia(chamar=chamar, pasta=tmp_path)
    try:
        assert vigia.iniciar([1, 2])
        assert chamadas == ["unloadScript", "loadScript", "run"]
        assert "var ignorar = [1, 2];" in (tmp_path / "kwin-jogo.js").read_text()
    finally:
        vigia.parar()


def test_vigia_repete_carga_recusada_com_intervalo(tmp_path, barramento_do_vigia, monkeypatch):
    chamadas = []
    agora = [0.0]
    monkeypatch.setattr(kwin_jogo.time, "monotonic", lambda: agora[0])

    def chamar(c, i, m, *a):
        chamadas.append(m)
        return -1 if m == "loadScript" else True

    vigia = kwin_jogo.Vigia(chamar=chamar, pasta=tmp_path)
    try:
        assert vigia.iniciar([1])  # receptor ativo mesmo sem compositor
        agora[0] = kwin_jogo._RECARREGAR_MIN_S / 2
        vigia._supervisionar()
        assert chamadas.count("loadScript") == 1
        agora[0] = kwin_jogo._RECARREGAR_MIN_S
        vigia._supervisionar()
        assert chamadas.count("loadScript") == 2
        assert vigia._proxima_carga == kwin_jogo._RECARREGAR_MIN_S * 3
    finally:
        vigia.parar()


def test_vigia_limpa_foco_vencido_e_ignora_pulso_da_geracao_anterior(
        tmp_path, barramento_do_vigia, monkeypatch):
    chamadas = []
    agora = [10.0]
    monkeypatch.setattr(kwin_jogo.time, "monotonic", lambda: agora[0])

    def chamar(c, i, m, *a):
        chamadas.append(m)
        return 9 if m == "loadScript" else True

    vigia = kwin_jogo.Vigia(chamar=chamar, pasta=tmp_path)
    try:
        assert vigia.iniciar([])
        antiga = vigia._geracao
        vigia.estadoAtivo(antiga, "321", "DP-3", "jogo", True, "DP-3")
        assert (vigia.pid, vigia.principal) == (321, "DP-3")
        agora[0] += kwin_jogo._TEMPO_SEM_PULSO_S - 0.5
        vigia._supervisionar()
        assert vigia.pid == 321 and chamadas.count("loadScript") == 1
        agora[0] += 0.5
        vigia._supervisionar()
        assert vigia.pid == 0 and chamadas.count("loadScript") == 2
        vigia.estadoAtivo(antiga, "321", "DP-3", "jogo", True, "DP-3")
        assert vigia.pid == 0
        vigia.estadoAtivo(vigia._geracao, "723", "HDMI-A-1", "outro", True, "DP-3")
        assert (vigia.pid, vigia.tela) == (723, "HDMI-A-1")
    finally:
        vigia.parar()


def test_mover_respeita_movimento_manual_depois_de_acomodar(tmp_path, barramento_do_vigia, monkeypatch):
    chamadas = []
    agora = [10.0]
    monkeypatch.setattr(kwin_jogo.time, "monotonic", lambda: agora[0])

    def chamar(caminho, interface, metodo, *args):
        chamadas.append((metodo, args))
        return 9 if metodo == "loadScript" else True

    vigia = kwin_jogo.Vigia(chamar=chamar, pasta=tmp_path)
    try:
        assert vigia.iniciar([])
        chamadas.clear()
        vigia.janelaAtiva("321", "DP-3", "a", True)
        assert not vigia.move_game_window("HDMI-A-1", 654)
        assert not chamadas
        assert vigia.move_game_window("HDMI-A-1", 321)
        assert not vigia.move_game_window("HDMI-A-1", 321)
        vigia.janelaAtiva("321", "HDMI-A-1", "a", True)
        agora[0] += kwin_jogo._TEMPO_ACOMODACAO_S
        vigia.janelaAtiva("321", "DP-2", "a", True)
        assert not vigia.move_game_window("HDMI-A-1", 321)
        assert [metodo for metodo, _args in chamadas] == ["loadScript", "run", "unloadScript"]
        assert not list(tmp_path.glob("vantage-mover-*.js"))
    finally:
        vigia.parar()


def test_mover_restaura_a_tentativa_quando_saida_aparece(tmp_path, barramento_do_vigia):
    vigia = kwin_jogo.Vigia(chamar=lambda c, i, m, *a: 9 if m == "loadScript" else True, pasta=tmp_path)
    try:
        assert vigia.iniciar([])
        vigia.janelaAtiva("321", "DP-3", "a", True)
        assert vigia.move_game_window("HDMI-A-1", 321)
        primeiro = vigia._tentativa.token
        vigia.resultadoMover(primeiro, "saída de vídeo indisponível", "DP-3")
        assert vigia.move_game_window("HDMI-A-1", 321)
        segundo = vigia._tentativa.token
        vigia.resultadoMover(primeiro, "enviado", "HDMI-A-1")
        assert vigia._tentativa.token == segundo
        vigia.janelaAtiva("321", "HDMI-A-1", "a", True)
        assert vigia._tentativa is None
    finally:
        vigia.parar()


def test_mover_retem_destino_quando_jogo_ajusta_tela_cheia(tmp_path, barramento_do_vigia):
    vigia = kwin_jogo.Vigia(chamar=lambda c, i, m, *a: 9 if m == "loadScript" else True, pasta=tmp_path)
    try:
        assert vigia.iniciar([])
        vigia.janelaAtiva("321", "DP-3", "a", False)
        assert vigia.move_game_window("HDMI-A-1", 321)
        vigia.janelaAtiva("321", "HDMI-A-1", "a", False)
        vigia.janelaAtiva("321", "DP-3", "a", True)
        assert vigia.move_game_window("HDMI-A-1", 321)
    finally:
        vigia.parar()


def test_mover_aguarda_confirmacao_e_respeita_limite_de_tentativas(tmp_path, barramento_do_vigia, monkeypatch):
    agora = [10.0]
    monkeypatch.setattr(kwin_jogo.time, "monotonic", lambda: agora[0])
    vigia = kwin_jogo.Vigia(chamar=lambda c, i, m, *a: 9 if m == "loadScript" else True, pasta=tmp_path)
    try:
        assert vigia.iniciar([])
        vigia.janelaAtiva("321", "DP-3", "a", True)
        for _ in range(kwin_jogo._MAX_TENTATIVAS):
            assert vigia.move_game_window("HDMI-A-1", 321)
            vigia.resultadoMover(vigia._tentativa.token, "enviado", "DP-3")
            assert not vigia.move_game_window("HDMI-A-1", 321)
            agora[0] += kwin_jogo._TEMPO_CONFIRMACAO_S
        assert not vigia.move_game_window("HDMI-A-1", 321)
        vigia.reset_placement()
        assert vigia.move_game_window("HDMI-A-1", 321)
    finally:
        vigia.parar()


@pytest.mark.parametrize("janela_ativa,esperado", [("a", 1), ("outra-janela-do-mesmo-pid", 0)])
def test_script_move_so_a_janela_confirmada_e_preserva_tela_cheia(
        tmp_path, barramento_do_vigia, janela_ativa, esperado):
    from PySide6.QtQml import QJSEngine

    engine = QJSEngine()
    engine.evaluate(f'''var movidas = 0;
        var estado = "";
        function callDBus(servico, objeto, interface, metodo, token, motivo) {{ estado = motivo; }}
        var workspace = {{
            activeWindow: {{pid: 321, internalId: "{janela_ativa}", normalWindow: true,
                            fullScreen: true, moveableAcrossScreens: true, output: {{name: "DP-3"}}}},
            screens: [{{name: "DP-3"}}, {{name: "HDMI-A-1"}}],
            sendClientToScreen: function (w, output) {{ w.output = output; movidas++; }}
        }};
    ''')
    codigos = []

    def chamar(caminho, interface, metodo, *args):
        if metodo == "loadScript" and args[1].startswith("vantage-mover-"):
            codigos.append(Path(args[0]).read_text())
        return 9 if metodo == "loadScript" else True

    vigia = kwin_jogo.Vigia(chamar=chamar, pasta=tmp_path)
    try:
        assert vigia.iniciar([])
        vigia.janelaAtiva("321", "DP-3", "a", True)
        assert vigia.move_game_window("HDMI-A-1", 321)
        assert not engine.evaluate(codigos[0]).isError()
        assert engine.evaluate("movidas").toInt() == esperado
        assert engine.evaluate("estado").toString() == ("enviado" if esperado else "janela indisponível")
        assert engine.evaluate("workspace.activeWindow.fullScreen").toBool()
    finally:
        vigia.parar()


def test_script_de_posicionar_continua_escolhendo_o_jogo_pelo_mesmo_codigo():
    assert kwin.JS_JOGO in kwin.gerar_script("T", 1, 2, 3, 4)
    assert kwin.JS_JOGO in kwin_jogo.gerar_script("T", [])


# ---------------------------------------------------------------- processo do overlay (sem Wayland)

def test_auxiliar_posiciona_e_mostra_o_quadro_recebido():
    app = overlay_layer.Aplicacao(_app)
    pixels = bytes([10, 20, 30, 255]) * (40 * 20)
    app._receber(proto.posicao(_app.primaryScreen().name(), "bottom-right", 12, 40, 20)
                 + proto.quadro(40, 20, 1.0, pixels))
    painel = app.painel
    try:
        assert painel.isVisible() and (painel.width(), painel.height()) == (40, 20)
        assert painel._imagem.size().width() == 40
        assert painel.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        assert painel.windowFlags() & Qt.WindowType.WindowTransparentForInput   # nao rouba o clique do jogo
        app._receber(proto.empacotar(proto.ESCONDER))
        assert not painel.isVisible()
    finally:
        painel.hide()


def test_auxiliar_sobrevive_a_mensagem_ruim():
    app = overlay_layer.Aplicacao(_app)
    app._receber(proto.empacotar(proto.QUADRO, b"curto"))            # quadro invalido: so' ignora
    app._receber(proto.empacotar(99, b"?"))                          # tipo desconhecido: so' ignora
    assert app.painel._imagem is None


def test_auxiliar_aguarda_a_saida_correta_e_reage_quando_ela_volta(monkeypatch):
    from PySide6.QtGui import QGuiApplication

    tela = _app.primaryScreen()
    telas = []
    monkeypatch.setattr(QGuiApplication, "screens", staticmethod(lambda: telas))
    app = overlay_layer.Aplicacao(_app)
    try:
        app._receber(proto.posicao(tela.name(), "top-left", 12, 40, 20))
        assert not app.painel.isVisible()
        telas.append(tela)
        _app.screenAdded.emit(tela)
        assert app.painel.isVisible()
        telas.clear()
        _app.screenRemoved.emit(tela)
        assert not app.painel.isVisible()
        app._receber(proto.empacotar(proto.ESCONDER))
        telas.append(tela)
        _app.screenAdded.emit(tela)
        assert not app.painel.isVisible()
    finally:
        app.painel.esconder()


# ---------------------------------------------------------------- painel em modo remoto

class _PonteFalsa:
    instancias: list = []
    inicia = True

    def __init__(self) -> None:
        self.posicoes, self.quadros, self.parou = [], [], False
        self.escondeu = False
        self.pid = 4321
        self.caiu = _Sinal()
        _PonteFalsa.instancias.append(self)

    def iniciar(self) -> bool:
        return _PonteFalsa.inicia

    def posicionar(self, *args) -> None:
        self.posicoes.append(args)

    def quadro(self, imagem) -> None:
        self.quadros.append(imagem)

    def esconder(self) -> None:
        self.escondeu = True

    def parar(self) -> None:
        self.parou = True


class _Sinal:
    def __init__(self) -> None:
        self.ligados = []

    def connect(self, f) -> None:
        self.ligados.append(f)

    def emitir(self) -> None:
        for f in self.ligados:
            f()


class _VigiaFalso:
    tela, principal = "", ""

    def __init__(self) -> None:
        self.tela, self.principal = _VigiaFalso.tela, _VigiaFalso.principal


@pytest.fixture
def remoto(monkeypatch):
    _PonteFalsa.instancias.clear()
    _PonteFalsa.inicia = True
    _VigiaFalso.tela, _VigiaFalso.principal = "", ""
    monkeypatch.setattr(ov.GameOverlay, "_layer_possivel", staticmethod(lambda: True))
    monkeypatch.setattr(overlay_ponte, "PonteLayer", _PonteFalsa)


def _painel(vigia=True, **opcoes) -> ov.GameOverlay:
    return ov.GameOverlay(_Ctl(_snapshot(), _Stream(), **opcoes), _VigiaFalso() if vigia else None)


def test_remoto_nao_abre_janela_propria_e_manda_posicao_e_quadro(remoto):
    painel = _painel()
    try:
        assert painel.testAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        painel.show()
        ponte = _PonteFalsa.instancias[-1]
        assert painel.isVisible() and painel._ponte is ponte
        tela, canto, margem, largura, altura = ponte.posicoes[-1]
        assert canto == "top-left" and margem >= 8
        assert (largura, altura) == (painel.width(), painel.height())
        painel._painted = 0.0
        painel.refresh()
        assert ponte.quadros and not ponte.quadros[-1].isNull()
        imagem = ponte.quadros[-1]
        assert imagem.width() == round(painel.width() * painel._screen().devicePixelRatio())
        assert imagem.pixelColor(imagem.width() // 2, imagem.height() // 2).alpha() > 0
    finally:
        painel.close()


def test_remoto_vai_para_a_tela_do_jogo_que_o_vigia_informou(remoto, monkeypatch):
    _VigiaFalso.tela = _app.primaryScreen().name()
    painel = _painel()
    try:
        painel.show()
        assert painel._screen().name() == _VigiaFalso.tela
        assert _PonteFalsa.instancias[-1].posicoes[-1][0] == _VigiaFalso.tela
    finally:
        painel.close()


def test_sem_jogo_o_painel_vai_para_a_principal_do_kde_e_nao_para_a_do_qt(remoto, monkeypatch):
    from PySide6.QtGui import QGuiApplication

    real = _app.primaryScreen().geometry()

    class _Tela:
        def __init__(self, nome):
            self._nome = nome

        def name(self):
            return self._nome

        def geometry(self):
            return real

        def logicalDotsPerInch(self):
            return 96.0

        def devicePixelRatio(self):
            return 2.65 if self._nome == "DP-2" else 1.0

    qt_primaria, kde_principal = _Tela("DP-2"), _Tela("DP-3")
    monkeypatch.setattr(QApplication, "screens", staticmethod(lambda: [qt_primaria, kde_principal]))
    monkeypatch.setattr(QGuiApplication, "primaryScreen", staticmethod(lambda: qt_primaria))
    _VigiaFalso.principal = "DP-3"
    painel = _painel()
    try:
        painel.show()
        assert painel._screen() is kde_principal                      # sem jogo: a principal do KDE
        painel._vigia.tela = "DP-2"
        assert painel._screen() is qt_primaria                        # com jogo na DP-2: a do jogo
        painel.refresh()
        ponte = _PonteFalsa.instancias[-1]
        assert ponte.posicoes[-1][0] == "DP-2"
        assert ponte.quadros[-1].devicePixelRatio() == pytest.approx(2.65)
        assert ponte.quadros[-1].width() == round(painel.width() * 2.65)
        painel._vigia.tela = "HDMI-A-1"
        painel.refresh()
        assert painel._screen() is None
        assert ponte.escondeu
        painel._vigia.tela, painel._vigia.principal = "", ""
        assert painel._screen() is qt_primaria                        # sem nenhum dos dois: a do Qt
    finally:
        painel.close()


def test_script_do_vigia_tambem_informa_a_principal():
    texto = kwin_jogo.gerar_script("Vantage Overlay", [1])
    assert "workspace.screenOrder" in texto and "tela, janela, fullscreen, p" in texto


def test_remoto_respeita_o_canto_configurado(remoto):
    painel = _painel(overlay_corner="bottom-right")
    try:
        painel.show()
        assert _PonteFalsa.instancias[-1].posicoes[-1][1] == "bottom-right"
    finally:
        painel.close()


def test_sem_vigia_o_painel_aparece_mesmo_assim(remoto):
    painel = _painel(vigia=False)
    try:
        painel.show()
        assert painel._ponte is not None and painel._vigia is None
        assert painel._screen() is _app.primaryScreen()
    finally:
        painel.close()


def test_previa_integrada_nunca_abre_o_processo_do_overlay(remoto):
    painel = ov.GameOverlay(_Ctl(_snapshot(), _Stream()), previa=True)
    try:
        painel.show()
        assert painel.isVisible()
        assert not painel.testAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        assert not _PonteFalsa.instancias
    finally:
        painel.close()


def test_se_o_processo_nao_sobe_volta_a_ser_janela_comum(remoto):
    _PonteFalsa.inicia = False
    painel = _painel()
    try:
        painel.show()
        assert not painel._remoto and painel._ponte is None
        assert not painel.testAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        assert painel.isVisible()
    finally:
        painel.close()


def test_se_o_processo_cai_no_meio_volta_a_ser_janela_comum(remoto):
    painel = _painel()
    try:
        painel.show()
        ponte = _PonteFalsa.instancias[-1]
        ponte.caiu.emitir()
        assert ponte.parou and painel._ponte is None and not painel._remoto
        assert not painel.testAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    finally:
        painel.close()


def test_esconder_encerra_o_processo_e_mostrar_sobe_outro(remoto):
    painel = _painel()
    try:
        painel.show()
        primeira = _PonteFalsa.instancias[-1]
        painel.hide()
        assert primeira.parou and painel._ponte is None
        painel.show()
        assert _PonteFalsa.instancias[-1] is not primeira and painel._ponte is _PonteFalsa.instancias[-1]
    finally:
        painel.close()


def test_fora_do_wayland_nada_muda(monkeypatch):
    monkeypatch.setattr(ov.GameOverlay, "_layer_possivel", staticmethod(lambda: False))
    painel = _painel()
    try:
        assert not painel._remoto
        assert not painel.testAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    finally:
        painel.close()


def test_variavel_de_ambiente_desliga_o_modo_remoto(monkeypatch):
    monkeypatch.setenv("VANTAGE_OVERLAY_LAYER", "0")
    assert not ov.GameOverlay._layer_possivel()


# ---------------------------------------------------------------- o processo auxiliar de verdade

def _auxiliar():
    import subprocess
    from pathlib import Path

    src = str(Path(__file__).resolve().parent.parent / "src")
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONPATH": src}
    return subprocess.Popen([sys.executable, "-m", "vantage.ui.overlay_layer"], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)


def test_auxiliar_sai_sozinho_quando_o_app_morre():
    p = _auxiliar()
    try:
        assert p.stdout.readline().strip() == b"pronto"
        p.stdin.write(proto.posicao("offscreen", "top-left", 8, 30, 20)
                      + proto.quadro(30, 20, 1.0, bytes(30 * 20 * 4)))
        p.stdin.flush()
        p.stdin.close()                                  # o app morreu: a ponta do cano fecha
        assert p.wait(timeout=15) == 0
    finally:
        if p.poll() is None:
            p.kill()


def test_auxiliar_fica_vivo_enquanto_a_entrada_estiver_aberta():
    """Controle negativo do teste acima: sem fechar a entrada ele nao pode sair."""
    p = _auxiliar()
    try:
        assert p.stdout.readline().strip() == b"pronto"
        import time
        time.sleep(1.0)
        assert p.poll() is None
    finally:
        p.kill()
        p.wait(timeout=5)
