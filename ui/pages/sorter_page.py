"""
Страница «Сортировщик» — настройки и действия.

── Что изменилось на этапе 3 ────────────────────────────────────────────
1. Настройки переехали из карточки с горизонтальными строками в
   редакционные строки «подпись + пояснение слева, управление справа»:
   у каждой настройки появилось пояснение, зачем она нужна, и подписи
   больше не спорят с полями по ширине.
2. Кнопки действий больше не эмодзи. Раньше подписи начинались с
   «⚡ / 🗂 / 🔍», и системные эмодзи были цветными, разной толщины
   и разного оптического размера — кнопки выглядели набором стикеров.
   Теперь у каждой кнопки векторный глиф из ui/widgets/icons.py,
   поставленный через setIcon() (он перекрашивается темой).
3. У действий появился отклик: раньше нажатие уходило в фон и внешне
   ничего не происходило — пользователь нажимал повторно.

Публичное API: apply_theme(), apply_compact_mode().
"""
from __future__ import annotations

import threading

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtWidgets import (
    QComboBox, QFrame, QGridLayout, QHBoxLayout, QPushButton, QScrollArea,
    QSizePolicy, QVBoxLayout, QWidget,
)

from core.config import CONFIG
from core.event_bus import bus
from core.paths import DOWNLOADS
from core.sorter import CATEGORIES, CATEGORY_NAMES, sorter
from ui.widgets.icons import icon
from ui.widgets.toggle import SpringToggle
from ui.widgets.typography import TextLabel, tone_color


# Путь к папке в интерфейсе показывается шаблоном: реальный содержит
# имя учётной записи и утекал бы в скриншоты. Полный путь — в подсказке.
DOWNLOADS_LABEL = r"%USERPROFILE%\Downloads"


# Одинаковая ширина у обоих выпадающих списков,
# чтобы строки настроек не выглядели разнобойно
COMBO_W = 150
ICON_PX = 15

# (подпись, глиф, обработчик, акцентный)
ACTIONS = (
    ("Сортировать сейчас",        "bolt",          "_act_sort",    True),
    ("Разобрать внутри папок",    "folder-open",   "_act_subsort", False),
    ("Найти дубликаты (MD5)",     "copy",          "_act_dups",    False),
    ("Очистить системный кэш",    "trash",         "_act_clean",   False),
    ("Удалить пустые папки",      "folder",        "_act_empty",   False),
    ("Аудит безопасности",        "shield-check",  "_act_scan",    True),
)


class SorterPage(QWidget):
    def __init__(self, main_window, theme):
        super().__init__()
        self.mw = main_window
        self.theme = theme or {}
        self._action_buttons: list = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(*CONFIG.margins(24, 20, 24, 20))
        outer.setSpacing(CONFIG.spacing(14))

        self.lbl_title = TextLabel("Сортировщик", "title", "main", self,
                                   object_name="PageTitle")
        outer.addWidget(self.lbl_title)

        self.lbl_sub = TextLabel(
            "Новые файлы сначала попадают в буфер «Недавнее» здесь же, "
            "в «Загрузках», потом раскладываются по категориям.",
            "subtitle", "muted", self, object_name="PageSubtitle",
        )
        outer.addWidget(self.lbl_sub)

        scroll = QScrollArea()
        scroll.setObjectName("PageScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        host = QWidget()
        host.setObjectName("PageBody")
        body = QVBoxLayout(host)
        body.setContentsMargins(0, 2, 6, 8)
        body.setSpacing(CONFIG.spacing(16))

        self._build_state(body)
        self._build_settings(body)
        self._build_actions(body)

        body.addStretch(1)
        scroll.setWidget(host)
        outer.addWidget(scroll, 1)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(2000)
        bus.on("file_sorted", self._on_file_sorted)
        self._tick()

    # ══ Построение ═══════════════════════════════════════════════════════
    def _build_state(self, body):
        body.addWidget(self._section("СОСТОЯНИЕ"))

        card = self._card()
        self.row_total = self._row(card, "Отсортировано за всё время",
                                   "Счётчик растёт при каждом проходе")
        self.row_recent = self._row(card, "Файлов в буфере «Недавнее»",
                                    "Буфер лежит в «Загрузках» и виден "
                                    "в Проводнике")
        # Полный набор папок создаётся при каждом проходе, поэтому
        # «9 из 9» — норма, а «4 из 9» значит, что прохода ещё не было:
        # раньше папка появлялась только вместе с первым файлом своей
        # категории, и набор так и оставался неполным.
        self.row_dirs = self._row(
            card, "Папок категорий в «Загрузках»",
            f"Создаётся автоматически: {len(CATEGORY_NAMES)} шт.",
        )
        self.row_cats = self._row(card, "Категорий в правилах",
                                  ", ".join(list(CATEGORIES.keys())[:4]) + "…",
                                  last=True)
        self.row_cats.setText(str(len(CATEGORIES)))
        body.addWidget(card)

    def _build_settings(self, body):
        body.addWidget(self._section("НАСТРОЙКИ"))

        card = self._card()

        # Модуль
        row = self._row_host(card)
        row.layout().addLayout(self._texts(
            row, "Модуль сортировки",
            "Выключенный модуль не трогает папку «Загрузки» вообще",
        ), 1)
        self.toggle = SpringToggle(self, self.theme)
        self.toggle.set_checked_silent(CONFIG.sorter_enabled)
        self.toggle.toggled_with_spring.connect(self._on_toggle)
        row.layout().addWidget(self.toggle, 0, Qt.AlignVCenter)

        # Интервал
        row = self._row_host(card)
        row.layout().addLayout(self._texts(
            row, "Интервал проверки",
            "Как часто просматривается папка «Загрузки»",
        ), 1)
        self.cb_interval = QComboBox()
        for label, sec in (("30 сек", 30), ("60 сек", 60),
                           ("2 мин", 120), ("5 мин", 300)):
            self.cb_interval.addItem(label, sec)
        self._select_combo(self.cb_interval, CONFIG.sorter_interval_sec)
        self.cb_interval.currentIndexChanged.connect(self._on_interval)
        self.cb_interval.setFixedWidth(COMBO_W)
        row.layout().addWidget(self.cb_interval, 0, Qt.AlignVCenter)

        # Буфер «Недавнее»
        row = self._row_host(card)
        row.layout().addLayout(self._texts(
            row, "Буфер «Недавнее»",
            "Сколько держать файл, пока его размер меняется",
        ), 1)
        self.cb_recent = QComboBox()
        for label, sec in (("Без буфера", 0), ("15 мин", 900),
                           ("30 мин", 1800), ("1 час", 3600),
                           ("1.5 часа", 5400), ("3 часа", 10800)):
            self.cb_recent.addItem(label, sec)
        self._select_combo(self.cb_recent, CONFIG.sorter_recent_retention_sec)
        self.cb_recent.currentIndexChanged.connect(self._on_recent)
        self.cb_recent.setFixedWidth(COMBO_W)
        row.layout().addWidget(self.cb_recent, 0, Qt.AlignVCenter)

        # Папка
        row = self._row_host(card, last=True)
        row.layout().addLayout(self._texts(
            row, "Папка под наблюдением",
            # Реальный путь содержит имя учётной записи и утекает
            # в скриншоты — в интерфейсе показываем шаблон,
            # полный путь остаётся в подсказке.
            DOWNLOADS_LABEL,
        ), 1)
        body.addWidget(card)

    def _build_actions(self, body):
        body.addWidget(self._section("ДЕЙСТВИЯ"))

        card = self._card()
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)

        for index, (label, glyph, handler, accent) in enumerate(ACTIONS):
            btn = QPushButton(label)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setMinimumHeight(38)
            btn.setObjectName("AccentBtn" if accent else "")
            # Глиф акцентной кнопки — цвет основного текста НА акценте:
            # приглушённый глиф на плотной заливке теряется.
            btn.setIcon(icon(glyph,
                             tone_color(self.theme,
                                        "on_accent" if accent else "dim"),
                             ICON_PX))
            btn.setIconSize(QSize(ICON_PX, ICON_PX))
            btn.clicked.connect(getattr(self, handler))
            btn.setProperty("glyph", glyph)
            btn.setProperty("accent", bool(accent))
            self._action_buttons.append(btn)
            grid.addWidget(btn, index // 2, index % 2)

        card.layout().addLayout(grid)
        body.addWidget(card)

    # ══ Хелперы вёрстки ══════════════════════════════════════════════════
    def _section(self, text: str) -> TextLabel:
        return TextLabel(text, "micro", "dim", self, uppercase=True,
                         object_name="SectionLabel")

    def _card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("Card")
        card.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(0)
        return card

    def _row_host(self, card: QFrame, last: bool = False) -> QFrame:
        row = QFrame(card)
        row.setObjectName("RowLast" if last else "Row")
        row.setFixedHeight(58)
        lay = QHBoxLayout(row)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        card.layout().addWidget(row)
        return row

    @staticmethod
    def _texts(row, label: str, hint: str) -> QVBoxLayout:
        box = QVBoxLayout()
        box.setSpacing(1)
        box.addWidget(TextLabel(label, "body-medium", "main", row,
                                object_name="RowLabel"))
        if hint:
            box.addWidget(TextLabel(hint, "caption", "dim", row,
                                    object_name="RowHint"))
        return box

    def _row(self, card: QFrame, label: str, hint: str = "",
             last: bool = False) -> TextLabel:
        row = self._row_host(card, last)
        row.layout().addLayout(self._texts(row, label, hint), 1)

        value = TextLabel("—", "figure", "main", row, tabular=True,
                          object_name="RowValue")
        value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        row.layout().addWidget(value, 0)
        return value

    @staticmethod
    def _select_combo(combo: QComboBox, value):
        for i in range(combo.count()):
            if combo.itemData(i) == value:
                combo.setCurrentIndex(i)
                return

    # ══ Живые значения ═══════════════════════════════════════════════════
    def _tick(self):
        self.row_total.setText(str(CONFIG.sorter_total_sorted))
        try:
            self.row_recent.setText(str(sorter.get_recent_count()))
        except Exception:
            self.row_recent.setText("—")
        try:
            self.row_dirs.setText(
                f"{sorter.count_category_dirs()} из {len(CATEGORY_NAMES)}"
            )
        except Exception:
            self.row_dirs.setText("—")

    def _on_file_sorted(self, _data: dict):
        self._tick()

    # ══ Обработчики настроек ═════════════════════════════════════════════
    def _on_toggle(self, checked: bool):
        CONFIG.sorter_enabled = checked
        CONFIG.save()
        if checked:
            sorter.start()
        else:
            sorter.stop()
        self.mw.toast(
            "Авто-сортировщик включён" if checked else "Авто-сортировщик выключен",
            kind="ok" if checked else "warn", title="СОРТИРОВЩИК",
        )
        bus.emit("sorter_toggled", enabled=checked)

    def _on_interval(self, _idx):
        CONFIG.sorter_interval_sec = self.cb_interval.currentData()
        CONFIG.save()
        try:
            sorter.set_interval(CONFIG.sorter_interval_sec)
        except Exception:
            pass

    def _on_recent(self, _idx):
        CONFIG.sorter_recent_retention_sec = self.cb_recent.currentData()
        CONFIG.save()

    # ══ Действия ═════════════════════════════════════════════════════════
    def _act_sort(self):
        self.mw._sort_now()
        self.mw.toast("Проход сортировки запущен", kind="info", title="СОРТИРОВЩИК")

    def _act_subsort(self):
        self.mw._run_subsort()
        self.mw.toast("Разбор внутри папок запущен", kind="info", title="СОРТИРОВЩИК")

    def _act_dups(self):
        self.mw._run_dups()
        self.mw.toast("Поиск дубликатов запущен", kind="info", title="СОРТИРОВЩИК")

    def _act_clean(self):
        self.mw._run_clean()
        self.mw.toast("Очистка кэша запущена", kind="info", title="СОРТИРОВЩИК")

    def _act_scan(self):
        self.mw._run_scan()
        self.mw.toast("Проверка защитником запущена", kind="info", title="ЗАЩИТНИК")

    def _act_empty(self):
        threading.Thread(target=sorter.remove_empty_dirs, daemon=True).start()
        self.mw.toast("Удаление пустых папок запущено", kind="info",
                      title="СОРТИРОВЩИК")

    # ══ Контракт страницы ════════════════════════════════════════════════
    def apply_compact_mode(self):
        lay = self.layout()
        if lay is not None:
            lay.setContentsMargins(*CONFIG.margins(24, 20, 24, 20))
            lay.setSpacing(CONFIG.spacing(14))

    def apply_theme(self, theme: dict):
        self.theme = theme or {}
        self.toggle.apply_theme(self.theme)
        for btn in self._action_buttons:
            accent = bool(btn.property("accent"))
            btn.setIcon(icon(btn.property("glyph"),
                             tone_color(self.theme,
                                        "on_accent" if accent else "dim"),
                             ICON_PX))
        for label in self.findChildren(TextLabel):
            try:
                label.set_theme(self.theme)
            except Exception:
                pass
