"""
Страница «Обзор» — редакционная вёрстка.

── Почему не «плитки во всю ширину» ─────────────────────────────────────
На первом этапе редизайна главной проблемой обзора были карточки-коробки:
шесть одинаковых рамок, в каждой по одному числу и пустое место вокруг.
Иерархия не читалась вообще — все показатели выглядели одинаково важными.

Теперь у страницы три уровня, и каждый отвечает за своё:

  1. Три карточки-показателя сверху — только то, за чем следят
     постоянно (процессор, память, файлы). Крупное табличное число,
     график за минуту, точка-акцент у заголовка.
  2. Редакционные строки — температуры, аптайм, нагрузка GPU. Строка
     отделена волосяной линией, число справа выровнено по правому краю:
     ряды чисел читаются столбиком, а не «плавают» по карточкам.
  3. Модули и плагины — переключатели и карточки плагинов.

── Живые значения ───────────────────────────────────────────────────────
Температуры и аптайм обновляются подпиской на шину и своим таймером.
Числа карточек интерполирует сама карточка (одна QPropertyAnimation,
см. ui/widgets/metric_card.py): страница только ставит ЦЕЛЕВОЕ значение
на каждом тике телеметрии и не держит собственный цикл сглаживания.
Прошлый вариант с таймером 20 FPS конфликтовал с анимацией карточки:
два сглаживания подряд давали дрожание цифры.

Публичное API страницы: refresh_plugins(), apply_theme(),
apply_compact_mode() — их зовёт главное окно и страница «Плагины».
"""
from __future__ import annotations

import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QScrollArea, QSizePolicy,
    QVBoxLayout, QWidget,
)

from core.config import CONFIG
from core.event_bus import bus
from core.logger import log
from plugins.loader import plugin_loader
from ui.widgets.icons import IconLabel, icon
from ui.widgets.metric_card import MetricCard
from ui.widgets.skeleton import EmptyState
from ui.widgets.statusbar import format_uptime
from ui.widgets.toggle import SpringToggle
from ui.widgets.typography import TextLabel, tone_color


# Размер карточки плагина в ряду на дашборде: ряд остаётся ровным,
# каким бы виджет ни вернул плагин.
PLUGIN_CARD_W = 260
PLUGIN_CARD_H = 132

# Как часто пересчитывается аптайм и «файлов отсортировано».
UPTIME_MS = 1000


class LiveRow:
    """Строка панели: число и подпись под ним.

    Строка умеет ровно две вещи: показать значение и спрятаться.
    Прятать обязательно: датчика на машине может не быть вовсе
    (температуру видеокарты отдаёт только драйвер NVIDIA), а пустая
    строка с прочерком читается как поломка программы.
    """

    def __init__(self, frame: QFrame, value):
        self.frame = frame
        self.value = value

    def set_value(self, text: str):
        self.value.set_text(text)

    def set_visible(self, flag: bool):
        self.frame.setVisible(bool(flag))


class DashboardPage(QWidget):
    def __init__(self, main_window, theme):
        super().__init__()
        self.mw = main_window
        self.theme = theme or {}
        self._live: dict = {}

        outer = QVBoxLayout(self)
        outer.setContentsMargins(*CONFIG.margins(24, 20, 24, 20))
        outer.setSpacing(CONFIG.spacing(14))

        # ── Шапка страницы ───────────────────────────────────────────────
        head = QHBoxLayout()
        head.setSpacing(12)

        titles = QVBoxLayout()
        titles.setSpacing(2)
        self.lbl_title = TextLabel("Обзор", "title", "main", self,
                                   object_name="PageTitle")
        titles.addWidget(self.lbl_title)
        self.lbl_sub = TextLabel(
            "Состояние системы и модулей в реальном времени.",
            "subtitle", "muted", self, object_name="PageSubtitle",
        )
        titles.addWidget(self.lbl_sub)
        head.addLayout(titles, 1)

        self.pill_state = TextLabel("СИСТЕМА АКТИВНА", "micro", "accent", self,
                                    uppercase=True, object_name="CountPill")
        self.pill_state.setAlignment(Qt.AlignCenter)
        head.addWidget(self.pill_state, 0, Qt.AlignVCenter)

        outer.addLayout(head)

        # ── Прокрутка: страница длиннее окна на низком мониторе ──────────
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

        self._build_metrics(body)
        self._build_live(body)
        self._build_modules(body)
        self._build_plugins(body)
        self._build_computer(body)

        body.addStretch(1)
        scroll.setWidget(host)
        outer.addWidget(scroll, 1)

        # ── Подписки ─────────────────────────────────────────────────────
        bus.on("telemetry_update",     self._on_telemetry)
        bus.on("sensors_update",       self._on_sensors)
        bus.on("sorter_toggled",       self._on_sorter_external)
        bus.on("shade_module_toggled", self._on_shade_external)
        bus.on("file_sorted",          self._on_file_sorted)

        self._uptime_timer = QTimer(self)
        self._uptime_timer.timeout.connect(self._tick_slow)
        self._uptime_timer.start(UPTIME_MS)

        self._refresh_files()
        self._sync_state_pill()

    # ══ Построение ═══════════════════════════════════════════════════════
    def _build_metrics(self, body):
        row = QHBoxLayout()
        row.setSpacing(14)

        self.card_cpu = MetricCard("Процессор", self.theme.get("accent_primary"),
                                   warn_at=75, danger_at=90)
        self.card_ram = MetricCard("Память", self.theme.get("accent_purple"),
                                   warn_at=80, danger_at=92)
        self.card_files = MetricCard("Отсортировано", self.theme.get("accent_warn"),
                                     with_spark=False, unit="",
                                     hint="Файлов разложено по категориям "
                                          "за всё время")

        for card in (self.card_cpu, self.card_ram, self.card_files):
            card.apply_theme(self.theme)
            row.addWidget(card, 1)

        body.addLayout(row)

    def _build_live(self, body):
        body.addWidget(self._section("СИСТЕМА"))

        card = self._card()

        # Строк ровно столько, сколько датчиков бывает на машине, и все
        # они показывают настоящие числа. Строка без источника не
        # показывается вовсе (см. _on_sensors): прочерк читается как
        # «программа сломалась», а не как «датчика здесь нет».
        self._live["gpu_temp"] = self._row(card, "Температура видеокарты",
                                           "Драйвер видеокарты NVIDIA")
        self._live["gpu_load"] = self._row(card, "Загрузка видеокарты",
                                           "Счётчики Windows, средняя за секунду")
        self._live["uptime"] = self._row(card, "Аптайм Sentinel OS",
                                         "С момента запуска программы",
                                         last=True)
        body.addWidget(card)

    def _build_modules(self, body):
        body.addWidget(self._section("МОДУЛИ"))

        card = self._card()

        self.toggle_sorter = self._toggle_row(
            card, "Сортировщик загрузок",
            "Раскладывает новые файлы из «Загрузок» по категориям",
            CONFIG.sorter_enabled, self._on_sorter_toggle,
        )
        self.toggle_shade = self._toggle_row(
            card, "Матрица затемнения",
            f"Ночное затемнение мониторов по {CONFIG.hotkey_combo}",
            CONFIG.shade_module_on, self._on_shade_mod_toggle, last=True,
        )
        body.addWidget(card)

    def _build_plugins(self, body):
        head = QHBoxLayout()
        head.setSpacing(10)
        head.addWidget(self._section("ПЛАГИНЫ"), 0, Qt.AlignVCenter)
        head.addStretch(1)

        self.pill_plugins = TextLabel("0", "micro", "accent", self,
                                      uppercase=True, object_name="CountPill")
        self.pill_plugins.setAlignment(Qt.AlignCenter)
        head.addWidget(self.pill_plugins, 0, Qt.AlignVCenter)
        body.addLayout(head)

        self.plugin_host = QWidget()
        self.plugin_row = QHBoxLayout(self.plugin_host)
        self.plugin_row.setContentsMargins(0, 0, 0, 0)
        self.plugin_row.setSpacing(14)
        body.addWidget(self.plugin_host)

        self.plugin_empty = EmptyState(
            self, "Карточек нет",
            "Включите галочку «Обзор» у нужного плагина на странице "
            "«Плагины» — его карточка появится здесь.",
            icon="grid", theme=self.theme,
        )
        self.plugin_empty.setVisible(False)
        body.addWidget(self.plugin_empty)

        self.refresh_plugins()

    def _build_computer(self, body):
        body.addWidget(self._section("ЭТОТ КОМПЬЮТЕР"))

        from core.sysinfo import get_sysinfo, uptime_str

        info = get_sysinfo()

        card = self._card()
        outer = card.layout()

        head = QHBoxLayout()
        head.setSpacing(10)
        icon = IconLabel("hard-drive", card, size=15,
                         color_value=tone_color(self.theme, "dim"))
        head.addWidget(icon, 0, Qt.AlignVCenter)

        self.lbl_host = TextLabel(info.hostname, "body-strong", "main", card)
        head.addWidget(self.lbl_host, 0, Qt.AlignVCenter)

        self.pill_device = TextLabel(info.device_type, "micro", "accent", card,
                                     uppercase=True, object_name="CountPill")
        self.pill_device.setAlignment(Qt.AlignCenter)
        head.addWidget(self.pill_device, 0, Qt.AlignVCenter)

        head.addStretch(1)

        self.lbl_os = TextLabel(info.os_name, "caption", "muted", card)
        head.addWidget(self.lbl_os, 0, Qt.AlignVCenter)

        self.lbl_boot = TextLabel(f"работает {uptime_str()}", "caption", "dim",
                                  card)
        head.addWidget(self.lbl_boot, 0, Qt.AlignVCenter)
        outer.addLayout(head)

        sep = QFrame()
        sep.setObjectName("SidebarDivider")
        sep.setFrameShape(QFrame.HLine)
        outer.addWidget(sep)

        cores = "—"
        if info.cpu_cores_phys:
            cores = f"{info.cpu_cores_phys} / {info.cpu_cores_log}"
            if info.cpu_freq_mhz:
                cores = f"{cores} · {info.cpu_freq_mhz / 1000:.1f}"
        disk = "—"
        if info.disk_total_gb:
            disk = f"{info.disk_free_gb:.0f} / {info.disk_total_gb:.0f}"

        cols = QHBoxLayout()
        cols.setSpacing(28)

        left = QVBoxLayout()
        left.setSpacing(0)
        right = QVBoxLayout()
        right.setSpacing(0)

        for label, value, unit in (
            ("Процессор", info.cpu_name, ""),
            ("Ядра / потоки", cores, ""),
            ("Видеокарта", info.gpu_name, ""),
            ("Память", f"{info.ram_total_gb:.1f}" if info.ram_total_gb else "—", "ГБ"),
        ):
            self._plain_row(left, label, value, unit)

        for label, value, unit in (
            ("Система", info.os_name, ""),
            ("Разрядность", info.arch, ""),
            ("Диск C:", disk, "ГБ"),
            ("Пользователь", info.username, ""),
        ):
            self._plain_row(right, label, value, unit, last=True)

        cols.addLayout(left, 1)
        cols.addLayout(right, 1)
        outer.addLayout(cols)

        body.addWidget(card)

    # ══ Хелперы вёрстки ══════════════════════════════════════════════════
    def _section(self, text: str) -> QLabel:
        return TextLabel(text, "micro", "dim", self, uppercase=True,
                         object_name="SectionLabel")

    def _card(self, object_name: str = "Card") -> QFrame:
        card = QFrame()
        card.setObjectName(object_name)
        card.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(0)
        return card

    def _row(self, card: QFrame, label: str, hint: str = "", last: bool = False,
             unit: str = "") -> LiveRow:
        """Редакционная строка: подпись слева, крупное число справа.

        Возвращает LiveRow с меткой значения и подписью-пояснением, чтобы
        обновлять строку без пересборки (пересборка мигает раскладкой
        и сбрасывает прокрутку).
        """
        row = QFrame(card)
        row.setObjectName("RowLast" if last else "Row")
        row.setFixedHeight(54)

        lay = QHBoxLayout(row)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)

        texts = QVBoxLayout()
        texts.setSpacing(1)
        texts.addWidget(TextLabel(label, "body-medium", "main", row,
                                  object_name="RowLabel"))
        # Подпись под строкой — просто уточнение к датчику. Писать
        # в неё, почему значения нет, больше не нужно: строки без
        # источника на панели не появляются.
        hint_label = TextLabel(hint, "caption", "dim", row,
                               object_name="RowHint")
        if hint:
            texts.addWidget(hint_label)
        lay.addLayout(texts, 1)

        value = TextLabel("—", "figure", "main", row, tabular=True,
                          object_name="RowValue")
        value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        lay.addWidget(value, 0)

        if unit:
            lay.addWidget(TextLabel(unit, "body", "muted", row,
                                    object_name="RowUnit"), 0)

        card.layout().addWidget(row)
        return LiveRow(row, value)

    def _plain_row(self, lay, label: str, value, unit: str = "",
                   last: bool = False):
        """Строка без правой единицы: характеристики компьютера."""
        row = QFrame()
        row.setObjectName("RowLast" if last else "Row")
        row.setFixedHeight(34)

        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(10)

        h.addWidget(TextLabel(label, "caption", "muted", row,
                              object_name="RowLabel"), 0)

        text = str(value) if value else "—"
        # Роль и имя объекта — текстовые: #RowValue в QSS задан размером
        # в 24 px (шкала крупных чисел), и характеристика вроде
        # «Intel(R) Core(TM) i3-10105F CPU @ 3.70GHz» занимала пол-экрана.
        val = TextLabel(text, "body-medium", "main", row, tabular=True,
                        object_name="SpecValue")
        val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        # Длинное имя процессора обрезаем многоточием, полный текст
        # уходит в подсказку: иначе строка разъезжается по ширине.
        val.setToolTip(text)
        h.addWidget(val, 1)

        if unit:
            h.addWidget(TextLabel(unit, "caption", "dim", row,
                                  object_name="RowUnit"), 0)
        lay.addWidget(row)

    def _toggle_row(self, card: QFrame, label: str, hint: str,
                    initial: bool, callback, last: bool = False):
        row = QFrame(card)
        row.setObjectName("RowLast" if last else "Row")
        row.setFixedHeight(58)

        lay = QHBoxLayout(row)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)

        texts = QVBoxLayout()
        texts.setSpacing(1)
        texts.addWidget(TextLabel(label, "body-medium", "main", row,
                                  object_name="RowLabel"))
        texts.addWidget(TextLabel(hint, "caption", "dim", row,
                                  object_name="RowHint"))
        lay.addLayout(texts, 1)

        toggle = SpringToggle(self, self.theme)
        toggle.set_checked_silent(initial)
        toggle.toggled_with_spring.connect(callback)
        lay.addWidget(toggle, 0, Qt.AlignVCenter)

        card.layout().addWidget(row)
        return toggle

    # ══ Плагины ══════════════════════════════════════════════════════════
    def refresh_plugins(self):
        """Пересобирает ряд карточек плагинов.

        Пересборка идёт по контракту проекта: hide(); setParent(None);
        deleteLater() — takeAt() не отбирает виджет у родителя, и старая
        карточка оставалась висеть поверх новых.
        """
        while self.plugin_row.count():
            item = self.plugin_row.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        shown = 0
        for lp in plugin_loader.active_plugins():
            if not lp.plugin.HAS_DASHBOARD:
                continue
            # Выключенный плагин карточку не рисует
            if not CONFIG.plugin_state(lp.filename).get("enabled", True):
                continue
            # Карточка показывается только по галочке на странице «Плагины»
            if not CONFIG.plugin_on_dashboard(lp.filename):
                continue
            try:
                inner = lp.plugin.get_dashboard_widget(self)
                if inner is None:
                    continue
                self.plugin_row.addWidget(self._wrap_plugin_card(inner))
                shown += 1
            except Exception as e:
                log.warn(f"[ПЛАГИНЫ] Дашборд {lp.filename}: {e}")

        self.plugin_empty.setVisible(shown == 0)
        self.plugin_host.setVisible(shown > 0)
        if shown:
            self.plugin_row.addStretch(1)
        self.pill_plugins.set_text(str(shown))

    def _wrap_plugin_card(self, inner) -> QFrame:
        """Укладывает виджет плагина в карточку единого размера.

        Стиль виджета плагина сбрасывается: старые плагины рисуют себя
        фиксированными цветами старой палитры, из-за чего при смене темы
        выпадали из неё. Внешний вид задаёт карточка дашборда.
        """
        card = QFrame()
        card.setObjectName("Card")
        card.setFixedHeight(PLUGIN_CARD_H)
        card.setFixedWidth(PLUGIN_CARD_W)

        lay = QVBoxLayout(card)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(0)

        inner.setParent(card)
        inner.setStyleSheet("background: transparent; border: none;")
        lay.addWidget(inner)
        return card

    # ══ Живые значения ═══════════════════════════════════════════════════
    def _on_telemetry(self, data: dict):
        """Тик телеметрии: только ЦЕЛЕВЫЕ значения, без своего сглаживания."""
        cpu = data.get("cpu")
        ram = data.get("ram")
        if cpu is not None:
            cpu = float(cpu)
            self.card_cpu.set_value("", numeric=cpu)
            self.card_cpu.push_history(cpu)
        if ram is not None:
            ram = float(ram)
            self.card_ram.set_value("", numeric=ram)
            self.card_ram.push_history(ram)

    def _on_sensors(self, data: dict):
        """Раскладывает замер по строкам панели.

        Показывается только то, что на этой машине действительно есть:
        загрузку видеокарты отдают счётчики Windows у любого вендора,
        температуру — только у NVIDIA, у которой её отдаёт сам драйвер.
        Остальные строки прячутся целиком — для этого в снимке и есть
        флаги готовности.
        """
        snap = data.get("snapshot")
        if snap is None:
            return

        temp_ready = bool(getattr(snap, "gpu_temp_ready", False))
        self._live["gpu_temp"].set_visible(temp_ready)
        if temp_ready:
            self._live["gpu_temp"].set_value(
                self._number(getattr(snap, "gpu_temp", None)))

        load_ready = bool(getattr(snap, "gpu_load_ready", False))
        self._live["gpu_load"].set_visible(load_ready)
        if load_ready:
            self._live["gpu_load"].set_value(
                self._number(getattr(snap, "gpu_load", None)))

    def _tick_slow(self):
        started = getattr(self.mw, "_started_at", None)
        if started is not None:
            self._live["uptime"].set_value(
                format_uptime(time.monotonic() - started)
            )
        self._refresh_files()

    @staticmethod
    def _number(value) -> str:
        if value is None:
            return "—"
        try:
            return f"{float(value):.0f}"
        except (TypeError, ValueError):
            return "—"

    def _refresh_files(self):
        self.card_files.set_value(str(CONFIG.sorter_total_sorted))

    def _on_file_sorted(self, _data: dict):
        self._refresh_files()
        self._sync_state_pill()

    def _sync_state_pill(self):
        enabled = bool(CONFIG.sorter_enabled)
        self.pill_state.set_text("СИСТЕМА АКТИВНА" if enabled
                                 else "СОРТИРОВЩИК ВЫКЛЮЧЕН")
        self.pill_state.set_tone("accent" if enabled else "warn")

    # ══ Модули ═══════════════════════════════════════════════════════════
    def _on_sorter_toggle(self, checked: bool):
        from core.sorter import sorter
        CONFIG.sorter_enabled = checked
        CONFIG.save()
        if checked:
            sorter.start()
        else:
            sorter.stop()
        bus.emit("sorter_toggled", enabled=checked)

    def _on_shade_mod_toggle(self, checked: bool):
        CONFIG.shade_module_on = checked
        CONFIG.save()
        bus.emit("shade_module_toggled", enabled=checked)

    def _on_sorter_external(self, data: dict):
        enabled = data.get("enabled", CONFIG.sorter_enabled)
        self.toggle_sorter.set_checked_silent(enabled)
        self._sync_state_pill()

    def _on_shade_external(self, data: dict):
        self.toggle_shade.set_checked_silent(
            data.get("enabled", CONFIG.shade_module_on)
        )

    # ══ Контракт страницы ════════════════════════════════════════════════
    def apply_compact_mode(self):
        lay = self.layout()
        if lay is not None:
            lay.setContentsMargins(*CONFIG.margins(24, 20, 24, 20))
            lay.setSpacing(CONFIG.spacing(14))
        for widget in (self.plugin_empty,):
            if widget is not None:
                m = widget.layout()
                if m is not None:
                    m.setContentsMargins(*CONFIG.margins(20, 26, 20, 26))

    def apply_theme(self, theme: dict):
        self.theme = theme or {}
        for card in (self.card_cpu, self.card_ram, self.card_files):
            card.apply_theme(self.theme)
        for card, key in ((self.card_cpu, "accent_primary"),
                          (self.card_ram, "accent_purple"),
                          (self.card_files, "accent_warn")):
            card.set_color(self.theme.get(key))
        self.toggle_sorter.apply_theme(self.theme)
        self.toggle_shade.apply_theme(self.theme)
        for label in self.findChildren(TextLabel):
            try:
                label.set_theme(self.theme)
            except Exception:
                pass
        self.plugin_empty.apply_theme(self.theme)
        self._refresh_files()
        self._sync_state_pill()
