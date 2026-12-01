"""Grafico de frametime do overlay: linha crua e drops que saltam aos olhos."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from vantage import theme  # noqa: E402
from vantage.ui.charts import FrametimeGraph  # noqa: E402

_app = QApplication.instance() or QApplication([])


def _imagem(valores, largura=240, altura=60) -> QImage:
    g = FrametimeGraph(theme.FPS, height=altura)
    g.resize(largura, altura)
    g.set_values(valores)
    return g.grab().toImage().convertToFormat(QImage.Format.Format_ARGB32)


def _cor_perto(img: QImage, alvo: str, tolerancia: int = 40) -> int:
    """Quantos pixels tem uma cor proxima de `alvo`, ignorando o alfa."""
    c = QColor(alvo)
    achados = 0
    for y in range(img.height()):
        for x in range(img.width()):
            p = img.pixelColor(x, y)
            perto = (abs(p.red() - c.red()) < tolerancia and abs(p.green() - c.green()) < tolerancia
                     and abs(p.blue() - c.blue()) < tolerancia)
            if p.alpha() > 200 and perto:
                achados += 1
    return achados


def test_gravidade_exige_razao_e_diferenca_juntas():
    g = FrametimeGraph.gravidade
    assert g(6.0, 6.0) == 0
    assert g(3.0, 2.0) == 0               # 1,5x, mas 1 ms: ninguem sente
    assert g(11.0, 8.3) == 0              # 2,7 ms acima: abaixo do minimo
    assert g(14.0, 8.3) == 1              # 1,7x e +5,7 ms: drop
    assert g(25.0, 8.3) == 2              # 3x e +16,7 ms: grave
    assert g(40.0, 16.7) == 1             # 2,4x, mas abaixo de 2,5x: so' drop


def test_trecho_estavel_nao_tem_cor_de_alerta():
    img = _imagem([8.0 + (i % 3) * 0.2 for i in range(600)])
    assert _cor_perto(img, theme.WARN) == 0 and _cor_perto(img, theme.BAD) == 0
    assert _cor_perto(img, theme.FPS) > 100                    # a linha esta' la


def test_drop_ganha_barra_e_cor_de_alerta():
    ms = [8.0] * 600
    ms[300] = 20.0                                             # 2,5x: drop grave
    img = _imagem(ms)
    assert _cor_perto(img, theme.BAD) > 40                     # barra + marca no pico


def test_drop_leve_fica_em_ambar_e_o_grave_em_vermelho():
    leve = [8.0] * 600
    leve[300] = 13.0                                           # 1,6x e +5 ms
    img = _imagem(leve)
    assert _cor_perto(img, theme.WARN) > 20 and _cor_perto(img, theme.BAD) == 0


def test_o_pico_nao_some_quando_ha_mais_quadros_que_colunas():
    """Controle: 5000 quadros em ~240 colunas; o pior de cada coluna e' o que vale."""
    ms = [8.0] * 5000
    ms[2711] = 60.0
    img = _imagem(ms)
    assert _cor_perto(img, theme.BAD) > 40


def test_poucos_dados_so_desenham_a_caixa():
    img = _imagem([8.0])
    assert _cor_perto(img, theme.FPS) == 0 and _cor_perto(img, theme.WARN) == 0


def test_valores_invalidos_sao_descartados():
    g = FrametimeGraph(theme.FPS)
    g.set_values([8.0, float("nan"), -1.0, 0.0, 9.0])
    assert g._ms == [8.0, 9.0]


# ---------------------------------------------------------------- liso ou nao

def _veredito(ms):
    g = FrametimeGraph(theme.FPS)
    g.set_values(ms)
    return g.veredito()


def test_veredito_liso_irregular_e_engasgando():
    estavel = [8.3 + (i % 5) * 0.1 for i in range(900)]
    assert _veredito(estavel) == ("liso", 0)

    leve = list(estavel)
    leve[400] = 14.0                                           # um drop leve
    assert _veredito(leve) == ("irregular", 1)

    grave = list(estavel)
    grave[400] = 40.0                                          # um unico engasgo ja' conta
    assert _veredito(grave) == ("engasgando", 2)

    muitos = list(estavel)
    for i in range(0, 900, 40):                                # 2,5% dos quadros em drop leve
        muitos[i] = 14.0
    assert _veredito(muitos) == ("engasgando", 2)


def test_veredito_espera_dados_suficientes():
    assert _veredito([8.0] * 10) == ("", 0)


def test_drop_pinta_a_faixa_inteira_ate_o_topo_da_caixa():
    liso = _imagem([8.0] * 600, altura=80)
    ms = [8.0] * 600
    ms[300] = 30.0
    com_drop = _imagem(ms, altura=80)
    topo = 6                                                   # perto da borda de cima, longe da linha
    colunas = [x for x in range(40, 200)
               if com_drop.pixelColor(x, topo).red() > liso.pixelColor(x, topo).red() + 12]
    assert colunas, "a faixa do drop nao chegou ao topo"
    assert max(colunas) - min(colunas) >= 4                    # faixa larga, nao um fio


def test_veredito_aparece_no_canto_da_caixa_na_cor_do_nivel():
    liso = _imagem([8.0] * 600, largura=300)
    ms = [8.0] * 600
    ms[300] = 40.0
    grave = _imagem(ms, largura=300)

    def pixels_do_texto(img, vermelho: bool) -> int:
        achados = 0
        for x in range(200, 296):                              # canto direito: onde fica o veredito
            for y in range(2, 18):
                c = img.pixelColor(x, y)
                if vermelho and c.red() > 200 and c.green() < 140 and c.blue() < 140:
                    achados += 1
                if not vermelho and c.green() > 170 and c.red() < 120:
                    achados += 1
        return achados

    assert pixels_do_texto(liso, vermelho=False) > 10 and pixels_do_texto(liso, vermelho=True) == 0
    assert pixels_do_texto(grave, vermelho=True) > 10 and pixels_do_texto(grave, vermelho=False) == 0
