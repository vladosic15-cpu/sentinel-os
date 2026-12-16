"""
Страница управления плагинами Sentinel OS.

Умеет: показать список с автозагрузкой при входе, поставить плагин из
Проводника или из каталога дополнительных, выключить и включить обратно,
удалить пользовательский плагин, почистить кэш и мёртвые записи конфига.

── Что изменилось на этапе 3 ────────────────────────────────────────────
1. Ни одного эмодзи. Иконка плагина приходит из его метаданных
   (ICON — исторически эмодзи) и прогоняется через icons.resolve():
   набор знает соответствия для эмодзи, поэтому сторонний плагин,
   написанный до редизайна, всё равно получает векторный глиф, а не
   цветной системный символ.
2. Карточка плагина — редакционная строка CatalogRow: слева глиф, рядом
   имя и описание, справа только управление. Раньше справа толпились
   подпись «Вкл» с чекбоксом, кнопка настроек, галочка «Обзор» и «Удалить»
   одной серой массой.
3. Кнопки верхней панели — с векторными глифами и без эмодзи.
4. QMessageBox заменён на SentinelDialog / тосты: системные диалоги
   посреди тёмного окна выбивались из палитры (см. ui/widgets/dialog.py).
5. Пустой список — пустое состояние с кнопкой, а не серая надпись:
   из него сразу видно, что делать.

Публичное API: refresh(), apply_theme(), apply_compact_mode().
"""
from __future__ import annotations

import gc
import shutil
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QCheckBox, QFileDialog, QFrame, QHBoxLayout, QPushButton, QScrollArea,
    QVBoxLayout, QWidget,
)

from core.config import CONFIG
from core.event_bus import bus
from core.logger import log
from core.paths import builtin_plugins_dir, plugins_dir
from plugins.loader import plugin_loader
from ui.widgets.dialog import SentinelDialog
from ui.widgets.icons import IconButton, IconLabel, icon, resolve
from ui.widgets.plugin_settings_dialog import PluginSettingsDialog
from ui.widgets.skeleton import EmptyState
from ui.widgets.typography import TextLabel, tone_color


ICON_PX = 15
ROW_ICON = 20

# Кнопки верхней панели: (атрибут, подпись, глиф, акцентный)
TOPBAR = (
    ("btn_catalog",     "Дополнительные", "puzzle",   False),
    ("btn_clean_cache", "Очистить кэш",   "trash",    False),
    ("btn_reload",      "Обновить",       "refresh",  False),
    ("btn_install",     "Загрузить плагин", "download", True),
)


class PluginsPage(QWidget):
    def __init__(self, main_window, theme):
        super().__init__()
        self.mw = main_window
        self.theme = theme or {}

        outer = QVBoxLayout(self)
        outer.setContentsMargins(*CONFIG.margins(24, 20, 24, 20))
        outer.setSpacing(CONFIG.spacing(14))

        # ── Заголовок ────────────────────────────────────────────────────
        top = QHBoxLayout()
        top.setSpacing(12)

        titles = QVBoxLayout()
        titles.setSpacing(2)
        self.lbl_title = TextLabel("Плагины", "title", "main", self,
                                   object_name="PageTitle")
        titles.addWidget(self.lbl_title)
        self.lbl_sub = TextLabel(
            "Модули расширения: включение, настройка и установка новых.",
            "subtitle", "muted", self, object_name="PageSubtitle",
        )
        titles.addWidget(self.lbl_sub)
        top.addLayout(titles, 1)

        self.pill_count = TextLabel("0", "micro", "accent", self, uppercase=True,
                                    object_name="CountPill")
        self.pill_count.setAlignment(Qt.AlignCenter)
        top.addWidget(self.pill_count, 0, Qt.AlignVCenter)

        outer.addLayout(top)

        # ── Панель действий ──────────────────────────────────────────────
        bar = QHBoxLayout()
        bar.setSpacing(8)

        for attr, text, glyph, accent in TOPBAR:
            btn = QPushButton(text)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setProperty("glyph", glyph)
            btn.setIconSize(QSize(ICON_PX, ICON_PX))
            if accent:
                btn.setObjectName("AccentBtn")
            btn.setMinimumHeight(34)
            setattr(self, attr, btn)
            bar.addWidget(btn)

        bar.addStretch(1)
        outer.addLayout(bar)

        self.btn_catalog.clicked.connect(self._open_catalog)
        self.btn_clean_cache.clicked.connect(self._clean_plugins_cache_and_old)
        self.btn_reload.clicked.connect(self._reload_all)
        self.btn_install.clicked.connect(self._install_from_explorer)

        self.btn_catalog.setToolTip(
            "Дополнительные плагины едут вместе с программой, но ставятся "
            "отдельно: FPS Оверлей, Музыка HUD, Трекер сессий."
        )
        self.btn_install.setToolTip(
            "Свой или скачанный файл .py: копируется в папку плагинов "
            "и запускается сразу"
        )
        self.btn_clean_cache.setToolTip(
            "Удаляет __pycache__, .pyc, старые копии файлов и записи "
            "конфига для уже удалённых плагинов"
        )

        # Живые события загрузчика: список не должен ждать перехода
        # на другую страницу, чтобы показать правду.
        bus.on("plugin_loaded", self._on_bus_plugin_event)
        bus.on("plugin_unloaded", self._on_bus_plugin_event)

        # ── Список плагинов ──────────────────────────────────────────────
        scroll = QScrollArea()
        scroll.setObjectName("PageScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        self.list_host = QWidget()
        self.list_host.setObjectName("PageBody")
        self.list_lay = QVBoxLayout(self.list_host)
        self.list_lay.setContentsMargins(0, 2, 6, 8)
        self.list_lay.setSpacing(8)

        scroll.setWidget(self.list_host)
        outer.addWidget(scroll, 1)

        self._apply_icons()
        self.refresh()

    def showEvent(self, event):
        """При каждом переходе на вкладку сразу показываем актуальный список."""
        super().showEvent(event)
        self.refresh()

    def _on_bus_plugin_event(self, _data=None):
        """Плагин загрузился или выгрузился — список пересобирается.

        Без этой подписки удалённый или отвалившийся плагин оставался
        в списке до переключения страницы: строка берётся из загрузчика,
        а тот менялся молча (жалоба «удалил плагин, а пишет, что он
        установлен»).
        """
        if self.isVisible():
            self.refresh()

    # ══ Список ═══════════════════════════════════════════════════════════
    def _plugin_sort_key(self, lp):
        """Ключ сортировки карточек плагинов.

        Порядок в plugin_loader.plugins зависит от момента загрузки,
        поэтому выключенный плагин уезжал вниз списка. Сортируем
        стабильно: по сохранённому порядку из конфига, затем по имени.
        """
        order = CONFIG.get_plugins_order()
        fname = lp.filename
        if fname in order:
            return (0, order.index(fname), fname)
        return (1, 0, fname)

    def refresh(self):
        """Пересобирает список плагинов.

        Список очищается ПОЛНОСТЬЮ, включая растяжку, и растяжка
        добавляется заново в конце. Раньше здесь оставляли последний
        элемент в расчёте на растяжку, но при пустом списке на его
        место вставала заглушка — и после установки плагина оставалась
        на экране под карточками.
        """
        while self.list_lay.count():
            item = self.list_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                # takeAt() убирает виджет из раскладки, но НЕ отбирает
                # его у родителя: он остаётся видимым висеть прямо
                # в list_host поверх новых строк. Скрываем явно
                # и отвязываем.
                w.hide()
                w.setParent(None)
                w.deleteLater()

        all_items = list(getattr(plugin_loader, "plugins", {}).values())
        # Записи без файла на диске больше не показываем: плагин удалили
        # (или он пропал) — строки в списке быть не должно.
        stale = [lp.filename for lp in all_items if not self._file_exists(lp)]
        if stale:
            for filename in stale:
                plugin_loader.unload_one(filename)
            all_items = [lp for lp in all_items if lp.filename not in stale]
            log.warn(f"[ПЛАГИНЫ] Убраны записи без файла: {', '.join(stale)}")
        if not all_items:
            empty = EmptyState(
                self.list_host, "Плагины не найдены",
                "Поставьте готовый плагин из каталога дополнительных "
                "или загрузите свой файл .py — установка занимает секунду "
                "и не требует перезапуска.",
                icon="puzzle", theme=self.theme,
                action_text="Открыть каталог", action=self._open_catalog,
            )
            self.list_lay.addWidget(empty)
            self.list_lay.addStretch(1)
            self.pill_count.set_text("0")
            return

        # Фиксированный порядок: включение/выключение не двигает строки
        all_items.sort(key=self._plugin_sort_key)
        CONFIG.remember_plugins_order([lp.filename for lp in all_items])

        enabled_count = 0
        for lp in all_items:
            self.list_lay.addWidget(self._build_plugin_row(lp))
            if CONFIG.plugin_state(lp.filename).get("enabled", True) \
                    and getattr(lp, "plugin", None) is not None:
                enabled_count += 1

        self.list_lay.addStretch(1)
        self.pill_count.set_text(f"{enabled_count} / {len(all_items)}")

    def _build_plugin_row(self, lp) -> QFrame:
        """Одна строка плагина: глиф, текст, управление справа."""
        row = QFrame()
        row.setObjectName("CatalogRow")
        row.setAttribute(Qt.WA_StyledBackground, True)

        lay = QHBoxLayout(row)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(14)

        state = CONFIG.plugin_state(lp.filename)
        enabled = state.get("enabled", True)
        plug = getattr(lp, "plugin", None)
        error = getattr(lp, "error", None)

        # ── Глиф плагина ─────────────────────────────────────────────────
        if error:
            glyph_name, glyph_role = "alert", "danger"
        elif plug is not None:
            glyph_name = resolve(getattr(plug, "ICON", "") or "puzzle")
            glyph_role = "main"
        else:
            meta_icon = CONFIG.plugin_meta(lp.filename).get("icon") or "pause"
            glyph_name = resolve(meta_icon)
            glyph_role = "dim"

        mark = IconLabel(glyph_name, row, size=ROW_ICON,
                         color_value=tone_color(self.theme, glyph_role))
        lay.addWidget(mark, 0, Qt.AlignTop)

        # ── Имя, описание, файл ──────────────────────────────────────────
        info = QVBoxLayout()
        info.setSpacing(3)

        if error:
            name = TextLabel(lp.filename, "body-strong", "danger", row,
                             object_name="PluginError")
            info.addWidget(name)
            err = TextLabel(str(error), "caption", "muted", row, wrap=True,
                            object_name="CardHint")
            info.addWidget(err)
        elif plug is None:
            # Плагин выгружен (выключен галочкой). Объекта в памяти нет,
            # поэтому имя/иконку берём из кэша метаданных в конфиге.
            meta = CONFIG.plugin_meta(lp.filename)
            name = meta.get("name") or lp.filename
            ver = meta.get("version") or ""
            head = TextLabel(
                f"{name}" + (f"  ·  v{ver}" if ver else ""),
                "body-strong", "muted", row, object_name="PluginDisabled",
            )
            info.addWidget(head)

            desc = meta.get("description") or f"Файл: {lp.filename}"
            info.addWidget(TextLabel(desc, "caption", "dim", row, wrap=True,
                                     object_name="CardHint"))

            info.addWidget(TextLabel(
                f"{lp.filename} · отключён: включите галочку, чтобы вернуть",
                "caption", "warn", row, wrap=True,
                object_name="PluginOffHint",
            ))
        else:
            head = TextLabel(f"{plug.NAME}", "body-strong", "main", row,
                             object_name="PluginName")
            info.addWidget(head)

            desc = plug.DESCRIPTION or f"Файл: {lp.filename}"
            info.addWidget(TextLabel(desc, "caption", "dim", row, wrap=True,
                                     object_name="CardHint"))

            info.addWidget(TextLabel(
                f"{lp.filename} · v{getattr(plug, 'VERSION', '—')}",
                "caption", "dim", row, object_name="MonoValue",
            ))

        lay.addLayout(info, 1)

        # ── Управление ───────────────────────────────────────────────────
        chk = QCheckBox("Вкл" if enabled else "Выкл")
        chk.setCursor(Qt.PointingHandCursor)
        chk.setChecked(enabled)
        self._sync_enable_label(chk, enabled)
        chk.toggled.connect(
            lambda val, fn=lp.filename: self._on_toggle_plugin(fn, val)
        )
        chk.toggled.connect(lambda val, box=chk: self._sync_enable_label(box, val))
        lay.addWidget(chk, 0, Qt.AlignVCenter)

        # Галочка «Обзор» — плагинам, которые её поддерживают.
        # Для выгруженных плагинов признак берём из кэша метаданных,
        # иначе галочка исчезала бы при выключении.
        if plug is not None:
            supports_dash = bool(getattr(plug, "HAS_DASHBOARD", False))
        else:
            supports_dash = bool(
                CONFIG.plugin_meta(lp.filename).get("has_dashboard", False)
            )

        if supports_dash:
            chk_dash = QCheckBox("Обзор")
            chk_dash.setCursor(Qt.PointingHandCursor)
            chk_dash.setToolTip("Показывать карточку этого плагина "
                                "на странице «Обзор»")
            chk_dash.setChecked(CONFIG.plugin_on_dashboard(lp.filename))
            chk_dash.toggled.connect(
                lambda val, fn=lp.filename: self._on_toggle_dashboard(fn, val)
            )
            lay.addWidget(chk_dash, 0, Qt.AlignVCenter)

        # Кнопка настроек — только у активного плагина: у выключенного
        # объекта в памяти нет, а get_settings_widget вызвать некому.
        # Способность определяем по переопределению метода, а не вызовом:
        # пробный виджет пришлось бы создавать и сразу удалять, а плагин
        # при создании вешает на него сигналы.
        supports_settings = False
        if plug is not None:
            supports_settings = bool(getattr(plug, "HAS_SETTINGS", False))
            if supports_settings:
                from plugins.base import SentinelPlugin
                impl = getattr(type(plug), "get_settings_widget", None)
                base = getattr(SentinelPlugin, "get_settings_widget")
                supports_settings = impl is not None and impl is not base

        if supports_settings:
            btn_set = IconButton(
                "sliders", box=(30, 28), icon_size=15, radius=6,
                variant="soft",
                tooltip=f"Открыть параметры плагина "
                        f"«{getattr(plug, 'NAME', lp.filename)}»",
            )
            btn_set.set_theme(self.theme)
            btn_set.clicked.connect(
                lambda _=False, item=lp: self._open_plugin_settings(item)
            )
            lay.addWidget(btn_set, 0, Qt.AlignVCenter)

        # Кнопка удаления — для всех, кроме встроенных плагинов:
        # файлы комплекта лежат в папке установки, куда писать нельзя,
        # их можно только выключить.
        if not self._is_builtin(lp):
            btn_del = IconButton(
                "trash", box=(30, 28), icon_size=15, radius=6,
                variant="danger",
                tooltip=f"Удалить файл {lp.filename} из папки плагинов",
            )
            btn_del.set_theme(self.theme)
            btn_del.clicked.connect(lambda _=False, item=lp: self._delete_plugin(item))
            lay.addWidget(btn_del, 0, Qt.AlignVCenter)

        return row

    @staticmethod
    def _sync_enable_label(box, enabled: bool):
        """Меняет подпись чекбокса: «Вкл» / «Выкл».

        Одно только положение галочки плохо читается на тёмном
        фоне, поэтому состояние дублируется словом.
        """
        if enabled:
            box.setText("Вкл")
            box.setToolTip(
                "Плагин включён. Снимите галочку, чтобы выключить:\n"
                "его страница уйдёт из меню, а ресурсы освободятся."
            )
        else:
            box.setText("Выкл")
            box.setToolTip(
                "Плагин выключен. Поставьте галочку, чтобы включить его снова."
            )

    @staticmethod
    def _file_exists(lp) -> bool:
        """Есть ли файл плагина на диске прямо сейчас."""
        try:
            return Path(getattr(lp, "filepath", "") or "").exists()
        except OSError:
            return False

    @staticmethod
    def _is_builtin(lp) -> bool:
        """Плагин из комплекта (plugins/builtin) или пользовательский."""
        src = Path(getattr(lp, "filepath", "") or "")
        try:
            return src.resolve().is_relative_to(
                Path(builtin_plugins_dir()).resolve()
            )
        except (ValueError, OSError):
            return False

    # ══ Настройки плагина ════════════════════════════════════════════════
    def _open_plugin_settings(self, lp):
        """Открывает окно настроек плагина.

        После закрытия список и дашборд обновляются: настройки могли
        изменить имя/описание (тогда строка должна подхватить
        изменения) или состояние, которое видно на «Обзоре».
        """
        plug = getattr(lp, "plugin", None)
        if plug is None:
            log.warn(f"[ПЛАГИНЫ] Настройки {lp.filename}: плагин не загружен")
            return

        try:
            dlg = PluginSettingsDialog(self, plug, lp.filename, self.theme)
            dlg.exec()
        except Exception as e:
            log.error(f"[ПЛАГИНЫ] Окно настроек {lp.filename}: {e}")
            self.mw.toast(f"Окно настроек не открылось: {e}", kind="err",
                          title="ПЛАГИНЫ")
            return

        # Конфиг мог измениться внутри окна — сохраняем на всякий случай
        # и пересобираем метаданные строки.
        CONFIG.save()
        try:
            CONFIG.cache_plugin_meta(lp.filename, plug)
        except Exception:
            pass
        self.refresh()
        self._refresh_dashboard_cards()
        log.info(f"[ПЛАГИНЫ] Настройки {lp.filename} закрыты")

    def _on_toggle_dashboard(self, filename: str, enabled: bool):
        """Галочка «Обзор» в строке плагина.

        Меняет только наличие карточки на дашборде. Сам плагин
        не перезагружается — иначе слетали бы его состояние и HUD.
        """
        CONFIG.set_plugin_on_dashboard(filename, enabled)
        self._refresh_dashboard_cards()
        log.info(
            f"[ПЛАГИНЫ] {filename}: карточка на «Обзор» "
            f"{'включена' if enabled else 'выключена'}"
        )

    # ══ Каталог дополнительных ═══════════════════════════════════════════
    def _open_catalog(self):
        """Открывает каталог дополнительных плагинов.

        Плагины (FPS Оверлей, Музыка HUD, Трекер сессий) едут внутри
        поставки — их файлы лежат в optional_plugins рядом с программой,
        а окно даёт поставить любой из них в один клик.
        """
        from ui.widgets.plugin_catalog_dialog import PluginCatalogDialog

        try:
            dlg = PluginCatalogDialog(self, self.theme,
                                      on_installed=self.refresh)
            dlg.exec()
        except Exception as e:
            log.error(f"[ПЛАГИНЫ] Каталог дополнительных: {e}")
            SentinelDialog.notify(
                self, "Каталог недоступен",
                f"Не удалось открыть каталог дополнительных плагинов:\n{e}",
                kind="err", theme=self.theme,
            )
            return

        # После установки список и дашборд могли измениться
        self.refresh()
        self._refresh_dashboard_cards()

    # ══ Установка из Проводника ══════════════════════════════════════════
    def _install_from_explorer(self):
        """Копирует выбранный .py в папку плагинов и сразу его запускает."""
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Выберите файл плагина для установки",
            str(Path.home() / "Downloads"),
            "Плагины Python (*.py)",
        )
        if not files:
            return

        # Установка идёт в пользовательскую папку %APPDATA%\SentinelOS\plugins:
        # она доступна на запись без прав администратора и не теряется
        # при переустановке программы.
        target_dir = Path(plugins_dir())
        target_dir.mkdir(parents=True, exist_ok=True)
        protected = {"__init__.py", "base.py", "loader.py"}

        installed_count = 0
        for src_str in files:
            src = Path(src_str)
            if not src.exists() or src.suffix.lower() != ".py":
                continue

            if src.name in protected:
                SentinelDialog.notify(
                    self, "Имя зарезервировано",
                    f"Файл «{src.name}» — часть ядра Sentinel OS. "
                    "Переименуйте файл плагина перед загрузкой.",
                    kind="warn", theme=self.theme,
                )
                continue

            dst = target_dir / src.name
            try:
                if dst.exists():
                    answer = SentinelDialog.confirm(
                        self, "Плагин уже установлен",
                        f"Файл «{src.name}» уже есть в папке плагинов. "
                        "Заменить его новой версией?",
                        ok_text="Заменить", cancel_text="Оставить",
                        kind="warn", theme=self.theme,
                    )
                    if not answer:
                        continue
                    plugin_loader.unload_one(src.name)

                if src.resolve() != dst.resolve():
                    shutil.copy2(src, dst)

                state = CONFIG.plugin_state(src.name)
                state["enabled"] = True
                CONFIG.save()

                plugin_loader.load_one(dst, self.mw)
                installed_count += 1
                log.ok(f"[ПЛАГИНЫ] Установлен и запущен: {src.name}")
            except Exception as e:
                log.error(f"[ПЛАГИНЫ] Ошибка установки {src.name}: {e}")
                SentinelDialog.notify(
                    self, "Плагин не запустился",
                    f"Не удалось установить «{src.name}»:\n\n{e}\n\n"
                    "Если в сообщении упомянута библиотека — установите "
                    "её командой pip и повторите.",
                    kind="err", theme=self.theme,
                )

        if installed_count > 0:
            if hasattr(self.mw, "_add_plugin_pages"):
                self.mw._add_plugin_pages()
            self.refresh()
            self.mw.toast(
                f"Установлено плагинов: {installed_count}", kind="ok",
                title="ПЛАГИНЫ",
            )

    # ══ Включение и выключение ═══════════════════════════════════════════
    def _on_toggle_plugin(self, filename: str, enabled: bool):
        state = CONFIG.plugin_state(filename)
        state["enabled"] = enabled
        CONFIG.save()

        if enabled:
            # Достаём актуальную запись из loader и грузим только её
            lp = plugin_loader.plugins.get(filename)
            path = (lp.filepath if lp is not None
                    else (Path(plugins_dir()) / filename))
            plugin_loader.load_one(path, self.mw)
            if hasattr(self.mw, "_add_plugin_pages"):
                self.mw._add_plugin_pages()
        else:
            # Страницу из рейки и стека убираем...
            page_key = f"plugin:{filename}"
            if hasattr(self.mw, "sidebar"):
                self.mw.sidebar.remove_page(page_key)
            if hasattr(self.mw, "pages") and page_key in self.mw.pages:
                w = self.mw.pages.pop(page_key)
                self.mw.stack.removeWidget(w)
                w.deleteLater()
            # ...но запись в loader СОХРАНЯЕМ: иначе строка плагина
            # исчезла бы из списка и вернуть его без перезапуска нельзя.
            plugin_loader.unload_one(filename, keep_record=True)

        gc.collect()
        self.refresh()
        self._refresh_dashboard_cards()
        self.mw.toast(
            f"{filename}: {'включён' if enabled else 'выключен'}",
            kind="ok" if enabled else "warn", title="ПЛАГИНЫ",
        )

    def _refresh_dashboard_cards(self):
        """Синхронизирует карточки плагинов на «Обзор».

        Без этого выключенный плагин оставлял на дашборде пустую
        рамку: страница «Плагины» обновляла только свой список.
        """
        dash = None
        if hasattr(self.mw, "pages"):
            dash = self.mw.pages.get("dashboard")
        if dash is not None and hasattr(dash, "refresh_plugins"):
            try:
                dash.refresh_plugins()
            except Exception as e:
                log.warn(f"[ПЛАГИНЫ] Обзор: {e}")

    # ══ Удаление ═════════════════════════════════════════════════════════
    def _delete_plugin(self, lp):
        """Удаляет файл плагина. Вшитые плагины не удаляем.

        Плагины комплекта лежат в папке установки, куда обычный
        пользователь писать не может. Их можно только выключить
        переключателем, поэтому здесь такой случай обрабатывается
        отдельным сообщением, а не ошибкой доступа к файлу.
        """
        if self._is_builtin(lp):
            SentinelDialog.notify(
                self, "Встроенный плагин",
                f"«{lp.filename}» входит в комплект Sentinel OS и удалить "
                "его нельзя.\nПри необходимости просто выключите его "
                "галочкой.",
                kind="info", theme=self.theme,
            )
            return

        answer = SentinelDialog.confirm(
            self, "Удаление плагина",
            f"Удалить файл плагина «{lp.filename}» с диска?\n\n"
            "Плагин будет выгружен, его страница уйдёт из меню, "
            "а файл — из папки плагинов.",
            ok_text="Удалить", cancel_text="Отмена",
            kind="danger", danger=True, theme=self.theme,
        )
        if not answer:
            return

        page_key = f"plugin:{lp.filename}"
        if hasattr(self.mw, "sidebar"):
            self.mw.sidebar.remove_page(page_key)
        if hasattr(self.mw, "pages") and page_key in self.mw.pages:
            w = self.mw.pages.pop(page_key)
            self.mw.stack.removeWidget(w)
            w.deleteLater()

        plugin_loader.unload_one(lp.filename)
        try:
            Path(lp.filepath).unlink(missing_ok=True)
        except Exception as e:
            log.error(f"[ПЛАГИНЫ] Ошибка удаления {lp.filename}: {e}")

        if hasattr(CONFIG, "plugins") and lp.filename in CONFIG.plugins:
            del CONFIG.plugins[lp.filename]
            CONFIG.save()

        gc.collect()
        self.refresh()
        self._refresh_dashboard_cards()
        log.warn(f"[ПЛАГИНЫ] Плагин {lp.filename} удалён.")
        self.mw.toast(f"{lp.filename} удалён", kind="warn", title="ПЛАГИНЫ")

    # ══ Обслуживание ═════════════════════════════════════════════════════
    def _clean_plugins_cache_and_old(self):
        """Чистит кэш .pyc, старые копии файлов и мёртвые записи конфига."""
        scan_dirs = []
        for candidate in (plugins_dir(), builtin_plugins_dir()):
            try:
                candidate = Path(candidate)
            except Exception:
                continue
            if candidate.exists() and candidate not in scan_dirs:
                scan_dirs.append(candidate)

        removed_cache = 0
        removed_files = 0
        removed_cfg = 0

        if hasattr(plugin_loader, "unload_all"):
            plugin_loader.unload_all()

        if hasattr(self.mw, "pages"):
            for k in [k for k in self.mw.pages.keys()
                      if k.startswith("plugin:")]:
                if hasattr(self.mw, "sidebar"):
                    self.mw.sidebar.remove_page(k)
                w = self.mw.pages.pop(k)
                self.mw.stack.removeWidget(w)
                w.deleteLater()

        if scan_dirs:
            for scan in scan_dirs:
                for cache_dir in list(scan.rglob("__pycache__")):
                    try:
                        shutil.rmtree(cache_dir, ignore_errors=True)
                        removed_cache += 1
                    except Exception:
                        pass

                for pyc_file in list(scan.rglob("*.pyc")):
                    try:
                        pyc_file.unlink(missing_ok=True)
                        removed_cache += 1
                    except Exception:
                        pass

            # Старые копии удаляем только в пользовательской папке:
            # файлы комплекта трогать нельзя, они восстанавливаются
            # только переустановкой программы.
            user_dir = Path(plugins_dir())
            bad_markers = ("_old", "_bak", "_backup", "copy", "копия")
            protected = {"__init__.py", "base.py", "loader.py"}

            for py_file in list(user_dir.glob("*.py")):
                fname = py_file.name
                low = fname.lower()
                if fname in protected:
                    continue

                is_bad_prefix = low.startswith("plugins") and fname != "plugins.py"
                is_backup = any(m in low for m in bad_markers)

                if is_bad_prefix or is_backup:
                    try:
                        py_file.unlink(missing_ok=True)
                        removed_files += 1
                    except Exception:
                        pass

        if hasattr(CONFIG, "plugins") and isinstance(CONFIG.plugins, dict):
            existing = set()
            for scan in scan_dirs:
                existing.update(p.name for p in scan.rglob("*.py"))
            for key in list(CONFIG.plugins.keys()):
                if key not in existing:
                    del CONFIG.plugins[key]
                    removed_cfg += 1
            if removed_cfg > 0:
                CONFIG.save()

        gc.collect()

        plugin_loader.load_all(self.mw)
        if hasattr(self.mw, "_add_plugin_pages"):
            self.mw._add_plugin_pages()
        self.refresh()
        self._refresh_dashboard_cards()

        log.ok(
            f"[ПЛАГИНЫ] Очистка завершена: кэш ({removed_cache}), "
            f"дубли ({removed_files}), записи конфига ({removed_cfg})."
        )
        self.mw.toast(
            f"Кэш: {removed_cache} · дубли: {removed_files} · "
            f"записи: {removed_cfg}",
            kind="ok", title="ПЛАГИНЫ",
        )

    def _reload_all(self):
        if hasattr(plugin_loader, "unload_all"):
            plugin_loader.unload_all()
        if hasattr(self.mw, "pages"):
            for k in [k for k in self.mw.pages.keys()
                      if k.startswith("plugin:")]:
                if hasattr(self.mw, "sidebar"):
                    self.mw.sidebar.remove_page(k)
                w = self.mw.pages.pop(k)
                self.mw.stack.removeWidget(w)
                w.deleteLater()
        gc.collect()
        plugin_loader.load_all(self.mw)
        if hasattr(self.mw, "_add_plugin_pages"):
            self.mw._add_plugin_pages()
        self.refresh()
        self._refresh_dashboard_cards()
        log.sys("[ПЛАГИНЫ] Список плагинов обновлён.")

    # ══ Контракт страницы ════════════════════════════════════════════════
    def _apply_icons(self):
        for attr, _text, glyph, accent in TOPBAR:
            btn = getattr(self, attr, None)
            if btn is None:
                continue
            role = "on_accent" if accent else "dim"
            btn.setIcon(icon(glyph, tone_color(self.theme, role), ICON_PX))

    def apply_compact_mode(self):
        lay = self.layout()
        if lay is not None:
            lay.setContentsMargins(*CONFIG.margins(24, 20, 24, 20))
            lay.setSpacing(CONFIG.spacing(14))

    def apply_theme(self, theme):
        self.theme = theme or {}
        self._apply_icons()
        self.refresh()
