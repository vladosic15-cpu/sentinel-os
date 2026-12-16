"""
Окно каталога дополнительных плагинов.

Дополнительные плагины (FPS Оверлей, Музыка HUD, Трекер сессий) едут
внутри поставки: их файлы лежат вместе с программой,
в _internal\\sentinel_app\\optional_plugins, поэтому в репозиторий
за ними ходить не нужно. Окно показывает список и даёт поставить
любой из них одной кнопкой — файл копируется в пользовательскую
папку плагинов и сразу загружается.

Почему копирование, а не установка «на месте»: приложение может стоять
в Program Files, куда писать нельзя, а при обновлении папка программы
перезаписывается целиком. Пользовательские плагины живут в %APPDATA%
и переживают и то, и другое.

── Что изменилось на этапе 3 ────────────────────────────────────────────
1. Ни одного эмодзи: глиф плагина берётся из описания как имя набора
   (play / music / chart) и рисуется IconLabel. Раньше это были «🎮»,
   «🎵», «📊» — цветные системные символы разного оптического размера.
2. Строки стали редакционными: глиф, имя с именем файла, описание,
   кнопка действия справа. Кнопка одна и меняет только вид по состоянию.
3. QMessageBox заменён своим окном (SentinelDialog): системный диалог
   посреди тёмного окна выбивался из палитры, а при ошибке установки
   длинный текст ошибки плагина в него не влезал.

Окно самодостаточно: не знает о странице плагинов ничего, кроме
колбэка «установлено» — тот пересобирает список.
"""
from __future__ import annotations

import shutil
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QPushButton, QScrollArea, QSizePolicy,
    QVBoxLayout, QWidget,
)

from core.config import CONFIG
from core.logger import log
from core.paths import optional_plugins_dir, plugins_dir
from plugins.loader import plugin_loader
from ui.widgets.dialog import SentinelDialog
from ui.widgets.icons import IconLabel, icon
from ui.widgets.skeleton import EmptyState
from ui.widgets.typography import TextLabel, tone_color


# Что показать в строке, кроме имени файла: глиф, название и расшифровка.
# Ключ — имя файла в optional_plugins/. Глиф задан именем набора:
# эмодзи здесь больше нет (см. ui/widgets/icons.py).
KNOWN = {
    "fps_overlay.py": (
        "play", "FPS Оверлей",
        "Счётчик кадров, время кадра и нагрузка ПК поверх игр. "
        "Настраиваются размер, прозрачность, состав метрик и угол экрана."
    ),
    "now_playing_hud.py": (
        "music", "Музыка HUD",
        "Текущий трек с обложкой и полосой прогресса. Работает через "
        "Windows Media (winrt) — потребуется дополнительная библиотека."
    ),
    "session_tracker.py": (
        "chart", "Трекер сессий",
        "Сколько времени уходит на приложения, с разбивкой по 15 "
        "категориям и историей по дням."
    ),
}

ICON_PX = 15
ROW_ICON = 22


class PluginCatalogDialog(QDialog):
    """Список дополнительных плагинов с установкой в один клик."""

    def __init__(self, parent=None, theme: dict = None, on_installed=None):
        super().__init__(parent)
        self.setObjectName("Root")
        self.setWindowTitle("Дополнительные плагины")
        self.setMinimumSize(720, 560)
        self.resize(760, 620)

        self.theme = theme or {}
        self._on_installed = on_installed
        self._rows: list = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 20, 22, 18)
        outer.setSpacing(12)

        self.lbl_title = TextLabel("Дополнительные плагины", "title", "main",
                                   self, object_name="PageTitle")
        outer.addWidget(self.lbl_title)

        self._src_dir = optional_plugins_dir()
        if self._src_dir is None:
            sub_text = (
                "В установленной программе этих плагинов нет — они лежат "
                "в репозитории проекта, рядом с исходным кодом. Ниже — что "
                "доступно, и как это поставить."
            )
        else:
            sub_text = (
                "Эти плагины едут вместе с программой, но не запускаются "
                "сами — поставьте нужный одной кнопкой. Перезапуск "
                "не нужен."
            )
        self.lbl_sub = TextLabel(sub_text, "subtitle", "muted", self,
                                 wrap=True, object_name="PageSubtitle")
        outer.addWidget(self.lbl_sub)

        # ── Список ───────────────────────────────────────────────────────
        scroll = QScrollArea()
        scroll.setObjectName("PageScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        host = QWidget()
        host.setObjectName("PageBody")
        host_lay = QVBoxLayout(host)
        host_lay.setContentsMargins(0, 4, 6, 4)
        host_lay.setSpacing(8)

        files = self._available_files()
        if not files:
            # Установленная программа: дополнительных плагинов в ней нет,
            # их берут из репозитория. Пустое окно без объяснения
            # выглядело бы как поломка.
            host_lay.addWidget(self._build_offline_hint())
        else:
            for path in files:
                host_lay.addWidget(self._make_row(path))

        host_lay.addStretch(1)
        scroll.setWidget(host)
        outer.addWidget(scroll, 1)

        # ── Низ ──────────────────────────────────────────────────────────
        bottom = QHBoxLayout()
        bottom.setSpacing(10)

        # Кнопка на репозиторий нужна только когда файлов под рукой нет:
        # именно тогда пользователю надо объяснить, откуда их взять.
        self.btn_repo = None
        if not files:
            self.btn_repo = QPushButton("Открыть репозиторий")
            self.btn_repo.setObjectName("AccentBtn")
            self.btn_repo.setCursor(Qt.PointingHandCursor)
            self.btn_repo.setIconSize(QSize(ICON_PX, ICON_PX))
            self.btn_repo.clicked.connect(self._open_repo)
            bottom.addWidget(self.btn_repo)

        bottom.addStretch(1)

        self.hint = TextLabel("", "caption", "muted", self)
        self.hint.setVisible(False)
        bottom.addWidget(self.hint, 0, Qt.AlignVCenter)

        self.btn_close = QPushButton("Закрыть")
        self.btn_close.setCursor(Qt.PointingHandCursor)
        self.btn_close.clicked.connect(self.accept)
        bottom.addWidget(self.btn_close)
        outer.addLayout(bottom)

        self.apply_theme(self.theme)

    # ══ Данные ═══════════════════════════════════════════════════════════
    def _build_offline_hint(self) -> QFrame:
        """Подсказка для случая «файлов под рукой нет».

        Так выглядит сборка, из которой папку optional_plugins убрали
        или удалили её руками уже после установки. Без этой подсказки
        окно было бы просто пустым и пользователь не понял бы, что делать.
        """
        box = QFrame()
        box.setObjectName("CatalogRow")
        box.setAttribute(Qt.WA_StyledBackground, True)
        lay = QVBoxLayout(box)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        for glyph, name, desc in (
            ("play", "FPS Оверлей",
             "Счётчик кадров, время кадра и нагрузка ПК поверх игр."),
            ("music", "Музыка HUD",
             "Текущий трек с обложкой и полосой прогресса."),
            ("chart", "Трекер сессий",
             "Сколько времени уходит на приложения, по категориям."),
        ):
            row = QHBoxLayout()
            row.setSpacing(10)

            mark = IconLabel(glyph, box, size=ROW_ICON,
                             color_value=tone_color(self.theme, "dim"))
            row.addWidget(mark, 0, Qt.AlignVCenter)

            texts = QVBoxLayout()
            texts.setSpacing(1)
            texts.addWidget(TextLabel(name, "body-strong", "main", box,
                                      object_name="PluginName"))
            texts.addWidget(TextLabel(desc, "caption", "dim", box, wrap=True,
                                      object_name="CardHint"))
            row.addLayout(texts, 1)

            lay.addLayout(row)

        lay.addWidget(TextLabel(
            "Файлов плагинов рядом с программой нет — похоже, поставка "
            "неполная. Их можно взять из папки optional_plugins "
            "в репозитории и поставить кнопкой «Загрузить плагин» "
            "на странице «Плагины».",
            "caption", "muted", box, wrap=True, object_name="CardHint",
        ))
        return box

    def _open_repo(self):
        """Открывает папку с дополнительными плагинами в браузере."""
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        try:
            from ui.pages.about_page import REPO_URL
            url = f"{REPO_URL}/tree/main/optional_plugins"
        except Exception:
            url = "https://github.com/vladosic15-cpu/sentinel-os"
        QDesktopServices.openUrl(QUrl(url))

    def _available_files(self) -> list:
        if self._src_dir is None:
            return []
        try:
            return sorted(
                p for p in self._src_dir.glob("*.py")
                if not p.name.startswith("_")
            )
        except OSError:
            return []

    def _installed_names(self) -> set:
        """Имена файлов, уже установленных пользователем."""
        target = Path(plugins_dir())
        try:
            return {p.name for p in target.glob("*.py")}
        except OSError:
            return set()

    def _is_active(self, filename: str) -> bool:
        """Загружен ли плагин СЕЙЧАС.

        Одной записи в загрузчике недостаточно: файл мог быть удалён
        с диска, пока приложение работало, и тогда строка «Установлен»
        врала (жалоба «удалил плагин, а пишет, что он установлен»).
        Поэтому состояние проверяется и по файлу.
        """
        if filename not in self._installed_names():
            return False
        lp = plugin_loader.plugins.get(filename)
        return lp is not None and lp.plugin is not None

    # ══ Строка плагина ═══════════════════════════════════════════════════
    def _make_row(self, path: Path) -> QFrame:
        glyph, name, desc = KNOWN.get(
            path.name, ("puzzle", path.stem, "Дополнительный плагин.")
        )

        installed = path.name in self._installed_names()
        active = self._is_active(path.name)

        row = QFrame()
        row.setObjectName("CatalogRow")
        row.setAttribute(Qt.WA_StyledBackground, True)
        row.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        lay = QHBoxLayout(row)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(14)

        mark = IconLabel(glyph, row, size=ROW_ICON,
                         color_value=tone_color(self.theme,
                                                "second" if active else "dim"))
        lay.addWidget(mark, 0, Qt.AlignTop)

        info = QVBoxLayout()
        info.setSpacing(3)

        head = QHBoxLayout()
        head.setSpacing(8)
        head.addWidget(TextLabel(name, "body-strong", "main", row,
                                 object_name="PluginName"))
        head.addWidget(TextLabel(path.name, "caption", "dim", row,
                                 object_name="MonoValue"))
        head.addStretch(1)
        info.addLayout(head)

        info.addWidget(TextLabel(desc, "caption", "dim", row, wrap=True,
                                 object_name="CardHint"))
        lay.addLayout(info, 1)

        btn = QPushButton()
        btn.setCursor(Qt.PointingHandCursor)
        btn.setMinimumWidth(150)
        btn.setMinimumHeight(32)

        if active:
            btn.setText("Установлен")
            btn.setObjectName("GhostBtn")
            btn.setEnabled(False)
            btn.setIcon(icon("check", tone_color(self.theme, "second"),
                             ICON_PX))
            btn.setToolTip("Плагин уже загружен и работает.")
        elif installed:
            btn.setText("Включить")
            btn.setObjectName("AccentBtn")
            btn.setToolTip("Файл уже на месте — включить плагин.")
            btn.clicked.connect(lambda _=False, p=path: self._enable(p))
        else:
            btn.setText("Установить")
            btn.setObjectName("AccentBtn")
            btn.setToolTip("Скопировать плагин в папку данных и запустить.")
            btn.clicked.connect(lambda _=False, p=path, b=btn: self._install(p, b))

        btn.setIconSize(QSize(ICON_PX, ICON_PX))
        lay.addWidget(btn, 0, Qt.AlignVCenter)
        self._rows.append(row)
        return row

    # ══ Действия ═════════════════════════════════════════════════════════
    def _install(self, src: Path, btn: QPushButton):
        """Копирует файл плагина в пользовательскую папку и загружает его."""
        target_dir = Path(plugins_dir())
        target_dir.mkdir(parents=True, exist_ok=True)
        dst = target_dir / src.name

        btn.setEnabled(False)
        btn.setText("Установка…")

        try:
            # Если файл уже лежит (например, включённый ранее) —
            # сначала выгружаем, иначе получим два экземпляра.
            if dst.exists():
                plugin_loader.unload_one(src.name, keep_record=True)

            shutil.copy2(src, dst)

            state = CONFIG.plugin_state(src.name)
            state["enabled"] = True
            CONFIG.save()

            plugin_loader.load_one(dst, self._app())

            lp = plugin_loader.plugins.get(src.name)
            if lp is not None and lp.plugin is None and lp.error:
                raise RuntimeError(str(lp.error))

            self._refresh_app_pages()
            log.ok(f"[ПЛАГИНЫ] Установлен дополнительный: {src.name}")
            self._replace_row(src, btn, "Установлен", "GhostBtn")

        except Exception as e:
            log.error(f"[ПЛАГИНЫ] Не установить {src.name}: {e}")
            btn.setEnabled(True)
            btn.setText("Установить")
            SentinelDialog.notify(
                self, "Плагин не запустился",
                f"Плагин «{src.name}» не удалось включить:\n\n{e}\n\n"
                "Если в сообщении упомянута библиотека — установите её "
                "командой pip и повторите установку.",
                kind="err", theme=self.theme,
            )

    def _enable(self, src: Path):
        """Включает уже скопированный плагин (файл на месте, но выключен)."""
        try:
            target = Path(plugins_dir()) / src.name
            state = CONFIG.plugin_state(src.name)
            state["enabled"] = True
            CONFIG.save()

            plugin_loader.load_one(target, self._app())
            self._refresh_app_pages()
            log.ok(f"[ПЛАГИНЫ] Включён дополнительный: {src.name}")
            self.accept()
        except Exception as e:
            log.error(f"[ПЛАГИНЫ] Не включить {src.name}: {e}")
            SentinelDialog.notify(
                self, "Не удалось включить",
                f"Плагин «{src.name}» не запустился:\n\n{e}",
                kind="err", theme=self.theme,
            )

    def _replace_row(self, src: Path, btn: QPushButton, text: str,
                     object_name: str):
        """Переводит кнопку строки в состояние «готово»."""
        btn.setEnabled(False)
        btn.setText(text)
        btn.setObjectName(object_name)
        btn.setIcon(icon("check", tone_color(self.theme, "second"), ICON_PX))
        btn.setStyleSheet("")
        btn.style().unpolish(btn)
        btn.style().polish(btn)
        self.hint.set_text(f"{src.name} установлен.")
        self.hint.setVisible(True)

    # ══ Служебное ════════════════════════════════════════════════════════
    def _app(self):
        """Главное окно для передачи плагину.

        У диалога родителем идёт страница плагинов, а именно
        MainWindow нужен в on_load: плагин достаёт из него шину,
        тему и страницы.
        """
        w = self.parent()
        while w is not None:
            if hasattr(w, "stack") and hasattr(w, "pages"):
                return w
            w = w.parent()
        return None

    def _refresh_app_pages(self):
        app = self._app()
        if app is not None and hasattr(app, "_add_plugin_pages"):
            try:
                app._add_plugin_pages()
            except Exception as e:
                log.warn(f"[ПЛАГИНЫ] Страницы после установки: {e}")
        if callable(self._on_installed):
            try:
                self._on_installed()
            except Exception:
                pass

    def apply_theme(self, theme: dict):
        self.theme = theme or {}
        if self.btn_repo is not None:
            self.btn_repo.setIcon(icon("external", tone_color(self.theme, "on_accent"),
                                       ICON_PX))
        for label in self.findChildren(TextLabel):
            try:
                label.set_theme(self.theme)
            except Exception:
                pass
