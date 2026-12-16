"""
Пример плагина: счётчик отсортированных файлов.
Слушает событие file_sorted и показывает статистику на странице.

Важно: цвета берём ТОЛЬКО из темы. Никаких хардкод-hex,
иначе при смене темы страница выпадет из палитры.

Здесь же показано, как страница плагина реагирует на компактный
режим: отступы пересчитываются через CONFIG.margins(), а не
задаются числами. Без этого галочка «Компактный режим»
в настройках не влияла бы на страницу плагина.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QLabel, QFrame,
)

from core.config import CONFIG
from plugins.base import SentinelPlugin


class CounterPlugin(SentinelPlugin):
    NAME        = "Счётчик файлов"
    VERSION     = "1.0"
    AUTHOR      = "Sentinel OS"
    DESCRIPTION = "Считает, сколько файлов отсортировано за сессию и по категориям"
    ICON        = "📊"

    HAS_PAGE        = True
    LISTENS_EVENTS  = ["file_sorted"]
    HOT_RELOAD      = True

    def __init__(self):
        self._session_total = 0
        self._by_category = {}
        self._page_total = None
        self._page_cats = None
        # Ссылка на страницу нужна, чтобы пересчитывать её отступы
        # при переключении компактного режима.
        self._page = None

    def on_event(self, name: str, data: dict):
        if name == "file_sorted":
            self._session_total += 1
            cat = data.get("category", "?")
            self._by_category[cat] = self._by_category.get(cat, 0) + 1
            self._refresh_ui()

    def get_page_widget(self, parent):
        w = QWidget(parent)
        self._page = w
        lay = QVBoxLayout(w)
        lay.setContentsMargins(*CONFIG.margins(24, 20, 24, 20))
        lay.setSpacing(CONFIG.spacing(14))

        title = QLabel("📊  Счётчик файлов")
        title.setObjectName("PageTitle")
        lay.addWidget(title)

        subtitle = QLabel(
            "Плагин считает файлы, которые прошли через сортировщик за текущую сессию."
        )
        subtitle.setObjectName("PageSubtitle")
        subtitle.setWordWrap(True)
        lay.addWidget(subtitle)

        # Большая цифра в стандартной карточке
        frame = QFrame()
        frame.setObjectName("Card")
        fl = QVBoxLayout(frame)
        fl.setContentsMargins(16, 14, 16, 14)
        fl.setSpacing(6)

        lbl_small = QLabel("ОТСОРТИРОВАНО ЗА СЕССИЮ")
        lbl_small.setObjectName("MetricTitle")
        fl.addWidget(lbl_small)

        self._page_total = QLabel("0")
        self._page_total.setObjectName("MetricValue")
        fl.addWidget(self._page_total)

        lay.addWidget(frame)

        # По категориям
        self._page_cats = QLabel("Пока ничего не отсортировано.")
        self._page_cats.setObjectName("CardHint")
        self._page_cats.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self._page_cats.setWordWrap(True)
        lay.addWidget(self._page_cats)

        lay.addStretch()
        return w

    def apply_compact_mode(self):
        """Пересчитывает отступы страницы под компактный режим.

        Вызывается главным окном при переключении галочки. Ссылку
        на виджет держим сами — из get_page_widget её вернуть нельзя.
        """
        if self._page is None:
            return
        lay = self._page.layout()
        if lay is not None:
            lay.setContentsMargins(*CONFIG.margins(24, 20, 24, 20))
            lay.setSpacing(CONFIG.spacing(14))

    def _refresh_ui(self):
        if self._page_total is not None:
            self._page_total.setText(str(self._session_total))
        if self._page_cats is not None and self._by_category:
            lines = ["По категориям:"]
            for cat, count in sorted(self._by_category.items(),
                                     key=lambda kv: -kv[1]):
                lines.append(f"  • {cat}: {count}")
            self._page_cats.setText("\n".join(lines))
