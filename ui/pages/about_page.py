"""
Страница «Сведения» Sentinel OS.

Показывает версию, пути к данным и краткую инструкцию: что делать при
первом запуске, как установить плагин, где лежат настройки, что делать
при проблемах. Всё — прямо в программе, без выхода в интернет.

Версия нигде в тексте не вписана руками: она берётся из core/version.py.
Раньше в заголовке этого файла стояло «v1.0», и при выпуске 1.1
документация расходилась с программой.

── Что изменилось на этапе 3 ────────────────────────────────────────────
1. Разделы инструкции стали раскрывающимися (аккордеон с анимацией
   высоты). Текст про установку плагинов и разбор проблем длинный —
   одной простыней он выглядел как README, вставленный в окно.
2. Кнопки без эмодзи: «📁 / 🧩 / 📜» заменены векторными folder-open,
   puzzle, file. Системные эмодзи цветные и разной толщины, рядом
   с векторными иконками они выглядели чужими.
3. Пути к данным показываются шаблоном (%APPDATA%\\SentinelOS): реальный
   путь содержит имя учётной записи и утекал в скриншоты. Полный путь
   остался в подсказке кнопки.
4. Ошибки открытия папки показываются тостом, а не QMessageBox:
   системный диалог посреди тёмного окна выбивался из палитры.

Публичное API: apply_theme(), apply_compact_mode(). Константа REPO_URL
используется окном каталога дополнительных плагинов.
"""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QSize, Qt
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout,
    QWidget,
)

from core.config import CONFIG
from core.paths import APP_DATA, LOG_FILE, USER_PLUGINS_DIR
# Версия берётся из единого источника — core/version.py.
# Менять её нужно только там (см. docs/RELEASE.md).
from core.version import __version__ as APP_VERSION, APP_NAME
from ui.theme import motion
from ui.theme.themes import theme_label
from ui.widgets.brand_mark import SentinelMark
from ui.widgets.icons import IconButton, glyph_color, icon
from ui.widgets.typography import TextLabel


# Короткие записи путей для текста инструкции.
#
# Показывать реальный путь нельзя: он превращается в
# «C:\Users\<имя-аккаунта>\AppData\Roaming\SentinelOS» — длинную строку
# с чужим именем, которая занимает полстроки и путает пользователя.
# Переменная %APPDATA% одинакова для всех, короче и сразу понятна.
# Полные пути остаются в подсказках кнопок: они всплывают только
# при наведении, и там реальный путь как раз удобен.
APP_DATA_LABEL = r"%APPDATA%\SentinelOS"
PLUGINS_LABEL = r"%APPDATA%\SentinelOS\plugins"
LOG_LABEL = r"%APPDATA%\SentinelOS\sentinel.log"
# Буфер сортировщика лежит не в данных программы, а в «Загрузках» —
# там же, где лежит всё скачанное. Метка нужна отдельно: без неё
# пользователь ищет «Недавнее» в %APPDATA% и не находит.
DOWNLOADS_LABEL = r"%USERPROFILE%\Downloads"

# Адрес репозитория в одном месте: он нужен и на этой странице,
# и в тексте релиза, и в окне каталога дополнительных плагинов.
REPO_URL = "https://github.com/vladosic15-cpu/sentinel-os"

ICON_PX = 15
CARD_MS = 200


class AboutSection(QFrame):
    """Раскрывающийся раздел инструкции.

    Заголовок — IconButton: у него уже есть подсветка при наведении и
    векторная стрелка, которая меняет направление по состоянию.
    Тело анимируется по maximumHeight: длинные разделы иначе
    «выпрыгивают» и сдвигают остальные.
    """

    def __init__(self, title: str, body: str, theme: dict = None,
                 parent=None, expanded: bool = False):
        super().__init__(parent)
        self.setObjectName("AboutCard")
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        self._theme = theme or {}
        self._expanded = bool(expanded)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 8, 16, 8)
        outer.setSpacing(0)

        self.btn_head = IconButton(
            "chevron-down", title, box=(None, 32), icon_size=14, radius=6,
            variant="ghost", checkable=True, text_size=9.6,
            tooltip="Развернуть или свернуть раздел",
        )
        self.btn_head.set_theme(self._theme)
        self.btn_head.setChecked(self._expanded)
        self.btn_head.clicked.connect(self.toggle)
        outer.addWidget(self.btn_head)

        self.host = QWidget(self)
        host_lay = QVBoxLayout(self.host)
        host_lay.setContentsMargins(2, 0, 0, 8)
        host_lay.setSpacing(0)

        self.lbl_body = TextLabel(body, "body", "muted", self.host, wrap=True,
                                  object_name="AboutCardBody")
        # Текст можно выделять и копировать — удобно, например,
        # чтобы скопировать путь к папке плагинов.
        self.lbl_body.setTextInteractionFlags(
            Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard
        )
        host_lay.addWidget(self.lbl_body)
        outer.addWidget(self.host)

        self.host.setMaximumHeight(0 if not self._expanded else 16777215)
        self.host.setVisible(self._expanded)

        self._anim = QPropertyAnimation(self.host, b"maximumHeight", self)
        self._anim.setDuration(CARD_MS)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        if self._expanded:
            self.btn_head.set_icon("chevron-up")

    # ── Публичное ────────────────────────────────────────────────────────
    def toggle(self):
        self.set_expanded(not self._expanded)

    def set_expanded(self, expanded: bool, animate: bool = True):
        self._expanded = bool(expanded)
        self.btn_head.setChecked(self._expanded)
        self.btn_head.set_icon("chevron-up" if self._expanded
                               else "chevron-down")

        target = int(self.host.sizeHint().height()) if self._expanded else 0
        if self._expanded:
            self.host.setVisible(True)

        self._anim.stop()
        if not animate:
            self.host.setMaximumHeight(target)
            self.host.setVisible(self._expanded)
            return
        # Длительность читается на каждом раскрытии: выключенные
        # анимации действуют сразу, без перезапуска приложения.
        self._anim.setDuration(motion.ms(CARD_MS))
        if not motion.enabled():
            self.host.setMaximumHeight(target)
            self.host.setVisible(self._expanded)
            return
        current = self.host.maximumHeight()
        self._anim.setStartValue(0 if current > 100000 else int(current))
        self._anim.setEndValue(target)
        self._anim.start()

    def apply_theme(self, theme: dict):
        self._theme = theme or {}
        self.btn_head.set_theme(self._theme)
        self.lbl_body.set_theme(self._theme)


class AboutPage(QWidget):
    def __init__(self, main_window, theme):
        super().__init__()
        self.mw = main_window
        self.theme = theme or {}
        self._sections: list = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(*CONFIG.margins(24, 20, 24, 20))
        outer.setSpacing(CONFIG.spacing(14))

        # ── Шапка: знак, название, версия ────────────────────────────────
        head = QHBoxLayout()
        head.setSpacing(14)

        self.mark = SentinelMark(self, theme=self.theme, size=40)
        head.addWidget(self.mark, 0, Qt.AlignVCenter)

        titles = QVBoxLayout()
        titles.setSpacing(2)
        self.lbl_title = TextLabel(APP_NAME, "title", "main", self,
                                   object_name="PageTitle")
        titles.addWidget(self.lbl_title)
        self.lbl_sub = TextLabel(
            f"Командный центр · версия {APP_VERSION} · краткая инструкция "
            "и расположение данных",
            "subtitle", "muted", self, object_name="PageSubtitle",
        )
        titles.addWidget(self.lbl_sub)
        head.addLayout(titles, 1)

        self.pill_theme = TextLabel(theme_label(CONFIG.theme), "micro",
                                    "accent", self, uppercase=True,
                                    object_name="CountPill")
        self.pill_theme.setAlignment(Qt.AlignCenter)
        head.addWidget(self.pill_theme, 0, Qt.AlignVCenter)

        outer.addLayout(head)

        # ── Кнопки действий ──────────────────────────────────────────────
        row = QHBoxLayout()
        row.setSpacing(8)

        self.btn_data = self._action("Открыть папку данных", "folder-open",
                                     str(APP_DATA), self._open_data)
        row.addWidget(self.btn_data)

        self.btn_plugins = self._action("Папка плагинов", "puzzle",
                                        str(USER_PLUGINS_DIR),
                                        self._open_plugins)
        row.addWidget(self.btn_plugins)

        self.btn_log = self._action("Открыть журнал", "file", str(LOG_FILE),
                                    self._open_log)
        row.addWidget(self.btn_log)

        row.addStretch(1)
        outer.addLayout(row)

        # ── Прокручиваемое содержимое ────────────────────────────────────
        scroll = QScrollArea()
        scroll.setObjectName("PageScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        host = QWidget()
        host.setObjectName("PageBody")
        lay = QVBoxLayout(host)
        lay.setContentsMargins(0, 4, 6, 8)
        lay.setSpacing(8)

        for index, (section_title, body) in enumerate(self._content()):
            # Все разделы свёрнуты: страница встречает списком тем,
            # а не одним раскрытым текстом, который надо прокручивать
            # и закрывать, чтобы увидеть остальные.
            section = AboutSection(section_title, body, theme=self.theme,
                                   expanded=False)
            self._sections.append(section)
            lay.addWidget(section)

        lay.addStretch(1)
        scroll.setWidget(host)
        outer.addWidget(scroll, 1)

        self.apply_theme(self.theme)

    # ══ Содержимое ═══════════════════════════════════════════════════════
    def _action(self, text: str, glyph: str, tip: str, callback) -> QPushButton:
        btn = QPushButton(text)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setToolTip(tip)
        btn.setIconSize(QSize(ICON_PX, ICON_PX))
        btn.setProperty("glyph", glyph)
        btn.clicked.connect(callback)
        return btn

    def _content(self):
        """Список разделов: (заголовок, текст)."""
        # Публичный текст: без технических подробностей вроде способа
        # запуска. Разница между запуском из исходников и из установщика
        # интересна только разработчику, а пользователю даёт лишние вопросы.
        return [
            (
                "Что это",
                "Sentinel OS — центр управления Windows: показывает нагрузку "
                "компьютера, раскладывает загрузки по категориям, затемняет "
                "мониторы и расширяется плагинами.\n\n"
                "Программа запускается из меню «Пуск» или с ярлыка на рабочем "
                "столе. Значок в системном трее открывает окно в любой момент."
            ),
            (
                "Что нужно для запуска",
                "Ничего доустанавливать не нужно: интерпретатор Python "
                "и все библиотеки (PySide6, psutil, WMI, winrt) уже внутри "
                "программы. Первый запуск тоже не требует интернета "
                "и занимает пару секунд — окна первоначальной настройки нет.\n\n"
                "Всё, что программа меняет, лежит в отдельной папке "
                "в %APPDATA%: настройки, журнал, ваши плагины. Поэтому "
                "обновление и удаление программы их не затрагивают."
            ),
            (
                "Как установить плагин",
                "1. Откройте раздел «Плагины».\n"
                "2. Нажмите «Дополнительные» — там готовые плагины: "
                "FPS Оверлей, Музыка HUD, Трекер сессий. Выберите нужный "
                "и нажмите «Установить».\n"
                "3. Если у вас свой или скачанный файл .py — нажмите "
                "«Загрузить плагин» и выберите его.\n"
                "4. Плагин сразу копируется и запускается — перезапуск не нужен."
                "\n\n"
                "Дополнительные плагины едут вместе с программой, но каждый "
                "ставится отдельно: они тянут лишние библиотеки и нужны не всем, "
                "поэтому установщик остаётся лёгким, а вы берёте только то, "
                "чем пользуетесь.\n\n"
                "Установленные плагины хранятся в:\n"
                f"{PLUGINS_LABEL}\n\n"
                "Эта папка лежит в %APPDATA% и НЕ удаляется при обновлении "
                "или переустановке программы, поэтому плагины сохраняются."
            ),
            (
                "Горячие клавиши по умолчанию",
                "F8 — затемнение экранов\n"
                "F9 — FPS-оверлей (после установки плагина)\n"
                "F10 — HUD «Сейчас играет» (после установки плагина)\n\n"
                "Клавиши меняются в разделе «Настройки». Плагины могут "
                "назначать собственные сочетания клавиш и кнопки мыши — "
                "они настраиваются в карточке плагина."
            ),
            (
                "Где хранятся данные",
                "Все настройки, журналы и плагины находятся в одной папке:\n"
                f"{APP_DATA_LABEL}\n\n"
                "• config.json — настройки программы и плагинов\n"
                "• sentinel.log — журнал работы (помогает при разборе проблем)\n"
                "• plugins — установленные вами плагины\n"
                "• quarantine — файлы, перемещённые в карантин\n\n"
                "Скачанные файлы программа трогает только в «Загрузках»:\n"
                f"{DOWNLOADS_LABEL}\n\n"
                "• Недавнее — буфер: файл живёт тут, пока его размер\n"
                "меняется, потом уезжает в папку своей категории.\n"
                "Освободившееся место не нужно вычищать вручную.\n\n"
                "Кнопка «Открыть папку данных» вверху открывает её\n"
                "в Проводнике."
            ),
            (
                "Если что-то не работает",
                "Программа не запускается или окно настройки сообщает об "
                "ошибке:\n"
                "• проверьте интернет и повторите попытку;\n"
                "• запустите программу от имени администратора "
                "(правый клик по ярлыку → «Запуск от имени администратора»).\n\n"
                "Сообщение «Python не найден»:\n"
                "• запустите установщик Sentinel OS снова и согласитесь на "
                "автоматическую установку Python;\n"
                "• либо установите Python 3.10+ с сайта python.org, обязательно "
                "отметив галочку «Add python.exe to PATH».\n\n"
                "Плагин не загружается:\n"
                "• откройте раздел «История» — там указана причина;\n"
                "• чаще всего не хватает библиотеки, которую требует плагин: "
                "её имя будет написано в сообщении об ошибке.\n\n"
                "Подробности работы программы всегда есть в журнале:\n"
                f"{LOG_LABEL}"
            ),
            (
                "О проекте",
                f"{APP_NAME} {APP_VERSION} — утилита для Windows: собирает "
                "показатели компьютера, наводит порядок в папке загрузок, "
                "затемняет мониторы и расширяется плагинами.\n\n"
                "Лицензия MIT — программу можно свободно использовать, "
                "изменять и распространять, в том числе в составе "
                "коммерческих продуктов.\n\n"
                "Исходный код и сообщения об ошибках:\n"
                f"{REPO_URL}\n\n"
                "Использует: PySide6 (Qt for Python), psutil, WMI. "
                "Иконки — векторные, рисуются кодом."
            ),
            (
                "Удаление",
                "«Параметры Windows» → «Приложения» → Sentinel OS → «Удалить».\n\n"
                "Удаление программы НЕ затрагивает папку "
                f"{APP_DATA_LABEL} — настройки, журналы и установленные плагины "
                "остаются на месте. Если они больше не нужны, удалите эту "
                "папку вручную."
            ),
        ]

    # ══ Действия ═════════════════════════════════════════════════════════
    def _open_path(self, path: Path, title: str):
        try:
            path = Path(path)
            if not path.exists():
                self.mw.toast(f"Путь пока не создан: {path.name}", kind="warn",
                              title=title)
                return
            os.startfile(str(path))
        except Exception as e:
            self.mw.toast(f"Не удалось открыть: {e}", kind="err", title=title)

    def _open_data(self):
        self._open_path(APP_DATA, "ДАННЫЕ")

    def _open_plugins(self):
        self._open_path(USER_PLUGINS_DIR, "ПЛАГИНЫ")

    def _open_log(self):
        if LOG_FILE.exists():
            self._open_path(LOG_FILE, "ЖУРНАЛ")
        else:
            self._open_path(LOG_FILE.parent, "ЖУРНАЛ")

    # ══ Контракт страницы ════════════════════════════════════════════════
    def apply_theme(self, theme):
        self.theme = theme or {}
        self.mark.set_theme(self.theme)
        for btn in (self.btn_data, self.btn_plugins, self.btn_log):
            btn.setIcon(icon(btn.property("glyph"),
                             glyph_color(self.theme, "dim"), ICON_PX))
        self.pill_theme.set_text(theme_label(CONFIG.theme))
        for section in self._sections:
            section.apply_theme(self.theme)

    def apply_compact_mode(self):
        """Пересчитывает отступы под компактный режим.

        Без этого метода галочка «Компактный режим» не влияла на эту
        страницу до перезапуска приложения: главное окно обходит
        страницы и зовёт apply_compact_mode у каждой, а у этой
        его не было — остальные шесть его имели, и разница была
        незаметна, пока не сравнишь отступы на разных страницах.
        """
        lay = self.layout()
        if lay is not None:
            lay.setContentsMargins(*CONFIG.margins(24, 20, 24, 20))
            lay.setSpacing(CONFIG.spacing(14))
