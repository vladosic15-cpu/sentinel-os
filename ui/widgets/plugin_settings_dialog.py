"""
Окно настроек плагина.

Плагин отдаёт свой виджет через get_settings_widget(parent), а это окно
даёт ему рамку в стиле темы, заголовок и кнопку «Готово».

Зачем отдельное окно, а не секция на странице «Плагины»: у плагина
может быть много настроек (у «Музыка HUD» их больше пятнадцати),
и они раздували бы строку списка. Модальное окно заодно гарантирует,
что пользователь закроет его и настройки применятся сразу.

── Что изменилось на этапе 3 ────────────────────────────────────────────
1. Эмодзи в заголовке заменён глифом плагина: ICON плагина прогоняется
   через icons.resolve(), поэтому сторонний плагин со старым «🎵»
   получает векторный глиф из набора, а не цветной системный символ.
2. Вопрос о конфликте горячей клавиши задаётся своим окном
   (SentinelDialog), а не QMessageBox: системный диалог рисуется
   системным шрифтом и кнопками и посреди тёмного окна выглядит
   чужим. Функция confirm_hotkey_assignment вызывается плагинами
   (fps_overlay, now_playing_hud) — её подпись сохранена.
3. Рамка окна берётся из QSS (DialogHead / DialogFoot), а не из правил
   совместимости старых страниц: их больше нет в дизайн-системе.

Тема передаётся снаружи и пробрасывается в виджет плагина, если тот
умеет apply_theme: иначе панель настроек оставалась бы в цветах
темы, которая была активна в момент её создания.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QPushButton, QScrollArea, QVBoxLayout,
    QWidget,
)

from core.hotkey_conflicts import conflicts_for, describe_conflict, normalize
from core.logger import log
from ui.widgets.dialog import SentinelDialog
from ui.widgets.icons import IconLabel, resolve
from ui.widgets.typography import TextLabel, tone_color


def confirm_hotkey_assignment(parent, combo: str, source: str, label: str) -> bool:
    """Спрашивает пользователя, если комбинация уже кем-то занята.

    Возвращает True, если назначение надо продолжить. Вызывается
    панелями настроек плагинов перед сохранением бинда — раньше
    конфликт молча приводил к тому, что одно нажатие срабатывало
    у нескольких оверлеев сразу, и они накладывались.

    source — машинный идентификатор того, кто назначает: он исключается
    из поиска, иначе бинд конфликтовал бы сам с собой.
    """
    combo = normalize(combo)
    if not combo:
        return True
    owners = conflicts_for(combo, ignore_source=source)
    if not owners:
        return True

    text = describe_conflict(combo, owners)
    for o in owners:
        log.warn(f"[ХОТКЕЙ] Конфликт: {label} пытается занять {combo}, "
                 f"уже занята ({o.label})")

    return SentinelDialog.confirm(
        parent,
        "Конфликт горячей клавиши",
        f"{text}\n\nОдно нажатие будет срабатывать у нескольких "
        "модулей сразу. Назначить комбинацию всё равно?",
        ok_text="Назначить",
        cancel_text="Отмена",
        kind="warn",
        theme=getattr(parent, "theme", None),
    )


class PluginSettingsDialog(QDialog):
    """Модальное окно с виджетом настроек плагина."""

    def __init__(self, parent, plugin, filename: str, theme: dict):
        super().__init__(parent)
        self.plugin = plugin
        self.filename = filename
        self.theme = theme or {}
        self._inner = None

        title = getattr(plugin, "NAME", filename)
        glyph = resolve(getattr(plugin, "ICON", "") or "puzzle")

        self.setWindowTitle(f"Настройки · {title}")
        self.setModal(True)
        self.setMinimumWidth(520)
        self.setMinimumHeight(360)
        # Стиль окна наследуется от главного окна (он родитель), поэтому
        # QSS темы уже действует.
        self.setObjectName("Root")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # ── Шапка ────────────────────────────────────────────────────────
        head = QFrame()
        head.setObjectName("DialogHead")
        head.setAttribute(Qt.WA_StyledBackground, True)
        hl = QHBoxLayout(head)
        hl.setContentsMargins(18, 12, 18, 12)
        hl.setSpacing(10)

        self.icon = IconLabel(glyph, head, size=18,
                              color_value=tone_color(self.theme, "main"))
        hl.addWidget(self.icon)

        self.lbl_title = TextLabel(title, "body-strong", "main", head,
                                   object_name="CardTitle")
        hl.addWidget(self.lbl_title)

        self.lbl_file = TextLabel(filename, "caption", "dim", head,
                                  object_name="MonoValue")
        hl.addWidget(self.lbl_file)
        hl.addStretch(1)

        ver = getattr(plugin, "VERSION", "")
        if ver:
            self.lbl_ver = TextLabel(f"v{ver}", "caption", "muted", head)
            hl.addWidget(self.lbl_ver)

        outer.addWidget(head)

        # ── Виджет настроек плагина ──────────────────────────────────────
        # Прокрутка на случай, если настроек много и окно меньше их
        # суммарной высоты. Без неё нижние поля просто обрезались бы.
        scroll = QScrollArea()
        scroll.setObjectName("PageScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        try:
            self._inner = plugin.get_settings_widget(self)
        except Exception as e:
            log.warn(f"[ПЛАГИНЫ] Настройки {filename}: {e}")
            self._inner = None

        self._missing = self._inner is None
        if self._missing:
            # Плагин объявил HAS_SETTINGS, но виджет не вернул —
            # честно говорим об этом вместо пустого окна.
            self._inner = QWidget()
            v = QVBoxLayout(self._inner)
            v.setContentsMargins(0, 0, 0, 0)
            v.addStretch(1)
            self.lbl_missing = TextLabel(
                "Этот плагин не предоставил панель настроек. "
                "Настроить его можно на его собственной странице.",
                "body", "muted", self._inner, wrap=True,
                object_name="EmptyHint",
            )
            self.lbl_missing.setAlignment(Qt.AlignCenter)
            v.addWidget(self.lbl_missing)
            v.addStretch(1)

        scroll.setWidget(self._inner)
        outer.addWidget(scroll, 1)

        # ── Нижняя панель с кнопкой ──────────────────────────────────────
        foot = QFrame()
        foot.setObjectName("DialogFoot")
        foot.setAttribute(Qt.WA_StyledBackground, True)
        fl = QHBoxLayout(foot)
        fl.setContentsMargins(18, 10, 18, 10)
        fl.setSpacing(10)

        self.lbl_hint = TextLabel(
            "Настройки применяются сразу — закрывать окно для этого не нужно",
            "caption", "dim", foot,
        )
        fl.addWidget(self.lbl_hint)
        fl.addStretch(1)

        btn_close = QPushButton("Готово")
        btn_close.setObjectName("AccentBtn")
        btn_close.setCursor(Qt.PointingHandCursor)
        btn_close.setDefault(True)
        btn_close.clicked.connect(self.accept)
        fl.addWidget(btn_close)

        outer.addWidget(foot)

        self._apply_theme(self.theme)

    # ── Тема ─────────────────────────────────────────────────────────────
    def _apply_theme(self, theme: dict):
        """Пробрасывает тему внутрь виджета настроек.

        Виджет плагина рисует себя сам, поэтому без явного вызова
        apply_theme он оставался в цветах прошлой темы — например,
        белые подписи на белом фоне в светлой теме.

        Тема отправляется в двух направлениях:
          • самому виджету — если он умеет apply_theme (панель целиком);
          • плагину — его apply_theme обходит дочерние кнопки
            (кнопки захвата комбинаций рисуют себя инлайном, и одним
            apply_theme на контейнере их не перекрасить).
        """
        self.theme = theme or {}
        for label in (self.lbl_title, self.lbl_file, self.lbl_hint):
            label.set_theme(self.theme)
        self.icon.set_color(tone_color(self.theme, "main"))

        if self._inner is not None:
            fn = getattr(self._inner, "apply_theme", None)
            if fn is not None:
                try:
                    fn(theme)
                except Exception as e:
                    log.warn(f"[ПЛАГИНЫ] Настройки {self.filename}, тема: {e}")

        plug_fn = getattr(self.plugin, "apply_theme", None)
        if plug_fn is not None:
            try:
                plug_fn(theme)
            except Exception as e:
                log.warn(f"[ПЛАГИНЫ] Настройки {self.filename}, "
                         f"тема плагина: {e}")

    def apply_theme(self, theme: dict):
        self._apply_theme(theme)
