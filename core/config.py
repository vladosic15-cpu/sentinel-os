"""
Конфиг — dataclass + сохранение в JSON.
Все настройки, которые пользователь может поменять, живут тут.
"""
import json
from dataclasses import dataclass, field, asdict
from typing import Dict, Any, List

from core.paths import CONFIG_FILE


@dataclass
class Config:
    # ── Сортировщик ──────────────────────────────────────────────────────
    sorter_enabled: bool = True
    sorter_interval_sec: int = 60
    sorter_recent_retention_sec: int = 5400   # 1.5 ч
    sorter_total_sorted: int = 0

    # ── Матрица экранов ──────────────────────────────────────────────────
    shade_enabled: bool = False
    shade_module_on: bool = True
    shade_level: float = 0.80
    shade_tint: str = "black"
    follow_mouse: bool = True
    single_screen_mode: bool = False
    smooth_fade: bool = True
    primary_idx: int = 0
    custom_modes: Dict[str, int] = field(default_factory=dict)   # str ключи в JSON
    # Дефолт затемнения — F8. Раньше было F9, и это совпадало с дефолтом
    # бинда «Музыка HUD»: одна клавиша включала и затемнение, и оверлей.
    # F-клавиши разведены по возрастанию: F8 — затемнение, F9 — FPS,
    # F10 — музыкальный HUD.
    hotkey_combo: str = "F8"

    # ── UI ───────────────────────────────────────────────────────────────
    # Ключ темы. С этапа 3 тем три: graphite (основная тёмная), paper
    # (светлая) и ice (холодная акцентная). Старые ключи (cyber-night,
    # night-city, nord и прочие) больше не существуют: get_theme()
    # возвращает графит, а миграция переписывает сохранённое значение,
    # чтобы в «Настройках» не стояла мёртвая тема.
    theme: str = "graphite"
    spring_toggle: bool = True
    # Анимации интерфейса (перетекание чисел, страницы, тумблеры,
    # терминал). Выключаются галочкой в «Настройках» → «Внешний вид».
    animations: bool = True
    # Контекстный инспектор справа. По умолчанию СКРЫТ: он дублирует
    # карточки страницы, и на 1366×768 от него остаётся полоса пустоты.
    inspector_open: bool = False
    # Состояние терминала сохраняется для текущего запуска, но при
    # следующем старте панель всегда свёрнута: пользователь просил
    # «терминал по умолчанию закрыт».
    terminal_open: bool = False
    terminal_height: int = 280        # высота раскрытого терминала (px)
    sidebar_collapsed: bool = False   # сайдбар свёрнут до иконок
    # Поле sidebar_expanded_w удалено: ширина развёрнутой рейки с этапа 2
    # задаётся дизайн-системой (qss.RAIL_W = 216), потому что от неё же
    # считаются отступы контента, статус-строки и терминала. Ключ из
    # старых config.json отбрасывается при загрузке (см. Config.load).
    compact_mode: bool = False        # компактные отступы на страницах

    # ── Плагины ──────────────────────────────────────────────────────────
    # { "plugin_filename": {"enabled": true, ...свои настройки...} }
    plugins: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    # Порядок карточек в списке плагинов: выключение плагина
    # не должно переставлять строки
    plugins_order: List[str] = field(default_factory=list)

    # ── Автозапуск ───────────────────────────────────────────────────────
    autostart_registered: bool = False

    # ── Скрытый режим Operator (пасхалка) ────────────────────────────────
    # Не описан в интерфейсе и не подсказывается в help: обычный
    # пользователь узнаёт о нём только если сам догадается ввести слово.
    # Слово настраиваемое — в коде нет личных данных разработчика,
    # и пользователь может поставить своё.
    #
    # Дефолт намеренно НЕ совпадает с названием продукта: раньше здесь
    # стояло "sentinel" — то же слово, что написано в логотипе сайдбара
    # и в заголовке окна. Первое, что вводят в терминал из любопытства, —
    # имя программы, и пасхалка срабатывала сразу, находкой не являясь.
    easter_egg_word: str = "nachtfalter"

    # ─────────────────────────────────────────────────────────────────────
    def save(self):
        try:
            CONFIG_FILE.write_text(
                json.dumps(asdict(self), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception as e:
            from core.logger import log
            log.warn(f"config.save failed: {e}")

    @classmethod
    def load(cls):
        if CONFIG_FILE.exists():
            try:
                data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
                cfg = cls()
                # Ключи, которых больше нет в dataclass (например,
                # sidebar_expanded_w из прошлых версий), не применяются,
                # но и в файле не остаются: ниже он перезаписывается.
                stale = [k for k in data if not hasattr(cfg, k)]
                for k, v in data.items():
                    if hasattr(cfg, k):
                        setattr(cfg, k, v)
                cfg._migrate()
                if stale:
                    cfg.save()
                return cfg
            except Exception:
                pass
        return cls()

    # ── Миграции ──────────────────────────────────────────────────
    # Старое дефолтное значение пасхалки. Нужно только для миграции:
    # без неё у пользователей, которые уже запускали прошлую версию,
    # слово осталось бы прежним — оно лежит в config.json, и новый
    # дефолт из dataclass его не перекроет.
    _LEGACY_EGG_WORDS = ("sentinel", "")

    # Ключи тем, которые существуют. Всё, что не входит в этот набор,
    # мигрируется в graphite. Список задан здесь, а не импортом
    # ui.theme.themes: core не должен зависеть от UI — проверки читают
    # темы на голом Python, без графического окружения.
    _LIVE_THEMES = ("graphite", "paper", "ice")

    def _migrate(self):
        """Разовые переезды настроек между версиями.

        Вызывается сразу после загрузки. Каждая миграция проверяет
        своё условие и НЕ трогает значение, если пользователь
        выставил его сам.
        """
        changed = False

        # Пасхалка: старое слово совпадало с названием программы
        # и находилось случайно. Ставим новое, но только если в конфиге
        # лежит именно прежний дефолт — своё слово пользователя не трогаем.
        word = (getattr(self, "easter_egg_word", "") or "").strip().lower()
        if word in self._LEGACY_EGG_WORDS:
            self.easter_egg_word = "nachtfalter"
            changed = True

        # Тема: в старом config.json может лежать ключ удалённой темы.
        # Без миграции «Настройки» показывали бы пустой список, а палитра
        # молча падала на graphite — расхождение настройки и экрана.
        if (getattr(self, "theme", "") or "") not in self._LIVE_THEMES:
            self.theme = self._LIVE_THEMES[0]
            changed = True

        if changed:
            self.save()

    # ── Удобный доступ к настройкам плагина ───────────────────
    def plugin_state(self, filename: str) -> Dict[str, Any]:
        return self.plugins.setdefault(filename, {"enabled": True})

    # ── Компактный режим ───────────────────────────────────────────
    def margins(self, l: int, t: int, r: int, b: int):
        """Отступы страницы с учётом компактного режима.

        Возвращает кортеж для setContentsMargins. В компактном режиме
        отступы уменьшаются примерно на треть — страницы влезают
        в меньшее окно без прокрутки.
        """
        if not self.compact_mode:
            return (l, t, r, b)
        return (max(6, int(l * 0.55)), max(6, int(t * 0.55)),
                max(6, int(r * 0.55)), max(6, int(b * 0.55)))

    def spacing(self, value: int) -> int:
        """Промежуток между блоками с учётом компактного режима."""
        if not self.compact_mode:
            return value
        return max(4, int(value * 0.6))

    # ── Карточка плагина на «Обзор» ────────────────────────────────
    def plugin_on_dashboard(self, filename: str) -> bool:
        """Показывать ли карточку плагина на «Обзор».

        По умолчанию выключено: дашборд не должен забиваться плагинами
        без явного согласия пользователя.
        """
        state = self.plugins.get(filename, {})
        return bool(state.get("on_dashboard", False))

    def set_plugin_on_dashboard(self, filename: str, value: bool):
        state = self.plugin_state(filename)
        state["on_dashboard"] = bool(value)
        self.save()

    # ── Кэш метаданных плагина ─────────────────────────────────────
    def cache_plugin_meta(self, filename: str, plugin):
        """Запоминает имя/иконку/описание плагина.

        Нужно потому, что у выключенного плагина объекта в памяти нет,
        и без кэша карточка показывала бы только имя файла вместо
        нормального названия.
        """
        if plugin is None:
            return
        state = self.plugin_state(filename)
        meta = state.get("meta") or {}
        new = {
            "name":        getattr(plugin, "NAME", "") or "",
            "icon":        getattr(plugin, "ICON", "") or "",
            "version":     getattr(plugin, "VERSION", "") or "",
            "description": getattr(plugin, "DESCRIPTION", "") or "",
            "has_dashboard": bool(getattr(plugin, "HAS_DASHBOARD", False)),
        }
        if meta != new:
            state["meta"] = new
            self.save()

    def plugin_meta(self, filename: str) -> Dict[str, Any]:
        """Метаданные плагина из кэша (для выгруженных плагинов)."""
        return (self.plugins.get(filename) or {}).get("meta") or {}

    # ── Порядок карточек в списке плагинов ────────────────────
    def get_plugins_order(self) -> List[str]:
        """Сохранённый порядок файлов плагинов в списке."""
        return list(getattr(self, "plugins_order", None) or [])

    def remember_plugins_order(self, filenames: List[str]):
        """Запоминает порядок строк списка.

        Нужно потому, что сам словарь плагинов не гарантирует
        порядок: выключенный плагин перезагружается и попал бы
        в конец списка.
        """
        names = list(filenames)
        if names != self.get_plugins_order():
            self.plugins_order = names
            self.save()

    def ensure_default_dashboard_flags(self):
        """Заполняет отсутствующие флаги «Обзор» значениями по умолчанию.

        По умолчанию карточка выключена для всех, кроме плагина,
        который объявил себя как показательный ("default_on_dashboard").
        Уже выставленные пользователем значения не трогаются.
        """
        changed = False
        try:
            from plugins.loader import plugin_loader
            for lp in plugin_loader.active_plugins():
                plug = lp.plugin
                if plug is None or not getattr(plug, "HAS_DASHBOARD", False):
                    continue
                state = self.plugin_state(lp.filename)
                if "on_dashboard" in state:
                    continue
                state["on_dashboard"] = bool(
                    getattr(plug, "DEFAULT_ON_DASHBOARD", False)
                )
                changed = True
        except Exception:
            pass
        if changed:
            self.save()


CONFIG = Config.load()