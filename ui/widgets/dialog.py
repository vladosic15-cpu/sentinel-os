"""
Своё модальное окно Sentinel OS вместо QMessageBox.

Почему QMessageBox не годится:
  • он рисуется системным шрифтом и системными кнопками — в тёмной теме
    посреди окна оказывается светлая прямоугольная полоса из Windows 11
    с акцентом из «Персонализации», а не из палитры Sentinel;
  • заголовок окна — системный, с иконкой приложения из exe;
  • на нём нельзя разместить свой текст в две колонки, капсовую метку
    и разрушающую кнопку с внятной иерархией.

Как устроено:
  • безрамочное окно с прозрачным фоном и карточкой внутри — только так
    получаются скруглённые углы у окна;
  • мягкая тень через QGraphicsDropShadowEffect (это НЕ эффект
    прозрачности, grab() он не ломает);
  • полоса заголовка работает как ручка перетаскивания;
  • кнопки — обычные QPushButton с именами объектов из QSS
    (AccentBtn / DangerBtn / GhostBtn): цвета, наведение и нажатие
    уже описаны в дизайн-системе, дублировать их в коде не нужно;
  • кнопка подтверждения помечена как default — Enter работает мышью
    и клавиатурой одинаково, а Esc закрывает окно отказом.

Публичное API:
    SentinelDialog.confirm(parent, title, text, ...) -> bool
    SentinelDialog.notify(parent, title, text, ...)  -> bool
    apply_theme(theme), set_kind(kind)
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtWidgets import (
    QDialog, QFrame, QGraphicsDropShadowEffect, QHBoxLayout, QPushButton,
    QVBoxLayout, QWidget,
)

from ui.theme.themes import color as theme_color
from ui.widgets.icons import IconButton, IconLabel
from ui.widgets.typography import TextLabel, tone_color

# Вид окна -> (глиф, роль цвета).
KINDS = {
    "info":    ("info", "accent"),
    "ok":      ("check-circle", "second"),
    "warn":    ("alert", "warn"),
    "err":     ("x-circle", "danger"),
    "danger":  ("alert", "danger"),
    "shield":  ("shield-check", "accent"),
}

FALLBACK_CARD = "#17191E"
FALLBACK_SHADOW = "rgba(0, 0, 0, 0.5)"

SHADOW_MARGIN = 16     # место вокруг карточки под тень
HEAD_H = 44


class SentinelDialog(QDialog):
    """Модальное окно в палитре темы."""

    def __init__(self, parent=None, theme=None, title: str = "", text: str = "",
                 kind: str = "info", ok_text: str = "Понятно",
                 cancel_text: str = "", danger: bool = False, width: int = 440):
        super().__init__(parent)
        self._theme = theme or {}
        self._kind = kind if kind in KINDS else "info"
        self._drag_from = None

        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setModal(True)
        self.setWindowTitle(title or "Sentinel OS")
        self.setFixedWidth(int(width) + SHADOW_MARGIN * 2)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(SHADOW_MARGIN, SHADOW_MARGIN,
                                 SHADOW_MARGIN, SHADOW_MARGIN)
        outer.setSpacing(0)

        self.card = QFrame()
        self.card.setObjectName("DialogCard")
        self.card.setAttribute(Qt.WA_StyledBackground, True)
        outer.addWidget(self.card)

        card_lay = QVBoxLayout(self.card)
        card_lay.setContentsMargins(20, 0, 20, 18)
        card_lay.setSpacing(14)

        # ── Заголовок: за него окно таскается, справа — закрытие ──────────
        self.head = QWidget(self.card)
        self.head.setFixedHeight(HEAD_H)
        self.head.setCursor(Qt.SizeAllCursor)
        self.head.installEventFilter(self)
        head_lay = QHBoxLayout(self.head)
        head_lay.setContentsMargins(0, 0, 0, 0)
        head_lay.setSpacing(10)

        self.icon = IconLabel(KINDS[self._kind][0], self.head, size=18,
                              color_value=tone_color(self._theme,
                                                     KINDS[self._kind][1]))
        head_lay.addWidget(self.icon)

        self.lbl_title = TextLabel(title or "Sentinel OS", "body-strong",
                                   "main", self.head)
        head_lay.addWidget(self.lbl_title, 1)

        self.btn_x = IconButton("x", box=(26, 24), icon_size=14, radius=6,
                                variant="ghost", tooltip="Закрыть")
        self.btn_x.set_theme(self._theme)
        self.btn_x.clicked.connect(self.reject)
        head_lay.addWidget(self.btn_x)

        card_lay.addWidget(self.head)

        # ── Текст ────────────────────────────────────────────────────────
        text_w = int(width) - 40
        self.lbl_text = TextLabel(text or "", "body", "muted", self.card,
                                  wrap=True)
        self.lbl_text.setFixedWidth(text_w)
        self.lbl_text.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        card_lay.addWidget(self.lbl_text)

        # ── Кнопки ───────────────────────────────────────────────────────
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        row.addStretch(1)

        self.btn_cancel = None
        if cancel_text:
            self.btn_cancel = QPushButton(cancel_text)
            self.btn_cancel.setObjectName("GhostBtn")
            self.btn_cancel.setCursor(Qt.PointingHandCursor)
            self.btn_cancel.setAutoDefault(False)
            self.btn_cancel.clicked.connect(self.reject)
            row.addWidget(self.btn_cancel)

        self.btn_ok = QPushButton(ok_text or "Понятно")
        self.btn_ok.setObjectName("DangerBtn" if danger else "AccentBtn")
        self.btn_ok.setCursor(Qt.PointingHandCursor)
        self.btn_ok.setAutoDefault(False)
        self.btn_ok.setDefault(True)
        self.btn_ok.clicked.connect(self.accept)
        row.addWidget(self.btn_ok)

        card_lay.addLayout(row)

        self._shadow = QGraphicsDropShadowEffect(self.card)
        self._shadow.setBlurRadius(34)
        self._shadow.setOffset(0, 8)
        self.card.setGraphicsEffect(self._shadow)

        self.apply_theme(self._theme)

    # ── Публичное ────────────────────────────────────────────────────────
    def apply_theme(self, theme: dict):
        self._theme = theme or {}
        card = theme_color(self._theme.get("bg_head"), FALLBACK_CARD)
        # Граница берётся как есть: tint() ЗАДАЁТ альфу заново, поэтому
        # tint(border, 0.95) давал почти белую рамку вместо микрограницы.
        edge = theme_color(self._theme.get("border"), "#2A2D34")

        self.card.setStyleSheet(
            "QFrame#DialogCard {{"
            " background: rgba({r}, {g}, {b}, 255);"
            " border: 1px solid rgba({er}, {eg}, {eb}, {ea});"
            " border-radius: 12px;"
            "}}".format(
                r=card.red(), g=card.green(), b=card.blue(),
                er=edge.red(), eg=edge.green(), eb=edge.blue(),
                ea=round(edge.alphaF() * 255),
            )
        )

        shadow = theme_color(self._theme.get("shadow"), FALLBACK_SHADOW)
        shadow.setAlpha(min(200, max(60, shadow.alpha())))
        self._shadow.setColor(shadow)

        self.lbl_title.set_theme(self._theme)
        self.lbl_text.set_theme(self._theme)
        self.icon.set_color(tone_color(self._theme, KINDS[self._kind][1]))
        self.btn_x.set_theme(self._theme)

    def set_kind(self, kind: str):
        self._kind = kind if kind in KINDS else "info"
        self.icon.set_icon(KINDS[self._kind][0])
        self.icon.set_color(tone_color(self._theme, KINDS[self._kind][1]))

    def set_text(self, text: str):
        self.lbl_text.set_text(text or "")

    def set_title(self, title: str):
        self.lbl_title.set_text(title or "")

    def mark_danger(self, danger: bool = True):
        self.btn_ok.setObjectName("DangerBtn" if danger else "AccentBtn")
        # Переименование objectName требует повторного применения QSS,
        # иначе кнопка остаётся перекрашенной как была.
        self.btn_ok.style().unpolish(self.btn_ok)
        self.btn_ok.style().polish(self.btn_ok)

    # ── Готовые сценарии ────────────────────────────────────────────────
    @classmethod
    def confirm(cls, parent, title: str, text: str,
                ok_text: str = "Подтвердить", cancel_text: str = "Отмена",
                kind: str = "warn", danger: bool = False,
                theme=None) -> bool:
        """Вопрос «да / нет». True — пользователь подтвердил."""
        dlg = cls(parent, theme=theme, title=title, text=text, kind=kind,
                  ok_text=ok_text, cancel_text=cancel_text or "Отмена",
                  danger=danger)
        return dlg.exec() == QDialog.Accepted

    @classmethod
    def notify(cls, parent, title: str, text: str, kind: str = "info",
               ok_text: str = "Понятно", theme=None) -> bool:
        """Сообщение с одной кнопкой."""
        dlg = cls(parent, theme=theme, title=title, text=text, kind=kind,
                  ok_text=ok_text, cancel_text="")
        dlg.exec()
        return True

    # ── Перетаскивание и позиционирование ───────────────────────────────
    def showEvent(self, event):
        super().showEvent(event)
        if not getattr(self, "_centered", False):
            self._centered = True
            parent = self.parentWidget()
            if parent is not None:
                geo = parent.window().frameGeometry()
                self.move(geo.center() - self.rect().center())

    def eventFilter(self, obj, event):
        if obj is self.head:
            etype = event.type()
            if etype == QEvent.MouseButtonPress and \
                    event.button() == Qt.LeftButton:
                self._drag_from = (event.globalPosition().toPoint()
                                   - self.frameGeometry().topLeft())
                return True
            if etype == QEvent.MouseMove and self._drag_from is not None:
                self.move(event.globalPosition().toPoint() - self._drag_from)
                return True
            if etype == QEvent.MouseButtonRelease:
                self._drag_from = None
                return True
        return super().eventFilter(obj, event)

    def keyPressEvent(self, event):
        # Esc закрывает отказом, Enter — подтверждением (кнопка помечена
        # как default, но у безрамочного окна это работает только
        # вместе с явной обработкой здесь).
        if event.key() == Qt.Key_Escape:
            self.reject()
            return
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and \
                not self.btn_ok.hasFocus():
            self.accept()
            return
        super().keyPressEvent(event)


def notify(parent, title: str, text: str, kind: str = "info",
           theme=None) -> bool:
    """Короткая форма сообщения: SentinelDialog.notify(...)."""
    return SentinelDialog.notify(parent, title, text, kind=kind, theme=theme)


def confirm(parent, title: str, text: str, ok_text: str = "Подтвердить",
            cancel_text: str = "Отмена", kind: str = "warn",
            danger: bool = False, theme=None) -> bool:
    """Короткая форма вопроса: SentinelDialog.confirm(...)."""
    return SentinelDialog.confirm(parent, title, text, ok_text=ok_text,
                                  cancel_text=cancel_text, kind=kind,
                                  danger=danger, theme=theme)
