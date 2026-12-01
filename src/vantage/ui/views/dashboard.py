"""Painel principal: visao geral de tudo em uma tela, pensada para segundo monitor."""
from __future__ import annotations

import math

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QBoxLayout, QGridLayout, QHBoxLayout, QVBoxLayout, QWidget

from ... import theme
from ...core import frames as fr
from ...core import units
from ..charts import BarMeter, Gauge, Plot, Sparkline, TimeSeriesChart
from ..components import (
    Badge, Card, IconWidget, KpiStrip, MetricList, PillButton, colunas_equilibradas, dimm_color, label,
)
from ..components import linha_opcional as _linha
from .base import View, scroll_page

_KPIS = [
    ("cpu", "CPU", "%"), ("cpu_temp", "Temp. CPU", "°C"),
    ("gpu", "GPU", "%"), ("gpu_temp", "Temp. GPU", "°C"),
    ("ram", "Memória", "%"), ("vram", "VRAM", "%"),
    ("fps", "FPS", ""), ("power", "Consumo", "W"),
]

_KPI_COLORS = (theme.CPU, theme.CPU, theme.GPU, theme.GPU,
               theme.RAM, theme.DISK, theme.FPS, theme.WARN)
_BOTTLENECK_COLORS = {fr.BOTTLENECK_CPU: theme.CPU, fr.BOTTLENECK_GPU: theme.GPU}
_CARD_WIDTH = 240


class DashboardView(View):
    key = "dashboard"
    title = "Painel"
    glyph = "▦"
    subtitle = "Atividade do sistema e desempenho em jogo"

    def __init__(self, app) -> None:
        super().__init__(app)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(theme.scaled(theme.GAP))

        page, corpo = scroll_page()
        root.addWidget(page, 1)

        self.kpi = KpiStrip(_KPIS, columns=8, tile_width=119)
        for (key, _caption, _unit), color in zip(_KPIS, _KPI_COLORS, strict=True):
            self.kpi.tiles[key].set_marker(color)
        corpo.addWidget(self.kpi)

        self._insights = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self._insights.setSpacing(theme.scaled(theme.GAP))
        self._cards: dict[str, Card] = {
            "timeline": self._build_timeline(),
            "fps": self._build_fps_card(),
        }
        self._insights.addWidget(self._cards["timeline"], 5)
        self._insights.addWidget(self._cards["fps"], 3)
        corpo.addLayout(self._insights)

        self._details_heading = label("Componentes", 12, QFont.Weight.Bold, theme.TXT)
        self._details_heading.setContentsMargins(0, theme.scaled(5), 0, 0)
        corpo.addWidget(self._details_heading)

        self._grid = QGridLayout()
        self._grid.setSpacing(theme.scaled(theme.GAP))
        self._grid_keys = ("cpu", "gpu", "ram", "disk", "net")
        self._ocultos: set[str] = set()
        """Cards que a configuracao ou a maquina tiraram do painel.

        Guardado aqui, e nao lido de isHidden(): um widget recem-criado e sem
        pai responde escondido, e o grid nasceria vazio.
        """
        self._colunas = len(self._grid_keys)
        for key in self._grid_keys:
            self._cards[key] = getattr(self, f"_build_{key}")()
        self._gauges = (self.cpu_gauge, self.gpu_gauge, self.ram_gauge)
        self._relayout_cards()
        corpo.addLayout(self._grid)
        corpo.addStretch(1)

    def _relayout_cards(self) -> None:
        """Reencaixa os cards de peca contando so' os visiveis.

        Esconder um card sem refazer o grid deixa a coluna vazia no lugar: um
        buraco no meio do painel, que e' pior do que o card inutil que saiu.
        Quando eles nao cabem todos numa linha, a ultima linha, mais curta,
        divide a largura inteira entre os seus, em vez de deixar um vao.
        """
        while self._grid.count():
            self._grid.takeAt(0)
        for i in range(self._grid.columnCount()):
            self._grid.setColumnStretch(i, 0)
        visiveis = [self._cards[k] for k in self._grid_keys if k not in self._ocultos]
        self._details_heading.setVisible(bool(visiveis))
        if not visiveis:
            return
        colunas = max(1, min(self._colunas, len(visiveis)))
        linhas = math.ceil(len(visiveis) / colunas)
        sobra = len(visiveis) - (linhas - 1) * colunas
        # Unidades de coluna: as linhas cheias usam `sobra` unidades por card,
        # a ultima usa `colunas` por card, e as duas somam o mesmo total.
        unidades = colunas * sobra if 0 < sobra < colunas else colunas
        for i, card in enumerate(visiveis):
            linha, coluna = divmod(i, colunas)
            ultima = linha == linhas - 1 and sobra < colunas
            largura = colunas if ultima else (unidades // colunas)
            self._grid.addWidget(card, linha, coluna * largura, 1, largura)
        for i in range(unidades):
            self._grid.setColumnStretch(i, 1)
        self._encaixar_medidores()

    def _encaixar_medidores(self) -> None:
        """Tira os medidores circulares quando cada card fica estreito demais.

        O medidor tem largura fixa. Numa janela de notebook ele ficava e o que
        encolhia era a coluna de numeros, ate' o valor ser cortado; o medidor so'
        repete a porcentagem que a faixa do topo ja' mostra, entao e' ele que sai.
        """
        visiveis = sum(1 for k in self._grid_keys if k not in self._ocultos)
        if not visiveis:
            return
        colunas = min(self._colunas, visiveis)
        gap = theme.scaled(theme.GAP)
        por_card = (self.width() - theme.scaled(14) - gap * (colunas - 1)) / colunas
        mostrar = por_card >= theme.scaled(_CARD_WIDTH)
        for gauge in self._gauges:
            if gauge.isHidden() == mostrar:
                gauge.setVisible(mostrar)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        width = self.width() - theme.scaled(14)
        gap = theme.scaled(theme.GAP)
        limit = max(1, (width + gap) // (theme.scaled(_CARD_WIDTH) + gap))
        colunas = colunas_equilibradas(len(self._grid_keys) - len(self._ocultos), limit)
        if colunas != self._colunas:
            self._colunas = colunas
            self._relayout_cards()
        else:
            self._encaixar_medidores()
        wide = width >= theme.scaled(640)
        self._insights.setDirection(QBoxLayout.Direction.LeftToRight if wide
                                    else QBoxLayout.Direction.TopToBottom)

    def _build_timeline(self) -> Card:
        card = Card("Atividade do sistema", theme.accent_color(self.cfg.accent))
        self.chart = TimeSeriesChart([
            Plot("cpu", "CPU", theme.CPU),
            Plot("gpu", "GPU", theme.GPU),
            Plot("ram", "RAM", theme.RAM),
            Plot("vram", "VRAM", theme.DISK),
        ], y_max=100.0, height=218)
        self.chart.set_span(self.cfg.history_window)

        legend = QHBoxLayout()
        legend.setSpacing(theme.scaled(6))
        self._toggles: dict[str, PillButton] = {}
        for key, name, color in (("cpu", "CPU", theme.CPU), ("gpu", "GPU", theme.GPU),
                                 ("ram", "RAM", theme.RAM), ("vram", "VRAM", theme.DISK)):
            shown = key in self.cfg.dashboard_plots
            chip = PillButton(name, color if shown else theme.FAINT, filled=shown)
            chip.setToolTip(f"Mostrar ou ocultar {name} no gráfico")
            chip.clicked.connect(lambda k=key: self._toggle(k))
            self._toggles[key] = chip
            legend.addWidget(chip)
            if not shown:
                self.chart.toggle_plot(key)
        legend.addStretch(1)
        card.add_layout(legend)
        card.add(self.chart, 1)
        return card

    def _toggle(self, key: str) -> None:
        self.chart.toggle_plot(key)
        plot = self.chart.plot(key)
        chip = self._toggles[key]
        chip.set_color(plot.color if plot.visible else theme.FAINT, filled=plot.visible)
        self.cfg.dashboard_plots = [k for k in self._toggles
                                    if self.chart.plot(k).visible]
        self.cfg.save()

    def _build_fps_card(self) -> Card:
        card = Card("Desempenho em jogo", theme.FPS)
        self._game_idle = QWidget()
        idle = QVBoxLayout(self._game_idle)
        idle.setContentsMargins(0, 0, 0, 0)
        idle.setSpacing(theme.scaled(9))
        idle.addStretch(1)
        alignment = Qt.AlignmentFlag.AlignHCenter
        idle.addWidget(IconWidget("launcher", theme.FPS, 26), 0, alignment)
        idle.addWidget(label("Sem jogo em foco", 12, QFont.Weight.Bold), 0, alignment)
        self._idle_status = label("", 8.5, color=theme.MUTE)
        self._idle_status.setAlignment(alignment)
        self._idle_status.setWordWrap(True)
        idle.addWidget(self._idle_status)
        browse = PillButton("Abrir biblioteca", theme.FPS)
        browse.clicked.connect(lambda: self.app.show_view("launcher"))
        idle.addWidget(browse, 0, alignment)
        idle.addStretch(1)
        self._game_idle.setMinimumHeight(theme.scaled(175))
        card.add(self._game_idle, 1)

        self._game_active = QWidget()
        active = QVBoxLayout(self._game_active)
        active.setContentsMargins(0, 0, 0, 0)
        active.setSpacing(theme.scaled(7))
        card.add(self._game_active, 1)
        self._game_active.hide()
        self._fps_color = theme.MUTE

        hero = QHBoxLayout()
        hero.setSpacing(theme.scaled(12))
        col = QVBoxLayout()
        col.setSpacing(0)
        self.fps_value = label("—", 44, QFont.Weight.Bold, theme.MUTE, theme.FONT_DISPLAY)
        cap = label("FPS", 8, QFont.Weight.Bold, theme.FAINT)
        col.addWidget(self.fps_value)
        col.addWidget(cap)
        hero.addLayout(col)
        hero.addStretch(1)

        self.lows = MetricList([("avg", "Média"), ("low1", "1% Low"),
                                ("ft", "Frametime")])
        self.lows.setMinimumWidth(theme.scaled(132))
        hero.addWidget(self.lows)
        active.addLayout(hero)

        chips = QGridLayout()
        chips.setSpacing(theme.scaled(6))
        self.bottleneck = Badge("—", theme.FAINT)
        self.smooth_badge = Badge("—", theme.FAINT)
        self.sync_badge = Badge("—", theme.FAINT)
        for index, badge in enumerate((self.bottleneck, self.smooth_badge, self.sync_badge)):
            chips.addWidget(badge, index // 2, index % 2, Qt.AlignmentFlag.AlignLeft)
        chips.setColumnStretch(2, 1)
        active.addLayout(chips)

        # Frametime cru vira uma cerca de espetos: cada quadro ruim e' uma barra
        # inteira, e o desenho conta mais sobre densidade do que sobre a jogada.
        # Aqui vale a mesma leitura do overlay: linha de FPS por segundo, com os
        # lows por baixo, que e' onde a queda aparece.
        self.fps_chart = TimeSeriesChart([
            Plot("fps", "FPS", theme.FPS),
            Plot("low", "1% low", theme.WARN, width=1.4),
        ], y_max=None, height=118, unit="")
        self.fps_chart.set_span(self.cfg.history_window)
        active.addWidget(self.fps_chart, 1)
        return card

    def _build_cpu(self) -> Card:
        card = Card("CPU", theme.CPU)
        row = QHBoxLayout()
        row.setSpacing(theme.scaled(10))
        self.cpu_gauge = Gauge(theme.CPU, 96)
        row.addWidget(self.cpu_gauge)
        self.cpu_rows = MetricList([("temp", "Temp"), ("freq", "Clock"),
                                    ("watts", "Potência"), ("volts", "Tensão"),
                                    ("fan", "Ventoinha")])
        row.addWidget(self.cpu_rows, 1)
        card.add_layout(row)
        self.cpu_spark = Sparkline(theme.CPU, 30, fixed_max=100)
        card.add(self.cpu_spark)
        return card

    def _build_gpu(self) -> Card:
        card = Card("GPU", theme.GPU)
        row = QHBoxLayout()
        row.setSpacing(theme.scaled(10))
        self.gpu_gauge = Gauge(theme.GPU, 96)
        row.addWidget(self.gpu_gauge)
        self.gpu_rows = MetricList([("temp", "Temp"), ("freq", "Clock"),
                                    ("watts", "Potência"), ("volts", "Tensão"),
                                    ("vram", "VRAM"), ("vram_temp", "Temp VRAM")])
        row.addWidget(self.gpu_rows, 1)
        card.add_layout(row)
        self.gpu_spark = Sparkline(theme.GPU, 30, fixed_max=100)
        card.add(self.gpu_spark)
        return card

    def _build_ram(self) -> Card:
        card = Card("Memória", theme.RAM)
        row = QHBoxLayout()
        row.setSpacing(theme.scaled(10))
        self.ram_gauge = Gauge(theme.RAM, 96)
        row.addWidget(self.ram_gauge)
        self.ram_rows = MetricList([("used", "Em uso"), ("avail", "Disponível"),
                                    ("jogo", "Jogo em foco"), ("temp", "Temp"),
                                    ("freq", "Frequência"), ("swap", "Paginação")])
        row.addWidget(self.ram_rows, 1)
        card.add_layout(row)
        self.ram_spark = Sparkline(theme.RAM, 30, fixed_max=100)
        card.add(self.ram_spark)
        return card

    def _build_disk(self) -> Card:
        card = Card("Armazenamento", theme.DISK)
        self.disk_rows = MetricList([("used", "Sistema"), ("temp", "Temp"),
                                     ("read", "Leitura"), ("write", "Escrita")])
        card.add(self.disk_rows)
        self.disk_bar = BarMeter(theme.DISK)
        card.add(self.disk_bar)
        self.disk_spark = Sparkline(theme.DISK, 34)
        card.add(self.disk_spark, 1)
        return card

    def _build_net(self) -> Card:
        card = Card("Rede", theme.NET)
        self.net_rows = MetricList([("dl", "Download"), ("ul", "Upload"),
                                    ("ping", "Ping"), ("jitter", "Jitter")])
        card.add(self.net_rows)
        self.net_spark = Sparkline(theme.NET, 46)
        card.add(self.net_spark, 1)
        return card

    def on_settings_changed(self) -> None:
        wanted = set(self.cfg.dash_cards)
        for key, card in self._cards.items():
            card.setVisible(key in wanted)
        self._ocultos = {k for k in self._grid_keys if k not in wanted}
        self._relayout_cards()
        self.fps_chart.setVisible("frametime" in wanted)
        self.chart.configure(legend=False, **self.chart_config())
        self.chart.set_span(self.cfg.history_window)
        self._cards["timeline"].set_hint(f"Últimos {self.cfg.history_window} s")
        self.fps_chart.configure(**self.chart_config())
        self.fps_chart.set_span(self.cfg.history_window)
        for spark in (self.cpu_spark, self.gpu_spark, self.ram_spark,
                      self.disk_spark, self.net_spark):
            spark.configure(self.cfg.smooth_lines)

    def _ajustar_disponivel(self, d: dict, gpu: dict) -> None:
        """Mostra so' o que essa maquina tem como medir.

        Sem LibreHardwareMonitor nao ha' temperatura nem potencia; sem GPU
        dedicada nao ha' VRAM. Deixar esses tiles no lugar, eternamente com
        travessao, e' informacao que nao informa; e' o que faz o app parecer
        quebrado em quem so' nao tem o sensor.
        """
        tem_gpu = bool(gpu)
        visiveis = ["cpu", "ram", "fps"]
        if d.get("cpu_temp") is not None:
            visiveis.append("cpu_temp")
        if tem_gpu:
            visiveis.append("gpu")
            if gpu.get("temp") is not None:
                visiveis.append("gpu_temp")
            if gpu.get("vram_total"):
                visiveis.append("vram")
        if d.get("cpu_watts") is not None or gpu.get("watts") is not None:
            visiveis.append("power")
        self.kpi.show_only(visiveis)
        mostrar_gpu = tem_gpu and "gpu" in self.cfg.dash_cards
        if ("gpu" not in self._ocultos) != mostrar_gpu:
            self._cards["gpu"].setVisible(mostrar_gpu)
            if mostrar_gpu:
                self._ocultos.discard("gpu")
            else:
                self._ocultos.add("gpu")
            self._relayout_cards()

    def on_system(self, d: dict) -> None:
        if not d:
            return
        h = self.history
        gpu = d.get("gpu") or {}
        self._ajustar_disponivel(d, gpu)

        for key, values in (("cpu", h.values("cpu_pct")), ("gpu", h.values("gpu_pct")),
                            ("ram", h.values("ram_pct")), ("vram", h.values("vram_pct"))):
            self.chart.set_values(key, values)
        self.chart.refresh()

        self.fps_chart.set_values("fps", h.values("fps"))
        self.fps_chart.set_values("low", h.values("fps_low1"))
        self.fps_chart.refresh()

        cpu = d.get("cpu_pct", 0.0)
        ct = d.get("cpu_temp")
        self.kpi.set("cpu", f"{cpu:.0f}", theme.load_color(cpu),
                     f"{d.get('cpu_mhz', 0) / 1000:.2f} GHz" if d.get("cpu_mhz") else "")
        self.kpi.set("cpu_temp", units.integer(ct), theme.temp_color(ct),
                     self.app.stats.fmt("cpu_temp", 0, "°"))
        gu = gpu.get("usage")
        gt = gpu.get("temp")
        self.kpi.set("gpu", units.integer(gu), theme.load_color(gu),
                     f"{gpu.get('freq', 0)} MHz" if gpu.get("freq") else "")
        self.kpi.set("gpu_temp", units.integer(gt), theme.temp_color(gt),
                     self.app.stats.fmt("gpu_temp", 0, "°"))
        rp = d.get("ram_pct")
        self.kpi.set("ram", units.integer(rp), theme.load_color(rp),
                     f"{d.get('ram_used', 0):.1f} / {d.get('ram_total', 0):.0f} GB")
        vp = gpu.get("vram_pct")
        self.kpi.set("vram", units.integer(vp), theme.load_color(vp),
                     units.mib_pair(gpu.get("vram_used"), gpu.get("vram_total")))
        total_w = (d.get("cpu_watts") or 0) + (gpu.get("watts") or 0)
        self.kpi.set("power", f"{total_w:.0f}" if total_w else units.DASH, theme.TXT,
                     f"CPU {units.watts(d.get('cpu_watts'), 0)} · GPU "
                     f"{units.watts(gpu.get('watts'), 0)}")

        self.cpu_gauge.set_value(cpu, units.temp(ct), theme.load_color(cpu))
        _linha(self.cpu_rows, "temp", ct, units.temp, theme.temp_color)
        self.cpu_rows.set("freq", units.clock(d.get("cpu_mhz")))
        _linha(self.cpu_rows, "watts", d.get("cpu_watts"), units.watts, theme.TXT)
        # Linha sem sensor some em vez de virar travessao: o Vcore so' aparece
        # depois de o rail ser identificado, e nem toda placa entrega um.
        _linha(self.cpu_rows, "volts", d.get("cpu_volts"),
               lambda v: f"{v:.3f} V", theme.TXT)
        _linha(self.cpu_rows, "fan", d.get("cpu_fan"), units.rpm, theme.TXT)
        self.cpu_spark.set_values(h.values("cpu_pct"))

        self.gpu_gauge.set_value(gu, units.temp(gt), theme.load_color(gu))
        _linha(self.gpu_rows, "temp", gt, units.temp, theme.temp_color)
        _linha(self.gpu_rows, "freq", gpu.get("freq"), units.mhz, theme.TXT)
        gw = gpu.get("watts")
        _linha(self.gpu_rows, "watts", gw,
               lambda value: ("~" if gpu.get("watts_estimated") else "") + units.watts(value, 0),
               theme.TXT)
        _linha(self.gpu_rows, "volts", gpu.get("volts"), lambda v: f"{v:.3f} V", theme.TXT)
        # Mesma regra do tile: sem os dois sensores de memoria a linha some, em
        # vez de repetir um travessao que se le' como defeito da placa.
        _linha(self.gpu_rows, "vram", gpu.get("vram_pct"),
               lambda _v: units.mib_pair(gpu.get("vram_used"), gpu.get("vram_total")),
               theme.load_color)
        _linha(self.gpu_rows, "vram_temp", gpu.get("temp_vram"), units.temp,
               theme.vram_temp_color)
        self.gpu_spark.set_values(h.values("gpu_pct"))

        self.ram_gauge.set_value(rp, units.gib(d.get("ram_used")), theme.load_color(rp))
        self.ram_rows.set("used", f"{d.get('ram_used', 0):.1f} / {d.get('ram_total', 0):.0f} GB")
        self.ram_rows.set("avail", units.gib(d.get("ram_avail")))
        # Private bytes, e nao o working set: o Windows poda o residente quando a
        # janela perde o foco, e num alt-tab o numero afundaria sem o jogo ter
        # liberado nada. A linha inteira some quando nao ha' jogo em foco.
        _linha(self.ram_rows, "jogo", d.get("game_ram_private"),
               lambda v: units.gib(v / 1024), theme.RAM)
        self.ram_rows.set_label("jogo", d.get("game_name") or "Jogo em foco")
        _linha(self.ram_rows, "temp", d.get("ram_temp"), units.temp, dimm_color(d))
        _linha(self.ram_rows, "freq", d.get("ram_freq"), units.mhz, theme.TXT)
        self.ram_rows.set("swap", f"{d.get('swap_used', 0):.1f} GB",
                          theme.load_color(d.get("swap_pct")))
        self.ram_spark.set_values(h.values("ram_pct"))

        self.disk_rows.set("used", f"{d.get('disk_used', 0):.0f} / "
                                   f"{d.get('disk_total', 0):.0f} GB")
        nt = d.get("nvme_temp")
        _linha(self.disk_rows, "temp", nt, units.temp, theme.temp_color)
        self.disk_rows.set("read", units.rate(d.get("disk_r")))
        self.disk_rows.set("write", units.rate(d.get("disk_w")))
        self.disk_bar.set_value(d.get("disk_pct"), theme.load_color(d.get("disk_pct")))
        self.disk_spark.set_values([a + b for a, b in
                                    zip(h.values("disk_r"), h.values("disk_w"), strict=False)])

        self.net_rows.set("dl", units.rate(d.get("net_dl")))
        self.net_rows.set("ul", units.rate(d.get("net_ul")))
        ping = d.get("ping_ms")
        self.net_rows.set("ping", units.ms(ping, 0), theme.ping_color(ping))
        self.net_rows.set("jitter", units.ms(d.get("ping_jitter"), 1))
        self.net_spark.set_values([a + b for a, b in
                                   zip(h.values("net_dl"), h.values("net_ul"), strict=False)])

    def on_fps(self) -> None:
        stream = self.app.active_stream()
        active = stream is not None
        if self._game_active.isHidden() == active:
            self._game_active.setVisible(active)
            self._game_idle.setVisible(not active)
        if stream is None:
            self.kpi.set("fps", units.DASH, theme.MUTE, "Sem jogo em foco")
            self._cards["fps"].set_hint("")
            hint = self.app.fps_hint()
            if hint.startswith(("nenhum jogo", "aguardando um jogo")):
                hint = "Abra um jogo para ver FPS e tempo de quadro."
            self._idle_status.setText(hint[:1].upper() + hint[1:])
            return

        m = stream.metrics
        now = m.fps_now or m.fps_avg
        color = theme.fps_color(now)
        self.kpi.set("fps", units.integer(now), color, f"1% low {units.integer(m.low_1)}")
        self.fps_value.setText(units.integer(now))
        if color != self._fps_color:
            self._fps_color = color
            self.fps_value.setStyleSheet(f"color: {color};")
        self._cards["fps"].set_hint(stream.app or "Jogo em foco")
        self.lows.set("avg", units.integer(m.fps_avg), theme.fps_color(m.fps_avg))
        self.lows.set("low1", units.integer(m.low_1), theme.fps_color(m.low_1))
        self.lows.set("ft", units.ms(m.ft_avg, 2), theme.frametime_color(m.ft_avg))

        self.bottleneck.update_badge(f"Gargalo: {m.bottleneck}",
                                     _BOTTLENECK_COLORS.get(m.bottleneck, theme.MUTE))
        self.bottleneck.setToolTip(m.bottleneck_detail)
        self.smooth_badge.setVisible(m.smoothness is not None)
        if m.smoothness is not None:
            self.smooth_badge.update_badge(f"Fluidez {m.smoothness:.0f}", theme.score_color(m.smoothness))
        self.smooth_badge.setToolTip(
            f"Variação típica entre quadros vizinhos: {m.ft_jitter:.2f} ms"
            if m.ft_jitter is not None else "")
        sync_known = stream.sync_interval is not None and stream.sync_interval >= 0
        self.sync_badge.setVisible(sync_known)
        if sync_known:
            self.sync_badge.update_badge(
                "VSync ligado" if stream.vsync else "VSync desligado",
                theme.WARN if stream.vsync else theme.OK)
