"""
Одиночный экземпляр приложения.

Зачем модуль:
  Окно при закрытии не завершает процесс — оно уходит в системный трей
  (см. MainWindow.closeEvent). Из-за этого повторный запуск с ярлыка
  поднимал ВТОРОЙ экземпляр: в трее появлялись две иконки, в Диспетчере
  задач два процесса, оба держали один и тот же config.json и одну и ту же
  папку сортировки. Дальше начиналось самое неприятное: поллеры и
  сортировщик работали дважды (файлы могли сортироваться в двух потоках
  одновременно), а «Экстренный выход» убивал только тот процесс, из
  которого его нажали.

Как работает:
  Именованный локальный сокет Qt (на Windows — именованный канал).
  Первый экземпляр его СЛУШАЕТ, второй — подключается к нему и передаёт
  команду. Имя включает хеш домашней папки: на одном компьютере под
  разными учётными записями процессы не будут мешать друг другу, а в
  исходниках не появится имя пользователя (его ловит check_personal_data).

Публичное API:
    SingleInstance()          -> объект с сигналом show_requested
    try_claim()               -> True: мы первый экземпляр и слушаем сокет;
                                 False: приложение уже запущено (и ему
                                 отправлена команда показать окно)
    show_requested            -> сигнал: второй экземпляр просит показать окно
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

# Команды, которыми обмениваются экземпляры. Строки, а не байты: протокол
# должен читаться в отладчике и расширяться («show», «toggle»), если
# понадобится управлять запущенным окном из ярлыка.
CMD_SHOW = "show"

# Сколько ждать подключения к уже запущенному экземпляру. Полсекунды —
# с запасом: канал локальный, задержка измеряется миллисекундами.
CONNECT_TIMEOUT_MS = 500

# Сколько ждать саму команду после подключения.
READ_TIMEOUT_MS = 400

# Имя именованного мьютекса — метка «программа работает».
#
# Зачем она нужна, если одиночный экземпляр и так есть: по имени
# мьютекса программа-установщик понимает, что перед заменой файлов
# работающую копию надо закрыть. Без этого удаление и обновление
# оставляли в папке занятые файлы, а сама копия продолжала висеть
# в трее — именно так и выглядела жалоба «программа не удалилась».
#
# Имя фиксированное и без имени пользователя: оно попадает в
# build/installer.iss как AppMutex, где ничего подставлять нельзя.
# Личных данных в нём нет. Префикса Global\ нет нарочно: мьютекс живёт
# в пределах сеанса, поэтому у каждого вошедшего пользователя он свой
# и мешать друг другу они не могут.
MUTEX_NAME = "SentinelOS.CommandCenter"


def _server_name() -> str:
    """Имя канала, уникальное для учётной записи.

    Хеш домашней папки, а не имя пользователя: имя попало бы в исходники
    и в логи, а от туда — в скриншоты и отчёты об ошибках.
    """
    try:
        home = str(Path.home())
    except Exception:
        home = "sentinel"
    digest = hashlib.sha1(home.encode("utf-8", "replace")).hexdigest()[:12]
    return f"SentinelOS.CommandCenter.{digest}"


class SingleInstance(QObject):
    """Защита от повторного запуска.

    Использование в main.pyw:

        instance = SingleInstance()
        if not instance.try_claim():
            return                       # уже запущено, окно показано
        win = MainWindow()
        instance.show_requested.connect(win._show_from_tray)
    """

    # Второй экземпляр просит показать существующее окно.
    show_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._name = _server_name()
        self._server: QLocalServer | None = None
        self._conns: list = []
        self._mutex = None

    # ── Метка для установщика ───────────────────────────────────────────
    def _claim_mutex(self):
        """Создаёт именованной мьютекс и держит его до конца процесса.

        Ничего не блокирует и ни на что не влияет внутри программы:
        это только знак для установщика и деинсталлятора («программа
        сейчас работает»). Если создать не удалось, работаем дальше —
        без метки, как раньше.
        """
        if sys.platform != "win32":
            return
        try:
            import ctypes
            kernel32 = ctypes.windll.kernel32
            kernel32.CreateMutexW.restype = ctypes.c_void_p
            self._mutex = kernel32.CreateMutexW(None, False, MUTEX_NAME)
        except Exception:
            self._mutex = None

    # ── Публичное ────────────────────────────────────────────────────────
    def try_claim(self) -> bool:
        """Пытается стать единственным экземпляром.

        True  — мы первые, сокет слушается, можно строить окно.
        False — приложение уже запущено; ему отправлена команда «show»,
                а этому процессу нужно немедленно завершиться.
        """
        if self._probe_existing():
            return False

        # Мы первые — ставим метку «программа работает» для установщика.
        self._claim_mutex()

        # Канал от прошлого запуска мог остаться «висящим»: процесс
        # завершился жёстко (например, через _emergency_kill), и система
        # не успела убрать имя. Без этой строки listen() падал бы с
        # AddressInUseError, и приложение не запускалось бы вообще.
        try:
            QLocalServer.removeServer(self._name)
        except Exception:
            pass

        server = QLocalServer(self)
        server.newConnection.connect(self._on_connection)

        if not server.listen(self._name):
            # Канал занять не удалось (нет прав, экзотическая политика
            # безопасности). Работаем как раньше, без защиты от дубля:
            # приложение обязано запуститься в любом случае.
            return True

        self._server = server
        return True

    @property
    def name(self) -> str:
        """Имя канала — для логов."""
        return self._name

    # ── Внутреннее ───────────────────────────────────────────────────────
    def _probe_existing(self) -> bool:
        """Есть ли уже запущенный экземпляр. Если да — просит показать окно."""
        sock = QLocalSocket()
        try:
            sock.connectToServer(self._name)
            if not sock.waitForConnected(CONNECT_TIMEOUT_MS):
                return False

            sock.write((CMD_SHOW + "\n").encode("utf-8"))
            sock.flush()
            sock.waitForBytesWritten(CONNECT_TIMEOUT_MS)
            return True
        except Exception:
            return False
        finally:
            try:
                sock.disconnectFromServer()
            except Exception:
                pass

    def _on_connection(self):
        if self._server is None:
            return
        conn = self._server.nextPendingConnection()
        if conn is None:
            return

        self._conns.append(conn)
        conn.readyRead.connect(lambda c=conn: self._read(c))
        conn.disconnected.connect(lambda c=conn: self._drop(c))

        # Первое чтение делаем сразу, не дожидаясь readyRead: клиент
        # отправляет команду одной короткой записью, и она почти всегда
        # уже в буфере — так окно показывается без задержки «на такт».
        self._read(conn)

    def _read(self, conn):
        try:
            if not conn.bytesAvailable():
                conn.waitForReadyRead(READ_TIMEOUT_MS)
            data = bytes(conn.readAll()).decode("utf-8", "replace")
        except Exception:
            return

        for line in data.splitlines():
            if line.strip().lower() == CMD_SHOW:
                self.show_requested.emit()

    def _drop(self, conn):
        """Убирает закрытое соединение из списка.

        Без этого список рос бы при каждом повторном запуске
        с ярлыка, пока работает первый экземпляр.
        """
        try:
            self._conns.remove(conn)
        except ValueError:
            pass
        try:
            conn.deleteLater()
        except Exception:
            pass
