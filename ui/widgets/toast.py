"""
Свои всплывающие уведомления вместо системных.

Зачем: QMessageBox на Windows рисуется системным шрифтом и системными
кнопками, а QSystemTrayIcon.showMessage() уходит в центр уведомлений
Windows и на «Не беспокоить» пропадает молча. Тост внутри окна виден
всегда и подчиняется палитре темы.

── Почему слой уведомлений — НЕ виджет ─────────────────────────────────
Сначала слой был полноразмерным прозрачным QWidget поверх окна, но так
нельзя: атрибут WA_TransparentForMouseEvents отключает доставку мыши
«виджету И ЕГО ДОЧЕРНИМ», поэтому кнопка закрытия на плашке перестала
бы нажиматься, а без атрибута невидимый слой перехватывал бы нажатия
по всей странице. Поэтому ToastHost — управляющий объект (QObject):
он держит список плашек, расставляет их по геометрии от руки и
пересчитывает позиции, когда одна из них закрылась. Плашки — обычные
дочерние виджеты окна, мышь вне их прямоугольников уходит странице.

Как ведут себя тосты:
  • живут в правом нижнем углу области, которую отдаёт MainWindow
    (над статус-строкой и левее инспектора);
  • появляются сдвигом справа на 12 px и проявлением за 200 мс;
  • при закрытии соседи уезжают вверх — без этого в слое оставалась
    бы «дырка» до следующего уведомления;
  • одновременно видно не больше четырёх: на 1280 px больше закрывает
    половину страницы;
  • эффект прозрачности снимается сразу после анимации: пока
    QGraphicsOpacityEffect висит на виджете, ломается grab() (скриншоты
    страниц и диалогов плагинов).

Публичное API:
    ToastHost(widget, theme, margin, width, spacing)
    ToastHost.set_bounds(rect) / relayout() / notify() / apply_theme() / clear()
    Toast.dismiss()
"""
from __future__ import annotations

from PySide6.QtCore import (
    QAbstractAnimation, QEasingCurve, QObject, QPoint, QPropertyAnimation,
    QRect, Qt, QTimer, Signal,
)
from PySide6.QtWidgets import (
    QFrame, QGraphicsOpacityEffect, QHBoxLayout, QVBoxLayout,
)

from ui.theme import motion
from ui.theme.themes import color as theme_color
from ui.widgets.icons import IconButton, IconLabel
from ui.widgets.typography import TextLabel, tone_color

# Вид тоста -> (глиф, роль цвета).
KINDS = {
    "info": ("info", "accent"),
    "ok":   ("check-circle", "second"),
    "warn": ("alert", "warn"),
    "err":  ("x-circle", "danger"),
}

TITLES = {
    "info": "СООБЩЕНИЕ",
    "ok":   "ГОТОВО",
    "warn": "ВНИМАНИЕ",
    "err":  "ОШИБКА",
}

FALLBACK_BG = "#17191E"
FALLBACK_BORDER = "#2A2D34"

OPEN_MS = 200      # появление плашки
CLOSE_MS = 150     # сворачивание
MOVE_MS = 170      # сдвиг соседей, когда одна плашка закрылась
SLIDE_PX = 14      # на сколько плашка выезжает справа


class Toast(QFrame):
    """Одна плашка уведомления."""

    closed = Signal(object)

    def __init__(self, parent, theme, text: str, kind: str = "info",
                 title: str = "", timeout: int = 3500, width: int = 340):
        super().__init__(parent)
        self.setObjectName("Toast")
        self._theme = theme or {}
        self._kind = kind if kind in KINDS else "info"
        self._closing = False
        self._finish_wired = False
        self._home = QPoint(0, 0)
        self._move_anim = None

        self.setFixedWidth(int(width))
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setCursor(Qt.PointingHandCursor)
        self.setMouseTracking(True)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 10, 10, 10)
        lay.setSpacing(10)

        self._icon = IconLabel(KINDS[self._kind][0], self, size=16,
                               color_value=tone_color(self._theme,
                                                      KINDS[self._kind][1]))
        self._icon.setFixedWidth(18)
        lay.addWidget(self._icon, 0, Qt.AlignTop)

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(3)

        # Ширина подписей задаётся явно: у QLabel с переносом строки sizeHint
        # считается по ШИРИНЕ, а без неё раскладка успевает получить
        # однострочную высоту и многострочное уведомление обрезается.
        text_w = max(120, int(width) - 12 - 10 - 18 - 10 - 24 - 10)

        self._title = TextLabel(title or TITLES[self._kind], "body-strong",
                                "main", self)
        self._title.setFixedWidth(text_w)
        col.addWidget(self._title)

        self._body = TextLabel(text or "", "caption", "muted", self, wrap=True)
        self._body.setFixedWidth(text_w)
        col.addWidget(self._body)

        lay.addLayout(col, 1)

        self._btn_close = IconButton(
            "x", box=(22, 22), icon_size=13, radius=6, variant="ghost",
            tooltip="Скрыть уведомление",
        )
        self._btn_close.set_theme(self._theme)
        self._btn_close.clicked.connect(self.dismiss)
        lay.addWidget(self._btn_close, 0, Qt.AlignTop)

        self.apply_theme(self._theme)

        # Анимации: проявление + выезд справа.
        self._effect = QGraphicsOpacityEffect(self)
        self._effect.setOpacity(0.0)
        self.setGraphicsEffect(self._effect)

        self._fade = QPropertyAnimation(self._effect, b"opacity", self)
        self._fade.setDuration(OPEN_MS)
        self._fade.setEasingCurve(QEasingCurve.OutCubic)

        self._slide = QPropertyAnimation(self, b"pos", self)
        self._slide.setDuration(OPEN_MS)
        self._slide.setEasingCurve(QEasingCurve.OutCubic)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.dismiss)
        if timeout > 0:
            self._timer.start(int(timeout))

    # ── Публичное ────────────────────────────────────────────────────────
    @property
    def closing(self) -> bool:
        return self._closing

    def open_at(self, point: QPoint):
        """Размещает плашку и показывает её выездом справа."""
        self.adjustSize()
        self._home = QPoint(point)
        self.move(self._home.x() + SLIDE_PX, self._home.y())
        self.show()

        # Выключенные анимации: плашка просто появляется на месте,
        # без проявления и выезда.
        self._fade.setDuration(motion.ms(OPEN_MS))
        self._slide.setDuration(motion.ms(OPEN_MS))

        self._fade.stop()
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.start()

        self._slide.stop()
        self._slide.setStartValue(QPoint(self._home.x() + SLIDE_PX,
                                         self._home.y()))
        self._slide.setEndValue(QPoint(self._home))
        self._slide.start()

    def settle_to(self, point: QPoint, animate: bool = True):
        """Новая позиция в стопке. Анимируется: соседи уезжают вверх,
        а не прыгают, когда соседняя плашка закрылась.

        Пока идёт выезд справа (анимация _slide), позиция задаётся
        мгновенно и анимация снимается: иначе QPropertyAnimation
        продолжает тянуть плашку к СТАРОЙ цели и возвращает её на
        прежнее место — именно так две плашки накладывались друг на
        друга при быстром появлении уведомлений подряд.
        """
        self._home = QPoint(point)
        sliding = self._slide.state() == QAbstractAnimation.Running
        if sliding:
            self._slide.stop()

        if sliding or not animate or not self.isVisible():
            self.move(self._home)
            return
        if self.pos() == self._home:
            return
        if self._move_anim is None:
            self._move_anim = QPropertyAnimation(self, b"pos", self)
            self._move_anim.setDuration(motion.ms(MOVE_MS))
            self._move_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._move_anim.stop()
        self._move_anim.setStartValue(self.pos())
        self._move_anim.setEndValue(QPoint(self._home))
        self._move_anim.start()

    def dismiss(self):
        if self._closing:
            return
        self._closing = True
        self._timer.stop()
        self._slide.stop()
        if self._move_anim is not None:
            self._move_anim.stop()

        self._fade.stop()
        self._fade.setDuration(CLOSE_MS)
        self._fade.setStartValue(self._effect.opacity())
        self._fade.setEndValue(0.0)
        # Связка ставится один раз: повторный connect/disconnect
        # на PySide6 выдаёт RuntimeWarning «failed to disconnect».
        # Повторный вызов _finish невозможен — dismiss() защищён
        # флагом _closing.
        if not self._finish_wired:
            self._fade.finished.connect(self._finish)
            self._finish_wired = True
        self._fade.start()

    def apply_theme(self, theme: dict):
        self._theme = theme or {}
        bg = theme_color(self._theme.get("bg_head"), FALLBACK_BG)
        # Граница берётся как есть: tint() ЗАДАЁТ альфу заново, поэтому
        # tint(border, 0.95) превращал микрограницу в 7.5 % в почти
        # белую обводку вокруг плашки.
        border = theme_color(self._theme.get("border"), FALLBACK_BORDER)
        edge = border

        # Плашка — всплывающий слой (bg_head), а не карточка страницы:
        # она лежит ПОВЕРХ контента, и на фоне карточки её край не читался.
        self.setStyleSheet(
            "QFrame#Toast {{"
            " background: rgba({r}, {g}, {b}, 252);"
            " border: 1px solid rgba({er}, {eg}, {eb}, {ea});"
            " border-radius: 10px;"
            "}}".format(
                r=bg.red(), g=bg.green(), b=bg.blue(),
                er=edge.red(), eg=edge.green(), eb=edge.blue(),
                ea=round(edge.alphaF() * 255),
            )
        )

        self._title.set_theme(self._theme)
        self._body.set_theme(self._theme)
        self._icon.set_color(tone_color(self._theme, KINDS[self._kind][1]))
        self._btn_close.set_theme(self._theme)
        self.update()

    # ── Внутреннее ───────────────────────────────────────────────────────
    def _finish(self):
        # Эффект снимается ДО удаления виджета: пока он висит,
        # родитель рендерит плашку в отдельный буфер.
        try:
            self.setGraphicsEffect(None)
        except Exception:
            pass
        self.hide()
        self.closed.emit(self)
        self.deleteLater()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.dismiss()
            return
        super().mouseReleaseEvent(event)


class ToastHost(QObject):
    """Слой уведомлений: расставляет плашки в правом нижнем углу.

    `widget` — виджет, поверх которого живут плашки (в окне это
    центральный виджет). Область задаёт MainWindow через set_bounds():
    тосты не должны налезать ни на инспектор, ни на статус-строку.
    """

    MAX_VISIBLE = 4

    def __init__(self, widget, theme=None, margin: int = 20,
                 width: int = 344, spacing: int = 10):
        super().__init__(widget)
        self._host = widget
        self._theme = theme or {}
        self._margin = int(margin)
        self._width = int(width)
        self._spacing = int(spacing)
        self._toasts: list = []
        self._bounds = QRect()

    # ── Публичное ────────────────────────────────────────────────────────
    def set_bounds(self, rect: QRect):
        """Область, в которой разрешено показывать тосты."""
        self._bounds = QRect(rect)
        self.relayout(animate=False)

    def notify(self, text: str, kind: str = "info", title: str = "",
               timeout: int = 3500) -> Toast:
        toast = Toast(self._host, self._theme, text, kind=kind, title=title,
                      timeout=timeout, width=self._width)
        toast.closed.connect(self._on_closed)

        # Лишние закрываем с начала списка: новые (самые нужные)
        # остаются на экране.
        while self._live() >= self.MAX_VISIBLE and self._toasts:
            self._toasts[0].dismiss()
            break

        self._toasts.append(toast)
        self.relayout(animate=False)
        toast.open_at(toast._home)
        return toast

    def relayout(self, animate: bool = True):
        """Считает стопку вверх от нижней границы области.

        Стопка растёт вверх, а не вниз: нижняя плашка — самая свежая,
        и её положение не зависит от количества предыдущих.
        """
        if self._bounds.isNull() or not self._toasts:
            return

        live = [t for t in self._toasts if not t.closing]
        if not live:
            return

        heights = []
        for t in live:
            t.adjustSize()
            heights.append(t.sizeHint().height())

        total = sum(heights) + self._spacing * (len(live) - 1)
        y = self._bounds.bottom() - self._margin - total

        for toast, height in zip(live, heights):
            x = self._bounds.right() - self._margin - self._width
            toast.settle_to(QPoint(int(x), int(y)), animate=animate)
            y += height + self._spacing

    def apply_theme(self, theme: dict):
        self._theme = theme or {}
        for toast in list(self._toasts):
            try:
                toast.apply_theme(self._theme)
            except Exception:
                pass

    def clear(self):
        for toast in list(self._toasts):
            try:
                toast.dismiss()
            except Exception:
                pass

    @property
    def count(self) -> int:
        return len(self._toasts)

    # ── Внутреннее ───────────────────────────────────────────────────────
    def _live(self) -> int:
        return len([t for t in self._toasts if not t.closing])

    def _on_closed(self, toast):
        try:
            self._toasts.remove(toast)
        except ValueError:
            pass
        self.relayout(animate=True)
