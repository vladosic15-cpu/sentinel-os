"""Датчики системы: видеокарта — её температура и нагрузка.

Что здесь есть и почему именно это:

  • **Загрузка видеокарты** — счётчики производительности Windows
    (core/pdh.py). Работают у всех и без прав администратора: у NVIDIA,
    AMD и Intel, вместе с встроенной графикой. Диспетчер задач берёт
    для своего графика эти же счётчики.

  • **Температура видеокарты** — только у NVIDIA: драйвер отдаёт её
    через nvml.dll, ни отдельной программы, ни прав не нужно. У AMD и
    Intel такого открытого источника нет, поэтому строка просто
    не показывается, а не остаётся прочерком.

  • **Температура процессора не читается никак.** На Windows её отдают
    только программы со своим драйвером уровня ядра (LibreHardwareMonitor,
    HWiNFO и подобные), а такой драйвер требует прав администратора.
    Поэтому строки температуры процессора здесь нет вовсе.

Прежняя версия этого модуля (core/temps.py) тянула ещё чужой монитор
по HTTP и WMI, а последней надеждой держала ACPI-термозону. От этого
отказались, потому что на обычной машине без прав администратора
не работает ни один из этих путей: ACPI отвечает «доступ запрещён»,
чужому монитору нужен свой драйвер и запрос UAC, а WMI-неймспейс
существует только пока он запущен. В результате панель «Система»
показывала прочерки и просьбу что-то установить вместо чисел.
"""
from __future__ import annotations

import ctypes
import os
import threading
import time
from dataclasses import dataclass
from typing import Optional

from core.logger import log
from core.pdh import CounterSet

# ── Настройки опроса ────────────────────────────────────────────────────
POLL_INTERVAL = 2.0        # секунды между замерами нагрузки
RETRY_NVML = 60.0          # драйвер NVIDIA может загрузиться позже

# Объект и счётчик из набора счётчиков производительности Windows.
# Имена английские: PdhAddEnglishCounterW понимает их на любой системе,
# включая русскую, где в интерфейсе они называются иначе.
GPU_ENGINE_OBJECT = "GPU Engine"
GPU_ENGINE_COUNTER = "Utilization Percentage"
GPU_ENGINE_3D = "engtype_3D"


@dataclass
class SensorsSnapshot:
    """Последний замер. Ровно то, что показывает панель «Система».

    Флаги `*_ready` отвечают на вопрос «есть ли на этой машине такой
    датчик вообще», а сами значения — «что он показал сейчас». Панель
    по флагам решает, показывать строку или нет: строка без источника
    не показывается никогда, поэтому прочерков на экране не бывает.
    Значения могут быть None и при готовом датчике — во время
    перезапуска драйвера или пересборки счётчиков; тогда панель
    оставляет последнее известное число.
    """

    gpu_temp: Optional[float] = None
    gpu_load: Optional[float] = None
    gpu_temp_ready: bool = False
    gpu_load_ready: bool = False


SNAPSHOT = SensorsSnapshot()


# ══════════════════════════════════════════════════════════════════════
#  Источник 1: NVML — температура видеокарты NVIDIA от её драйвера
# ══════════════════════════════════════════════════════════════════════
class _Nvml:
    """Тонкая обёртка над nvml.dll.

    Библиотека лежит в системной папке вместе с драйвером NVIDIA,
    поэтому отдельного пакета не требуется: связываемся через ctypes.
    Имена функций с суффиксом _v2 появились в новых драйверах, ради
    совместимости берём их, если они есть.

    Если драйвера нет, загрузка библиотеки просто не удаётся — это
    не ошибка, а отсутствие источника. Повторяем попытку раз в минуту:
    драйвер может установиться позже.
    """

    TEMPERATURE_GPU = 0

    def __init__(self):
        self._dll = None
        self._failed_at = 0.0

    def _load(self) -> bool:
        if self._dll is not None:
            return True
        now = time.monotonic()
        if self._failed_at and now - self._failed_at < RETRY_NVML:
            return False

        system32 = os.path.join(os.environ.get("WINDIR", r"C:\Windows"),
                                "System32", "nvml.dll")
        for name in ("nvml.dll", system32):
            try:
                dll = ctypes.WinDLL(name)
            except OSError:
                continue
            init = getattr(dll, "nvmlInit_v2", None) or getattr(dll, "nvmlInit", None)
            if init is None:
                continue
            try:
                if init() != 0:
                    continue
            except Exception:
                continue
            self._dll = dll
            return True

        self._failed_at = now
        return False

    def _fn(self, *names):
        if self._dll is None:
            return None
        for name in names:
            function = getattr(self._dll, name, None)
            if function is not None:
                return function
        return None

    def temperature(self) -> Optional[float]:
        """Температура ядра первой видеокарты, °C."""
        if not self._load():
            return None
        try:
            count_fn = self._fn("nvmlDeviceGetCount_v2", "nvmlDeviceGetCount")
            handle_fn = self._fn("nvmlDeviceGetHandleByIndex_v2",
                                 "nvmlDeviceGetHandleByIndex")
            temp_fn = self._fn("nvmlDeviceGetTemperature")
            if count_fn is None or handle_fn is None or temp_fn is None:
                return None

            count = ctypes.c_uint(0)
            if count_fn(ctypes.byref(count)) != 0 or count.value < 1:
                return None

            handle = ctypes.c_void_p()
            if handle_fn(0, ctypes.byref(handle)) != 0:
                return None

            value = ctypes.c_uint(0)
            if temp_fn(handle, self.TEMPERATURE_GPU, ctypes.byref(value)) != 0:
                return None
            return float(value.value)
        except Exception:
            return None

    def shutdown(self):
        if self._dll is None:
            return
        try:
            stop = getattr(self._dll, "nvmlShutdown", None)
            if stop is not None:
                stop()
        except Exception:
            pass


_NVML = _Nvml()

# ══════════════════════════════════════════════════════════════════════
#  Источник 2: счётчики производительности Windows
# ══════════════════════════════════════════════════════════════════════
# Загрузка видеокарты — сумма по всем экземплярам движка 3D: движок
# занимают несколько процессов по очереди, и сумма их долей — это
# общая загруженность движка.
_GPU_LOAD = CounterSet(
    GPU_ENGINE_OBJECT,
    GPU_ENGINE_COUNTER,
    instance_filter=lambda instance: GPU_ENGINE_3D in instance,
)


def _read_gpu_load() -> Optional[float]:
    return _GPU_LOAD.read()


def _read_gpu_temp() -> Optional[float]:
    return _NVML.temperature()


# ══════════════════════════════════════════════════════════════════════
#  Опрос
# ══════════════════════════════════════════════════════════════════════
_last_source: Optional[str] = None
_ticks = 0

# Сколько тиков ждать перед выводом «датчиков нет». Счётчики
# производительности считают значение только со второго замера,
# поэтому в первые секунды после запуска пустота — это норма,
# а не повод писать в журнал, что датчиков нет.
WARMUP_TICKS = 5


def _log_sources():
    """Пишет в лог, какие источники работают, — и только при их смене.

    Без этой строки по логу нельзя понять, почему панель короче
    обычного: датчиков нет на этой машине или они перестали отвечать.
    """
    global _last_source, _ticks

    _ticks += 1
    parts = []
    if SNAPSHOT.gpu_temp_ready:
        parts.append("температура видеокарты (драйвер NVIDIA)")
    if SNAPSHOT.gpu_load_ready:
        parts.append("загрузка видеокарты (счётчики Windows)")
    current = ", ".join(parts)
    if current == _last_source:
        return
    if not current and _ticks < WARMUP_TICKS:
        return
    _last_source = current

    if current:
        log.ok(f"[ДАТЧИКИ] Источники: {current}.")
    else:
        log.warn("[ДАТЧИКИ] Датчиков нет: ни драйвер видеокарты, ни "
                 "счётчики производительности не отвечают. Панель "
                 "«Система» покажет только аптайм.")


def _poll_once():
    """Один замер. Ничего не бросает наружу: поллер не должен падать."""
    try:
        load = _read_gpu_load()
        if load is not None:
            SNAPSHOT.gpu_load = load
            SNAPSHOT.gpu_load_ready = True

        temp = _read_gpu_temp()
        if temp is not None:
            SNAPSHOT.gpu_temp = temp
            SNAPSHOT.gpu_temp_ready = True

        _log_sources()
    except Exception as e:
        log.warn(f"[ДАТЧИКИ] ошибка опроса: {e}")


_poller_running = False
_poller_stop = threading.Event()


def _poller_loop(interval: float):
    while not _poller_stop.is_set():
        _poll_once()
        _poller_stop.wait(interval)


def start_poller(interval: float = POLL_INTERVAL):
    global _poller_running
    if _poller_running:
        return
    _poller_running = True
    _poller_stop.clear()
    threading.Thread(target=_poller_loop, args=(interval,),
                     daemon=True).start()
    log.sys(f"[ДАТЧИКИ] Поллер запущен (интервал {interval}с).")


def stop_poller():
    _poller_stop.set()
    _GPU_LOAD.close()
    _NVML.shutdown()


def get_snapshot() -> SensorsSnapshot:
    return SNAPSHOT
