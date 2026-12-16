"""
Пример плагина: карточка на дашборде.
Показывает время работы приложения.

Важно: цвета берём ТОЛЬКО из темы через apply_theme().
Дашборд сам оборачивает виджет плагина в карточку и задаёт рамку,
поэтому здесь не нужны ни рамки, ни фоновые заливки.
"""
import time

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from plugins.base import SentinelPlugin


class UptimePlugin(SentinelPlugin):
    NAME        = "Время работы"
    VERSION     = "1.0"
    AUTHOR      = "Sentinel OS"
    DESCRIPTION = "Показывает, сколько Sentinel OS уже работает в этой сессии"
    ICON        = "⏱"

    HAS_DASHBOARD = True
    # Карточка этого плагина полезна сразу — показываем её по умолчанию
    # (галочку на странице «Плагины» можно снять).
    DEFAULT_ON_DASHBOARD = True
    HOT_RELOAD    = True

    def __init__(self):
        self._start_ts = time.time()
        self._label = None
        self._timer = None
        self._theme = {}

    def on_load(self, app):
        self._start_ts = time.time()

    def get_dashboard_widget(self, parent):
        host = QWidget(parent)
        lay = QVBoxLayout(host)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(6)

        title = QLabel("⏱  ВРЕМЯ РАБОТЫ")
        title.setObjectName("PluginCardTitle")
        lay.addWidget(title)

        self._label = QLabel("0с")
        self._label.setObjectName("PluginCardValue")
        lay.addWidget(self._label)

        lay.addStretch()

        # Тикаем каждую секунду
        self._timer = QTimer(host)
        self._timer.timeout.connect(self._tick)
        self._timer.start(1000)

        self._tick()
        return host

    def _tick(self):
        if self._label is None:
            return
        sec = int(time.time() - self._start_ts)
        h, rem = divmod(sec, 3600)
        m, s = divmod(rem, 60)
        if h > 0:
            text = f"{h}ч {m:02d}м {s:02d}с"
        elif m > 0:
            text = f"{m}м {s:02d}с"
        else:
            text = f"{s}с"
        self._label.setText(text)

    def on_unload(self):
        if self._timer is not None:
            self._timer.stop()
            self._timer = None
        self._label = None
