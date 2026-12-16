"""
Темы Sentinel OS. Каждая — плоский dict с одинаковым набором ключей.

Поменять тему = поменять один dict + перегенерить QSS. Набор ключей
обязателен для всех тем (ровно 30, см. expected_keys() и tests/check.py):
генератор QSS и виджеты с QPainter читают цвета через .get(key, fallback),
но потерянный ключ = бесцветный элемент, который глазами почти не поймать.

── Почему тем три, а не восемь ──────────────────────────────────────────
Восемь тем со «вкусными» названиями (Cyber-Night, Obsidian Violet, Deep
Ocean, Amber Warm…) — это не выбор, а его имитация: каждая была сделана
на один вечер и ни одна не доведена. Реальные продукты возят одну-две
темы и доводят их до состояния, когда каждый оттенок на своём месте.
Поэтому здесь три темы с разным ХАРАКТЕРОМ поверхности и одним акцентом:

  • graphite — основная тёмная. Почти монохром, акцент виден только
    на активном элементе и на данных. Рабочая лошадка.
  • paper    — светлая. Не «инверсия тёмной»: тени, границы и приглушение
    текста считаются заново под белый фон.
  • ice      — акцентная, холодная. Циан доминирует, фон уходит в синеву.
    Нужна, когда хочется настроения, а не работы.

Значения старых ключей (nord, cyber-night и прочих) безопасны: get_theme()
возвращает THEMES.get(key, THEMES[DEFAULT_THEME]), поэтому у пользователя
с сохранённой старой темой приложение просто откроется в graphite.

── Иерархия поверхностей: три ступени, а не пять ────────────────────────
Раньше фон окна, панели, шапки, карточки и полей задавали пять разных
оттенков с шагом 5–7% светлоты. На экране это читалось не как глубина,
а как грязь: пять близких серых, между которыми нет ни причины, ни логики.

Теперь ступеней три, и они отвечают на три разных вопроса:

  bg_dark   — где я нахожусь (фон окна)
  bg_panel  — какая это область (рейка, инспектор, статус-строка)
  bg_card   — что здесь можно нажать или прочитать (строки, карточки)

Ключи bg_head и bg_raise остаются — их нельзя удалять (контракт 30 ключей),
но у них теперь ДРУГАЯ роль: это не ступени фона окна, а цвета
всплывающих слоёв и полей ввода. bg_head — подсказки, меню, выпадающие
списки; bg_raise — поля ввода и кнопки. Они не видны одновременно
с фоном окна, поэтому в «лестнице» не участвуют.

Между ступенями работает не контраст заливки, а микрограница 1px
(border / border_soft): ровно так отделят поверхности Linear, Raycast
и NZXT CAM. Резкая ступенька фона читается как «дырка» в интерфейсе,
тонкая линия — как край поверхности.
"""
THEMES = {
    # ─── graphite — основная тёмная ──────────────────────────────────────
    "graphite": {
        "name": "Graphite",

        # Три ступени фона. Шаг между ними — 4–5 единиц светлоты:
        # достаточно, чтобы поверхность читалась, мало, чтобы не рябило.
        "bg_dark":   "#0B0C0E",
        "bg_panel":  "#101114",
        "bg_card":   "#14161A",

        # Не ступени лестницы: всплывающие слои и поля ввода.
        "bg_head":   "#17191E",
        "bg_raise":  "#191B21",

        "bg_active": "rgba(56, 189, 248, 0.10)",
        "bg_hover":  "rgba(255, 255, 255, 0.035)",

        # Микрограницы. border — видимый край поверхности, border_soft —
        # разделитель внутри неё (между строками списка, под шапкой).
        "border":      "rgba(255, 255, 255, 0.075)",
        "border_soft": "rgba(255, 255, 255, 0.045)",
        "glow_border": "rgba(56, 189, 248, 0.34)",

        # Один акцент. Остальные цвета — статусы, они появляются только
        # по делу (сортировщик включён, диск заполнен, плагин упал).
        "accent_primary": "#38BDF8",
        "accent_second":  "#22C55E",
        "accent_warn":    "#F59E0B",
        "accent_danger":  "#F43F5E",
        "accent_purple":  "#A78BFA",

        "text_main":  "#EDEEF0",
        "text_muted": "#9BA1AB",
        "text_dim":   "#5C6169",

        "term_bg": "#08090B",
        "term_fg": "#C9CDD4",

        "log_info": "#7DD3FC",
        "log_ok":   "#4ADE80",
        "log_warn": "#FBBF24",
        "log_err":  "#FB7185",
        "log_sys":  "#38BDF8",
        "log_time": "#5C6169",

        "text_on_accent": "#061019",
        "shadow":         "rgba(0, 0, 0, 0.50)",
        "is_light":       "0",
    },

    # ─── paper — светлая ─────────────────────────────────────────────────
    "paper": {
        "name": "Paper",

        # Здесь ступени перевёрнуты по логике: белый — приподнятая
        # поверхность, серый фон окна — «дно». Так же устроены Notion
        # и Linear в светлом режиме.
        "bg_dark":   "#F4F5F7",
        "bg_panel":  "#FFFFFF",
        "bg_card":   "#FFFFFF",

        "bg_head":   "#FFFFFF",
        "bg_raise":  "#F1F3F6",

        "bg_active": "rgba(2, 132, 199, 0.09)",
        "bg_hover":  "rgba(15, 23, 42, 0.035)",

        # На белом границы приходится делать заметнее: тень тут почти
        # не работает, а волосяная линия работает всегда.
        "border":      "rgba(15, 23, 42, 0.105)",
        "border_soft": "rgba(15, 23, 42, 0.062)",
        "glow_border": "rgba(2, 132, 199, 0.34)",

        # Тот же циан, но глубже: светлый оттенок #38BDF8 на белом
        # не читается как текст и не даёт нужного контраста для галочек.
        "accent_primary": "#0284C7",
        "accent_second":  "#16A34A",
        "accent_warn":    "#D97706",
        "accent_danger":  "#DC2626",
        "accent_purple":  "#7C3AED",

        "text_main":  "#14161A",
        "text_muted": "#5C6169",
        "text_dim":   "#8B9099",

        # Терминал остаётся тёмным и в светлой теме: это отдельный
        # инструмент, а не часть страницы, и светлый лог читать неудобно.
        "term_bg": "#0B0C0E",
        "term_fg": "#D4D7DC",

        "log_info": "#0369A1",
        "log_ok":   "#15803D",
        "log_warn": "#B45309",
        "log_err":  "#B91C1C",
        "log_sys":  "#0284C7",
        "log_time": "#8B9099",

        "text_on_accent": "#FFFFFF",
        "shadow":         "rgba(15, 23, 42, 0.08)",
        "is_light":       "1",
    },

    # ─── ice — акцентная, холодная ───────────────────────────────────────
    "ice": {
        "name": "Ice",

        "bg_dark":   "#060B12",
        "bg_panel":  "#0A121C",
        "bg_card":   "#0E1824",

        "bg_head":   "#111D2B",
        "bg_raise":  "#142130",

        "bg_active": "rgba(90, 216, 255, 0.13)",
        "bg_hover":  "rgba(90, 216, 255, 0.05)",

        # Границы тонированы в синеву: на холодном фоне нейтральный
        # серый край выглядит грязным.
        "border":      "rgba(130, 190, 226, 0.14)",
        "border_soft": "rgba(130, 190, 226, 0.075)",
        "glow_border": "rgba(90, 216, 255, 0.46)",

        "accent_primary": "#5AD8FF",
        "accent_second":  "#2DD4BF",
        "accent_warn":    "#FBBF24",
        "accent_danger":  "#FF5D7A",
        "accent_purple":  "#8B9DFF",

        "text_main":  "#E8F1F8",
        "text_muted": "#8FA6B8",
        "text_dim":   "#4E6478",

        "term_bg": "#04080E",
        "term_fg": "#7FE3FF",

        "log_info": "#7DD3FC",
        "log_ok":   "#2DD4BF",
        "log_warn": "#FBBF24",
        "log_err":  "#FF5D7A",
        "log_sys":  "#5AD8FF",
        "log_time": "#4E6478",

        "text_on_accent": "#04121C",
        "shadow":         "rgba(0, 0, 0, 0.55)",
        "is_light":       "0",
    },
}

DEFAULT_THEME = "graphite"

# Порядок в выпадающем списке Настроек: сначала рабочая тема, потом
# светлая, потом настроение.
_THEME_ORDER = ("graphite", "paper", "ice")


def get_theme(key: str) -> dict:
    return THEMES.get(key, THEMES[DEFAULT_THEME])


def theme_keys() -> list:
    """Порядок тем для выпадающего списка в Настройках.

    Явный порядок, а не THEMES.keys(): словарь сохраняет порядок
    объявления, но список тем — это часть интерфейса, и он не должен
    меняться от того, куда дописали новую тему в файле.
    """
    known = [k for k in _THEME_ORDER if k in THEMES]
    rest = [k for k in THEMES if k not in known]
    return known + rest


def theme_label(key: str) -> str:
    """Человеческое название темы для интерфейса."""
    return THEMES.get(key, THEMES[DEFAULT_THEME]).get("name", key)


def resolve_key(key: str) -> str:
    """Приводит ключ темы к существующему.

    Нужен миграции: в конфиге у пользователя может лежать «cyber-night»
    из прошлой версии. Возвращаем DEFAULT_THEME, чтобы настройки
    показали реально действующую тему, а не пустую строку.
    """
    return key if key in THEMES else DEFAULT_THEME


def is_light(theme: dict) -> bool:
    """Тема светлая? Используется виджетами с QPainter."""
    return str((theme or {}).get("is_light", "0")) == "1"


def expected_keys() -> set:
    """Полный набор ключей темы для проверки согласованности (tests/check.py)."""
    return set(THEMES[DEFAULT_THEME].keys())


# ── Разбор цветов темы ───────────────────────────────────────────────────
# Ключи вида bg_active / border / shadow хранят строку rgba(...) — она
# нужна QSS, но QColor её НЕ разбирает: конструктор возвращает
# непрозрачный цвет, и полупрозрачная плашка превращается в сплошную.
# Поэтому все виджеты с QPainter берут цвета через color()/tint().
#
# Импорт Qt здесь ленивый: tests/check.py читает темы на «голом» Python,
# без графического окружения, и падать на импорте PySide6 не должен.

_HEX_NAMES = {
    "transparent": (0, 0, 0, 0),
    "black": (0, 0, 0, 255),
    "white": (255, 255, 255, 255),
}


def _channels(value: str):
    """(r, g, b, a) из '#rgb', '#rrggbb', 'rgb(...)', 'rgba(...)' или имени."""
    s = str(value).strip().lower()
    if not s:
        return None

    if s.startswith("#"):
        hexpart = s[1:]
        if len(hexpart) == 3:
            hexpart = "".join(ch * 2 for ch in hexpart)
        if len(hexpart) == 4:                # #rgba
            hexpart = "".join(ch * 2 for ch in hexpart)
        if len(hexpart) == 6:
            hexpart += "ff"
        if len(hexpart) != 8:
            return None
        try:
            return (
                int(hexpart[0:2], 16),
                int(hexpart[2:4], 16),
                int(hexpart[4:6], 16),
                int(hexpart[6:8], 16),
            )
        except ValueError:
            return None

    if s.startswith("rgb"):
        inner = s[s.find("(") + 1: s.rfind(")")]
        parts = [p for p in inner.replace("/", ",").split(",") if p.strip()]
        if len(parts) < 3:
            return None
        try:
            r, g, b = (_byte(parts[i]) for i in range(3))
        except ValueError:
            return None
        a = 255
        if len(parts) >= 4:
            a = _alpha(parts[3])
        return (r, g, b, a)

    return _HEX_NAMES.get(s)


def _byte(token: str) -> int:
    t = token.strip()
    if t.endswith("%"):
        return _clamp(round(float(t[:-1]) * 255.0 / 100.0))
    return _clamp(round(float(t)))


def _alpha(token: str) -> int:
    t = token.strip()
    if t.endswith("%"):
        return _clamp(round(float(t[:-1]) * 255.0 / 100.0))
    v = float(t)
    # Альфу пишут и как 0..1, и как 0..255 — различаем по величине.
    return _clamp(round(v * 255.0)) if v <= 1.0 else _clamp(round(v))


def _clamp(v: int) -> int:
    return 0 if v < 0 else (255 if v > 255 else int(v))


def color(value, fallback="#ffffff"):
    """QColor из значения темы. Понимает rgba(...) и #rrggbbaa.

    Используется вместо QColor(...) напрямую: см. комментарий выше.
    """
    from PySide6.QtGui import QColor

    default = QColor(fallback)
    if hasattr(value, "red"):
        return QColor(value)
    ch = _channels(value) if isinstance(value, str) else None
    if ch is None:
        return default
    return QColor(ch[0], ch[1], ch[2], ch[3])


def tint(value, alpha: float, fallback="#ffffff"):
    """QColor из значения темы с ЗАДАННОЙ альфой (0..1).

    Нужен там, где цвет темы непрозрачный, а рисовать надо плашку,
    свечение или границу: `tint(t['accent_primary'], 0.14)`.
    """
    c = color(value, fallback)
    c.setAlpha(_clamp(round(clamp01(alpha) * 255.0)))
    return c


def mix(value, other, amount: float, fallback="#ffffff"):
    """Смешивает цвет темы с другим цветом.

    Нужен для «стеклянных» слоёв: хедер карточки — это фон карточки,
    сдвинутый на 4% к белому (в тёмной теме) или к чёрному (в светлой).
    Считать это в QSS нельзя (нет `color-mix`), а вручную подбирать
    третий оттенок — значит держать в теме ещё один «магический» цвет.
    """
    from PySide6.QtGui import QColor

    a = color(value, fallback)
    b = color(other, "#000000")
    k = clamp01(amount)

    # Альфа берётся у ПЕРВОГО цвета: surface — это поверхность, она уже
    # может быть полупрозрачной (bg_hover, border), и смешение не должно
    # делать её непрозрачной.
    return QColor(
        round(a.red() * (1.0 - k) + b.red() * k),
        round(a.green() * (1.0 - k) + b.green() * k),
        round(a.blue() * (1.0 - k) + b.blue() * k),
        a.alpha(),
    )


def clamp01(v: float) -> float:
    """Загоняет число в 0..1: прогрессы анимаций и альфы."""
    v = float(v)
    return 0.0 if v < 0.0 else (1.0 if v > 1.0 else v)
