"""
Глобальный менеджер горячих клавиш и кнопок мыши (WinAPI GetAsyncKeyState).
Поддерживает комбинации клавиатуры (CTRL, SHIFT, ALT, F1-F12, A-Z, 0-9)
и кнопок мыши (MOUSE3, MOUSE4, MOUSE5).
"""
import ctypes
import threading
import time
from typing import Callable, List, Optional

from core.logger import log

user32 = ctypes.windll.user32

VK_MAP = {
    # Кнопки мыши
    "MOUSE3": 0x04,  # VK_MBUTTON (колёсико)
    "MOUSE4": 0x05,  # VK_XBUTTON1 (боковая назад)
    "MOUSE5": 0x06,  # VK_XBUTTON2 (боковая вперёд)

    # Модификаторы
    "CTRL":   0x11,  # VK_CONTROL
    "SHIFT":  0x10,  # VK_SHIFT
    "ALT":    0x12,  # VK_MENU
}

# Буквы A-Z и цифры 0-9
for code in range(ord("A"), ord("Z") + 1):
    VK_MAP[chr(code)] = code
for code in range(ord("0"), ord("9") + 1):
    VK_MAP[chr(code)] = code

# Функциональные клавиши F1-F12
for i in range(1, 13):
    VK_MAP[f"F{i}"] = 0x70 + (i - 1)

# Навигационные клавиши и пробел.
#
# Нужны прежде всего для «медиабиндов» на ноутбуках: там стрелки
# совмещены с F-рядом и нажимаются через Fn, но в Windows это обычные
# стрелки — отдельной «Fn» в скан-коде нет. Без этих имён бинд
# «Fn+←» не распознался бы и молча не срабатывал.
VK_MAP.update({
    "LEFT":   0x25,  # VK_LEFT
    "UP":     0x26,  # VK_UP
    "RIGHT":  0x27,  # VK_RIGHT
    "DOWN":   0x28,  # VK_DOWN
    "SPACE":  0x20,  # VK_SPACE
})


def _is_vk_down(vk: int) -> bool:
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


class HotkeyManager:
    def __init__(self):
        # Исходное значение до первого set_combo из конфига.
        # Должно совпадать с CONFIG.hotkey_combo, иначе до инициализации
        # слушается не та клавиша.
        self._combo_str: str = "F8"
        self._vks: List[int] = [VK_MAP["F8"]]
        self._callback: Optional[Callable[[], None]] = None
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._was_pressed = False

    def set_combo(self, combo: str):
        parts = [p.strip().upper() for p in combo.split("+") if p.strip()]
        vks = [VK_MAP[p] for p in parts if p in VK_MAP]
        with self._lock:
            self._combo_str = combo
            self._vks = vks
            self._was_pressed = False
        if not vks:
            log.warn(f"[ХОТКЕЙ] Не удалось распознать комбинацию: {combo}")

    def set_callback(self, cb: Optional[Callable[[], None]]):
        with self._lock:
            self._callback = cb

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _loop(self):
        while not self._stop.is_set():
            with self._lock:
                vks = list(self._vks)
                cb = self._callback

            if vks and cb:
                all_down = all(_is_vk_down(vk) for vk in vks)
                if all_down and not self._was_pressed:
                    self._was_pressed = True
                    try:
                        cb()
                    except Exception as e:
                        log.warn(f"[ХОТКЕЙ] Ошибка вызова: {e}")
                elif not all_down:
                    self._was_pressed = False

            time.sleep(0.025)


hotkeys = HotkeyManager()