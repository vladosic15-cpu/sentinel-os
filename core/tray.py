"""
Системный трей Sentinel OS (QSystemTrayIcon).

Почему иконки рисуются, а не берутся из эмодзи:
Меню трея было единственным местом, где ещё стояли цветные системные
символы («🖥 📂 ⚡ 🌑 🧩 ☠»). В Windows они рисуются шрифтом Segoe UI Emoji
в своей палитре: рядом с монохромным интерфейсом это выглядело набором
наклеек, а на 16 px значок «☠» вообще превращался в пятно. Теперь глифы
берутся из общего набора ui/widgets/icons.py — тот же штрих 1.6 px,
тот же рисунок, что в рейке навигации, и цвет из словаря темы.

Запасная иконка трея тоже перестала быть «бирюзовым квадратом из старой
темы»: цвета берутся из THEMES[DEFAULT_THEME], потому что трей строится
ДО применения темы пользователя, и захардкоженный #00f0ff из темы
cyber-night не имел ни малейшего отношения к новой палитре.

Сейчас на этой иконке — тот же пульс и тот же градиент, что у знака
приложения: иконка в трее перестала спорить с иконкой в `Пуске`.
"""
from PySide6.QtCore import QObject, QRectF, Qt, Signal
from PySide6.QtGui import (
    QAction, QColor, QGuiApplication, QIcon, QLinearGradient, QPainter, QPixmap,
)

from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from core.paths import ICON_FILE
from ui.theme.themes import THEMES, DEFAULT_THEME, color as theme_color
from ui.widgets import icons

# Глиф и роль цвета для каждого пункта меню.
MENU_ITEMS = (
    ("open",     "Открыть Sentinel OS",                "monitor",  "muted"),
    ("sort_now", "Разобрать загрузки сейчас",          "inbox",    "muted"),
    ("sorter",   "Авто-сортировщик (ВКЛ / ВЫКЛ)",      "bolt",     "muted"),
    ("shade",    "Затемнение экранов (Переключить)",   "moon",     "muted"),
    ("plugins",  "Плагины",                            "puzzle",   "muted"),
    ("quit",     "Выход (убить процесс)",              "power",    "danger"),
)

ICON_SIZE = 16


def _dpr() -> float:
    """Плотность экрана: на 150 % иконка трея должна остаться резкой."""
    try:
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            return float(screen.devicePixelRatio() or 1.0)
    except Exception:
        pass
    return 1.0


def tray_colors(theme: dict) -> dict:
    """Цвета трея из словаря темы (с запасом на неполную тему)."""
    t = theme or THEMES[DEFAULT_THEME]
    return {
        "accent":  theme_color(t.get("accent_primary"), "#38BDF8"),
        "second":  theme_color(t.get("accent_purple"), "#A78BFA"),
        "danger":  theme_color(t.get("accent_danger"), "#F43F5E"),
        "muted":   theme_color(t.get("text_muted"), "#9BA1AB"),
        "dim":     theme_color(t.get("text_dim"), "#5C6169"),
        "base":    theme_color(t.get("bg_dark"), "#0B0C0E"),
    }


def glyph_icon(name: str, colour, size: int = ICON_SIZE) -> QIcon:
    """QIcon глифа из общего набора — для QAction в меню трея."""
    return icons.icon(name, colour, size)


def _tile_gradient(col: dict, side: int, shade_active: bool, border: float = 2.0):
    """Градиент плитки знака: слева акцент, справа фиолетовый.

    Тот же переход, что в иконке приложения (tools/make_icon.py).
    Когда экраны затемнены (`shade_active`), цвета меняются местами:
    по значку в трее видно, в каком состоянии программа.
    """
    first = QColor(col["second"] if shade_active else col["accent"])
    second = QColor(col["accent"] if shade_active else col["second"])

    g = QLinearGradient(border, border, side - border, side - border)
    g.setColorAt(0.0, first)
    g.setColorAt(1.0, second)
    return g


def _build_fallback_icon(shade_active: bool = False,
                         theme: dict | None = None) -> QIcon:
    """Иконка трея, если sentinel.ico не нашлась.

    Залитый акцентом скруглённый квадрат с пульсом цвета фона окна:
    на 16 px в трее читается как знак приложения, а не как цветное пятно.
    Пульс — тот же, что в шапке и в иконке (см. icons.PULSE_POINTS).
    """
    t = theme or THEMES[DEFAULT_THEME]
    col = tray_colors(t)

    dpr = _dpr()
    side = 32
    pm = QPixmap(int(side * dpr), int(side * dpr))
    pm.fill(Qt.transparent)
    pm.setDevicePixelRatio(dpr)

    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.scale(dpr, dpr)

    p.setPen(Qt.NoPen)
    p.setBrush(_tile_gradient(col, side, shade_active))
    p.drawRoundedRect(QRectF(2.0, 2.0, side - 4.0, side - 4.0), 8.0, 8.0)

    icons.paint(p, "activity", 2.0, 2.0, 28.0, col["base"])
    p.end()

    return QIcon(pm)


class SentinelTray(QObject):
    show_requested   = Signal()
    quit_requested   = Signal()
    toggle_sorter    = Signal()
    toggle_shade_mod = Signal()
    toggle_shade_act = Signal()
    sort_now         = Signal()
    plugins_clicked  = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._shade_active = False
        self._theme: dict = dict(THEMES[DEFAULT_THEME])

        self.tray = QSystemTrayIcon(parent)
        self.tray.setToolTip("Sentinel OS · Командный центр")

        self.menu = QMenu()
        self.actions: dict = {}

        self._add_action("open", "show_requested")
        self.menu.addSeparator()
        self._add_action("sort_now", "sort_now")
        self._add_action("sorter", "toggle_sorter")
        self._add_action("shade", "toggle_shade_act")
        self._add_action("plugins", "plugins_clicked")
        self.menu.addSeparator()
        self._add_action("quit", "quit_requested")

        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(self._on_activated)

        self.apply_theme(self._theme)
        self.update_icon(False)

    # ── Меню ─────────────────────────────────────────────────────────────
    def _add_action(self, key: str, signal_name: str):
        label = next((item[1] for item in MENU_ITEMS if item[0] == key), key)
        action = QAction(label, self.menu)
        # Подключение по имени сигнала: меню и сигналы объявлены рядом,
        # и опечатка в имени упала бы при построении трея, а не молча
        # оставляла пункт без действия.
        action.triggered.connect(getattr(self, signal_name).emit)
        self.menu.addAction(action)
        self.actions[key] = action
        return action

    def apply_theme(self, theme: dict):
        """Перекрашивает глифы меню под текущую тему."""
        self._theme = theme or dict(THEMES[DEFAULT_THEME])
        col = tray_colors(self._theme)
        for key, _label, glyph, role in MENU_ITEMS:
            action = self.actions.get(key)
            if action is None:
                continue
            colour = col["danger"] if role == "danger" else col["muted"]
            action.setIcon(glyph_icon(glyph, colour))

    # ── Иконка в трее ────────────────────────────────────────────────────
    def update_icon(self, shade_active: bool = False):
        self._shade_active = bool(shade_active)
        if ICON_FILE.exists():
            icon = QIcon(str(ICON_FILE))
            if not icon.isNull():
                self.tray.setIcon(icon)
                return
        self.tray.setIcon(_build_fallback_icon(shade_active, self._theme))

    def _on_activated(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.show_requested.emit()

    def show(self):
        self.tray.show()

    def hide(self):
        self.tray.hide()

    def message(self, title: str, text: str, duration_ms: int = 3000):
        if self.tray.isVisible():
            self.tray.showMessage(title, text, QSystemTrayIcon.Information, duration_ms)
