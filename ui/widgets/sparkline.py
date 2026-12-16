"""
Мини-график (sparkline) для истории значений (CPU, RAM и т.п.).

Рисует сглаженную кривую Безье с мягкой градиентной заливкой под ней.
Кривая и заливка окрашиваются текущим акцентом метрики, поэтому
график не спорит с остальным интерфейсом ни в одной из тем.

── Почему цвет теперь берётся из темы ───────────────────────────────────
Раньше акцент был зашит в конструктор как "#00f0ff" — циан из старой
палитры cyber-night. На темах graphite и paper он оставался прежним
и выбивался из интерфейса: график красили не туда, где живёт акцент.
Теперь по умолчанию берётся accent_primary текущей темы, а set_color()
остаётся для случая, когда карточка осознанно ведёт свою метрику
другим акцентом (RAM — фиолетовым, файлы — янтарным).

Публичное API:
    Sparkline(parent, color, max_points, theme)
    set_values(values) / push(value) / set_color(value) / set_theme(theme)
"""
from PySide6.QtCore import Qt, QSize, QPointF
from PySide6.QtGui import QPainter, QColor, QPen, QPainterPath, QLinearGradient
from PySide6.QtWidgets import QWidget

from ui.theme.themes import color as theme_color


# Запасной цвет, если тема ещё не пришла (виджет создан до apply_theme).
FALLBACK_ACCENT = "#38BDF8"


class Sparkline(QWidget):
    def __init__(self, parent=None, color=None, max_points=60, theme=None):
        super().__init__(parent)
        self._values = []
        self._max_points = max_points
        self._theme = theme or {}
        # color=None — «цвет по теме»: конкретный акцент подставится
        # в _accent() и будет меняться вместе с темой.
        self._color_value = color
        self._color = theme_color(
            self._theme.get("accent_primary"), color or FALLBACK_ACCENT
        )
        if color:
            self._color = theme_color(color)

        # Насколько кривая «поднимается» над нижней кромкой. Без запаса
        # нижняя часть сглаженной линии упиралась в границу виджета.
        self._pad = 4.0

        self.setMinimumHeight(34)
        self.setMaximumHeight(64)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_TranslucentBackground)

    # ── Данные ───────────────────────────────────────────────────────────
    def set_values(self, values):
        self._values = list(values)[-self._max_points:]
        self.update()

    def push(self, v: float):
        v = float(v)
        # Лёгкое сглаживание (EMA), чтобы убрать резкие пики:
        # сырой CPU-процент дёргается на десятки единиц каждый тик.
        if self._values:
            v = self._values[-1] * 0.35 + v * 0.65
        self._values.append(v)
        if len(self._values) > self._max_points:
            self._values.pop(0)
        self.update()

    def values(self):
        return list(self._values)

    def clear(self):
        self._values.clear()
        self.update()

    # ── Цвет и тема ──────────────────────────────────────────────────────
    def set_color(self, color):
        """Явный акцент метрики. None — снова следовать акценту темы."""
        self._color_value = color
        self._color = theme_color(self._theme.get("accent_primary")
                                  if color is None else color,
                                  FALLBACK_ACCENT)
        self.update()

    def set_theme(self, theme: dict):
        self._theme = theme or {}
        if self._color_value:
            self._color = theme_color(self._color_value, FALLBACK_ACCENT)
        else:
            self._color = theme_color(self._theme.get("accent_primary"),
                                      FALLBACK_ACCENT)
        self.update()

    def sizeHint(self):
        return QSize(120, 40)

    # ── Отрисовка ────────────────────────────────────────────────────────
    def paintEvent(self, event):
        if len(self._values) < 2:
            return

        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)

        w, h = float(self.width()), float(self.height())
        pad_top, pad_bot = self._pad, self._pad
        chart_h = max(1.0, h - pad_top - pad_bot)

        vmin = min(self._values)
        vmax = max(self._values)
        # Фиксируем минимальный размах: иначе мелкие колебания
        # растягиваются на всю высоту и выглядят как драма.
        if vmax - vmin < 12.0:
            mid = (vmax + vmin) / 2.0
            vmin = max(0.0, mid - 6.0)
            vmax = min(100.0, mid + 6.0)
            if vmax - vmin < 1.0:
                vmax = vmin + 1.0

        n = len(self._values)
        step_x = w / max(1, n - 1)

        pts = []
        for i, v in enumerate(self._values):
            x = i * step_x
            y = pad_top + chart_h * (1.0 - (v - vmin) / (vmax - vmin))
            pts.append(QPointF(x, y))

        # Сглаженная кривая Безье через средние точки: кубические
        # сегменты с горизонтальными касательными дают плавную линию
        # без углов при смене направления.
        path = QPainterPath()
        path.moveTo(pts[0])
        for i in range(len(pts) - 1):
            p0 = pts[i]
            p1 = pts[i + 1]
            cx = (p0.x() + p1.x()) / 2.0
            path.cubicTo(QPointF(cx, p0.y()), QPointF(cx, p1.y()), p1)

        # Градиентная заливка под кривой
        fill_path = QPainterPath(path)
        fill_path.lineTo(w, h)
        fill_path.lineTo(0.0, h)
        fill_path.closeSubpath()

        c_top = QColor(self._color)
        c_top.setAlpha(58)
        c_mid = QColor(self._color)
        c_mid.setAlpha(17)
        c_bot = QColor(self._color)
        c_bot.setAlpha(0)

        grad = QLinearGradient(0, 0, 0, h)
        grad.setColorAt(0.0, c_top)
        grad.setColorAt(0.55, c_mid)
        grad.setColorAt(1.0, c_bot)
        p.fillPath(fill_path, grad)

        # Линия графика
        pen = QPen(self._color, 2.0)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)

        # Точка на последнем значении: отмечает «сейчас». Кольцо вокруг
        # неё — не украшение: на плотной линии точка сливалась с графиком.
        last = pts[-1]
        halo = QColor(self._color)
        halo.setAlpha(60)
        p.setPen(Qt.NoPen)
        p.setBrush(halo)
        p.drawEllipse(last, 4.6, 4.6)

        p.setBrush(QColor(self._color))
        p.drawEllipse(last, 2.4, 2.4)
        p.end()
