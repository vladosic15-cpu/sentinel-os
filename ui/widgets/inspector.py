"""
Контекстный инспектор — панель 300 px справа.

Что это и зачем:
Широкие страницы на 1920 px оставляли справа полосу пустоты, а всё
полезное (пояснения, счётчики, подробности выбранного элемента) ютилось
внутри страницы. Инспектор забирает эту полосу под контекст: у каждого
раздела там своё содержимое — то, что относится к текущему экрану,
но не заслуживает места в основном потоке.

На этапе 2 реализованы КОНТЕЙНЕР и API наполнения: шапка с названием
раздела, прокручиваемая область и методы добавления секций, строк
«подпись — значение» и пояснений. Наполнение по разделам — этап 3;
ему нужны ровно эти методы, поэтому API объявлено здесь и сразу
задокументировано.

Строка значения — табличные цифры (tnum): счётчики в инспекторе
меняются из кода, и без tabular строка дрожит по ширине (см.
ui/widgets/typography.py).

Публичное API:
    set_section(title, hint)   — новый раздел: шапка + пустое тело
    clear()                    — очистить тело
    add_section(title)         — капсовый подзаголовок группы
    add_row(key, value, unit)  — строка «подпись — значение»
    update_row(key, value)     — обновить значение существующей строки
    add_note(text)             — пояснение приглушённым цветом
    add_widget(widget)         — произвольный виджет (для этапа 3)
    set_rows(rows)             — пачка строк одним вызовом
    apply_theme(theme)
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QScrollArea, QVBoxLayout, QWidget,
)

from ui.theme import qss
from ui.widgets.icons import IconLabel
from ui.widgets.typography import TextLabel, tone_color


class Inspector(QWidget):
    """Правая панель контекста."""

    def __init__(self, parent=None, theme=None, width: int | None = None):
        super().__init__(parent)
        self.setObjectName("Inspector")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFixedWidth(int(width or qss.INSPECTOR_W))

        self._theme = theme or {}
        self._rows: dict = {}
        self._section = ""

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # ── Шапка ────────────────────────────────────────────────────────
        self.head = QWidget(self)
        self.head.setObjectName("InspectorHead")
        self.head.setAttribute(Qt.WA_StyledBackground, True)
        self.head.setFixedHeight(44)

        head_lay = QHBoxLayout(self.head)
        head_lay.setContentsMargins(18, 0, 18, 0)
        head_lay.setSpacing(9)

        self.icon = IconLabel("layers", self.head, size=14,
                              color_value=tone_color(self._theme, "dim"))
        head_lay.addWidget(self.icon)

        self.lbl_title = TextLabel("ИНСПЕКТОР", "label", "dim", self.head,
                                   uppercase=True, object_name="InspectorTitle")
        head_lay.addWidget(self.lbl_title, 1)

        outer.addWidget(self.head)

        # ── Прокручиваемое тело ──────────────────────────────────────────
        self.scroll = QScrollArea(self)
        self.scroll.setObjectName("InspectorScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.scroll.setStyleSheet(
            "QScrollArea#InspectorScroll { background: transparent; border: none; }"
            "QScrollArea#InspectorScroll > QWidget > QWidget { background: transparent; }"
        )

        self.body = QWidget()
        self.body.setObjectName("InspectorBody")
        self.body.setAttribute(Qt.WA_StyledBackground, True)
        self.body.setStyleSheet("QWidget#InspectorBody { background: transparent; }")

        self.body_lay = QVBoxLayout(self.body)
        self.body_lay.setContentsMargins(18, 14, 18, 18)
        self.body_lay.setSpacing(10)
        # Растяжка в конце: строки прижаты к верху, а не растянуты
        # по высоте панели с дырами между ними.
        self.body_lay.addStretch(1)

        self.scroll.setWidget(self.body)
        outer.addWidget(self.scroll, 1)

        self.apply_theme(self._theme)

    # ── Публичное API ────────────────────────────────────────────────────
    def set_section(self, title: str, hint: str = ""):
        """Новый раздел: сбрасывает тело и подписывает шапку."""
        self._section = title or ""
        self.lbl_title.set_text(title or "ИНСПЕКТОР")
        self.clear()
        if hint:
            self.add_note(hint, tone="muted")

    def clear(self):
        """Убирает всё содержимое тела.

        Пересборка идёт ровно так, как принято в проекте (иначе виджеты
        остаются жить в раскладке и всплывают при следующем наполнении):
        hide(); setParent(None); deleteLater().
        """
        self._rows.clear()
        # Последний элемент — растяжка, её нельзя удалять.
        while self.body_lay.count() > 1:
            item = self.body_lay.takeAt(0)
            widget = item.widget()
            if widget is None:
                continue
            widget.hide()
            widget.setParent(None)
            widget.deleteLater()

    def add_section(self, title: str):
        label = TextLabel(title, "micro", "dim", self.body, uppercase=True,
                          object_name="InspectorSection")
        self._insert(label)
        return label

    def add_row(self, key: str, value: str, unit: str = ""):
        """Строка «подпись — значение». Значение табличное, волосяная
        линия снизу отделяет строку от следующей."""
        row = QFrame(self.body)
        row.setObjectName("InspectorRow")
        lay = QHBoxLayout(row)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        lbl_key = TextLabel(key, "caption", "muted", row,
                            object_name="InspectorKey")
        lay.addWidget(lbl_key, 1)

        lbl_value = TextLabel(str(value), "caption", "main", row, tabular=True,
                              object_name="InspectorValue")
        lbl_value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        lay.addWidget(lbl_value, 0)

        if unit:
            lbl_unit = TextLabel(unit, "caption", "dim", row)
            lay.addWidget(lbl_unit, 0)

        self._rows[str(key)] = lbl_value
        self._insert(row)
        return row

    def update_row(self, key: str, value: str):
        """Обновляет значение уже показанной строки.

        Нужно потому, что до этапа 3 значения инспектора могут меняться
        на каждом тике телеметрии — пересобирать строку ради этого
        нельзя (раскладка «мигает», курсор прокрутки прыгает).
        """
        label = self._rows.get(str(key))
        if label is None:
            return False
        label.set_text(str(value))
        return True

    def add_note(self, text: str, tone: str = "dim"):
        label = TextLabel(text, "caption", tone, self.body, wrap=True,
                          object_name="InspectorNote")
        self._insert(label)
        return label

    def add_widget(self, widget: QWidget):
        """Произвольный виджет в тело панели (этап 3: графики, списки)."""
        self._insert(widget)
        return widget

    def set_rows(self, rows):
        """Пачка строк: [(ключ, значение) | (ключ, значение, единица)]."""
        added = []
        for row in rows or ():
            try:
                key, value, *rest = tuple(row)
            except (TypeError, ValueError):
                continue
            added.append(self.add_row(key, value, rest[0] if rest else ""))
        return added

    def row_value(self, key: str):
        label = self._rows.get(str(key))
        return label.text_raw() if label is not None else None

    @property
    def section(self) -> str:
        return self._section

    @property
    def rows(self) -> dict:
        return dict(self._rows)

    def apply_theme(self, theme: dict):
        self._theme = theme or {}
        self.lbl_title.set_theme(self._theme)
        self.icon.set_color(tone_color(self._theme, "dim"))
        for label in self.findChildren(TextLabel):
            try:
                label.set_theme(self._theme)
            except Exception:
                pass
        self.update()

    # ── Внутреннее ───────────────────────────────────────────────────────
    def _insert(self, widget: QWidget):
        """Вставляет элемент перед растяжкой в конце раскладки."""
        self.body_lay.insertWidget(max(0, self.body_lay.count() - 1), widget)
