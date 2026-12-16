"""
Spring-тумблер с плавной анимацией ручки и мягким свечением при включении.

Использует QPropertyAnimation + OutBack easing: ручка слегка
«перелетает» конечную точку и возвращается — движение получается
живым, а не механическим.

── Почему цвета только через themes.color() ────────────────────────────
Часть ключей темы задана строкой rgba(...) (border, shadow).
QColor("rgba(255, 255, 255, 0.075)") НЕ разбирает альфу и возвращает
непрозрачный белый — тумблер получал сплошную белую обводку вместо
микрограницы. Поэтому все цвета проходят через color(), который
понимает и #rrggbbaa, и rgba(...).
"""
from PySide6.QtCore import (
    Qt, QPropertyAnimation, QEasingCurve, Property, QSize, Signal,
)
from PySide6.QtGui import QPainter, QColor, QPen
from PySide6.QtWidgets import QAbstractButton

from ui.theme import motion
from ui.theme.themes import color as theme_color


# Размеры тумблера. Ширина кратна высоте плюс запас на ход ручки.
TOGGLE_W = 52
TOGGLE_H = 28


class SpringToggle(QAbstractButton):
    """Переключатель с spring-анимацией и акцентной заливкой."""

    toggled_with_spring = Signal(bool)

    def __init__(self, parent=None, theme=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(TOGGLE_W, TOGGLE_H)
        self.setFocusPolicy(Qt.StrongFocus)

        t = theme or {}
        self._apply_colors(t)

        self._pos = 0.0
        self._anim = QPropertyAnimation(self, b"knob_pos", self)
        self._anim.setDuration(260)

        self.toggled.connect(self._start_animation)

    # ── Цвета ────────────────────────────────────────────────────────────
    def _apply_colors(self, theme: dict):
        t = theme or {}
        self._col_on       = theme_color(t.get("accent_primary"), "#38BDF8")
        self._col_off      = theme_color(t.get("bg_raise"),       "#191B21")
        self._col_knob     = self._knob_for(t)
        self._col_knob_off = theme_color(t.get("text_dim"),       "#5C6169")
        self._col_border   = theme_color(t.get("border"),         "#2A2D34")
        self._col_shadow   = theme_color(t.get("shadow"),         "rgba(0, 0, 0, 0.5)")
        self._is_light     = str(t.get("is_light", "0")) == "1"

    @staticmethod
    def _knob_for(theme: dict) -> QColor:
        """Цвет ручки во включённом состоянии.

        В тёмной теме ручка светлая (насыщенный акцент читается
        на приглушённой заливке), в светлой — цвет основного текста:
        белая ручка на белой карточке невидима.
        """
        if str(theme.get("is_light", "0")) == "1":
            return theme_color(theme.get("text_main"), "#14161A")
        return QColor("#ffffff")

    # ── Свойство для анимации ────────────────────────────────────────────
    def _get_pos(self) -> float:
        return self._pos

    def _set_pos(self, v: float):
        self._pos = v
        self.update()

    knob_pos = Property(float, _get_pos, _set_pos)

    def _start_animation(self, checked: bool):
        self._anim.stop()
        # Длительность читается на каждом переключении: выключение
        # анимаций в настройках действует сразу.
        self._anim.setDuration(motion.ms(260))
        self._anim.setStartValue(self._pos)
        self._anim.setEndValue(1.0 if checked else 0.0)
        self._anim.setEasingCurve(QEasingCurve.OutBack)
        self._anim.start()
        self.toggled_with_spring.emit(checked)

    # ── Публичное ────────────────────────────────────────────────────────
    def set_checked_silent(self, checked: bool):
        """Ставит состояние без сигнала и без анимации.

        Нужно, когда состояние меняется извне (трей, другая страница):
        анимация здесь была бы ложным движением — пользователь
        его не инициировал.
        """
        self.blockSignals(True)
        self.setChecked(checked)
        self.blockSignals(False)
        self._anim.stop()
        self._pos = 1.0 if checked else 0.0
        self.update()

    def apply_theme(self, theme: dict):
        self._apply_colors(theme)
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(TOGGLE_W, TOGGLE_H)

    # ── Отрисовка ────────────────────────────────────────────────────────
    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)

        w, h = self.width(), self.height()
        r = h / 2.0
        pad = 2.5

        is_on = self._pos > 0.5
        if is_on:
            # Заливка дорожки — акцент с прозрачностью: сплошная
            # заливка спорила с содержимым карточки по яркости.
            bg = QColor(self._col_on)
            bg.setAlpha(70 if not self._is_light else 60)
            border_col = QColor(self._col_on)
            border_col.setAlpha(230)
            knob_col = self._col_knob
        else:
            bg = self._col_off
            border_col = self._col_border
            knob_col = self._col_knob_off

        if self.hasFocus():
            border_col = QColor(self._col_on)

        p.setPen(QPen(border_col, 1.3))
        p.setBrush(bg)
        p.drawRoundedRect(int(pad), int(pad),
                          int(w - pad * 2), int(h - pad * 2),
                          r - pad, r - pad)

        # Ручка: едет по дуге от края до края дорожки
        knob_r = r - pad - 3.0
        x_min = r
        x_max = w - r
        cx = x_min + (x_max - x_min) * self._pos
        cy = h / 2.0

        # Мягкая тень под ручкой — отделяет её от дорожки.
        # Альфа берётся из ключа shadow темы и гасится в светлой теме:
        # чёрная тень на белом читается грязным пятном.
        shadow = QColor(self._col_shadow)
        shadow.setAlpha(int(shadow.alpha() * (0.30 if self._is_light else 0.55)))
        p.setPen(Qt.NoPen)
        p.setBrush(shadow)
        p.drawEllipse(int(cx - knob_r), int(cy - knob_r + 1),
                      int(knob_r * 2), int(knob_r * 2))

        p.setBrush(knob_col)
        p.drawEllipse(int(cx - knob_r), int(cy - knob_r),
                      int(knob_r * 2), int(knob_r * 2))
        p.end()
