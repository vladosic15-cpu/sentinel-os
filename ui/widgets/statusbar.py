"""
Статус-строка Sentinel OS — 26 px по низу окна.

Зачем она появилась:
Раньше живые показатели (CPU, RAM) висели в шапке окна чипом «СИСТЕМА
АКТИВНА» и перерисовывались каждые 800 мс. Шапка из-за этого мигала
цифрами, а статус «активно / не активно» ничего не сообщал. Теперь шапка
отвечает только на вопрос «где я» (знак, название раздела), а всё живое
собрано в одну полосу 26 px внизу: там цифры уместны и не мешают.

Ключи показателей — капсовые метки (роль micro), значения — табличные
цифры: без tnum число дрожит по ширине на каждом тике телеметрии
(«7%» и «11%» разной ширины), и строка выглядит неряшливо.

Строка сама подписывается на шину («telemetry_update», «sensors_update»)
и сама считает аптайм — главному окну не нужно помнить про её тики.

Публичное API:
    StatusBar(parent, theme, started_at)
    set_cpu / set_ram / set_temp / set_uptime / set_sorter / set_value
    set_terminal_open(bool) / set_inspector_open(bool) / apply_theme(theme)
Сигналы: terminal_clicked, inspector_clicked.
"""
from __future__ import annotations

import time

from PySide6.QtCore import (
    Property, QEasingCurve, QPropertyAnimation, Qt, QTimer, Signal,
)
from PySide6.QtWidgets import QFrame, QHBoxLayout, QWidget

from core.event_bus import bus
from ui.theme import motion, qss
from ui.theme.themes import color as theme_color
from ui.widgets.icons import IconButton, IconLabel
from ui.widgets.typography import TextLabel, tone_color


def format_uptime(seconds: float) -> str:
    """«04:12:07» или «2 д 04:12», если приложение работает больше суток."""
    try:
        total = max(0, int(seconds))
    except Exception:
        return "—"
    days, rest = divmod(total, 86400)
    hours, rest = divmod(rest, 3600)
    minutes, secs = divmod(rest, 60)
    if days:
        return f"{days} д {hours:02d}:{minutes:02d}"
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def format_temp(value) -> str:
    if value is None:
        return "—"
    try:
        return f"{float(value):.0f}°"
    except Exception:
        return "—"


class StatusSegment(QWidget):
    """Один показатель: капсовая метка слева, значение справа.

    Числовые показатели (CPU, RAM) перетекают плавно. Правило то же,
    что у карточки метрики: анимация ОДНА на показатель и на каждом
    новом значении перезапускается от текущего показанного числа.
    Пересоздание анимации на каждом тике 800 мс давало наложение
    кадров — цифры в статус-строке дёргались.
    """

    NUMERIC_MS = 480
    NUMERIC_EPS = 0.2

    def __init__(self, key: str, parent=None, theme=None, value: str = "—",
                 icon: str = "", icon_role: str = "dim", value_width: int = 0,
                 numeric: bool = False, unit: str = "", decimals: int = 0):
        super().__init__(parent)
        self._theme = theme or {}
        self._key = key
        self._tone = "muted"
        self._numeric = bool(numeric)
        self._unit = unit
        self._decimals = int(decimals)
        self._shown = 0.0
        self._has_number = False

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        self.icon = None
        if icon:
            self.icon = IconLabel(icon, self, size=8,
                                  color_value=tone_color(self._theme, icon_role))
            lay.addWidget(self.icon, 0, Qt.AlignVCenter)

        self.lbl_key = TextLabel(key, "micro", "dim", self, uppercase=True,
                                 object_name="StatusKey")
        lay.addWidget(self.lbl_key, 0, Qt.AlignVCenter)

        self.lbl_value = TextLabel(value, "caption", "muted", self, tabular=True,
                                   object_name="StatusValue")
        if value_width:
            # Фиксированная ширина значения: цифры меняются, а метки
            # соседних показателей не должны от этого съезжать.
            self.lbl_value.setFixedWidth(int(value_width))
        lay.addWidget(self.lbl_value, 0, Qt.AlignVCenter)

        # Одна анимация на показатель, создаётся всегда: даже текстовые
        # сегменты дёшевы, а ветвление по типу здесь только мешало бы
        # (температуры и аптайм ставятся текстом, CPU и RAM — числом).
        self._anim = QPropertyAnimation(self, b"shown", self)
        self._anim.setDuration(motion.ms(self.NUMERIC_MS))
        self._anim.setEasingCurve(QEasingCurve.OutCubic)

    # ── Публичное ────────────────────────────────────────────────────────
    # ── Анимируемое значение ───────────────────────────────
    def _get_shown(self) -> float:
        return self._shown

    def _set_shown(self, value: float):
        self._shown = float(value)
        self.lbl_value.set_text(self._format(self._shown))

    shown = Property(float, _get_shown, _set_shown)

    def _format(self, value: float) -> str:
        return f"{value:.{self._decimals}f}{self._unit}"

    def set_number(self, value, tone: str = "", unit: str = None):
        """Числовое значение: перетекает от текущего показанного."""
        if unit is not None:
            self._unit = unit
        self._numeric = True

        try:
            target = float(value)
        except (TypeError, ValueError):
            self.set_value("—")
            return

        if tone:
            self.set_tone(tone)

        if not self._has_number:
            # Первое значение — сразу: анимация от нуля при старте
            # приложения выглядит как врущий прибор.
            self._has_number = True
            self._anim.stop()
            self._shown = target
            self.lbl_value.set_text(self._format(target))
            return

        if abs(target - self._shown) < self.NUMERIC_EPS:
            return
        # Длительность читается на каждом старте: галочка «Анимации
        # интерфейса» действует сразу, без перезапуска.
        self._anim.setDuration(motion.ms(self.NUMERIC_MS))
        self._anim.stop()
        self._anim.setStartValue(float(self._shown))
        self._anim.setEndValue(float(target))
        self._anim.start()

    def set_value(self, value: str, tone: str = ""):
        """Текстовое значение: температуры, аптайм, состояние."""
        self._numeric = False
        self.lbl_value.set_text(str(value))
        if tone:
            self.set_tone(tone)

    def set_tone(self, tone: str):
        self._tone = tone
        self.lbl_value.set_tone(tone)

    def set_icon_role(self, role: str):
        if self.icon is not None:
            self.icon.set_color(tone_color(self._theme, role))

    def apply_theme(self, theme: dict):
        self._theme = theme or {}
        self.lbl_key.set_theme(self._theme)
        self.lbl_value.set_theme(self._theme)
        if self.icon is not None:
            self.icon.set_color(
                tone_color(
                    self._theme,
                    "second" if self._tone == "second" else
                    ("danger" if self._tone == "danger" else
                     ("warn" if self._tone == "warn" else "dim")),
                )
            )
        self.update()


class StatusBar(QWidget):
    """Полоса живых показателей по низу окна."""

    terminal_clicked = Signal()
    inspector_clicked = Signal()

    def __init__(self, parent=None, theme=None, started_at: float | None = None):
        super().__init__(parent)
        self.setObjectName("StatusBar")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFixedHeight(qss.STATUSBAR_H)

        self._theme = theme or {}
        self._started_at = float(started_at if started_at is not None
                                 else time.monotonic())
        self._sorter_enabled = False
        self._sorter_total = 0
        self._cpu: float | None = None
        self._ram: float | None = None
        self._temp_gpu = None

        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 0, 10, 0)
        lay.setSpacing(0)

        self.seg_cpu = StatusSegment("CPU", self, self._theme, "—",
                                     value_width=44, numeric=True, unit="%")
        self.seg_ram = StatusSegment("RAM", self, self._theme, "—",
                                     value_width=44, numeric=True, unit="%")
        self.seg_temp = StatusSegment("ТЕМП", self, self._theme, "—",
                                      value_width=72)
        self.seg_uptime = StatusSegment("АПТАЙМ", self, self._theme, "—",
                                        value_width=76)
        self.seg_sorter = StatusSegment("СОРТИРОВЩИК", self, self._theme,
                                        "ВЫКЛ", icon="dot",
                                        icon_role="dim", value_width=96)

        self._segments = (self.seg_cpu, self.seg_ram, self.seg_temp,
                          self.seg_uptime, self.seg_sorter)

        for index, seg in enumerate(self._segments):
            lay.addWidget(seg, 0, Qt.AlignVCenter)
            if index < len(self._segments) - 1:
                lay.addWidget(self._separator(), 0, Qt.AlignVCenter)

        lay.addStretch(1)

        # Управление каркасом — ОДНО место, по низу окна. Раньше эти же
        # две кнопки дублировались в шапке: две «Ctrl K» на экране
        # одновременно (см. замечание «зачем 2 контрол к на экране»).
        self.btn_inspector = IconButton(
            "layers", box=(26, 20), icon_size=14, radius=5,
            variant="ghost", checkable=True,
            tooltip="Показать или скрыть панель «Обзор» справа",
        )
        self.btn_inspector.set_theme(self._theme)
        self.btn_inspector.clicked.connect(self.inspector_clicked.emit)
        lay.addWidget(self.btn_inspector, 0, Qt.AlignVCenter)

        self.btn_terminal = IconButton(
            "terminal", box=(26, 20), icon_size=14, radius=5,
            variant="ghost", checkable=True,
            tooltip="Показать или скрыть терминал",
        )
        self.btn_terminal.set_theme(self._theme)
        self.btn_terminal.clicked.connect(self.terminal_clicked.emit)
        lay.addWidget(self.btn_terminal, 0, Qt.AlignVCenter)

        # ── Свои тики и подписки ─────────────────────────────────────────
        self._uptime_timer = QTimer(self)
        self._uptime_timer.timeout.connect(self._tick_uptime)
        self._uptime_timer.start(1000)
        self._tick_uptime()

        bus.on("telemetry_update", self._on_telemetry)
        bus.on("sensors_update", self._on_sensors)
        bus.on("file_sorted", self._on_file_sorted)

        self.apply_theme(self._theme)

    # ── Показатели ───────────────────────────────────────────────────────
    def set_cpu(self, percent):
        """Значение CPU: число перетекает одной анимацией сегмента."""
        self._cpu = percent
        try:
            self.seg_cpu.set_number(float(percent),
                                    self._load_tone(percent, 75, 90))
        except (TypeError, ValueError):
            self.seg_cpu.set_value("—", "muted")

    def set_ram(self, percent):
        self._ram = percent
        try:
            self.seg_ram.set_number(float(percent),
                                    self._load_tone(percent, 80, 92))
        except (TypeError, ValueError):
            self.seg_ram.set_value("—", "muted")

    def set_temp(self, snapshot=None, gpu=None):
        """Температура видеокарты. Принимает и SensorsSnapshot, и число.

        Только видеокарта: температуру процессора на Windows отдают
        лишь программы со своим драйвером. Нет датчика — сегмент
        прячется целиком: прочерк в статусной строке читается как
        поломка программы.
        """
        if snapshot is not None:
            gpu = getattr(snapshot, "gpu_temp", gpu)
        self._temp_gpu = gpu

        if gpu is None:
            self.seg_temp.setVisible(False)
            return
        self.seg_temp.setVisible(True)
        self.seg_temp.set_value(format_temp(gpu), self._temp_tone(gpu))

    def set_uptime(self, seconds: float):
        self.seg_uptime.set_value(format_uptime(seconds))

    def set_sorter(self, enabled: bool, total: int | None = None):
        self._sorter_enabled = bool(enabled)
        if total is not None:
            try:
                self._sorter_total = int(total)
            except (TypeError, ValueError):
                self._sorter_total = 0
        state = "ВКЛ" if self._sorter_enabled else "ВЫКЛ"
        self.seg_sorter.set_value(f"{state} · {self._sorter_total}")
        self.seg_sorter.set_tone("second" if self._sorter_enabled else "muted")
        self.seg_sorter.set_icon_role("second" if self._sorter_enabled else "dim")

    def set_value(self, key: str, value: str, tone: str = ""):
        """Прямая установка по имени показателя (для плагинов и страниц)."""
        seg = {
            "cpu": self.seg_cpu,
            "ram": self.seg_ram,
            "temp": self.seg_temp,
            "temps": self.seg_temp,
            "uptime": self.seg_uptime,
            "sorter": self.seg_sorter,
        }.get(str(key).lower())
        if seg is not None:
            seg.set_value(value, tone)

    def set_terminal_open(self, open_: bool):
        self.btn_terminal.setChecked(bool(open_))

    def set_inspector_open(self, open_: bool):
        self.btn_inspector.setChecked(bool(open_))

    # ── Тема и оформление ────────────────────────────────────────────────
    def apply_theme(self, theme: dict):
        self._theme = theme or {}
        for seg in self._segments:
            seg.apply_theme(self._theme)
        self.btn_terminal.set_theme(self._theme)
        self.btn_inspector.set_theme(self._theme)
        for sep in self.findChildren(QFrame):
            if sep.objectName() == "StatusSeparator":
                sep.setStyleSheet(self._separator_css())
        self.update()

    # ── Внутреннее ───────────────────────────────────────────────────────
    def _separator(self) -> QFrame:
        """Волосяной разделитель между показателями: 1 px в высоту полосы
        читается как «здесь заканчивается один показатель», а точка-буллет
        выглядела бы как часть подписи."""
        sep = QFrame(self)
        sep.setObjectName("StatusSeparator")
        sep.setFixedSize(1, 12)
        sep.setStyleSheet(self._separator_css())
        return sep

    def _separator_css(self) -> str:
        # Цвет берётся как есть: tint() ЗАДАЁТ альфу заново, поэтому
        # tint(border_soft, 1.0) делал разделители сплошными белыми
        # полосами вместо волосяных линий в 4.5 %.
        edge = theme_color(self._theme.get("border_soft"), "#2A2D34")
        return "background: rgba({}, {}, {}, {});".format(
            edge.red(), edge.green(), edge.blue(), edge.alpha()
        )

    @staticmethod
    def _load_tone(value, warn_at: float, danger_at: float) -> str:
        try:
            v = float(value)
        except (TypeError, ValueError):
            return "muted"
        if v >= danger_at:
            return "danger"
        if v >= warn_at:
            return "warn"
        return "muted"

    @staticmethod
    def _temp_tone(value) -> str:
        try:
            peak = float(value)
        except (TypeError, ValueError):
            return "muted"
        if peak >= 90:
            return "danger"
        if peak >= 78:
            return "warn"
        return "muted"

    def _tick_uptime(self):
        self.set_uptime(time.monotonic() - self._started_at)

    def _on_telemetry(self, data: dict):
        if data.get("cpu") is not None:
            self.set_cpu(data.get("cpu"))
        if data.get("ram") is not None:
            self.set_ram(data.get("ram"))

    def _on_sensors(self, data: dict):
        self.set_temp(data.get("snapshot"))

    def _on_file_sorted(self, data: dict):
        total = data.get("total")
        if total is None:
            self._sorter_total += 1
            total = self._sorter_total
        self.set_sorter(self._sorter_enabled, total)
