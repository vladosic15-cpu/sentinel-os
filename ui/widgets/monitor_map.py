"""
Карта мониторов на QPainter.
Поддерживает:
  • клик ЛКМ → сигнал monitor_selected(idx)
  • клик ПКМ → сигнал mode_cycled(idx) — пролистать Авто → Тёмный → Яркий
  • колесо   → сигнал shade_delta(float) — изменить яркость на +/- 0.05

Высота виджета не фиксирована: она рассчитывается из пропорций виртуального
стола и текущей ширины (heightForWidth), с зажимом в MIN_HEIGHT..MAX_HEIGHT.
Так карта перестаёт растягиваться на всю страницу и внутри неё не остаётся
полос пустоты над и под прямоугольниками мониторов.
"""
from PySide6.QtCore import Qt, Signal, QRectF, QPointF, QSize
from PySide6.QtGui import (
    QPainter, QColor, QPen, QPainterPath,
)
from PySide6.QtWidgets import QWidget, QSizePolicy

from ui.theme import fonts
from ui.theme.themes import (
    color as theme_color, mix as theme_mix, tint as theme_tint,
)


MON_MODE_AUTO = 0
MON_MODE_DARK = 1
MON_MODE_LIT  = 2

# Внутренний отступ карты и границы её высоты
PAD        = 8
MIN_HEIGHT = 220
MAX_HEIGHT = 560


class MonitorMap(QWidget):
    monitor_selected = Signal(int)
    mode_cycled      = Signal(int)
    shade_delta      = Signal(float)

    def __init__(self, parent=None, theme=None):
        super().__init__(parent)

        policy = QSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

        self.setMinimumHeight(MIN_HEIGHT)
        self.setMaximumHeight(MAX_HEIGHT)
        self.setMouseTracking(True)

        self._monitors = []
        self._rects = []       # [((x1,y1,x2,y2), mon), ...]
        self._selected_idx = 0
        self._mouse_idx = 0
        self._custom_modes = {}
        self._shade_level = 0.8
        self._shade_enabled = False
        self._theme = theme or {}
        self._should_shade_fn = None    # callable(idx)->bool

    def _light(self) -> bool:
        """Светлая ли тема.

        В светлой теме нельзя опираться на тёмные хардкод-заливки
        (тёмно-фиолетовый «режим затемнения», чёрная полупрозрачная
        плёнка поверх монитора) — на белом фоне они выглядят дырами.
        Здесь читается тот же ключ is_light, что и в themes.py, чтобы
        источник правды был один.
        """
        return str(self._theme.get("is_light", "0")) == "1"

    # ── Настройка ───────────────────────────────────────────────────────
    def set_monitors(self, monitors):
        self._monitors = monitors or []
        self.updateGeometry()
        self.update()

    def set_theme(self, theme: dict):
        self._theme = theme
        self.update()

    def set_state(self, selected_idx, mouse_idx, custom_modes, shade_level, shade_enabled):
        self._selected_idx = selected_idx
        self._mouse_idx = mouse_idx
        self._custom_modes = dict(custom_modes or {})
        self._shade_level = float(shade_level)
        self._shade_enabled = bool(shade_enabled)
        self.update()

    def set_should_shade(self, fn):
        """callable(idx)->bool — функция, определяющая, затемнён ли монитор."""
        self._should_shade_fn = fn
        self.update()

    def _is_shaded(self, idx) -> bool:
        if not self._shade_enabled:
            return False
        mode = self._custom_modes.get(idx, MON_MODE_AUTO)
        if mode == MON_MODE_DARK:
            return True
        if mode == MON_MODE_LIT:
            return False
        if self._should_shade_fn:
            return self._should_shade_fn(idx)
        return idx != self._mouse_idx

    # ── Размеры ─────────────────────────────────────────────────────────
    def _desktop_ratio(self) -> float:
        """Отношение высоты виртуального стола к его ширине."""
        if not self._monitors:
            return 0.5625          # 16:9, пока мониторы не пришли
        min_x = min(m["x"] for m in self._monitors)
        max_x = max(m["x"] + m["w"] for m in self._monitors)
        min_y = min(m["y"] for m in self._monitors)
        max_y = max(m["y"] + m["h"] for m in self._monitors)
        total_w = max(1, max_x - min_x)
        total_h = max(1, max_y - min_y)
        return total_h / total_w

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        """Высота = пропорции стола под заданную ширину, зажатая в границы.

        Верхняя граница ещё и не даёт карте распирать раскладку: если
        окно ниже, чем хочет карта, она отдаёт место нижней панели.
        """
        avail_w = max(1, width - PAD * 2)
        needed = int(avail_w * self._desktop_ratio()) + PAD * 2

        limit = MAX_HEIGHT
        # Смотрим не на родительскую рамку (её высота сама выводится из карты —
        # вышел бы замкнутый круг), а на страницу, внутри которой всё лежит.
        win = self.window()
        if win is not None and win.height() > 1:
            # оставляем место заголовку, панели управления и нижней панели
            limit = min(limit, max(MIN_HEIGHT, win.height() - 260))

        return max(MIN_HEIGHT, min(limit, needed))

    def sizeHint(self):
        w = self.width() if self.width() > 1 else 640
        return QSize(w, self.heightForWidth(w))

    def minimumSizeHint(self):
        return QSize(320, MIN_HEIGHT)

    # ── Отрисовка ───────────────────────────────────────────────────────
    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)

        t = self._theme
        # Все цвета — из словаря темы и только через color()/mix()/tint():
        # часть ключей задана строкой rgba(...), и QColor(...) съел бы
        # альфу, превратив микрограницу в сплошную белую линию.
        border       = theme_color(t.get("border"),       "#2A2D34")
        border_soft  = theme_color(t.get("border_soft"),  "#20232A")
        accent_prim  = theme_color(t.get("accent_primary"), "#38BDF8")
        accent_sec   = theme_color(t.get("accent_second"),  "#22C55E")
        accent_purple= theme_color(t.get("accent_purple"),  "#A78BFA")
        accent_warn  = theme_color(t.get("accent_warn"),    "#F59E0B")
        text_main    = theme_color(t.get("text_main"),      "#EDEEF0")
        text_muted   = theme_color(t.get("text_muted"),     "#9BA1AB")
        bg_card      = theme_color(t.get("bg_card"),        "#14161A")
        bg_active    = theme_color(t.get("bg_active"),      "#1C2431")
        light        = self._light()

        # Фон не заливаем: виджет лежит внутри карточки страницы,
        # у которой уже есть свой цвет. Собственная заливка на всю
        # площадь рисовала широкое пустое поле вокруг мониторов —
        # казалось, что места много, а используется треть.
        # Вместо неё — пунктирная рамка по границам блока мониторов:
        # она отмечает «виртуальный стол» того же размера, что и мониторы.

        if not self._monitors:
            p.setPen(text_muted)
            p.drawText(self.rect(), Qt.AlignCenter, "Мониторы не обнаружены")
            p.end()
            return

        # Границы виртуального стола
        min_x = min(m["x"] for m in self._monitors)
        max_x = max(m["x"] + m["w"] for m in self._monitors)
        min_y = min(m["y"] for m in self._monitors)
        max_y = max(m["y"] + m["h"] for m in self._monitors)
        total_w = max(1, max_x - min_x)
        total_h = max(1, max_y - min_y)

        # Масштаб считаем ДО рамки: она идёт точно по краям блока.
        pad = PAD + 8
        avail_w = max(1, self.width() - pad * 2)
        avail_h = max(1, self.height() - pad * 2)
        # Масштаб вписывает блок в виджет целиком: если блок не влезает,
        # он ужимается, а не обрезается по краям.
        scale = min(avail_w / total_w, avail_h / total_h)

        box_w = total_w * scale
        box_h = total_h * scale
        off_x = (self.width() - box_w) / 2
        off_y = (self.height() - box_h) / 2

        # Рамка виртуального стола с подписью: отмечает область,
        # внутри которой расставлены мониторы.
        desk = QRectF(off_x - 6, off_y - 6, box_w + 12, box_h + 12)
        desk_path = QPainterPath()
        desk_path.addRoundedRect(desk, 10, 10)
        p.setPen(QPen(border_soft, 1, Qt.DashLine))
        p.setBrush(Qt.NoBrush)
        p.drawPath(desk_path)

        # Сетка — только под самими мониторами, а не по границам всего
        # виртуального стола. Иначе пустые углы (например, когда один
        # монитор стоит над другим) заливались сеткой и выглядели
        # раздутым полем.
        grid_pen = QPen(border_soft, 1)
        p.setPen(grid_pen)
        for m in self._monitors:
            mx = off_x + (m["x"] - min_x) * scale
            my = off_y + (m["y"] - min_y) * scale
            mw = m["w"] * scale
            mh = m["h"] * scale
            p.setClipRect(QRectF(mx, my, mw, mh))
            for x in range(int(mx), int(mx + mw) + 1, 32):
                p.drawLine(x, int(my), x, int(my + mh))
            for y in range(int(my), int(my + mh) + 1, 32):
                p.drawLine(int(mx), y, int(mx + mw), y)
        p.setClipping(False)

        self._rects = []

        for idx, m in enumerate(self._monitors):
            rx = off_x + (m["x"] - min_x) * scale
            ry = off_y + (m["y"] - min_y) * scale
            rw = m["w"] * scale
            rh = m["h"] * scale

            rect = QRectF(rx, ry, rw, rh)
            self._rects.append((rect, m))

            is_primary = idx == self._selected_idx
            is_mouse = idx == self._mouse_idx
            mode = self._custom_modes.get(idx, MON_MODE_AUTO)
            is_shaded = self._is_shaded(idx)

            # Цвета в зависимости от режима. Оттенки режимов
            # подмешиваются к фону карточки (mix) или берутся акцентом
            # с заданной альфой (tint) — тёмных хардкод-заливок больше
            # нет, поэтому на светлой теме прямоугольник не выглядит
            # провалом, а на тёмной не выпадает из палитры.
            if mode == MON_MODE_DARK:
                fill = (theme_tint(accent_purple, 0.14) if light
                        else theme_mix(bg_card, accent_purple, 0.24))
                outline = accent_purple
            elif mode == MON_MODE_LIT:
                fill = (theme_tint(accent_sec, 0.14) if light
                        else theme_mix(bg_card, accent_sec, 0.20))
                outline = accent_sec
            else:
                fill = bg_active if is_primary else bg_card
                if is_mouse:
                    outline = accent_sec
                elif is_primary:
                    outline = accent_prim
                else:
                    outline = border

            pen = QPen(outline, 2 if (is_primary or is_mouse) else 1)
            p.setPen(pen)
            p.setBrush(fill)

            path = QPainterPath()
            path.addRoundedRect(rect, 8, 8)
            p.drawPath(path)

            # Если затемнён — полупрозрачная плёнка поверх. Оттенок
            # берётся из темы: в тёмной это shadow, в светлой — цвет
            # приглушённого текста (чёрная плёнка на белом выглядела
            # не затемнением, а вырезанным окном).
            if is_shaded:
                film = (theme_color(t.get("text_muted"), "#9BA1AB") if light
                        else theme_color(t.get("shadow"), "rgba(0, 0, 0, 0.5)"))
                film = QColor(film)
                peak = film.alpha() or 255
                film.setAlpha(int(peak * (0.60 if light else 0.72)
                                  * self._shade_level))
                p.setBrush(film)
                p.setPen(Qt.NoPen)
                p.drawPath(path)

            # Подписи прячем в слишком низком прямоугольнике: иначе
            # строки наезжают друг на друга при сжатой карте.
            if rh < 46:
                continue

            # Название сверху. Шрифты — из шкалы fonts.py (px), а не
            # из системных семейств с размером в пунктах: иначе подписи
            # на карте жили бы в другом масштабе, чем весь интерфейс.
            font_title = fonts.font("caption", weight_value=600)
            p.setFont(font_title)
            p.setPen(text_main)
            name_rect = QRectF(rx + 4, ry + 4, rw - 8, 18)
            p.drawText(name_rect, Qt.AlignCenter,
                       f"#{idx + 1} · {m['friendly_name']}")

            # Разрешение + Гц
            font_small = fonts.font("code-small")
            p.setFont(font_small)
            p.setPen(accent_prim)
            spec_rect = QRectF(rx + 4, ry + rh / 2 - 9, rw - 8, 18)
            p.drawText(spec_rect, Qt.AlignCenter,
                       f"{m['w']}×{m['h']} @ {m['hz']} Гц")

            # Статус снизу.
            # Сначала — фактическое состояние (затемнён или нет),
            # потому что именно это важно видеть с первого взгляда.
            # Режим монитора показывается припиской в скобках.
            if rh < 70:
                continue

            # На затемнённом прямоугольнике статус читается только
            # светлым: в тёмной теме плёнка уводит фон в черноту,
            # в светлой — в тёмно-серый. Поэтому цвет текста берётся
            # от типа темы, а не из палитры.
            if is_shaded:
                role_pen = (theme_color(t.get("text_on_accent"), "#FFFFFF")
                            if light else accent_warn)
            else:
                role_pen = None

            font_role = fonts.font("caption", weight_value=600)
            p.setFont(font_role)

            mode_note = ""
            if mode == MON_MODE_DARK:
                mode_note = " · всегда тёмный"
            elif mode == MON_MODE_LIT:
                mode_note = " · всегда яркий"

            # Три состояния света разведены по ПЕРВОМУ слову, а не по хвосту.
            # Тексты короткие: в прямоугольник при плотной раскладке
            # длинная строка не влезает и рвётся по краям.
            if is_shaded:
                role_text = f"ЗАТЕМНЁН {int(self._shade_level*100)}%{mode_note}"
                role_color = role_pen
            elif mode == MON_MODE_DARK:
                role_text = "НЕ ЗАТЕМНЯЕТСЯ"
                role_color = text_muted
            elif mode == MON_MODE_LIT:
                role_text = "ВСЕГДА ЯРКИЙ"
                role_color = accent_sec
            elif is_mouse:
                role_text = "КУРСОР ЗДЕСЬ"
                role_color = accent_sec
            elif is_primary:
                role_text = "ВЫБРАН"
                role_color = accent_prim
            else:
                role_text = "ПРОСВЕТЛЁН"
                role_color = text_muted

            # Шрифт статуса подгоняем по ширине: если строка не влезает,
            # уменьшаем кегль, а не даём слову оборваться по краю.
            # Шаг — 1 px: в пунктах градации крупнее, и подпись
            # «прыгала» на весь размер вниз.
            size = font_role.pixelSize()
            p.setFont(font_role)
            avail = rw - 8
            while size > 8 and \
                    p.fontMetrics().horizontalAdvance(role_text) > avail:
                size -= 1
                font_role.setPixelSize(size)
                p.setFont(font_role)

            p.setPen(role_color)
            role_rect = QRectF(rx + 4, ry + rh - 22, rw - 8, 18)
            p.drawText(role_rect, Qt.AlignCenter, role_text)

        p.end()

    # ── Мышь ────────────────────────────────────────────────────────────
    def _hit(self, pos) -> int:
        # Ищем с конца: при плотной раскладке прямоугольники могут
        # перекрываться, и верхним визуально оказывается последний
        # нарисованный — клик должен уходить именно в него.
        for idx in range(len(self._rects) - 1, -1, -1):
            rect, _mon = self._rects[idx]
            if rect.contains(QPointF(pos)):
                return idx
        return -1

    def mousePressEvent(self, e):
        idx = self._hit(e.position())
        if idx < 0:
            return
        if e.button() == Qt.LeftButton:
            self.monitor_selected.emit(idx)
        elif e.button() == Qt.RightButton:
            self.mode_cycled.emit(idx)
        e.accept()

    def contextMenuEvent(self, e):
        # Свой контекст-меню не нужен, но событие нельзя отдавать
        # родителю: иначе ПКМ уходила мимо карты и режим не переключался.
        e.accept()

    def wheelEvent(self, e):
        delta = 0.05 if e.angleDelta().y() > 0 else -0.05
        self.shade_delta.emit(delta)
