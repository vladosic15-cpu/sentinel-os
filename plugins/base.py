"""
Базовый класс плагина. Наследуйся от него — и всё заработает.

Минимальный плагин:
    from plugins.base import SentinelPlugin

    class MyPlugin(SentinelPlugin):
        NAME = "Мой плагин"
        ICON = "✨"
        HAS_PAGE = True

        def get_page_widget(self, parent):
            from PySide6.QtWidgets import QLabel
            return QLabel("Привет из плагина!")
"""
from typing import List


class SentinelPlugin:
    # ── Метаданные (переопределяй!) ──────────────────────────────────────
    NAME: str = "Unnamed plugin"
    VERSION: str = "1.0"
    AUTHOR: str = "Sentinel OS"
    DESCRIPTION: str = ""
    ICON: str = "🧩"

    # ── Возможности ──────────────────────────────────────────────────────
    HAS_PAGE: bool = False           # своя страница в сайдбаре
    HAS_DASHBOARD: bool = False      # карточка на дашборде
    HAS_SETTINGS: bool = False       # своя панель настроек (окно из «Плагинов»)
    HOT_RELOAD: bool = False         # перезагружать при изменении файла
    DEPENDENCIES: List[str] = []     # pip-пакеты; если нет — плагин не грузится
    LISTENS_EVENTS: List[str] = []   # события шины (on_event)

    # ── Lifecycle ────────────────────────────────────────────────────────
    def on_load(self, app):
        """Вызывается при загрузке плагина. `app` — MainWindow."""
        pass

    def on_unload(self):
        """Вызывается при выгрузке / hot-reload. Освобождай ресурсы."""
        pass

    def on_tick(self):
        """Раз в секунду, пока плагин активен."""
        pass

    def on_event(self, name: str, data: dict):
        """Событие шины, если оно есть в LISTENS_EVENTS."""
        pass

    # ── UI (переопределяй только нужное) ─────────────────────────────────
    def get_page_widget(self, parent):
        """QWidget для страницы в сайдбаре (если HAS_PAGE)."""
        return None

    def get_dashboard_widget(self, parent):
        """QWidget для карточки на дашборде (если HAS_DASHBOARD)."""
        return None

    # ── Реакция на настройки приложения ───────────────────────────────────
    # Методы объявлены здесь, а не только у страниц ядра, потому что
    # MainWindow обходит ВСЕ страницы (включая страницы плагинов)
    # и зовёт их через getattr. Если метода нет, обход молча
    # пропускает страницу — плагин переставал реагировать на смену
    # темы или компактный режим, и причина была неочевидна.
    def apply_theme(self, theme: dict):
        """Смена темы оформления.

        По умолчанию ничего не делает: большинство страниц — обычные
        QWidget, которые перекрашивает QSS. Переопределяй, если
        страница рисует себя QPainter-ом (как HUD-оверлеи) или
        задаёт цвета инлайном.

        `theme` — словарь текущей темы; ключи описаны в
        `ui/theme/themes.py`, их ровно 30 в каждой теме.
        """
        pass

    def apply_compact_mode(self):
        """Переключение компактного режима (уменьшенные отступы).

        Переопределяй, если страница задаёт отступы через
        setContentsMargins: тогда пересчитай их как
        `CONFIG.margins(left, top, right, bottom)`.

        Значение флага — `CONFIG.compact_mode`.
        """
        pass

    def get_settings_widget(self, parent):
        """QWidget с настройками плагина.

        Показывается в отдельном окне, которое открывается кнопкой
        «⚙ Настройки» в карточке плагина на странице «Плагины».

        Виджет должен сам сохранять свои значения (обычно через
        CONFIG.plugin_state(...) + CONFIG.save()) и по возможности
        применять их сразу, без перезагрузки плагина.

        Если вернуть None, кнопка настроек у плагина не появится,
        даже когда HAS_SETTINGS = True.
        """
        return None