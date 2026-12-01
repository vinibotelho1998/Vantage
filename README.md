# Vantage

Monitor de hardware e desempenho em jogos para Windows e Linux. O painel reúne CPU, GPU, memória, disco, rede, sensores e processos. Também mede FPS e frametimes por jogo, pelo PresentMon no Windows e por um layer Vulkan no Linux.

[![Build](https://github.com/vinibotelho1998/Vantage/actions/workflows/release.yml/badge.svg)](https://github.com/vinibotelho1998/Vantage/actions/workflows/release.yml)
![Python](https://img.shields.io/badge/python-3.12%2B-blue)
![Platform](https://img.shields.io/badge/platform-Linux%20%7C%20Windows-0078D6)
![UI](https://img.shields.io/badge/UI-PySide6-41CD52)
![License](https://img.shields.io/badge/license-MIT-green)

[Baixar para Linux (fontes e lançador)](https://github.com/vinibotelho1998/Vantage/releases) · [Baixar o instalador Windows](https://github.com/vinibotelho1998/Vantage/releases/latest)

<p align="center">
  <img src="docs/images/panel.png" alt="Painel do Vantage">
</p>

<p align="center">
  <img src="docs/images/gaming.png" alt="Tela de jogos com frametime, lows e gargalo">
</p>

## Linux

Nas [releases](https://github.com/vinibotelho1998/Vantage/releases), baixe
**Vantage-linux.tar.gz** e **Vantage-linux.sha256** da mesma versão.
O pacote contém os fontes e o lançador e requer Python 3.12 ou superior com venv e pip.

```sh
sha256sum -c Vantage-linux.sha256
tar -xzf Vantage-linux.tar.gz
cd Vantage
python3 -m venv .venv
.venv/bin/pip install -e .
./Vantage.sh
```

Nas próximas aberturas, use `./Vantage.sh`. O lançador usa o ambiente local `.venv`.

O painel Qt reúne CPU, GPU, memória, armazenamento, rede e processos. Em Linux,
ele usa a telemetria disponível em hwmon, RAPL, DRM/sysfs e NVML. Você pode acompanhar
sensores como potência do processador, hotspot e temperatura da VRAM, uso de VRAM do
jogo e pressão de recursos (PSI). A aba **Sensores** permite fixar medições e exportar CSV.

Na aba **Controle**, selecione um controle USB ou Bluetooth para testar botões e
eixos. Na aba **Jogos**, procure nas bibliotecas Steam ou adicione um executável
Linux. A biblioteca mostra o estado da partida, a tela selecionada e o áudio HDMI.
Big Picture usa o cliente Steam. As configurações e relatórios ficam em
`$XDG_DATA_HOME/Vantage` (por padrão `~/.local/share/Vantage`).

No KDE Plasma com Wayland e KScreen, a aba **Telas** mostra os monitores conectados
e permite ajustar disposição, tela principal, resolução, frequência, escala e
orientação. Em **Tela para jogar**, você pode guardar um modo temporário que o
KDE anuncie para aquela tela, como 3840 × 2160 a 120 Hz. Ao iniciar pelo Vantage,
ele liga a TV se necessário, move a janela reconhecida do jogo pelo KWin e restaura
a disposição anterior ao fim da sessão. **Usar só a tela de jogo** desativa os
demais monitores durante a partida. **Voltar para a mesa** e **Super + Ctrl + Shift + T**
restauram o arranjo antes de fechar o jogo. O Vantage tenta recuperar o mesmo
arranjo quando reabre após uma interrupção.

**Enviar só o áudio do jogo à TV (HDMI)** encaminha a sessão à saída identificada
pelo PipeWire e recupera o encaminhamento quando o HDMI recria a saída.

O benchmark de disco mede leitura e escrita sequencial e aleatória em partições
locais graváveis. Usa um arquivo temporário e indica quando o sistema de arquivos
exige medir com cache. Limpeza de memória, perfis de monitor e modo mouse pelo
controle usam o backend Windows, assim como ETW, XInput e LibreHardwareMonitor.

O FPS e os frametimes por jogo vêm de um layer Vulkan do próprio Vantage, em
`src/vantage/native/`. Na primeira abertura ele é compilado (precisa de `cc`) e
registrado em `$XDG_DATA_HOME/vulkan/implicit_layer.d`. O layer só grava enquanto o
Vantage está aberto e vale para jogos abertos depois dele, então um jogo que já estava
rodando precisa ser reiniciado. Cobre Vulkan, Proton e DXVK; jogo OpenGL nativo não
aparece na captura de FPS. `DISABLE_VANTAGE_LAYER=1` desliga o layer para um processo.
No Plasma (Wayland), o overlay acompanha somente o jogo em foco, inclusive quando
ele muda de tela ou escala. Trocar para outro aplicativo oculta o overlay.
O `layer-shell-qt` permite desenhar o overlay por cima de jogos em tela cheia.
`VANTAGE_OVERLAY_LAYER=0` usa a janela comum.
O benchmark e o histórico de sessões usam os quadros Vulkan para calcular FPS,
1% low e frametimes. A exibição depende da captura disponível para cada jogo.

Para testar a interface com configurações temporárias e sensores reais:

```sh
QT_QPA_PLATFORM=offscreen PYTHONPATH=src .venv/bin/python scripts/smoke_linux.py
```

### CI e distribuição Linux

O GitHub Actions testa o núcleo e abre as telas no Ubuntu 24.04 em pull requests e
pushes para main. Cada build Linux gera um pacote de fontes e lançador
`Vantage-linux.tar.gz` e seu SHA-256. Uma tag `vX.Y.Z` que corresponda à versão
do projeto publica esses arquivos em Releases. Para usar o pacote extraído,
instale as dependências com os comandos desta seção e execute `./Vantage.sh`.

Se a tag apontar para um commit automático marcado com `[skip ci]`, abra
**Actions → Linux → Run workflow** e selecione a tag para iniciar a publicação.
Pela linha de comando, use `gh workflow run linux.yml --ref vX.Y.Z`.

## O que ele faz no Windows

**Captura de FPS que não desiste.** O motor roda em três camadas independentes:
supervisor, leitor e agregador. O leitor só faz parsing do CSV do PresentMon; toda
a estatística acontece fora do caminho crítico, 4× por segundo. Se a sessão ETW
cair, o jogo fechar o swapchain ou o driver reiniciar, o supervisor detecta e sobe
tudo de novo sozinho, com backoff. Um watchdog ainda vigia o jogo em foco: se ele
está em tela cheia e não sai nenhum frame em 20 s, a captura reinicia sem você
precisar fazer nada.

**Métricas que um entusiasta realmente usa:**

| Métrica | Como é calculada |
| --- | --- |
| FPS atual | média dos frametimes da última janela (0,5 / 1 / 2 s), não `1000/último frame`: por isso o número para de tremer |
| FPS médio | `1000 / média dos frametimes` da janela de análise |
| 1% e 0.1% low | média dos piores 1% / 0.1% frames, o mesmo critério usado em análises de hardware |
| P1 / P0.1 | percentis 99 e 99.9 do frametime, para comparar com ferramentas que usam percentil |
| Stutter | % de frames acima de 1,5× a mediana |
| Engasgos | frames acima de 50 ms ou 3× a mediana |
| Consistência | coeficiente de variação do frametime, normalizado em 0–100 |
| Fluidez | nota composta: consistência + distância do 1% low + penalidade por engasgo |
| Gargalo | compara `CPUBusy` e `GPUBusy` por frame: CPU, GPU, limitado por VSync/cap ou balanceado |
| Latência | render latency e clique → tela (click-to-photon), direto do PresentMon 2 |
| Quadros descartados | frames que nunca chegaram ao display |

**Gráficos que mostram o que aconteceu.** As linhas usam interpolação cúbica
monotona (Fritsch–Carlson): curva lisa que nunca inventa um pico que não existe
nos dados. Quando há mais amostras que pixels, cada coluna desenha a faixa entre
o mínimo e o máximo daquele intervalo: um spike de um frame continua visível com
5 minutos de histórico na tela. A escala vertical se ajusta com transição
amortecida, então o gráfico não pula a cada novo máximo. Passe o mouse para ler
os valores exatos de qualquer ponto.

**Telas:**

- **Painel:** visão geral com KPIs, linha do tempo multi-série, jogo em foco com
  frametime ao vivo e cards de CPU/GPU/RAM/disco/rede.
- **Jogos:** frametime em destaque, FPS ao longo do tempo, histograma de FPS,
  curva de percentis, entrega de quadros, latência, gargalo e estatísticas da sessão.
- **CPU:** uso e temperatura, frequência, potência, grade de núcleos com clock por
  thread, dados do processador e top processos.
- **GPU:** carga, VRAM, clocks, potência, PCIe, encoder/decoder e os motivos de
  throttle relatados pelo driver.
- **Memória & Disco:** RAM, cache, swap, atividade de I/O e um card por unidade
  com temperatura e vida útil.
- **Rede:** throughput, latência, jitter, perda e volume acumulado.
- **Sensores:** a árvore inteira do LibreHardwareMonitor com atual/mín/méd/máx e
  exportação para CSV.
- **Processos:** quem está comendo CPU e memória, com o jogo destacado.
- **Benchmark:** corrida cronometrada, resultado completo, comparação com corridas
  anteriores e exportação dos frametimes.

**Ainda:** overlay in-game click-through configurável, alertas de temperatura e
uso na bandeja, atalhos globais, tema com cor de destaque, escala de interface e
janela sem moldura com redimensionamento e snap nativos do Windows.

<p align="center">
  <img src="docs/images/overlay.png" alt="Overlay in-game" height="170">
  &nbsp;&nbsp;&nbsp;
  <img src="docs/images/settings.png" alt="Configurações" height="170">
</p>

## Atalhos

| Atalho | Ação |
| --- | --- |
| `Ctrl+Alt+R` | zera as estatísticas da sessão |
| `Ctrl+Alt+O` | liga/desliga o overlay |
| `Ctrl+Alt+B` | inicia/para o benchmark |

## Instalação no Windows

Baixe o **Vantage-Setup.exe** da [última release](https://github.com/vinibotelho1998/Vantage/releases/latest),
execute e pronto. O instalador leva o app, o LibreHardwareMonitor, o PresentMon e
instala sozinho o que faltar de runtime. Não precisa de Python nem do repositório.

O instalador se chama **Vantage**, com assistente em português, licença,
atalho opcional na área de trabalho e desinstalador que pergunta se você quer
manter suas configurações.

Para gerar o instalador você mesmo, a partir de um clone limpo:

```powershell
.\BUILD.bat
```

Ele acha o Python, monta um ambiente próprio, baixa o que falta (inclusive uma
cópia local do Inno Setup, sem instalar nada no sistema) e entrega
`dist\Vantage-Setup.exe`, o arquivo único para mandar para outra pessoa.

## Requisitos

- Windows 10/11 x64
- [.NET Desktop Runtime](https://dotnet.microsoft.com/download) 6 e 8 (LibreHardwareMonitor)
- Visual C++ Redistributable x64
- Executar como administrador (sensores de CPU/placa e captura de FPS)

O instalador cuida das dependências de runtime automaticamente.

## Desenvolvimento

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"

.\.venv\Scripts\pythonw.exe -m vantage            # executa o app
.\.venv\Scripts\python.exe -m pytest               # testes
.\.venv\Scripts\python.exe -m ruff check src tests # lint
.\.venv\Scripts\python.exe scripts\check_env.py    # valida a stack
.\.venv\Scripts\python.exe scripts\smoke_ui.py     # monta e pinta todas as telas
.\.venv\Scripts\python.exe scripts\smoke_fps.py    # motor de FPS contra o PresentMon real
.\.venv\Scripts\python.exe scripts\preview.py      # regenera as imagens do README
```

771 testes cobrem a engine de FPS, séries e métricas, telas, gerenciador de
monitores, controle e sessões, a maioria sem depender de display nem hardware
real.

## Arquitetura

A engine é independente da interface e testável sem display. As views são burras:
recebem um snapshot pronto e desenham; só a tela visível é atualizada, então
manter o app aberto custa quase nada.

```
src/vantage/
├── __main__.py          entrada (eleva admin, sobe engine + UI)
├── app.py               controlador: timers, seleção do jogo, alertas, benchmark
├── config.py            Settings tipado e validado, em %APPDATA%/Vantage
├── theme.py             design tokens: paleta, tipografia, escalas de cor
├── core/
│   ├── frames.py        métricas de frame (lows, percentis, stutter, gargalo)
│   ├── series.py        séries temporais, acumulador mín/méd/máx, EMA
│   ├── units.py         formatação de grandezas
│   └── export.py        relatórios CSV
├── sensors/
│   ├── fps.py           PresentMon 2: supervisor + leitor + agregador
│   ├── lhm.py           LibreHardwareMonitor (curado + árvore completa)
│   ├── gpu.py           NVML: clocks, VRAM, PCIe, throttle, potência
│   ├── collector.py     snapshot unificado por ciclo
│   ├── procs.py         monitor de processos
│   └── net.py           latência, jitter e perda
├── platform/            win32: admin, fullscreen, click-through, hotkeys
└── ui/
    ├── main_window.py   chrome próprio, barra lateral, pilha de telas
    ├── charts.py        linhas suaves, envelope mín/máx, gauges, histograma
    ├── components.py    cards, tiles, linhas de métrica, badges
    ├── views/           dashboard · gaming · cpu · gpu · memory · network ·
    │                    sensors · processes · benchmark
    ├── overlay.py       overlay in-game
    ├── settings.py      configurações por abas
    └── tray.py          bandeja do sistema
```

## Build

```powershell
.\BUILD.bat                                     # instalador completo
powershell -File packaging\build.ps1 -SemInstalador # so' a pasta dist\Vantage
```

A arte do assistente é gerada por `scripts/make_installer_art.py` a partir do
tema do app e fica versionada em `packaging/assets`. A versão do instalador sai
de `src/vantage/__init__.py`, então não há número
para atualizar em dois lugares. Todo push na `main` também gera o instalador
pelo GitHub Actions e publica na release `latest`.

## Tecnologias

[PySide6](https://doc.qt.io/qtforpython/) · [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor) · [PresentMon](https://github.com/GameTechDev/PresentMon) · [psutil](https://github.com/giampaolo/psutil) · [nvidia-ml-py](https://github.com/NVIDIA/nvidia-ml-py) · [pythonnet](https://github.com/pythonnet/pythonnet)

## Licença

[MIT](LICENSE).

O código deste projeto é MIT. `vendor/lhm` (LibreHardwareMonitor, MPL 2.0) e
`tools` (PresentMon, MIT) trazem binários de terceiros redistribuídos sem
modificação, cada um com sua licença original na própria pasta.

O instalador pede aceite dos [TERMOS_DE_USO.txt](TERMOS_DE_USO.txt), que
cobrem o privilégio de administrador exigido e a instalação do driver
PawnIO, além da licença MIT.

O apanhado de tudo que vem de terceiros está no [NOTICE.md](NOTICE.md).
