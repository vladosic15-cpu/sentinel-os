"""Генератор иконки Sentinel OS (assets/sentinel.ico).

Зачем скрипт, а не картинка из редактора:
  • .ico — это набор кадров (16/20/24/32/48/64/128/256). Windows
    масштабирует грубо: одна 256-пиксельная картинка превращается
    в мыло в панели задач и в списке установленных программ;
  • знак рисуется тем же QPainter-ом и в той же сетке 24×24, что
    и глифы интерфейса (ui/widgets/icons.py), поэтому форма правится
    в одном месте и не требует перерисовки логотипа руками;
  • фирменные цвета (#38BDF8 → #A78BFA) берутся из палитры, а не
    подбираются на глаз.

Запуск:
    python tools/make_icon.py                      # собрать assets/sentinel.ico
    python tools/make_icon.py --variant radar      # выбрать знак
    python tools/make_icon.py --list               # список знаков
    python tools/make_icon.py --sheet DIR          # сравнить все знаки одним PNG
    python tools/make_icon.py --preview DIR        # предпросмотр одного знака
    python tools/make_icon.py --png                # плюс assets/sentinel.png

Сетка и цвета — как у набора иконок: координаты в квадрате 24×24,
поля ~3 px, скругления и окончания линий круглые.
"""
from __future__ import annotations

import argparse
import io
import os
import struct
import sys
from pathlib import Path

# Qt рисует без окна: генератору нужен только растр.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QBuffer, QByteArray, QPointF, QRectF, Qt   # noqa: E402
from PySide6.QtGui import (                                            # noqa: E402
    QColor, QFont, QFontDatabase, QFontMetricsF, QGuiApplication, QImage,
    QLinearGradient, QPainter, QPainterPath, QPainterPathStroker, QPen,
    QTransform,
)

from ui.widgets.icons import PULSE_POINTS                              # noqa: E402

# ── Фирменные цвета (не зависят от активной темы: это знак, не виджет) ──
ACCENT = "#38BDF8"     # accent_primary темы по умолчанию
SECOND = "#A78BFA"     # accent_purple
DARK   = "#0B0C0E"     # bg_dark — цвет вырезов и фона плитки
FONT   = ROOT / "assets" / "fonts" / "InterVariable.ttf"
FONT_FAMILY = ""       # заполняется _load_font(): имя семейства, не имя файла

GRID = 24.0            # система координат знака
SS = 4                 # во столько раз рисуем крупнее, прежде чем ужать
SIZES = (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)
DEFAULT_VARIANT = "pulse"

ICO_PATH = ROOT / "assets" / "sentinel.ico"
PNG_PATH = ROOT / "assets" / "sentinel.png"


# ══════════════════════════════════════════════════════════════════════
#  Общие фигуры
# ══════════════════════════════════════════════════════════════════════
def shield_path() -> QPainterPath:
    """Силуэт щита: те же числа, что в глифе «shield» набора иконок."""
    path = QPainterPath()
    path.moveTo(QPointF(12.0, 3.4))
    path.lineTo(QPointF(19.4, 6.4))
    path.lineTo(QPointF(19.4, 11.4))
    path.cubicTo(QPointF(19.4, 16.4), QPointF(16.2, 19.4), QPointF(12.0, 20.8))
    path.cubicTo(QPointF(7.8, 19.4), QPointF(4.6, 16.4), QPointF(4.6, 11.4))
    path.lineTo(QPointF(4.6, 6.4))
    path.closeSubpath()
    return path


def _fit(path: QPainterPath, k: float) -> QPainterPath:
    """Копия пути, сжатая к центру сетки в k раз."""
    t = QTransform()
    t.translate(GRID / 2.0, GRID / 2.0)
    t.scale(k, k)
    t.translate(-GRID / 2.0, -GRID / 2.0)
    return t.map(path)


def _stroke(path: QPainterPath, width: float) -> QPainterPath:
    """Обводка как залитая форма: контур нужен градиентом, а перо
    градиент не принимает."""
    s = QPainterPathStroker()
    s.setWidth(width)
    s.setCapStyle(Qt.RoundCap)
    s.setJoinStyle(Qt.RoundJoin)
    return s.createStroke(path)


def _diamond(r: float) -> QPainterPath:
    """Ромб-ядро знака: повёрнутый на 45° квадрат."""
    path = QPainterPath()
    c = GRID / 2.0
    path.moveTo(QPointF(c, c - r))
    path.lineTo(QPointF(c + r, c))
    path.lineTo(QPointF(c, c + r))
    path.lineTo(QPointF(c - r, c))
    path.closeSubpath()
    return path


def _gradient() -> QLinearGradient:
    """Фирменный переход: по диагонали, как в интерфейсном знаке."""
    g = QLinearGradient(3.0, 2.4, 21.0, 21.6)
    g.setColorAt(0.0, QColor(ACCENT))
    g.setColorAt(1.0, QColor(SECOND))
    return g


def _no_pen(p: QPainter):
    p.setPen(Qt.NoPen)


def _ink(p: QPainter, w: float, alpha: int = 255):
    """Перо цвета выреза: линии знака на градиентной плитке."""
    c = QColor(DARK)
    c.setAlpha(alpha)
    p.setPen(QPen(c, w, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)


def _blob(p: QPainter, x, y, w, h, r=None, alpha: int = 255):
    """Залитая фигура цвета выреза."""
    c = QColor(DARK)
    c.setAlpha(alpha)
    _no_pen(p)
    p.setBrush(c)
    rr = w / 2.0 if r is None else r
    p.drawRoundedRect(QRectF(x, y, w, h), rr, rr)


# ══════════════════════════════════════════════════════════════════════
#  Знаки (рисуются в сетке 24×24 поверх плитки цветом выреза)
# ══════════════════════════════════════════════════════════════════════
def g_shield(p: QPainter, side: int):
    _blob_path(p, _fit(shield_path(), 0.62 if side >= 32 else 0.70))


def g_radar(p: QPainter, side: int):
    """Луч радара: круг обзора, развёртка и отметка цели."""
    _ink(p, 1.7)
    p.drawEllipse(QPointF(12.0, 12.0), 7.8, 7.8)

    sweep = QPainterPath()
    sweep.moveTo(QPointF(12.0, 12.0))
    sweep.arcTo(QRectF(4.2, 4.2, 15.6, 15.6), 58.0, 56.0)
    sweep.closeSubpath()
    _blob_path(p, sweep, alpha=175)

    _blob(p, 0, 0, 0, 0)                       # сброс кисти после пути
    p.setBrush(QColor(DARK))
    p.drawEllipse(QPointF(16.4, 8.0), 1.35, 1.35)


def g_pulse(p: QPainter, side: int):
    """Пульс: линия кардиограммы. Форма — общая с интерфейсом
    (icons.PULSE_POINTS), поэтому иконка и логотип совпадают."""
    _ink(p, 2.1 if side < 32 else 1.9)
    p.drawPolyline([QPointF(x, y) for x, y in PULSE_POINTS])


def g_gauge(p: QPainter, side: int):
    """Стрелка прибора: шкала и указатель."""
    _ink(p, 1.7)
    p.drawArc(QRectF(3.6, 5.4, 16.8, 16.8), 180 * 16, -180 * 16)
    _ink(p, 1.5, alpha=150)
    p.drawLine(QPointF(4.0, 12.0), QPointF(6.4, 12.0))
    p.drawLine(QPointF(17.6, 12.0), QPointF(20.0, 12.0))

    _ink(p, 1.9)
    p.drawLine(QPointF(12.0, 13.8), QPointF(16.2, 9.0))
    _blob(p, 10.0, 11.8, 4.0, 4.0, alpha=255)


def g_grid(p: QPainter, side: int):
    """Матрица экранов: четыре панели, одна — активная."""
    _blob(p, 3.6, 4.6, 7.4, 6.4, 1.4)
    _blob(p, 13.0, 4.6, 7.4, 6.4, 1.4, alpha=140)
    _blob(p, 3.6, 13.0, 7.4, 6.4, 1.4, alpha=140)
    _blob(p, 13.0, 13.0, 7.4, 6.4, 1.4, alpha=140)


def g_bars(p: QPainter, side: int):
    """Столбцы метрик: три замера, последний — рост."""
    _blob(p, 4.4, 12.6, 3.6, 7.0, 1.4, alpha=140)
    _blob(p, 10.2, 9.0, 3.6, 10.6, 1.4, alpha=190)
    _blob(p, 16.0, 4.6, 3.6, 15.0, 1.4)


def g_prompt(p: QPainter, side: int):
    """Командный центр: приглашение командной строки."""
    _ink(p, 2.0)
    p.drawPolyline([QPointF(6.4, 7.4), QPointF(11.2, 12.0), QPointF(6.4, 16.6)])
    p.drawLine(QPointF(13.4, 16.6), QPointF(18.0, 16.6))


def g_mono(p: QPainter, side: int):
    """Монограмма «S» фирменным шрифтом."""
    f = QFont(FONT_FAMILY or "Inter")
    f.setPixelSize(17.6)
    f.setWeight(QFont.Weight.Bold)
    fm = QFontMetricsF(f)
    w = fm.horizontalAdvance("S")
    # Текст рисуется пером, а не кистью: без этого он просто не появляется.
    p.setPen(QColor(DARK))
    p.setFont(f)
    p.drawText(QPointF(12.0 - w / 2.0, 12.0 + fm.capHeight() / 2.0 - 0.4), "S")


def g_eye(p: QPainter, side: int):
    """Дозор: контур глаза и зрачок."""
    path = QPainterPath()
    path.moveTo(QPointF(3.2, 12.0))
    path.cubicTo(QPointF(7.0, 5.6), QPointF(17.0, 5.6), QPointF(20.8, 12.0))
    path.cubicTo(QPointF(17.0, 18.4), QPointF(7.0, 18.4), QPointF(3.2, 12.0))
    _ink(p, 1.7)
    p.drawPath(path)
    _blob(p, 9.0, 9.0, 6.0, 6.0, alpha=255)


def g_beacon(p: QPainter, side: int):
    """Маяк: башня с фонарём и два луча. Дозорный без щита."""
    _ink(p, 1.6)
    p.drawPolyline([QPointF(8.6, 6.4), QPointF(5.6, 3.6)])
    p.drawPolyline([QPointF(15.4, 6.4), QPointF(18.4, 3.6)])
    _blob(p, 9.6, 6.2, 4.8, 3.2, 1.0)

    tower = QPainterPath()
    tower.moveTo(QPointF(9.8, 10.6))
    tower.lineTo(QPointF(14.2, 10.6))
    tower.lineTo(QPointF(15.6, 17.6))
    tower.lineTo(QPointF(8.4, 17.6))
    tower.closeSubpath()
    _blob_path(p, tower)
    _blob(p, 6.4, 18.4, 11.2, 2.2, 1.1)


def g_waves(p: QPainter, side: int):
    """Сигнал: точка и две расходящиеся дуги. Телеметрия пришла."""
    _blob(p, 9.9, 14.6, 4.2, 4.2)
    _ink(p, 1.9)
    for r in (5.4, 9.2):
        path = QPainterPath()
        path.arcMoveTo(QRectF(12.0 - r, 16.7 - r, r * 2, r * 2), 152.0)
        path.arcTo(QRectF(12.0 - r, 16.7 - r, r * 2, r * 2), 152.0, -124.0)
        p.drawPath(path)


def g_core(p: QPainter, side: int):
    """Ядро: две орбиты и центр. Метрики собираются вокруг центра."""
    _ink(p, 1.6)
    p.drawEllipse(QPointF(12.0, 12.0), 7.6, 7.6)
    _ink(p, 1.4, alpha=150)
    p.drawEllipse(QPointF(12.0, 12.0), 4.4, 4.4)
    _blob(p, 9.9, 9.9, 4.2, 4.2, alpha=255)
    p.setBrush(QColor(DARK))
    p.drawEllipse(QPointF(12.0, 4.4), 1.4, 1.4)


def _blob_path(p: QPainter, path: QPainterPath, alpha: int = 255):
    c = QColor(DARK)
    c.setAlpha(alpha)
    _no_pen(p)
    p.setBrush(c)
    p.drawPath(path)


GLYPHS = {
    "radar": g_radar,
    "pulse": g_pulse,
    "gauge": g_gauge,
    "grid": g_grid,
    "bars": g_bars,
    "prompt": g_prompt,
    "eye": g_eye,
    "waves": g_waves,
    "beacon": g_beacon,
    "core": g_core,
    "mono": g_mono,
    "shield": g_shield,
}
ORDER = ("radar", "pulse", "gauge", "grid", "bars", "prompt",
         "eye", "waves", "beacon", "core", "mono", "shield")


# ══════════════════════════════════════════════════════════════════════
#  Варианты знака
# ══════════════════════════════════════════════════════════════════════
def _tile(glyph):
    """Знак на фирменной плитке: так выглядят иконки Windows 11."""
    def draw(p: QPainter, side: int):
        _no_pen(p)
        p.setBrush(_gradient())
        p.drawRoundedRect(QRectF(1.4, 1.4, 21.2, 21.2), 5.4, 5.4)
        glyph(p, side)
    return draw


def _bare(glyph):
    """Знак без плитки: прозрачный фон, заливка градиентом."""
    def draw(p: QPainter, side: int):
        _no_pen(p)
        p.setBrush(_gradient())
        p.drawPath(_fit(shield_path(), 0.98))
        _ink(p, 1.9)
        glyph(p, side)
    return draw


def draw_shield(p: QPainter, side: int):
    """Щит залит градиентом, внутри — галочка цветом фона."""
    _no_pen(p)
    p.setBrush(_gradient())
    p.drawPath(_fit(shield_path(), 0.98))
    if side < 20:
        return
    _ink(p, 1.9)
    p.drawPolyline([QPointF(8.4, 12.0), QPointF(11.1, 14.8), QPointF(15.4, 9.4)])


def draw_line(p: QPainter, side: int):
    """Контурный щит приложения: тонкая линия, второй контур, ядро."""
    outer = _fit(shield_path(), 0.96)
    w = 1.5 if side >= 32 else 1.9

    fill = QColor(ACCENT)
    fill.setAlpha(34)
    _no_pen(p)
    p.setBrush(fill)
    p.drawPath(outer)

    p.setBrush(_gradient())
    p.drawPath(_stroke(outer, w))

    if side >= 24:
        line = QColor(ACCENT)
        line.setAlpha(96)
        p.setBrush(line)
        p.drawPath(_stroke(_fit(outer, 0.66), w * 0.85))

        core = QColor(ACCENT)
        core.setAlpha(240)
        p.setBrush(core)
        p.drawPath(_diamond(2.2 if side >= 32 else 2.6))


VARIANTS = {name: _tile(glyph) for name, glyph in GLYPHS.items()}
VARIANTS["shield-solid"] = draw_shield
VARIANTS["shield-line"] = draw_line


# ══════════════════════════════════════════════════════════════════════
#  Отрисовка
# ══════════════════════════════════════════════════════════════════════
def _load_font():
    """Фирменный шрифт: имя семейства в файле — «Inter Variable»,
    а не «Inter», поэтому спрашиваем у Qt, а не угадываем."""
    global FONT_FAMILY
    if not FONT.exists():
        return
    fid = QFontDatabase.addApplicationFont(str(FONT))
    families = QFontDatabase.applicationFontFamilies(fid) if fid >= 0 else []
    FONT_FAMILY = families[0] if families else "Inter"


def render(variant: str, size: int) -> QImage:
    """Кадр знака заданного размера, с прозрачным фоном."""
    img = QImage(size * SS, size * SS, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)

    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)
    p.setRenderHint(QPainter.TextAntialiasing, True)
    p.scale((size * SS) / GRID, (size * SS) / GRID)
    VARIANTS[variant](p, size)
    p.end()

    # Ужимаем последовательно вдвое: каждое деление — честное усреднение
    # 2×2, поэтому тонкие линии не «выпадают» отдельными пикселями.
    while img.width() > size * 2:
        img = img.scaled(img.width() // 2, img.height() // 2,
                         Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    return img.scaled(size, size, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)


def _save(img: QImage, path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    if not img.save(str(path), "PNG"):
        raise SystemExit(f"не удалось записать {path}")


def _pil(variant: str, size: int):
    """Кадр как картинка Pillow: .ico и контактный лист собирает она."""
    from PIL import Image

    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QBuffer.WriteOnly)
    render(variant, size).save(buf, "PNG")
    buf.close()
    return Image.open(io.BytesIO(bytes(ba))).convert("RGBA")


def _dib(img) -> bytes:
    """Кадр в формате DIB (BITMAPINFOHEADER + пиксели + AND-маска).

    Мелкие кадры Windows ждёт именно в этом виде: PNG он понимает
    только от 128 px, а часть инструментов (в том числе сборщик
    установщика) — вообще только DIB.
    """
    w, h = img.size
    px = img.load()

    rows = []
    for y in range(h - 1, -1, -1):          # DIB хранится снизу вверх
        row = bytearray()
        for x in range(w):
            r, g, b, a = px[x, y]
            row += bytes((b, g, r, a))       # BGRA
        rows.append(bytes(row))
    xor = b"".join(rows)

    # AND-маска: 1 бит на пиксель, строка выровнена по 4 байта.
    # При 32 битах с альфой она не используется, но должна быть.
    and_mask = bytes(((w + 31) // 32) * 4) * h

    header = struct.pack("<IiiHHIIiiII", 40, w, h * 2, 1, 32, 0,
                         len(xor), 0, 0, 0, 0)
    return header + xor + and_mask


def _ico_bytes(payloads) -> bytes:
    """Контейнер .ico: заголовок, оглавление и сами кадры."""
    count = len(payloads)
    offset = 6 + 16 * count

    entries, body = b"", b""
    for size, data in payloads:
        side = 0 if size >= 256 else size     # в ico 256 пишется как 0
        entries += struct.pack("<BBBBHHII", side, side, 0, 0, 1, 32,
                               len(data), offset)
        offset += len(data)
        body += data

    return struct.pack("<HHH", 0, 1, count) + entries + body


def build_ico(variant: str, path: Path, sizes=SIZES):
    """Набор кадров в один .ico.

    Крупные кадры кладём PNG (так делает и Windows, и редакторы иконок),
    мелкие — DIB: на них PNG понимают не все инструменты.
    """
    payloads = []
    for size in sizes:
        img = _pil(variant, size)
        if size >= 96:
            ba = QByteArray()
            buf = QBuffer(ba)
            buf.open(QBuffer.WriteOnly)
            render(variant, size).save(buf, "PNG")
            buf.close()
            payloads.append((size, bytes(ba)))
        else:
            payloads.append((size, _dib(img)))

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_ico_bytes(payloads))

    print(f"готово: {path} — {len(sizes)} кадров "
          f"({', '.join(str(s) for s in sizes)}), знак «{variant}»")


def build_preview(variant: str, out: Path):
    """Как один знак выглядит на тёмном и светлом фоне, в разных размерах."""
    from PIL import Image

    out.mkdir(parents=True, exist_ok=True)
    sheet_path = out / f"preview_{variant}.png"
    row_sizes = (128, 64, 48, 32, 24, 16)

    pad, gap, height = 16, 22, 128
    width = pad * 2 + sum(row_sizes) + gap * (len(row_sizes) - 1)
    sheet = Image.new("RGBA", (width, pad * 2 + height * 2 + gap),
                      (20, 22, 28, 255))

    for row, bg in enumerate(((20, 22, 28, 255), (244, 246, 250, 255))):
        y0 = pad + row * (height + gap)
        sheet.paste(Image.new("RGBA", (width, height), bg), (0, y0))
        x = pad
        for size in row_sizes:
            sheet.alpha_composite(_pil(variant, size), (x, y0 + (height - size) // 2))
            x += size + gap

    sheet.convert("RGB").save(str(sheet_path))
    print(f"предпросмотр: {sheet_path}")


def build_sheet(out: Path, names=None, sizes=(128, 48, 16)):
    """Один PNG со всеми знаками: сравнить варианты в один взгляд."""
    from PIL import Image

    out.mkdir(parents=True, exist_ok=True)
    sheet_path = out / "sheet_all.png"
    names = list(names or ORDER)

    pad, gap = 14, 26
    width = pad * 2 + sum(sizes) + gap * (len(sizes) - 1)
    height = pad * 2 + len(names) * 128 + gap * (len(names) - 1)
    sheet = Image.new("RGBA", (width, height), (20, 22, 28, 255))

    for row, name in enumerate(names):
        y0 = pad + row * (128 + gap)
        if row % 2:
            sheet.paste(Image.new("RGBA", (width, 128), (26, 29, 36, 255)), (0, y0))
        x = pad
        for size in sizes:
            sheet.alpha_composite(_pil(name, size), (x, y0 + (128 - size) // 2))
            x += size + gap

    sheet.convert("RGB").save(str(sheet_path))
    print(f"лист сравнения: {sheet_path} — {len(names)} знаков, "
          f"столбцы {', '.join(str(s) for s in sizes)} px")


# ══════════════════════════════════════════════════════════════════════
def main():
    ap = argparse.ArgumentParser(description="Иконка Sentinel OS")
    ap.add_argument("--variant", default=DEFAULT_VARIANT,
                    help=f"знак (по умолчанию {DEFAULT_VARIANT}); --list покажет все")
    ap.add_argument("--list", action="store_true", help="список знаков и выход")
    ap.add_argument("--preview", metavar="DIR", help="предпросмотр одного знака в DIR")
    ap.add_argument("--sheet", metavar="DIR", help="лист сравнения всех знаков в DIR")
    ap.add_argument("--png", action="store_true",
                    help="дополнительно сохранить assets/sentinel.png (256 px)")
    args = ap.parse_args()

    if args.list:
        print("знаки:", ", ".join(sorted(VARIANTS)))
        return

    QGuiApplication(sys.argv[:1])
    _load_font()

    if args.variant not in VARIANTS:
        raise SystemExit(f"нет знака «{args.variant}»; есть: {', '.join(sorted(VARIANTS))}")

    if args.sheet:
        build_sheet(Path(args.sheet))
        return

    if args.preview:
        build_preview(args.variant, Path(args.preview))
        return

    build_ico(args.variant, ICO_PATH)
    if args.png:
        _save(render(args.variant, 256), PNG_PATH)
        print(f"готово: {PNG_PATH} — 256 px")


if __name__ == "__main__":
    main()
