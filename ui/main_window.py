"""
Главное окно Sentinel OS.

Каркас (этап 2):
  • Титульная полоса 36 px: слева знак и название раздела, справа
    метка скрытого режима и кнопки окна. Стандартная
    рамка Windows убрана (Qt.FramelessWindowHint): она несёт системный
    шрифт, серые кнопки и не участвует в палитре темы.
  • Рейка навигации слева (ui/sidebar.py), контент в центре,
    контекстный инспектор 300 px справа (ui/widgets/inspector.py),
    СКРЫТ по умолчанию — его включает кнопка в статус-строке.
  • Статус-строка 26 px по низу: CPU, RAM, температуры, аптайм,
    состояние сортировщика, панель «Обзор», терминал.
  • QStackedWidget страниц со сменой через fade-in.
  • TerminalDrawer поверх страниц (не сжимает контент),
    по умолчанию свёрнут при каждом запуске.
  • Свои тосты (ui/widgets/toast.py) и своё модальное окно
    (ui/widgets/dialog.py) вместо QMessageBox.
  • Трей, горячие клавиши, плагины, поллеры, двухуровневый терминал
    с режимом Operator / ROOT, экстренное завершение процесса.

Почему ресайз и максимизация сделаны вручную, а не через showMaximized()
и QWindow.startSystemResize():
  безрамочное окно лишено стиля WS_THICKFRAME, поэтому системный ресайз
  по краю на нём не работает, а showMaximized() на части конфигураций
  Windows перекрывает панель задач. Ручной ресайз через move()/resize()
  предсказуем и одинаково ведёт себя в собранном .exe.

Публичное API сохранено полностью: _emergency_kill(), _apply_theme(),
apply_compact_mode(), скрытый режим Operator/ROOT, list-режим терминала,
методы окна (begin_window_drag / window_drag_to / end_window_drag,
toggle_maximize / maximize_window / restore_normal / is_maximized_state),
пересборка страниц и пунктов меню через hide(); setParent(None);
deleteLater().
"""
import ctypes
import gc
import os
import random
import threading
import time

from PySide6.QtCore import (
    QEvent, QEasingCurve, QObject, QPoint, QPropertyAnimation, QRect, Qt,
    QTimer, Signal,
)
from PySide6.QtGui import (
    QColor, QGuiApplication, QPainter,
)
from PySide6.QtWidgets import (
    QAbstractButton, QApplication, QGraphicsOpacityEffect, QHBoxLayout,
    QLabel, QMainWindow, QStackedWidget, QVBoxLayout, QWidget,
)

from core.config import CONFIG
from core.event_bus import bus
from core.logger import log, log_bus
from core import sensors
from core.sorter import sorter
from core.hotkeys import hotkeys
from core.security import scan as security_scan, quarantine as security_quarantine
from core.tray import SentinelTray
from core.version import APP_NAME, __version__ as APP_VERSION

from plugins.loader import plugin_loader

from ui.sidebar import Sidebar
from ui.theme import motion, qss
from ui.theme.themes import (
    color as theme_color, get_theme, theme_label, THEMES,
)
from ui.widgets.brand_mark import SentinelMark
from ui.widgets.dialog import SentinelDialog
from ui.widgets.icons import IconButton
from ui.widgets.inspector import Inspector
from ui.widgets.statusbar import StatusBar, format_temp, format_uptime
from ui.widgets.terminal_drawer import TerminalDrawer
from ui.widgets.toast import ToastHost


# ── Метрики окна ─────────────────────────────────────────────────────────
# Берутся из дизайн-системы, а не пишутся здесь: высота шапки в QSS
# и высота шапки в коде должны быть одним числом, иначе на границе
# появляется полоса фона.
TITLEBAR_H = qss.TITLEBAR_H       # 36 — высота кастомной шапки
STATUSBAR_H = qss.STATUSBAR_H     # 26 — высота статус-строки
RESIZE_MARGIN = 6                 # ширина полосы захвата по краю окна
PAGE_FADE_MS = 190                # длительность появления страницы

# Подписи разделов: используются и в шапке (приглушённой строкой),
# и в инспекторе. Так «Обзор» и его пояснение живут в одном месте.
PAGE_HINTS = {
    "dashboard": "Состояние системы и модулей в реальном времени",
    "sorter":    "Правила и статистика сортировки загрузок",
    "monitors":  "Затемнение и яркость экранов",
    "plugins":   "Установка, включение и настройка плагинов",
    "history":   "Журнал событий ядра и сортировщика",
    "settings":  "Тема, горячие клавиши, автозапуск",
    "about":     "Версия, лицензия и сведения о сборке",
}

# Иконки разделов: один список на рейку, панель и шапку.
PAGE_ICONS = {
    "dashboard": "home",
    "sorter":    "folder",
    "monitors":  "monitor",
    "plugins":   "puzzle",
    "history":   "history",
    "settings":  "sliders",
    "about":     "info",
}


# ── Контекстный инспектор: реестр наполнения ─────────────────────────────
# Инспектор показывает контекст ТЕКУЩЕГО раздела. Раньше на всех
# страницах висел один и тот же блок «СИСТЕМА» — он был полезен
# везде и не нужен нигде: на «Плагинах» не видно ни одного плагина,
# на «Экранах» — ни одного монитора.
#
# Каждый построитель получает (mw, inspector) и раскладывает секции.
# Живые значения регистрируются через mw._insp_bind(ключ, getter):
# на каждом тике меняется только ТЕКСТ строки (inspector.update_row),
# а не сама строка. Пересборка строк раз в секунду мигала раскладкой
# и сбрасывала прокрутку панели.
INSPECTOR_BUILDERS: dict = {}


def _fmt_pct(value) -> str:
    if value is None:
        return "—"
    try:
        return f"{float(value):.0f}"
    except (TypeError, ValueError):
        return "—"


def _fmt_size(size: int) -> str:
    try:
        size = int(size)
    except (TypeError, ValueError):
        return "—"
    if size < 1024:
        return f"{size} Б"
    if size < 1024 * 1024:
        return f"{size / 1024:.0f} КБ"
    return f"{size / (1024 * 1024):.1f} МБ"


def _fmt_seconds(seconds) -> str:
    try:
        total = int(seconds)
    except (TypeError, ValueError):
        return "—"
    if total < 60:
        return f"{total} сек"
    if total < 3600:
        return f"{total // 60} мин"
    return f"{total / 3600:.1f} ч"


def _temp_of(mw, kind: str) -> str:
    """Температура из последнего замера.

    «Нет датчика» вместо прочерка: датчика может не быть в системе
    вовсе (температуру видеокарты отдаёт только драйвер NVIDIA),
    и путать это с «значение не пришло» не нужно.
    """
    snap = getattr(mw, "_last_snapshot", None)
    if snap is None:
        return "—"
    value = getattr(snap, f"{kind}_temp", None)
    if value is None:
        return "нет датчика"
    return format_temp(value)


def _gpu_load_of(mw) -> str:
    """Загрузка видеокарты: счётчики Windows, без прав администратора."""
    snap = getattr(mw, "_last_snapshot", None)
    value = getattr(snap, "gpu_load", None) if snap is not None else None
    if value is None:
        return "—"
    try:
        return f"{float(value):.0f}"
    except (TypeError, ValueError):
        return "—"


def _uptime_of(mw) -> str:
    return format_uptime(time.monotonic() - mw._started_at)


def _plugin_stats() -> dict:
    """Счётчики плагинов одной пачкой: всего, активных, с ошибкой."""
    items = list(getattr(plugin_loader, "plugins", {}).values())
    return {
        "total":  len(items),
        "active": sum(1 for lp in items
                      if getattr(lp, "plugin", None) is not None),
        "error":  sum(1 for lp in items if getattr(lp, "error", None)),
    }


def _plugin_page_count() -> int:
    count = 0
    for lp in plugin_loader.active_plugins():
        if getattr(lp.plugin, "HAS_PAGE", False):
            count += 1
    return count


def _dashboard_plugin_count() -> int:
    count = 0
    for lp in plugin_loader.active_plugins():
        if not getattr(lp.plugin, "HAS_DASHBOARD", False):
            continue
        state = CONFIG.plugin_state(lp.filename)
        if state.get("enabled", True) and CONFIG.plugin_on_dashboard(lp.filename):
            count += 1
    return count


def _insp_dashboard(mw, insp, key: str = ""):
    insp.add_section("ПОКАЗАТЕЛИ")
    mw._insp_bind("Процессор", lambda: _fmt_pct(mw._last_cpu), "%")
    mw._insp_bind("Память", lambda: _fmt_pct(mw._last_ram), "%")
    mw._insp_bind("Загрузка GPU", lambda: _gpu_load_of(mw), "%")
    mw._insp_bind("Температура GPU", lambda: _temp_of(mw, "gpu"))
    mw._insp_bind("Аптайм", lambda: _uptime_of(mw))

    insp.add_section("МОДУЛИ")
    mw._insp_bind("Сортировщик",
                  lambda: "включён" if CONFIG.sorter_enabled else "выключен")
    mw._insp_bind("Файлов разложено",
                  lambda: str(CONFIG.sorter_total_sorted))
    mw._insp_bind("Карточек плагинов",
                  lambda: str(_dashboard_plugin_count()))
    insp.add_note(
        "Значения обновляются на каждом тике телеметрии. Строка меняет "
        "только текст — размеры колонки не пересчитываются, и панель "
        "не мигает."
    )


def _insp_sorter(mw, insp, key: str = ""):
    from core.sorter import CATEGORIES

    insp.add_section("СОСТОЯНИЕ")
    mw._insp_bind("Модуль",
                  lambda: "включён" if CONFIG.sorter_enabled else "выключен")
    mw._insp_bind("Файлов разложено",
                  lambda: str(CONFIG.sorter_total_sorted))
    mw._insp_bind("Правил категорий", lambda: str(len(CATEGORIES)))

    insp.add_section("НАСТРОЙКИ")
    insp.add_row("Интервал", _fmt_seconds(CONFIG.sorter_interval_sec))
    insp.add_row("Буфер «Недавнее»",
                 _fmt_seconds(CONFIG.sorter_recent_retention_sec))
    insp.add_row("Папка", r"%USERPROFILE%\Downloads")
    insp.add_note(
        "Сортировщик берёт только те файлы, размер которых перестал "
        "меняться: иначе недокачанный файл уезжал бы в категорию "
        "с новым именем."
    )


def _insp_monitors(mw, insp, key: str = ""):
    page = mw.pages.get("monitors")
    monitors = list(getattr(page, "_monitors", None) or [])

    insp.add_section("ЭКРАНЫ")

    def _selected():
        items = list(getattr(page, "_monitors", None) or [])
        if not items:
            return None, 0
        idx = max(0, min(getattr(page, "_selected_idx", 0), len(items) - 1))
        return items[idx], idx

    mw._insp_bind("Обнаружено",
                  lambda: str(len(getattr(page, "_monitors", None) or [])))
    mw._insp_bind("Выбранный",
                  lambda: ("#%d %s" % (_selected()[1] + 1,
                                       _selected()[0]["friendly_name"]))
                  if _selected()[0] else "—")
    mw._insp_bind("Разрешение",
                  lambda: ("%d×%d @ %d Гц" % (_selected()[0]["w"],
                                              _selected()[0]["h"],
                                              _selected()[0]["hz"]))
                  if _selected()[0] else "—")

    insp.add_section("ЗАТЕМНЕНИЕ")
    mw._insp_bind("Состояние",
                  lambda: "активно" if (CONFIG.shade_module_on
                                        and CONFIG.shade_enabled)
                  else ("модуль выключен" if not CONFIG.shade_module_on
                        else "не активно"))
    mw._insp_bind("Интенсивность",
                  lambda: f"{int(CONFIG.shade_level * 100)}", "%")
    mw._insp_bind("Следить за курсором",
                  lambda: "да" if CONFIG.follow_mouse else "нет")
    insp.add_row("Оттенок плёнки", CONFIG.shade_tint)
    if not monitors:
        insp.add_note("Экраны не обнаружены — значения появятся "
                      "после обновления списка на странице.")


def _insp_plugins(mw, insp, key: str = ""):
    insp.add_section("УСТАНОВЛЕНО")
    mw._insp_bind("Всего", lambda: str(_plugin_stats()["total"]))
    mw._insp_bind("Активных", lambda: str(_plugin_stats()["active"]))
    mw._insp_bind("С ошибкой", lambda: str(_plugin_stats()["error"]))
    mw._insp_bind("Со своей страницей", lambda: str(_plugin_page_count()))
    mw._insp_bind("Карточек на «Обзор»",
                  lambda: str(_dashboard_plugin_count()))
    insp.add_note(
        "Плагин ставится в %APPDATA%\\SentinelOS\\plugins и переживает "
        "обновление программы."
    )


def _insp_history(mw, insp, key: str = ""):
    from core.paths import LOG_FILE as _LOG

    page = mw.pages.get("history")

    insp.add_section("ЖУРНАЛ")
    mw._insp_bind("Размер файла", lambda: _fmt_size(
        _LOG.stat().st_size if _LOG.exists() else 0))
    mw._insp_bind("Строк прочитано",
                  lambda: str(len(getattr(page, "_lines", None) or [])))
    insp.add_row("Файл", r"%APPDATA%\SentinelOS\sentinel.log")
    insp.add_note(
        "Полный путь — в подсказке кнопки «Открыть файл»: в интерфейсе "
        "он не нужен, а имя учётной записи утекло бы в скриншоты."
    )


def _insp_settings(mw, insp, key: str = ""):
    insp.add_section("ОФОРМЛЕНИЕ")
    mw._insp_bind("Тема", lambda: theme_label(CONFIG.theme))
    mw._insp_bind("Компактный режим",
                  lambda: "включён" if CONFIG.compact_mode else "выключен")
    insp.add_row("Тем в наборе", str(len(THEMES)))

    insp.add_section("СИСТЕМА")
    mw._insp_bind("Горячая клавиша", lambda: CONFIG.hotkey_combo or "—")
    mw._insp_bind("Автозапуск",
                  lambda: "включён" if CONFIG.autostart_registered
                  else "выключен")
    mw._insp_bind("Аптайм", lambda: _uptime_of(mw))
    insp.add_row("Версия", APP_VERSION)
    insp.add_note(
        "Настройки хранятся в %APPDATA%\\SentinelOS\\config.json "
        "и не теряются при обновлении программы."
    )


def _insp_about(mw, insp, key: str = ""):
    import platform

    from core.paths import IS_FROZEN

    insp.add_section("СБОРКА")
    insp.add_row("Программа", APP_NAME)
    insp.add_row("Версия", APP_VERSION)
    insp.add_row("Тип сборки",
                 "установленная" if IS_FROZEN else "из исходников")

    insp.add_section("ОКРУЖЕНИЕ")
    insp.add_row("Python", platform.python_version())
    try:
        import PySide6
        insp.add_row("PySide6", PySide6.__version__)
    except Exception:
        insp.add_row("PySide6", "—")
    insp.add_row("Система", platform.system() + " " + platform.release())

    insp.add_section("ДАННЫЕ")
    insp.add_row("Папка", r"%APPDATA%\SentinelOS")
    insp.add_note("Кнопки на странице открывают папки в Проводнике.")


def _insp_plugin(mw, insp, key: str):
    filename = key.split(":", 1)[1]
    lp = plugin_loader.plugins.get(filename)
    plug = getattr(lp, "plugin", None) if lp is not None else None
    meta = CONFIG.plugin_meta(filename)

    insp.add_section("ПЛАГИН")
    insp.add_row("Имя", getattr(plug, "NAME", None) or meta.get("name")
                 or filename)
    insp.add_row("Версия", getattr(plug, "VERSION", None)
                 or meta.get("version") or "—")
    insp.add_row("Автор", getattr(plug, "AUTHOR", None) or "—")
    insp.add_row("Файл", filename)

    insp.add_section("ВОЗМОЖНОСТИ")
    insp.add_row("Своя страница",
                 "да" if getattr(plug, "HAS_PAGE", False) else "нет")
    insp.add_row("Карточка на «Обзор»",
                 "да" if CONFIG.plugin_on_dashboard(filename) else "нет")
    insp.add_row("Параметры",
                 "да" if getattr(plug, "HAS_SETTINGS", False) else "нет")

    desc = getattr(plug, "DESCRIPTION", None) or meta.get("description")
    if desc:
        insp.add_note(desc)


def _insp_default(mw, insp, key: str = ""):
    insp.add_section("СИСТЕМА")
    mw._insp_bind("Процессор", lambda: _fmt_pct(mw._last_cpu), "%")
    mw._insp_bind("Память", lambda: _fmt_pct(mw._last_ram), "%")
    mw._insp_bind("Загрузка GPU", lambda: _gpu_load_of(mw), "%")
    mw._insp_bind("Температура GPU", lambda: _temp_of(mw, "gpu"))
    mw._insp_bind("Аптайм", lambda: _uptime_of(mw))
    insp.add_note(
        "Панель показывает контекст текущего раздела: значения, "
        "счётчики и пояснения, которым не место в основном потоке "
        "страницы."
    )


INSPECTOR_BUILDERS.update({
    "dashboard": _insp_dashboard,
    "sorter":    _insp_sorter,
    "monitors":  _insp_monitors,
    "plugins":   _insp_plugins,
    "history":   _insp_history,
    "settings":  _insp_settings,
    "about":     _insp_about,
})


class TitleBar(QWidget):
    """Шапка безрамочного окна.

    Слева — знак, название текущего раздела и его пояснение, справа —
    метка скрытого режима и кнопки окна. Пустое место между ними
    работает как зона перетаскивания.

    Чип «СИСТЕМА АКТИВНА» отсюда убран: статус живёт в статус-строке
    вместе с цифрами, а шапка отвечает только на вопрос «где я».
    Кнопки терминала, панели «Обзор» и палитры — тоже в статус-строке:
    в шапке они дублировались.
    """

    minimize_requested = Signal()
    maximize_requested = Signal()
    close_requested    = Signal()

    def __init__(self, window, theme=None):
        super().__init__(window)
        self.setObjectName("TitleBar")
        # Без этого атрибута Qt не рисует background из QSS
        # для обычного QWidget (см. docs/STATE.md).
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFixedHeight(TITLEBAR_H)
        self.setMouseTracking(True)

        self._win = window
        self._t = theme or {}

        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 0, 8, 0)
        lay.setSpacing(10)

        self.mark = SentinelMark(self, theme=self._t, size=18)
        lay.addWidget(self.mark)

        self.lbl_page = QLabel("Обзор")
        self.lbl_page.setObjectName("TitleBarPage")
        lay.addWidget(self.lbl_page)

        self.lbl_hint = QLabel("")
        self.lbl_hint.setObjectName("TitleBarHint")
        lay.addWidget(self.lbl_hint)

        lay.addStretch()

        self.lbl_operator = QLabel("OPERATOR ROOT")
        self.lbl_operator.setObjectName("TitleBarChipAccent")
        self.lbl_operator.setToolTip("Активен скрытый расширенный режим")
        self.lbl_operator.setVisible(False)
        lay.addWidget(self.lbl_operator)

        # «Ctrl K» и иконка терминала отсюда убраны: те же две кнопки
        # есть в статус-строке, и на экране было по два одинаковых
        # элемента сразу. Шапка отвечает только за окно.
        self.btn_min = IconButton(
            "win-min", box=(32, 24), icon_size=13, radius=6,
            tooltip="Свернуть окно",
        )
        self.btn_min.set_theme(self._t)
        self.btn_min.clicked.connect(self.minimize_requested.emit)
        lay.addWidget(self.btn_min)

        self.btn_max = IconButton(
            "win-max", box=(32, 24), icon_size=13, radius=6,
            tooltip="Развернуть на весь экран",
        )
        self.btn_max.set_theme(self._t)
        self.btn_max.clicked.connect(self.maximize_requested.emit)
        lay.addWidget(self.btn_max)

        self.btn_close = IconButton(
            "win-close", box=(32, 24), icon_size=13, radius=6,
            variant="danger", tooltip="Скрыть окно в трей",
        )
        self.btn_close.set_theme(self._t)
        self.btn_close.clicked.connect(self.close_requested.emit)
        lay.addWidget(self.btn_close)

    # ── Публичное ────────────────────────────────────────────────────────
    def set_theme(self, theme: dict):
        self._t = theme or {}
        self.mark.set_theme(self._t)
        self.btn_min.set_theme(self._t)
        self.btn_max.set_theme(self._t)
        self.btn_close.set_theme(self._t)
        self.update()

    def set_page(self, title: str, hint: str = ""):
        if title and title != self.lbl_page.text():
            self.lbl_page.setText(title)
        text = hint or ""
        if text != self.lbl_hint.text():
            self.lbl_hint.setText(text)
        self.lbl_hint.setVisible(bool(text))

    def set_operator(self, active: bool):
        self.lbl_operator.setVisible(bool(active))

    def set_maximized(self, maximized: bool):
        if maximized:
            self.btn_max.set_icon("win-restore")
            self.btn_max.setToolTip("Восстановить размер окна")
        else:
            self.btn_max.set_icon("win-max")
            self.btn_max.setToolTip("Развернуть на весь экран")

    # ── Перетаскивание и двойной клик ────────────────────────────────────
    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._win.begin_window_drag(event.globalPosition().toPoint())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.LeftButton:
            self._win.window_drag_to(event.globalPosition().toPoint())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._win.end_window_drag()
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._win.toggle_maximize()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class FramelessResizer(QObject):
    """Невидимая полоса захвата по краю окна + её обработка.

    Сделана фильтром событий приложения: мышь приходит ДОЧЕРНИМ
    виджетам (рейке, страницам, кнопкам), поэтому «поймать» край
    окна из самого окна нельзя — события до него не доходят.
    """

    def __init__(self, window):
        super().__init__(window)
        self._win = window
        self._edges = None
        self._start_geo = None
        self._start_pos = None
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)

    def clear_cursor(self):
        """Снять курсор ресайза: нужен на время перетаскивания окна."""
        self._apply_cursor(None)

    # ── Вспомогательное ─────────────────────────────────────────────────
    def _is_maximized(self) -> bool:
        """Развёрнуто ли окно (наше состояние или системное)."""
        fn = getattr(self._win, "is_maximized_state", None)
        if callable(fn):
            try:
                return bool(fn())
            except Exception:
                pass
        try:
            return bool(self._win.isMaximized())
        except Exception:
            return False

    def _edges_at(self, pos) -> tuple:
        """(left, right, top, bottom) — в какой полосе захвата курсор."""
        if self._is_maximized():
            return (False, False, False, False)
        w, h = self._win.width(), self._win.height()
        m = RESIZE_MARGIN
        x, y = pos.x(), pos.y()
        if x < -m or y < -m or x > w + m or y > h + m:
            return (False, False, False, False)
        return (x <= m, x >= w - m, y <= m, y >= h - m)

    @staticmethod
    def _cursor_for(edges):
        if not any(edges):
            return None
        left, right, top, bottom = edges
        if left and top:
            return Qt.SizeFDiagCursor
        if right and bottom:
            return Qt.SizeFDiagCursor
        if right and top:
            return Qt.SizeBDiagCursor
        if left and bottom:
            return Qt.SizeBDiagCursor
        if left or right:
            return Qt.SizeHorCursor
        return Qt.SizeVerCursor

    def _apply_cursor(self, shape):
        """Курсор ставится ОКНУ, а не дочернему виджету.

        Дочерние виджеты с собственным курсором (кнопки) его
        перекрывают — и это правильно: над кнопкой должен быть
        «палец», а не двусторонняя стрелка.
        """
        try:
            if shape is None:
                self._win.unsetCursor()
            elif self._win.cursor().shape() != shape:
                self._win.setCursor(shape)
        except Exception:
            pass

    # ── Фильтр событий ──────────────────────────────────────────────────
    def eventFilter(self, obj, event):
        try:
            if not isinstance(obj, QWidget):
                return False
            if obj.window() is not self._win:
                return False

            etype = event.type()

            if etype == QEvent.Enter:
                # Включаем слежение за мышью: без него MouseMove без
                # нажатой кнопки до виджета не доходит, и курсор
                # у края окна не менялся бы.
                obj.setMouseTracking(True)
                return False

            if etype == QEvent.MouseMove:
                if self._start_geo is not None:
                    self._resize_to(event.globalPosition().toPoint())
                    return True
                if isinstance(obj, QAbstractButton):
                    return False
                local = self._win.mapFromGlobal(event.globalPosition().toPoint())
                edges = self._edges_at(local)
                self._apply_cursor(self._cursor_for(edges))
                return False

            if etype == QEvent.Leave:
                if self._start_geo is None:
                    self._apply_cursor(None)
                return False

            if etype == QEvent.MouseButtonPress:
                if event.button() != Qt.LeftButton:
                    return False
                if isinstance(obj, QAbstractButton):
                    return False
                local = self._win.mapFromGlobal(event.globalPosition().toPoint())
                edges = self._edges_at(local)
                if not any(edges):
                    return False
                self._edges = edges
                self._start_geo = QRect(self._win.geometry())
                self._start_pos = event.globalPosition().toPoint()
                return True

            if etype == QEvent.MouseButtonRelease:
                if self._start_geo is not None:
                    self._start_geo = None
                    self._edges = None
                    local = self._win.mapFromGlobal(event.globalPosition().toPoint())
                    self._apply_cursor(
                        self._cursor_for(self._edges_at(local))
                    )
                    return True
                return False

        except Exception:
            return False
        return False

    # ── Ручной ресайз ───────────────────────────────────────────────────
    def _resize_to(self, global_pos):
        left, right, top, bottom = self._edges or (False,) * 4
        dx = global_pos.x() - self._start_pos.x()
        dy = global_pos.y() - self._start_pos.y()

        geo = QRect(self._start_geo)
        min_w = max(self._win.minimumWidth(), 480)
        min_h = max(self._win.minimumHeight(), 360)

        if left:
            geo.setLeft(min(geo.left() + dx, geo.right() - min_w + 1))
        if right:
            geo.setRight(max(geo.right() + dx, geo.left() + min_w - 1))
        if top:
            geo.setTop(min(geo.top() + dy, geo.bottom() - min_h + 1))
        if bottom:
            geo.setBottom(max(geo.bottom() + dy, geo.top() + min_h - 1))

        if geo != self._win.geometry():
            self._win.setGeometry(geo)


class RootFrame(QWidget):
    """Центральный виджет окна: фон темы + волосяная рамка окна.

    Безрамочное окно без рамки сливается с рабочим столом, поэтому
    по краю рисуется линия в 1 px. Именно здесь, а не в QSS у
    QMainWindow: QSS-рамка рисуется ПОД центральным виджетом и остаётся
    невидимой. Цвет берётся из ключа border и КОМПОЗИТИТСЯ на фон окна —
    в темах он задан строкой rgba(...), а рисовать полупрозрачный цвет
    поверх неизвестного фона нельзя: на разных обоях рамка выглядела бы
    по-разному.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Root")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._t: dict = {}
        self._framed = True

    def set_theme(self, theme: dict):
        self._t = theme or {}
        self.update()

    def set_framed(self, framed: bool):
        """Рамка есть только у окна обычного размера."""
        framed = bool(framed)
        if framed != self._framed:
            self._framed = framed
            self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self._framed or self.width() < 4 or self.height() < 4:
            return
        try:
            base = theme_color(self._t.get("bg_dark"), "#0a0c11")
            edge = theme_color(self._t.get("border"), "#333a48")
            a = edge.alphaF()
            col = QColor(
                round(edge.red() * a + base.red() * (1.0 - a)),
                round(edge.green() * a + base.green() * (1.0 - a)),
                round(edge.blue() * a + base.blue() * (1.0 - a)),
            )
            p = QPainter(self)
            p.setPen(col)
            p.setBrush(Qt.NoBrush)
            p.drawRect(0, 0, self.width() - 1, self.height() - 1)
            p.end()
        except Exception:
            pass


class MainWindow(QMainWindow):
    threats_found = Signal(list)
    terminal_msg  = Signal(str, str)
    scan_finished = Signal(int)
    # Нажатие кнопки-хоткея затемнения приходит из потока опроса
    # (core/hotkeys.py). Сигнал переводит его в поток интерфейса:
    # обработчик строит оверлеи и показывает тост, а это виджеты.
    shade_hotkey  = Signal()

    def __init__(self):
        super().__init__()
        # Заголовок собирается из версии (core/version.py), а не вписан
        # руками: иначе при выпуске новой версии он оставался бы старым.
        self._base_title = f"{APP_NAME} · Командный центр {APP_VERSION}"
        self.setWindowTitle(self._base_title)
        self.setMinimumSize(1280, 800)

        # Окно без системной рамки: её шрифт, серые кнопки и отступы
        # не подчиняются палитре темы.
        self.setWindowFlags(Qt.FramelessWindowHint)

        self.theme = get_theme(CONFIG.theme)
        self._started_at = time.monotonic()

        self._operator_unlocked = False
        self._disco_active = False

        # ── Состояние окна (безрамочный режим) ───────────────────────────
        self._is_maximized = False
        self._normal_geo = None
        self._drag_offset = None
        self._navigating = False
        self._fade_page = None
        self._fade_anim = None

        # Живые строки инспектора текущего раздела: [(ключ, getter)].
        # Список пересобирается при входе на страницу, а на тиках
        # меняется только текст строки (см. _inspector_live).
        self._insp_live = []

        # ── Последние показатели (их же показывает инспектор) ────────────
        self._last_cpu = None
        self._last_ram = None
        self._last_snapshot = None

        # ── Центральный layout ───────────────────────────────────────────
        central = RootFrame()
        self.root = central
        self.setCentralWidget(central)

        root = QVBoxLayout(central)
        # 1 px по краю — волосяная рамка безрамочного окна: её рисует
        # RootFrame в зазоре между своим краем и содержимым.
        root.setContentsMargins(1, 1, 1, 1)
        root.setSpacing(0)

        # Кастомная шапка: своя у всего окна, включая полосу над рейкой
        self.titlebar = TitleBar(self, theme=self.theme)
        root.addWidget(self.titlebar)

        body = QWidget()
        body.setObjectName("Body")
        h = QHBoxLayout(body)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)
        root.addWidget(body, 1)

        # ── Рейка навигации ──────────────────────────────────────────────
        self.sidebar = Sidebar(body)
        h.addWidget(self.sidebar)

        # ── Центр: страницы + статус-строка под ними ─────────────────────
        center = QWidget()
        center.setObjectName("Content")
        cv = QVBoxLayout(center)
        cv.setContentsMargins(0, 0, 0, 0)
        cv.setSpacing(0)
        h.addWidget(center, 1)

        # Хост страниц. Именно он — родитель терминала и источник
        # геометрии для слоя уведомлений: терминал ложится поверх
        # страниц, но НЕ поверх статус-строки.
        self._right = QWidget()
        rv = QVBoxLayout(self._right)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.setSpacing(0)
        cv.addWidget(self._right, 1)

        self.stack = QStackedWidget()
        rv.addWidget(self.stack, 1)

        self.statusbar = StatusBar(center, theme=self.theme,
                                   started_at=self._started_at)
        cv.addWidget(self.statusbar)

        # ── Контекстный инспектор ────────────────────────────────────────
        # Скрыт по умолчанию: его цифры дублируют карточки страницы,
        # а на 1366×768 он забирал 300 px у контента. Видимость
        # переключается кнопкой в статус-строке и живёт в конфиге.
        self.inspector = Inspector(body, theme=self.theme)
        h.addWidget(self.inspector)
        # Состояние держится полем, а не isVisible(): у скрытого окна
        # (свёрнуто в трей) isVisible() всегда False, и переключатель
        # считал бы, что панель выключена, и включал её обратно.
        self._inspector_open = bool(getattr(CONFIG, "inspector_open", False))
        self.inspector.setVisible(self._inspector_open)

        # Терминал — всплывающая панель поверх контента.
        # Родитель — хост страниц, но в layout НЕ добавляется: при
        # раскрытии страница не сжимается, панель накрывает её снизу.
        self.terminal = TerminalDrawer(self._right, theme=self.theme)
        self.terminal.expanded_changed.connect(self._on_terminal_toggled)
        # Терминал позиционируется вручную (поверх контента), поэтому
        # на каждом кадре анимации высоты его надо переставлять: без
        # этого панель набирала высоту внутри себя, а двигалась
        # в конечное положение рывком в самом конце.
        self.terminal.geometry_changed.connect(self._layout_terminal)

        # ── Страницы ─────────────────────────────────────────────────────
        self.pages = {}
        self._page_titles = {}
        self._page_icons = dict(PAGE_ICONS)
        self._page_hints = dict(PAGE_HINTS)
        self._plugin_page_keys: set = set()
        self._build_pages()

        # ── Тема ─────────────────────────────────────────────────────────
        self._apply_theme(CONFIG.theme, first_time=True)

        # ── Трей ─────────────────────────────────────────────────────────
        self.tray = SentinelTray(self)
        self._wire_tray()
        self.tray.show()
        self.tray.update_icon(CONFIG.shade_enabled)

        # ── Сигналы каркаса ──────────────────────────────────────────────
        self.sidebar.page_selected.connect(self._on_page_selected)
        self.sidebar.hide_requested.connect(self.hide)
        self.sidebar.collapse_changed.connect(self._on_sidebar_collapse)
        if hasattr(self.sidebar, "kill_requested"):
            self.sidebar.kill_requested.connect(self._emergency_kill)
        # Сворачивание рейки меняет ширину правой части: терминал,
        # статус-строка и слой уведомлений обязаны пересчитаться,
        # иначе панель терминала остаётся прежней ширины.
        self.sidebar.width_changed.connect(self._on_sidebar_width)
        self.terminal.command_submitted.connect(self._on_terminal_cmd)
        self.threats_found.connect(self._ask_quarantine)
        self.scan_finished.connect(self._on_scan_finished)
        self.terminal_msg.connect(self.terminal.append_line)

        # Шапка
        self.titlebar.minimize_requested.connect(self.showMinimized)
        self.titlebar.maximize_requested.connect(self.toggle_maximize)
        self.titlebar.close_requested.connect(self.close)

        # Статус-строка — единственное место с управлением каркасом
        self.statusbar.terminal_clicked.connect(self.terminal.toggle)
        self.statusbar.inspector_clicked.connect(self.toggle_inspector)
        # Терминал стартует свёрнутым ВСЕГДА: сохранённый CONFIG.terminal_open
        # запоминает состояние только текущего запуска (см. замечание
        # «терминал по умолчанию закрыт»), панель его не восстанавливает.
        self.statusbar.set_terminal_open(False)
        self.statusbar.set_inspector_open(self._inspector_open)
        self.statusbar.set_sorter(CONFIG.sorter_enabled,
                                  CONFIG.sorter_total_sorted)
        bus.on("sorter_toggled", self._on_sorter_toggled_bus)

        # ── Слои поверх контента ─────────────────────────────────────────
        # Тосты живут на корневом виджете: так они не налезают
        # ни на инспектор, ни на терминал.
        self.toasts = ToastHost(self.root, theme=self.theme)

        # Ресайз по краям окна + пересчёт терминала при изменении
        # размеров хоста страниц.
        self._resizer = FramelessResizer(self)
        self._right.installEventFilter(self)

        # ── Плагины ──────────────────────────────────────────────────────
        plugin_loader.load_all(self)
        # Первичная раскладка флагов «Обзор» для плагинов, у которых
        # их ещё нет в конфиге. Пользовательские значения не трогаются.
        CONFIG.ensure_default_dashboard_flags()
        self._add_plugin_pages()

        # Конфликты хоткеев — в лог: пересечения от старых версий
        # плагинов иначе видны только по симптому «нажал одну клавишу,
        # включились два оверлея и наложились».
        try:
            from core.hotkey_conflicts import log_conflicts
            log_conflicts()
        except Exception as e:
            log.warn(f"[ХОТКЕЙ] Проверка конфликтов: {e}")

        # Страница «Плагины» создана в _build_pages() РАНЬШЕ, чем
        # загрузчик наполнился (он стартует строкой выше). Без этого
        # вызова список при первом входе был пуст: refresh() видел
        # пустой plugin_loader.plugins и рисовал «плагины не найдены»,
        # а настоящие карточки появлялись только после повторного
        # клика по пункту меню.
        self._refresh_plugins_page()

        # ── Сортировщик ──────────────────────────────────────────────────
        if CONFIG.sorter_enabled:
            sorter.start()

        # ── Датчики ──────────────────────────────────────────────────────
        # Нагрузка видеокарты берётся из счётчиков производительности
        # Windows, температура — у драйвера NVIDIA. Ни прав
        # администратора, ни сторонних программ для этого не нужно.
        sensors.start_poller(2.0)

        # ── Горячие клавиши ──────────────────────────────────────────────
        # Обработчик подключается сигналом, а не вызывается из потока
        # опроса напрямую: опрос идёт в своём потоке, а затемнение
        # создаёт оверлеи и показывает тост. Прямой вызов ронял
        # программу на первом же нажатии (например, при бинде
        # «MOUSE5+MOUSE4» — обе боковые кнопки мыши).
        self.shade_hotkey.connect(self._on_hotkey_toggle_shade)
        hotkeys.set_combo(CONFIG.hotkey_combo)
        hotkeys.set_callback(self.shade_hotkey.emit)
        hotkeys.start()

        # ── Таймеры ──────────────────────────────────────────────────────
        self._start_timers()

        # ── Первая страница ──────────────────────────────────────────────
        # select() сам посылает page_selected, поэтому отдельный вызов
        # _on_page_selected здесь не нужен: было бы двойное построение.
        self.sidebar.select("dashboard")

        log.ok("[APP] Sentinel OS готов к работе.")

    # ── Построение ───────────────────────────────────────────────────────
    def _build_pages(self):
        from ui.pages.dashboard import DashboardPage
        from ui.pages.sorter_page import SorterPage
        from ui.pages.monitors_page import MonitorsPage
        from ui.pages.plugins_page import PluginsPage
        from ui.pages.history_page import HistoryPage
        from ui.pages.settings_page import SettingsPage
        from ui.pages.about_page import AboutPage

        self.pages["dashboard"] = DashboardPage(self, self.theme)
        self.pages["sorter"]    = SorterPage(self, self.theme)
        self.pages["monitors"]  = MonitorsPage(self, self.theme)
        self.pages["plugins"]   = PluginsPage(self, self.theme)
        self.pages["history"]   = HistoryPage(self, self.theme)
        self.pages["settings"]  = SettingsPage(self, self.theme)
        self.pages["about"]     = AboutPage(self, self.theme)

        # Иконки — имена из набора ui/widgets/icons.py, а не эмодзи:
        # системные символы цветные, разной толщины и размера, из-за
        # чего меню выглядело набором стикеров.
        sections = (
            ("dashboard", "Обзор",           PAGE_ICONS["dashboard"]),
            ("sorter",    "Сортировщик",     PAGE_ICONS["sorter"]),
            ("monitors",  "Матрица экранов", PAGE_ICONS["monitors"]),
            ("plugins",   "Плагины",         PAGE_ICONS["plugins"]),
            ("history",   "История",         PAGE_ICONS["history"]),
            ("settings",  "Настройки",       PAGE_ICONS["settings"]),
            ("about",     "Сведения",        PAGE_ICONS["about"]),
        )
        for key, title, icon in sections:
            self.sidebar.add_page(key, title, icon)
            self._page_titles[key] = title

        for key, page in self.pages.items():
            self.stack.addWidget(page)

    def _refresh_plugins_page(self):
        """Пересобирает список на странице «Плагины», если она уже создана.

        Отдельный метод, потому что страницы строятся ДО загрузки
        плагинов: к моменту их создания список пуст.
        """
        page = self.pages.get("plugins")
        if page is None or not hasattr(page, "refresh"):
            return
        try:
            page.refresh()
        except Exception as e:
            log.warn(f"[ПЛАГИНЫ] Список не обновлён: {e}")

    def _add_plugin_pages(self):
        for lp in plugin_loader.active_plugins():
            if not lp.plugin.HAS_PAGE:
                continue
            key = f"plugin:{lp.filename}"
            if key in self.pages:
                continue
            try:
                widget = lp.plugin.get_page_widget(self)
                if widget is None:
                    continue
                self.pages[key] = widget
                self.stack.addWidget(widget)
                # Страница создана плагином уже после сборки окна, поэтому
                # тему ей отдаём вручную: иначе включённый на светлой теме
                # плагин получал бы тёмную страницу и не перекрашивался
                # до следующей смены темы.
                fn = getattr(lp.plugin, "apply_theme", None)
                if fn is not None:
                    try:
                        fn(self.theme)
                    except Exception as e:
                        log.warn(f"[ТЕМА] Страница {lp.filename}: {e}")
                # Плагины уходят в аккордеон-группу, а не в общий список
                self.sidebar.add_plugin_page(key, lp.plugin.NAME, lp.plugin.ICON)
                self._plugin_page_keys.add(key)
                self._page_titles[key] = lp.plugin.NAME
                self._page_icons[key] = lp.plugin.ICON or "puzzle"
                log.info(f"[ПЛАГИНЫ] Страница добавлена: {lp.plugin.NAME}")
            except Exception as e:
                log.warn(f"[ПЛАГИНЫ] Страница {lp.filename}: {e}")

        dash = self.pages.get("dashboard")
        if dash is not None and hasattr(dash, "refresh_plugins"):
            try:
                dash.refresh_plugins()
            except Exception as e:
                log.warn(f"[ПЛАГИНЫ] Дашборд refresh: {e}")

    def _remove_plugin_page(self, key: str):
        """Убирает страницу плагина из стека и меню."""
        self.sidebar.remove_page(key)
        self._plugin_page_keys.discard(key)
        self._page_titles.pop(key, None)
        self._page_icons.pop(key, None)
        w = self.pages.pop(key, None)
        if w is not None:
            self.stack.removeWidget(w)
            w.deleteLater()

    def _on_sidebar_collapse(self, collapsed: bool):
        log.sys(f"[UI] Меню {'свёрнуто' if collapsed else 'развёрнуто'}.")

    def _on_sidebar_width(self, width: int):
        """Рейка меняет ширину — пересчитываем наложения."""
        self._layout_terminal()
        self._layout_overlays()

    # ── Контекстный инспектор ────────────────────────────────────────────
    def toggle_inspector(self):
        """Показывает или скрывает панель «Обзор» справа.

        Панель скрыта по умолчанию (CONFIG.inspector_open), потому что
        её цифры дублируют карточки страницы. Видимость запоминается:
        пользователь, который её включил, не должен включать её заново
        после перезапуска.
        """
        visible = not self._inspector_open
        self.set_inspector_open(visible, save=True)

    def set_inspector_open(self, open_: bool, save: bool = False):
        open_ = bool(open_)
        self._inspector_open = open_
        self.inspector.setVisible(open_)
        self.statusbar.set_inspector_open(open_)
        if save:
            CONFIG.inspector_open = open_
            CONFIG.save()
        # Раскладка изменилась не окном, а рейкой контента: терминал
        # и слой уведомлений считают геометрию от хоста страниц.
        self._layout_terminal()
        self._layout_overlays()
        if open_:
            self._inspector_live()

    # ── Терминал ──────────────────────────────────────────────────────
    def _on_terminal_toggled(self, expanded: bool):
        """Пересчитывает геометрию всплывающей панели и сохраняет состояние."""
        CONFIG.terminal_open = expanded
        CONFIG.save()
        self.statusbar.set_terminal_open(expanded)
        self._layout_terminal()

    def _layout_terminal(self):
        """Ставит терминал по низу хоста страниц поверх контента."""
        try:
            parent = self.terminal.parentWidget()
            if parent is None:
                return
            h = self.terminal.height()
            self.terminal.setGeometry(0, max(0, parent.height() - h),
                                      parent.width(), h)
            self.terminal.raise_()
        except Exception as e:
            log.warn(f"[UI] Терминал: {e}")

    def _layout_overlays(self):
        """Пересчитывает тосты под текущие размеры окна.

        Тост-слой получает прямоугольник ХОСТА СТРАНИЦ, а не окна:
        так уведомление не налезает ни на инспектор, ни на статус-строку.
        """
        try:
            if getattr(self, "toasts", None) is not None:
                origin = self._right.mapTo(self.root, QPoint(0, 0))
                self.toasts.set_bounds(
                    QRect(origin.x(), origin.y(),
                          self._right.width(), self._right.height())
                )
        except Exception as e:
            log.warn(f"[UI] Наложения: {e}")

    def eventFilter(self, obj, event):
        """Пересчёт терминала при изменении размеров хоста страниц.

        Ресайз окна приходит в resizeEvent(), а вот изменение ширины
        рейки (анимация сворачивания) окна не меняет — правая область
        расширяется молча, и панель терминала оставалась прежней ширины.
        """
        if obj is getattr(self, "_right", None) and event.type() == QEvent.Resize:
            self._layout_terminal()
            self._layout_overlays()
        return super().eventFilter(obj, event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._layout_terminal()
        self._layout_overlays()

    def showEvent(self, event):
        super().showEvent(event)
        self._layout_terminal()
        self._layout_overlays()

    # ── Окно без рамки: перемещение, максимизация ────────────────────────
    def is_maximized_state(self) -> bool:
        """Развёрнуто ли окно.

        Учитываются оба случая: разворот нашей кнопкой/двойным кликом
        и системный (Win+↑, «Показать окно» из Диспетчера задач).
        Пока окно развёрнуто, полосы захвата по краям выключены.
        """
        if self._is_maximized:
            return True
        try:
            return bool(self.isMaximized())
        except Exception:
            return False

    def toggle_maximize(self):
        if self._is_maximized:
            self.restore_normal()
        else:
            self.maximize_window()

    def maximize_window(self):
        if self._is_maximized:
            return
        self._normal_geo = QRect(self.geometry())
        screen = self.screen() or QGuiApplication.primaryScreen()
        if screen is not None:
            self._is_maximized = True
            self.setGeometry(screen.availableGeometry())
            self._after_window_state_change()
        else:
            # Экрана нет (headless-запуск тестов) — оставляем как есть.
            self._normal_geo = None

    def restore_normal(self):
        if not self._is_maximized:
            return
        self._is_maximized = False
        if self._normal_geo is not None and self._normal_geo.isValid():
            self.setGeometry(self._normal_geo)
        self._normal_geo = None
        self._after_window_state_change()

    def _after_window_state_change(self):
        try:
            self.titlebar.set_maximized(self._is_maximized)
            # Волосяная рамка окна — это отступ центрального виджета на 1 px,
            # а не QSS-рамка QMainWindow: QSS-рамка рисуется ПОД центральным
            # виджетом и остаётся невидимой. В развёрнутом виде отступ
            # убирается — окно прижато к краям рабочего стола.
            m = 0 if self._is_maximized else 1
            self.centralWidget().layout().setContentsMargins(m, m, m, m)
            self.root.set_framed(not self._is_maximized)
        except Exception as e:
            log.warn(f"[UI] Состояние окна: {e}")
        self._layout_terminal()
        self._layout_overlays()

    def begin_window_drag(self, global_pos: QPoint):
        """Начало перетаскивания окна за шапку."""
        try:
            if self._is_maximized:
                # Из развёрнутого окна перетаскивание возвращает
                # прежний размер, как в проводнике Windows: курсор
                # остаётся над той же точкой шапки.
                geo = QRect(self.geometry())
                ratio = 0.5
                if geo.width() > 0:
                    ratio = (global_pos.x() - geo.x()) / float(geo.width())
                ratio = min(0.98, max(0.02, ratio))
                self.restore_normal()
                self._drag_offset = QPoint(
                    int(self.width() * ratio), self.titlebar.height() // 2
                )
            else:
                self._drag_offset = global_pos - self.pos()
            self._resizer.clear_cursor()
        except Exception as e:
            log.warn(f"[UI] Перетаскивание: {e}")

    def window_drag_to(self, global_pos: QPoint):
        if self._drag_offset is None:
            return
        self.move(global_pos - self._drag_offset)

    def end_window_drag(self):
        self._drag_offset = None

    # ── Тема ─────────────────────────────────────────────────────────────
    def _apply_theme(self, key: str, first_time: bool = False):
        self.theme = get_theme(key)
        self.setStyleSheet(qss.build(self.theme))

        if hasattr(self.root, "set_theme"):
            self.root.set_theme(self.theme)

        if hasattr(self.terminal, "apply_theme"):
            self.terminal.apply_theme(self.theme)
        else:
            self.terminal._t = self.theme

        for widget in ("titlebar", "sidebar", "statusbar", "inspector",
                       "toasts", "tray"):
            target = getattr(self, widget, None)
            if target is None or not hasattr(target, "apply_theme"):
                continue
            try:
                target.apply_theme(self.theme)
            except Exception as e:
                log.warn(f"[ТЕМА] {widget}: {e}")

        # Страницы обходим и при первом применении темы: они создаются
        # с уже готовой палитрой, но страницы плагинов добавляются позже
        # и должны получить тему явно.
        for page in self.pages.values():
            if hasattr(page, "apply_theme"):
                try:
                    page.apply_theme(self.theme)
                except Exception as e:
                    log.warn(f"[ТЕМА] {type(page).__name__}: {e}")

        # Плагины живут вне self.pages и вне QSS: оверлеи рисуются
        # QPainter-ом, страницы создаются самим плагином. Раньше этот
        # обход отсутствовал, поэтому смена темы не влияла ни на что,
        # кроме ядра — оверлей оставался в палитре запуска до
        # перезапуска приложения.
        self._apply_theme_to_plugins()

    def _apply_theme_to_plugins(self):
        """Раздаёт текущую тему всем загруженным плагинам.

        Вызывается при смене темы и после добавления страниц плагинов.
        Тема уходит одному методу плагина — apply_theme; плагин сам
        решает, куда её пробросить: в оверлей, в панель настроек,
        в собственные кнопки.
        """
        for lp in plugin_loader.active_plugins():
            plug = lp.plugin
            if plug is None:
                continue
            fn = getattr(plug, "apply_theme", None)
            if fn is None:
                continue
            try:
                fn(self.theme)
            except Exception as e:
                log.warn(f"[ТЕМА] Плагин {lp.filename}: {e}")

    def apply_compact_mode(self):
        """Пересобирает отступы всех страниц по CONFIG.compact_mode.

        Вызывается из Настроек при переключении галочки: без этого
        режим применился бы только после перезапуска.

        Метод ищется в ДВУХ местах:
          • у самого виджета страницы — так сделаны страницы ядра;
          • у плагина — если страница создана плагином, его
            apply_compact_mode и надо звать: виджет ему не наследует.

        Без второй проверки страницы плагинов не реагировали на
        галочку: обход искал метод только у виджета, не находил
        и молча пропускал — отступы оставались прежними.
        """
        for key, page in self.pages.items():
            called = False

            # 1. Метод у самой страницы (страницы ядра)
            fn = getattr(page, "apply_compact_mode", None)
            if fn is not None:
                try:
                    fn()
                    called = True
                except Exception as e:
                    log.warn(f"[КОМПАКТ] {type(page).__name__}: {e}")

            # 2. Метод у плагина (страницы плагинов)
            if not called and key.startswith("plugin:"):
                filename = key.split(":", 1)[1]
                plug = None
                try:
                    lp = plugin_loader.plugins.get(filename)
                    plug = lp.plugin if lp is not None else None
                except Exception:
                    plug = None
                if plug is not None:
                    pfn = getattr(plug, "apply_compact_mode", None)
                    if pfn is not None:
                        try:
                            pfn()
                        except Exception as e:
                            log.warn(f"[КОМПАКТ] Плагин {filename}: {e}")

    # ── Трей ─────────────────────────────────────────────────────────────
    def _wire_tray(self):
        self.tray.show_requested.connect(self._show_from_tray)
        self.tray.quit_requested.connect(self._quit_app)
        self.tray.toggle_sorter.connect(self._tray_toggle_sorter)
        self.tray.toggle_shade_mod.connect(self._tray_toggle_shade_mod)
        self.tray.toggle_shade_act.connect(self._tray_toggle_shade_act)
        self.tray.sort_now.connect(self._sort_now)
        self.tray.plugins_clicked.connect(lambda: self._on_page_selected("plugins"))

    # ── Плавность интерфейса ───────────────────────────────────────────
    def apply_animations(self):
        """Применяет настройку анимаций ко всему живому интерфейсу.

        Длительности читаются виджетами при каждом запуске анимации
        (ui/theme/motion.py), но у уже созданных объектов длительность
        оставалась прежней; этот вызов просит их пересчитать себя.
        """
        for page in self.pages.values():
            fn = getattr(page, "apply_animations", None)
            if callable(fn):
                try:
                    fn()
                except Exception as e:
                    log.warn(f"[UI] Анимации {type(page).__name__}: {e}")
        log.info("[UI] Анимации интерфейса: "
                 + ("включены" if motion.enabled() else "выключены"))

    # ── Всплывающие уведомления ──────────────────────────────────────────
    def toast(self, text: str, kind: str = "info", title: str = "",
              timeout: int = 3200):
        """Показать тост. Основной способ сообщить о результате."""
        try:
            return self.toasts.notify(text, kind=kind, title=title,
                                      timeout=timeout)
        except Exception as e:
            log.warn(f"[ТОСТ] {e}")
            return None

    # ── Таймеры ──────────────────────────────────────────────────────────
    def _start_timers(self):
        self._tel_timer = QTimer(self)
        self._tel_timer.timeout.connect(self._on_telemetry_tick)
        self._tel_timer.start(800)

        self._sensors_timer = QTimer(self)
        self._sensors_timer.timeout.connect(self._on_sensors_tick)
        self._sensors_timer.start(2000)

        self._plugin_timer = QTimer(self)
        self._plugin_timer.timeout.connect(self._on_plugin_tick)
        self._plugin_timer.start(1000)

        self._hr_timer = QTimer(self)
        self._hr_timer.timeout.connect(self._on_hot_reload_tick)
        self._hr_timer.start(1500)

        self._disco_timer = QTimer(self)
        self._disco_timer.timeout.connect(self._on_disco_tick)

        # Тик инспектора отдельно от телеметрии: аптайм меняется каждую
        # секунду, а цифры CPU приходят реже (800 мс) и могут повторяться.
        self._ui_timer = QTimer(self)
        self._ui_timer.timeout.connect(self._inspector_live)
        self._ui_timer.start(1000)

    def _on_telemetry_tick(self):
        try:
            import psutil
            cpu = psutil.cpu_percent(interval=None)
            ram = psutil.virtual_memory().percent
            self._last_cpu, self._last_ram = cpu, ram
            bus.emit("telemetry_update", cpu=cpu, ram=ram)
            self._inspector_live()
        except Exception:
            pass

    def _on_sensors_tick(self):
        try:
            snap = sensors.get_snapshot()
            self._last_snapshot = snap
            bus.emit("sensors_update", snapshot=snap)
            self._inspector_live()
        except Exception:
            pass

    def _on_plugin_tick(self):
        for lp in plugin_loader.active_plugins():
            try:
                lp.plugin.on_tick()
            except Exception as e:
                log.warn(f"[ПЛАГИНЫ] {lp.filename} tick: {e}")

    def _on_hot_reload_tick(self):
        try:
            plugin_loader.check_hot_reload(self)
        except Exception:
            pass

    # ── Навигация ────────────────────────────────────────────────────────
    def _on_page_selected(self, key: str):
        if self._navigating:
            return
        page = self.pages.get(key)
        if page is None:
            return

        self._navigating = True
        try:
            first_time = self.stack.currentWidget() is not page
            self.stack.setCurrentWidget(page)
            self.sidebar.select(key)
            title = self._page_titles.get(key, key.replace("plugin:", ""))
            hint = self._page_hints.get(
                key, "Раздел плагина" if key.startswith("plugin:") else ""
            )
            self.titlebar.set_page(title, hint)
            self._fill_inspector(key, title, hint)
        finally:
            self._navigating = False

        if first_time:
            self._fade_in(page)

    def _fill_inspector(self, key: str, title: str = "", hint: str = ""):
        """Наполняет инспектор контекстом раздела.

        Ключ раздела выбирает построитель из INSPECTOR_BUILDERS
        (см. начало файла). Для страниц плагинов работает общий
        построитель _insp_plugin: он берёт метаданные из загрузчика
        и кэша конфига, поэтому показывает сведения и о выгруженном
        плагине.
        """
        self.inspector.set_section(title or key, hint)
        self._insp_live = []

        builder = INSPECTOR_BUILDERS.get(key)
        if builder is None:
            builder = _insp_plugin if key.startswith("plugin:") else _insp_default
        try:
            # Сигнатура одна на всех: (mw, inspector, key). Лишний
            # аргумент построители без него просто игнорируют.
            builder(self, self.inspector, key)
        except Exception as e:
            log.warn(f"[ИНСПЕКТОР] {key}: {e}")

        self._inspector_live()

    def _insp_bind(self, key: str, getter, unit: str = ""):
        """Регистрирует живую строку инспектора и возвращает её ключ.

        Показывается она сразу («—»), а значение подставляет
        _inspector_live на каждом тике.
        """
        self.inspector.add_row(key, "—", unit)
        self._insp_live.append((key, getter))
        return key

    def _inspector_live(self):
        """Обновляет живые значения инспектора (без пересборки строк)."""
        # Скрытая панель не обновляется: на 1 секунду тика это лишние
        # обращения к psutil и перерисовка виджетов, которых не видно.
        if not getattr(self, "_inspector_open", False):
            return
        for key, getter in list(getattr(self, "_insp_live", None) or ()):
            try:
                self.inspector.update_row(key, getter())
            except Exception:
                continue

    def _fade_in(self, page):
        """Мягкое появление страницы.

        Эффект прозрачности снимается сразу после анимации: пока
        QGraphicsOpacityEffect висит на виджете, Qt рендерит его
        в отдельный буфер, из-за чего ломается grab() (скриншоты
        страниц и диалогов плагинов) и подсветка наведения
        у дочерних виджетов.
        """
        # Выключенные анимации: страница появляется готовой, эффекта
        # прозрачности нет вообще — иначе Qt на один кадр выводит
        # страницу полупрозрачной и это читается как мерцание.
        if not motion.enabled():
            self._clear_fade()
            return

        self._clear_fade()
        try:
            effect = QGraphicsOpacityEffect(page)
            effect.setOpacity(0.0)
            page.setGraphicsEffect(effect)

            anim = QPropertyAnimation(effect, b"opacity", self)
            anim.setDuration(motion.ms(PAGE_FADE_MS))
            anim.setStartValue(0.0)
            anim.setEndValue(1.0)
            anim.setEasingCurve(QEasingCurve.OutCubic)
            anim.finished.connect(self._clear_fade)
            self._fade_page = page
            self._fade_anim = anim
            anim.start()
        except Exception as e:
            log.warn(f"[UI] Анимация страницы: {e}")
            self._clear_fade()

    def _clear_fade(self):
        page = self._fade_page
        anim = self._fade_anim
        self._fade_page = None
        self._fade_anim = None

        if anim is not None:
            try:
                anim.stop()
            except Exception:
                pass
            try:
                anim.deleteLater()
            except Exception:
                pass
        if page is not None:
            try:
                if page.graphicsEffect() is not None:
                    page.setGraphicsEffect(None)
            except Exception:
                pass

    # ── Терминал: команды ────────────────────────────────────────────────
    def _on_terminal_cmd(self, text: str):
        raw = text.strip()
        low = raw.lower()

        # ── Пасхалка: скрытый режим Operator ─────────────────────────────
        # Слово берётся из настроек. Команда не описана в help
        # и никак не подсказывается: пользователь должен знать слово,
        # иначе для него это просто неизвестная команда.
        code_word = (getattr(CONFIG, "easter_egg_word", "") or "").strip().lower()
        if code_word and low == code_word:
            if self._operator_unlocked:
                self.terminal.append_line("SYS", "Режим уже активен.")
            else:
                self._operator_unlocked = True
                self.setWindowTitle(f"{self._base_title} [OPERATOR ROOT]")
                self.titlebar.set_operator(True)
                self.terminal.append_line(
                    "OK",
                    "ДОСТУП ПОДТВЕРЖДЁН. Режим Operator активен."
                )
                self.terminal.append_line(
                    "INFO",
                    "Введи 'help', чтобы увидеть полный список команд."
                )
            return

        if low == "logout":
            if self._operator_unlocked:
                self._operator_unlocked = False
                self._stop_disco()
                self.setWindowTitle(self._base_title)
                self.titlebar.set_operator(False)
                self.terminal.append_line("WARN", "Расширенный режим выключен.")
            else:
                self.terminal.append_line("INFO", "Ты и так в обычном режиме пользователя.")
            return

        if low in ("help", "?", "помощь"):
            self.terminal.append_line(
                "SYS",
                "Базовые команды: help | sort | subsort | dups | scan | clean | "
                "theme <graphite|paper|ice> | clear | exit | kill"
            )
            if self._operator_unlocked:
                self.terminal.append_line(
                    "WARN",
                    "[OPERATOR]: matrix | disco | panic | flashbang | overclock | "
                    "coffee | hack <цель> | oracle | whoami | lockdown | rickroll | "
                    "sudo rm -rf / | logout"
                )
            return

        if low == "sort":
            self._sort_now()
            return
        if low == "subsort":
            self._run_subsort()
            return
        if low == "dups":
            self._run_dups()
            return
        if low == "scan":
            self._run_scan()
            return
        if low == "clean":
            self._run_clean()
            return
        if low == "clear":
            self.terminal.clear()
            return
        if low.startswith("theme"):
            parts = raw.split(maxsplit=1)
            if len(parts) == 2:
                self._change_theme(parts[1].strip().lower())
            else:
                self.terminal.append_line(
                    "INFO", "Доступные темы: " + ", ".join(THEMES.keys())
                )
            return
        if low == "exit":
            self._quit_app()
            return
        if low == "kill":
            self._emergency_kill()
            return

        secret_prefixes = (
            "matrix", "disco", "rave", "panic", "boss", "flashbang",
            "overclock", "coffee", "espresso", "hack", "oracle", "taro",
            "whoami", "status", "lockdown", "rickroll", "sudo rm -rf", "delete system32",
        )
        is_secret_attempt = any(low == p or low.startswith(p + " ") for p in secret_prefixes)

        if is_secret_attempt and not self._operator_unlocked:
            # Намеренно нейтральное сообщение без слова «Operator»:
            # обычная опечатка в команде не должна раскрывать,
            # что в программе есть скрытый режим.
            self.terminal.append_line(
                "ERR",
                f"Неизвестная команда: {raw}"
            )
            return

        if self._operator_unlocked and is_secret_attempt:
            self._handle_secret_cmd(raw, low)
            return

        self.terminal.append_line("ERR", f"Неизвестная команда: {text}")

    # ── Обработчик секретных команд Operator ─────────────────────────────
    def _handle_secret_cmd(self, raw: str, low: str):
        if low == "matrix":
            self.terminal.append_line("OK", "Wake up... The Matrix has you.")
            def worker():
                lines = [
                    "01001111 01110000 01100101 01110010 01100001 01110100 01101111 01110010",
                    "[NET] Обход шлюзов Arasaka... [OK]",
                    "[SYS] Перехват нейро-трафика на порту 31337... [OK]",
                    "Следуй за белым кроликом...",
                ]
                for ln in lines:
                    self.terminal_msg.emit("INFO", ln)
                    time.sleep(0.45)
            threading.Thread(target=worker, daemon=True).start()
            return

        if low in ("disco", "rave"):
            if self._disco_active:
                self._stop_disco()
                self.terminal.append_line("SYS", "Кибер-рейв остановлен. Возвращаем стабильность.")
            else:
                self._disco_active = True
                self._disco_timer.start(350)
                self.terminal.append_line("WARN", "UNCE UNCE UNCE! Кибер-рейв активирован (введи 'disco' для стопа).")
            return

        if low in ("panic", "boss"):
            self.terminal.append_line("WARN", "[PANIC] Экстренная маскировка! Сворачиваемся в тень...")
            CONFIG.shade_module_on = True
            CONFIG.shade_enabled = True
            CONFIG.shade_level = 1.0
            CONFIG.save()
            bus.emit("shade_module_toggled", enabled=True)
            QTimer.singleShot(250, self.hide)
            return

        if low == "flashbang":
            self.terminal.append_line("WARN", "ЛОЖИСЬ! Светошумовая пошла!")
            orig_style = self.styleSheet()
            self.setStyleSheet("QMainWindow, QWidget { background: #ffffff; color: #ffffff; }")
            def restore():
                self.setStyleSheet(orig_style)
                self.terminal.append_line("ERR", "Зрение восстанавливается... Уши всё ещё звенят.")
            QTimer.singleShot(1200, restore)
            return

        if low == "overclock":
            def worker():
                self.terminal_msg.emit("WARN", "[OC] Снятие лимитов питания ядра... Множитель x99.0")
                time.sleep(0.6)
                for freq, temp in [("5.8 ГГц", 78), ("7.4 ГГц", 96), ("9.2 ГГц", 124), ("14.6 ГГц", 146)]:
                    bus.emit("telemetry_update", cpu=99.9, ram=98.4)
                    self.terminal_msg.emit("ERR", f"[CRITICAL] Частота: {freq} | Температура текстолита: {temp}°C!")
                    time.sleep(0.55)
                self.terminal_msg.emit("OK", "[OC] Сработала защита от превращения ПК в термоядерный реактор. Откат в штатный режим.")
            threading.Thread(target=worker, daemon=True).start()
            return

        if low in ("coffee", "espresso"):
            def worker():
                self.terminal_msg.emit("SYS", "[KRUPS-CORE] Прогрев бойлера от видеокарты...")
                time.sleep(0.7)
                self.terminal_msg.emit("INFO", "[KRUPS-CORE] Помол зёрен и экстракция под давлением 19 бар...")
                time.sleep(0.8)
                cup = (
                    "      ( ( (\n"
                    "       ) ) )\n"
                    "    ..........\n"
                    "    |        |]\n"
                    "    \\        /\n"
                    "     `------'   Двойной эспрессо для Operator готов!"
                )
                self.terminal_msg.emit("OK", "\n" + cup)
            threading.Thread(target=worker, daemon=True).start()
            return

        if low == "hack" or low.startswith("hack "):
            parts = raw.split(maxsplit=1)
            target = parts[1].strip() if len(parts) == 2 else "Пентагон"
            def worker():
                self.terminal_msg.emit("SYS", f"[EXPLOIT] Инициализация атаки на цель: «{target}»...")
                time.sleep(0.5)
                steps = [
                    f"Сканирование портов {target}... открыт порт 443 (уязвим)",
                    "Подбор пароля: qwerty123 [FAIL] -> admin2026 [FAIL] -> trustno1 [SUCCESS!]",
                    "Обход капчи «Я не робот» с первого раза...",
                    f"Скачивание секретных архивов с «{target}» (100%)...",
                ]
                for st in steps:
                    self.terminal_msg.emit("INFO", "  > " + st)
                    time.sleep(0.6)
                self.terminal_msg.emit("OK", f"[PWNED] Цель «{target}» успешно взломана. Логи зачищены.")
            threading.Thread(target=worker, daemon=True).start()
            return

        if low in ("oracle", "taro"):
            predictions = [
                "Карта «Башня»: сегодня лучше не трогать рабочий код перед сном.",
                "Карта «Маг»: любой баг решится с первой перезагрузки, но это не точно.",
                "Карта «Колесо Фортуны»: в папке Downloads скоро появится что-то очень нужное.",
                "Карта «Император»: сегодня твой день — пиши код, всё скомпилируется с первого раза.",
                "Карта «Отшельник»: завари кофе, выключи лишние мониторы и просто почиль.",
                "Карта «Звезда»: намечается отличный апгрейд или удачная находка.",
            ]
            self.terminal.append_line("WARN", f"[МАТЬ ТАРО] {random.choice(predictions)}")
            return

        if low in ("whoami", "status"):
            import getpass
            try:
                user = getpass.getuser()
            except Exception:
                user = "user"
            self.terminal.append_line(
                "OK",
                f"USER: {user} | ROLE: Operator | "
                f"THEME: {CONFIG.theme} | SORTED FILES: {CONFIG.sorter_total_sorted}"
            )
            return

        if low == "lockdown":
            self.terminal.append_line("WARN", "[LOCKDOWN] Активирован протокол полной изоляции!")
            CONFIG.sorter_enabled = True
            CONFIG.shade_module_on = True
            CONFIG.shade_enabled = True
            CONFIG.save()
            sorter.start()
            bus.emit("sorter_toggled", enabled=True)
            bus.emit("shade_module_toggled", enabled=True)
            self._run_scan()
            return

        if low == "rickroll":
            def worker():
                lyrics = [
                    "♪ Never gonna give you up...",
                    "♪ Never gonna let you down...",
                    "♪ Never gonna run around and desert you...",
                    "♪ Never gonna make you cry, never gonna say goodbye!",
                ]
                for line in lyrics:
                    self.terminal_msg.emit("INFO", line)
                    time.sleep(0.75)
            threading.Thread(target=worker, daemon=True).start()
            return

        if low.startswith("sudo rm -rf") or low == "delete system32":
            def worker():
                self.terminal_msg.emit("ERR", "[ROOT] ВНИМАНИЕ! Запущено принудительное удаление C:\\Windows\\System32...")
                time.sleep(0.7)
                for pct in (14, 39, 68, 91, 99):
                    self.terminal_msg.emit("WARN", f"Удаление системных библиотек... {pct}%")
                    time.sleep(0.55)
                time.sleep(0.6)
                self.terminal_msg.emit("OK", "Шутка. Я бы без тебя скучал, Operator :) Файлы на месте.")
            threading.Thread(target=worker, daemon=True).start()
            return

    def _on_disco_tick(self):
        keys = list(THEMES.keys())
        nxt = keys[(keys.index(CONFIG.theme) + 1) % len(keys)] if CONFIG.theme in keys else keys[0]
        CONFIG.theme = nxt
        self._apply_theme(nxt)

    def _stop_disco(self):
        if self._disco_active:
            self._disco_active = False
            self._disco_timer.stop()
            CONFIG.save()

    # ── Команды-действия (в фоновых потоках) ─────────────────────────────
    def _sort_now(self):
        threading.Thread(target=sorter.run_cycle_now, daemon=True).start()

    def _run_subsort(self):
        threading.Thread(target=sorter.run_subsort, daemon=True).start()

    def _run_dups(self):
        threading.Thread(target=sorter.find_duplicates, daemon=True).start()

    def _run_clean(self):
        threading.Thread(target=sorter.clean_temp, daemon=True).start()

    def _run_scan(self):
        def worker():
            threats = security_scan()
            # Итог уходит сигналом, а не прямо в UI: проверка идёт
            # в фоновом потоке, а виджеты трогать из него нельзя.
            self.scan_finished.emit(len(threats or ()))
            if threats:
                self.threats_found.emit(
                    [t for t in threats if t.can_quarantine]
                )
            else:
                self.terminal_msg.emit("OK", "[ЗАЩИТА] Угроз не обнаружено.")
        threading.Thread(target=worker, daemon=True).start()

    def _on_scan_finished(self, count: int):
        """Итог проверки защитником тостом, а не только строкой лога.

        Раньше «ничего не найдено» не сообщалось вообще: пользователь
        не понимал, закончилась проверка или ещё идёт.
        """
        if count:
            self.toast(f"Найдено объектов: {count}", kind="warn",
                       title="ЗАЩИТНИК")
        else:
            self.toast("Подозрительных объектов не найдено", kind="ok",
                       title="ЗАЩИТНИК")

    def _ask_quarantine(self, threats: list):
        """Спрашивает про карантин своим окном, а не QMessageBox.

        QMessageBox на Windows рисуется системным шрифтом и системными
        кнопками: посреди тёмного окна появлялась светлая полоса с
        акцентом из «Персонализации», а не из палитры Sentinel.
        """
        try:
            if not threats:
                return
            answer = SentinelDialog.confirm(
                self,
                "Sentinel Защитник",
                f"Найдено подозрительных объектов: {len(threats)}.\n"
                "Переместить их в карантин? Файлы будут изолированы "
                "в папку карантина и не пострадают.",
                ok_text="В карантин",
                cancel_text="Оставить",
                kind="shield",
                danger=True,
                theme=self.theme,
            )
            if answer:
                threading.Thread(
                    target=security_quarantine, args=(threats,), daemon=True
                ).start()
                self.toast(f"В карантин отправлено объектов: {len(threats)}",
                           kind="ok", title="ЗАЩИТНИК")
            else:
                self.toast("Объекты оставлены без изменений", kind="warn",
                           title="ЗАЩИТНИК")
        except Exception as e:
            log.warn(f"[ЗАЩИТА] диалог: {e}")

    def _change_theme(self, name: str):
        if name not in THEMES:
            self.terminal.append_line(
                "ERR", f"Нет темы «{name}». Доступно: {', '.join(THEMES.keys())}"
            )
            return
        CONFIG.theme = name
        CONFIG.save()
        self._apply_theme(name)
        self.terminal.append_line("SYS", f"Тема переключена: {name}")
        self.toast(f"Оформление: {theme_label(name)}", kind="ok",
                   title="ТЕМА", timeout=2200)

    # ── Хоткей / трей ────────────────────────────────────────────────────
    def _on_hotkey_toggle_shade(self):
        """Затемнение по горячей клавише.

        Вызывается сигналом ``shade_hotkey``, то есть всегда в потоке
        интерфейса: страница затемнения строит оверлеи на каждый монитор
        и показывает тост.
        """
        bus.emit("shade_toggle_requested")

    def _on_sorter_toggled_bus(self, data: dict):
        """Статус-строка повторяет состояние сортировщика.

        Подписка на шину, а не вызовы из конкретных мест: сортировщик
        включают трей, страница «Обзор» и настройки — и все они
        должны менять одну строку состояния.
        """
        enabled = bool(data.get("enabled", CONFIG.sorter_enabled))
        self.statusbar.set_sorter(enabled, CONFIG.sorter_total_sorted)

    def _tray_toggle_sorter(self):
        CONFIG.sorter_enabled = not CONFIG.sorter_enabled
        CONFIG.save()
        if CONFIG.sorter_enabled:
            sorter.start()
        else:
            sorter.stop()
        bus.emit("sorter_toggled", enabled=CONFIG.sorter_enabled)
        log.info(f"[СОРТ] Из трея: {'ВКЛ' if CONFIG.sorter_enabled else 'ВЫКЛ'}")
        self.toast(
            "Авто-сортировщик включён" if CONFIG.sorter_enabled
            else "Авто-сортировщик выключен",
            kind="ok" if CONFIG.sorter_enabled else "warn",
            title="СОРТИРОВЩИК",
        )

    def _tray_toggle_shade_mod(self):
        CONFIG.shade_module_on = not CONFIG.shade_module_on
        CONFIG.save()
        bus.emit("shade_module_toggled", enabled=CONFIG.shade_module_on)
        log.info(f"[ЭКРАНЫ] Модуль из трея: {'ВКЛ' if CONFIG.shade_module_on else 'ВЫКЛ'}")
        self.toast(
            "Модуль затемнения включён" if CONFIG.shade_module_on
            else "Модуль затемнения выключен",
            kind="ok" if CONFIG.shade_module_on else "warn",
            title="ЭКРАНЫ",
        )

    def _tray_toggle_shade_act(self):
        bus.emit("shade_toggle_requested")

    # ── Окно ─────────────────────────────────────────────────────────────
    def _show_from_tray(self):
        self.show()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event):
        event.ignore()
        self.hide()
        try:
            self.tray.message(
                "Sentinel OS",
                "Приложение свёрнуто в трей. ПКМ по иконке → Выход.",
            )
        except Exception:
            pass

    # ── Выход (штатный и экстренный) ────────────────────────────────────
    def _quit_app(self):
        self._emergency_kill()

    def _emergency_kill(self):
        """Полностью выгружает плагины, скрывает оверлеи и убивает процесс в Диспетчере задач."""
        try:
            log.info("[APP] Экстренное завершение работы...")
            self._stop_disco()

            try:
                log_bus.new_line.disconnect(self.terminal._on_log_line)
            except Exception:
                pass

            for stop_fn in (sorter.stop, sensors.stop_poller, hotkeys.stop):
                try:
                    stop_fn()
                except Exception:
                    pass

            if hasattr(plugin_loader, "unload_all"):
                try:
                    plugin_loader.unload_all()
                except Exception:
                    pass
            else:
                for fname in list(getattr(plugin_loader, "plugins", {}).keys()):
                    try:
                        plugin_loader.unload_one(fname)
                    except Exception:
                        pass

            app = QApplication.instance()
            if app is not None:
                for w in list(app.topLevelWidgets()):
                    try:
                        w.hide()
                        w.close()
                    except Exception:
                        pass

            try:
                self.tray.hide()
            except Exception:
                pass

            if app is not None:
                app.processEvents()
        except Exception:
            pass

        gc.collect()

        # Жёсткое завершение текущего PID через WinAPI (мгновенно убирает из Диспетчера задач)
        try:
            pid = os.getpid()
            PROCESS_TERMINATE = 0x0001
            handle = ctypes.windll.kernel32.OpenProcess(PROCESS_TERMINATE, False, pid)
            if handle:
                ctypes.windll.kernel32.TerminateProcess(handle, 0)
                ctypes.windll.kernel32.CloseHandle(handle)
        except Exception:
            pass

        os._exit(0)
