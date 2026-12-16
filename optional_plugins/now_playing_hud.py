"""
Плагин для Sentinel OS: Музыкальный HUD-оверлей.
По умолчанию отображается в чистом минималистичном виде без кнопок управления.
Все настройки мгновенно применяются и сохраняются в конфиг.
"""
import asyncio
import ctypes
import sys
import threading
import time

from PySide6.QtCore import Qt, Signal, QPoint, QObject
from PySide6.QtGui import (
    QColor, QFont, QPainter, QPainterPath, QPen, QPixmap, QImage,
    QKeyEvent, QMouseEvent, QFocusEvent,
)
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QComboBox, QFrame, QCheckBox, QSlider, QGridLayout, QScrollArea,
)
from shiboken6 import isValid

from core.config import CONFIG
from core.hotkey_conflicts import PLUGIN_BIND_KEYS
from core.hotkeys import VK_MAP, _is_vk_down
from core.logger import log
from core.monitors import get_all_monitors
from plugins.base import SentinelPlugin


# Русские названия биндов — для сообщения о конфликте клавиш,
# чтобы пользователь видел действие, а не имя поля конфига.
BIND_LABEL_RU = {
    "bind_toggle_hud": "показать/скрыть HUD",
    "bind_play_pause": "пауза/продолжить",
    "bind_next_track": "следующий трек",
    "bind_prev_track": "предыдущий трек",
}

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020


class _MusicSignals(QObject):
    track_updated = Signal(str, str, str, bool, bytes, float, float)
    hotkey_action = Signal(str)


class _ComboCaptureBtn(QPushButton):
    combo_changed = Signal(str)

    MOUSE_MAP = {
        Qt.MiddleButton: "MOUSE3",
        Qt.XButton1:     "MOUSE4",
        Qt.XButton2:     "MOUSE5",
    }

    # Стрелки и пробел.
    #
    # Дефолтные бинды плеера построены на стрелках: на ноутбуках они
    # совмещены с F-рядом и нажимаются через Fn, но в скан-коде Windows
    # это обычные стрелки — отдельной «Fn» не существует. Пишем именно
    # стрелку, в VK_MAP есть имена LEFT/RIGHT/UP/DOWN/SPACE.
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
        self._combo = current_combo or "Не задано"
        # Тема приходит снаружи через apply_theme: без неё кнопка
        # рисовала тёмный фон из хардкода и выпадала из светлой темы.
        self._theme = {}
        self._set_idle(self._combo)
        self.clicked.connect(self._start)

    def apply_theme(self, theme: dict):
        self._theme = theme or {}
        self._restyle()

    def _restyle(self):
        """Перекрашивает кнопку под текущую тему."""
        t = self._theme or {}
        acc = t.get("accent_primary", "#00f0ff")
        on_acc = t.get("text_on_accent", "#04070f")
        warn = t.get("accent_warn", "#f59e0b")

        if self._listening:
            self.setStyleSheet(
                f"background: {warn}; color: {on_acc}; "
                "border-radius: 6px; padding: 5px 12px; font-weight: 700;"
            )
        else:
            self.setStyleSheet(
                f"background: {t.get('bg_card', '#111a2e')}; "
                f"color: {acc}; "
                f"border: 1px solid {t.get('border', 'rgba(0,240,255,0.35)')}; "
                "border-radius: 6px; padding: 5px 12px; font-weight: 700;"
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
        self.setText("Нажмите клавишу / кнопку мыши (Backspace — очистить)...")
        self._restyle()
        self.setFocus()
        self.grabMouse()

    def _finish(self, combo: str = None):
        if not self._listening:
            return
        self._listening = False
        try:
            self.releaseMouse()
        except Exception:
            pass
        if combo is not None:
            self._combo = combo if combo else "Не задано"
            self._set_idle(self._combo)
            self.combo_changed.emit(combo)
        else:
            self._set_idle(self._combo)

    def focusOutEvent(self, event: QFocusEvent):
        if self._listening:
            self._finish()
        super().focusOutEvent(event)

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
            return

        if key in (Qt.Key_Backspace, Qt.Key_Delete):
            self._finish("")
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
            # Стрелки и пробел: без них дефолтные бинды плеера
            # записались в конфиг, но никогда не срабатывали бы.
            key_str = self.NAV_KEYS.get(key, "")

        if key_str:
            for t in self._tokens:
                if t not in parts:
                    parts.append(t)
            parts.append(key_str)
            self._finish("+".join(parts))
        else:
            self._finish()


class _MusicHudWindow(QWidget):
    def __init__(self, on_action):
        super().__init__(None)
        self._on_action = on_action
        self._click_through = False
        self._show_buttons = False

        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
            | Qt.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)

        self.setFixedSize(330, 74)
        self._title = "Ничего не играет"
        self._artist = "Ожидание аудиопотока..."
        self._source = ""
        self._playing = False
        self._cover = QPixmap()
        self._cover_raw = b""
        self._pos_sec = 0.0
        self._dur_sec = 0.0

        self._monitor_idx = 0
        self._corner = "bottom-right"
        self._opacity = 225
        # Тема приходит снаружи через apply_theme: оверлей рисуется
        # QPainter-ом, и без неё оставался бы в палитре запуска.
        self._theme = {}

        self._btn_row = QWidget(self)
        self._btn_row.setGeometry(88, 56, 260, 30)
        lay = QHBoxLayout(self._btn_row)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        self.btn_prev = QPushButton("⏮")
        self.btn_play = QPushButton("▶")
        self.btn_next = QPushButton("⏭")

        for b in (self.btn_prev, self.btn_play, self.btn_next):
            b.setFixedSize(30, 24)
            b.setCursor(Qt.PointingHandCursor)
            lay.addWidget(b)

        self._lbl_time = QLabel("")
        self._lbl_time.setStyleSheet("color: #94a3b8; font-family: Consolas; font-size: 8pt;")
        lay.addStretch()
        lay.addWidget(self._lbl_time)

        self.btn_prev.clicked.connect(lambda: self._on_action("prev"))
        self.btn_play.clicked.connect(lambda: self._on_action("toggle"))
        self.btn_next.clicked.connect(lambda: self._on_action("next"))

        self._btn_row.hide()
        self._apply_btn_style()

    def _set_win32_click_through(self, enable: bool):
        if sys.platform != "win32":
            return
        try:
            hwnd = int(self.winId())
            user32 = ctypes.windll.user32
            style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            if enable:
                style |= WS_EX_LAYERED | WS_EX_TRANSPARENT
            else:
                style &= ~WS_EX_TRANSPARENT
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)
        except Exception:
            pass

    def apply_theme(self, theme: dict):
        """Тема для нейтральных цветов оверлея.

        Выбора «цвета подсветки» больше нет, но текст, рамка и фон
        должны следовать теме: на светлой теме тёмная карточка
        и белый заголовок не читались бы.
        """
        self._theme = theme or {}
        self.update()

    def _apply_btn_style(self):
        style = (
            "QPushButton {"
            "  background: rgba(255, 255, 255, 0.07);"
            "  color: #f1f5f9;"
            "  border: 1px solid rgba(148, 163, 184, 0.35);"
            "  border-radius: 6px;"
            "  font-size: 9pt;"
            "}"
            "QPushButton:hover {"
            "  background: rgba(255, 255, 255, 0.14);"
            "  border-color: rgba(148, 163, 184, 0.7);"
            "}"
        )
        for b in (self.btn_prev, self.btn_play, self.btn_next):
            if isValid(b):
                b.setStyleSheet(style)

    def _rebuild_cover(self):
        if not self._cover_raw:
            self._cover = QPixmap()
            return
        img = QImage.fromData(self._cover_raw)
        if not img.isNull():
            sz = 72 if self._show_buttons else 54
            self._cover = QPixmap.fromImage(img).scaled(
                sz, sz, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation
            )
        else:
            self._cover = QPixmap()

    def apply_visuals(
        self,
        monitor_idx: int,
        corner: str,
        opacity_pct: int,
        show_buttons: bool,
        click_through: bool,
    ):
        self._monitor_idx = monitor_idx
        self._corner = corner
        self._opacity = max(60, min(255, int(opacity_pct * 2.55)))
        prev_buttons = self._show_buttons
        self._show_buttons = show_buttons and not click_through

        if self._show_buttons:
            self.setFixedSize(360, 96)
            self._btn_row.show()
        else:
            self.setFixedSize(330, 74)
            self._btn_row.hide()

        if prev_buttons != self._show_buttons and self._cover_raw:
            self._rebuild_cover()

        if click_through != self._click_through:
            self._click_through = click_through
            self.setAttribute(Qt.WA_TransparentForMouseEvents, click_through)
            self._set_win32_click_through(click_through)

        self._apply_btn_style()
        self.reposition()
        self.update()

    def showEvent(self, event):
        super().showEvent(event)
        self._set_win32_click_through(self._click_through)

    @staticmethod
    def _fmt_time(sec: float) -> str:
        if sec <= 0:
            return ""
        s = int(sec)
        return f"{s // 60}:{s % 60:02d}"

    def set_track(
        self,
        title: str,
        artist: str,
        source: str,
        playing: bool,
        img_bytes: bytes,
        pos_sec: float,
        dur_sec: float,
    ):
        self._title = title or "Ничего не играет"
        self._artist = artist or "Ожидание аудиопотока..."
        self._source = source
        self._playing = playing
        self._pos_sec = pos_sec
        self._dur_sec = dur_sec

        if isValid(self.btn_play):
            self.btn_play.setText("⏸" if playing else "▶")

        if isValid(self._lbl_time):
            if dur_sec > 0:
                self._lbl_time.setText(f"{self._fmt_time(pos_sec)} / {self._fmt_time(dur_sec)}")
            else:
                self._lbl_time.setText(source)

        if img_bytes != self._cover_raw:
            self._cover_raw = img_bytes
            self._rebuild_cover()

        self.reposition()
        self.update()

    def reposition(self):
        monitors = get_all_monitors()
        if not monitors:
            return
        idx = self._monitor_idx if 0 <= self._monitor_idx < len(monitors) else 0
        m = monitors[idx]
        margin = 18
        w, h = self.width(), self.height()

        if self._corner == "top-left":
            x, y = m["x"] + margin, m["y"] + margin
        elif self._corner == "top-right":
            x, y = m["x"] + m["w"] - w - margin, m["y"] + margin
        elif self._corner == "bottom-left":
            x, y = m["x"] + margin, m["y"] + m["h"] - h - margin
        else:
            x, y = m["x"] + m["w"] - w - margin, m["y"] + m["h"] - h - margin

        if self.pos() != QPoint(x, y):
            self.move(x, y)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)

        # Цвета берём из темы и только нейтральные: выбора «цвета подсветки»
        # больше нет, а хардкод-циан выпадал из светлой темы. Играющий трек
        # отличается от паузы светлым заголовком, а не цветной рамкой:
        # рамка служит границей карточки, а не индикатором.
        t = self._theme or {}
        text_main  = QColor(t.get("text_main", "#f8fafc"))
        text_muted = QColor(t.get("text_muted", "#94a3b8"))

        # Рамка и дорожка прогресса — один и тот же нейтральный тон,
        # но разной плотности. Строку rgba() из темы брать нельзя:
        # Qt не разбирает альфу в такой записи и цвет выходит непрозрачным
        # (на светлой теме дорожка становилась чёрной). Поэтому берём
        # базовый цвет темы и задаём альфу сами.
        border_col = QColor(text_muted)
        border_col.setAlpha(200)
        track_base = QColor(text_muted)

        rect = self.rect().adjusted(1, 1, -1, -1)
        path = QPainterPath()
        path.addRoundedRect(rect, 12, 12)

        # Фон карточки — из темы, а не жёсткие (6, 10, 20):
        # на светлой теме тёмный прямоугольник смотрелся чужеродно.
        bg = QColor(t.get("bg_card", "#060a14"))
        bg.setAlpha(self._opacity)
        p.fillPath(path, bg)

        border_col.setAlpha(70)
        p.setPen(QPen(border_col, 1.5))
        p.drawPath(path)

        # В паузе содержимое приглушается, чтобы состояние читалось
        # без цветового кодирования.
        alpha = 255 if self._playing else 150
        text_main.setAlpha(alpha)
        text_muted.setAlpha(alpha)

        sz = 72 if self._show_buttons else 54
        top_y = 12 if self._show_buttons else 10
        cpath = QPainterPath()
        cpath.addRoundedRect(10, top_y, sz, sz, 8, 8)
        p.save()
        p.setClipPath(cpath)
        if not self._cover.isNull():
            p.drawPixmap(10, top_y, self._cover)
        else:
            ph = QColor(t.get("bg_panel", "#111a2e"))
            ph.setAlpha(self._opacity)
            p.fillRect(10, top_y, sz, sz, ph)
            p.setPen(text_muted)
            p.setFont(QFont("Segoe UI Emoji", 18))
            p.drawText(10, top_y, sz, sz, Qt.AlignCenter, "🎵")
        p.restore()

        tx = 10 + sz + 12
        max_w = self.width() - tx - 12

        p.setFont(QFont("Segoe UI", 9, QFont.Bold))
        p.setPen(text_main)
        p.drawText(tx, top_y + 15, p.fontMetrics().elidedText(self._title, Qt.ElideRight, max_w))

        p.setFont(QFont("Segoe UI", 8))
        p.setPen(text_muted)
        p.drawText(tx, top_y + 32, p.fontMetrics().elidedText(self._artist, Qt.ElideRight, max_w))

        # ── Линия прогресса ─────────────────────────────────────────
        #
        # Толщина 5px и скруглённые торцы: раньше полоска 3px была
        # почти не видна поверх игры. Трек рисуется всегда, даже когда
        # плеер не отдаёт длительность: в этом случае показывается
        # пустая дорожка — видно, что оверлей жив, и она не «прыгает»
        # при каждом обновлении метаданных.
        bar_y = top_y + 42
        bar_h = 5
        p.setPen(Qt.NoPen)
        track = QColor(track_base)
        track.setAlpha(50 if self._playing else 35)
        p.setBrush(track)
        p.drawRoundedRect(tx, bar_y, max_w, bar_h, bar_h / 2, bar_h / 2)

        if self._dur_sec > 0:
            ratio = max(0.0, min(1.0, self._pos_sec / self._dur_sec))
            fill_w = int(max_w * ratio)
            if fill_w > 0:
                # Заполненная часть — светлая из темы. Полоска уже самой
                # дорожки, поэтому при малом прогрессе скругление не
                # превращало бы её в точку.
                fg = QColor(text_main)
                fg.setAlpha(230 if self._playing else 140)
                p.setBrush(fg)
                p.drawRoundedRect(tx, bar_y, fill_w, bar_h, bar_h / 2, bar_h / 2)

        p.end()


class NowPlayingHudPlugin(SentinelPlugin):
    NAME        = "Музыка HUD"
    VERSION     = "2.4"
    AUTHOR      = "Sentinel OS"
    DESCRIPTION = "Оверлей текущего трека с обложкой и биндами клавиш"
    ICON        = "🎵"

    HAS_PAGE      = True
    # Может выводить карточку на «Обзор» — включается галочкой
    # на странице «Плагины». По умолчанию выключено.
    HAS_DASHBOARD = True
    HAS_SETTINGS  = True
    HOT_RELOAD    = True

    def __init__(self):
        self._cfg().setdefault("hud_enabled", True)
        self._cfg().setdefault("source_filter", "auto")
        self._cfg().setdefault("monitor_idx", 0)
        self._cfg().setdefault("corner", "bottom-right")
        self._cfg().setdefault("opacity_pct", 88)
        self._cfg().setdefault("show_buttons", False)
        self._cfg().setdefault("click_through", False)
        self._cfg().setdefault("auto_hide_paused", False)

        # Дефолтные бинды.
        #
        # Раньше все, кроме F10, были пустыми: управление плеером
        # из оверлея не работало до ручной настройки.
        #
        # Заняты: F8 — затемнение, F9 — FPS, F10 — этот HUD.
        # Поэтому медиадействия — на CTRL+ALT+стрелки/пробел:
        # стрелки без модификаторов перехватывались бы при наборе
        # текста в любом окне, а CTRL+ALT заняты редко.
        # На ноутбуках стрелки совмещены с F-рядом и нажимаются
        # через Fn — в скан-коде Windows это обычные стрелки.
        self._cfg().setdefault("bind_toggle_hud", "F10")
        self._cfg().setdefault("bind_play_pause", "CTRL+ALT+SPACE")
        self._cfg().setdefault("bind_next_track", "CTRL+ALT+RIGHT")
        self._cfg().setdefault("bind_prev_track", "CTRL+ALT+LEFT")
        self._fill_empty_binds()

        self._signals = _MusicSignals()
        self._hud = None
        self._dash_lbl = None
        self._page_lbl = None
        self._src_lbl = None
        self._chk_on = None
        # Ссылка на панель настроек из окна «⚙ Настройки»:
        # панель пересоздаётся при каждом открытии окна, и без неё
        # apply_theme не находит текущий экземпляр для перекраски.
        self._settings_widget = None
        # Кнопки захвата комбинаций внутри панели настроек:
        # их надо перекрашивать отдельно, одним apply_theme у панели.
        self._settings_bind_btns = []
        self._theme = {}

        self._stop_evt = threading.Event()
        self._pending_cmd = None
        self._force_refresh = False
        self._worker_thread = None
        self._hk_thread = None

    @staticmethod
    def _cfg() -> dict:
        """Всегда возвращает актуальный словарь настроек из CONFIG."""
        return CONFIG.plugin_state("now_playing_hud.py")

    # Дефолты биндов вынесены отдельно: их читает и миграция ниже,
    # и нельзя допустить расхождения между этими двумя местами.
    BIND_DEFAULTS = {
        "bind_toggle_hud": "F10",
        "bind_play_pause": "CTRL+ALT+SPACE",
        "bind_next_track": "CTRL+ALT+RIGHT",
        "bind_prev_track": "CTRL+ALT+LEFT",
    }

    def _fill_empty_binds(self):
        """Доназначает бинды, которые оказались пустыми.

        setdefault выше не помогает, если ключ в конфиге УЖЕ есть,
        а значение пустое: так выглядит конфиг, созданный версией
        2.3, где три бинда из четырёх были пустыми. Без этой миграции
        пользователь со старым конфигом так и не получил бы
        работающее управление.

        Непустые значения НЕ перезатираются: у пользователя может быть
        своя комбинация, и молча её менять нельзя.
        """
        st = self._cfg()
        filled = []
        for key, default in self.BIND_DEFAULTS.items():
            if not str(st.get(key, "") or "").strip():
                st[key] = default
                filled.append(key)
        if filled:
            CONFIG.save()
            log.info(
                "[МУЗЫКА HUD] Назначены пустые бинды: "
                + ", ".join(f"{k}={self.BIND_DEFAULTS[k]}" for k in filled)
            )

    def on_load(self, app):
        self._hud = _MusicHudWindow(self._queue_cmd)
        # Тема передаётся сразу: get_dashboard_widget/get_page_widget
        # вызываются позже, а до этого оверлей рисовался бы
        # дефолтными цветами.
        self._hud.apply_theme(self._theme)
        self._sync_hud_visuals()
        self._signals.track_updated.connect(self._on_track_updated)
        self._signals.hotkey_action.connect(self._on_hotkey_action)

        if self._cfg().get("hud_enabled", True):
            self._hud.reposition()
            self._hud.show()

        self._stop_evt.clear()
        self._worker_thread = threading.Thread(target=self._media_loop, daemon=True)
        self._worker_thread.start()

        self._hk_thread = threading.Thread(target=self._hotkey_loop, daemon=True)
        self._hk_thread.start()
        log.ok("[МУЗЫКА HUD] Загружен.")

    def on_unload(self):
        self._stop_evt.set()
        try:
            self._signals.track_updated.disconnect()
            self._signals.hotkey_action.disconnect()
        except Exception:
            pass
        if self._hud is not None:
            try:
                if isValid(self._hud):
                    self._hud.hide()
                    self._hud.close()
                    self._hud.deleteLater()
            except Exception:
                pass
            self._hud = None
        self._dash_lbl = None
        self._page_lbl = None
        self._src_lbl = None
        self._chk_on = None
        self._settings_widget = None
        self._settings_bind_btns = []

    def _sync_hud_visuals(self):
        st = self._cfg()
        if self._hud is not None and isValid(self._hud):
            self._hud.apply_visuals(
                int(st.get("monitor_idx", 0)),
                st.get("corner", "bottom-right"),
                int(st.get("opacity_pct", 88)),
                bool(st.get("show_buttons", False)),
                bool(st.get("click_through", False)),
            )

    def _queue_cmd(self, cmd: str):
        self._pending_cmd = cmd

    def _on_hotkey_action(self, action: str):
        if action == "toggle_hud":
            new_state = not bool(self._cfg().get("hud_enabled", True))
            self._on_hud_toggled(new_state)
            if self._chk_on is not None and isValid(self._chk_on):
                self._chk_on.blockSignals(True)
                self._chk_on.setChecked(new_state)
                self._chk_on.blockSignals(False)
        elif action in ("toggle", "next", "prev"):
            self._queue_cmd(action)

    @staticmethod
    def _is_combo_pressed(combo: str) -> bool:
        if not combo or combo == "Не задано":
            return False
        tokens = [t.strip().upper() for t in combo.split("+") if t.strip()]
        if not tokens:
            return False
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
                return False
        return True

    def _hotkey_loop(self):
        bind_keys = (
            ("bind_toggle_hud", "toggle_hud"),
            ("bind_play_pause", "toggle"),
            ("bind_next_track", "next"),
            ("bind_prev_track", "prev"),
        )
        pressed_state = {k: False for k, _ in bind_keys}

        while not self._stop_evt.is_set():
            st = self._cfg()
            for cfg_key, action in bind_keys:
                combo = st.get(cfg_key, "")
                down = self._is_combo_pressed(combo)
                if down and not pressed_state[cfg_key]:
                    pressed_state[cfg_key] = True
                    self._signals.hotkey_action.emit(action)
                elif not down:
                    pressed_state[cfg_key] = False
            time.sleep(0.03)

    def _on_track_updated(
        self,
        title: str,
        artist: str,
        source: str,
        playing: bool,
        img_bytes: bytes,
        pos_sec: float,
        dur_sec: float,
    ):
        st = self._cfg()
        if self._hud is not None and isValid(self._hud):
            self._hud.set_track(title, artist, source, playing, img_bytes, pos_sec, dur_sec)
            should_show = bool(st.get("hud_enabled", True))
            if should_show and st.get("auto_hide_paused", False) and not playing:
                should_show = False
            if should_show and not self._hud.isVisible():
                self._hud.show()
            elif not should_show and self._hud.isVisible():
                self._hud.hide()

        summary = f"{'▶' if playing else '⏸'} {artist} — {title}" if title else "Ничего не играет"
        if self._dash_lbl is not None:
            if isValid(self._dash_lbl):
                self._dash_lbl.setText(summary)
            else:
                self._dash_lbl = None
        if self._page_lbl is not None:
            if isValid(self._page_lbl):
                self._page_lbl.setText(f"Сейчас: {summary}")
            else:
                self._page_lbl = None
        if self._src_lbl is not None:
            if isValid(self._src_lbl):
                self._src_lbl.setText(f"Источник потока: {source or 'не обнаружен'}")
            else:
                self._src_lbl = None

    @staticmethod
    def _pretty_source(raw_id: str) -> str:
        low = (raw_id or "").lower()
        if any(k in low for k in ("wsa", "android", "lane", "subsystem", "microsoft.zunemusic")):
            return "Встроенный / системный плеер"
        if "chrome" in low:
            return "Google Chrome"
        if "opera" in low:
            return "Opera GX"
        if "spotify" in low:
            return "Spotify"
        if "yandex" in low:
            return "Яндекс Музыка"
        return raw_id.split("!")[0] if raw_id else ""

    def _pick_session(self, sessions, current, PlaybackStatus):
        filt = self._cfg().get("source_filter", "auto")
        all_list = list(sessions) if sessions else []
        if not all_list and current is not None:
            all_list = [current]

        def matches(s) -> bool:
            sid = (s.source_app_user_model_id or "").lower()
            is_builtin = any(k in sid for k in ("wsa", "android", "lane", "subsystem", "microsoft.zunemusic"))
            if filt == "builtin":
                return is_builtin
            if filt == "external":
                return not is_builtin
            return True

        filtered = [s for s in all_list if matches(s)]
        if not filtered:
            return None

        for s in filtered:
            try:
                info = s.get_playback_info()
                if info and info.playback_status == PlaybackStatus.PLAYING:
                    return s
            except Exception:
                pass

        if current in filtered:
            return current
        return filtered[0]

    def _media_loop(self):
        try:
            from winrt.windows.media.control import (
                GlobalSystemMediaTransportControlsSessionManager as MediaManager,
                GlobalSystemMediaTransportControlsSessionPlaybackStatus as PlaybackStatus,
            )
            from winrt.windows.storage.streams import DataReader
        except Exception as e:
            log.warn(f"[МУЗЫКА HUD] Не найден winrt ({e}). Запусти tools\\install_dependencies.bat")
            return

        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

        async def poll():
            last_meta_sig = None
            cached_img = b""
            mgr = None

            while not self._stop_evt.is_set():
                try:
                    if mgr is None or self._force_refresh:
                        mgr = await asyncio.wait_for(MediaManager.request_async(), timeout=2.0)

                    chosen = self._pick_session(
                        mgr.get_sessions(), mgr.get_current_session(), PlaybackStatus
                    )

                    if chosen is not None:
                        if self._pending_cmd:
                            cmd = self._pending_cmd
                            self._pending_cmd = None
                            if cmd == "toggle":
                                await asyncio.wait_for(chosen.try_toggle_play_pause_async(), timeout=1.5)
                            elif cmd == "next":
                                await asyncio.wait_for(chosen.try_skip_next_async(), timeout=1.5)
                            elif cmd == "prev":
                                await asyncio.wait_for(chosen.try_skip_previous_async(), timeout=1.5)

                        props = await asyncio.wait_for(chosen.try_get_media_properties_async(), timeout=1.5)
                        pinfo = chosen.get_playback_info()
                        tl = chosen.get_timeline_properties()

                        playing = bool(pinfo and pinfo.playback_status == PlaybackStatus.PLAYING)
                        title = (props.title if props else "") or ""
                        artist = (props.artist if props else "") or ""
                        src_pretty = self._pretty_source(chosen.source_app_user_model_id or "")

                        pos_sec = tl.position.total_seconds() if tl and tl.position else 0.0
                        dur_sec = tl.end_time.total_seconds() if tl and tl.end_time else 0.0

                        meta_sig = (title, artist, src_pretty)
                        if meta_sig != last_meta_sig or self._force_refresh:
                            last_meta_sig = meta_sig
                            self._force_refresh = False
                            cached_img = b""
                            if props and props.thumbnail is not None:
                                stream = None
                                reader = None
                                try:
                                    stream = await asyncio.wait_for(
                                        props.thumbnail.open_read_async(), timeout=1.5
                                    )
                                    size = int(stream.size)
                                    if 0 < size <= 8 * 1024 * 1024:
                                        reader = DataReader(stream.get_input_stream_at(0))
                                        await asyncio.wait_for(reader.load_async(size), timeout=1.5)
                                        buf = bytearray(size)
                                        reader.read_bytes(buf)
                                        cached_img = bytes(buf)
                                except Exception:
                                    cached_img = b""
                                finally:
                                    for res in (reader, stream):
                                        if res is not None and hasattr(res, "close"):
                                            try:
                                                res.close()
                                            except Exception:
                                                pass

                        if not self._stop_evt.is_set():
                            self._signals.track_updated.emit(
                                title, artist, src_pretty, playing, cached_img, pos_sec, dur_sec
                            )
                    else:
                        if last_meta_sig is not None or self._force_refresh:
                            last_meta_sig = None
                            self._force_refresh = False
                            cached_img = b""
                            if not self._stop_evt.is_set():
                                self._signals.track_updated.emit("", "", "", False, b"", 0.0, 0.0)
                except Exception:
                    mgr = None
                await asyncio.sleep(0.5)

        try:
            loop.run_until_complete(poll())
        finally:
            try:
                loop.close()
            except Exception:
                pass

    def get_settings_widget(self, parent):
        """Панель настроек для окна «⚙ Настройки».

        Показывает только параметры трека и оверлея. Статус и кнопки
        управления плеером остались на странице плагина: в модальном
        окне настройки должны быть настройками, а не пультом.
        """
        st = self._cfg()

        box = QWidget(parent)
        v = QVBoxLayout(box)
        v.setContentsMargins(20, 18, 20, 18)
        v.setSpacing(14)

        # ── Поведение оверлея ───────────────────────────────────────────
        card_beh = QFrame()
        card_beh.setObjectName("Card")
        bv = QVBoxLayout(card_beh)
        bv.setContentsMargins(16, 14, 16, 14)
        bv.setSpacing(10)

        t_beh = QLabel("Поведение оверлея")
        t_beh.setObjectName("SectionTitle")
        bv.addWidget(t_beh)

        opt_defs = [
            ("hud_enabled",     "Показывать музыкальный HUD на экране",
             self._on_hud_toggled),
            ("auto_hide_paused", "Скрывать HUD, когда музыка на паузе", None),
            ("show_buttons",     "Показывать кнопки управления в оверлее", None),
            ("click_through",    "Режим призрака — клики проходят сквозь HUD", None),
        ]
        for key, label, handler in opt_defs:
            chk = QCheckBox(label)
            chk.setCursor(Qt.PointingHandCursor)
            chk.setChecked(bool(st.get(key, False)))
            if handler is not None:
                chk.toggled.connect(handler)
            else:
                # show_buttons и click_through влияют на вид оверлея,
                # auto_hide_paused — на поток треков: visual/refresh
                # задают, что пересобрать сразу после щелчка.
                visual = key in ("show_buttons", "click_through")
                refresh = key == "auto_hide_paused"
                chk.toggled.connect(
                    lambda c, k=key, vv=visual, rr=refresh:
                    self._save_opt(k, bool(c), visual=vv, refresh=rr)
                )
            bv.addWidget(chk)
        v.addWidget(card_beh)

        # ── Источник и размещение ─────────────────────────────────────
        card_src = QFrame()
        card_src.setObjectName("Card")
        sg = QGridLayout(card_src)
        sg.setContentsMargins(16, 14, 16, 14)
        sg.setHorizontalSpacing(14)
        sg.setVerticalSpacing(10)

        t_src = QLabel("Источник и размещение")
        t_src.setObjectName("SectionTitle")
        sg.addWidget(t_src, 0, 0, 1, 2)

        sg.addWidget(QLabel("Тип плеера:"), 1, 0)
        cmb_src = QComboBox()
        sources = [
            ("auto", "Авто (любой активный плеер)"),
            ("builtin", "Встроенный / системный плеер"),
            ("external", "Сторонний плеер (браузеры, десктоп)"),
        ]
        for k, lbl in sources:
            cmb_src.addItem(lbl, k)
        cmb_src.setCurrentIndex(
            next((i for i, (k, _) in enumerate(sources) if k == st.get("source_filter")), 0)
        )
        cmb_src.currentIndexChanged.connect(
            lambda idx: self._save_opt("source_filter", cmb_src.itemData(idx), refresh=True)
        )
        sg.addWidget(cmb_src, 1, 1)

        sg.addWidget(QLabel("Монитор для HUD:"), 2, 0)
        cmb_mon = QComboBox()
        monitors = get_all_monitors()
        if not monitors:
            cmb_mon.addItem("Мониторы не обнаружены", 0)
        for i, m in enumerate(monitors):
            cmb_mon.addItem(f"Монитор {i + 1} ({m['w']}×{m['h']})", i)
        cur_mon = int(st.get("monitor_idx", 0))
        if 0 <= cur_mon < cmb_mon.count():
            cmb_mon.setCurrentIndex(cur_mon)
        cmb_mon.currentIndexChanged.connect(
            lambda idx: self._save_opt("monitor_idx", cmb_mon.itemData(idx), visual=True)
        )
        sg.addWidget(cmb_mon, 2, 1)

        sg.addWidget(QLabel("Угол экрана:"), 3, 0)
        cmb_cor = QComboBox()
        corners = [
            ("top-left", "Верхний левый"),
            ("top-right", "Верхний правый"),
            ("bottom-left", "Нижний левый"),
            ("bottom-right", "Нижний правый"),
        ]
        for k, lbl in corners:
            cmb_cor.addItem(lbl, k)
        cmb_cor.setCurrentIndex(
            next((i for i, (k, _) in enumerate(corners) if k == st.get("corner")), 3)
        )
        cmb_cor.currentIndexChanged.connect(
            lambda idx: self._save_opt("corner", cmb_cor.itemData(idx), visual=True)
        )
        sg.addWidget(cmb_cor, 3, 1)

        sg.addWidget(QLabel("Непрозрачность фона:"), 4, 0)
        sld_op = QSlider(Qt.Horizontal)
        sld_op.setRange(30, 100)
        sld_op.setValue(int(st.get("opacity_pct", 88)))
        lbl_op = QLabel(f"{sld_op.value()} %")
        lbl_op.setObjectName("MonoValue")
        lbl_op.setFixedWidth(56)
        sld_op.valueChanged.connect(
            lambda val, lbl=lbl_op: (
                lbl.setText(f"{val} %"),
                self._save_opt("opacity_pct", int(val), visual=True),
            )
        )
        sg.addWidget(sld_op, 4, 1)
        sg.addWidget(lbl_op, 4, 2)
        sg.setColumnStretch(1, 1)
        v.addWidget(card_src)

        # ── Бинды ───────────────────────────────────────────────────────
        card_bind = QFrame()
        card_bind.setObjectName("Card")
        bg = QGridLayout(card_bind)
        bg.setContentsMargins(16, 14, 16, 14)
        bg.setHorizontalSpacing(14)
        bg.setVerticalSpacing(8)

        b_hdr = QLabel("⌨ Бинды клавиш и кнопок мыши")
        b_hdr.setObjectName("SectionTitle")
        bg.addWidget(b_hdr, 0, 0, 1, 2)

        b_hint = QLabel("Кликни по кнопке и нажми комбинацию. Backspace — сброс.")
        b_hint.setObjectName("CardHint")
        bg.addWidget(b_hint, 1, 0, 1, 2)

        bind_rows = [
            ("Показать / скрыть HUD:", "bind_toggle_hud"),
            ("Пауза / Продолжить:",    "bind_play_pause"),
            ("Следующий трек:",        "bind_next_track"),
            ("Предыдущий трек:",       "bind_prev_track"),
        ]
        for row_idx, (lbl_text, cfg_key) in enumerate(bind_rows, start=2):
            bg.addWidget(QLabel(lbl_text), row_idx, 0)
            btn = _ComboCaptureBtn(st.get(cfg_key, ""))
            # Кнопка помнит свой ключ: по нему _restore_bind_button
            # находит её, если пользователь отменил назначение
            # из-за конфликта с другим плагином.
            btn._cfg_key = cfg_key
            # Кнопка красится текущей темой: в светлой теме тёмный
            # фон из хардкода выпадал из общего вида панели.
            btn.apply_theme(self._theme)
            self._settings_bind_btns.append(btn)
            btn.combo_changed.connect(
                lambda c, k=cfg_key: self._save_opt(
                    k, c, bind_label=f"Музыка HUD — {BIND_LABEL_RU.get(k, k)}"
                )
            )
            bg.addWidget(btn, row_idx, 1)
        bg.setColumnStretch(1, 1)
        v.addWidget(card_bind)

        v.addStretch()
        # Сбрасываем список перед заполнением: панель пересоздаётся
        # при каждом открытии окна, и держать ссылки с прошлого раза нельзя.
        self._settings_widget = box
        return box

    def apply_theme(self, theme: dict):
        """Пробрасывает тему в оверлей и панель настроек.

        Оверлей рисуется QPainter-ом и берёт из темы нейтральные цвета
        (текст, рамка, фон) — выбора «цвета подсветки» больше нет.
        """
        self._theme = theme or {}
        if self._hud is not None and isValid(self._hud):
            fn = getattr(self._hud, "apply_theme", None)
            if fn is not None:
                try:
                    fn(self._theme)
                except Exception:
                    pass
        # Кнопки захвата комбинаций в открытой панели настроек
        for btn in list(self._settings_bind_btns):
            if isValid(btn):
                btn.apply_theme(self._theme)
            else:
                self._settings_bind_btns.remove(btn)

    def get_dashboard_widget(self, parent):
        box = QWidget(parent)
        v = QVBoxLayout(box)
        v.setContentsMargins(0, 0, 0, 0)
        self._dash_lbl = QLabel("Ожидание трека...")
        self._dash_lbl.setStyleSheet("color: #cbd5e1; font-size: 9pt;")
        self._dash_lbl.destroyed.connect(lambda: setattr(self, "_dash_lbl", None))
        v.addWidget(self._dash_lbl)
        return box

    def get_page_widget(self, parent):
        """Страница плагина: только статус и управление плеером.

        Настройки живут в окне «⚙ Настройки» на странице «Плагины»,
        и только там. Раньше они были в обоих местах: меняешь в окне —
        на странице осталось старое значение, и наоборот. Правило
        разведено так же, как у FPS-плагина: страница — для действий,
        окно — для параметров.
        """
        scroll = QScrollArea(parent)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)

        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(24, 20, 24, 20)
        v.setSpacing(12)

        title = QLabel("🎵 Музыкальный HUD")
        title.setObjectName("PageTitle")
        v.addWidget(title)

        sub = QLabel(
            "Оверлей текущего трека. Все параметры — источник, монитор, "
            "угол, цвет и бинды — открываются кнопкой «⚙ Настройки» "
            "в карточке плагина на странице «Плагины»."
        )
        sub.setObjectName("PageSubtitle")
        sub.setWordWrap(True)
        v.addWidget(sub)

        # ── Статус ───────────────────────────────────────────────────────
        status_card = QFrame()
        status_card.setObjectName("Card")
        sv = QVBoxLayout(status_card)
        sv.setContentsMargins(18, 14, 18, 14)
        sv.setSpacing(6)

        self._page_lbl = QLabel("Сейчас: Ничего не играет")
        self._page_lbl.setObjectName("CardTitle")
        self._page_lbl.destroyed.connect(lambda: setattr(self, "_page_lbl", None))
        sv.addWidget(self._page_lbl)

        self._src_lbl = QLabel("Источник потока: поиск активного плеера...")
        self._src_lbl.setObjectName("CardHint")
        self._src_lbl.destroyed.connect(lambda: setattr(self, "_src_lbl", None))
        sv.addWidget(self._src_lbl)

        ctrl_row = QHBoxLayout()
        for label, cmd in (("⏮ Назад", "prev"),
                           ("⏯ Пауза / Пуск", "toggle"),
                           ("⏭ Вперёд", "next")):
            b = QPushButton(label)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _c=False, c=cmd: self._queue_cmd(c))
            ctrl_row.addWidget(b)
        ctrl_row.addStretch()
        sv.addLayout(ctrl_row)
        v.addWidget(status_card)

        # ── Быстрые действия ─────────────────────────────────────────────
        act_card = QFrame()
        act_card.setObjectName("Card")
        av = QVBoxLayout(act_card)
        av.setContentsMargins(18, 14, 18, 14)
        av.setSpacing(10)

        t_act = QLabel("Быстрые действия")
        t_act.setObjectName("SectionTitle")
        av.addWidget(t_act)

        row_act = QHBoxLayout()
        btn_refresh = QPushButton("🔄 Обновить поток")
        btn_refresh.setCursor(Qt.PointingHandCursor)
        btn_refresh.setToolTip(
            "Перечитать активный медиасеанс Windows, если трек не сменился"
        )
        btn_refresh.clicked.connect(self._on_force_refresh)
        row_act.addWidget(btn_refresh)

        btn_toggle_hud = QPushButton("Переключить HUD сейчас")
        btn_toggle_hud.setObjectName("AccentBtn")
        btn_toggle_hud.setCursor(Qt.PointingHandCursor)
        btn_toggle_hud.clicked.connect(self._on_toggle_hud_clicked)
        row_act.addWidget(btn_toggle_hud)
        row_act.addStretch()
        av.addLayout(row_act)

        hint = QLabel(
            "Показать / скрыть оверлей можно также горячей клавишей "
            f"({self._cfg().get('bind_toggle_hud', 'F10')}) — она настраивается "
            "в окне «⚙ Настройки»."
        )
        hint.setObjectName("CardHint")
        hint.setWordWrap(True)
        av.addWidget(hint)

        v.addWidget(act_card)
        v.addStretch()

        scroll.setWidget(page)
        return scroll

    def _on_toggle_hud_clicked(self):
        """Кнопка «Переключить HUD сейчас» на странице плагина."""
        st = self._cfg()
        new_state = not bool(st.get("hud_enabled", True))
        st["hud_enabled"] = new_state
        CONFIG.save()
        if self._hud is not None and isValid(self._hud):
            if new_state:
                self._hud.reposition()
                self._hud.show()
            else:
                self._hud.hide()
        # Чекбокс в окне настроек, если оно открыто, должен обновиться
        if self._chk_on is not None and isValid(self._chk_on):
            self._chk_on.blockSignals(True)
            self._chk_on.setChecked(new_state)
            self._chk_on.blockSignals(False)
        log.info(f"[МУЗЫКА HUD] Оверлей {'включён' if new_state else 'выключен'} со страницы")

    def _on_force_refresh(self):
        self._force_refresh = True

    def _save_opt(self, key: str, value, visual: bool = False, refresh: bool = False,
                  bind_label: str = ""):
        """Сохраняет настройку плагина.

        Для ключей-биндов (bind_*) сначала проверяется конфликт:
        одна комбинация у двух плагинов приводит к одновременному
        включению обоих HUD и их наложению.
        """
        if key in PLUGIN_BIND_KEYS and value:
            from ui.widgets.plugin_settings_dialog import confirm_hotkey_assignment
            src = f"plugin:now_playing_hud.py:{key}"
            if not confirm_hotkey_assignment(
                self._settings_widget,
                value,
                source=src,
                label=bind_label or f"Музыка HUD — {key}",
            ):
                # Отказ: возвращаем кнопке прежнее значение, конфиг не трогаем.
                self._restore_bind_button(key, self._cfg().get(key, ""))
                return

        st = self._cfg()
        st[key] = value
        CONFIG.save()
        if visual:
            self._sync_hud_visuals()
        if refresh:
            self._force_refresh = True

    def _restore_bind_button(self, cfg_key: str, combo: str):
        """Возвращает кнопке захвата прежнюю комбинацию."""
        for btn in list(self._settings_bind_btns):
            if not isValid(btn):
                self._settings_bind_btns.remove(btn)
                continue
            try:
                if getattr(btn, "_cfg_key", None) == cfg_key:
                    btn._set_idle(combo or "Не задано")
                    return
            except Exception:
                pass

    def _on_hud_toggled(self, checked: bool):
        st = self._cfg()
        st["hud_enabled"] = bool(checked)
        CONFIG.save()
        if self._hud is not None and isValid(self._hud):
            if checked:
                self._hud.reposition()
                self._hud.show()
            else:
                self._hud.hide()