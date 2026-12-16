"""
Карточка показателя (CPU, RAM, Файлов и т.п.).

── Что изменилось на этапе 3 ────────────────────────────────────────────
1. Убрана толстая цветная полоса во всю левую стенку и свечение на треть
   карточки. Это был самый заметный след «сгенерированного» интерфейса:
   полоса ничего не сообщала, но забирала взгляд у числа. Теперь акцент
   показан точкой у заголовка — того же цвета, что график, и размером
   в одну букву.
2. Карточка больше НЕ рисует себя QPainter-ом. Раньше приходилось
   повторять в коде то, что уже описано в QSS (фон, граница, скругление),
   и любая правка темы требовала двух изменений. Сейчас оформление
   целиком отдано правилу QFrame#Card, а код занимается только числом.
3. Значение интерполируется ОДНОЙ анимацией. Ключевое правило: анимация
   не пересоздаётся и не накапливается — существует один объект
   QPropertyAnimation, который на каждом новом значении ПЕРЕЗАПУСКАЕТСЯ
   от текущего показанного числа к целевому. Если пересоздавать анимацию
   на каждом тике телеметрии (800 мс), кадры накладываются и цифра
   дёргается — это уже ловили на прошлой версии.
4. Размеры — в логических пикселях из шкалы fonts.py, цифры табличные
   (tnum): без них «7 %» и «11 %» разной ширины и строка дрожит.

Публичное API сохранено: set_value() вызывается на каждом тике,
плюс set_color / apply_theme / push_history / set_history.
"""
from __future__ import annotations

from PySide6.QtCore import (
    Property, QEasingCurve, QPropertyAnimation, Qt,
)
from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout

from ui.theme import motion
from ui.theme.themes import color as theme_color
from ui.widgets.icons import IconLabel
from ui.widgets.sparkline import Sparkline
from ui.widgets.typography import TextLabel, tone_color


# Высота карточки: заголовок + крупное число + график + воздух.
CARD_H = 132

# Длительность перетекания цифры. Меньше 400 мс при тике телеметрии
# 800 мс читается как рывок, больше 700 мс — как «подвисание».
VALUE_MS = 520

# Минимальный шаг, ради которого вообще стоит анимировать: на 0.2 %
# движение не видно, а перерисовка каждый кадр — тратится.
VALUE_EPS = 0.15


class MetricCard(QFrame):
    def __init__(self, title: str, color: str = None, parent=None,
                 with_spark: bool = True, warn_at: float = None,
                 danger_at: float = None, unit: str = "%",
                 decimals: int = 0, theme: dict = None, hint: str = ""):
        """
        title     — подпись показателя
        color     — акцент: цвет точки, графика и (при выходе за порог)
                    обводки. None — акцент темы
        warn_at   — значение, с которого число подсвечивается жёлтым
        danger_at — значение, с которого число подсвечивается красным
        unit      — единица рядом с числом («%», «шт», «°C»)
        decimals  — сколько знаков после запятой показывать
        hint      — пояснение под числом. Показывается только там, где
                    нет графика: иначе карточка вырастает выше общего ряда
        """
        super().__init__(parent)
        self.setObjectName("Card")

        self.setFixedHeight(CARD_H)
        self.setMinimumWidth(200)

        self._theme = theme or {}
        self._accent_value = color
        self._warn_at = warn_at
        self._danger_at = danger_at
        self._unit = unit or ""
        self._decimals = max(0, int(decimals))

        self._badge_text = ""
        self._target = 0.0
        self._shown = 0.0
        self._has_number = False

        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 14, 18, 12)
        lay.setSpacing(6)

        # ── Строка заголовка: точка-акцент, подпись, бейдж ───────────────
        top = QHBoxLayout()
        top.setSpacing(8)
        top.setContentsMargins(0, 0, 0, 0)

        self.dot = IconLabel("dot", self, size=11,
                             color_value=self._accent_color())
        top.addWidget(self.dot, 0, Qt.AlignVCenter)

        self.title_lbl = TextLabel(title, "label", "dim", self,
                                   uppercase=True, object_name="MetricTitle")
        top.addWidget(self.title_lbl)
        top.addStretch(1)

        self.badge_lbl = TextLabel("", "caption", "dim", self)
        top.addWidget(self.badge_lbl)
        lay.addLayout(top)

        # ── Число и единица ─────────────────────────────────────────────
        value_row = QHBoxLayout()
        value_row.setSpacing(6)
        value_row.setContentsMargins(0, 0, 0, 0)

        self.value_lbl = TextLabel("—", "display", "main", self, tabular=True,
                                   object_name="MetricValue")
        value_row.addWidget(self.value_lbl, 0, Qt.AlignBottom)

        self.unit_lbl = TextLabel(self._unit, "body", "muted", self)
        self.unit_lbl.setVisible(bool(self._unit))
        value_row.addWidget(self.unit_lbl, 0, Qt.AlignBottom)

        value_row.addStretch(1)
        lay.addLayout(value_row)

        # ── График ──────────────────────────────────────────────────────
        self.spark = None
        self.hint_lbl = None
        if with_spark:
            self.spark = Sparkline(self, color=self._accent_value,
                                   theme=self._theme)
            self.spark.setFixedHeight(32)
            lay.addWidget(self.spark)
        elif hint:
            # Карточка без графика оставляла внизу мёртвое место:
            # пояснение объясняет, что именно считается, и заполняет его.
            self.hint_lbl = TextLabel(hint, "caption", "dim", self, wrap=True,
                                      object_name="CardHint")
            lay.addWidget(self.hint_lbl)

        lay.addStretch(0)

        # ── Одна анимация на всю карточку ───────────────────────────────
        self._anim = QPropertyAnimation(self, b"shown_value", self)
        self._anim.setDuration(VALUE_MS)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)

        self.apply_theme(self._theme)

    # ── Анимируемое значение ─────────────────────────────────────────────
    def _get_shown(self) -> float:
        return self._shown

    def _set_shown(self, value: float):
        self._shown = float(value)
        self._render()

    shown_value = Property(float, _get_shown, _set_shown)

    # ── Публичное API ────────────────────────────────────────────────────
    def set_value(self, text: str, badge: str = "", numeric: float = None):
        """Устанавливает значение.

        numeric задан — число приходит из кода и перетекает плавно
        (единица берётся из unit). numeric не задан — текст ставится
        как есть: так показывают счётчики и строки вида «—».
        """
        if badge:
            self._set_badge(badge)

        if numeric is None:
            self._anim.stop()
            self._has_number = False
            self.value_lbl.set_text(str(text))
            self.unit_lbl.setVisible(False)
            return

        try:
            target = float(numeric)
        except (TypeError, ValueError):
            self.set_value(str(text), badge)
            return

        if not self._has_number:
            # Первое значение — показываем сразу: анимация от нуля
            # на старте приложения выглядит как «прибор врёт».
            self._has_number = True
            self._anim.stop()
            self._shown = target
            self._render()
            return

        self._animate_to(target)

    def set_number(self, value: float, badge: str = ""):
        """Числовой показать без форматирования на стороне вызывающего."""
        self.set_value("", badge=badge, numeric=value)

    def set_unit(self, unit: str, decimals: int = None):
        self._unit = unit or ""
        self.unit_lbl.set_text(self._unit)
        self.unit_lbl.setVisible(bool(self._unit))
        if decimals is not None:
            self._decimals = max(0, int(decimals))
        self._render()

    def set_badge(self, text: str):
        self._set_badge(text)

    def set_color(self, color):
        """Меняет акцент карточки (точка и график). None — акцент темы."""
        self._accent_value = color
        self.dot.set_color(self._accent_color())
        if self.spark is not None:
            self.spark.set_color(color)
        self.update()

    def push_history(self, v: float):
        if self.spark is not None:
            self.spark.push(v)

    def set_history(self, values):
        if self.spark is not None:
            self.spark.set_values(values)

    def apply_theme(self, theme: dict):
        """Перекрашивает карточку под тему.

        Текст значения НЕ сбрасывается: раньше здесь значение стиралось
        и в карточке оставалась пустота, пока не придёт следующий тик
        телеметрии (а RAM могла стоять на одном числе минутами).
        """
        self._theme = theme or {}
        self.title_lbl.set_theme(self._theme)
        self.badge_lbl.set_theme(self._theme)
        self.value_lbl.set_theme(self._theme)
        self.unit_lbl.set_theme(self._theme)
        if self.hint_lbl is not None:
            self.hint_lbl.set_theme(self._theme)
        self.dot.set_color(self._accent_color())
        if self.spark is not None:
            self.spark.set_theme(self._theme)
            self.spark.set_color(self._accent_value)
        self._render()
        self.update()

    # ── Внутреннее ───────────────────────────────────────────────────────
    def _accent_color(self):
        if self._accent_value:
            return theme_color(self._accent_value, "#38BDF8")
        return tone_color(self._theme, "accent")

    def _set_badge(self, text: str):
        text = str(text or "")
        if text == self._badge_text:
            return
        self._badge_text = text
        self.badge_lbl.set_text(text)
        self.badge_lbl.setVisible(bool(text))

    def _animate_to(self, target: float):
        if abs(target - self._shown) < VALUE_EPS:
            return
        self._anim.stop()
        # Длительность читается на каждом старте: галочка «Анимации
        # интерфейса» действует сразу, без перезапуска приложения.
        self._anim.setDuration(motion.ms(VALUE_MS))
        # Стартовая точка — ТЕКУЩЕЕ показанное число, а не 0 и не прошлый
        # целевой: иначе на быстрой смене значений цифра прыгает назад.
        self._anim.setStartValue(float(self._shown))
        self._anim.setEndValue(float(target))
        self._target = target
        self._anim.start()

    def _tone(self) -> str:
        if not self._has_number:
            # Пока число не пришло, показываем прочерк приглушённым:
            # крупное яркое «—» читается как настоящий показатель
            # и выглядит как сломанный прибор.
            return "dim"
        if self._danger_at is not None and self._target >= self._danger_at:
            return "danger"
        if self._warn_at is not None and self._target >= self._warn_at:
            return "warn"
        return "main"

    def _render(self):
        if not self._has_number:
            # Прочерк-заглушка тоже проходит через роль цвета: иначе
            # после смены темы он остался бы цветом прошлой палитры.
            self.value_lbl.set_tone("dim")
            return
        text = f"{self._shown:.{self._decimals}f}"
        if text != self.value_lbl.text_raw():
            self.value_lbl.set_text(text)
        self.value_lbl.set_tone(self._tone())
