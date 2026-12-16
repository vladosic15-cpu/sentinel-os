"""
Системная информация о компьютере.

Собирает то, что делает страницу «Обзор» содержательной: имя машины,
версию Windows, модель процессора, объём памяти, видеокарту, диск.
Всё читается один раз при старте и кэшируется: эти данные не меняются,
а каждый запрос к WMI — это заметные миллисекунды.

Использование:
    from core.sysinfo import get_sysinfo
    info = get_sysinfo()
    info.cpu_name   # "AMD Ryzen 5 5600X"
"""
import platform
import shutil
from dataclasses import dataclass, field
from typing import List, Optional


@dataclass
class SysInfo:
    hostname: str = "—"
    username: str = "—"
    os_name: str = "—"          # "Windows 11 Pro"
    os_version: str = "—"       # "10.0.22631"
    arch: str = "—"             # "AMD64"
    cpu_name: str = "—"         # "AMD Ryzen 5 5600X 6-Core"
    cpu_cores_phys: int = 0
    cpu_cores_log: int = 0
    cpu_freq_mhz: int = 0
    ram_total_gb: float = 0.0
    gpu_name: str = "—"
    # Есть ли на машине отдельная видеокарта. Встроенная графика тоже
    # считается видеокартой, но датчиков у неё обычно нет, и строки
    # «температура/загрузка видеокарты» на такой машине показывать
    # нечего: это не поломка, а отсутствие железа.
    gpu_discrete: bool = False
    disk_total_gb: float = 0.0
    disk_free_gb: float = 0.0
    python_version: str = "—"
    # Тип устройства: "Ноутбук" / "Стационарный ПК"
    # Определяется по наличию батареи.
    device_type: str = "ПК"
    boot_time: float = 0.0
    extra: List[str] = field(default_factory=list)


_cached: Optional[SysInfo] = None


def _windows_edition() -> str:
    """Читает красивое имя Windows: «Windows 11 Pro», а не «10.0.22631»."""
    try:
        import winreg
        key = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as k:
            def get(name, default=""):
                try:
                    return str(winreg.QueryValueEx(k, name)[0])
                except Exception:
                    return default

            product = get("ProductName")
            # В Windows 11 ProductName до сих пор содержит «Windows 10»:
            # настоящее имя лежит в DisplayVersion/CurrentBuild.
            build = get("CurrentBuildNumber")
            display = get("DisplayVersion")
            edition = get("EditionID")

            # Сборка >= 22000 = Windows 11
            try:
                is_11 = int(build) >= 22000
            except Exception:
                is_11 = False

            if is_11:
                product = product.replace("Windows 10", "Windows 11")

            if display:
                return f"{product} {display}"
            return product or "Windows"

    except Exception:
        return f"Windows {platform.release()}"


def _cpu_name() -> str:
    """Модель процессора. WMI даёт точнее, чем platform."""
    try:
        import wmi
        for cpu in wmi.WMI().Win32_Processor():
            name = (getattr(cpu, "Name", "") or "").strip()
            if name:
                # WMI часто добавляет лишние пробелы подряд
                return " ".join(name.split())
    except Exception:
        pass
    return platform.processor() or "—"


def _gpu_cards() -> List[str]:
    """Все видеокарты из WMI, отфильтрованные и очищенные."""
    try:
        import wmi
        cards = []
        for g in wmi.WMI().Win32_VideoController():
            name = (getattr(g, "Name", "") or "").strip()
            if name:
                cards.append(" ".join(name.split()))
        return cards
    except Exception:
        return []


# Слова, по которым встроенная графика отличается от дискретной.
_INTEGRATED_MARKERS = ("intel", "uhd", "iris", "radeon graphics",
                       "vega", "basic display")


def _gpu_name(cards: List[str] | None = None) -> str:
    """Основная видеокарта. Из списка берём дискретную, а не встроенную."""
    cards = _gpu_cards() if cards is None else cards
    if not cards:
        return "—"

    # Показываем дискретную, если она есть: это то, что интересует.
    discrete = [
        c for c in cards
        if not any(m in c.lower() for m in _INTEGRATED_MARKERS)
    ]
    return (discrete or cards)[0]


def _has_discrete_gpu(cards: List[str] | None = None) -> bool:
    """Есть ли видеокарта, у которой вообще бывают датчики.

    Встроенная графика Intel/AMD числится в системе видеокартой, но
    температуры не отдаёт: открытого доступа к ней нет ни у AMD, ни
    у Intel, ни даже у NVIDIA (там он свой, отдельный). Нагрузку такие
    карты публикуют — её и читают счётчики производительности.
    """
    cards = _gpu_cards() if cards is None else cards
    return any(
        not any(m in c.lower() for m in _INTEGRATED_MARKERS)
        for c in cards
    )


def _is_laptop() -> bool:
    """Ноутбук или стационарный ПК — по наличию батареи."""
    try:
        import wmi
        batteries = wmi.WMI().Win32_Battery()
        return bool(batteries)
    except Exception:
        return False


def _cpu_freq() -> int:
    try:
        import wmi
        for cpu in wmi.WMI().Win32_Processor():
            mhz = getattr(cpu, "MaxClockSpeed", None)
            if mhz:
                return int(mhz)
    except Exception:
        pass
    return 0


def _boot_time() -> float:
    try:
        import psutil
        return float(psutil.boot_time())
    except Exception:
        return 0.0


def collect() -> SysInfo:
    """Собирает информацию. Вызывается один раз, результат кэшируется."""
    info = SysInfo()

    # ── Имя машины и пользователь ────────────────────────────────────────
    try:
        info.hostname = platform.node() or "—"
    except Exception:
        pass
    try:
        import getpass
        info.username = getpass.getuser() or "—"
    except Exception:
        pass

    # ── Система ──────────────────────────────────────────────────────────
    info.os_name = _windows_edition()
    info.os_version = platform.version()
    info.arch = platform.machine() or "—"
    info.python_version = platform.python_version()

    # ── Процессор ────────────────────────────────────────────────────────
    info.cpu_name = _cpu_name()
    try:
        import psutil
        info.cpu_cores_phys = psutil.cpu_count(logical=False) or 0
        info.cpu_cores_log = psutil.cpu_count(logical=True) or 0
        info.ram_total_gb = round(
            psutil.virtual_memory().total / (1024 ** 3), 1
        )
    except Exception:
        pass
    info.cpu_freq_mhz = _cpu_freq()

    # ── Видеокарта ───────────────────────────────────────────────────────
    # Список карт берём одним запросом к WMI и отдаём обоим разборам:
    # каждый запрос к WMI — это заметные миллисекунды.
    cards = _gpu_cards()
    info.gpu_name = _gpu_name(cards)
    info.gpu_discrete = _has_discrete_gpu(cards)

    # ── Диск с системой ──────────────────────────────────────────────────
    try:
        total, _used, free = shutil.disk_usage("C:\\")
        info.disk_total_gb = round(total / (1024 ** 3), 1)
        info.disk_free_gb = round(free / (1024 ** 3), 1)
    except Exception:
        pass

    # ── Тип устройства и время включения ─────────────────────────────────
    info.device_type = "Ноутбук" if _is_laptop() else "Стационарный ПК"
    info.boot_time = _boot_time()

    return info


def get_sysinfo(refresh: bool = False) -> SysInfo:
    """Кэшированный доступ. refresh=True — перечитать принудительно."""
    global _cached
    if _cached is None or refresh:
        try:
            _cached = collect()
        except Exception:
            # Никогда не роняем UI из-за телеметрии: если WMI недоступен,
            # показываем заготовку с прочерками.
            _cached = SysInfo()
    return _cached


def uptime_str() -> str:
    """Время с момента включения: «2 ч 15 мин»."""
    import time
    info = get_sysinfo()
    if not info.boot_time:
        return "—"
    secs = max(0, int(time.time() - info.boot_time))
    days, rem = divmod(secs, 86400)
    hours, rem = divmod(rem, 3600)
    mins = rem // 60
    if days:
        return f"{days} д {hours} ч"
    if hours:
        return f"{hours} ч {mins} мин"
    return f"{mins} мин"
