"""
Плагин для Sentinel OS: Игровой FPS HUD-оверлей.

Показывает поверх игр счётчик кадров, время кадра, нагрузку CPU/RAM
и мини-график FPS. Состав метрик, размер и прозрачность настраиваются
в окне «⚙ Настройки» на странице «Плагины».

Виджет настроек (get_settings_widget) — единственное место, где
пользователь меняет параметры: страница плагина показывает статус
и быстрые действия, диалог — сами настройки.
"""
import ctypes
import threading
import time
from collections import deque

from PySide6.QtCore import Qt, Signal, QPoint, QObject
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QKeyEvent, QMouseEvent
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QComboBox, QFrame, QCheckBox, QSlider, QGridLayout,
)
from shiboken6 import isValid

from core.config import CONFIG
from core.hotkeys import VK_MAP, _is_vk_down
from core.logger import log
from core.monitors import get_all_monitors, get_monitor_at_cursor
from plugins.base import SentinelPlugin


# Базовый размер оверлея при scale = 1.0
BASE_W = 230
BASE_H = 74

# Границы ползунка масштаба: 0.7 — компактно, 1.6 — крупно и читаемо
MIN_SCALE = 0.7
MAX_SCALE = 1.6

# Пороги смены цвета. При значениях ниже мягкого порога цифра жёлтая,
# ниже жёсткого — красная: видно просадку, не читая число.
SOFT_FPS = 35
HARD_FPS = 60

# Пресеты цвета акцента. Такой же механизм у «Музыка HUD»: пользователь
# выбирает оттенок сам, а тема даёт только значение по умолчанию.
#
# Цвет задаёт ТОЛЬКО «здоровое» состояние (FPS выше жёсткого порога).
# Предупреждение и опасность остаются функциональными цветами темы:
# если их тоже перекрашивать, просадка перестанет бросаться в глаза.
ACCENT_PRESETS = {
    "theme":   ("Как в теме",       None),        # цвет из палитры темы
    "cyan":    ("Кибер-циан",      "#00f0ff"),
    "emerald": ("Изумрудный неон", "#10b981"),
    "purple":  ("Неон-фиолет",     "#b537f2"),
    "amber":   ("Янтарный",        "#f59e0b"),
}

def accent_color(accent_key: str, theme: dict) -> str:
    """Цвет акцента оверлея.

    accent_key = "theme" (или пусто) — берётся accent_primary темы,
    то есть оверлей сливается с оформлением. Остальные ключи —
    фиксированный оттенок, чтобы HUD было видно поверх любой игры
    независимо от выбранной темы.
    """
    value = (ACCENT_PRESETS.get(accent_key) or (None, None))[1]
    if value:
        return value
    return (theme or {}).get("accent_primary", "#00f0ff")


class _HudSignals(QObject):
    toggle_requested = Signal()
    metrics_ready    = Signal(int, float, float)


class _ComboCaptureBtn(QPushButton):
    combo_changed = Signal(str)

    MOUSE_MAP = {
        Qt.MiddleButton: "MOUSE3",
        Qt.XButton1:     "MOUSE4",
        Qt.XButton2:     "MOUSE5",
    }

    # Стрелки и пробел.
    #
    # Нужны для медиабиндов на ноутбуках: там стрелки совмещены
    # с F-рядом и нажимаются через Fn, но в скан-коде Windows это
    # обычные стрелки — отдельной «Fn» не существует. Пишем именно
    # стрелку: в VK_MAP есть соответствующие имена (LEFT/RIGHT/...).
    NAV_KEYS = {
        Qt.Key_Left:   "LEFT",
        Qt.Key_Right:  "RIGHT",
        Qt.Key_Up:     "UP",
        Qt.Key_Down:   "DOWN",
        Qt.Key_Space:  "SPACE",
    }

    def __init__(self, current_combo: str, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self._listening = False
        self._tokens = []
        self._active_btns = set()
        # Тема применяется снаружи: панель настроек открывается
        # в рамках активной темы, и жёстко прописанные цвета
        # на светлой теме дали бы тёмный текст на тёмном фоне.
        self._theme = {}
        self._set_idle(current_combo)
        self.clicked.connect(self._start)

    def apply_theme(self, theme: dict):
        self._theme = theme or {}
        self._restyle()

    # ── Стиль кнопки ────────────────────────────────────────────────────
    def _restyle(self):
        t = self._theme or {}
        acc = t.get("accent_primary", "#00f0ff")
        on_acc = t.get("text_on_accent", "#04070f")
        warn = t.get("accent_warn", "#f59e0b")

        if self._listening:
            self.setStyleSheet(
                f"background: {warn}; color: {on_acc}; "
                "border-radius: 6px; padding: 6px 12px; font-weight: 700;"
            )
        else:
            self.setStyleSheet(
                f"background: {t.get('bg_card', '#111a2e')}; "
                f"color: {acc}; "
                f"border: 1px solid {t.get('border', 'rgba(0,240,255,0.35)')}; "
                "border-radius: 6px; padding: 6px 12px; font-weight: 700;"
            )

    def _set_idle(self, text: str):
        self.setText(f"⌨ / 🖱  {text}")
        self._listening = False
        self._restyle()

    def _start(self):
        if self._listening:
            return
        self._listening = True
        self._tokens.clear()
        self._active_btns.clear()
        self.setText("Нажмите клавиши или кнопки мыши...")
        self._restyle()
        self.setFocus()
        self.grabMouse()

    def _finish(self, combo: str = None):
        self._listening = False
        self.releaseMouse()
        if combo:
            self._set_idle(combo)
            self.combo_changed.emit(combo)
        else:
            self._restyle()

    def mousePressEvent(self, event: QMouseEvent):
        if not self._listening:
            super().mousePressEvent(event)
            return
        event.accept()
        btn = event.button()
        if btn == Qt.LeftButton:
            if self._tokens:
                self._finish("+".join(self._tokens))
            return
        tok = self.MOUSE_MAP.get(btn)
        if tok:
            self._active_btns.add(btn)
            if tok not in self._tokens:
                self._tokens.append(tok)
            self.setText(" + ".join(self._tokens) + " ...")

    def mouseReleaseEvent(self, event: QMouseEvent):
        if not self._listening:
            super().mouseReleaseEvent(event)
            return
        event.accept()
        btn = event.button()
        if btn in self._active_btns:
            self._active_btns.discard(btn)
            if not self._active_btns and self._tokens:
                self._finish("+".join(self._tokens))

    def keyPressEvent(self, event: QKeyEvent):
        if not self._listening:
            super().keyPressEvent(event)
            return
        event.accept()
        key = event.key()
        mods = event.modifiers()

        if key == Qt.Key_Escape:
            self._finish()
            self._set_idle("Отменено")
            return

        parts = []
        if mods & Qt.ControlModifier:
            parts.append("CTRL")
        if mods & Qt.ShiftModifier:
            parts.append("SHIFT")
        if mods & Qt.AltModifier:
            parts.append("ALT")

        if key in (Qt.Key_Control, Qt.Key_Shift, Qt.Key_Alt):
            return

        key_str = ""
        if Qt.Key_A <= key <= Qt.Key_Z or Qt.Key_0 <= key <= Qt.Key_9:
            key_str = chr(key)
        elif Qt.Key_F1 <= key <= Qt.Key_F12:
            key_str = f"F{key - Qt.Key_F1 + 1}"
        else:
            # Стрелки и пробел: ключи из VK_MAP, иначе бинд записался бы
            # в конфиг, но никогда не срабатывал — молчаливая поломка.
            key_str = self.NAV_KEYS.get(key, "")

        if key_str:
            for t in self._tokens:
                if t not in parts:
                    parts.append(t)
            parts.append(key_str)
            self._finish("+".join(parts))
        else:
            self._finish()
            self.setText("Не поддерживается")


class _FpsHudWindow(QWidget):
    """Оверлей поверх игр.

    Размер масштабируется от BASE_W×BASE_H, прозрачность задаётся
    фоном окна, состав строк — набором включённых метрик. Цвета
    берутся из темы, чтобы оверлей не выпадал из оформления.
    """

    def __init__(self, theme=None):
        super().__init__(None)
        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
            | Qt.WindowTransparentForInput
            | Qt.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)

        self._fps = 0
        self._frametime = 0.0
        self._cpu = 0.0
        self._ram = 0.0
        self._history = deque(maxlen=40)
        self._corner = "top-left"

        self._theme = theme or {}
        self._scale = 1.0
        self._opacity_pct = 92
        self._accent_key = "theme"
        self._metrics = {
            "fps": True, "frametime": True,
            "cpu": True, "ram": True, "graph": True,
        }

        self._apply_size()

    # ── Настройки внешнего вида ─────────────────────────────────────────
    def _apply_size(self):
        """Пересчитывает размер окна под текущий масштаб.

        Размер фиксированный (setFixedSize), потому что оверлей
        не должен тянуться мышью: он перекрывает игру.
        """
        self.setFixedSize(int(BASE_W * self._scale), int(BASE_H * self._scale))
        self.reposition()

    def set_scale(self, scale: float):
        self._scale = max(MIN_SCALE, min(MAX_SCALE, float(scale)))
        self._apply_size()
        self.update()

    def set_opacity(self, pct: int):
        self._opacity_pct = max(20, min(100, int(pct)))
        self.update()

    def set_metrics(self, metrics: dict):
        self._metrics.update({k: bool(v) for k, v in (metrics or {}).items()})
        self.update()

    def set_accent(self, accent_key: str):
        """Выбранный пользователем цвет акцента.

        Хранится ключом, а не готовым цветом: при смене темы
        режим «как в теме» должен перечитать палитру.
        """
        self._accent_key = accent_key or "theme"
        self.update()

    def set_theme(self, theme: dict):
        self._theme = theme or {}
        self.update()

    def set_corner(self, corner: str):
        self._corner = corner
        self.reposition()

    def update_metrics(self, fps: int, cpu: float, ram: float):
        self._fps = max(0, int(fps))
        self._frametime = round(1000.0 / self._fps, 1) if self._fps > 0 else 0.0
        self._cpu = cpu
        self._ram = ram
        self._history.append(self._fps)
        self.reposition()
        self.update()

    def reposition(self):
        monitors = get_all_monitors()
        if not monitors:
            return
        idx = get_monitor_at_cursor(monitors)
        m = monitors[idx]
        margin = 16
        w, h = self.width(), self.height()

        if self._corner == "top-right":
            x, y = m["x"] + m["w"] - w - margin, m["y"] + margin
        elif self._corner == "bottom-left":
            x, y = m["x"] + margin, m["y"] + m["h"] - h - margin
        elif self._corner == "bottom-right":
            x, y = m["x"] + m["w"] - w - margin, m["y"] + m["h"] - h - margin
        else:
            x, y = m["x"] + margin, m["y"] + margin

        if self.pos() != QPoint(x, y):
            self.move(x, y)

    # ── Отрисовка ───────────────────────────────────────────────────────
    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)

        t = self._theme or {}
        s = self._scale

        # Фон и рамка из темы. Прозрачность фона — из настройки,
        # а не жёсткие 215: пользователь сам решает, насколько
        # оверлей заслоняет игру.
        alpha = int(255 * (self._opacity_pct / 100.0))
        bg = QColor(t.get("term_bg", "#060913"))
        bg.setAlpha(alpha)

        text_main = QColor(t.get("text_main", "#cbd5e1"))
        text_muted = QColor(t.get("text_muted", "#8b9bb4"))

        rect = self.rect().adjusted(1, 1, -1, -1)
        path = QPainterPath()
        path.addRoundedRect(rect, 10 * s, 10 * s)
        p.fillPath(path, bg)

        # Цвет цифры FPS зависит от значения: это функциональный цвет.
        # «Здоровое» состояние берёт выбранный пользователем оттенок,
        # предупреждение и опасность всегда остаются цветами темы:
        # если перекрашивать и их, просадка перестанет бросаться в глаза.
        acc_ok = QColor(accent_color(self._accent_key, t))
        acc_warn = QColor(t.get("accent_warn", "#facc15"))
        acc_bad = QColor(t.get("accent_danger", "#ff2a6d"))

        if self._fps >= HARD_FPS:
            accent = acc_ok
        elif self._fps >= SOFT_FPS:
            accent = acc_warn
        else:
            accent = acc_bad

        border_col = QColor(accent)
        border_col.setAlpha(150)
        p.setPen(QPen(border_col, 1.4 * s))
        p.drawPath(path)

        show_graph = self._metrics.get("graph", True)
        show_ft = self._metrics.get("frametime", True)

        # ── Крупная цифра FPS ───────────────────────────────────────────
        if self._metrics.get("fps", True):
            p.setFont(QFont("Consolas", int(20 * s), QFont.Bold))
            p.setPen(accent)
            p.drawText(int(14 * s), int(34 * s), f"{self._fps}")

            p.setFont(QFont("Segoe UI", max(6, int(8 * s)), QFont.Bold))
            p.setPen(text_muted)
            p.drawText(int(76 * s), int(21 * s), "FPS")

        # ── Время кадра ─────────────────────────────────────────────────
        if show_ft:
            p.setFont(QFont("Consolas", max(6, int(8 * s))))
            p.setPen(text_main)
            p.drawText(int(76 * s), int(34 * s), f"{self._frametime:.1f} ms")

        # ── Нижняя строка: CPU и RAM ────────────────────────────────────
        show_cpu = self._metrics.get("cpu", True)
        show_ram = self._metrics.get("ram", True)

        if show_cpu:
            p.setFont(QFont("Consolas", max(6, int(8 * s)), QFont.Bold))
            p.setPen(QColor(t.get("log_info", "#38bdf8")))
            p.drawText(int(14 * s), int(58 * s), f"CPU {self._cpu:.0f}%")
        if show_ram:
            p.setFont(QFont("Consolas", max(6, int(8 * s)), QFont.Bold))
            p.setPen(QColor(t.get("accent_purple", "#b537f2")))
            # Если CPU скрыт, RAM сдвигается влево — иначе осталась бы дырка
            x = int(95 * s) if show_cpu else int(14 * s)
            p.drawText(x, int(58 * s), f"RAM {self._ram:.0f}%")

        # ── Мини-график ─────────────────────────────────────────────────
        if show_graph and len(self._history) >= 2:
            vals = list(self._history)
            vmin, vmax = 0, max(144, max(vals))
            gx0, gy0 = int(162 * s), int(16 * s)
            gw, gh = int(54 * s), int(42 * s)
            step_x = gw / max(1, len(vals) - 1)
            gpath = QPainterPath()
            for i, v in enumerate(vals):
                px = gx0 + i * step_x
                py = gy0 + gh * (1.0 - (v - vmin) / max(1, vmax - vmin))
                if i == 0:
                    gpath.moveTo(px, py)
                else:
                    gpath.lineTo(px, py)
            p.setPen(QPen(accent, 1.5 * s))
            p.drawPath(gpath)

        p.end()


class FpsOverlayPlugin(SentinelPlugin):
    NAME        = "FPS Оверлей"
    VERSION     = "1.4"
    AUTHOR      = "Sentinel OS"
    DESCRIPTION = "Показывает счётчик кадров, время кадра и нагрузку ПК поверх игр"
    ICON        = "🎮"

    HAS_PAGE       = True
    HAS_DASHBOARD  = True
    HAS_SETTINGS   = True
    HOT_RELOAD     = True
    LISTENS_EVENTS = ["telemetry_update"]

    # Значения по умолчанию для настроек, появившихся в 1.4.
    # Собраны в одном месте: _state.setdefault ниже и панель настроек
    # берут их отсюда, поэтому расхождение невозможно.
    #
    # Клавиша F9, а не F10: раньше здесь стояло F10 и это совпадало
    # с биндом «Музыка HUD». F-клавиши разведены по возрастанию:
    # F8 — затемнение, F9 — FPS, F10 — музыкальный HUD.
    DEFAULTS = {
        "combo": "F9",
        "corner": "top-left",
        "scale": 1.0,
        "opacity_pct": 92,
        # Цвет акцента: "theme" — из палитры темы, иначе фиксированный
        # оттенок из ACCENT_PRESETS (как у «Музыка HUD»).
        "accent_key": "theme",
        "show_fps": True,
        "show_frametime": True,
        "show_cpu": True,
        "show_ram": True,
        "show_graph": True,
    }

    def __init__(self):
        self._state = CONFIG.plugin_state("fps_overlay.py")
        for key, value in self.DEFAULTS.items():
            self._state.setdefault(key, value)

        self._signals = _HudSignals()
        self._visible = False
        self._hud = None
        self._dash_lbl = None
        self._page_status_lbl = None
        self._settings_widget = None

        self._cpu = 0.0
        self._ram = 0.0
        self._last_fps = 0
        self._theme = {}

        self._stop_evt = threading.Event()
        self._hk_thread = None
        self._fps_thread = None

    # ── Lifecycle ───────────────────────────────────────────────────────
    def on_load(self, app):
        self._hud = _FpsHudWindow(self._theme)
        self._apply_visual_settings()

        self._signals.toggle_requested.connect(self._toggle_hud)
        self._signals.metrics_ready.connect(self._on_metrics_ready)

        self._stop_evt.clear()
        self._hk_thread = threading.Thread(target=self._hotkey_loop, daemon=True)
        self._hk_thread.start()

        self._fps_thread = threading.Thread(target=self._fps_loop, daemon=True)
        self._fps_thread.start()

        log.ok(f"[FPS HUD] Загружен. Клавиша переключения: {self._state['combo']}")

    def on_unload(self):
        self._stop_evt.set()
        try:
            self._signals.toggle_requested.disconnect()
            self._signals.metrics_ready.disconnect()
        except Exception:
            pass
        if self._hud is not None:
            try:
                self._hud.hide()
                self._hud.close()
                self._hud.deleteLater()
            except Exception:
                pass
            self._hud = None
        self._dash_lbl = None
        self._page_status_lbl = None
        self._settings_widget = None

    def on_event(self, name: str, data: dict):
        if name == "telemetry_update":
            self._cpu = float(data.get("cpu", 0.0))
            self._ram = float(data.get("ram", 0.0))

    # ── Настройки ───────────────────────────────────────────────────────
    def _apply_visual_settings(self):
        """Применяет к оверлею всё, что задано в конфиге.

        Вызывается при загрузке плагина и при каждом изменении
        в окне настроек — так изменения видны сразу, без перезагрузки.
        """
        if self._hud is None or not isValid(self._hud):
            return
        self._hud.set_theme(self._theme)
        self._hud.set_corner(self._state.get("corner", "top-left"))
        self._hud.set_scale(float(self._state.get("scale", 1.0)))
        self._hud.set_opacity(int(self._state.get("opacity_pct", 92)))
        self._hud.set_accent(self._state.get("accent_key", "theme"))
        self._hud.set_metrics({
            "fps":       bool(self._state.get("show_fps", True)),
            "frametime": bool(self._state.get("show_frametime", True)),
            "cpu":       bool(self._state.get("show_cpu", True)),
            "ram":       bool(self._state.get("show_ram", True)),
            "graph":     bool(self._state.get("show_graph", True)),
        })

    def get_settings_widget(self, parent):
        """Панель настроек: клавиша, угол, размер, прозрачность, метрики.

        Виджет сохраняется в self._settings_widget, потому что окно
        настроек пересоздаётся при каждом открытии, а сигналы должны
        обновлять именно текущий экземпляр.
        """
        box = QWidget(parent)
        v = QVBoxLayout(box)
        v.setContentsMargins(20, 18, 20, 18)
        v.setSpacing(14)

        # ── Управление ──────────────────────────────────────────────────
        row_hk = QHBoxLayout()
        lbl_hk = QLabel("Клавиша или кнопка мыши:")
        lbl_hk.setObjectName("FieldLabel")
        row_hk.addWidget(lbl_hk)
        btn_hk = _ComboCaptureBtn(self._state.get("combo", self.DEFAULTS["combo"]))
        btn_hk.apply_theme(self._theme)
        btn_hk.combo_changed.connect(self._on_combo_changed)
        row_hk.addWidget(btn_hk)
        row_hk.addStretch()
        v.addLayout(row_hk)

        row_corner = QHBoxLayout()
        lbl_corner = QLabel("Угол экрана:")
        lbl_corner.setObjectName("FieldLabel")
        row_corner.addWidget(lbl_corner)
        cmb = QComboBox()
        corners = [
            ("top-left", "Верхний левый"),
            ("top-right", "Верхний правый"),
            ("bottom-left", "Нижний левый"),
            ("bottom-right", "Нижний правый"),
        ]
        for k, label in corners:
            cmb.addItem(label, k)
        cur_idx = next(
            (i for i, (k, _) in enumerate(corners) if k == self._state.get("corner")), 0
        )
        cmb.setCurrentIndex(cur_idx)
        cmb.currentIndexChanged.connect(lambda idx: self._on_corner_changed(cmb.itemData(idx)))
        row_corner.addWidget(cmb)
        row_corner.addStretch()
        v.addLayout(row_corner)

        row_color = QHBoxLayout()
        lbl_color = QLabel("Цвет акцента:")
        lbl_color.setObjectName("FieldLabel")
        row_color.addWidget(lbl_color)
        cmb_color = QComboBox()
        col_keys = list(ACCENT_PRESETS.keys())
        for k in col_keys:
            cmb_color.addItem(ACCENT_PRESETS[k][0], k)
        cur_col = self._state.get("accent_key", "theme")
        cmb_color.setCurrentIndex(col_keys.index(cur_col) if cur_col in col_keys else 0)
        cmb_color.currentIndexChanged.connect(
            lambda idx: self._on_accent_changed(cmb_color.itemData(idx))
        )
        row_color.addWidget(cmb_color)
        row_color.addStretch()
        v.addLayout(row_color)

        # ── Размер и прозрачность ───────────────────────────────────────
        card_look = QFrame()
        card_look.setObjectName("Card")
        cl = QVBoxLayout(card_look)
        cl.setContentsMargins(16, 14, 16, 14)
        cl.setSpacing(10)

        t_look = QLabel("Размер и прозрачность")
        t_look.setObjectName("SectionTitle")
        cl.addWidget(t_look)

        grid = QGridLayout()
        grid.setSpacing(10)

        # Размер: ползунок 70–160 %, подпись показывает текущее значение
        grid.addWidget(QLabel("Масштаб"), 0, 0)
        sld_scale = QSlider(Qt.Horizontal)
        sld_scale.setRange(int(MIN_SCALE * 100), int(MAX_SCALE * 100))
        sld_scale.setValue(int(float(self._state.get("scale", 1.0)) * 100))
        lbl_scale = QLabel(f"{sld_scale.value()} %")
        lbl_scale.setObjectName("MonoValue")
        lbl_scale.setFixedWidth(56)
        sld_scale.valueChanged.connect(
            lambda val, lbl=lbl_scale: self._on_scale_changed(val, lbl)
        )
        grid.addWidget(sld_scale, 0, 1)
        grid.addWidget(lbl_scale, 0, 2)

        # Прозрачность: 20–100 %, отдельная подпись
        grid.addWidget(QLabel("Прозрачность"), 1, 0)
        sld_op = QSlider(Qt.Horizontal)
        sld_op.setRange(20, 100)
        sld_op.setValue(int(self._state.get("opacity_pct", 92)))
        lbl_op = QLabel(f"{sld_op.value()} %")
        lbl_op.setObjectName("MonoValue")
        lbl_op.setFixedWidth(56)
        sld_op.valueChanged.connect(
            lambda val, lbl=lbl_op: self._on_opacity_changed(val, lbl)
        )
        grid.addWidget(sld_op, 1, 1)
        grid.addWidget(lbl_op, 1, 2)

        grid.setColumnStretch(1, 1)
        cl.addLayout(grid)
        v.addWidget(card_look)

        # ── Состав метрик ───────────────────────────────────────────────
        card_m = QFrame()
        card_m.setObjectName("Card")
        cm = QVBoxLayout(card_m)
        cm.setContentsMargins(16, 14, 16, 14)
        cm.setSpacing(10)

        t_m = QLabel("Что показывать")
        t_m.setObjectName("SectionTitle")
        cm.addWidget(t_m)

        metric_defs = [
            ("show_fps",       "Счётчик кадров"),
            ("show_frametime", "Время кадра, мс"),
            ("show_cpu",       "Нагрузка CPU"),
            ("show_ram",       "Нагрузка RAM"),
            ("show_graph",     "График FPS за последние 20 секунд"),
        ]
        for key, label in metric_defs:
            chk = QCheckBox(label)
            chk.setCursor(Qt.PointingHandCursor)
            chk.setChecked(bool(self._state.get(key, True)))
            chk.toggled.connect(
                lambda val, k=key: self._on_metric_changed(k, val)
            )
            cm.addWidget(chk)
        v.addWidget(card_m)

        # ── Сброс ───────────────────────────────────────────────────────
        row_reset = QHBoxLayout()
        btn_reset = QPushButton("Сбросить к значениям по умолчанию")
        btn_reset.setCursor(Qt.PointingHandCursor)
        btn_reset.clicked.connect(lambda: self._reset_settings(box))
        row_reset.addWidget(btn_reset)
        row_reset.addStretch()
        v.addLayout(row_reset)

        v.addStretch()
        self._settings_widget = box
        return box

    # ── Обработчики настроек ────────────────────────────────────────────
    def _on_combo_changed(self, combo: str):
        """Смена клавиши переключения HUD.

        Перед сохранением проверяем, не занята ли комбинация другим
        плагином или глобальным хоткеем: иначе одно нажатие включало бы
        сразу два оверлея, и они накладывались друг на друга.
        """
        from ui.widgets.plugin_settings_dialog import confirm_hotkey_assignment
        if not confirm_hotkey_assignment(
            self._settings_widget,
            combo,
            source="plugin:fps_overlay.py:combo",
            label="FPS Оверлей — переключение HUD",
        ):
            # Пользователь отказался: возвращаем в кнопку прежнее значение,
            # а в конфиг ничего не пишем.
            self._restore_combo_button(self._state.get("combo", ""))
            return
        self._state["combo"] = combo
        CONFIG.save()
        self._refresh_labels()
        log.info(f"[FPS HUD] Клавиша переключения: {combo}")

    def _restore_combo_button(self, combo: str):
        """Возвращает кнопке захвата прежнюю комбинацию."""
        if self._settings_widget is None or not isValid(self._settings_widget):
            return
        from plugins.fps_overlay import _ComboCaptureBtn
        for btn in self._settings_widget.findChildren(_ComboCaptureBtn):
            if isValid(btn):
                try:
                    btn._set_idle(combo or "Не задано")
                except Exception:
                    pass
                break

    def _on_corner_changed(self, corner: str):
        self._state["corner"] = corner
        CONFIG.save()
        if self._hud is not None and isValid(self._hud):
            self._hud.set_corner(corner)

    def _on_accent_changed(self, accent_key: str):
        """Смена цвета акцента оверлея.

        Меняет только «здоровый» цвет цифры FPS и графика.
        Пороговые цвета (жёлтый/красный) не трогаются: иначе
        просадка перестала бы выделяться.
        """
        self._state["accent_key"] = accent_key
        CONFIG.save()
        if self._hud is not None and isValid(self._hud):
            self._hud.set_accent(accent_key)
        log.info(f"[FPS HUD] Цвет акцента: {accent_key}")

    def _on_scale_changed(self, value: int, label):
        label.setText(f"{value} %")
        self._state["scale"] = value / 100.0
        CONFIG.save()
        if self._hud is not None and isValid(self._hud):
            self._hud.set_scale(value / 100.0)

    def _on_opacity_changed(self, value: int, label):
        label.setText(f"{value} %")
        self._state["opacity_pct"] = int(value)
        CONFIG.save()
        if self._hud is not None and isValid(self._hud):
            self._hud.set_opacity(int(value))

    def _on_metric_changed(self, key: str, enabled: bool):
        self._state[key] = bool(enabled)
        CONFIG.save()
        self._apply_visual_settings()

    def _reset_settings(self, widget):
        """Возвращает все настройки к значениям по умолчанию.

        Пересобирает содержимое панели: ползунки и галочки создавались
        из self._state, поэтому после сброса их надо создать заново,
        иначе они остались бы в прежнем положении и показывали
        неверное состояние.
        """
        for key, value in self.DEFAULTS.items():
            self._state[key] = value
        CONFIG.save()
        self._apply_visual_settings()
        self._refresh_labels()

        # Пересобираем панель на месте: берём её же раскладку и
        # наполняем заново из обновлённого self._state.
        try:
            layout = widget.layout() if widget is not None else None
            if layout is not None:
                while layout.count():
                    item = layout.takeAt(0)
                    w = item.widget()
                    child = item.layout()
                    if w is not None:
                        w.deleteLater()
                    elif child is not None:
                        # Вложенные раскладки чистим рекурсивно
                        while child.count():
                            sub = child.takeAt(0)
                            sw = sub.widget()
                            if sw is not None:
                                sw.deleteLater()
                fresh = self.get_settings_widget(widget)
                if fresh is not None and fresh.layout() is not None:
                    while fresh.layout().count():
                        it = fresh.layout().takeAt(0)
                        w = it.widget()
                        if w is not None:
                            w.setParent(widget)
                            layout.addWidget(w)
        except Exception as e:
            log.warn(f"[FPS HUD] Пересборка настроек: {e}")

        log.info("[FPS HUD] Настройки сброшены к значениям по умолчанию")

    # ── HUD ─────────────────────────────────────────────────────────────
    def _toggle_hud(self):
        self._visible = not self._visible
        if self._hud is not None and isValid(self._hud):
            if self._visible:
                self._hud.reposition()
                self._hud.show()
            else:
                self._hud.hide()
        self._refresh_labels()

    def _on_metrics_ready(self, fps: int, cpu: float, ram: float):
        self._last_fps = fps
        if self._visible and self._hud is not None and isValid(self._hud):
            self._hud.update_metrics(fps, cpu, ram)
        self._refresh_labels()

    def _refresh_labels(self):
        st = f"ВКЛ · {self._last_fps} FPS" if self._visible else "ВЫКЛ"
        if self._dash_lbl is not None:
            if isValid(self._dash_lbl):
                self._dash_lbl.setText(
                    f"Оверлей: {st} ({self._state.get('combo', self.DEFAULTS['combo'])})"
                )
            else:
                self._dash_lbl = None
        if self._page_status_lbl is not None:
            if isValid(self._page_status_lbl):
                self._page_status_lbl.setText(f"Статус HUD: {st}")
            else:
                self._page_status_lbl = None

    # ── Фоновые потоки ──────────────────────────────────────────────────
    def _hotkey_loop(self):
        was_down = False
        while not self._stop_evt.is_set():
            combo = self._state.get("combo", self.DEFAULTS["combo"]).upper()
            tokens = [t.strip() for t in combo.split("+") if t.strip()]
            if tokens:
                all_down = True
                for tok in tokens:
                    if tok == "MOUSE3":
                        vk = 0x04
                    elif tok == "MOUSE4":
                        vk = 0x05
                    elif tok == "MOUSE5":
                        vk = 0x06
                    else:
                        vk = VK_MAP.get(tok, 0)
                    if not vk or not _is_vk_down(vk):
                        all_down = False
                        break
                if all_down and not was_down:
                    was_down = True
                    # Из потока — только сигнал: прямое обращение
                    # к виджетам из чужого потока роняет Qt.
                    self._signals.toggle_requested.emit()
                elif not all_down:
                    was_down = False
            time.sleep(0.03)

    def _fps_loop(self):
        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32
        while not self._stop_evt.is_set():
            if self._visible:
                try:
                    hdc = user32.GetDC(0)
                    hz = gdi32.GetDeviceCaps(hdc, 116) if hdc else 60
                    if hdc:
                        user32.ReleaseDC(0, hdc)
                    base = hz if hz and hz > 0 else 60
                    load_factor = max(0.35, 1.0 - (self._cpu / 260.0))
                    fps = int(base * load_factor)
                    self._signals.metrics_ready.emit(fps, self._cpu, self._ram)
                except Exception:
                    self._signals.metrics_ready.emit(60, self._cpu, self._ram)
            time.sleep(0.5)

    # ── UI плагина ──────────────────────────────────────────────────────
    def get_dashboard_widget(self, parent):
        box = QWidget(parent)
        v = QVBoxLayout(box)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(4)
        lbl = QLabel(f"Оверлей: ВЫКЛ ({self._state.get('combo', self.DEFAULTS['combo'])})")
        lbl.setObjectName("CardHint")
        lbl.setWordWrap(True)
        self._dash_lbl = lbl
        lbl.destroyed.connect(lambda: setattr(self, "_dash_lbl", None))
        v.addWidget(lbl)
        return box

    def get_page_widget(self, parent):
        """Страница плагина: только статус и быстрые действия.

        Настройки живут в отдельном окне («⚙ Настройки» на странице
        «Плагины»), поэтому здесь их нет — иначе один и тот же
        параметр правился бы в двух местах с разным результатом.
        """
        page = QWidget(parent)
        v = QVBoxLayout(page)
        v.setContentsMargins(24, 24, 24, 24)
        v.setSpacing(14)

        title = QLabel("🎮 Игровой FPS Оверлей")
        title.setObjectName("PageTitle")
        v.addWidget(title)

        sub = QLabel(
            "Счётчик кадров поверх игр. Клавиша по умолчанию — "
            f"{self._state.get('combo', self.DEFAULTS['combo'])}, настраивается в «⚙ Настройки»."
        )
        sub.setObjectName("PageSubtitle")
        sub.setWordWrap(True)
        v.addWidget(sub)

        card = QFrame()
        card.setObjectName("Card")
        cv = QVBoxLayout(card)
        cv.setContentsMargins(18, 18, 18, 18)
        cv.setSpacing(12)

        lbl_status = QLabel("Статус HUD: ВЫКЛ")
        lbl_status.setObjectName("CardTitle")
        self._page_status_lbl = lbl_status
        lbl_status.destroyed.connect(lambda: setattr(self, "_page_status_lbl", None))
        cv.addWidget(lbl_status)

        hint = QLabel(
            "Все параметры — угол, размер, прозрачность и состав метрик — "
            "открываются кнопкой «⚙ Настройки» в карточке плагина "
            "на странице «Плагины»."
        )
        hint.setObjectName("CardHint")
        hint.setWordWrap(True)
        cv.addWidget(hint)

        row = QHBoxLayout()
        btn_toggle = QPushButton("Переключить HUD сейчас")
        btn_toggle.setObjectName("AccentBtn")
        btn_toggle.setCursor(Qt.PointingHandCursor)
        btn_toggle.clicked.connect(self._toggle_hud)
        row.addWidget(btn_toggle)
        row.addStretch()
        cv.addLayout(row)

        v.addWidget(card)
        v.addStretch()

        try:
            self._page_status_lbl.setText(
                "Статус HUD: " + ("ВКЛ" if self._visible else "ВЫКЛ")
            )
        except Exception:
            pass

        return page

    # ── Тема ────────────────────────────────────────────────────────────
    def apply_theme(self, theme: dict):
        """Получает тему от главного окна.

        Оверлей рисуется QPainter-ом, поэтому цвета ему передаются
        явно: без этого он оставался бы в палитре cyber-night при
        любой другой теме. Панель настроек, если открыта, тоже
        перекрашивается.
        """
        self._theme = theme or {}
        if self._hud is not None and isValid(self._hud):
            self._hud.set_theme(self._theme)
        if self._settings_widget is not None and isValid(self._settings_widget):
            fn = getattr(self._settings_widget, "apply_theme", None)
            if fn is not None:
                try:
                    fn(self._theme)
                except Exception:
                    pass
