"""
Логотип Sentinel OS — пульс, нарисованный QPainter-ом.

Почему не PNG и не SVG из файла:
  • PNG пришлось бы держать в двух вариантах (для тёмной и светлой темы)
    либо мириться с тем, что он спорит с палитрой;
  • SVG через QSS/data-URI Qt загружает непредсказуемо (см. заметки
    в docs/STATE.md).

Рисованный знак читает цвета темы и всегда попадает в палитру.

── Что это за знак ─────────────────────────────────────────────────────
Пульс: линия кардиограммы фирменным градиентом (#38BDF8 → #A78BFA),
толщина 1.8 готовых пикселя, окончания круглые. Программа наблюдает
за машиной — кардиограмма это и означает.

Координаты берутся из набора иконок (`icons.PULSE_POINTS`), поэтому
логотип в шапке, глиф «activity» в списках и иконка приложения
(`tools/make_icon.py`) — буквально одна и та же форма, и правится
она в одном месте.

── Что изменилось на этапе 2 ───────────────────────────────────────────
Первая версия знака была «гранёной призмой»: шесть лучей внутренней
огранки, радиальное свечение за контуром, градиентная обводка по
вертикали. На экране это читалось как иллюстрация из генератора логотипов:
слишком много эффектов на 20 пикселях, и ни одного — по делу.

Знак из этапа 2 — редакционный: одна чистая силуэтная форма, тонкая
линия, никакого свечения. Место знака на панели, а не в рекламном
баннере. Тот же принцип остался и у пульса: одна линия, один градиент,
ноль эффектов.

Публичное API: set_theme(), set_opacity(), set_size(), свойство opacity.
"""
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import (
    QColor, QLinearGradient, QPainter, QPainterPath, QPainterPathStroker,
    QTransform,
)
from PySide6.QtWidgets import QWidget

from ui.theme.themes import clamp01, color as theme_color
from ui.widgets.icons import PULSE_POINTS

# Система координат знака: сторона квадрата делится на GRID частей,
# поэтому форма одинаково выглядит на 18 и на 40 пикселях.
GRID = 24.0
STROKE = 2.2           # толщина линии в готовых пикселях: знак, а не глиф,
                       # поэтому чуть тяжелее линий набора (там 1.6)
MARK_SCALE = 1.16      # знак крупнее глифа: у логотипа нет соседей в строке,
                       # и пустые поля вокруг него только мешают
MIN_SIDE = 12          # ниже этого размера виджет не рисует ничего

F_ACCENT = "#38bdf8"
F_SECOND = "#a78bfa"


def _pulse_path() -> QPainterPath:
    """Ломаная пульса в сетке 24×24 — те же точки, что у глифа,
    но разведённые от центра, чтобы знак занимал квадрат целиком."""
    path = QPainterPath()
    path.moveTo(QPointF(*PULSE_POINTS[0]))
    for x, y in PULSE_POINTS[1:]:
        path.lineTo(QPointF(x, y))

    t = QTransform()
    t.translate(GRID / 2.0, GRID / 2.0)
    t.scale(MARK_SCALE, MARK_SCALE)
    t.translate(-GRID / 2.0, -GRID / 2.0)
    return t.map(path)


class SentinelMark(QWidget):
    """Знак приложения. Размер задаётся стороной, форма вписана в квадрат."""

    def __init__(self, parent=None, theme=None, size: int = 34):
        super().__init__(parent)
        self._size = max(MIN_SIDE, int(size))
        self.setFixedSize(self._size, self._size)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._t = theme or {}
        self._opacity = 1.0

    # ── Публичное API ────────────────────────────────────────────────────
    def set_theme(self, theme: dict):
        """Новая палитра. Знак следует за темой, а не за картинкой."""
        self._t = theme or {}
        self.update()

    def set_opacity(self, value: float):
        """Прозрачность знака: участвует в анимации сворачивания рейки."""
        v = clamp01(value)
        if abs(v - self._opacity) > 0.004:
            self._opacity = v
            self.update()

    def set_size(self, size: int):
        self._size = max(MIN_SIDE, int(size))
        self.setFixedSize(self._size, self._size)
        self.update()

    @property
    def opacity(self) -> float:
        return self._opacity

    # ── Отрисовка ────────────────────────────────────────────────────────
    def paintEvent(self, event):
        if self._opacity <= 0.01:
            return

        side = float(min(self.width(), self.height()))
        if side < 2:
            return

        t = self._t
        accent = theme_color(t.get("accent_primary"), F_ACCENT)
        second = theme_color(t.get("accent_purple"), F_SECOND)

        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setOpacity(self._opacity)

        # Переходим в сетку 24×24: дальше все числа — как в icons.py.
        p.scale(side / GRID, side / GRID)

        # Толщина линии задана в готовых пикселях, внутри сетки
        # пересчитывается — иначе на 18 px знак был бы в полтора раза
        # жирнее, чем на 40 px.
        w = STROKE * GRID / side

        # Градиент идёт по линии, слева направо: у знака нет «верха»
        # и «низа», поэтому привязываться к вертикали не к чему.
        pulse = _pulse_path()
        box = pulse.boundingRect()
        g = QLinearGradient(box.left(), box.center().y(),
                            box.right(), box.center().y())
        g.setColorAt(0.0, QColor(accent))
        g.setColorAt(1.0, QColor(second))

        # Контур как залитая форма: перо градиент не принимает.
        line = QPainterPathStroker()
        line.setWidth(w)
        line.setCapStyle(Qt.RoundCap)
        line.setJoinStyle(Qt.RoundJoin)

        p.setPen(Qt.NoPen)
        p.setBrush(g)
        p.drawPath(line.createStroke(pulse))
        p.end()
