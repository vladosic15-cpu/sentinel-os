"""Логгер: файл + Qt-сигнал для UI.

Кроме записи занимается **защитой от спама**: циклические опросы
(трекер сессий, фоновые поллеры) при сбое пишут одну и ту же ошибку
каждые 2 секунды. За минуту это 30 строк, за час — 1800, и они вытесняют
из журнала всё полезное. Повтор одинаковых сообщений схлопывается
в одну запись со счётчиком.
"""
import logging
import time
from logging.handlers import RotatingFileHandler

from PySide6.QtCore import QObject, Signal

from core.paths import LOG_FILE, APP_DATA


# Сколько ждать перед повтором одинакового сообщения.
# В это окно все дубликаты считаются повтором и не пишутся отдельно.
REPEAT_WINDOW_SEC = 30.0

# Сколько разных сообщений помнить для сравнения. Циклических источников
# немного, больше не нужно; ограничение спасает память при потоке
# уникальных ошибок (тогда каждое пишется сразу и в таблицу не попадает).
_SEEN_LIMIT = 256


class _LogBus(QObject):
    new_line = Signal(str, str)


log_bus = _LogBus()


class _Logger:
    def __init__(self):
        # Создаём папку ДО открытия файла — логгер не должен зависеть
        # от того, вызван ли ensure_dirs() (он импортируется раньше).
        try:
            APP_DATA.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass

        self._l = logging.getLogger("Sentinel")
        self._l.setLevel(logging.DEBUG)
        self._l.propagate = False

        # Защита от спама: ключ (уровень, текст) -> (последнее время, сколько раз).
        self._seen: dict = {}

        if not self._l.handlers:
            try:
                fmt = logging.Formatter(
                    "%(asctime)s [%(levelname)s] %(message)s",
                    datefmt="%Y-%m-%d %H:%M:%S",
                )
                fh = RotatingFileHandler(
                    LOG_FILE, maxBytes=2_000_000, backupCount=3, encoding="utf-8"
                )
                fh.setFormatter(fmt)
                self._l.addHandler(fh)
            except Exception:
                # Если файл-лог не удалось создать — работаем без него,
                # чтобы не уронить приложение на старте.
                pass

    def _is_repeat(self, level: str, msg: str) -> bool:
        """Повтор ли это недавнего сообщения.

        Возвращает True, если то же сообщение того же уровня уже
        приходило меньше REPEAT_WINDOW_SEC назад. Счётчик повторов
        растёт, но в файл и в UI до истечения окна ничего не идёт.
        """
        key = (level, msg)
        now = time.monotonic()
        entry = self._seen.get(key)

        if entry is not None:
            last_ts, count = entry
            if now - last_ts < REPEAT_WINDOW_SEC:
                self._seen[key] = (last_ts, count + 1)
                return True
            # Окно истекло: пропускаем сообщение дальше и перезапускаем
            # счётчик. Если повторов было много — сообщим об этом одной
            # строкой, чтобы не терять факт «ошибка продолжалась».
            if count > 1:
                self._seen[key] = (now, 1)
                self._write(level, f"{msg}  (повторялось ещё {count - 1} раз за "
                                   f"{int(REPEAT_WINDOW_SEC)} с)")
                return True
            self._seen[key] = (now, 1)
            return False

        # Новое сообщение. Чистим таблицу, чтобы она не росла бесконечно.
        if len(self._seen) >= _SEEN_LIMIT:
            self._seen = {k: v for k, v in self._seen.items()
                          if now - v[0] < REPEAT_WINDOW_SEC}
            if len(self._seen) >= _SEEN_LIMIT:
                self._seen.clear()
        self._seen[key] = (now, 1)
        return False

    def _write(self, level: str, msg: str):
        """Немедленная запись в файл и в UI, без проверки на повтор."""
        py_level = {
            "INFO": logging.INFO,
            "OK":   logging.INFO,
            "WARN": logging.WARNING,
            "ERR":  logging.ERROR,
            "SYS":  logging.INFO,
        }.get(level, logging.INFO)
        self._l.log(py_level, f"[{level}] {msg}")
        log_bus.new_line.emit(level, msg)

    def _emit(self, level: str, msg: str):
        # SYS и OK — события, а не поток ошибок: их повтор гасят.
        # Дубликаты схлопываем только у WARN и ERR, ради которых всё
        # и затевалось: убрать счётчик у SYS было бы незаметно.
        if level in ("WARN", "ERR") and self._is_repeat(level, msg):
            return
        self._write(level, msg)

    def info(self, msg):  self._emit("INFO", msg)
    def ok(self, msg):    self._emit("OK", msg)
    def warn(self, msg):  self._emit("WARN", msg)
    def error(self, msg): self._emit("ERR", msg)
    def sys(self, msg):   self._emit("SYS", msg)


log = _Logger()
