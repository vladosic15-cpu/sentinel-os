"""
Векторные иконки Sentinel OS — единый набор, нарисованный QPainter-ом.

Почему программно, а не файлами:
  • В собранном `.exe` (onedir) папка `_internal\\sentinel_app\\` не должна
    терять ни одного файла ресурсов: любая пропавшая PNG = пустое место
    в интерфейсе, которое видно только у пользователя.
  • Эмодзи («🏠», «📂», «☠») рисуются системным шрифтом: в Windows они
    цветные, разной толщины и разного оптического размера, поэтому меню
    выглядело набором стикеров, а не панелью инструментов.
  • Нарисованный глиф читает палитру темы: одна и та же иконка
    корректна и на `night-city`, и на светлой `light-day`.

Соглашения набора (чтобы иконки не «плясали» по толщине):
  • система координат — сетка 24×24, поля 3.2 px с каждой стороны;
  • толщина линии — STROKE = 1.6 физических пикселя в готовом
    изображении (внутри сетки пересчитывается, поэтому иконка 14 px
    и иконка 28 px выглядят одинаково аккуратно);
  • окончания и стыки — RoundCap / RoundJoin;
  • кэш — QPixmap по ключу (имя, цвет, размер, DPR).

Публичное API:
    resolve(name)                  -> каноническое имя (понимает эмодзи)
    pixmap(name, color, size)      -> QPixmap (из кэша)
    icon(name, color, size)        -> QIcon   (из кэша)
    paint(painter, name, x, y, size, color) -> рисование в чужом QPainter
    names()                        -> список доступных имён
    clear_cache()                  -> сброс кэша при переезде на другой монитор
    glyph_color(theme, role)       -> цвет глифа по роли из словаря темы
    IconLabel / IconButton         -> готовые виджеты
"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (
    QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap,
)
from PySide6.QtWidgets import QAbstractButton, QSizePolicy, QWidget

from ui.theme.themes import color as theme_color, clamp01, tint


# ── Соглашения набора ────────────────────────────────────────────────────
GRID = 24.0        # система координат одной иконки
STROKE = 1.6       # толщина линии в готовых пикселях
PAD = 3.2          # поля глифа внутри сетки

# Цвета-запасы: работают, пока виджет не получил тему (создан до apply_theme).
F_MUTED = "#8e99ad"
F_DIM = "#525c70"
F_MAIN = "#f1f5f9"
F_ACCENT = "#38bdf8"
F_DANGER = "#fb7185"
F_RAISE = "#1d2331"
F_HOVER = "rgba(255, 255, 255, 0.05)"
F_ACTIVE = "rgba(56, 189, 248, 0.12)"
F_BORDER_SOFT = "rgba(255, 255, 255, 0.06)"


# ══════════════════════════════════════════════════════════════════════
#  Примитивы рисования (координаты — в сетке 24×24)
# ══════════════════════════════════════════════════════════════════════
def _line(p: QPainter, x1, y1, x2, y2):
    p.drawLine(QPointF(x1, y1), QPointF(x2, y2))


def _poly(p: QPainter, pts, close: bool = False):
    path = QPainterPath()
    path.moveTo(QPointF(pts[0][0], pts[0][1]))
    for x, y in pts[1:]:
        path.lineTo(QPointF(x, y))
    if close:
        path.closeSubpath()
    p.drawPath(path)


def _circle(p: QPainter, cx, cy, r):
    p.drawEllipse(QPointF(cx, cy), float(r), float(r))


def _round(p: QPainter, x, y, w, h, r):
    p.drawRoundedRect(QRectF(x, y, w, h), float(r), float(r))


def _arc(p: QPainter, x, y, w, h, start, sweep):
    """Дуга эллипса: углы в градусах, против часовой, 0° — справа."""
    box = QRectF(x, y, w, h)
    path = QPainterPath()
    path.arcMoveTo(box, start)
    path.arcTo(box, start, sweep)
    p.drawPath(path)


def _solid(p: QPainter, c: QColor, x, y, w, h, r=0.0):
    """Залитая фигура: перо снимается, кисть ставится."""
    keep_pen, keep_brush = p.pen(), p.brush()
    p.setPen(Qt.NoPen)
    p.setBrush(c)
    if r > 0:
        p.drawRoundedRect(QRectF(x, y, w, h), r, r)
    else:
        p.drawRect(QRectF(x, y, w, h))
    p.setPen(keep_pen)
    p.setBrush(keep_brush)


def _dot(p: QPainter, c: QColor, cx, cy, r):
    keep_pen, keep_brush = p.pen(), p.brush()
    p.setPen(Qt.NoPen)
    p.setBrush(c)
    p.drawEllipse(QPointF(cx, cy), float(r), float(r))
    p.setPen(keep_pen)
    p.setBrush(keep_brush)


# ══════════════════════════════════════════════════════════════════════
#  Реестр глифов
# ══════════════════════════════════════════════════════════════════════
_DRAWERS: dict = {}


def _icon(name: str):
    def deco(fn):
        _DRAWERS[name] = fn
        return fn
    return deco


# ── Навигация ───────────────────────────────────────────────────────────
@_icon("home")
def _i_home(p, c):
    _poly(p, [(3.4, 10.4), (12.0, 3.6), (20.6, 10.4)])
    _poly(p, [(5.8, 9.4), (5.8, 20.2), (18.2, 20.2), (18.2, 9.4)])
    _poly(p, [(9.9, 20.3), (9.9, 15.5), (14.1, 15.5), (14.1, 20.3)])


@_icon("folder")
def _i_folder(p, c):
    _poly(p, [(3.6, 8.6), (3.6, 6.6), (9.6, 6.6), (11.6, 8.6)])
    _round(p, 3.6, 8.4, 16.8, 11.2, 2.2)


@_icon("monitor")
def _i_monitor(p, c):
    _round(p, 3.4, 5.0, 17.2, 11.4, 2.2)
    _line(p, 12.0, 16.6, 12.0, 19.6)
    _line(p, 8.6, 19.8, 15.4, 19.8)


@_icon("puzzle")
def _i_puzzle(p, c):
    _round(p, 3.4, 8.8, 15.2, 11.0, 2.4)
    top = QRectF(9.0, 5.8, 6.0, 6.0)
    _arc(p, top.x(), top.y(), top.width(), top.height(), 0, 180)
    right = QRectF(15.6, 11.3, 6.0, 6.0)
    _arc(p, right.x(), right.y(), right.width(), right.height(), 270, 180)


@_icon("history")
def _i_history(p, c):
    box = QRectF(4.0, 4.0, 16.0, 16.0)
    path = QPainterPath()
    path.arcMoveTo(box, 60)
    path.arcTo(box, 60, 285)
    p.drawPath(path)
    # Наконечник на начале дуги: вращение против часовой.
    _line(p, 16.0, 5.07, 18.8, 4.97)
    _line(p, 16.0, 5.07, 17.3, 7.57)
    # Стрелки часов.
    _line(p, 12.0, 12.0, 12.0, 7.6)
    _line(p, 12.0, 12.0, 15.4, 13.8)


@_icon("sliders")
def _i_sliders(p, c):
    # «Настройки» — регуляторы: строго, узнаваемо и без мелкой механики
    # шестерёнки, которая на 16 px превращается в серое пятно.
    _line(p, 4.2, 8.0, 19.8, 8.0)
    _line(p, 4.2, 16.0, 19.8, 16.0)
    _dot(p, c, 9.2, 8.0, 2.1)
    _dot(p, c, 15.0, 16.0, 2.1)


@_icon("info")
def _i_info(p, c):
    _circle(p, 12.0, 12.0, 8.2)
    _line(p, 12.0, 11.0, 12.0, 16.4)
    _dot(p, c, 12.0, 7.9, 0.95)


@_icon("sparkle")
def _i_sparkle(p, c):
    path = QPainterPath()
    path.moveTo(QPointF(10.6, 3.4))
    path.quadTo(QPointF(12.6, 9.4), QPointF(18.6, 11.4))
    path.quadTo(QPointF(12.6, 13.4), QPointF(10.6, 19.4))
    path.quadTo(QPointF(8.6, 13.4), QPointF(2.6, 11.4))
    path.quadTo(QPointF(8.6, 9.4), QPointF(10.6, 3.4))
    p.drawPath(path)
    path2 = QPainterPath()
    path2.moveTo(QPointF(17.6, 14.6))
    path2.quadTo(QPointF(18.5, 17.3), QPointF(21.2, 18.2))
    path2.quadTo(QPointF(18.5, 19.1), QPointF(17.6, 21.8))
    path2.quadTo(QPointF(16.7, 19.1), QPointF(14.0, 18.2))
    path2.quadTo(QPointF(16.7, 17.3), QPointF(17.6, 14.6))
    p.drawPath(path2)


@_icon("gamepad")
def _i_gamepad(p, c):
    _round(p, 3.0, 7.6, 18.0, 9.4, 4.4)
    _line(p, 6.8, 12.3, 10.4, 12.3)
    _line(p, 8.6, 10.5, 8.6, 14.1)
    _dot(p, c, 15.4, 11.3, 1.05)
    _dot(p, c, 17.6, 13.5, 1.05)


@_icon("music")
def _i_music(p, c):
    _line(p, 10.0, 17.6, 10.0, 6.2)
    _line(p, 10.0, 6.2, 19.0, 4.6)
    _line(p, 19.0, 4.6, 19.0, 15.4)
    _circle(p, 8.0, 17.8, 2.0)
    _circle(p, 17.0, 15.6, 2.0)


@_icon("chart")
def _i_chart(p, c):
    _solid(p, c, 5.0, 12.4, 3.4, 7.4, 1.2)
    _solid(p, c, 10.3, 7.6, 3.4, 12.2, 1.2)
    _solid(p, c, 15.6, 14.6, 3.4, 5.2, 1.2)


# Контрольные точки пульса — знак приложения. Координаты живут здесь,
# потому что одну и ту же форму рисуют три места: глиф «activity»,
# логотип в шапке (ui/widgets/brand_mark.py) и иконка (tools/make_icon.py).
PULSE_POINTS = ((3.2, 13.0), (7.6, 13.0), (10.0, 7.4),
                (13.4, 17.2), (15.8, 13.0), (20.8, 13.0))


@_icon("activity")
def _i_activity(p, c):
    _poly(p, list(PULSE_POINTS))


@_icon("pause")
def _i_pause(p, c):
    _round(p, 8.0, 5.8, 2.9, 12.4, 1.3)
    _round(p, 13.1, 5.8, 2.9, 12.4, 1.3)


@_icon("shield")
def _i_shield(p, c):
    path = QPainterPath()
    path.moveTo(QPointF(12.0, 3.4))
    path.lineTo(QPointF(19.4, 6.4))
    path.lineTo(QPointF(19.4, 11.4))
    path.cubicTo(QPointF(19.4, 16.4), QPointF(16.2, 19.4), QPointF(12.0, 20.8))
    path.cubicTo(QPointF(7.8, 19.4), QPointF(4.6, 16.4), QPointF(4.6, 11.4))
    path.lineTo(QPointF(4.6, 6.4))
    path.closeSubpath()
    p.drawPath(path)


@_icon("bolt")
def _i_bolt(p, c):
    _poly(p, [(13.4, 3.2), (6.6, 13.2), (11.4, 13.2),
              (10.6, 20.8), (17.4, 10.8), (12.6, 10.8)], close=True)


@_icon("cpu")
def _i_cpu(p, c):
    _round(p, 6.6, 6.6, 10.8, 10.8, 2.2)
    _round(p, 10.1, 10.1, 3.8, 3.8, 1.0)
    for x in (9.4, 14.6):
        _line(p, x, 3.4, x, 5.4)
        _line(p, x, 18.6, x, 20.6)
    for y in (9.4, 14.6):
        _line(p, 3.4, y, 5.4, y)
        _line(p, 18.6, y, 20.6, y)


@_icon("temperature")
def _i_temperature(p, c):
    _round(p, 10.2, 3.4, 3.6, 12.0, 1.8)
    _circle(p, 12.0, 17.6, 2.7)
    _line(p, 12.0, 7.4, 12.0, 12.4)
    _line(p, 14.6, 8.4, 16.4, 8.4)
    _line(p, 14.6, 11.4, 16.4, 11.4)


@_icon("tray")
def _i_tray(p, c):
    _line(p, 12.0, 3.8, 12.0, 13.6)
    _poly(p, [(8.6, 10.2), (12.0, 13.8), (15.4, 10.2)])
    _poly(p, [(4.2, 15.6), (4.2, 19.8), (19.8, 19.8), (19.8, 15.6)])


@_icon("power")
def _i_power(p, c):
    _arc(p, 4.0, 4.6, 16.0, 16.0, 105, 330)
    _line(p, 12.0, 3.2, 12.0, 10.6)


@_icon("terminal")
def _i_terminal(p, c):
    _round(p, 3.2, 4.4, 17.6, 15.2, 2.4)
    _poly(p, [(7.2, 9.6), (10.4, 12.0), (7.2, 14.4)])
    _line(p, 12.4, 14.8, 16.8, 14.8)


@_icon("clock")
def _i_clock(p, c):
    _circle(p, 12.0, 12.0, 8.2)
    _line(p, 12.0, 12.0, 12.0, 7.2)
    _line(p, 12.0, 12.0, 15.8, 14.0)


# ── Стрелки и служебные ─────────────────────────────────────────────────
@_icon("chevron-up")
def _i_chevron_up(p, c):
    _poly(p, [(6.4, 14.6), (12.0, 9.0), (17.6, 14.6)])


@_icon("chevron-down")
def _i_chevron_down(p, c):
    _poly(p, [(6.4, 9.4), (12.0, 15.0), (17.6, 9.4)])


@_icon("chevron-left")
def _i_chevron_left(p, c):
    _poly(p, [(14.6, 6.4), (9.0, 12.0), (14.6, 17.6)])


@_icon("chevron-right")
def _i_chevron_right(p, c):
    _poly(p, [(9.4, 6.4), (15.0, 12.0), (9.4, 17.6)])


@_icon("panel-left")
def _i_panel_left(p, c):
    _round(p, 3.4, 4.6, 17.2, 14.8, 2.6)
    _line(p, 9.6, 4.6, 9.6, 19.4)


@_icon("plus")
def _i_plus(p, c):
    _line(p, 12.0, 5.2, 12.0, 18.8)
    _line(p, 5.2, 12.0, 18.8, 12.0)


@_icon("minus")
def _i_minus(p, c):
    _line(p, 5.6, 12.0, 18.4, 12.0)


@_icon("check")
def _i_check(p, c):
    _poly(p, [(5.2, 12.6), (9.8, 17.2), (18.8, 7.0)])


@_icon("x")
def _i_x(p, c):
    _line(p, 6.6, 6.6, 17.4, 17.4)
    _line(p, 17.4, 6.6, 6.6, 17.4)


@_icon("search")
def _i_search(p, c):
    _circle(p, 10.6, 10.6, 6.2)
    _line(p, 15.2, 15.2, 20.2, 20.2)


@_icon("refresh")
def _i_refresh(p, c):
    box = QRectF(4.4, 4.4, 15.2, 15.2)
    path = QPainterPath()
    path.arcMoveTo(box, 75)
    path.arcTo(box, 75, 260)
    p.drawPath(path)
    _poly(p, [(13.6, 2.6), (18.2, 4.6), (16.0, 9.0)])


@_icon("trash")
def _i_trash(p, c):
    _line(p, 4.6, 6.8, 19.4, 6.8)
    _line(p, 9.4, 4.2, 9.8, 6.8)
    _line(p, 14.6, 4.2, 14.2, 6.8)
    _poly(p, [(6.4, 6.8), (7.6, 20.2), (16.4, 20.2), (17.6, 6.8)])
    _line(p, 10.4, 10.2, 10.6, 16.8)
    _line(p, 13.6, 10.2, 13.4, 16.8)


@_icon("list")
def _i_list(p, c):
    for y, x2 in ((7.2, 19.4), (12.0, 16.6), (16.8, 19.4)):
        _dot(p, c, 5.4, y, 1.05)
        _line(p, 9.2, y, x2, y)


@_icon("grid")
def _i_grid(p, c):
    _round(p, 4.0, 4.0, 6.8, 6.8, 1.8)
    _round(p, 13.2, 4.0, 6.8, 6.8, 1.8)
    _round(p, 4.0, 13.2, 6.8, 6.8, 1.8)
    _round(p, 13.2, 13.2, 6.8, 6.8, 1.8)


@_icon("eye")
def _i_eye(p, c):
    path = QPainterPath()
    path.moveTo(QPointF(2.8, 12.0))
    path.cubicTo(QPointF(6.0, 6.6), QPointF(18.0, 6.6), QPointF(21.2, 12.0))
    path.cubicTo(QPointF(18.0, 17.4), QPointF(6.0, 17.4), QPointF(2.8, 12.0))
    p.drawPath(path)
    _circle(p, 12.0, 12.0, 2.9)


@_icon("lock")
def _i_lock(p, c):
    _round(p, 4.8, 10.4, 14.4, 9.6, 2.4)
    _arc(p, 7.6, 3.6, 8.8, 9.6, 0, 180)
    _line(p, 12.0, 14.2, 12.0, 16.6)


@_icon("download")
def _i_download(p, c):
    _line(p, 12.0, 3.8, 12.0, 14.4)
    _poly(p, [(8.6, 11.0), (12.0, 14.6), (15.4, 11.0)])
    _poly(p, [(4.2, 16.4), (4.2, 19.8), (19.8, 19.8), (19.8, 16.4)])


@_icon("dot")
def _i_dot(p, c):
    _dot(p, c, 12.0, 12.0, 2.7)


# ── Данные, состояния и системные модули (этап 2) ────────────────────────
# Набор вырос здесь, а не вперемешку со старыми глифами: в файле отчёта
# видно, что именно добавила новая дизайн-система. Соглашения те же —
# сетка 24×24, линия 1.6 px, скруглённые стыки.
@_icon("command")
def _i_command(p, c):
    # «⌘» — клавиша-команда: квадрат и четыре петли в его углах.
    _round(p, 8.8, 8.8, 6.4, 6.4, 1.4)
    for cx, cy in ((6.6, 6.6), (17.4, 6.6), (6.6, 17.4), (17.4, 17.4)):
        _circle(p, cx, cy, 2.2)


@_icon("keyboard")
def _i_keyboard(p, c):
    _round(p, 3.0, 6.8, 18.0, 10.4, 2.2)
    for y in (10.0, 12.4):
        for x in (6.6, 9.4, 12.0, 14.6, 17.4):
            _dot(p, c, x, y, 0.85)
    _line(p, 9.0, 15.5, 15.0, 15.5)


@_icon("alert")
def _i_alert(p, c):
    _poly(p, [(12.0, 3.8), (20.8, 19.4), (3.2, 19.4)], close=True)
    _line(p, 12.0, 9.6, 12.0, 14.0)
    _dot(p, c, 12.0, 16.6, 0.9)


@_icon("alert-circle")
def _i_alert_circle(p, c):
    _circle(p, 12.0, 12.0, 8.2)
    _line(p, 12.0, 7.4, 12.0, 13.2)
    _dot(p, c, 12.0, 16.2, 0.9)


@_icon("check-circle")
def _i_check_circle(p, c):
    _circle(p, 12.0, 12.0, 8.2)
    _poly(p, [(8.0, 12.3), (10.9, 15.2), (16.2, 9.2)])


@_icon("x-circle")
def _i_x_circle(p, c):
    _circle(p, 12.0, 12.0, 8.2)
    _line(p, 9.2, 9.2, 14.8, 14.8)
    _line(p, 14.8, 9.2, 9.2, 14.8)


@_icon("filter")
def _i_filter(p, c):
    _poly(p, [(3.6, 5.0), (20.4, 5.0), (13.8, 12.6),
              (13.8, 19.6), (10.2, 17.4), (10.2, 12.6)], close=True)


@_icon("layers")
def _i_layers(p, c):
    # Три слоя со сдвигом в 2.9 px: больше — ромбы сливаются в пятно,
    # меньше — перестают читаться как стопка.
    for cy in (6.9, 12.0, 17.1):
        _poly(p, [(12.0, cy - 2.9), (20.6, cy), (12.0, cy + 2.9), (3.4, cy)],
              close=True)


@_icon("gauge")
def _i_gauge(p, c):
    _arc(p, 3.6, 5.0, 16.8, 16.8, 180, 180)
    _line(p, 12.0, 13.4, 8.2, 9.6)
    _dot(p, c, 12.0, 13.4, 0.9)


@_icon("database")
def _i_database(p, c):
    # Верхняя крышка рисуется целым эллипсом, боковины — прямыми,
    # низ и средняя полоса — нижними дугами: из этого и складывается
    # «цилиндр», который узнаётся даже на 14 px.
    p.drawEllipse(QRectF(4.6, 3.6, 14.8, 5.0))
    _line(p, 4.6, 6.1, 4.6, 17.9)
    _line(p, 19.4, 6.1, 19.4, 17.9)
    _arc(p, 4.6, 8.1, 14.8, 5.0, 180, 180)
    _arc(p, 4.6, 15.4, 14.8, 5.0, 180, 180)


@_icon("hard-drive")
def _i_hard_drive(p, c):
    _round(p, 3.4, 5.6, 17.2, 12.8, 2.4)
    _line(p, 3.4, 14.2, 20.6, 14.2)
    _line(p, 6.6, 17.3, 11.4, 17.3)
    _dot(p, c, 16.8, 17.3, 0.95)


@_icon("file")
def _i_file(p, c):
    _poly(p, [(6.4, 3.6), (14.2, 3.6), (18.0, 7.4),
              (18.0, 20.4), (6.4, 20.4)], close=True)
    _poly(p, [(14.2, 3.6), (14.2, 7.4), (18.0, 7.4)])


@_icon("copy")
def _i_copy(p, c):
    # Задний лист рисуется РАЗОМКНУТЫМ контуром: его правый нижний угол
    # закрыт передним листом, и полная рамка читалась бы как две
    # наложенные карточки, а не как «копия».
    path = QPainterPath()
    path.moveTo(QPointF(8.8, 15.2))
    path.lineTo(QPointF(5.8, 15.2))
    path.quadTo(QPointF(3.6, 15.2), QPointF(3.6, 13.0))
    path.lineTo(QPointF(3.6, 5.8))
    path.quadTo(QPointF(3.6, 3.6), QPointF(5.8, 3.6))
    path.lineTo(QPointF(13.0, 3.6))
    path.quadTo(QPointF(15.2, 3.6), QPointF(15.2, 5.8))
    path.lineTo(QPointF(15.2, 8.8))
    p.drawPath(path)
    _round(p, 8.8, 8.8, 11.6, 11.6, 2.2)


@_icon("external")
def _i_external(p, c):
    _poly(p, [(12.0, 5.0), (5.4, 5.0), (5.4, 18.6), (19.0, 18.6), (19.0, 12.0)])
    _line(p, 13.6, 10.4, 19.9, 4.1)
    _poly(p, [(14.6, 4.1), (19.9, 4.1), (19.9, 9.4)])


@_icon("more-horizontal")
def _i_more_horizontal(p, c):
    for x in (6.2, 12.0, 17.8):
        _dot(p, c, x, 12.0, 1.6)


@_icon("arrow-right")
def _i_arrow_right(p, c):
    _line(p, 4.0, 12.0, 19.2, 12.0)
    _poly(p, [(13.8, 6.6), (19.4, 12.0), (13.8, 17.4)])


@_icon("sun")
def _i_sun(p, c):
    _circle(p, 12.0, 12.0, 4.0)
    _line(p, 12.0, 3.2, 12.0, 5.6)
    _line(p, 12.0, 18.4, 12.0, 20.8)
    _line(p, 3.2, 12.0, 5.6, 12.0)
    _line(p, 18.4, 12.0, 20.8, 12.0)
    # Лучи по диагонали — короче: на 45° луч в 8.5 px уходит за поля.
    _line(p, 6.0, 6.0, 8.0, 8.0)
    _line(p, 16.0, 16.0, 18.0, 18.0)
    _line(p, 18.0, 6.0, 16.0, 8.0)
    _line(p, 6.0, 18.0, 8.0, 16.0)


@_icon("moon")
def _i_moon(p, c):
    # Полумесяц как ДВА дуги одного пути: внешняя дуга большого круга и
    # внутренняя дуга сдвинутого круга. Точки стыка посчитаны заранее
    # (пересечение окружностей r = 7.6 со смещением центров 3.2 px),
    # поэтому контур замкнут без разрывов и лишних линий.
    outer = QRectF(3.6, 4.4, 15.2, 15.2)
    inner = QRectF(6.8, 4.4, 15.2, 15.2)
    path = QPainterPath()
    path.arcMoveTo(outer, 78.0)
    path.arcTo(outer, 78.0, 204.4)
    path.arcTo(inner, 282.2, -155.6)
    path.closeSubpath()
    p.drawPath(path)


@_icon("shield-check")
def _i_shield_check(p, c):
    path = QPainterPath()
    path.moveTo(QPointF(12.0, 3.4))
    path.lineTo(QPointF(19.4, 6.4))
    path.lineTo(QPointF(19.4, 11.4))
    path.cubicTo(QPointF(19.4, 16.4), QPointF(16.2, 19.4), QPointF(12.0, 20.8))
    path.cubicTo(QPointF(7.8, 19.4), QPointF(4.6, 16.4), QPointF(4.6, 11.4))
    path.lineTo(QPointF(4.6, 6.4))
    path.closeSubpath()
    p.drawPath(path)
    _poly(p, [(8.7, 12.0), (11.1, 14.5), (15.6, 9.4)])


@_icon("folder-open")
def _i_folder_open(p, c):
    # Задняя стенка с язычком — разомкнутая линия, передняя — замкнутая.
    # Так «открытая папка» отличается от обычной на 16 px, где детали
    # языка и отворота уже не читаются по отдельности.
    _poly(p, [(3.4, 18.6), (3.4, 6.4), (9.6, 6.4), (11.6, 8.6), (16.6, 8.6)])
    _poly(p, [(3.4, 18.6), (6.0, 10.8), (20.6, 10.8), (18.0, 18.6)], close=True)


@_icon("inbox")
def _i_inbox(p, c):
    _poly(p, [(3.6, 13.6), (3.6, 19.4), (20.4, 19.4), (20.4, 13.6)])
    _poly(p, [(3.6, 13.6), (8.0, 4.6), (16.0, 4.6), (20.4, 13.6)])


@_icon("play")
def _i_play(p, c):
    _poly(p, [(8.6, 5.6), (18.4, 12.0), (8.6, 18.4)], close=True)


# ── Кнопки заголовка окна ───────────────────────────────────────────────
@_icon("win-min")
def _i_win_min(p, c):
    _line(p, 5.6, 12.0, 18.4, 12.0)


@_icon("win-max")
def _i_win_max(p, c):
    _round(p, 5.4, 5.4, 13.2, 13.2, 2.0)


@_icon("win-restore")
def _i_win_restore(p, c):
    _poly(p, [(8.0, 7.6), (8.0, 4.8), (19.2, 4.8), (19.2, 16.0), (16.4, 16.0)])
    _round(p, 4.8, 8.0, 11.2, 11.2, 2.0)


@_icon("win-close")
def _i_win_close(p, c):
    _line(p, 6.4, 6.4, 17.6, 17.6)
    _line(p, 17.6, 6.4, 6.4, 17.6)


# ── Совместимость с эмодзи плагинов и старых страниц ─────────────────────
# Плагины объявляют ICON = "🎮" (см. plugins/base.py). Перерисовывать их
# руками нельзя: плагин может лежать в отдельной папке и ставиться
# пользователем. Поэтому символ переводится в ближайший глиф набора,
# а неизвестный — в нейтральный.
_EMOJI_MAP = {
    "🏠": "home", "🏡": "home",
    "📂": "folder", "📁": "folder", "🗂": "folder",
    "🖥": "monitor", "🖥️": "monitor", "💻": "monitor", "🖳": "monitor",
    "🧩": "puzzle", "🎲": "grid",
    "📜": "history", "📄": "history", "🕘": "history", "⏱": "history",
    "⚙": "sliders", "⚙️": "sliders", "🔧": "sliders", "🛠": "sliders",
    "ℹ": "info", "ℹ️": "info", "❓": "info",
    "✨": "sparkle", "⭐": "sparkle", "🌟": "sparkle",
    "🎮": "gamepad", "🕹": "gamepad",
    "🎵": "music", "🎶": "music", "🎧": "music",
    "📊": "chart", "📈": "chart", "📉": "chart",
    "📡": "activity", "〰": "activity",
    "⏸": "pause", "⏸️": "pause",
    "🛡": "shield", "🔒": "lock",
    "⚡": "bolt", "🔥": "bolt",
    "🌡": "temperature", "🌡️": "temperature",
    "🔽": "tray", "⬇": "download", "⤓": "download",
    "☠": "power", "☠️": "power", "❌": "x", "✔": "check", "✅": "check",
    "▲": "chevron-up", "▼": "chevron-down",
    "◀": "chevron-left", "▶": "chevron-right",
    "«": "panel-left", "»": "panel-left",
    "•": "dot", "∙": "dot", "⏺": "dot",
    "+": "plus", "−": "minus", "–": "minus", "-": "minus",
    "🔍": "search", "🔎": "search", "🔎️": "search",
    "🗑": "trash", "🗑️": "trash",
    "📋": "list", "▤": "list", "☰": "list",
    "🔌": "cpu", "🧠": "cpu", "💾": "grid", "🖴": "grid",
    "⌨": "terminal", "🖊": "terminal",
    "🕐": "clock", "⏰": "clock",
    "👁": "eye", "👁️": "eye",
    "⌘": "command", "⌨": "keyboard", "🖮": "keyboard",
    "⚠": "alert", "⚠️": "alert", "❗": "alert", "🚨": "alert",
    "⛔": "x-circle", "🚫": "x-circle", "✅": "check-circle",
    "☀": "sun", "☀️": "sun", "🌞": "sun", "☼": "sun",
    "🌙": "moon", "🌑": "moon", "🌘": "moon", "🌒": "moon",
    "🗄": "database", "🗃": "database",
    "💾": "hard-drive", "🖴": "hard-drive",
    "📥": "inbox", "📨": "inbox", "✉": "inbox", "📩": "inbox",
    "📄": "file", "📃": "file", "🗒": "file", "📝": "file",
    "📑": "copy", "🖹": "copy",
    "↗": "external", "⤴": "external", "🔗": "external",
    "→": "arrow-right", "➡": "arrow-right", "⏩": "arrow-right",
    "⋯": "more-horizontal", "…": "more-horizontal",
    "⏯": "play", "▶️": "play",
}

# Что показать, если символ не опознан: нейтральная плитка,
# а не пропуск (пустое место в меню выглядит как баг вёрстки).
_FALLBACK = "puzzle"

# Эмодзи часто приходят с селектором начертания U+FE0F.
_VARIATION = "\ufe0f"


def names() -> tuple:
    """Отсортированный список доступных имён глифов."""
    return tuple(sorted(_DRAWERS))


def resolve(token) -> str:
    """Каноническое имя глифа из имени, эмодзи или произвольного символа."""
    if not token:
        return _FALLBACK
    text = str(token).strip()
    if not text:
        return _FALLBACK
    if text in _DRAWERS:
        return text
    if text in _EMOJI_MAP:
        return _EMOJI_MAP[text]
    bare = text.replace(_VARIATION, "")
    if bare in _DRAWERS:
        return bare
    if bare in _EMOJI_MAP:
        return _EMOJI_MAP[bare]
    # Строку вида "🏠 Обзор" тоже разбираем: берём первый известный символ.
    for ch in text:
        if ch in _EMOJI_MAP:
            return _EMOJI_MAP[ch]
        if ch in _DRAWERS:
            return ch
    return _FALLBACK


# ══════════════════════════════════════════════════════════════════════
#  Кэш пиксмапов и иконок
# ══════════════════════════════════════════════════════════════════════
_PIX_CACHE: dict = {}
_ICON_CACHE: dict = {}


def _dpr() -> float:
    """Плотность текущего экрана: иконка должна быть резкой на 150%."""
    try:
        from PySide6.QtGui import QGuiApplication
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            return float(screen.devicePixelRatio() or 1.0)
    except Exception:
        pass
    return 1.0


def _pen(c, width_grid: float) -> QPen:
    pen = QPen(c, width_grid)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    return pen


def pixmap(name: str, color_value=F_MAIN, size: int = 20) -> QPixmap:
    """Готовый глиф. Результат кэшируется по (имя, цвет, размер, DPR)."""
    canon = resolve(name)
    size = max(6, int(size))
    c = theme_color(color_value, F_MAIN)
    dpr = _dpr()
    key = (canon, c.rgba(), size, dpr)

    cached = _PIX_CACHE.get(key)
    if cached is not None:
        return cached

    px = max(4, int(round(size * dpr)))
    pm = QPixmap(px, px)
    pm.fill(Qt.transparent)

    painter = QPainter(pm)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
    painter.scale(px / GRID, px / GRID)
    # Толщина линии задана в готовых пикселях: внутри сетки она
    # пересчитывается, иначе на 14 px иконка была бы в полтора раза
    # жирнее, чем на 28 px.
    painter.setPen(_pen(c, STROKE * GRID / px))
    painter.setBrush(Qt.NoBrush)
    _DRAWERS.get(canon, _DRAWERS[_FALLBACK])(painter, c)
    painter.end()

    pm.setDevicePixelRatio(dpr)
    _PIX_CACHE[key] = pm
    return pm


def icon(name: str, color_value=F_MAIN, size: int = 20) -> QIcon:
    """QIcon из того же кэша — для setIcon() у кнопок и меню."""
    canon = resolve(name)
    size = max(6, int(size))
    c = theme_color(color_value, F_MAIN)
    key = (canon, c.rgba(), size, round(_dpr(), 3))
    cached = _ICON_CACHE.get(key)
    if cached is None:
        cached = QIcon(pixmap(canon, c, size))
        _ICON_CACHE[key] = cached
    return cached


def paint(painter: QPainter, name: str, x, y, size: int, color_value=F_MAIN):
    """Рисует глиф в ЧУЖОМ QPainter (кастомные кнопки, карточки, шапки)."""
    pm = pixmap(name, color_value, size)
    painter.drawPixmap(QPointF(float(x), float(y)), pm)


def clear_cache():
    """Сбрасывает кэш: нужен при смене DPR (переезд окна на другой монитор)."""
    _PIX_CACHE.clear()
    _ICON_CACHE.clear()


def glyph_color(theme: dict, role: str = "muted"):
    """Готовый цвет глифа из словаря темы по роли.

    Роли: muted (обычный пункт меню), dim (подпись), main (активное
    значение), accent (выбранный пункт), danger (разрушающее действие).
    """
    t = theme or {}
    if role == "accent":
        return theme_color(t.get("accent_primary"), F_ACCENT)
    if role == "danger":
        return theme_color(t.get("accent_danger"), F_DANGER)
    if role == "main":
        return theme_color(t.get("text_main"), F_MAIN)
    if role == "dim":
        return theme_color(t.get("text_dim"), F_DIM)
    return theme_color(t.get("text_muted"), F_MUTED)


# ══════════════════════════════════════════════════════════════════════
#  Виджеты
# ══════════════════════════════════════════════════════════════════════
class IconLabel(QWidget):
    """Статичная иконка в раскладке: цвет и глиф меняются из кода."""

    def __init__(self, name: str = "dot", parent=None, size: int = 18,
                 color_value=F_DIM):
        super().__init__(parent)
        self._name = resolve(name)
        self._size = int(size)
        self._color = color_value
        self.setFixedSize(self._size, self._size)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)

    def set_icon(self, name: str):
        canon = resolve(name)
        if canon != self._name:
            self._name = canon
            self.update()

    def set_color(self, color_value):
        self._color = color_value
        self.update()

    def set_size(self, size: int):
        self._size = max(6, int(size))
        self.setFixedSize(self._size, self._size)
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        paint(p, self._name, 0, 0, self._size, self._color)
        p.end()


class IconButton(QAbstractButton):
    """Кнопка с векторной иконкой и необязательной подписью.

    Зачем свой paintEvent, а не QSS: QSS не умеет менять цвет ИКОНКИ
    по состоянию (:hover / :checked). Приходилось бы пересобирать QIcon
    на каждый вход курсора. Здесь фон, глиф и текст рисуются вместе,
    из одной палитры темы.

    Вид (variant):
      • ghost  — пункт меню: фон только при наведении и выборе;
      • soft   — вторичная кнопка: заливка bg_raise и микрограница;
      • danger — разрушающее действие (экстренный выход).
    """

    def __init__(self, name: str = "dot", text: str = "", parent=None,
                 box=(None, 34), icon_size: int = 18, radius: int = 9,
                 variant: str = "ghost", checkable: bool = False,
                 text_size: float = 9.6, letter_spacing: float = 0.0,
                 tooltip: str = "", accent: bool = False, indent: int = 0,
                 indicator: bool = False):
        super().__init__(parent)
        self._name = resolve(name)
        self._text = text or ""
        # Держим базовый текст в синхроне с нашим: QAbstractButton
        # использует его для доступности и подсказок, хотя рисуем
        # подпись мы сами в paintEvent.
        super().setText(self._text)
        self._icon_size = int(icon_size)
        self._radius = int(radius)
        self._variant = variant
        self._text_size = float(text_size)
        self._letter_spacing = float(letter_spacing)
        self._accent = bool(accent)
        self._indent = int(indent)
        self._indicator = bool(indicator)
        self._t: dict = {}
        self._pal = self._palette()     # цвета темы — один раз на смену темы
        self._progress = 1.0          # 1 — развёрнутый вид, 0 — только иконка
        self._hover = False
        self._pressed = False
        self._align_left = bool(text)

        w, h = box
        if w is None:
            self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            self.setMinimumHeight(int(h))
            self.setMaximumHeight(int(h))
        else:
            self.setFixedSize(int(w), int(h))

        self.setCheckable(bool(checkable))
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setAttribute(Qt.WA_Hover, True)
        if tooltip:
            self.setToolTip(tooltip)

    # ── Свойства ────────────────────────────────────────────────────────
    def set_icon(self, name: str):
        canon = resolve(name)
        if canon != self._name:
            self._name = canon
            self.update()

    def set_text(self, text: str):
        if text != self._text:
            self._text = text or ""
            super().setText(self._text)
            self._align_left = bool(self._text)
            self.update()

    def set_theme(self, theme: dict):
        # Палитра собирается здесь, а не в paintEvent: во время
        # анимации сворачивания панель перерисовывается каждый кадр,
        # и полтора десятка кнопок не должны разбирать строки цветов
        # по десять раз за кадр.
        self._t = theme or {}
        self._pal = self._palette()
        self.update()

    def set_variant(self, variant: str):
        self._variant = variant
        self.update()

    def set_progress(self, value: float):
        """Плавное сворачивание: 1 — иконка и подпись, 0 — только иконка."""
        v = clamp01(value)
        if abs(v - self._progress) > 0.005:
            self._progress = v
            self.update()

    def set_text_size(self, size: float):
        self._text_size = float(size)
        self.update()

    @property
    def icon_size(self) -> int:
        return self._icon_size

    # ── Состояния ───────────────────────────────────────────────────────
    def enterEvent(self, event):
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        self._pressed = True
        self.update()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        self._pressed = False
        self.update()
        super().mouseReleaseEvent(event)

    # ── Отрисовка ───────────────────────────────────────────────────────
    def _palette(self):
        t = self._t
        return {
            "muted":   theme_color(t.get("text_muted"), F_MUTED),
            "dim":     theme_color(t.get("text_dim"), F_DIM),
            "main":    theme_color(t.get("text_main"), F_MAIN),
            "accent":  theme_color(t.get("accent_primary"), F_ACCENT),
            "danger":  theme_color(t.get("accent_danger"), F_DANGER),
            "raise":   theme_color(t.get("bg_raise"), F_RAISE),
            "hover":   theme_color(t.get("bg_hover"), F_HOVER),
            "active":  theme_color(t.get("bg_active"), F_ACTIVE),
            "border":  theme_color(t.get("border_soft"), F_BORDER_SOFT),
        }

    def paintEvent(self, event):
        pal = self._pal or self._palette()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)

        w, h = float(self.width()), float(self.height())
        rect = QRectF(0.5, 0.5, w - 1.0, h - 1.0)

        checked = self.isChecked()
        danger = self._variant == "danger"
        enabled = self.isEnabled()

        # ── Фон и граница ───────────────────────────────────────────────
        fill = None
        stroke = None

        if self._variant == "soft":
            fill = QColor(pal["raise"])
            stroke = QColor(pal["border"])
        elif danger:
            base = pal["danger"] if enabled else pal["dim"]
            if checked or self._hover:
                fill = tint(base, 0.20 if not self._pressed else 0.28)
            stroke = tint(base, 0.34 if not self._hover else 0.55)
        elif checked:
            fill = QColor(pal["active"])
        elif self._hover:
            fill = QColor(pal["hover"])

        if not enabled:
            fill = None if self._variant != "soft" else tint(pal["raise"], 0.6)

        if fill is not None:
            if self._pressed and not (self._variant == "soft"):
                fill = QColor(fill)
                fill.setAlpha(min(255, int(fill.alpha() * 1.6) + 12))
            p.setPen(Qt.NoPen)
            p.setBrush(fill)
            p.drawRoundedRect(rect, self._radius, self._radius)

        if stroke is not None:
            p.setPen(_pen(stroke, 1.0))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(rect, self._radius, self._radius)

        # ── Глиф ────────────────────────────────────────────────────────
        if danger:
            glyph = pal["danger"] if enabled else pal["dim"]
        elif checked or (self._hover and enabled):
            glyph = pal["accent"] if (checked or not self._accent) else pal["main"]
        elif not enabled:
            glyph = pal["dim"]
        else:
            glyph = pal["main"] if self._accent else pal["muted"]

        # Полоска-маркер активного пункта: держит «текущий раздел»
        # даже когда подпись скрыта (свёрнутый сайдбар).
        if self._indicator and checked:
            bar = QColor(pal["accent"])
            p.setPen(Qt.NoPen)
            p.setBrush(bar)
            p.drawRoundedRect(QRectF(0.5, h / 2.0 - 8.0, 2.5, 16.0), 1.25, 1.25)

        glyph_size = self._icon_size
        show_text = bool(self._text) and self._progress > 0.35
        if show_text and self._align_left:
            # Иконка слева, как в списке пунктов: при сворачивании
            # панели она съезжает к центру и не «прыгает» по вертикали.
            gx = min(12.0 + self._indent, max(0.0, (w - glyph_size) / 2.0))
        else:
            gx = max(0.0, (w - glyph_size) / 2.0)
        gy = max(0.0, (h - glyph_size) / 2.0)

        p.setOpacity(1.0 if enabled else 0.55)
        paint(p, self._name, gx, gy, int(glyph_size), glyph)

        # ── Подпись ─────────────────────────────────────────────────────
        if show_text:
            alpha = max(0.0, min(1.0, (self._progress - 0.45) / 0.35))
            if alpha > 0.01:
                font = QFont(self.font())
                font.setPointSizeF(self._text_size)
                if self._letter_spacing:
                    font.setLetterSpacing(QFont.AbsoluteSpacing,
                                          self._letter_spacing)
                font.setWeight(QFont.DemiBold)
                p.setFont(font)
                p.setOpacity(alpha * (1.0 if enabled else 0.55))

                if checked:
                    text_color = QColor(pal["accent"])
                elif danger:
                    text_color = QColor(pal["danger"])
                elif self._hover:
                    text_color = QColor(pal["main"])
                else:
                    text_color = QColor(pal["muted"])
                p.setPen(text_color)

                text_x = 12.0 + self._indent + glyph_size + 10.0
                box = QRectF(text_x, 0.0, max(0.0, w - text_x - 8.0), h)
                p.setClipRect(QRectF(0.0, 0.0, w, h))
                p.drawText(box, int(Qt.AlignVCenter | Qt.AlignLeft), self._text)

        p.end()

    def sizeHint(self) -> QSize:
        h = self.height() or self.minimumHeight() or 32
        w = self.width() or self.minimumWidth() or 120
        return QSize(w, h)
