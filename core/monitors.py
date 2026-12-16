"""
WinAPI-обёртка для работы с мониторами.
Возвращает список словарей с координатами, разрешением и частотой.
Не зависит от Qt — можно использовать где угодно.
"""
import ctypes
from ctypes import wintypes

user32 = ctypes.windll.user32


# ── Структуры WinAPI ─────────────────────────────────────────────────────────
class RECT(ctypes.Structure):
    _fields_ = [
        ("left",   ctypes.c_long),
        ("top",    ctypes.c_long),
        ("right",  ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class MONITORINFOEX(ctypes.Structure):
    _fields_ = [
        ("cbSize",    wintypes.DWORD),
        ("rcMonitor", RECT),
        ("rcWork",    RECT),
        ("dwFlags",   wintypes.DWORD),
        ("szDevice",  wintypes.WCHAR * 32),
    ]


class DISPLAY_DEVICE(ctypes.Structure):
    _fields_ = [
        ("cb",           wintypes.DWORD),
        ("DeviceName",   wintypes.WCHAR * 32),
        ("DeviceString", wintypes.WCHAR * 128),
        ("StateFlags",   wintypes.DWORD),
        ("DeviceID",     wintypes.WCHAR * 128),
        ("DeviceKey",    wintypes.WCHAR * 128),
    ]


class DEVMODEW(ctypes.Structure):
    _fields_ = [
        ("dmDeviceName",         wintypes.WCHAR * 32),
        ("dmSpecVersion",        wintypes.WORD),
        ("dmDriverVersion",      wintypes.WORD),
        ("dmSize",               wintypes.WORD),
        ("dmDriverExtra",        wintypes.WORD),
        ("dmFields",             wintypes.DWORD),
        ("dmPositionX",          ctypes.c_long),
        ("dmPositionY",          ctypes.c_long),
        ("dmDisplayOrientation", wintypes.DWORD),
        ("dmDisplayFixedOutput", wintypes.DWORD),
        ("dmColor",              ctypes.c_short),
        ("dmDuplex",             ctypes.c_short),
        ("dmYResolution",        ctypes.c_short),
        ("dmTTOption",           ctypes.c_short),
        ("dmCollate",            ctypes.c_short),
        ("dmFormName",           wintypes.WCHAR * 32),
        ("dmLogPixels",          wintypes.WORD),
        ("dmBitsPerPel",         wintypes.DWORD),
        ("dmPelsWidth",          wintypes.DWORD),
        ("dmPelsHeight",         wintypes.DWORD),
        ("dmDisplayFlags",       wintypes.DWORD),
        ("dmDisplayFrequency",   wintypes.DWORD),
    ]


def get_all_monitors() -> list:
    """
    Возвращает список мониторов:
    [
        {
            "device":       "\\\\.\\DISPLAY1",
            "friendly_name": "DELL U2419H",
            "x": 0, "y": 0, "w": 1920, "h": 1080,
            "hz": 60,
            "is_primary": True,
        },
        ...
    ]
    """
    monitors: list = []

    def enum_proc(hMonitor, hdcMonitor, lprcMonitor, dwData):
        mi = MONITORINFOEX()
        mi.cbSize = ctypes.sizeof(MONITORINFOEX)
        if not user32.GetMonitorInfoW(hMonitor, ctypes.byref(mi)):
            return True

        rc = mi.rcMonitor
        is_primary = bool(mi.dwFlags & 1)
        adapter = mi.szDevice

        # Дружественное имя монитора
        friendly = f"Экран-{len(monitors) + 1}"
        dd = DISPLAY_DEVICE()
        dd.cb = ctypes.sizeof(DISPLAY_DEVICE)
        if user32.EnumDisplayDevicesW(adapter, 0, ctypes.byref(dd), 0):
            n = dd.DeviceString.strip()
            if n and "generic" not in n.lower() and "универсальный" not in n.lower():
                friendly = n

        # Частота обновления
        hz = 60
        dm = DEVMODEW()
        dm.dmSize = ctypes.sizeof(DEVMODEW)
        if user32.EnumDisplaySettingsW(adapter, -1, ctypes.byref(dm)):
            if dm.dmDisplayFrequency > 1:
                hz = dm.dmDisplayFrequency

        monitors.append({
            "device":        adapter,
            "friendly_name": friendly,
            "x":             rc.left,
            "y":             rc.top,
            "w":             rc.right  - rc.left,
            "h":             rc.bottom - rc.top,
            "hz":            hz,
            "is_primary":    is_primary,
        })
        return True

    ENUMPROC = ctypes.WINFUNCTYPE(
        wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC,
        ctypes.POINTER(RECT), wintypes.LPARAM,
    )
    user32.EnumDisplayMonitors(None, None, ENUMPROC(enum_proc), 0)
    return monitors


def get_virtual_desktop_size() -> tuple:
    """Размер виртуального рабочего стола (общая ширина × высота всех мониторов)."""
    SM_CXVIRTUALSCREEN = 78
    SM_CYVIRTUALSCREEN = 79
    return (
        user32.GetSystemMetrics(SM_CXVIRTUALSCREEN),
        user32.GetSystemMetrics(SM_CYVIRTUALSCREEN),
    )


def get_cursor_pos() -> tuple:
    """Текущие координаты курсора в пикселях."""
    class POINT(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]
    pt = POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


def get_monitor_at_cursor(monitors: list) -> int:
    """
    Индекс монитора, на котором сейчас курсор.
    Если курсор в "щели" между мониторами — возвращает ближайший по центру.
    """
    cx, cy = get_cursor_pos()
    for idx, m in enumerate(monitors):
        if m["x"] <= cx < m["x"] + m["w"] and m["y"] <= cy < m["y"] + m["h"]:
            return idx

    # Курсор вне любого прямоугольника — ищем ближайший по расстоянию до центра
    best_idx = 0
    best_dist = float("inf")
    for idx, m in enumerate(monitors):
        mx = m["x"] + m["w"] / 2
        my = m["y"] + m["h"] / 2
        d = (mx - cx) ** 2 + (my - cy) ** 2
        if d < best_dist:
            best_dist = d
            best_idx = idx
    return best_idx