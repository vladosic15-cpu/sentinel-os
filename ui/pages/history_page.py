"""
Страница «История» — журнал ядра и сортировщика.

── Что изменилось на этапе 3 ────────────────────────────────────────────
1. Путь к журналу больше НЕ печатается полностью. Раньше подзаголовок
   показывал реальный путь вида …\\Users\\<имя-аккаунта>\\AppData\\Roaming\\
   SentinelOS\\sentinel.log: имя пользователя утекало в скриншоты и в
   переписку при разборе проблем, хотя в интерфейсе оно не нужно.
   В интерфейсе — шаблон %APPDATA%\\SentinelOS\\sentinel.log, реальный
   путь остался в подсказке кнопки «Открыть файл».
2. Появились фильтр по тексту и счётчик строк. Журнал за день — тысячи
   строк, и найти в нём «чем закончился плагин» без фильтра невозможно.
3. Очистка журнала спрашивает подтверждение своим окном
   (SentinelDialog), а не QMessageBox: системный диалог посреди тёмного
   окна выглядит чужеродно, а случайное нажатие стирало журнал молча.

Публичное API: apply_theme(), apply_compact_mode(), refresh().
"""
from __future__ import annotations

import os

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QHBoxLayout, QLineEdit, QPlainTextEdit, QPushButton, QSizePolicy,
    QVBoxLayout, QWidget,
)

from core.config import CONFIG
from core.logger import log
from core.paths import LOG_FILE
from ui.widgets.dialog import SentinelDialog
from ui.widgets.icons import glyph_color, icon
from ui.widgets.typography import TextLabel


# Сколько последних строк журнала показывать: больше — уже не читается,
# а QPlainTextEdit начинает заметно тормозить при прокрутке.
TAIL_LINES = 2000
ICON_PX = 15

LOG_LABEL = r"%APPDATA%\SentinelOS\sentinel.log"


class HistoryPage(QWidget):
    def __init__(self, main_window, theme):
        super().__init__()
        self.mw = main_window
        self.theme = theme or {}
        self._lines: list = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(*CONFIG.margins(24, 20, 24, 20))
        outer.setSpacing(CONFIG.spacing(14))

        head = QHBoxLayout()
        head.setSpacing(12)

        titles = QVBoxLayout()
        titles.setSpacing(2)
        self.lbl_title = TextLabel("История", "title", "main", self,
                                   object_name="PageTitle")
        titles.addWidget(self.lbl_title)
        self.lbl_sub = TextLabel(f"Журнал работы · {LOG_LABEL}", "subtitle",
                                 "muted", self, object_name="PageSubtitle")
        titles.addWidget(self.lbl_sub)
        head.addLayout(titles, 1)

        self.pill_lines = TextLabel("0 СТРОК", "micro", "accent", self,
                                    uppercase=True, object_name="CountPill")
        self.pill_lines.setAlignment(Qt.AlignCenter)
        head.addWidget(self.pill_lines, 0, Qt.AlignVCenter)

        self.pill_size = TextLabel("0 КБ", "micro", "dim", self,
                                   uppercase=True, object_name="CountPill")
        self.pill_size.setAlignment(Qt.AlignCenter)
        head.addWidget(self.pill_size, 0, Qt.AlignVCenter)

        outer.addLayout(head)

        # ── Панель управления журналом ───────────────────────────────────
        bar = QHBoxLayout()
        bar.setSpacing(10)

        self.ed_filter = QLineEdit()
        self.ed_filter.setPlaceholderText("Фильтр по тексту журнала...")
        self.ed_filter.setClearButtonEnabled(True)
        self.ed_filter.textChanged.connect(self._apply_filter)
        bar.addWidget(self.ed_filter, 1)

        self.btn_refresh = QPushButton("Обновить")
        self.btn_refresh.setCursor(Qt.PointingHandCursor)
        self.btn_refresh.setIconSize(QSize(ICON_PX, ICON_PX))
        self.btn_refresh.clicked.connect(self.refresh)
        bar.addWidget(self.btn_refresh)

        self.btn_open = QPushButton("Открыть файл")
        self.btn_open.setCursor(Qt.PointingHandCursor)
        self.btn_open.setIconSize(QSize(ICON_PX, ICON_PX))
        self.btn_open.setToolTip(str(LOG_FILE))
        self.btn_open.clicked.connect(self._open_log)
        bar.addWidget(self.btn_open)

        self.btn_clear = QPushButton("Очистить")
        self.btn_clear.setObjectName("DangerBtn")
        self.btn_clear.setCursor(Qt.PointingHandCursor)
        self.btn_clear.setIconSize(QSize(ICON_PX, ICON_PX))
        self.btn_clear.setToolTip("Стереть содержимое журнала. "
                                  "Файл остаётся на месте.")
        self.btn_clear.clicked.connect(self._clear)
        bar.addWidget(self.btn_clear)

        outer.addLayout(bar)

        # ── Сам журнал ───────────────────────────────────────────────────
        self.view = QPlainTextEdit()
        self.view.setReadOnly(True)
        self.view.setObjectName("LogView")
        self.view.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        outer.addWidget(self.view, 1)

        self.apply_theme(self.theme)
        self.refresh()

    # ══ Данные ═══════════════════════════════════════════════════════════
    def refresh(self):
        """Перечитывает журнал. Возвращает число прочитанных строк."""
        try:
            if not LOG_FILE.exists():
                self._lines = []
                self.view.setPlainText("(журнал пуст)")
                self._sync_pills()
                return 0
            text = LOG_FILE.read_text(encoding="utf-8", errors="ignore")
            self._lines = text.splitlines()[-TAIL_LINES:]
            self._apply_filter()
            self._sync_pills()
            return len(self._lines)
        except Exception as e:
            self.view.setPlainText(f"Ошибка чтения журнала: {e}")
            self._lines = []
            self._sync_pills()
            return 0

    def _apply_filter(self):
        needle = (self.ed_filter.text() or "").strip().lower()
        lines = self._lines
        if needle:
            lines = [ln for ln in lines if needle in ln.lower()]

        self.view.setPlainText("\n".join(lines))
        cursor = self.view.textCursor()
        cursor.movePosition(QTextCursor.End)
        self.view.setTextCursor(cursor)
        self.pill_lines.set_text(f"{len(lines)} СТРОК")

    def _sync_pills(self):
        try:
            size = LOG_FILE.stat().st_size if LOG_FILE.exists() else 0
        except OSError:
            size = 0
        self.pill_size.set_text(self._human_size(size))

    @staticmethod
    def _human_size(size: int) -> str:
        if size < 1024:
            return f"{size} Б"
        if size < 1024 * 1024:
            return f"{size / 1024:.0f} КБ"
        return f"{size / (1024 * 1024):.1f} МБ"

    # ══ Действия ═════════════════════════════════════════════════════════
    def _clear(self):
        answer = SentinelDialog.confirm(
            self,
            "Очистить журнал",
            "Содержимое файла журнала будет стёрто. Файл останется "
            "на месте и будет заполняться дальше.\n\n"
            "Очистить журнал сейчас?",
            ok_text="Очистить",
            cancel_text="Отмена",
            kind="warn",
            danger=True,
            theme=self.theme,
        )
        if not answer:
            return
        try:
            LOG_FILE.write_text("", encoding="utf-8")
            self.refresh()
            log.warn("[ЖУРНАЛ] Журнал очищен пользователем.")
            self.mw.toast("Журнал очищен", kind="ok", title="ИСТОРИЯ")
        except Exception as e:
            self.mw.toast(f"Не удалось очистить журнал: {e}", kind="err",
                          title="ИСТОРИЯ")

    def _open_log(self):
        target = LOG_FILE if LOG_FILE.exists() else LOG_FILE.parent
        try:
            os.startfile(str(target))
        except Exception as e:
            self.mw.toast(f"Не удалось открыть: {e}", kind="err",
                          title="ИСТОРИЯ")

    # ══ Контракт страницы ════════════════════════════════════════════════
    def apply_compact_mode(self):
        lay = self.layout()
        if lay is not None:
            lay.setContentsMargins(*CONFIG.margins(24, 20, 24, 20))
            lay.setSpacing(CONFIG.spacing(14))

    def apply_theme(self, theme):
        self.theme = theme or {}
        self.btn_refresh.setIcon(icon("refresh", glyph_color(self.theme, "dim"),
                                      ICON_PX))
        self.btn_open.setIcon(icon("external", glyph_color(self.theme, "dim"),
                                   ICON_PX))
        self.btn_clear.setIcon(icon("trash", glyph_color(self.theme, "danger"),
                                    ICON_PX))
        for label in self.findChildren(TextLabel):
            try:
                label.set_theme(self.theme)
            except Exception:
                pass
