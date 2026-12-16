"""
Матрица затемнения экранов + QWidget-оверлеи.

── Что изменилось на этапе 3 ────────────────────────────────────────────
1. Кнопки без эмодзи: «🌑 Затемнить / ☀ Вернуть свет / ⟳ Обновить» стали
   векторными глифами moon / sun / refresh. Системные эмодзи цветные и
   разной толщины, рядом с векторными иконками рейки они выглядели
   чужими; кроме того, часть из них не влезала в базовую линию строки.
2. Панель управления — редакционные строки: подпись и пояснение слева,
   переключатель или поле справа. Раньше это была одна длинная полоса,
   в которой подписи, тумблер, список, слайдер и флажки стояли в ряд —
   при ширине окна 1280 она разъезжалась.
3. Число интенсивности — моноширинное с фиксированной шириной: без
   этого подпись «100%» и «15%» двигали слайдер по горизонтали.

── Почему оттенки затемнения остаются постоянными ───────────────────────
TINTS — не оформление интерфейса, а физический слой: почти чёрная,
янтарная, синяя и зелёная плёнка на весь экран. Это выбор пользователя,
а не палитра темы, поэтому цвета здесь заданы явно и не зависят
от активной темы. Всё остальное на этой странице берёт цвета из темы.

Публичное API: apply_theme(), apply_compact_mode().
"""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QHBoxLayout, QPushButton, QScrollArea,
    QSizePolicy, QSlider, QVBoxLayout, QWidget,
)

from core.config import CONFIG
from core.event_bus import bus
from core.logger import log
from core.monitors import get_all_monitors, get_monitor_at_cursor
from ui.widgets.icons import IconLabel, glyph_color, icon
from ui.widgets.monitor_map import MonitorMap
from ui.widgets.toggle import SpringToggle
from ui.widgets.typography import TextLabel, tone_color


TINTS = {
    "Глубокий чёрный":       "#000000",
    "Защита глаз (Янтарь)":  "#1a0d00",
    "Ночной синий":          "#020817",
    "Изумрудный сумрак":     "#02140a",
}

SLIDER_W = 260
ICON_PX = 15


class DimmerOverlay(QWidget):
    """Один полноэкранный прямоугольник-оверлей на каждый монитор."""

    def __init__(self, mon: dict, color_hex: str):
        super().__init__(None)
        self._mon = mon
        self._color = QColor(color_hex)
        self._alpha = 0.0
        self._target = 0.0

        self.setWindowFlags(
            Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint |
            Qt.Tool | Qt.WindowTransparentForInput | Qt.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setGeometry(mon["x"], mon["y"], mon["w"], mon["h"])

    def set_tint(self, color_hex: str):
        self._color = QColor(color_hex)
        self.update()

    def set_target(self, on: bool, level: float, instant: bool = False):
        self._target = float(level) if on else 0.0
        if instant:
            self._alpha = self._target
            self._update_visibility()
            self.update()

    def step(self, smooth: bool = True):
        diff = self._target - self._alpha
        if abs(diff) < 0.005:
            if self._alpha != self._target:
                self._alpha = self._target
                self._update_visibility()
                self.update()
            return
        self._alpha += diff * (0.22 if smooth else 1.0)
        self._update_visibility()
        self.update()

    def _update_visibility(self):
        if self._alpha > 0.01:
            if not self.isVisible():
                self.show()
        else:
            if self.isVisible():
                self.hide()

    def paintEvent(self, event):
        if self._alpha < 0.005:
            return
        p = QPainter(self)
        c = QColor(self._color)
        c.setAlpha(int(255 * self._alpha))
        p.fillRect(self.rect(), c)
        p.end()


class MonitorsPage(QWidget):
    def __init__(self, main_window, theme):
        super().__init__()
        self.mw = main_window
        self.theme = theme or {}

        self._overlays = []
        self._monitors = []
        self._selected_idx = CONFIG.primary_idx
        self._mouse_idx = 0
        self._custom_modes = {int(k): int(v)
                              for k, v in CONFIG.custom_modes.items()}

        outer = QVBoxLayout(self)
        outer.setContentsMargins(*CONFIG.margins(24, 20, 24, 20))
        outer.setSpacing(CONFIG.spacing(14))

        self.lbl_title = TextLabel("Матрица экранов", "title", "main", self,
                                   object_name="PageTitle")
        outer.addWidget(self.lbl_title)

        self.lbl_sub = TextLabel(
            "Клик по экрану — выбрать, правый клик — переключить режим, "
            "колесо — интенсивность.",
            "subtitle", "muted", self, object_name="PageSubtitle",
        )
        outer.addWidget(self.lbl_sub)

        scroll = QScrollArea()
        scroll.setObjectName("PageScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        host = QWidget()
        host.setObjectName("PageBody")
        body = QVBoxLayout(host)
        body.setContentsMargins(0, 2, 6, 8)
        body.setSpacing(CONFIG.spacing(16))

        # Карта — первой: в оконном режиме страница выше окна, и нижний
        # ряд экранов раньше уезжал за край области прокрутки. Теперь
        # под прокруткой остаются настройки затемнения, а главное видно сразу.
        self._build_map(body)
        self._build_controls(body)

        body.addStretch(1)
        scroll.setWidget(host)
        outer.addWidget(scroll, 1)

        # ── Старт ────────────────────────────────────────────────────────
        self._refresh_monitors()

        # Таймеры: анимация fade + отслеживание курсора
        self._fade_timer = QTimer(self)
        self._fade_timer.timeout.connect(self._fade_tick)
        self._fade_timer.start(16)

        self._mouse_timer = QTimer(self)
        self._mouse_timer.timeout.connect(self._mouse_tick)
        self._mouse_timer.start(60)

        # Шина
        bus.on("shade_toggle_requested", lambda d: self._toggle_shade())
        bus.on("shade_module_toggled",   self._on_module_external)

        self._sync_action_btn()

    # ══ Построение ═══════════════════════════════════════════════════════
    def _build_controls(self, body):
        body.addWidget(self._section("УПРАВЛЕНИЕ"))

        card = self._card()

        # ── Модуль ───────────────────────────────────────────────────────
        row = self._row_host(card)
        row.layout().addLayout(self._texts(
            row, "Модуль затемнения",
            "Выключенный модуль снимает затемнение со всех экранов",
        ), 1)
        self.toggle_module = SpringToggle(self, self.theme)
        self.toggle_module.set_checked_silent(CONFIG.shade_module_on)
        self.toggle_module.toggled_with_spring.connect(self._on_module_toggle)
        row.layout().addWidget(self.toggle_module, 0, Qt.AlignVCenter)

        # ── Сила затемнения ──────────────────────────────────────────────
        row = self._row_host(card)
        row.layout().addLayout(self._texts(
            row, "Сила затемнения",
            "Насколько темно на затемнённых экранах",
        ), 1)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(15, 100)
        self.slider.setValue(int(CONFIG.shade_level * 100))
        self.slider.setFixedWidth(SLIDER_W)
        self.slider.valueChanged.connect(self._on_slider)
        row.layout().addWidget(self.slider, 0, Qt.AlignVCenter)

        self.lbl_pct = TextLabel(f"{int(CONFIG.shade_level * 100)}%", "code",
                                 "main", row, tabular=True,
                                 object_name="MonoValue")
        self.lbl_pct.setFixedWidth(44)
        self.lbl_pct.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        row.layout().addWidget(self.lbl_pct, 0, Qt.AlignVCenter)

        # ── Оттенок ──────────────────────────────────────────────────────
        row = self._row_host(card)
        row.layout().addLayout(self._texts(
            row, "Оттенок плёнки",
            "Цвет ночного затемнения: не влияет на палитру интерфейса",
        ), 1)
        self.cb_tint = QComboBox()
        for name in TINTS:
            self.cb_tint.addItem(name)
        if CONFIG.shade_tint in TINTS:
            self.cb_tint.setCurrentText(CONFIG.shade_tint)
        self.cb_tint.currentTextChanged.connect(self._on_tint)
        row.layout().addWidget(self.cb_tint, 0, Qt.AlignVCenter)

        # ── Режимы поведения ─────────────────────────────────────────────
        row = self._row_host(card)
        row.layout().addLayout(self._texts(
            row, "Следить за курсором",
            "Затемняются все экраны, кроме того, где сейчас курсор",
        ), 1)
        self.cb_follow = QCheckBox("Включено")
        self.cb_follow.setChecked(CONFIG.follow_mouse)
        self.cb_follow.toggled.connect(self._on_follow)
        row.layout().addWidget(self.cb_follow, 0, Qt.AlignVCenter)

        row = self._row_host(card)
        row.layout().addLayout(self._texts(
            row, "Только выбранный экран",
            "Затемняется один экран — остальные остаются светлыми",
        ), 1)
        self.cb_single = QCheckBox("Включено")
        self.cb_single.setChecked(CONFIG.single_screen_mode)
        self.cb_single.toggled.connect(self._on_single)
        row.layout().addWidget(self.cb_single, 0, Qt.AlignVCenter)

        row = self._row_host(card, last=True)
        row.layout().addLayout(self._texts(
            row, "Плавное появление",
            "Затемнение нарастает, а не включается рывком",
        ), 1)
        self.cb_smooth = QCheckBox("Включено")
        self.cb_smooth.setChecked(CONFIG.smooth_fade)
        self.cb_smooth.toggled.connect(self._on_smooth)
        row.layout().addWidget(self.cb_smooth, 0, Qt.AlignVCenter)

        body.addWidget(card)

        # ── Действия ─────────────────────────────────────────────────────
        actions = QHBoxLayout()
        actions.setSpacing(10)

        self.btn_shade_action = QPushButton("Затемнить экраны")
        self.btn_shade_action.setCursor(Qt.PointingHandCursor)
        self.btn_shade_action.setMinimumHeight(36)
        self.btn_shade_action.setIconSize(self._icon_size())
        self.btn_shade_action.clicked.connect(self._toggle_shade)
        actions.addWidget(self.btn_shade_action)

        self.btn_refresh = QPushButton("Обновить список")
        self.btn_refresh.setCursor(Qt.PointingHandCursor)
        self.btn_refresh.setMinimumHeight(36)
        self.btn_refresh.setIcon(icon("refresh", glyph_color(self.theme, "dim"),
                                      ICON_PX))
        self.btn_refresh.setIconSize(self._icon_size())
        self.btn_refresh.clicked.connect(self._refresh_monitors)
        actions.addWidget(self.btn_refresh)

        actions.addStretch(1)

        self.pill_count = TextLabel("0 ЭКРАНОВ", "micro", "accent", self,
                                    uppercase=True, object_name="CountPill")
        self.pill_count.setAlignment(Qt.AlignCenter)
        actions.addWidget(self.pill_count, 0, Qt.AlignVCenter)

        body.addLayout(actions)

    def _build_map(self, body):
        body.addWidget(self._section("ВИРТУАЛЬНЫЙ СТОЛ"))

        card = self._card()
        card.setMinimumWidth(760)

        self.map = MonitorMap(card, self.theme)
        self.map.set_should_shade(self._should_monitor_be_shaded)
        self.map.monitor_selected.connect(self._on_map_select)
        self.map.mode_cycled.connect(self._on_map_mode)
        self.map.shade_delta.connect(self._on_map_delta)

        # Рамка облегает карту: без этого карта уезжала вправо от центра.
        pf = QSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        pf.setHeightForWidth(True)
        card.setSizePolicy(pf)

        card.layout().addWidget(self.map)

        legend = QHBoxLayout()
        legend.setSpacing(10)

        self.lbl_selected = TextLabel("—", "caption", "muted", card)
        legend.addWidget(self.lbl_selected, 1)

        hint = IconLabel("info", card, size=12,
                         color_value=tone_color(self.theme, "dim"))
        legend.addWidget(hint, 0, Qt.AlignVCenter)

        self.lbl_legend = TextLabel(
            "Режимы: авто · всегда тёмный · всегда яркий",
            "caption", "dim", card,
        )
        legend.addWidget(self.lbl_legend, 0, Qt.AlignVCenter)

        card.layout().addLayout(legend)
        body.addWidget(card, 0, Qt.AlignHCenter)

    # ══ Хелперы вёрстки ══════════════════════════════════════════════════
    def _section(self, text: str) -> TextLabel:
        return TextLabel(text, "micro", "dim", self, uppercase=True,
                         object_name="SectionLabel")

    def _card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("Card")
        card.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(10)
        return card

    def _row_host(self, card: QFrame, last: bool = False) -> QFrame:
        row = QFrame(card)
        row.setObjectName("RowLast" if last else "Row")
        row.setFixedHeight(54)
        lay = QHBoxLayout(row)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        card.layout().addWidget(row)
        return row

    @staticmethod
    def _texts(row, label: str, hint: str) -> QVBoxLayout:
        box = QVBoxLayout()
        box.setSpacing(1)
        box.addWidget(TextLabel(label, "body-medium", "main", row,
                                object_name="RowLabel"))
        if hint:
            box.addWidget(TextLabel(hint, "caption", "dim", row,
                                    object_name="RowHint"))
        return box

    @staticmethod
    def _icon_size():
        return QSize(ICON_PX, ICON_PX)

    # ══ Настройки ════════════════════════════════════════════════════════
    def _on_module_toggle(self, checked: bool):
        CONFIG.shade_module_on = checked
        # Выключение модуля гасит и активное затемнение,
        # иначе оверлеи остались бы висеть на экранах.
        if not checked:
            CONFIG.shade_enabled = False
        CONFIG.save()
        bus.emit("shade_module_toggled", enabled=checked)
        self._sync_action_btn()
        self._refresh_overlays()

    def _on_module_external(self, data: dict):
        enabled = data.get("enabled", CONFIG.shade_module_on)
        self.toggle_module.set_checked_silent(enabled)
        self._sync_action_btn()
        self._refresh_overlays()

    def _toggle_shade(self):
        # Если модуль выключен, кнопка его включает: раньше клик
        # молча игнорировался, и было неясно, почему ничего не происходит.
        if not CONFIG.shade_module_on:
            CONFIG.shade_module_on = True
            CONFIG.shade_enabled = True
            CONFIG.save()
            self.toggle_module.set_checked_silent(True)
            bus.emit("shade_module_toggled", enabled=True)
            self._sync_action_btn()
            self._refresh_overlays()
            log.info("[ЭКРАНЫ] Модуль включён кнопкой, затемнение активировано.")
            self.mw.toast("Модуль включён, экраны затемнены", kind="ok",
                          title="ЭКРАНЫ")
            return

        CONFIG.shade_enabled = not CONFIG.shade_enabled
        CONFIG.save()
        self._sync_action_btn()
        self._refresh_overlays()
        self.mw.toast(
            "Экраны затемнены" if CONFIG.shade_enabled else "Затемнение снято",
            kind="ok" if CONFIG.shade_enabled else "warn", title="ЭКРАНЫ",
        )

    def _sync_action_btn(self):
        """Кнопка действия меняет и подпись, и глиф, и роль.

        Глиф переставляется вместе с подписью: кнопка «Вернуть свет»
        со стрелкой «затемнить» читалась бы наоборот.
        """
        btn = self.btn_shade_action
        if not CONFIG.shade_module_on:
            btn.setText("Включить модуль")
            btn.setObjectName("AccentBtn")
            btn.setIcon(icon("play", tone_color(self.theme, "on_accent"),
                             ICON_PX))
            btn.setToolTip("Модуль затемнения выключен. Нажмите, чтобы "
                           "включить его и затемнить экраны.")
        elif CONFIG.shade_enabled:
            btn.setText("Вернуть свет")
            btn.setObjectName("DangerBtn")
            btn.setIcon(icon("sun", tone_color(self.theme, "danger"), ICON_PX))
            btn.setToolTip("Затемнение активно. Нажмите, чтобы вернуть свет.")
        else:
            btn.setText("Затемнить экраны")
            btn.setObjectName("AccentBtn")
            btn.setIcon(icon("moon", tone_color(self.theme, "on_accent"),
                             ICON_PX))
            btn.setToolTip("Нажмите, чтобы затемнить экраны.")

        # Переименование objectName требует повторного применения QSS,
        # иначе кнопка остаётся перекрашенной как была.
        btn.style().unpolish(btn)
        btn.style().polish(btn)

    def _on_slider(self, val: int):
        CONFIG.shade_level = val / 100.0
        self.lbl_pct.setText(f"{val}%")
        CONFIG.save()
        self._refresh_overlays(instant=True)

    def _on_tint(self, name: str):
        CONFIG.shade_tint = name
        CONFIG.save()
        hex_color = TINTS.get(name, "#000000")
        for ov in self._overlays:
            ov.set_tint(hex_color)

    def _on_follow(self, checked: bool):
        CONFIG.follow_mouse = checked
        CONFIG.save()
        self._refresh_overlays()

    def _on_single(self, checked: bool):
        CONFIG.single_screen_mode = checked
        CONFIG.save()
        self._refresh_overlays()

    def _on_smooth(self, checked: bool):
        CONFIG.smooth_fade = checked
        CONFIG.save()

    # ══ Карта ════════════════════════════════════════════════════════════
    def _on_map_select(self, idx: int):
        self._selected_idx = idx
        CONFIG.primary_idx = idx
        CONFIG.save()
        self._refresh_map()

    def _on_map_mode(self, idx: int):
        nxt = (self._custom_modes.get(idx, 0) + 1) % 3
        self._custom_modes[idx] = nxt
        CONFIG.custom_modes = {str(k): v for k, v in self._custom_modes.items()}
        CONFIG.save()
        # Пишем в лог: без этого непонятно, дошёл ли клик ПКМ до монитора.
        mode_names = {0: "авто", 1: "всегда тёмный", 2: "всегда яркий"}
        log.info(f"[ЭКРАНЫ] Монитор #{idx + 1}: режим — "
                 f"{mode_names.get(nxt, nxt)}")
        self._refresh_map()
        self._refresh_overlays()

    def _on_map_delta(self, delta: float):
        cur = CONFIG.shade_level
        new = round(max(0.15, min(1.0, cur + delta)) / 0.05) * 0.05
        new = round(new, 2)
        CONFIG.shade_level = new
        CONFIG.save()
        self.slider.setValue(int(new * 100))
        self._refresh_overlays(instant=True)

    def _refresh_map(self):
        self.map.set_state(
            self._selected_idx, self._mouse_idx, self._custom_modes,
            CONFIG.shade_level, CONFIG.shade_module_on and CONFIG.shade_enabled,
        )
        self._refresh_legend()

    def _refresh_legend(self):
        if not self._monitors:
            self.lbl_selected.setText("Мониторы не обнаружены")
            return
        idx = max(0, min(self._selected_idx, len(self._monitors) - 1))
        mon = self._monitors[idx]
        mode = {0: "авто", 1: "всегда тёмный", 2: "всегда яркий"}.get(
            self._custom_modes.get(idx, 0), "авто"
        )
        state = "затемнён" if self._should_monitor_be_shaded(idx) else "светлый"
        self.lbl_selected.setText(
            f"#{idx + 1} · {mon['friendly_name']} · "
            f"{mon['w']}×{mon['h']} @ {mon['hz']} Гц · {mode} · {state}"
        )

    # ══ Оверлеи ══════════════════════════════════════════════════════════
    def _refresh_monitors(self):
        # Убираем старые оверлеи
        for ov in self._overlays:
            try:
                ov.hide()
                ov.deleteLater()
            except Exception:
                pass
        self._overlays.clear()

        self._monitors = get_all_monitors()
        if self._selected_idx >= len(self._monitors):
            self._selected_idx = 0
            for i, m in enumerate(self._monitors):
                if m.get("is_primary"):
                    self._selected_idx = i
                    break

        hex_color = TINTS.get(CONFIG.shade_tint, "#000000")
        for mon in self._monitors:
            self._overlays.append(DimmerOverlay(mon, hex_color))

        self.map.set_monitors(self._monitors)
        self.pill_count.setText(
            f"{len(self._monitors)} {self._plural(len(self._monitors))}"
        )
        self._refresh_map()
        self._refresh_overlays(instant=True)

    @staticmethod
    def _plural(count: int) -> str:
        """«1 ЭКРАН / 2 ЭКРАНА / 5 ЭКРАНОВ».

        Счётчик в подписи меняется из кода, поэтому форма выбирается
        по числу: «3 ЭКРАНОВ» сразу выдаёт подпись, собранную шаблоном.
        """
        if 11 <= count % 100 <= 14:
            return "ЭКРАНОВ"
        last = count % 10
        if last == 1:
            return "ЭКРАН"
        if 2 <= last <= 4:
            return "ЭКРАНА"
        return "ЭКРАНОВ"

    def _should_monitor_be_shaded(self, idx: int) -> bool:
        if not (CONFIG.shade_module_on and CONFIG.shade_enabled):
            return False
        mode = self._custom_modes.get(idx, 0)
        if mode == 1:    # ALWAYS_DARK
            return True
        if mode == 2:    # ALWAYS_LIT
            return False
        target = self._mouse_idx if CONFIG.follow_mouse else self._selected_idx
        if CONFIG.single_screen_mode:
            return idx == target
        return idx != target

    def _refresh_overlays(self, instant: bool = False):
        for idx, ov in enumerate(self._overlays):
            on = self._should_monitor_be_shaded(idx)
            ov.set_target(on, CONFIG.shade_level,
                          instant=instant or not CONFIG.smooth_fade)
        self._refresh_map()

    def _fade_tick(self):
        for ov in self._overlays:
            ov.step(smooth=CONFIG.smooth_fade)

    def _mouse_tick(self):
        if not self._monitors:
            return
        idx = get_monitor_at_cursor(self._monitors)
        if idx != self._mouse_idx:
            self._mouse_idx = idx
            self._refresh_map()
            if CONFIG.shade_module_on and CONFIG.shade_enabled \
                    and CONFIG.follow_mouse:
                self._refresh_overlays()

    # ══ Контракт страницы ════════════════════════════════════════════════
    def apply_compact_mode(self):
        lay = self.layout()
        if lay is not None:
            lay.setContentsMargins(*CONFIG.margins(24, 20, 24, 20))
            lay.setSpacing(CONFIG.spacing(14))

    def apply_theme(self, theme):
        self.theme = theme or {}
        self.toggle_module.apply_theme(self.theme)
        self.map.set_theme(self.theme)
        self.btn_refresh.setIcon(icon("refresh", glyph_color(self.theme, "dim"),
                                      ICON_PX))
        self._sync_action_btn()
        for label in self.findChildren(TextLabel):
            try:
                label.set_theme(self.theme)
            except Exception:
                pass
        self._refresh_map()
