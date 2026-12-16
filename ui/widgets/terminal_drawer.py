"""
Выдвижной терминал внизу окна.

Сверху — кнопка-заголовок со стрелкой. Клик — развернуть/свернуть.
Внутри: QPlainTextEdit (лог) + QLineEdit (ввод команд).

Панель живёт ПОВЕРХ контента: при раскрытии страница не сжимается.

── Что изменилось на этапе 3 ────────────────────────────────────────────
1. Цвета берутся из темы. Раньше здесь были зашиты значения старой
   палитры (#00f0ff, #ff2a6d, #10b981, #facc15, #475569) — они и были
   причиной того, что терминал не менялся вместе с темой.
2. Шрифты — из шкалы fonts.py в пикселях. Consolas из жёсткой строки и
   размеры в пунктах давали ДРУГОЙ оптический размер, чем у остального
   интерфейса, на мониторах с масштабом 125–150 %.
3. В заголовке — векторные глифы chevron-up / chevron-down вместо
   системных «▲/▼»: эти символы есть не во всех шрифтах, и на части
   систем оставался квадрат-заменитель.
4. Раскрытие анимируется по ВЫСОТЕ, а не рывком. Кадры анимации
   сообщаются наружу сигналом geometry_changed: панель позиционируется
   вручную (поверх контента), и без этого она прыгала бы в конечное
   положение сразу, а высоту набирала потом.

Публичное API сохранено: toggle / set_expanded / clear / append_line /
apply_theme, сигналы command_submitted и expanded_changed, поля
log и input, подписка на log_bus.new_line (_on_log_line).
"""
from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import (
    Property, QEasingCurve, QPropertyAnimation, Qt, Signal,
)
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QHBoxLayout, QLineEdit, QPlainTextEdit, QPushButton, QVBoxLayout,
    QWidget,
)

from core.config import CONFIG
from core.logger import log_bus
from ui.theme import motion
from ui.theme.themes import color as theme_color
from ui.widgets.icons import IconButton
from ui.widgets.typography import TextLabel

# Высота полосы заголовка в свёрнутом виде.
COLLAPSED_H = 34
# Длительность раскрытия. Быстрее 180 мс панель «щёлкает», медленнее
# 320 мс — мешает работать: терминал открывают по делу.
EXPAND_MS = 240
# Разумный предел высоты раскрытой панели: больше — перекрывает страницу.
MAX_EXPAND_H = 720

LEVEL_TONES = {
    "INFO": "log_info",
    "OK":   "log_ok",
    "WARN": "log_warn",
    "ERR":  "log_err",
    "SYS":  "log_sys",
}


class TerminalDrawer(QWidget):
    command_submitted = Signal(str)
    expanded_changed  = Signal(bool)
    # Кадр анимации высоты: главное окно переставляет панель по этому
    # сигналу, иначе она едет «внутри себя», оставаясь на месте.
    geometry_changed  = Signal()

    def __init__(self, parent=None, theme=None):
        super().__init__(parent)
        self.setObjectName("TerminalDrawer")

        self._t = theme or {}
        # Панель ВСЕГДА стартует свёрнутой и невидимой, даже если
        # в конфиге сохранено раскрытое состояние: CONFIG.terminal_open
        # помнит состояние текущего запуска, но при следующем старте
        # терминал не должен появляться сам (см. замечание «терминал
        # по умолчанию закрыт»). Раскрывается он только кнопкой
        # в статус-строке.
        self._expanded = False
        self._history = []
        self._history_idx = -1
        self._h = COLLAPSED_H

        self.setFixedHeight(COLLAPSED_H)
        self.setAttribute(Qt.WA_StyledBackground, True)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # ── Заголовок ──────────────────────────────────────────────────
        head = QWidget()
        head.setObjectName("TerminalHead")
        head.setFixedHeight(COLLAPSED_H)
        head.setAttribute(Qt.WA_StyledBackground, True)
        head_lay = QHBoxLayout(head)
        head_lay.setContentsMargins(8, 0, 10, 0)
        head_lay.setSpacing(10)

        self.btn_toggle = IconButton(
            "chevron-up", "ТЕРМИНАЛ", box=(None, 26), icon_size=15, radius=6,
            variant="ghost", text_size=8.4, letter_spacing=1.2,
            tooltip="Развернуть или свернуть терминал",
        )
        self.btn_toggle.set_theme(self._t)
        self.btn_toggle.clicked.connect(self.toggle)
        head_lay.addWidget(self.btn_toggle)

        head_lay.addStretch(1)

        self.lbl_hint = TextLabel("help — список команд", "micro", "dim", head,
                                  uppercase=False)
        head_lay.addWidget(self.lbl_hint, 0, Qt.AlignVCenter)

        outer.addWidget(head)

        # ── Тело: лог + строка ввода ────────────────────────────────────
        # Тело собрано в отдельный виджет: при сворачивании его можно
        # спрятать целиком, и дети не торчат за пределы низкой панели.
        self.body = QWidget()
        body_lay = QVBoxLayout(self.body)
        body_lay.setContentsMargins(0, 0, 0, 0)
        body_lay.setSpacing(0)

        self.log = QPlainTextEdit()
        self.log.setObjectName("TerminalLog")
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(2000)
        body_lay.addWidget(self.log, 1)

        self.input_row = QWidget()
        in_lay = QHBoxLayout(self.input_row)
        in_lay.setContentsMargins(10, 4, 10, 8)
        in_lay.setSpacing(8)

        # Промпт намеренно нейтральный: имя скрытого режима не должно
        # светиться в интерфейсе, иначе это уже не пасхалка.
        self.prompt = TextLabel("sentinel:~$", "code", "accent", self.input_row)
        in_lay.addWidget(self.prompt, 0, Qt.AlignVCenter)

        self.input = QLineEdit()
        self.input.setObjectName("TerminalInput")
        self.input.setPlaceholderText("Введите команду (help)...")
        self.input.returnPressed.connect(self._on_submit)
        self.input.installEventFilter(self)
        in_lay.addWidget(self.input, 1)

        self.btn_clear = QPushButton("Очистить")
        self.btn_clear.setObjectName("TerminalMini")
        self.btn_clear.setCursor(Qt.PointingHandCursor)
        self.btn_clear.setToolTip("Очистить вывод терминала")
        self.btn_clear.clicked.connect(self.clear)
        in_lay.addWidget(self.btn_clear)

        body_lay.addWidget(self.input_row)
        outer.addWidget(self.body, 1)

        self.body.setVisible(self._expanded)

        # ── Анимация высоты ─────────────────────────────────────────────
        self._anim = QPropertyAnimation(self, b"drawer_height", self)
        self._anim.setDuration(EXPAND_MS)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.finished.connect(self._on_anim_finished)

        self.apply_theme(self._t)

        # Сохранённое состояние НЕ применяется: см. выше — панель
        # всегда стартует свёрнутой, невидимой и без движения
        # при запуске.
        self._settle_visibility()

        # Подписка на логи ядра
        log_bus.new_line.connect(self._on_log_line)

    # ── Анимируемая высота ──────────────────────────────────────────────
    def _get_drawer_height(self) -> int:
        return self._h

    def _set_drawer_height(self, value: int):
        h = max(COLLAPSED_H, int(value))
        if h == self._h:
            return
        self._h = h
        self.setFixedHeight(h)
        # Кадр анимации: панель позиционируется вручную, ей нужно
        # пересчитать свою геометрию на каждом шаге.
        self.geometry_changed.emit()

    drawer_height = Property(int, _get_drawer_height, _set_drawer_height)

    # ── Публичное ───────────────────────────────────────────────────────
    def apply_theme(self, theme: dict):
        self._t = theme or {}
        self.prompt.set_theme(self._t)
        self.prompt.set_tone("accent")
        self.lbl_hint.set_theme(self._t)
        self.btn_toggle.set_theme(self._t)

    def toggle(self):
        self.set_expanded(not self._expanded)

    def _target_height(self) -> int:
        return max(COLLAPSED_H + 40,
                   min(MAX_EXPAND_H,
                       int(getattr(CONFIG, "terminal_height", 280))))

    def set_expanded(self, expanded: bool):
        """Раскрывает или сворачивает панель с анимацией высоты."""
        expanded = bool(expanded)
        target = self._target_height() if expanded else COLLAPSED_H

        self._expanded = expanded
        self._sync_header()

        # Свёрнутая панель не видна ВООБЩЕ: полоса «ТЕРМИНАЛ» по низу
        # была вторым способом раскрыть её — рядом с кнопкой
        # в статус-строке это дублировало друг друга.
        if expanded:
            self.setVisible(True)
            self.body.setVisible(True)

        # Длительность берётся из настройки на каждом вызове: выключение
        # анимаций действует сразу, без перезапуска.
        self._anim.stop()
        self._anim.setStartValue(int(self._h))
        self._anim.setEndValue(int(target))
        self._anim.setDuration(motion.ms(EXPAND_MS))

        if not motion.enabled():
            # С нулевой длительностью «finished» приходит не всегда:
            # конечное состояние ставится явно.
            self._set_drawer_height(int(target))
            self._settle_visibility()
        else:
            self._anim.start()

        self.expanded_changed.emit(expanded)

    def clear(self):
        self.log.clear()

    def append_line(self, level: str, message: str):
        color = theme_color(self._t.get(LEVEL_TONES.get(level, ""), None),
                            self._t.get("term_fg", "#C9CDD4"))
        time_color = theme_color(self._t.get("log_time"), "#5C6169")

        ts = datetime.now().strftime("%H:%M:%S")
        html = (
            f'<span style="color:{time_color.name()};">[{ts}] </span>'
            f'<span style="color:{color.name()};">{self._esc(message)}</span>'
        )
        self.log.appendHtml(html)

        cur = self.log.textCursor()
        cur.movePosition(QTextCursor.End)
        self.log.setTextCursor(cur)

    # ── Внутреннее ──────────────────────────────────────────────────────
    def _sync_header(self):
        self.btn_toggle.set_icon("chevron-down" if self._expanded
                                 else "chevron-up")
        self.btn_toggle.setToolTip(
            "Свернуть терминал" if self._expanded
            else "Развернуть терминал"
        )
        self.lbl_hint.setVisible(not self._expanded)

    def _settle_visibility(self):
        """Доводит видимость до состояния _expanded после анимации.

        Тело показывается сразу при раскрытии и прячется по окончании
        сворачивания: так содержимое проявляется вместе с высотой,
        а не «прыгает» готовым в последний момент. Когда панель
        свёрнута, она прячется целиком — от неё не остаётся полосы
        с заголовком.
        """
        if self._expanded:
            self.setVisible(True)
            self.body.setVisible(True)
            return
        self.body.setVisible(False)
        self.setVisible(False)

    def _on_anim_finished(self):
        self._settle_visibility()
        if self._expanded:
            self.input.setFocus()
        self.geometry_changed.emit()

    def _on_log_line(self, level: str, message: str):
        self.append_line(level, message)

    def _on_submit(self):
        text = self.input.text().strip()
        if not text:
            return
        self.input.clear()
        self._history.append(text)
        self._history_idx = -1
        self.append_line("SYS", f"sentinel:~$ {text}")
        self.command_submitted.emit(text)

    def eventFilter(self, obj, ev):
        if obj is self.input and ev.type() == ev.Type.KeyPress:
            if ev.key() == Qt.Key_Up:
                if self._history:
                    if self._history_idx == -1:
                        self._history_idx = len(self._history) - 1
                    else:
                        self._history_idx = max(0, self._history_idx - 1)
                    self.input.setText(self._history[self._history_idx])
                return True
            if ev.key() == Qt.Key_Down:
                if self._history and self._history_idx >= 0:
                    self._history_idx = min(len(self._history) - 1,
                                            self._history_idx + 1)
                    self.input.setText(self._history[self._history_idx])
                return True
        return super().eventFilter(obj, ev)

    @staticmethod
    def _esc(s: str) -> str:
        return (s.replace("&", "&amp;")
                 .replace("<", "&lt;")
                 .replace(">", "&gt;")
                 .replace("\n", "<br>"))
