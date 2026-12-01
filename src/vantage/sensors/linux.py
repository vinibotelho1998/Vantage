"""Telemetria Linux sem elevação: hwmon, DRM e CPUFreq."""
import math
import re
import time
from dataclasses import dataclass
from pathlib import Path

import psutil
from .lhm import SensorNode


def _text(path):
    try:
        return path.read_text().strip()
    except OSError:
        return ""


def _number(path, scale=1):
    try:
        return int(_text(path)) / scale
    except ValueError:
        return None


# Nome que o kernel da' ao chip (hwmon/name) para um titulo que a pessoa entende. O
# que nao esta' aqui aparece com o nome cru, como antes.
_CHIPS = (
    (re.compile(r"k10temp|zenpower"), "CPU AMD ({chip})"),
    (re.compile(r"coretemp"), "CPU Intel ({chip})"),
    (re.compile(r"gigabyte_wmi|asus_wmi|asus-ec-sensors|msi_wmi"), "Placa-mãe ({chip})"),
    (re.compile(r"nct\d+|it8\d+|w83\d+|f718\d+"), "Super I/O da placa-mãe ({chip})"),
    (re.compile(r"acpitz"), "Zona térmica ACPI"),
    (re.compile(r"r8169|r8125|igc|e1000e|igb|ixgbe|atlantic|tg3"), "Ethernet ({chip})"),
    (re.compile(r"iwlwifi|mt79\d+|mt76\w*|ath\d+k|rtw\w+|brcmfmac"), "Wi-Fi ({chip})"),
    (re.compile(r"prom\d+_xhci|xhci"), "Controlador USB ({chip})"),
    (re.compile(r"spd5118|jc42|ee1004"), "Memória RAM ({chip})"),
    (re.compile(r"BAT\d|battery"), "Bateria ({chip})"),
    (re.compile(r"ucsi_.*"), "USB-C ({chip})"),
)
_NOMES_CANAL = {"temp": "Temperatura", "fan": "Ventoinha", "power": "Potência", "in": "Tensão", "freq": "Clock"}
_PCIE_GERACAO = {"2.5": 1, "5.0": 2, "8.0": 3, "16.0": 4, "32.0": 5, "64.0": 6}
_HWMON_TYPES = {"temp": ("Temperature", "°C", 1000), "fan": ("Fan", "RPM", 1),
                "power": ("Power", "W", 1000000), "in": ("Voltage", "V", 1000),
                "freq": ("Clock", "MHz", 1000000)}
_PROCESSOR_CHIPS = {"k10temp", "coretemp", "zenpower", "cpu_thermal"}
_DIMM_CHIPS = {"spd5118", "jc42"}
_INVENTORY_INTERVAL = 10.0
_SLOW_TEMP_INTERVAL = 5.0


@dataclass(frozen=True)
class _Channel:
    path: Path
    identity: Path
    chip: str
    title: str
    hw_type: str
    name: str
    label: str
    kind: str
    unit: str
    scale: int
    high: float | None = None
    critical: float | None = None

    @property
    def key(self) -> str:
        return f"{self.identity}/{self.chip}/{self.name}"


def _pressure(directory: Path) -> dict[str, float]:
    values = {}
    # `full` de CPU e' sempre zero no sistema inteiro, por compatibilidade do kernel.
    rows = {"cpu": {"some"}, "memory": {"some", "full"}, "io": {"some", "full"}}
    for resource, allowed in rows.items():
        for line in _text(directory / resource).splitlines():
            kind, _, fields = line.partition(" ")
            if kind not in allowed:
                continue
            average = next((part[6:] for part in fields.split() if part.startswith("avg10=")), "")
            try:
                percent = float(average)
            except ValueError:
                continue
            if math.isfinite(percent) and 0 <= percent <= 100:
                values[f"{resource}_{kind}"] = percent
    return values


class _PackagePower:
    """Potência média a partir da energia dos domínios CPU no powercap."""

    def __init__(self, directory: Path):
        self.directory = directory
        self.zones = {}
        self.last = {}

    def discover(self) -> None:
        zones = {}
        for zone in sorted(self.directory.glob("*:*")):
            if not re.fullmatch(r"(?:intel|amd)-rapl:\d+(?::\d+)?", zone.name):
                continue
            name = _text(zone / "name").lower()
            if name.startswith("package-"):
                kind = "cpu_watts"
            elif name in ("core", "cores", "pp0"):
                kind = "cpu_watts_cores"
            else:
                continue
            try:
                maximum = int(_text(zone / "max_energy_range_uj"))
            except ValueError:
                maximum = 0
            counter = zone / "energy_uj"
            if counter.is_file():
                zones[counter] = (kind, maximum)
        self.zones = zones
        self.last = {path: value for path, value in self.last.items() if path in zones}

    def read(self, now: float) -> dict[str, float]:
        reads: dict[str, list[float | None]] = {}
        for path, (kind, maximum) in self.zones.items():
            watts = None
            try:
                energy = int(_text(path))
            except ValueError:
                self.last.pop(path, None)
            else:
                previous = self.last.get(path)
                self.last[path] = (now, energy)
                if previous is not None:
                    before, before_energy = previous
                    delta = energy - before_energy
                    if delta < 0 and before_energy >= maximum / 2 > energy >= 0:
                        delta += maximum
                    if 0 < now - before <= _INVENTORY_INTERVAL and delta >= 0:
                        watts = delta / (now - before) / 1_000_000
            reads.setdefault(kind, []).append(watts)
        return {kind: round(sum(value for value in values if value is not None), 1) for kind, values in reads.items()
                if all(value is not None for value in values)}


def titulo_do_chip(chip):
    for padrao, modelo in _CHIPS:
        if padrao.match(chip):
            return modelo.format(chip=chip)
    return chip


def nome_do_canal(rotulo, canal):
    """'temp3' vira 'Temperatura 3'; um rotulo que o driver deu ao canal fica como esta'."""
    if rotulo != canal:
        return rotulo
    achado = re.fullmatch(r"([a-z]+)(\d+)", canal)
    if achado and achado.group(1) in _NOMES_CANAL:
        return f"{_NOMES_CANAL[achado.group(1)]} {achado.group(2)}"
    return rotulo


class LinuxSensors:
    def __init__(self, sys_root="/sys", proc_root="/proc", *, clock=time.monotonic):
        self._nodes = []
        self._sys = Path(sys_root)
        self._proc = Path(proc_root)
        self._clock = clock
        self._inventory_at = float("-inf")
        self._channels = []
        self._slow_values: dict[_Channel, tuple[float, float | None]] = {}
        self._power = _PackagePower(self._sys / "class/powercap")
        self._gpu_info = {}
        self.cpu = next((line.partition(":")[2].strip() for line in _text(self._proc / "cpuinfo").splitlines()
                         if line.startswith("model name")), "")
        self.cards = []
        self.board = _text(self._sys / "class/dmi/id/board_name")
        self.gpu = None
        self.gpu_name = ""
        self._gpu_address = ""

    @staticmethod
    def _gpu_name(device):
        import subprocess
        try:
            result = subprocess.run(["lspci", "-s", device.resolve().name], capture_output=True,
                                    text=True, timeout=2, check=True)
            text = result.stdout.partition(": ")[2].strip()
            if text:
                # "Advanced Micro Devices, Inc. [AMD/ATI] Navi 48 [Radeon RX 9070 XT] (rev c0)":
                # o ultimo grupo entre colchetes e' o nome de vitrine da placa.
                nome = re.search(r"\[([^\[\]]+)\](?:\s*\(rev [0-9a-f]+\))?\s*$", text)
                return nome.group(1) if nome else text
        except (OSError, subprocess.SubprocessError):
            pass
        return f"{(device / 'driver').resolve().name} · {_text(device / 'device')}"

    @staticmethod
    def _gpu_static(device):
        """Driver, VBIOS, PCIe e limites que o kernel publica em sysfs, sem root."""
        static = {}
        try:
            if (device / "driver").is_symlink():
                static["driver"] = (device / "driver").resolve().name
        except OSError:
            pass
        vbios = _text(device / "vbios_version")
        if vbios:
            static["vbios"] = vbios
        for source, prefix in (("current", "pcie"), ("max", "pcie_max")):
            velocidade = _text(device / f"{source}_link_speed").split(" ")[0]
            largura = _text(device / f"{source}_link_width")
            if velocidade in _PCIE_GERACAO and largura.isdigit():
                static[f"{prefix}_gen"], static[f"{prefix}_width"] = _PCIE_GERACAO[velocidade], int(largura)
        for cap in sorted(device.glob("hwmon/hwmon*/power1_cap")):
            limite = _number(cap, 1000000)
            if limite:
                static["power_limit"] = limite
        for crit in sorted(device.glob("hwmon/hwmon*/temp1_crit")):
            limite = _number(crit, 1000)
            if limite:
                static["temp_slowdown"] = limite
        return static

    @property
    def ready(self):
        return bool(self._nodes)

    @property
    def error(self):
        return "" if self.ready else "O kernel ainda não publicou sensores hwmon legíveis."

    def start(self):
        pass

    def close(self):
        pass

    def tree(self):
        return self._nodes.copy()

    def _inventory(self, now: float) -> None:
        self._inventory_at = now
        self.cards = sorted(d / "device" for d in (self._sys / "class/drm").glob("card[0-9]*")
                            if re.fullmatch(r"card\d+", d.name) and (d / "device").exists())
        amd_devices = (card for card in self.cards if (card / "gpu_busy_percent").exists())
        self.gpu = max(amd_devices, key=lambda card: (
            _number(card / "mem_info_vram_total") or 0, _number(card / "boot_vga") or 0), default=None)
        gpu_device = self.gpu.resolve() if self.gpu else None
        address = gpu_device.name if gpu_device else ""
        if address != self._gpu_address:
            self._gpu_address = address
            self.gpu_name = (_text(self.gpu / "product_name") or self._gpu_name(self.gpu)) if self.gpu else ""
        self._gpu_info = self._gpu_static(self.gpu) if self.gpu else {}
        self._power.discover()
        self._channels = list(self._inventory_channels(gpu_device))
        self._slow_values = {channel: self._slow_values[channel] for channel in self._channels
                             if channel in self._slow_values}

    def _inventory_channels(self, gpu_device: Path | None):
        for hw in sorted((self._sys / "class/hwmon").glob("hwmon*")):
            chip = _text(hw / "name")
            if not chip:
                continue
            parent = (hw / "device").resolve()
            gpu = parent == gpu_device
            # hwmonN muda entre boots e duas unidades NVMe podem ter o mesmo modelo.
            identity = parent if (hw / "device").exists() else hw.resolve().parent.parent
            title = self.gpu_name if gpu else titulo_do_chip(chip)
            if chip == "nvme":
                title = f"{_text(parent / 'model') or chip} ({parent.name})"
            hw_type = ("Cpu" if chip in _PROCESSOR_CHIPS else
                       "GpuAmd" if gpu else "Storage" if chip == "nvme" else "Hardware")
            paths = {entry.name.removesuffix("_input"): entry for entry in hw.glob("*_input")}
            for entry in hw.glob("power*_average"):
                name = entry.name.removesuffix("_average")
                if gpu or name not in paths:
                    paths[name] = entry
            for name, entry in sorted(paths.items()):
                prefix = name.rstrip("0123456789")
                if prefix not in _HWMON_TYPES:
                    continue
                label = nome_do_canal(_text(hw / f"{name}_label") or name, name)
                kind, unit, scale = _HWMON_TYPES[prefix]
                high = critical = None
                if chip in _DIMM_CHIPS and kind == "Temperature":
                    high = _number(hw / f"{name}_max", 1000)
                    critical = _number(hw / f"{name}_crit", 1000)
                yield _Channel(entry, identity, chip, title, hw_type, name, label, kind, unit, scale, high, critical)

    @staticmethod
    def _read_gpu_channel(channel: _Channel, value: float, result: dict) -> None:
        fields = {"Temperature": {"edge": "gpu_temp", "junction": "gpu_temp_hotspot", "mem": "gpu_temp_vram"},
                  "Clock": {"sclk": "gpu_freq", "mclk": "gpu_mem_freq"},
                  "Voltage": {"vddgfx": "gpu_volts"}}
        field = fields.get(channel.kind, {}).get(channel.label.lower())
        if field:
            result[field] = value
        if channel.name == "power1":
            result["gpu_watts"] = value
        if channel.name != "fan1":
            return
        result["gpu_fan_rpm"] = value
        hw = channel.path.parent
        maximum = _number(hw / "fan1_max")
        if maximum and maximum > 0:
            result["gpu_fan_pct"] = min(100.0, 100.0 * value / maximum)
            result["gpu_fan_pct_source"] = "rpm"
            return
        # amdgpu publica PWM em 0–255 mesmo quando não expõe rotação máxima.
        pwm = _number(hw / "pwm1")
        if pwm is not None and 0 <= pwm <= 255:
            result["gpu_fan_pct"] = 100.0 * pwm / 255
            result["gpu_fan_pct_source"] = "pwm"

    def _read_channel(self, channel: _Channel, now: float) -> float | None:
        slow = channel.kind == "Temperature" and (channel.chip == "nvme" or channel.chip in _DIMM_CHIPS)
        if not slow:
            return _number(channel.path, channel.scale)
        # NVMe consulta firmware e SPD usa o barramento I²C a cada leitura.
        # Temperaturas variam devagar, então esses sensores têm sua própria cadência.
        previous = self._slow_values.get(channel)
        if previous is not None and now - previous[0] < _SLOW_TEMP_INTERVAL:
            return previous[1]
        value = _number(channel.path, channel.scale)
        self._slow_values[channel] = now, value
        return value

    def read(self):
        now = self._clock()
        if now - self._inventory_at >= _INVENTORY_INTERVAL:
            self._inventory(now)
        nodes = []
        result = {"cpu_name": self.cpu, "board_name": self.board}
        power = self._power.read(now)
        result.update(power)
        for key, label in (("cpu_watts", "Pacote"), ("cpu_watts_cores", "Núcleos")):
            if key in power:
                nodes.append(SensorNode(f"powercap/{key}", "CPU (RAPL)", "Cpu", label,
                                        "Power", "W", power[key]))
        pressure = _pressure(self._proc / "pressure")
        if pressure:
            result["linux_pressure"] = pressure
        try:
            clocks = psutil.cpu_freq(percpu=True) or []
        except (OSError, NotImplementedError):
            clocks = []
        if clocks:
            result.update(cpu_core_clocks=[f.current for f in clocks], cpu_mhz_max=max(f.current for f in clocks),
                          cpu_mhz_avg=sum(f.current for f in clocks) / len(clocks))
        cpu_temps = []
        dimms = {}
        nvme = {}
        for channel in self._channels:
            value = self._read_channel(channel, now)
            if value is None or (channel.kind == "Temperature" and not -10 < value < 160):
                continue
            nodes.append(SensorNode(channel.key, channel.title, channel.hw_type, channel.label,
                                    channel.kind, channel.unit, value))
            if channel.hw_type == "GpuAmd":
                self._read_gpu_channel(channel, value, result)
            if channel.kind != "Temperature":
                continue
            if channel.hw_type == "Cpu":
                cpu_temps.append((channel.identity, channel.label, value))
            if channel.chip in _DIMM_CHIPS:
                previous = dimms.get(channel.identity)
                if previous is None or value > previous["temp"]:
                    dimms[channel.identity] = {"slot": f"Sensor {channel.identity.name}", "temp": value,
                                               "high": channel.high, "critical": channel.critical}
            if channel.chip == "nvme" and (channel.label == "Composite" or channel.name == "temp1"):
                nvme[channel.identity.name] = {"name": channel.title, "temp": value}
        if cpu_temps:
            # Tctl pode incluir um deslocamento de controle térmico. Se o
            # mesmo sensor expõe Tdie, esse é o valor físico do pacote.
            die = {identity for identity, label, _ in cpu_temps if label == "Tdie"}
            packages = [value for identity, label, value in cpu_temps
                        if label.startswith("Package") or label == "Tdie" or (label == "Tctl" and identity not in die)]
            result["cpu_temp"] = max(packages or [value for _, _, value in cpu_temps])
            if packages:
                result["cpu_temp_package"] = max(packages)
            cores = [value for _, label, value in cpu_temps if label.startswith("Core ")]
            if cores:
                result["cpu_temp_cores"] = max(cores)
        if dimms:
            result["ram_modules"] = list(dimms.values())
            result["ram_temp"] = max(dimm["temp"] for dimm in dimms.values())
        if nvme:
            result["nvme_temp"] = max(disk["temp"] for disk in nvme.values())
            result["linux_nvme"] = nvme
        if self.gpu:
            gpu = self.gpu
            result.update(gpu_ok=True, gpu_name=self.gpu_name, gpu_list=[self.gpu_name],
                          gpu_pci_addr=self._gpu_address, _gpu_type="GpuAmd",
                          gpu_usage=_number(gpu / "gpu_busy_percent"),
                          gpu_vram_used=_number(gpu / "mem_info_vram_used", 2**20),
                          gpu_vram_total=_number(gpu / "mem_info_vram_total", 2**20),
                          gpu_gtt_used=_number(gpu / "mem_info_gtt_used", 2**20),
                          gpu_gtt_total=_number(gpu / "mem_info_gtt_total", 2**20))
            busy = _number(gpu / "mem_busy_percent")
            if busy is not None:
                result["gpu_mem_ctrl"] = busy
            result["gpu_static"] = self._gpu_info.copy()
        self._nodes = nodes
        return result
