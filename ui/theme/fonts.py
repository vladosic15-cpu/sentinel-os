"""
Типографика Sentinel OS.

Зачем отдельный модуль:
  • Шрифт и шкала размеров — часть дизайн-системы, а не деталь отдельного
    виджета. Пока числа были вписаны по месту (font-size: 10pt в QSS,
    setPointSizeF(9.6) в IconButton), интерфейс разъезжался: одна и та же
    подпись на разных страницах была 9.6, 10 и 10.5pt.
  • Шкала задана в ЛОГИЧЕСКИХ ПИКСЕЛЯХ, а не в пунктах. Пункт зависит от
    DPI (1pt = 1.333px при 96 dpi), поэтому «10pt» и «13px» — почти одно
    и то же число, но по-разному ведут себя на мониторах с масштабом
    125% и 150%. Пиксели Qt умножает на devicePixelRatio сам, и подпись
    остаётся того же оптического размера.

Почему Inter и почему один файл:
  Inter — единственная свободная гарнитура (SIL OFL), которая по рисунку
  совпадает с тем, что используют Linear и Raycast: узкие буквы, ровный
  ритм, честные табличные цифры. Вариативный файл отдаёт все девять
  начертаний (Thin…Black) из 859 КБ: проверить это можно через
  QFontDatabase.styles() — Qt показывает все именованные экземпляры
  (см. docs/STATE.md). Четыре статических файла дали бы тот же результат
  при 1.6 МБ веса, поэтому в сборке лежит один.

Путь к файлу берётся из core.paths.ASSETS_DIR: в собранном .exe папка
assets/ уезжает в _internal/sentinel_app/assets (см. build/sentinel.spec),
поэтому один и тот же код находит шрифт и при запуске из исходников,
и в установленной программе.

Фолбэк обязателен: если файла нет или Qt его не принял, приложение
продолжает работать на Segoe UI Variable (есть в Windows 11) — интерфейс
меняет рисунок букв, но не ломается.

Публичное API:
    load()                 -> имя загруженного семейства (идемпотентно)
    family()               -> семейство для QFont и QSS
    stack_css()            -> строка font-family для QSS
    mono_stack_css()       -> моноширинный стек для логов и терминала
    font(role, ...)        -> QFont по роли шкалы
    tabular(font)          -> включает табличные цифры (числа не «пляшут»)
    px(role) / weight(role) / tracking(role) -> параметры роли
    roles()                -> список ролей шкалы
    apply_to(app)          -> ставит Inter шрифтом приложения по умолчанию
"""
from __future__ import annotations

from pathlib import Path

# ── Семейства ────────────────────────────────────────────────────────────
# PRIMARY — имя, под которым Qt регистрирует InterVariable.ttf. Именно
# «Inter Variable», а не «Inter»: вариативный файл объявляет себя так,
# и запрос «Inter» без загруженных статических файлов в семейство
# НЕ попадает (проверено на Qt 6.12.1).
PRIMARY = "Inter Variable"

# Порядок фолбэков: чем левее, тем ближе по рисунку к Inter.
TEXT_STACK = (
    PRIMARY,
    "Segoe UI Variable Text",
    "Segoe UI Variable",
    "Segoe UI",
    "Arial",
)

# Моноширинный стек — для логов, терминала, хешей и путей. JetBrains Mono
# есть не у всех, Cascadia Mono идёт с Windows Terminal, Consolas — всегда.
MONO_STACK = (
    "JetBrains Mono",
    "Cascadia Mono",
    "Consolas",
    "Courier New",
)

FONT_FILE = "InterVariable.ttf"
FONT_DIR = "fonts"


# ── Шкала ────────────────────────────────────────────────────────────────
# role -> (размер в логических px, вес, трекинг в px)
#
# Размеры выбраны по шкале с шагом ~1.15, а не «на глаз»: 10 / 11 / 12 / 13
# идут подряд и читаются одной лестницей, а крупные роли отстоят друг от
# друга на 4–6 px, чтобы иерархия читалась без наклона и рамок.
#
# Трекинг положительный только у капсовых ролей: разрядка в 0.08em — это
# и есть «швейцарский» приём, из-за которого подпись «CPU» выглядит как
# техническая метка, а не как обрезанное слово.
SCALE = {
    # крупные числа показателей на «Обзор»
    "display":     (34, 600, -0.6),
    # числа второго уровня (суммы, счётчики в инспекторе)
    "figure":      (24, 600, -0.4),
    # заголовок страницы
    "title":       (22, 600, -0.3),
    # подзаголовок страницы, крупное пояснение
    "subtitle":    (14, 400,  0.0),
    # основной текст
    "body":        (13, 400,  0.0),
    "body-medium": (13, 500,  0.0),
    "body-strong": (13, 600,  0.0),
    # пояснения, метаданные
    "caption":     (12, 400,  0.0),
    # капсовая подпись над значением
    "label":       (11, 600,  0.9),
    # самая мелкая капсовая подпись (заголовки секций)
    "micro":       (10, 600,  1.1),
    # моноширинный текст: логи, хеши, пути
    "code":        (12, 400,  0.0),
    "code-small":  (11, 400,  0.0),
}

# Роли, которые рисуются моноширинным стеком.
MONO_ROLES = frozenset({"code", "code-small"})

_BODY = "body"


# ── Загрузка файла шрифта ────────────────────────────────────────────────
_loaded_family: str | None = None
_load_attempted = False


def _font_path() -> Path | None:
    """Путь к InterVariable.ttf — из исходников и из собранного .exe.

    Сначала спрашиваем core.paths: он знает про _internal/sentinel_app.
    Если импорт не удался (модуль дёрнули в отрыве от проекта — например,
    из скрипта проверки), считаем путь сами от расположения файла.
    """
    candidates = []

    try:
        from core.paths import ASSETS_DIR
        candidates.append(Path(ASSETS_DIR) / FONT_DIR / FONT_FILE)
    except Exception:
        pass

    # ui/theme/fonts.py -> корень проекта -> assets/fonts
    here = Path(__file__).resolve()
    for up in (here.parent, here.parent.parent, here.parent.parent.parent):
        candidates.append(up / "assets" / FONT_DIR / FONT_FILE)

    for path in candidates:
        try:
            if path.exists():
                return path
        except OSError:
            continue
    return None


def load() -> str:
    """Регистрирует Inter и возвращает имя семейства. Идемпотентно.

    Вызывать ПОСЛЕ создания QApplication: QFontDatabase без
    QGuiApplication не работает. Повторные вызовы возвращают уже
    найденный результат и файл не перечитывают.
    """
    global _loaded_family, _load_attempted

    if _load_attempted:
        return _loaded_family or PRIMARY

    _load_attempted = True

    path = _font_path()
    if path is None:
        _loaded_family = None
        return PRIMARY

    try:
        from PySide6.QtGui import QFontDatabase

        font_id = QFontDatabase.addApplicationFont(str(path))
        if font_id != -1:
            families = QFontDatabase.applicationFontFamilies(font_id)
            if families:
                _loaded_family = families[0]
                return _loaded_family
    except Exception:
        pass

    # Файл есть, но Qt его не принял: работаем на системном фолбэке.
    _loaded_family = None
    return PRIMARY


def is_loaded() -> bool:
    """Загрузился ли Inter (False — работаем на фолбэке)."""
    if not _load_attempted:
        load()
    return _loaded_family is not None


def family() -> str:
    """Семейство для запросов QFont. Если Inter не загрузился — фолбэк.

    Проверка через QFontDatabase: семейство может быть зарегистрировано,
    но отсутствовать в системе (тогда Qt нарисует подстановку и подпись
    разъедется по ширине).
    """
    if not _load_attempted:
        load()

    if _loaded_family:
        try:
            from PySide6.QtGui import QFontDatabase
            if _loaded_family in QFontDatabase.families():
                return _loaded_family
        except Exception:
            return _loaded_family

    return TEXT_STACK[1]


def stack_css() -> str:
    """Строка font-family для QSS: список через запятую в кавычках."""
    return ", ".join(f'"{name}"' for name in TEXT_STACK) + ", sans-serif"


def mono_stack_css() -> str:
    return ", ".join(f'"{name}"' for name in MONO_STACK) + ", monospace"


# ── Доступ к параметрам шкалы ────────────────────────────────────────────
def roles() -> tuple:
    """Роли шкалы — для проверок и подсказок в коде."""
    return tuple(SCALE.keys())


def _entry(role: str) -> tuple:
    return SCALE.get(role, SCALE[_BODY])


def px(role: str) -> int:
    """Размер роли в логических пикселях (для QSS: font-size: Npx)."""
    return int(_entry(role)[0])


def weight(role: str) -> int:
    """Вес роли числом (400/500/600/700) — подходит и для QSS."""
    return int(_entry(role)[1])


def tracking(role: str) -> float:
    """Разрядка роли в пикселях (0 — обычная)."""
    return float(_entry(role)[2])


def is_mono(role: str) -> bool:
    return role in MONO_ROLES


# ── Готовые QFont ────────────────────────────────────────────────────────
def font(role: str = _BODY, *, size: int | None = None,
         weight_value: int | None = None, tracking_value: float | None = None,
         tabular_numbers: bool = False, mono: bool | None = None):
    """QFont по роли шкалы.

    Любой параметр можно переопределить: карточка метрики берёт роль
    «display», но цифры ей нужны табличные, а заголовок — «title»
    с чуть меньшим весом.

    Размер ставится через setPixelSize: пункты зависят от DPI, пиксели
    Qt масштабирует сам, и подпись остаётся одинаковой на 100% и 150%.
    """
    from PySide6.QtGui import QFont

    role_px, role_weight, role_tracking = _entry(role)

    name = family()
    if mono is None:
        mono = is_mono(role)
    if mono:
        name = MONO_STACK[0]

    f = QFont(name)
    f.setPixelSize(int(size if size is not None else role_px))

    # setWeight принимает QFont.Weight; числовое значение Qt приводит сам.
    try:
        f.setWeight(QFont.Weight(int(weight_value if weight_value is not None
                                    else role_weight)))
    except Exception:
        pass

    track = role_tracking if tracking_value is None else float(tracking_value)
    if track:
        f.setLetterSpacing(QFont.AbsoluteSpacing, float(track))

    if tabular_numbers:
        tabular(f)

    return f


def tabular(target) -> None:
    """Включает табличные цифры (OpenType `tnum`).

    Зачем: в метриках значения меняются по 10 раз в секунду. В обычных
    (пропорциональных) цифрах «1» уже, чем «8», поэтому строка с числом
    дрожит по ширине на каждом тике — это самое заметное место, где
    интерфейс выглядит «живым, но неаккуратным». Табличные цифры имеют
    одинаковую ширину, и число стоит на месте.

    Поддержка: QFont.setFeature есть в Qt 6.7+, проверено на 6.12.1.
    Если метод недоступен (старый Qt), молча ничего не делаем —
    интерфейс остаётся рабочим, просто цифры пропорциональные.
    """
    try:
        from PySide6.QtGui import QFont
        target.setFeature(QFont.Tag("tnum"), 1)
    except Exception:
        pass


def apply_to(app) -> str:
    """Ставит Inter шрифтом приложения по умолчанию.

    Нужно для виджетов, которые не покрыты QSS (созданные в коде диалоги,
    всплывающие подсказки Qt). QSS всё равно переопределит шрифт там,
    где он задан явно.
    """
    try:
        app.setFont(font(_BODY))
    except Exception:
        pass
    return family()
