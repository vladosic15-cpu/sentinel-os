"""Счётчики производительности Windows (PDH) через ctypes.

Зачем отдельный модуль. Загрузку видеокарты можно взять двумя путями:

  • через WMI (`Win32_PerfFormattedData_GPUPerformanceCounters_GPUEngine`).
    На обычной рабочей машине такой запрос отдаётся около трёх секунд
    и содержит сотни записей — по одной на каждый процесс и каждый
    движок. Опрашивать это раз в две секунды нельзя: служба WMI будет
    занята почти непрерывно;

  • через PDH — те же самые счётчики, но нативным способом. Работа
    занимает доли миллисекунды; ровно так их читает диспетчер задач.

Поэтому здесь PDH. pywin32 для этого не нужен и намеренно не
используется: работа с WinAPI в проекте идёт через ctypes, а сам пакет
даже не устанавливается (см. requirements.txt).

Загрузка видеокарты считается суммой по экземплярам: один и тот же
движок по очереди занимают несколько процессов, и процент каждого —
это доля времени, в течение которого движок был занят именно им.
Сумма таких долей и есть загруженность движка; она ограничена сотней.

Процент берётся только у движка 3D: это ровно то, что занимают игра
и отрисовка интерфейса.
"""
from __future__ import annotations

import ctypes
import time
from ctypes import wintypes
from typing import Callable, List, Optional

_pdh = ctypes.WinDLL("pdh.dll")

# Коды возврата PDH — беззнаковые 32-битные: половина из них
# начинается с 8, и знаковый тип превратил бы их в отрицательные
# числа, которые ни с чем не сравнятся.
PDH_STATUS = ctypes.c_ulong
PDH_HQUERY = ctypes.c_void_p
PDH_HCOUNTER = ctypes.c_void_p

PERF_DETAIL_WIZARD = 400
PDH_FMT_DOUBLE = 0x00000200

# Состояния значения: годное и только что посчитанное.
_VALID = (0x00000000, 0x00000001)


class _FmtValue(ctypes.Union):
    """PDH_FMT_COUNTERVALUE: одно значение в разных представлениях."""

    _fields_ = [
        ("longValue", wintypes.LONG),
        ("doubleValue", ctypes.c_double),
        ("largeValue", ctypes.c_longlong),
        ("AnsiStringValue", ctypes.c_char_p),
        ("WideStringValue", ctypes.c_wchar_p),
    ]


class _FmtCounterValue(ctypes.Structure):
    _fields_ = [("CStatus", wintypes.DWORD), ("value", _FmtValue)]


_pdh.PdhOpenQueryW.argtypes = [wintypes.LPCWSTR, ctypes.c_size_t,
                               ctypes.POINTER(PDH_HQUERY)]
_pdh.PdhOpenQueryW.restype = PDH_STATUS
_pdh.PdhCloseQuery.argtypes = [PDH_HQUERY]
_pdh.PdhCloseQuery.restype = PDH_STATUS
_pdh.PdhAddEnglishCounterW.argtypes = [PDH_HQUERY, wintypes.LPCWSTR,
                                       ctypes.c_size_t,
                                       ctypes.POINTER(PDH_HCOUNTER)]
_pdh.PdhAddEnglishCounterW.restype = PDH_STATUS
_pdh.PdhRemoveCounter.argtypes = [PDH_HCOUNTER]
_pdh.PdhRemoveCounter.restype = PDH_STATUS
_pdh.PdhCollectQueryData.argtypes = [PDH_HQUERY]
_pdh.PdhCollectQueryData.restype = PDH_STATUS
_pdh.PdhGetFormattedCounterValue.argtypes = [
    PDH_HCOUNTER, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
    ctypes.POINTER(_FmtCounterValue)]
_pdh.PdhGetFormattedCounterValue.restype = PDH_STATUS
# Два буфера со списками — параметры выходные: PDH пишет в них имена
# счётчиков и экземпляров. Их тип — указатель на wchar, а не c_wchar_p:
# c_wchar_p принимает только строку и на выходе ctypes подсунул бы
# временную копию, а записанное оказалось бы в ней, а не в нашем буфере.
_pdh.PdhEnumObjectItemsW.argtypes = [
    wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR,
    ctypes.POINTER(ctypes.c_wchar), ctypes.POINTER(wintypes.DWORD),
    ctypes.POINTER(ctypes.c_wchar), ctypes.POINTER(wintypes.DWORD),
    wintypes.DWORD, wintypes.DWORD]
_pdh.PdhEnumObjectItemsW.restype = PDH_STATUS

# Сборка идёт с указанием счётчиков по английским именам: на русской
# Windows объекты и счётчики называются иначе, а PdhAddEnglishCounterW
# понимает английские названия на любой системе.
_PDH_ERROR = 0
_PDH_MORE_DATA = 0x800007D2


def _split_list(buffer) -> List[str]:
    """Разбирает список строк, разделённых нулями и закрытый двумя.

    PDH отдаёт перечисления именно так (в документации — MSZ), а не
    списком Python: одна длинная строка, внутри которой имена разделены
    нулевыми символами.
    """
    items: List[str] = []
    current: List[str] = []
    for index in range(len(buffer)):
        char = buffer[index]
        if char == "\0":
            if not current:
                break
            items.append("".join(current))
            current = []
        else:
            current.append(char)
    if current:
        items.append("".join(current))
    return items


def _enum_instances(object_name: str) -> List[str]:
    """Имена экземпляров объекта (например, все движки видеокарты).

    Вызовов два: первый сообщает длины списков, второй — сами строки.
    Список успевает измениться между вызовами (процессы запускаются
    и закрываются), поэтому при ответе «данных больше, чем поместилось»
    пробуем ещё раз — уже с новыми размерами.
    """
    for _ in range(3):
        counters_len = wintypes.DWORD(0)
        instances_len = wintypes.DWORD(0)
        status = _pdh.PdhEnumObjectItemsW(
            None, None, object_name, None, ctypes.byref(counters_len),
            None, ctypes.byref(instances_len), PERF_DETAIL_WIZARD, 0)
        if not instances_len.value:
            return []
        if status not in (_PDH_MORE_DATA, _PDH_ERROR):
            return []

        instances = ctypes.create_unicode_buffer(instances_len.value)
        counters = ctypes.create_unicode_buffer(max(counters_len.value, 1))
        status = _pdh.PdhEnumObjectItemsW(
            None, None, object_name, counters, ctypes.byref(counters_len),
            instances, ctypes.byref(instances_len), PERF_DETAIL_WIZARD, 0)
        if status == _PDH_ERROR:
            return _split_list(instances)
        if status != _PDH_MORE_DATA:
            return []
    return []


class CounterSet:
    """Сумма одного счётчика по всем подходящим экземплярам объекта.

    Экземпляры живут своей жизнью: процессы запускаются и закрываются,
    у них появляются и исчезают счётчики движков. Поэтому набор
    счётчиков периодически пересобирается — но не на каждом чтении,
    иначе значения не успевали бы накопиться между двумя замерами.
    """

    def __init__(self, object_name: str, counter_name: str,
                 instance_filter: Optional[Callable[[str], bool]] = None,
                 refresh_interval: float = 10.0, limit: float = 100.0):
        self.object_name = object_name
        self.counter_name = counter_name
        self.instance_filter = instance_filter
        self.refresh_interval = refresh_interval
        self.limit = limit

        self._query = PDH_HQUERY()
        self._counters: List[PDH_HCOUNTER] = []
        self._built_at = 0.0

    # ── Открытие ────────────────────────────────────────────────────────
    def _open(self) -> bool:
        if self._query:
            return True
        query = PDH_HQUERY()
        if _pdh.PdhOpenQueryW(None, 0, ctypes.byref(query)) != _PDH_ERROR:
            return False
        self._query = query
        return True

    # ── Пересборка набора счётчиков ─────────────────────────────────────
    def _drop_counters(self):
        for counter in self._counters:
            _pdh.PdhRemoveCounter(counter)
        self._counters = []

    def _rebuild(self) -> bool:
        self._drop_counters()
        added = 0
        for instance in _enum_instances(self.object_name):
            if self.instance_filter is not None and not self.instance_filter(instance):
                continue
            path = f"\\{self.object_name}({instance})\\{self.counter_name}"
            counter = PDH_HCOUNTER()
            if _pdh.PdhAddEnglishCounterW(self._query, path, 0,
                                          ctypes.byref(counter)) != _PDH_ERROR:
                continue
            self._counters.append(counter)
            added += 1

        # Первый сбор нужен как точка отсчёта: без него счётчик скорости
        # не знает, с чем сравнивать, и значение будет пустым.
        _pdh.PdhCollectQueryData(self._query)
        self._built_at = time.monotonic()
        return added > 0

    # ── Чтение ──────────────────────────────────────────────────────────
    def read(self) -> Optional[float]:
        """Сумма по экземплярам или None, если данных нет.

        None возвращается и в том случае, когда набор счётчиков только
        что пересобрали: первое значение после сборки — это точка
        отсчёта, а не замер.
        """
        try:
            if not self._open():
                return None
            rebuilt = False
            if (not self._counters
                    or time.monotonic() - self._built_at >= self.refresh_interval):
                if not self._rebuild():
                    return None
                rebuilt = True
            if _pdh.PdhCollectQueryData(self._query) != _PDH_ERROR:
                return None
            if rebuilt:
                return None

            total = 0.0
            got_value = False
            for counter in self._counters:
                value = _FmtCounterValue()
                status = _pdh.PdhGetFormattedCounterValue(
                    counter, PDH_FMT_DOUBLE, None, ctypes.byref(value))
                if status == _PDH_ERROR and value.CStatus in _VALID:
                    total += value.value.doubleValue
                    got_value = True
            if not got_value:
                return None
            return round(min(total, self.limit), 1)
        except Exception:
            return None

    def close(self):
        try:
            self._drop_counters()
            if self._query:
                _pdh.PdhCloseQuery(self._query)
                self._query = PDH_HQUERY()
        except Exception:
            pass
