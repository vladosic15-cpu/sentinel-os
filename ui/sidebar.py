"""
Рейка навигации Sentinel OS.

Возможности:
  • Сворачивание в рейку иконок (64 px) и обратно (216 px) с плавной
    анимацией ширины: QPropertyAnimation + QEasingCurve.OutCubic.
    Состояние хранится в CONFIG.sidebar_collapsed.
  • Меню в QScrollArea — сколько бы плагинов ни добавилось,
    нижние кнопки («Свернуть в трей», «Экстренный выход») не уезжают.
  • Двухуровневая структура: капсовые заголовки групп («РАЗДЕЛЫ»,
    «ПЛАГИНЫ · N») и пункты под ними — так в списке из десяти строк
    видно, где кончаются разделы ядра и начинаются плагины.
  • Знак рисуется QPainter-ом (см. brand_mark.py) и следует палитре.
  • Иконки — из набора ui/widgets/icons.py: системные эмодзи в Windows
    цветные, разной толщины и разного оптического размера, из-за чего
    меню выглядело набором стикеров, а не панелью инструментов.

── Почему подзаголовок вынесен на отдельную строку ─────────────────────
Раньше знак, «SENTINEL», подпись «OS • КОМАНДНЫЙ ЦЕНТР» и кнопка
сворачивания стояли в одной строке. При ширине 216 px на подпись
оставалось 216 − поля − знак − кнопка ≈ 130 px, а ей нужно ~160,
и Qt обрезал её многоточием. Теперь первая строка — знак, имя и кнопка
(все короткие), а подпись занимает вторую строку целиком: 188 px
доступной ширины при требуемых ~160 — запас 15 % даже на самом
широком системном шрифте.

── Почему ширина рейки берётся из qss.RAIL_W ───────────────────────────
Раньше ширина раздваивалась: константа в sidebar.py и метрика в
дизайн-системе. Теперь источник один — ui/theme/qss.py, и правка
одного числа меняет и рейку, и отступы, рассчитанные под неё.
Пользовательская настройка CONFIG.sidebar_expanded_w больше не
существует: ключ удалён из config.py на этапе 3. Она ломала сетку
каркаса (рейка 216 при инспекторе 300 и шаге отступов 24), а подгонка
ширины осталась только на случай непривычно широкого системного
шрифта — см. _refit_expanded_width().

Группа «ПЛАГИНЫ» раскрывается не рывком, а анимацией maximumHeight
(QPropertyAnimation + OutCubic): список плагинов — выпадающий блок,
и ведёт себя как таковой.
"""
from PySide6.QtCore import (
    QEasingCurve, Property, QPropertyAnimation, Qt, Signal,
)
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget,
)

from core.config import CONFIG
from ui.theme import motion, qss
from ui.theme.themes import clamp01
from ui.widgets.brand_mark import SentinelMark
from ui.widgets.icons import IconButton, resolve


COLLAPSED_W = qss.RAIL_W_COLLAPSED     # 64 — рейка иконок
MIN_EXPANDED_W = qss.RAIL_W            # 216 — рабочая ширина
MAX_EXPANDED_W = 264                   # предел на «широкий» системный шрифт
ANIM_MS = 220                          # длительность анимации сворачивания
GROUP_MS = 200                         # раскрытие списка плагинов

# Порог прогресса, на котором элементы меняют вид. Прогресс 1 —
# рейка развёрнута, 0 — свёрнута; значения подобраны так, чтобы
# в любой момент анимации содержимое влезало в текущую ширину.
P_MARK = 0.10
P_BRAND = 0.34
P_SUB = 0.46


class Sidebar(QWidget):
    page_selected     = Signal(str)
    hide_requested    = Signal()
    kill_requested    = Signal()
    collapse_changed  = Signal(bool)     # True — свёрнут в иконки
    width_changed     = Signal(int)      # текущая ширина (идёт анимация)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Sidebar")
        # Без этого атрибута Qt НЕ рисует background из QSS
        # для обычного QWidget: палитра обновлялась на светлую,
        # а на экране панель оставалась тёмной (виден был
        # только фон дочернего QScrollArea).
        self.setAttribute(Qt.WA_StyledBackground, True)

        self._collapsed = bool(getattr(CONFIG, "sidebar_collapsed", False))
        self._expanded_w = MIN_EXPANDED_W
        self._w = 0
        self._theme: dict = {}
        self._buttons: dict = {}
        self._current_key: str = ""

        # Аккордеон плагинов: по умолчанию закрыт — меню не забито
        # плагинами, пока их не попросят показать.
        self._plugins_open = False
        self._plugin_keys: list = []
        self._group_btn = None
        self._group_host = None
        self._group_lay = None

        self._anim = QPropertyAnimation(self, b"panel_width", self)
        self._anim.setDuration(ANIM_MS)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)

        # Отдельная анимация высоты группы плагинов: список — выпадающий
        # блок, и он не должен появляться мгновенно. Создаётся
        # в _ensure_group вместе с самим блоком.
        self._group_anim = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 14, 14, 14)
        outer.setSpacing(0)

        # ── Строка 1: знак, имя, кнопка сворачивания ─────────────────────
        head = QHBoxLayout()
        head.setSpacing(9)
        head.setContentsMargins(0, 0, 0, 0)

        self.mark = SentinelMark(self, theme=self._theme, size=24)
        head.addWidget(self.mark)

        self.lbl_brand = QLabel("SENTINEL")
        self.lbl_brand.setObjectName("SidebarBrand")
        head.addWidget(self.lbl_brand)
        head.addStretch()

        # Кнопка-«панель», а не глиф ««»: глиф выглядел как часть
        # подзаголовка и мешался с текстом.
        self.btn_collapse = IconButton(
            "panel-left", box=(26, 26), icon_size=15, radius=6,
            variant="ghost", tooltip="Свернуть меню до иконок",
        )
        self.btn_collapse.set_theme(self._theme)
        self.btn_collapse.clicked.connect(self.toggle_collapsed)
        head.addWidget(self.btn_collapse)

        outer.addLayout(head)

        # ── Строка 2: подзаголовок на всю ширину ─────────────────────────
        self._sub_host = QWidget(self)
        sub = QHBoxLayout(self._sub_host)
        sub.setContentsMargins(0, 2, 0, 0)
        sub.setSpacing(0)
        self.lbl_brand_sub = QLabel("OS • КОМАНДНЫЙ ЦЕНТР")
        self.lbl_brand_sub.setObjectName("SidebarBrandSub")
        self.lbl_brand_sub.setToolTip("Sentinel OS · командный центр")
        sub.addWidget(self.lbl_brand_sub)
        sub.addStretch()
        outer.addWidget(self._sub_host)

        outer.addSpacing(14)

        # ── Прокручиваемая область навигации ─────────────────────────────
        self.scroll = QScrollArea()
        self.scroll.setObjectName("SidebarScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        # Область прокрутки прозрачная: иначе она перекрывала фон
        # рейки своим собственным (тёмным по умолчанию) цветом.
        self.scroll.setStyleSheet(
            "QScrollArea#SidebarScroll { background: transparent; border: none; }"
            "QScrollArea#SidebarScroll > QWidget > QWidget { background: transparent; }"
        )

        nav_host = QWidget()
        nav_host.setObjectName("SidebarNavHost")
        nav_host.setAttribute(Qt.WA_StyledBackground, True)
        nav_host.setStyleSheet("QWidget#SidebarNavHost { background: transparent; }")
        self.nav_layout = QVBoxLayout(nav_host)
        self.nav_layout.setContentsMargins(0, 0, 0, 0)
        self.nav_layout.setSpacing(2)

        # Капсовый заголовок группы разделов: с ним список читается
        # как оглавление, а не как набор кнопок.
        self._section_host = QWidget(nav_host)
        self._section_host.setAttribute(Qt.WA_StyledBackground, True)
        self._section_host.setStyleSheet("QWidget { background: transparent; }")
        sect = QHBoxLayout(self._section_host)
        sect.setContentsMargins(12, 0, 0, 0)
        sect.setSpacing(0)
        self.lbl_group = QLabel("РАЗДЕЛЫ")
        self.lbl_group.setObjectName("SidebarGroup")
        sect.addWidget(self.lbl_group)
        sect.addStretch()
        self.nav_layout.addWidget(self._section_host)

        self.nav_layout.addStretch()

        self.scroll.setWidget(nav_host)
        outer.addWidget(self.scroll, 1)

        # ── Низ панели ───────────────────────────────────────────────────
        sep = QFrame()
        sep.setObjectName("SidebarDivider")
        sep.setFrameShape(QFrame.HLine)
        outer.addWidget(sep)
        outer.addSpacing(8)

        self.btn_hide = IconButton(
            "tray", "Свернуть в трей", box=(None, 34), icon_size=17,
            variant="soft", tooltip="Свернуть окно в системный трей",
        )
        self.btn_hide.set_theme(self._theme)
        self.btn_hide.clicked.connect(self.hide_requested.emit)
        outer.addWidget(self.btn_hide)

        outer.addSpacing(6)

        self.btn_kill = IconButton(
            "power", "Экстренный выход", box=(None, 34), icon_size=17,
            variant="danger",
            tooltip="Мгновенно закрыть программу, все оверлеи и снять "
                    "процесс из Диспетчера задач",
        )
        self.btn_kill.set_theme(self._theme)
        self.btn_kill.clicked.connect(self.kill_requested.emit)
        outer.addWidget(self.btn_kill)

        # Исходное состояние применяется без анимации: пользователь ещё
        # ничего не нажимал, движение было бы ложным.
        self._apply_collapsed(self._collapsed, initial=True)

    # ── Анимируемая ширина ───────────────────────────────────────────────
    def _get_panel_width(self) -> int:
        return self._w

    def _set_panel_width(self, value: int):
        w = int(value)
        if w == self._w:
            return
        self._w = w
        self.setFixedWidth(w)
        self._sync_progress(self._progress_for(w))
        self.width_changed.emit(w)

    panel_width = Property(int, _get_panel_width, _set_panel_width)

    def _progress_for(self, width: int) -> float:
        span = max(1, self._expanded_w - COLLAPSED_W)
        return clamp01((int(width) - COLLAPSED_W) / float(span))

    def _sync_progress(self, p: float):
        """Раскладывает прогресс сворачивания по элементам рейки.

        Содержимое не «переключается» рывком на границе 64 px: знак гаснет
        по прозрачности, подписи пунктов растворяются, иконка съезжает
        к центру рейки — всё вместе читается как одно движение.
        """
        # Защита от раннего вызова: ширина может прийти из раскладки
        # раньше, чем построен низ панели.
        if not hasattr(self, "btn_kill"):
            return

        mark_on = p > P_MARK
        self.mark.setVisible(mark_on)
        if mark_on:
            self.mark.set_opacity(min(1.0, (p - P_MARK) / 0.30))

        self.lbl_brand.setVisible(p > P_BRAND)
        self._sub_host.setVisible(p > P_SUB)
        self._section_host.setVisible(p > P_SUB)

        # Кнопка сворачивания в рейке занимает всю её ширину — так она
        # остаётся ровно по центру, а не липнет к правому краю.
        self.btn_collapse.setFixedWidth(36 if p <= P_MARK else 26)
        self.btn_collapse.set_icon("chevron-right" if p <= 0.5 else "panel-left")
        self.btn_collapse.setToolTip(
            "Развернуть меню" if p <= 0.5 else "Свернуть меню до иконок"
        )

        for btn in self._buttons.values():
            btn.set_progress(p)
        if self._group_btn is not None:
            self._group_btn.set_progress(p)
        self.btn_hide.set_progress(p)
        self.btn_kill.set_progress(p)

    # ── Публичное API ────────────────────────────────────────────────────
    def add_page(self, key: str, title: str, icon: str = ""):
        """Обычный раздел верхнего уровня (Обзор, Сортировщик...)."""
        if key in self._buttons:
            return
        btn = IconButton(
            resolve(icon), title, box=(None, 36), icon_size=18, radius=8,
            variant="ghost", checkable=True, text_size=9.4,
            indicator=True,
        )
        btn.set_theme(self._theme)
        btn.set_progress(self._progress_for(self._w))
        btn.clicked.connect(lambda _c=False, k=key: self.page_selected.emit(k))
        self._buttons[key] = btn
        # Перед «растяжкой» (она всегда последняя в раскладке).
        self.nav_layout.insertWidget(self.nav_layout.count() - 1, btn)

    def add_plugin_page(self, key: str, title: str, icon: str = ""):
        """Пункт внутри группы «Плагины»."""
        if key in self._buttons:
            return
        self._ensure_group()
        btn = IconButton(
            resolve(icon or "puzzle"), title, box=(None, 32), icon_size=16,
            radius=7, variant="ghost", checkable=True, text_size=9.0,
            indent=14, indicator=True,
        )
        btn.set_theme(self._theme)
        btn.set_progress(self._progress_for(self._w))
        btn.clicked.connect(lambda _c=False, k=key: self.page_selected.emit(k))
        self._buttons[key] = btn
        self._plugin_keys.append(key)
        self._group_lay.addWidget(btn)
        self._refresh_group_label()

    def remove_page(self, key: str):
        btn = self._buttons.pop(key, None)
        if btn is None:
            return
        if key in self._plugin_keys:
            self._plugin_keys.remove(key)
            if self._group_lay is not None:
                self._group_lay.removeWidget(btn)
        else:
            self.nav_layout.removeWidget(btn)
        # Порядок пересборки задан контрактом проекта: пока виджет
        # остаётся в раскладке, он всплывает при следующем добавлении.
        btn.hide()
        btn.setParent(None)
        btn.deleteLater()
        self._refresh_group_label()

    def select(self, key: str):
        """Переключает страницу программно.

        Раньше метод только подсвечивал пункт меню и выставлял
        self._current_key, но НЕ посылал page_selected: любой вызов
        select() из кода (старт приложения, включение плагина)
        подсвечивал пункт, а стек оставался на прежней странице.
        Сигнал посылаем только при реальной смене страницы.
        """
        changed = (key != self._current_key)
        self._current_key = key
        if key in self._plugin_keys and not self._plugins_open:
            self._plugins_open = True
            self._apply_group_visibility()
        for k, btn in self._buttons.items():
            btn.setChecked(k == key)
        if changed:
            self.page_selected.emit(key)

    def toggle_collapsed(self):
        self._apply_collapsed(not self._collapsed)
        CONFIG.sidebar_collapsed = self._collapsed
        CONFIG.save()
        self.collapse_changed.emit(self._collapsed)

    def set_collapsed(self, collapsed: bool, animate: bool = True):
        """Программное сворачивание (без записи в конфиг)."""
        if bool(collapsed) == self._collapsed:
            return
        self._apply_collapsed(bool(collapsed), initial=not animate)

    @property
    def collapsed(self) -> bool:
        return self._collapsed

    def apply_theme(self, theme: dict):
        """Проброс темы: знак и кнопки панели рисуются вручную."""
        self._theme = theme or {}
        self.mark.set_theme(self._theme)
        self.btn_collapse.set_theme(self._theme)
        self.btn_hide.set_theme(self._theme)
        self.btn_kill.set_theme(self._theme)
        if self._group_btn is not None:
            self._group_btn.set_theme(self._theme)
        for btn in self._buttons.values():
            btn.set_theme(self._theme)
        self._refit_expanded_width()
        self.update()

    def _refit_expanded_width(self):
        """Следит, чтобы подзаголовок влезал в развёрнутую рейку.

        Мерка берётся после применения QSS: только тогда у подписи
        системный шрифт темы, а не временный. На обычном Segoe UI
        подпись требует ~160 px и укладывается в 216 с запасом, поэтому
        ширина не меняется; на непривычно широком шрифте рейка
        расширяется до MAX_EXPANDED_W — обрезки не будет ни при каком.
        """
        try:
            need = self.lbl_brand_sub.sizeHint().width() + 28
        except Exception:
            need = MIN_EXPANDED_W
        self._expanded_w = max(MIN_EXPANDED_W, min(MAX_EXPANDED_W, int(need)))

        if not self._collapsed and self._w != self._expanded_w:
            self._set_panel_width(self._expanded_w)

    # ── Внутреннее ───────────────────────────────────────────────────────
    def _ensure_group(self):
        """Создаёт заголовок группы плагинов при первом плагине."""
        if self._group_btn is not None:
            return

        self._group_btn = IconButton(
            "chevron-down", "ПЛАГИНЫ", box=(None, 30), icon_size=14,
            radius=7, variant="ghost", checkable=True, text_size=8.2,
            letter_spacing=1.2,
            tooltip="Свернуть или развернуть список плагинов",
        )
        self._group_btn.set_theme(self._theme)
        self._group_btn.set_progress(self._progress_for(self._w))
        self._group_btn.clicked.connect(self._toggle_group)
        # Перед «растяжкой» в конце nav_layout
        self.nav_layout.insertWidget(self.nav_layout.count() - 1, self._group_btn)

        self._group_host = QWidget()
        self._group_host.setAttribute(Qt.WA_StyledBackground, True)
        self._group_host.setStyleSheet("QWidget { background: transparent; }")
        self._group_lay = QVBoxLayout(self._group_host)
        self._group_lay.setContentsMargins(0, 0, 0, 0)
        self._group_lay.setSpacing(2)
        # Свёрнутая группа занимает нулевую высоту: список не должен
        # съедать место у пунктов ядра, пока его не открыли.
        self._group_host.setMaximumHeight(0)
        self._group_host.setVisible(False)
        self.nav_layout.insertWidget(self.nav_layout.count() - 1, self._group_host)

        self._group_anim = QPropertyAnimation(
            self._group_host, b"maximumHeight", self
        )
        self._group_anim.setDuration(GROUP_MS)
        self._group_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._group_anim.finished.connect(self._on_group_anim_finished)

    def _toggle_group(self):
        self._plugins_open = not self._plugins_open
        self._apply_group_visibility()

    def _apply_group_visibility(self, animate: bool = True):
        if self._group_host is None or self._group_btn is None:
            return
        has_plugins = bool(self._plugin_keys)
        self._group_btn.setVisible(has_plugins)

        # Стрелка — векторная иконка набора, а не глиф шрифта:
        # часть системных шрифтов не содержит «▾» и «−», и на кнопке
        # оставался квадрат-заменитель.
        self._group_btn.set_icon("chevron-up" if self._plugins_open
                                 else "chevron-down")
        self._group_btn.set_text(f"ПЛАГИНЫ · {len(self._plugin_keys)}")
        self._group_btn.setChecked(self._plugins_open)

        self._set_group_open(self._plugins_open and has_plugins, animate)

    def _set_group_open(self, open_: bool, animate: bool = True):
        """Показывает или убирает список плагинов анимацией высоты."""
        host = self._group_host
        if host is None:
            return

        target = int(host.sizeHint().height()) if open_ else 0
        if open_:
            host.setVisible(True)

        anim = self._group_anim
        if anim is None or not animate:
            if anim is not None:
                anim.stop()
            host.setMaximumHeight(target)
            host.setVisible(open_)
            return

        # Перезапуск от ТЕКУЩЕЙ высоты: две анимации на одном свойстве
        # накладываются и блок дёргается — на плашках тостов это уже
        # ловили.
        anim.stop()
        anim.setStartValue(int(min(host.maximumHeight(), 4096)))
        anim.setEndValue(int(target))
        # Длительность читается на каждом раскрытии: выключенные
        # анимации действуют сразу.
        anim.setDuration(motion.ms(GROUP_MS))
        anim.start()

    def _on_group_anim_finished(self):
        if self._group_host is None or self._plugins_open:
            return
        self._group_host.setVisible(False)

    def _refresh_group_label(self):
        self._apply_group_visibility()

    def _apply_collapsed(self, collapsed: bool, initial: bool = False):
        self._collapsed = bool(collapsed)
        target = COLLAPSED_W if self._collapsed else self._expanded_w

        self._anim.stop()
        if initial:
            self._set_panel_width(target)
            return

        self._anim.setStartValue(int(self._w or target))
        self._anim.setEndValue(int(target))
        # Длительность читается на каждом сворачивании: выключенные
        # анимации действуют сразу, без перезапуска приложения.
        self._anim.setDuration(motion.ms(ANIM_MS))
        self._anim.start()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # Ширина анимируется через setFixedWidth, но первичная
        # раскладка приходит именно сюда: без синхронизации первый
        # кадр показывал развёрнутые подписи в свёрнутой рейке.
        if self._w != self.width():
            self._w = self.width()
            self._sync_progress(self._progress_for(self._w))
