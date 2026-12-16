"""
Страница «Настройки» — master–detail.

── Почему переделана ────────────────────────────────────────────────────
Раньше это была колонка карточек шириной во всю страницу: подписи
прижимались к левому краю, поле управления повисало за серединой, а
правая половина окна (а на 1920 px — две трети) оставалась пустой.
Ощущение «здесь забыли доделать» создавала именно эта пустота.

Теперь вёрстка двухколоночная, как в системных настройках:
  • слева список разделов (QListWidget#SectionNav) с иконками;
  • справа содержимое выбранного раздела, разложенное редакционными
    строками: подпись и пояснение слева, управление справа.

Разделы — обычные QWidget, переключается видимость: пересобирать
их на каждый клик не нужно, а состояние полей сохраняется при
переключении (раньше настройка, не подтверждённая вводом, могла
сброситься при пересборке раскладки).

── Тема ─────────────────────────────────────────────────────────────────
Список тем берётся из themes.theme_keys() и theme_label(): их три
(graphite / paper / ice), и подписи человеку даёт сама тема. Ключи
старых тем (cyber-night и прочие) миграция в core/config.py
превращает в graphite, поэтому в списке не бывает «пустого» значения.

Публичное API: HotkeyButton.hotkey_changed, apply_theme(),
apply_compact_mode(), _sync_theme_combo().
"""
from __future__ import annotations

import os
import sys
import winreg
from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QKeyEvent, QMouseEvent
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QHBoxLayout, QListWidget,
    QListWidgetItem, QPushButton, QSizePolicy, QStackedWidget,
    QVBoxLayout, QWidget,
)

from core.config import CONFIG
from core.hotkeys import hotkeys
from core.logger import log
from core.paths import APP_DATA

# Пути пишутся шаблоном: реальный путь содержит имя учётной записи и
# утекал бы в скриншоты и в переписку при разборе проблем.
from core.version import __version__ as APP_VERSION
from ui.theme.themes import resolve_key, theme_keys, theme_label
from ui.widgets.icons import glyph_color, icon
from ui.widgets.typography import TextLabel


AUTORUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
AUTORUN_NAME = "SentinelOS"

NAV_W = 210
ICON_PX = 15
HOTKEY_W = 240

# Разделы настроек: (ключ, подпись, глиф).
SECTIONS = (
    ("look",      "Внешний вид",   "sun"),
    ("hotkey",    "Горячая клавиша", "keyboard"),
    ("autostart", "Автозапуск",    "power"),
    ("data",      "Данные и журнал", "database"),
)


class HotkeyButton(QPushButton):
    """Кнопка, которая ловит комбинации клавиш и кнопок мыши (Mouse3/4/5)."""

    hotkey_changed = Signal(str)

    MOUSE_MAP = {
        Qt.MiddleButton: "MOUSE3",
        Qt.XButton1:     "MOUSE4",
        Qt.XButton2:     "MOUSE5",
    }

    def __init__(self, current_combo: str, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self._listening = False
        self._pressed_tokens = []
        self._active_buttons = set()
        self._theme: dict = {}
        self._icon_size = QSize(ICON_PX, ICON_PX)
        self._set_display(current_combo)

        self.clicked.connect(self._start_listening)

    # ── Публичное ────────────────────────────────────────────────────────
    def apply_theme(self, theme: dict):
        self._theme = theme or {}
        self.setIconSize(self._icon_size)
        self._refresh_icon()

    def set_display(self, text: str):
        """Показать сочетание без сигнала (используется при отмене)."""
        self._set_display(text)

    # ── Внутреннее ───────────────────────────────────────────────────────
    def _set_display(self, text: str):
        self.setText(text)
        self.setObjectName("HotkeyBtn")
        self._refresh_icon()
        self._restyle()

    def _refresh_icon(self):
        role = "danger" if self.objectName() == "HotkeyBtnActive" else "dim"
        self.setIcon(icon("keyboard", glyph_color(self._theme, role), ICON_PX))

    def _restyle(self):
        self.setStyleSheet("")
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def _start_listening(self):
        if self._listening:
            return
        self._listening = True
        self._pressed_tokens.clear()
        self._active_buttons.clear()
        self.setText("Нажмите клавиши или кнопки мыши...")
        self.setObjectName("HotkeyBtnActive")
        self._refresh_icon()
        self._restyle()
        self.setFocus()
        self.grabMouse()

    def _finish_listening(self, combo_str: str = None):
        self._listening = False
        self.releaseMouse()
        self.setObjectName("HotkeyBtn")
        if combo_str:
            self._set_display(combo_str)
            self.hotkey_changed.emit(combo_str)
        else:
            self._refresh_icon()
            self._restyle()

    def mousePressEvent(self, event: QMouseEvent):
        if not self._listening:
            super().mousePressEvent(event)
            return

        event.accept()
        btn = event.button()

        if btn == Qt.LeftButton:
            if self._pressed_tokens:
                self._finish_listening("+".join(self._pressed_tokens))
            return

        token = self.MOUSE_MAP.get(btn)
        if token:
            self._active_buttons.add(btn)
            if token not in self._pressed_tokens:
                self._pressed_tokens.append(token)
            self.setText(" + ".join(self._pressed_tokens) + " ...")

    def mouseReleaseEvent(self, event: QMouseEvent):
        if not self._listening:
            super().mouseReleaseEvent(event)
            return

        event.accept()
        btn = event.button()
        if btn in self._active_buttons:
            self._active_buttons.discard(btn)
            if not self._active_buttons and self._pressed_tokens:
                self._finish_listening("+".join(self._pressed_tokens))

    def keyPressEvent(self, event: QKeyEvent):
        if not self._listening:
            super().keyPressEvent(event)
            return

        event.accept()
        key = event.key()
        mods = event.modifiers()

        if key == Qt.Key_Escape:
            self._finish_listening()
            self._set_display("Отменено")
            return

        parts = []
        if mods & Qt.ControlModifier:
            parts.append("CTRL")
        if mods & Qt.ShiftModifier:
            parts.append("SHIFT")
        if mods & Qt.AltModifier:
            parts.append("ALT")

        if key in (Qt.Key_Control, Qt.Key_Shift, Qt.Key_Alt):
            return

        key_str = ""
        if Qt.Key_A <= key <= Qt.Key_Z or Qt.Key_0 <= key <= Qt.Key_9:
            key_str = chr(key)
        elif Qt.Key_F1 <= key <= Qt.Key_F12:
            key_str = f"F{key - Qt.Key_F1 + 1}"

        if key_str:
            for t in self._pressed_tokens:
                if t not in parts:
                    parts.append(t)
            parts.append(key_str)
            self._finish_listening("+".join(parts))
        else:
            self._finish_listening()
            self.setText("Не поддерживается")


class SettingsPage(QWidget):
    def __init__(self, main_window, theme):
        super().__init__()
        self.mw = main_window
        self.theme = theme or {}

        outer = QVBoxLayout(self)
        outer.setContentsMargins(*CONFIG.margins(24, 20, 24, 20))
        outer.setSpacing(CONFIG.spacing(14))

        self.lbl_title = TextLabel("Настройки", "title", "main", self,
                                   object_name="PageTitle")
        outer.addWidget(self.lbl_title)

        self.lbl_sub = TextLabel(
            "Оформление, горячая клавиша, автозапуск и расположение данных.",
            "subtitle", "muted", self, object_name="PageSubtitle",
        )
        outer.addWidget(self.lbl_sub)

        split = QHBoxLayout()
        split.setSpacing(18)

        # ── Слева: разделы ──────────────────────────────────────────────
        self.nav = QListWidget()
        self.nav.setObjectName("SectionNav")
        self.nav.setFixedWidth(NAV_W)
        self.nav.setFocusPolicy(Qt.NoFocus)
        for key, label, glyph in SECTIONS:
            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, key)
            item.setIcon(icon(glyph, glyph_color(self.theme, "dim"), ICON_PX))
            item.setSizeHint(QSize(NAV_W - 14, 34))
            self.nav.addItem(item)
        self.nav.currentRowChanged.connect(self._on_section)
        split.addWidget(self.nav, 0, Qt.AlignTop)

        # ── Справа: содержимое раздела ──────────────────────────────────
        self.pages = QStackedWidget()
        self.pages.addWidget(self._page_look())
        self.pages.addWidget(self._page_hotkey())
        self.pages.addWidget(self._page_autostart())
        self.pages.addWidget(self._page_data())
        split.addWidget(self.pages, 1)

        outer.addLayout(split, 1)

        self.nav.setCurrentRow(0)

    # ══ Разделы ══════════════════════════════════════════════════════════
    def _page_look(self) -> QWidget:
        page = self._page()
        card = self._card(page)

        row = self._row(card)
        row.layout().addLayout(self._texts(
            row, "Тема оформления",
            "Graphite — рабочая тёмная, Paper — светлая, Ice — холодная",
        ), 1)
        self.cb_theme = QComboBox()
        for key in theme_keys():
            self.cb_theme.addItem(theme_label(key), key)
        self._select_data(self.cb_theme, resolve_key(CONFIG.theme))
        self.cb_theme.currentIndexChanged.connect(self._on_theme)
        self.cb_theme.setMinimumWidth(160)
        row.layout().addWidget(self.cb_theme, 0, Qt.AlignVCenter)

        row = self._row(card)
        row.layout().addLayout(self._texts(
            row, "Компактный режим",
            "Уменьшает отступы страниц примерно на треть",
        ), 1)
        self.cb_compact = QCheckBox("Включено")
        self.cb_compact.setChecked(CONFIG.compact_mode)
        self.cb_compact.toggled.connect(self._on_compact)
        row.layout().addWidget(self.cb_compact, 0, Qt.AlignVCenter)

        row = self._row(card, last=True)
        row.layout().addLayout(self._texts(
            row, "Анимации интерфейса",
            "Числа, страницы, тумблеры и терминал двигаются плавно. "
            "Снимите галочку — всё будет появляться мгновенно.",
        ), 1)
        self.cb_anim = QCheckBox("Включены")
        self.cb_anim.setChecked(bool(getattr(CONFIG, "animations", True)))
        self.cb_anim.toggled.connect(self._on_animations)
        row.layout().addWidget(self.cb_anim, 0, Qt.AlignVCenter)

        card.layout().addStretch(1)
        return page

    def _page_hotkey(self) -> QWidget:
        page = self._page()
        card = self._card(page)

        row = self._row(card, last=True)
        row.layout().addLayout(self._texts(
            row, "Затемнение экранов",
            "Работает глобально, даже когда окно свёрнуто. Чтобы сменить "
            "сочетание, кликните по кнопке и зажмите клавиши или кнопки "
            "мыши; Esc — отмена.",
        ), 1)

        self.btn_hotkey = HotkeyButton(CONFIG.hotkey_combo)
        self.btn_hotkey.setFixedWidth(HOTKEY_W)
        self.btn_hotkey.setMinimumHeight(34)
        self.btn_hotkey.apply_theme(self.theme)
        self.btn_hotkey.hotkey_changed.connect(self._on_hotkey_changed)
        row.layout().addWidget(self.btn_hotkey, 0, Qt.AlignVCenter)

        card.layout().addStretch(1)
        return page

    def _page_autostart(self) -> QWidget:
        page = self._page()
        card = self._card(page)

        # Состояние реестра отдельной строкой не показываем: подпись
        # «есть / нет» ничего не добавляла к галочке — она и так одна
        # ставится из реестра и одна его меняет.
        row = self._row(card, last=True)
        row.layout().addLayout(self._texts(
            row, "Запускать при входе в Windows",
            "Программа стартует свёрнутой в трей и не мешает работе",
        ), 1)
        self.cb_autostart = QCheckBox("Включено")
        self.cb_autostart.setChecked(self._is_autostart())
        self.cb_autostart.toggled.connect(self._on_autostart)
        row.layout().addWidget(self.cb_autostart, 0, Qt.AlignVCenter)

        card.layout().addStretch(1)
        return page

    def _page_data(self) -> QWidget:
        page = self._page()
        card = self._card(page)

        row = self._row(card)
        row.layout().addLayout(self._texts(
            row, "Папка данных",
            r"%APPDATA%\SentinelOS — настройки, журнал, плагины, карантин",
        ), 1)
        btn_data = QPushButton("Открыть")
        btn_data.setCursor(Qt.PointingHandCursor)
        btn_data.setIcon(icon("folder-open", glyph_color(self.theme, "dim"),
                              ICON_PX))
        btn_data.setIconSize(QSize(ICON_PX, ICON_PX))
        btn_data.setToolTip(str(APP_DATA))
        btn_data.clicked.connect(self._open_data)
        row.layout().addWidget(btn_data, 0, Qt.AlignVCenter)

        row = self._row(card)
        row.layout().addLayout(self._texts(
            row, "Журнал работы",
            r"%APPDATA%\SentinelOS\sentinel.log",
        ), 1)
        btn_log = QPushButton("Открыть")
        btn_log.setCursor(Qt.PointingHandCursor)
        btn_log.setIcon(icon("file", glyph_color(self.theme, "dim"), ICON_PX))
        btn_log.setIconSize(QSize(ICON_PX, ICON_PX))
        btn_log.clicked.connect(self._open_log)
        row.layout().addWidget(btn_log, 0, Qt.AlignVCenter)

        row = self._row(card, last=True)
        row.layout().addLayout(self._texts(
            row, "Версия программы", "",
        ), 1)
        self.lbl_version = TextLabel(APP_VERSION, "body-medium", "main", row,
                                     tabular=True)
        row.layout().addWidget(self.lbl_version, 0, Qt.AlignVCenter)

        card.layout().addStretch(1)
        return page

    # ══ Хелперы вёрстки ══════════════════════════════════════════════════
    def _page(self) -> QWidget:
        """Пустая страница раздела.

        Каждый раздел — отдельный виджет в QStackedWidget: состояние
        полей сохраняется при переключении, пересобирать раскладку
        на каждый клик не нужно.
        """
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        page.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        return page

    def _card(self, page: QWidget) -> QFrame:
        card = QFrame()
        card.setObjectName("Card")
        card.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(18, 8, 18, 8)
        lay.setSpacing(0)
        page.layout().addWidget(card)
        page.layout().addStretch(1)
        return card

    def _row(self, card: QFrame, last: bool = False) -> QFrame:
        row = QFrame(card)
        row.setObjectName("RowLast" if last else "Row")
        # Высота с запасом на пояснение в две строки: длинные подсказки
        # (путь реестра, зажатие кнопок мыши) иначе обрезались.
        row.setFixedHeight(68)
        lay = QHBoxLayout(row)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        card.layout().addWidget(row)
        return row

    @staticmethod
    def _texts(row, label: str, hint: str) -> QVBoxLayout:
        box = QVBoxLayout()
        box.setSpacing(1)
        box.addWidget(TextLabel(label, "body-medium", "main", row,
                                object_name="RowLabel"))
        if hint:
            hint_lbl = TextLabel(hint, "caption", "dim", row, wrap=True,
                                 object_name="RowHint")
            box.addWidget(hint_lbl)
        return box

    @staticmethod
    def _select_data(combo: QComboBox, value):
        for i in range(combo.count()):
            if combo.itemData(i) == value:
                combo.setCurrentIndex(i)
                return

    # ══ Разделы: переключение ════════════════════════════════════════════
    def _on_section(self, row: int):
        if 0 <= row < self.pages.count():
            self.pages.setCurrentIndex(row)

    # ══ Обработчики ══════════════════════════════════════════════════════
    def _on_theme(self, _idx):
        key = self.cb_theme.currentData()
        if not key:
            return
        CONFIG.theme = key
        CONFIG.save()
        self.mw._apply_theme(key)
        self.mw.toast(f"Оформление: {theme_label(key)}", kind="ok",
                      title="ТЕМА", timeout=2200)

    def _on_compact(self, checked: bool):
        CONFIG.compact_mode = checked
        CONFIG.save()
        # Отступы пересобираются сразу, без перезапуска приложения.
        self.mw.apply_compact_mode()
        log.info(f"[ВИД] Компактный режим: {'вкл' if checked else 'выкл'}")
        self.mw.toast("Компактный режим " + ("включён" if checked else "выключен"),
                      kind="info", title="ВИД", timeout=2000)

    def _on_animations(self, checked: bool):
        """Галочка «Анимации интерфейса».

        Настройка читается виджетами при каждом запуске анимации
        (ui/theme/motion.py), поэтому достаточно сохранить её и попросить
        страницы пересчитать свои длительности.
        """
        CONFIG.animations = bool(checked)
        CONFIG.save()
        if hasattr(self.mw, "apply_animations"):
            self.mw.apply_animations()
        log.info(f"[ВИД] Анимации: {'вкл' if checked else 'выкл'}")
        self.mw.toast("Анимации " + ("включены" if checked else "выключены"),
                      kind="info", title="ВИД", timeout=2000)

    def _is_autostart(self) -> bool:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTORUN_KEY, 0,
                                winreg.KEY_READ) as k:
                val, _ = winreg.QueryValueEx(k, AUTORUN_NAME)
                return bool(val)
        except Exception:
            return False

    def _launch_command(self) -> str:
        """Команда для автозапуска и ярлыков.

        В собранном .exe достаточно запустить сам exe с --minimized:
        интерпретатор и библиотеки уже внутри. При запуске из исходников
        нужен pythonw.exe — иначе на секунду мелькает чёрное окно консоли.
        """
        from core.paths import IS_FROZEN, ROOT

        if IS_FROZEN:
            return f'"{Path(sys.executable).resolve()}" --minimized'

        script = (ROOT / "main.pyw").resolve()
        pythonw = Path(sys.executable).parent / "pythonw.exe"
        if not pythonw.exists():
            pythonw = Path(sys.executable)
        return f'"{pythonw}" "{script}" --minimized'

    def _on_autostart(self, checked: bool):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTORUN_KEY, 0,
                                winreg.KEY_WRITE) as k:
                if checked:
                    winreg.SetValueEx(k, AUTORUN_NAME, 0, winreg.REG_SZ,
                                      self._launch_command())
                    CONFIG.autostart_registered = True
                    CONFIG.save()
                    log.ok("[АВТОСТАРТ] Включён (тихий старт в трей).")
                    self.mw.toast("Автозапуск включён", kind="ok",
                                  title="АВТОЗАПУСК")
                else:
                    try:
                        winreg.DeleteValue(k, AUTORUN_NAME)
                    except FileNotFoundError:
                        pass
                    CONFIG.autostart_registered = False
                    CONFIG.save()
                    log.warn("[АВТОСТАРТ] Отключён.")
                    self.mw.toast("Автозапуск выключен", kind="warn",
                                  title="АВТОЗАПУСК")
        except Exception as e:
            log.error(f"[АВТОСТАРТ] {e}")
            self.mw.toast("Не удалось изменить автозапуск: проверьте права",
                          kind="err", title="АВТОЗАПУСК")

    def _on_hotkey_changed(self, combo: str):
        CONFIG.hotkey_combo = combo
        CONFIG.save()
        hotkeys.set_combo(combo)
        log.ok(f"[ХОТКЕЙ] Сохранено новое комбо: {combo}")
        self.mw.toast(f"Горячая клавиша: {combo}", kind="ok", title="ХОТКЕЙ")

    def _open_data(self):
        try:
            os.startfile(str(APP_DATA))
        except Exception as e:
            log.error(f"Не открыть {APP_DATA}: {e}")

    def _open_log(self):
        from core.paths import LOG_FILE
        target = LOG_FILE if LOG_FILE.exists() else LOG_FILE.parent
        try:
            os.startfile(str(target))
        except Exception as e:
            log.error(f"Не открыть журнал: {e}")

    # ══ Контракт страницы ════════════════════════════════════════════════
    def apply_theme(self, theme):
        """Синхронизирует вёрстку с реально активной темой.

        При смене темы другими способами (команда `theme <имя>`
        в терминале) список раздела оставался
        на прошлом значении и показывал неверную тему.
        """
        self.theme = theme or {}
        self._sync_theme_combo()
        if hasattr(self, "btn_hotkey"):
            self.btn_hotkey.apply_theme(self.theme)
        for i in range(self.nav.count()):
            item = self.nav.item(i)
            key = item.data(Qt.UserRole)
            glyph = next((g for k, _l, g in SECTIONS if k == key), "dot")
            item.setIcon(icon(glyph, glyph_color(self.theme, "dim"), ICON_PX))
        for label in self.findChildren(TextLabel):
            try:
                label.set_theme(self.theme)
            except Exception:
                pass

    def _sync_theme_combo(self):
        """Ставит в списке текущую тему из CONFIG, без лишних сигналов."""
        if not hasattr(self, "cb_theme"):
            return
        key = resolve_key(CONFIG.theme)
        if self.cb_theme.currentData() == key:
            return
        # Блокируем сигнал: иначе смена индекса вызвала бы _on_theme
        # и повторное применение той же темы.
        self.cb_theme.blockSignals(True)
        self._select_data(self.cb_theme, key)
        self.cb_theme.blockSignals(False)

    def apply_compact_mode(self):
        lay = self.layout()
        if lay is not None:
            lay.setContentsMargins(*CONFIG.margins(24, 20, 24, 20))
            lay.setSpacing(CONFIG.spacing(14))
