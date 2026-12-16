"""
Скелетоны загрузки и пустые состояния Sentinel OS.

Зачем отдельный модуль:
Раньше на месте ещё не собранного содержимого (список плагинов,
карточки на «Обзор», журнал) стоял либо пустой прямоугольник, либо
надпись «загрузка…». И то, и другое читается как «здесь сломано».
Скелетон показывает ФОРМУ будущего содержимого: пользователь видит,
что страница уже строится, и сразу понимает, сколько строк будет.

── Почему НЕ QGraphicsOpacityEffect ─────────────────────────────────────
Первый позыв — мигать плитками через QGraphicsOpacityEffect. Так делать
нельзя: пока эффект висит на виджете, Qt рендерит его в отдельный буфер,
из-за чего ломается grab() (снимки страниц и диалогов) и подсветка
наведения у детей. В проекте это уже ловили на смене страниц
(см. MainWindow._fade_in), поэтому блик здесь рисуется в paintEvent:
полоса градиента едет по плите слева направо, меняется только фаза
анимации, сам виджет прозрачности не касается.

── Анимация ─────────────────────────────────────────────────────────────
Одна QPropertyAnimation на виджет, зацикленная (setLoopCount(-1)) и
с линейной кривой. Пока плитка скрыта, анимация стоит (showEvent /
hideEvent): скелетоны часто создают пачкой на скрытой странице, и
гонять десяток анимаций вхолостую незачем.

Публичное API:
    Skeleton(parent, height, width, theme, radius)
    SkeletonRows(count, parent, theme, widths)
    SkeletonCard(parent, theme, rows)
    EmptyState(parent, title, hint, icon, action_text, action, theme)
"""
from __future__ import annotations

from PySide6.QtCore import (
    Property, QEasingCurve, QPropertyAnimation, Qt,
)
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from ui.theme import motion, qss
from ui.theme.themes import color as theme_color
from ui.widgets.icons import IconLabel
from ui.widgets.typography import TextLabel, tone_color

# Светлый «дым» поверх плитки. Только нижняя граница и верхняя ступень:
# настоящий градиент в три стопа на плитке высотой 10 px не читается.
SHINE_SPAN = 0.45        # какую долю ширины занимает полоса блика
SHINE_MS = 1500          # один проход блика


class Skeleton(QFrame):
    """Плитка-заглушка: прямоугольник фона темы с бегущим бликом."""

    def __init__(self, parent=None, height: int = 12, width: int = 0,
                 theme: dict | None = None, radius: int = 0):
        super().__init__(parent)
        self.setObjectName("Skeleton")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

        self._theme = theme or {}
        self._radius = int(radius or min(qss.R_TILE, max(2, height // 2)))
        self._phase = 0.0
        self._shine = QColor(255, 255, 255, 40)

        self.setFixedHeight(max(4, int(height)))
        if width:
            self.setFixedWidth(int(width))
        else:
            self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        self._anim = QPropertyAnimation(self, b"phase", self)
        self._anim.setDuration(SHINE_MS)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.setEasingCurve(QEasingCurve.Linear)
        self._anim.setLoopCount(-1)

        self.apply_theme(self._theme)

    # ── Анимируемая фаза блика ───────────────────────────────────────────
    def _get_phase(self) -> float:
        return self._phase

    def _set_phase(self, value: float):
        self._phase = float(value)
        self.update()

    phase = Property(float, _get_phase, _set_phase)

    # ── Публичное ────────────────────────────────────────────────────────
    def set_theme(self, theme: dict):
        self.apply_theme(theme)

    def apply_theme(self, theme: dict):
        self._theme = theme or {}
        # Блик — это подмешанный к фону текст основного цвета. Чистый
        # белый на светлой теме давал бы плитку «в дырках», поэтому
        # берётся цвет текста темы, а не константа.
        base = tone_color(self._theme, "main")
        self._shine = QColor(base)
        self._shine.setAlpha(16 if str(self._theme.get("is_light", "0")) == "1"
                             else 22)
        self.update()

    def start(self):
        # Выключенные анимации: плитка скелетона просто стоит на месте.
        # Зацикленный блик с нулевой длительностью работал бы вхолостую
        # десятки раз в секунду, поэтому не запускается вовсе.
        if not motion.enabled():
            self._anim.stop()
            return
        if self._anim.state() != QPropertyAnimation.Running:
            self._anim.start()

    def stop(self):
        self._anim.stop()

    # ── Служебное ────────────────────────────────────────────────────────
    def showEvent(self, event):
        super().showEvent(event)
        self.start()

    def hideEvent(self, event):
        self.stop()
        super().hideEvent(event)

    def paintEvent(self, event):
        # Базу (фон и скругление) рисует QSS: правило QFrame#Skeleton
        # уже описано в дизайн-системе, дублировать цвет в коде нельзя —
        # иначе плитка перестанет следовать теме.
        super().paintEvent(event)
        if self._shine.alpha() <= 0 or self.width() < 8:
            return

        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)

        radius = float(self._radius)
        path = QPainterPath()
        path.addRoundedRect(0.0, 0.0, float(self.width()), float(self.height()),
                            radius, radius)
        p.setClipPath(path)

        band = max(40.0, self.width() * SHINE_SPAN)
        x = -band + (self.width() + band * 2.0) * self._phase

        grad = QLinearGradient(x, 0.0, x + band, 0.0)
        edge = QColor(self._shine)
        edge.setAlpha(0)
        grad.setColorAt(0.0, edge)
        grad.setColorAt(0.5, self._shine)
        grad.setColorAt(1.0, edge)

        p.fillRect(0, 0, self.width(), self.height(), grad)
        p.end()


class SkeletonRows(QWidget):
    """Несколько плиток друг под другом — «список, который сейчас придёт»."""

    def __init__(self, count: int = 3, parent=None, theme: dict | None = None,
                 heights=None, widths=None, spacing: int = 10):
        super().__init__(parent)
        self._theme = theme or {}
        self._rows: list = []

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(int(spacing))

        for i in range(max(1, int(count))):
            h = (heights or [])[i] if heights and i < len(heights) else 12
            w = (widths or [])[i] if widths and i < len(widths) else 0
            tile = Skeleton(self, height=h, width=w, theme=self._theme)
            self._rows.append(tile)
            lay.addWidget(tile)

    def apply_theme(self, theme: dict):
        self._theme = theme or {}
        for tile in self._rows:
            tile.apply_theme(self._theme)


class SkeletonCard(QFrame):
    """Карточка-заглушка: рамка Card и строки внутри."""

    def __init__(self, parent=None, theme: dict | None = None, rows: int = 3):
        super().__init__(parent)
        self.setObjectName("Card")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(12)

        self.head = Skeleton(self, height=14, width=140, theme=theme)
        lay.addWidget(self.head)

        self.body = SkeletonRows(rows, self, theme=theme,
                                 heights=[10] * max(1, rows))
        lay.addWidget(self.body)

    def apply_theme(self, theme: dict):
        self.head.apply_theme(theme)
        self.body.apply_theme(theme)


class EmptyState(QWidget):
    """Пустое состояние: глиф, заголовок, пояснение и необязательное действие.

    Заменяет одиночную серую строку «ничего нет»: пустое состояние
    обязано отвечать на вопрос «почему пусто и что нажать».
    """

    def __init__(self, parent=None, title: str = "", hint: str = "",
                 icon: str = "inbox", theme: dict | None = None,
                 action_text: str = "", action=None, action_variant: str = "AccentBtn"):
        super().__init__(parent)
        self._theme = theme or {}
        self._action = action

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 26, 20, 26)
        lay.setSpacing(8)
        lay.setAlignment(Qt.AlignHCenter | Qt.AlignTop)

        self.icon = IconLabel(icon, self, size=22,
                              color_value=tone_color(self._theme, "dim"))
        lay.addWidget(self.icon, 0, Qt.AlignHCenter)

        self.lbl_title = TextLabel(title, "subtitle", "main", self,
                                   object_name="EmptyTitle")
        self.lbl_title.setAlignment(Qt.AlignHCenter)
        lay.addWidget(self.lbl_title)

        self.lbl_hint = TextLabel(hint, "caption", "muted", self, wrap=True,
                                  object_name="EmptyHint")
        self.lbl_hint.setAlignment(Qt.AlignHCenter)
        self.lbl_hint.setVisible(bool(hint))
        lay.addWidget(self.lbl_hint)

        self.btn = None
        if action_text:
            self.btn = QPushButton(action_text)
            self.btn.setObjectName(action_variant)
            self.btn.setCursor(Qt.PointingHandCursor)
            if action is not None:
                self.btn.clicked.connect(lambda _=False: action())
            lay.addWidget(self.btn, 0, Qt.AlignHCenter)

    # ── Публичное ────────────────────────────────────────────────────────
    def set_text(self, title: str = None, hint: str = None, icon: str = None):
        if title is not None:
            self.lbl_title.set_text(title)
        if hint is not None:
            self.lbl_hint.set_text(hint)
            self.lbl_hint.setVisible(bool(hint))
        if icon is not None:
            self.icon.set_icon(icon)

    def set_action(self, text: str, callback=None):
        if self.btn is None:
            return
        self.btn.setText(text)
        if callback is not None:
            self.btn.clicked.connect(lambda _=False: callback())

    def apply_theme(self, theme: dict):
        self._theme = theme or {}
        self.lbl_title.set_theme(self._theme)
        self.lbl_hint.set_theme(self._theme)
        self.icon.set_color(tone_color(self._theme, "dim"))
