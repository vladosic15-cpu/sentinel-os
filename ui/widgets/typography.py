"""
Фабрика текста Sentinel OS — одна точка, где подпись получает шрифт.

Зачем модуль, если есть QSS:
  • Табличные ЦИФРЫ. В QSS их включить НЕЛЬЗЯ: OpenType-фичу `tnum`
    умеет только QFont.setFeature(). А без неё «7%» и «11%» разной
    ширины, и число в статус-строке дёргается на каждом тике телеметрии.
    Здесь табличные цифры включаются одной строкой — `tabular=True`.
  • Трекинг капсовых подписей. В QSS letter-spacing работает, но у
    виджетов, которые рисуют себя QPainter-ом (инспектор, тосты,
    палитра), QSS вообще ни при чём — размер и разрядку им задаёт код.
  • Цвет по РОЛИ, а не по конкретному ключу темы. Роль `dim` — это
    `text_dim`, роль `accent` — `accent_primary`: страница просит
    «приглушённую подпись», а не конкретный оттенок, и остаётся
    корректной во всех трёх темах.

Цвет ставится своим stylesheet на самом виджете: правило `QWidget {
color: ... }` из общего QSS иначе перебивает палитру, и роль не
работала бы вообще. Свой stylesheet виджета по каскаду Qt идёт выше
общего.

Роли и размеры берутся из ui/theme/fonts.py (шкала SCALE), поэтому
подпись из кода и подпись из QSS одного размера.

Публичное API:
    TextLabel(text, role, tone, tabular, uppercase, parent)
    tone_color(theme, tone)
    title / subtitle / body / body_medium / body_strong / caption /
    caps / micro / figure / value / mono
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QSizePolicy

from ui.theme import fonts
from ui.theme.themes import color as theme_color


# ── Роли цвета ───────────────────────────────────────────────────────────
# Что просит код -> какой ключ темы за это отвечает.
TONE_KEYS = {
    "main":      "text_main",
    "muted":     "text_muted",
    "dim":       "text_dim",
    "accent":    "accent_primary",
    "second":    "accent_second",
    "warn":      "accent_warn",
    "danger":    "accent_danger",
    "on_accent": "text_on_accent",
}

# Запасы на случай, если виджет построен до того, как ему отдали тему.
TONE_FALLBACK = {
    "main":      "#EDEEF0",
    "muted":     "#9BA1AB",
    "dim":       "#5C6169",
    "accent":    "#38BDF8",
    "second":    "#22C55E",
    "warn":      "#F59E0B",
    "danger":    "#F43F5E",
    "on_accent": "#061019",
}

TONES = tuple(TONE_KEYS)
ROLES = fonts.roles()


def tone_color(theme: dict, tone: str = "main"):
    """QColor роли из словаря темы."""
    key = TONE_KEYS.get(tone, "text_main")
    return theme_color((theme or {}).get(key), TONE_FALLBACK.get(tone, "#EDEEF0"))


def _css_color(color) -> str:
    """Цвет для QSS. Альфа — целым числом 0..255: float Qt разбирает
    только в части версий, а целое число работает всегда."""
    return "rgba({}, {}, {}, {})".format(
        color.red(), color.green(), color.blue(), color.alpha()
    )


class TextLabel(QLabel):
    """Подпись с ролью шкалы, ролью цвета и табличными цифрами.

    Все параметры меняются на месте: смена темы обновляет только цвет,
    смена роли — шрифт и цвет, и ни то, ни другое не пересобирает
    виджет и не сбрасывает текст.
    """

    def __init__(self, text: str = "", role: str = "body",
                 tone: str = "main", parent=None, tabular: bool = False,
                 uppercase: bool = False, wrap: bool = False,
                 object_name: str = "", align=None):
        super().__init__(text or "", parent)
        self._theme: dict = {}
        self._role = role if role in fonts.SCALE else "body"
        self._tone = tone if tone in TONE_KEYS else "main"
        self._tabular = bool(tabular)
        self._uppercase = bool(uppercase)
        self._raw_text = text or ""

        if object_name:
            # Имя объекта оставлено для совместимости с QSS: правила
            # вроде QLabel#StatusValue задают размер и цвет, и подпись
            # должна их получать, как обычный QLabel.
            self.setObjectName(object_name)
        if wrap:
            self.setWordWrap(True)
        if align is not None:
            self.setAlignment(align)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._restyle()

    # ── Публичное ────────────────────────────────────────────────────────
    def set_theme(self, theme: dict):
        self._theme = theme or {}
        self._restyle()

    def set_role(self, role: str):
        role = role if role in fonts.SCALE else "body"
        if role != self._role:
            self._role = role
            self._restyle()

    def set_tone(self, tone: str):
        tone = tone if tone in TONE_KEYS else "main"
        if tone != self._tone:
            self._tone = tone
            self._restyle()

    def set_tabular(self, on: bool = True):
        if bool(on) != self._tabular:
            self._tabular = bool(on)
            self._restyle()

    def set_text(self, text: str):
        """Синоним setText: единая точка, чтобы текст не «терялся»
        мимо роли (например, при uppercase)."""
        self._raw_text = text or ""
        self.setText(self._raw_text.upper() if self._uppercase else self._raw_text)

    def text_raw(self) -> str:
        """Текст без подстановки регистра — нужен для подсказок."""
        return self._raw_text

    def set_uppercase(self, on: bool):
        if bool(on) != self._uppercase:
            self._uppercase = bool(on)
            self.set_text(self._raw_text)

    def apply_role(self, role: str, tone: str | None = None, tabular=None):
        """Роль + цвет одним вызовом: обычный случай для строк инспектора."""
        self.set_role(role)
        if tone is not None:
            self.set_tone(tone)
        if tabular is not None:
            self.set_tabular(tabular)

    # ── Внутреннее ───────────────────────────────────────────────────────
    def _restyle(self):
        font = fonts.font(self._role, tabular_numbers=self._tabular)
        self.setFont(font)
        css = "color: {};".format(_css_color(tone_color(self._theme, self._tone)))
        # Разрядка капсовых ролей: Qt её умеет и в QSS, но подписи,
        # созданные из кода, QSS-правил не касаются.
        track = fonts.tracking(self._role)
        if track:
            css += " letter-spacing: {:.2f}px;".format(track)
        self.setStyleSheet(css)
        if self._uppercase and not self._raw_text.isupper():
            self.setText(self._raw_text.upper())


# ── Фабрики ──────────────────────────────────────────────────────────────
# Каждая возвращает уже готовый TextLabel: заголовок страницы, подпись
# строки, капсовая метка. Так у всех подписей один источник правды по
# размеру и трекингу, и «13px здесь, 13.5px там» больше не размножается.
def title(text: str, parent=None, tone: str = "main") -> TextLabel:
    return TextLabel(text, "title", tone, parent)


def subtitle(text: str, parent=None, tone: str = "muted") -> TextLabel:
    return TextLabel(text, "subtitle", tone, parent, wrap=True)


def body(text: str, parent=None, tone: str = "main") -> TextLabel:
    return TextLabel(text, "body", tone, parent, wrap=True)


def body_medium(text: str, parent=None, tone: str = "main") -> TextLabel:
    return TextLabel(text, "body-medium", tone, parent)


def body_strong(text: str, parent=None, tone: str = "main") -> TextLabel:
    return TextLabel(text, "body-strong", tone, parent)


def caption(text: str, parent=None, tone: str = "muted") -> TextLabel:
    return TextLabel(text, "caption", tone, parent, wrap=True)


def caps(text: str, parent=None, tone: str = "dim") -> TextLabel:
    """Капсовая метка с разрядкой: заголовок секции, ключ показателя."""
    return TextLabel(text, "label", tone, parent, uppercase=True)


def micro(text: str, parent=None, tone: str = "dim") -> TextLabel:
    """Самая мелкая капсовая метка — подпись статус-строки и инспектора."""
    return TextLabel(text, "micro", tone, parent, uppercase=True)


def figure(value: str, parent=None, tone: str = "main") -> TextLabel:
    """Крупное число показателя. Табличные цифры обязательны: значение
    меняется из кода и не должно дёргать строку по ширине."""
    return TextLabel(str(value), "figure", tone, parent, tabular=True)


def value(text: str, parent=None, tone: str = "main") -> TextLabel:
    """Значение второго уровня: подпись строки, счётчик, время."""
    return TextLabel(str(text), "caption", tone, parent, tabular=True)


def mono(text: str, parent=None, tone: str = "muted") -> TextLabel:
    return TextLabel(str(text), "code", tone, parent)
