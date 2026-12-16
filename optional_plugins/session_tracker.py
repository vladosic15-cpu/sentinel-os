"""
Плагин для Sentinel OS: Трекер сессий.

Считает время, проведённое за приложениями, раскладывает его по
категориям «Игры / Работа / Прочее» и показывает:

  • компактную карточку на странице «Обзор» (топ-3 категории за сегодня);
  • отдельную страницу в сайдбаре с таблицей по приложениям
    и историей за последние 7 дней.

Правило учёта — «любое видимое окно»: время пишется приложению, если
его окно сейчас видно на экране, даже когда оно не на переднем плане.
Не считаются: свёрнутые окна (`IsIconic`), свёрнутые в трей
(скрытые, `IsWindowVisible` = 0), фоновые UWP-приложения
(`DWMWA_CLOAKED`), служебные окна-обёртки (`WS_EX_TOOLWINDOW`)
и само окно Sentinel OS — иначе его интерфейс вечно висел бы в топе.

Фоновый поток опрашивает окна раз в 2 секунды, суммирует секунды
и отправляет в UI только через Signal: прямое обращение к виджетам
из чужого потока роняет Qt.
"""
import ctypes
import ctypes.wintypes as wt
import threading
import time
from datetime import date, datetime, timedelta

from PySide6.QtCore import Qt, QObject, Signal
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QFrame, QPushButton,
    QTableWidget, QTableWidgetItem, QHeaderView, QComboBox,
)
from shiboken6 import isValid

from core.config import CONFIG
from core.event_bus import bus
from core.logger import log
from plugins.base import SentinelPlugin


# ── Категории ────────────────────────────────────────────────────────────
# 15 категорий. Ключ (первый элемент) хранится в конфиге как строка —
# ключи НЕ переименовывать, иначе уже накопленная статистика не найдётся.
#
# Порядок в словаре = порядок в справке и в списке категорий настроек.
# НЕ порядок приоритета: приоритет задаётся в CATEGORY_ORDER ниже.
#
# Формат: ключ → (название для интерфейса, эмодзи, короткое описание)
CATEGORIES: dict[str, tuple[str, str, str]] = {
    "game":        ("Игры",          "🎮", "Игровые клиенты и лаунчеры"),
    "code":        ("Код",           "⌨️", "Редакторы и IDE"),
    "work":        ("Работа",        "💼", "Рабочие программы и документы"),
    "study":       ("Учёба",         "📚", "Учебные программы, книги, курсы"),
    "office":      ("Офис",          "📄", "Word, Excel, презентации"),
    "browser":     ("Браузеры",      "🌐", "Chrome, Edge, Firefox и другие"),
    "terminal":    ("Терминал",      "▶️", "Командные оболочки и SSH"),
    "social":      ("Соцсети",       "💬", "Социальные сети и ленты"),
    "messenger":   ("Мессенджеры",   "✉️", "Telegram, Discord, Teams"),
    "video":       ("Видео",         "🎬", "Видео, кино, стриминг"),
    "music":       ("Музыка",        "🎵", "Плееры и аудиосервисы"),
    "graphics":    ("Графика",       "🎨", "Фотошоп, редакторы, 3D"),
    "devtools":    ("Инструменты",   "🔧", "БД, Docker, Git, отладка"),
    "system":      ("Система",       "⚙️", "Проводник, настройки, утилиты"),
    "other":       ("Прочее",        "🗂", "Всё остальное"),
}

# Категория по умолчанию: сюда попадает всё неопознанное.
CAT_DEFAULT = "other"

# Подписи без эмодзи — для таблицы.
# Эмодзи в ячейках QTableWidget на Windows отрисовываются пустыми
# квадратиками (Qt не подставляет туда шрифт символов), а в QLabel
# они выглядят нормально. Поэтому сводка берёт подписи с эмодзи,
# а таблица — этот словарь.
CATEGORY_LABELS_PLAIN = {key: data[0] for key, data in CATEGORIES.items()}

# Подписи с эмодзи — для сводки и заголовков (там QLabel).
CATEGORY_LABELS = {key: f"{data[1]} {data[0]}" for key, data in CATEGORIES.items()}

# Короткие описания — для справки в окне настроек.
CATEGORY_HINTS = {key: data[2] for key, data in CATEGORIES.items()}

# ── Приоритет определения ────────────────────────────────────────────────
# Порядок проверки списков, когда exe есть сразу в нескольких.
#
# Зачем он нужен: одно и то же приложение подходит под разные категории.
# Chrome — и «Браузеры», и потенциальные «Соцсети»; код в VS Code —
# и «Код», и «Работа». Без явного приоритета результат зависел бы
# от порядка строк в словаре, то есть был бы непредсказуемым.
#
# Правило: от узкого к широкому. Кодовый редактор — скорее «Код»,
# чем «Работа»; мессенджер — скорее «Мессенджеры», чем «Работа».
CATEGORY_ORDER = [
    "game",        # игру ни с чем не спутать
    "code",        # среда разработки
    "terminal",    # командная оболочка
    "messenger",   # мессенджеры
    "social",      # соцсети
    "video",       # видеосервисы и плееры
    "music",       # аудио
    "graphics",    # графические пакеты
    "study",       # учебные программы
    "office",      # офисный пакет
    "devtools",    # инструменты разработки
    "browser",     # браузеры — широко, но ниже своих сервисов
    "system",      # Проводник и системные утилиты
    "work",        # общая рабочая категория
    "other",       # всё остальное
]

# ── Списки исполняемых файлов по категориям ──────────────────────────────
# Списки не претендуют на полноту: пользователь добавляет свои пары
# «exe = категория» в настройках, и они побеждают любой из этих списков.
CATEGORY_EXE: dict[str, set] = {
    "game": {
        "cs2.exe", "csgo.exe", "dota2.exe", "valorant.exe",
        "valorant-win64-shipping.exe", "gta5.exe", "gtav.exe",
        "rustclient.exe", "escapefromtarkov.exe", "eft.exe",
        "witcher3.exe", "cyberpunk2077.exe", "eldenring.exe", "hl2.exe",
        "minecraft.exe", "javaw.exe", "robloxplayerbeta.exe",
        "warthunder.exe", "worldoftanks.exe", "wotblitz.exe",
        "apex_legends.exe", "r5apex.exe", "overwatch.exe",
        "fortniteclient-win64-shipping.exe", "pubg.exe", "rainbowsix.exe",
        "rainbowsix_dx11.exe", "starfield.exe", "bg3.exe", "bg3_dx11.exe",
        "stalker2.exe", "genshinimpact.exe", "starrail.exe",
        "warframe.x64.exe", "destiny2.exe", "leagueclient.exe",
        "tslgame.exe", "fallout4.exe", "skyrimse.exe", "terraria.exe",
        "hollow_knight.exe", "steam.exe", "epicgameslauncher.exe",
        "battle.net.exe", "riotclientservices.exe",
    },
    "code": {
        "code.exe", "code - insiders.exe", "cursor.exe", "devenv.exe",
        "pycharm64.exe", "idea64.exe", "webstorm64.exe", "clion64.exe",
        "phpstorm64.exe", "rider64.exe", "goland64.exe", "studio64.exe",
        "sublime_text.exe", "notepad++.exe", "vim.exe", "nvim.exe",
        "emacs.exe", "zed.exe", "fleet.exe", "rstudio.exe",
        "androidstudio64.exe", "xcode.exe",
    },
    "terminal": {
        "windowsterminal.exe", "wt.exe", "cmd.exe", "powershell.exe",
        "pwsh.exe", "bash.exe", "wsl.exe", "mintty.exe", "git-bash.exe",
        "conhost.exe", "cygwin.exe", "alacritty.exe", "wezterm-gui.exe",
    },
    "messenger": {
        "telegram.exe", "discord.exe", "whatsapp.exe", "signal.exe",
        "slack.exe", "teams.exe", "ms-teams.exe", "zoom.exe",
        "viber.exe", "skype.exe", "element.exe", "thunderbird.exe",
        "outlook.exe",
    },
    "social": {
        "vk.exe", "instagram.exe", "tiktok.exe", "twitter.exe",
        "reddit.exe", "linkedin.exe", "tumblr.exe",
    },
    "video": {
        "vlc.exe", "mpc-hc64.exe", "mpc-hc.exe", "potplayermini64.exe",
        "mpv.exe", "kmplayer.exe", "netflix.exe", "youtube.exe",
        "primevideo.exe", "disneyplus.exe", "tver.exe",
    },
    "music": {
        "spotify.exe", "aimp.exe", "foobar2000.exe", "musicbee.exe",
        "deezer.exe", "itunes.exe", "applemusic.exe", "soundcloud.exe",
        "yandexmusic.exe", "audacity.exe",
    },
    "graphics": {
        "photoshop.exe", "illustrator.exe", "gimp-2.10.exe", "gimp.exe",
        "inkscape.exe", "krita.exe", "paintdotnet.exe", "figma.exe",
        "blender.exe", "3dsmax.exe", "maya.exe", "sketchup.exe",
        "affinitydesigner.exe", "affinityphoto.exe", "lightroom.exe",
        "coreldrw.exe", "mspaint.exe", "snagit32.exe",
    },
    "study": {
        "anki.exe", "calibre.exe", "sumatrapdf.exe", "foxitreader.exe",
        "adobe reader.exe", "acrord32.exe", "duolingo.exe", "mendeley.exe",
        "zotero.exe", "geogebra.exe", "matlab.exe", "wolframmathematica.exe",
        "mathcad.exe", "scilab.exe", "chemsketch.exe",
    },
    "office": {
        "excel.exe", "winword.exe", "powerpnt.exe", "onenote.exe",
        "access.exe", "publisher.exe", "visio.exe", "libreoffice.exe",
        "soffice.exe", "wps.exe", "et.exe", "wpp.exe", "wordpad.exe",
        "mspub.exe",
    },
    "devtools": {
        "docker desktop.exe", "docker.exe", "postman.exe", "insomnia.exe",
        "dbeaver.exe", "sqlitebrowser.exe", "ssms.exe", "mysqlworkbench.exe",
        "sourcetree.exe", "tortoisegitproc.exe", "filezilla.exe",
        "winscp.exe", "putty.exe", "mstsc.exe", "anydesk.exe",
        "teamviewer.exe", "ngrok.exe", "wireshark.exe", "fiddler.exe",
        "procmon.exe", "procexp64.exe", "x64dbg.exe", "ollydbg.exe",
        "unity.exe", "unityhub.exe", "godot.exe", "unrealengine.exe",
        "obs64.exe", "obs32.exe", "premiere pro.exe", "afterfx.exe",
        "davinci resolve.exe", "handbrake.exe",
    },
    "browser": {
        "chrome.exe", "msedge.exe", "firefox.exe", "brave.exe",
        "opera.exe", "operagx.exe", "vivaldi.exe", "yandex.exe",
        "browser.exe", "arc.exe", "chromium.exe", "waterfox.exe",
        "palemoon.exe", "tor.exe",
    },
    "system": {
        # Проводник и системные диалоги выбора файлов (тоже explorer.exe):
        # человек открывает окно папки именно как отдельное окно.
        "explorer.exe", "systemsettings.exe", "taskmgr.exe",
        "control.exe", "regedit.exe", "mmc.exe", "diskmgmt.msc",
        "devmgmt.msc", "cleanmgr.exe", "resmon.exe", "perfmon.exe",
        "eventvwr.exe", "services.msc", "calc.exe", "notepad.exe",
        "snippingtool.exe", "mspaint_old.exe", "winver.exe",
        "powershell_ise.exe", "dxdiag.exe",
    },
    "work": {
        "notion.exe", "obsidian.exe", "typora.exe", "evernote.exe",
        "onenoteim.exe", "microsoft to do.exe", "todoist.exe",
        "trello.exe", "asana.exe", "jira.exe", "clickup.exe",
        "monday.exe", "acrobat.exe", "pdfxedit.exe",
    },
    "other": set(),
}

# Служебные процессы, которые не должны попадать в статистику вообще:
# это фоновые службы и оболочки, а не окна, за которыми человек работает.
#
# ВАЖНО: explorer.exe здесь НЕ указан. Проводник — это тоже
# explorer.exe, и пока он был в списке, открытые папки никогда
# не попадали в статистику. Рабочий стол и панель задач
# отсеиваются отдельно — по заголовку окна (см. IGNORED_TITLE_PARTS).
#
# systemsettings.exe здесь тоже НЕ указан специально: «Параметры» —
# это окно, которое пользователь открывает осознанно, поэтому оно
# относится к категории «Система», а не выбрасывается.
IGNORED_EXE = {
    "searchhost.exe", "startmenuexperiencehost.exe",
    "shellexperiencehost.exe", "textinputhost.exe", "dwm.exe",
    "applicationframehost.exe", "runtimebroker.exe", "sihost.exe",
    "taskhostw.exe", "ctfmon.exe", "securityhealthsystray.exe",
    "pythonw.exe", "python.exe",
}

# Заголовки, по которым видно, что окно служебное и его считать нельзя.
# «program manager» — это рабочий стол Windows, «taskbar» — панель
# задач: оба принадлежат explorer.exe, но приложением не являются.
#
# Окно самого Sentinel здесь НЕ перечисляется словом «sentinel»:
# тогда отсеивалось бы любое окно со словом sentinel в заголовке,
# в том числе окно Проводника с папкой проекта. Отсев идёт отдельно,
# по началу заголовка главного окна (SELF_WINDOW_PREFIXES).
IGNORED_TITLE_PARTS = (
    "program manager", "taskbar", "default ime", "msctfime ui",
    "windows input experience", "microsoft text input application",
)

# Заголовки окон самого Sentinel OS: их время не считается,
# иначе учёт шёл бы, пока пользователь смотрит на сам трекер.
#
# Сравнение идёт по началу строки, а не по точному совпадению:
# раньше здесь было жёстко прописано «...командный центр v8»,
# и после смены названия на «1.0» проверка перестала срабатывать —
# время самого Sentinel началось бы попадать в статистику.
# Версия в заголовке меняется при каждом релизе, поэтому
# фиксируем только неизменную часть.
SELF_WINDOW_PREFIXES = (
    "sentinel os",
)

# Как часто опрашивать список окон (секунд). Тик плагина on_tick
# тоже приходит раз в секунду, но для окон хватает 2 секунд:
# чаще — лишняя нагрузка на `EnumWindows`.
POLL_INTERVAL = 2.0

# Сколько дней истории хранить. Старые дни стираются при первом
# добавлении нового дня: файл конфига не растёт бесконечно.
HISTORY_DAYS = 7

# Ключ в конфиге плагина, под которым лежит словарь дней.
HISTORY_KEY = "history"

# ── WinAPI ───────────────────────────────────────────────────────────────
user32   = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
try:
    dwmapi = ctypes.windll.dwmapi
except Exception:
    dwmapi = None

GWL_EXSTYLE       = -20
WS_EX_TOOLWINDOW  = 0x00000080
DWMWA_CLOAKED     = 14
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

EnumWindowsProc = ctypes.WINFUNCTYPE(
    wt.BOOL, wt.HWND, wt.LPARAM
)


def _is_window_cloaked(hwnd) -> bool:
    """Скрыто ли окно на уровне DWM.

    Нужно для UWP-приложений: калькулятор или «Параметры»,
    свёрнутые в фон, остаются «видимыми» по IsWindowVisible,
    но помечены как cloaked. Без этой проверки они копили бы
    время, пока пользователь вообще не открывал их.
    """
    if dwmapi is None:
        return False
    try:
        value = ctypes.c_int(0)
        res = dwmapi.DwmGetWindowAttribute(
            wt.HWND(hwnd), ctypes.c_uint(DWMWA_CLOAKED),
            ctypes.byref(value), ctypes.sizeof(value),
        )
        return res == 0 and value.value != 0
    except Exception:
        return False


def _window_exe(hwnd) -> str:
    """Имя исполняемого файла, которому принадлежит окно.

    Возвращает "" если определить не удалось: к таким окнам
    статистика не пишется.
    """
    try:
        pid = wt.DWORD(0)
        user32.GetWindowThreadProcessId(wt.HWND(hwnd), ctypes.byref(pid))
        if not pid.value:
            return ""
        h = kernel32.OpenProcess(
            PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value
        )
        if not h:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wt.DWORD(1024)
            if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                full = buf.value or ""
                return full.rsplit("\\", 1)[-1].lower()
        finally:
            kernel32.CloseHandle(h)
    except Exception:
        pass
    return ""


def _visible_windows() -> list[dict]:
    """Список видимых пользовательских окон.

    Каждый элемент: {"exe": имя процесса, "title": заголовок,
    "foreground": на переднем ли плане окно}.
    """
    fg = user32.GetForegroundWindow()
    result = []

    def _cb(hwnd, _lparam):
        try:
            if not user32.IsWindowVisible(wt.HWND(hwnd)):
                return True
            # Свёрнутые окна не считаем: «окно в трее» по правилу
            # пользователя времени не получает.
            if user32.IsIconic(wt.HWND(hwnd)):
                return True
            if _is_window_cloaked(hwnd):
                return True

            ex_style = user32.GetWindowLongW(wt.HWND(hwnd), GWL_EXSTYLE)
            if ex_style & WS_EX_TOOLWINDOW:
                return True

            length = user32.GetWindowTextLengthW(wt.HWND(hwnd))
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(wt.HWND(hwnd), buf, length + 1)
            title = (buf.value or "").strip()
            if not title:
                return True

            low_title = title.lower()
            for part in IGNORED_TITLE_PARTS:
                if part in low_title:
                    return True

            # Окно самого Sentinel отсеиваем по началу заголовка.
            # Проверка на слово «sentinel» целиком убивала бы окна
            # Проводника с папкой проекта, поэтому сравниваем только
            # начало строки — там, где стоит название программы.
            for self_prefix in SELF_WINDOW_PREFIXES:
                if low_title.startswith(self_prefix):
                    return True

            exe = _window_exe(hwnd)
            if not exe or exe in IGNORED_EXE:
                return True

            result.append({
                "exe": exe,
                "title": title,
                "foreground": (hwnd == fg),
            })
        except Exception:
            pass
        return True

    try:
        user32.EnumWindows(EnumWindowsProc(_cb), 0)
    except Exception:
        pass
    return result


def _fmt_duration(seconds: int) -> str:
    """Секунды в читаемую строку «2 ч 15 м» / «7 м 12 с»."""
    seconds = max(0, int(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h} ч {m:02d} м"
    if m:
        return f"{m} м {s:02d} с"
    return f"{s} с"


def _today_str() -> str:
    """Сегодняшняя дата в виде ключа истории (ISO, например 2026-12-14)."""
    return date.today().isoformat()


# Читаемые названия часто встречающихся программ.
# В таблице к имени всё равно добавляется exe в скобках, так что
# незнакомые программы просто показываются по имени файла.
PRETTY_NAMES = {
    "chrome.exe": "Google Chrome",
    "msedge.exe": "Microsoft Edge",
    "firefox.exe": "Firefox",
    "brave.exe": "Brave",
    "yandex.exe": "Яндекс Браузер",
    "opera.exe": "Opera",
    "explorer.exe": "Проводник",
    "code.exe": "Visual Studio Code",
    "cursor.exe": "Cursor",
    "devenv.exe": "Visual Studio",
    "pycharm64.exe": "PyCharm",
    "idea64.exe": "IntelliJ IDEA",
    "windowsterminal.exe": "Windows Terminal",
    "wt.exe": "Windows Terminal",
    "powershell.exe": "PowerShell",
    "cmd.exe": "Командная строка",
    "notepad.exe": "Блокнот",
    "notepad++.exe": "Notepad++",
    "excel.exe": "Excel",
    "winword.exe": "Word",
    "powerpnt.exe": "PowerPoint",
    "outlook.exe": "Outlook",
    "teams.exe": "Microsoft Teams",
    "ms-teams.exe": "Microsoft Teams",
    "discord.exe": "Discord",
    "telegram.exe": "Telegram",
    "spotify.exe": "Spotify",
    "obs64.exe": "OBS Studio",
    "obsidian.exe": "Obsidian",
    "notion.exe": "Notion",
    "figma.exe": "Figma",
    "photoshop.exe": "Photoshop",
    "blender.exe": "Blender",
    "steam.exe": "Steam",
    "steamwebhelper.exe": "Steam",
    "cs2.exe": "Counter-Strike 2",
    "dota2.exe": "Dota 2",
    "valorant.exe": "VALORANT",
    "gta5.exe": "GTA V",
    "minecraft.exe": "Minecraft",
    "javaw.exe": "Java-приложение (Minecraft)",
    "cherry studio.exe": "Cherry Studio",
}


def _pretty_name(exe: str) -> str:
    """Читаемое название программы по имени exe."""
    low = (exe or "").lower()
    if low in PRETTY_NAMES:
        return PRETTY_NAMES[low]
    # Незнакомый exe: убираем расширение и делаем первую букву заглавной —
    # «Someapp.exe» читается лучше, чем «someapp.exe».
    base = low[:-4] if low.endswith(".exe") else low
    return base[:1].upper() + base[1:] if base else exe


class _TrackerSignals(QObject):
    # Обновление готовых данных: день, агрегаты и список приложений
    stats_ready = Signal(str, dict, list)
    # Запрос на сохранение конфига из фонового потока
    persist = Signal()


class SessionTrackerPlugin(SentinelPlugin):
    NAME        = "Трекер сессий"
    VERSION     = "1.0"
    AUTHOR      = "Sentinel OS"
    DESCRIPTION = "Считает время за приложениями и раскладывает его по категориям"
    ICON        = "📊"

    HAS_PAGE      = True
    HAS_DASHBOARD = True
    HAS_SETTINGS  = True
    HOT_RELOAD    = True

    # Кэш обратного индекса exe → категория. Общий для всех экземпляров:
    # справочник статичен и не меняется в рантайме, а пересборка на
    # каждый Hot-Reload была бы лишней работой.
    _exe_index_cache = None

    DEFAULTS = {
        # Правило категорий, заданное пользователем: {"exe": "game"}.
        # Проверяется раньше встроенных списков, поэтому им можно
        # переопределить любую встроенную привязку.
        "custom_categories": {},
        # Считать ли время, когда пользователь отошёл (нет ввода).
        # По умолчанию выключено: правило «любое видимое окно» уже
        # задано пользователем, AFK-фильтр был бы навязанным.
        "afk_pause": False,
        "afk_minutes": 10,
        # Записывать ли статистику, когда на переднем плане сам Sentinel.
        # По умолчанию нет: иначе учёт идёт, пока пользователь смотрит
        # на сам трекер.
        "ignore_sentinel": True,
        "history": {},
    }

    def __init__(self):
        self._state = CONFIG.plugin_state("session_tracker.py")
        for key, value in self.DEFAULTS.items():
            # Копируем изменяемые значения, чтобы дефолт из словаря
            # не оказался общим объектом для всех экземпляров:
            # после Hot-Reload плагин создаётся заново.
            if isinstance(value, (dict, list)):
                self._state.setdefault(key, type(value)(value))
            else:
                self._state.setdefault(key, value)

        self._signals = _TrackerSignals()
        self._stop_evt = threading.Event()
        self._thread = None

        self._theme = {}
        self._dash_lbl = None
        self._page_summary = None
        self._page_table = None
        self._page_range = None
        self._settings_widget = None

        self._cursor = None       # {"exe","title"} активного переднего окна
        self._last_poll = 0.0
        self._acc: dict[str, int] = {}   # сегодня: exe -> секунды
        self._last_input_ts = time.time()
        # Счётчик тиков до записи на диск: файл конфига не должен
        # перезаписываться каждые 2 секунды.
        self._persist_counter = 0
        # Счётчик тиков до перерисовки таблицы (раз в 5 секунд)
        self._table_tick = 0
        # Подсказка вместо пустой таблицы
        self._page_empty_hint = None
        # Строки правил, отброшенные при разборе (для статуса в настройках)
        self._last_rule_errors: list[str] = []
        self._warned_no_persist = False

        self._load_today()

    # ── Хранилище ───────────────────────────────────────────────────────
    @staticmethod
    def _today_key() -> str:
        """Ключ сегодняшнего дня в истории.

        Обёртка над модульной `_today_str()`: внутри класса дата
        запрашивается как self._today_key(), и раньше это падало
        с AttributeError — модульная функция не является методом.
        """
        return _today_str()

    def _history(self) -> dict:
        hist = self._state.get(HISTORY_KEY)
        if not isinstance(hist, dict):
            hist = {}
            self._state[HISTORY_KEY] = hist
        return hist

    def _load_today(self):
        """Поднимает накопленное за сегодня из конфига.

        Нужно при перезапуске: иначе счётчик обнулялся бы каждый
        запуск, и статистика за день оказывалась неполной.
        """
        day = self._today_key()
        stored = self._history().get(day) or {}
        apps = stored.get("apps") if isinstance(stored, dict) else None
        self._acc = {}
        if isinstance(apps, dict):
            for exe, sec in apps.items():
                try:
                    self._acc[str(exe)] = int(sec)
                except (TypeError, ValueError):
                    pass

    def _persist_today(self):
        """Записывает накопленное за сегодня и чистит старые дни."""
        day = self._today_key()
        hist = self._history()
        hist[day] = {
            "apps": {k: int(v) for k, v in self._acc.items() if v > 0},
            "updated": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        self._prune_history(hist)
        CONFIG.save()

    def _prune_history(self, hist: dict):
        """Удаляет дни старше HISTORY_DAYS.

        Чистим по дате в ключе, а не по количеству записей: если
        пользователь не запускал Sentinel неделю, пустых дней
        в истории нет, и окно в 7 записей растянулось бы на месяц.
        """
        if len(hist) <= HISTORY_DAYS:
            return
        cutoff = date.today() - timedelta(days=HISTORY_DAYS - 1)
        for key in list(hist.keys()):
            try:
                d = date.fromisoformat(str(key))
            except ValueError:
                # Битая или чужая запись: удаляем, чтобы не мешала.
                hist.pop(key, None)
                continue
            if d < cutoff:
                hist.pop(key, None)

    # ── Категории ───────────────────────────────────────────────────────
    def _custom_categories(self) -> dict:
        raw = self._state.get("custom_categories")
        return raw if isinstance(raw, dict) else {}

    @staticmethod
    def _exe_index() -> dict:
        """Обратный индекс exe → категория, собранный по CATEGORY_ORDER.

        Строится один раз и кэшируется: перебирать 15 списков на каждый
        вызов _category_of пришлось бы сотни раз в секунду
        (таблица + сводка на каждом тике).

        Важна роль CATEGORY_ORDER: exe может встречаться в нескольких
        списках, и побеждает тот, что выше в приоритете. Например,
        putty.exe есть и в «Терминале», и в «Инструментах» — выше
        стоит терминал, туда и попадёт.
        """
        cached = SessionTrackerPlugin._exe_index_cache
        if cached is not None:
            return cached

        index: dict[str, str] = {}
        for cat in CATEGORY_ORDER:
            for exe in CATEGORY_EXE.get(cat, ()):
                # setdefault, а не присваивание: первый (приоритетный)
                # список выигрывает, последующие exe не перезаписывают.
                index.setdefault(exe.lower(), cat)
        SessionTrackerPlugin._exe_index_cache = index
        return index

    def _category_of(self, exe: str) -> str:
        """Категория приложения.

        Порядок проверок:
          1. правило пользователя — побеждает любой встроенный список;
          2. обратный индекс по CATEGORY_ORDER;
          3. «Прочее», если ничего не совпало.
        """
        exe = (exe or "").lower()
        if not exe:
            return CAT_DEFAULT

        # 1. Пользовательское правило (уже нормализовано при чтении).
        custom = self._custom_categories()
        value = str(custom.get(exe) or "").lower()
        if value in CATEGORIES:
            return value

        # 2. Встроенные списки по приоритету.
        found = self._exe_index().get(exe)
        if found:
            return found

        # 3. Всё остальное.
        return CAT_DEFAULT

    def _aggregate(self, apps: dict) -> dict:
        """Суммирует секунды по категориям: {category: seconds}.

        Нулями заполняются все 15 категорий: сводка и график должны
        показывать полный набор, а не только непустые строки.
        """
        totals = {key: 0 for key in CATEGORIES}
        for exe, sec in (apps or {}).items():
            try:
                seconds = int(sec)
            except (TypeError, ValueError):
                continue
            if seconds <= 0:
                continue
            cat = self._category_of(exe)
            totals[cat] = totals.get(cat, 0) + seconds
        return totals

    def _today_apps(self) -> dict:
        return dict(self._acc)

    def _snapshot_today(self) -> tuple[dict, list]:
        """Готовые данные для UI: агрегаты по категориям и топ приложений."""
        apps = self._today_apps()
        totals = self._aggregate(apps)
        items = sorted(
            (
                {"exe": exe, "seconds": int(sec), "category": self._category_of(exe)}
                for exe, sec in apps.items()
                if int(sec or 0) > 0
            ),
            key=lambda it: it["seconds"],
            reverse=True,
        )
        return totals, items

    def _range_apps(self, days: int) -> dict:
        """Суммарные секунды по приложениям за последние N дней."""
        hist = self._history()
        today = date.today()
        result: dict[str, int] = {}
        for offset in range(days):
            key = (today - timedelta(days=offset)).isoformat()
            entry = hist.get(key) or {}
            apps = entry.get("apps") if isinstance(entry, dict) else {}
            if not isinstance(apps, dict):
                continue
            for exe, sec in apps.items():
                try:
                    result[str(exe)] = result.get(str(exe), 0) + int(sec)
                except (TypeError, ValueError):
                    continue
        return result

    # ── Lifecycle ───────────────────────────────────────────────────────
    def on_load(self, app):
        self._signals.stats_ready.connect(self._on_stats_ready)
        self._signals.persist.connect(self._on_persist_request)

        self._stop_evt.clear()
        self._thread = threading.Thread(target=self._poll_loop, daemon=True)
        self._thread.start()

        log.ok(
            f"[Трекер сессий] Загружен. Учёт: любое видимое окно. "
            f"История: {HISTORY_DAYS} дней."
        )

    def on_unload(self):
        self._stop_evt.set()
        try:
            self._signals.stats_ready.disconnect()
            self._signals.persist.disconnect()
        except Exception:
            pass
        # Сохраняем накопленное: иначе при выключении плагина или
        # выгрузке на Hot-Reload последние минуты терялись бы.
        try:
            self._persist_today()
        except Exception as e:
            log.warn(f"[Трекер сессий] Сохранение при выгрузке: {e}")

        self._dash_lbl = None
        self._page_summary = None
        self._page_table = None
        self._page_range = None
        self._page_empty_hint = None
        self._settings_widget = None

    def on_tick(self):
        """Раз в секунду обновляет карточку и таблицу.

        Сам сбор окон идёт в фоновом потоке: здесь только чтение
        готового словаря и установка текста.

        Таблица перерисовывается раз в 5 секунд, а не каждую: список
        приложений меняется медленно, а полная пересборка строк каждую
        секунду заставляла бы строки прыгать и зря грузила UI.
        """
        self._refresh_labels()

        self._table_tick += 1
        if self._table_tick >= 5:
            self._table_tick = 0
            table = self._page_table
            # Обновляем только когда страница реально открыта: иначе
            # пересборка строк шла бы вхолостую всю сессию.
            if table is not None and isValid(table) and table.isVisible():
                try:
                    combo = self._page_range
                    days = 1
                    if combo is not None and isValid(combo):
                        days = int(combo.currentData() or 1)
                    self._refresh_table(days)
                except Exception as e:
                    log.warn(f"[Трекер сессий] Обновление таблицы: {e}")

    # ── Фоновый поток ───────────────────────────────────────────────────
    def _poll_loop(self):
        while not self._stop_evt.is_set():
            try:
                self._poll_once()
            except Exception as e:
                log.warn(f"[Трекер сессий] Ошибка опроса окон: {e}")
            # Спим мелкими шагами, чтобы выгрузка плагина не ждала
            # полный интервал POLL_INTERVAL.
            slept = 0.0
            while slept < POLL_INTERVAL and not self._stop_evt.is_set():
                time.sleep(0.1)
                slept += 0.1

    def _poll_once(self):
        now = time.time()
        if self._last_poll <= 0:
            self._last_poll = now
            self._collect()   # первичный снимок без начисления времени
            return

        elapsed = now - self._last_poll
        self._last_poll = now
        # Защита от длинного простоя: после спящего режима разница
        # могла бы составить часы и разом записать несуществующую
        # сессию. Всё, что больше двух интервалов, отбрасываем.
        if elapsed <= 0 or elapsed > POLL_INTERVAL * 2:
            elapsed = POLL_INTERVAL

        windows = self._collect()
        if not windows:
            return

        # Окно самого Sentinel уже отсеяно в _visible_windows — по точному
        # заголовку. Раньше здесь была отдельная проверка, которая искала
        # pythonw.exe среди видимых окон и никогда не срабатывала:
        # pythonw.exe отфильтрован ещё в IGNORED_EXE.

        # Учёт AFK: без ввода дольше afk_minutes время не пишем.
        if self._state.get("afk_pause", False):
            try:
                limit = max(1, int(self._state.get("afk_minutes", 10))) * 60
            except (TypeError, ValueError):
                limit = 600
            if now - self._last_input_ts > limit:
                return

        # Правило «любое видимое окно»: секунды начисляются всем
        # видимым окнам, а не только переднему. Одно приложение
        # может иметь несколько видимых окон — считаем его один раз.
        seconds = int(round(elapsed))
        if seconds <= 0:
            return
        seen = set()
        changed = False
        for w in windows:
            exe = w["exe"]
            if exe in seen:
                continue
            seen.add(exe)
            self._acc[exe] = int(self._acc.get(exe, 0)) + seconds
            changed = True

        if changed:
            self._persist_counter += 1
            # В конфиг пишем не каждый интервал: файл на диске
            # не должен перезаписываться каждые 2 секунды.
            if self._persist_counter >= 15:
                self._persist_counter = 0
                self._signals.persist.emit()

        totals, items = self._snapshot_today()
        self._signals.stats_ready.emit(self._today_key(), totals, items)

    # Счётчик тиков до записи на диск (объявляется здесь для
    # наглядности, значение задаётся в __init__)
    def _collect(self) -> list[dict]:
        """Снимок видимых окон + обновление метки ввода пользователя."""
        try:
            info = wt.LASTINPUTINFO()
            info.cbSize = ctypes.sizeof(info)
            if user32.GetLastInputInfo(ctypes.byref(info)):
                idle_ms = kernel32.GetTickCount() - info.dwTime
                self._last_input_ts = time.time() - (idle_ms / 1000.0)
        except Exception:
            # Если не удалось узнать простой — считаем, что пользователь
            # активен: молча терять сессию хуже, чем завысить её.
            self._last_input_ts = time.time()

        windows = _visible_windows()
        fg = [w for w in windows if w.get("foreground")]
        self._cursor = {"exe": fg[0]["exe"], "title": fg[0]["title"]} if fg else None
        return windows

    # ── Приём данных в UI-потоке ────────────────────────────────────────
    def _on_stats_ready(self, day: str, totals: dict, items: list):
        if day != self._today_key():
            return
        self._refresh_labels(totals, items)

    def _on_persist_request(self):
        try:
            self._persist_today()
        except Exception as e:
            log.warn(f"[Трекер сессий] Сохранение: {e}")

    # ── UI: карточка на «Обзор» ─────────────────────────────────────────
    def get_dashboard_widget(self, parent):
        box = QWidget(parent)
        v = QVBoxLayout(box)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(4)

        title = QLabel("📊 СЕГОДНЯ")
        title.setObjectName("PluginCardTitle")
        v.addWidget(title)

        lbl = QLabel("Нет данных")
        lbl.setObjectName("PluginCardValue")
        lbl.setWordWrap(True)
        self._dash_lbl = lbl
        lbl.destroyed.connect(lambda: setattr(self, "_dash_lbl", None))
        v.addWidget(lbl)

        v.addStretch()
        self._refresh_labels()
        return box

    # ── UI: страница плагина ────────────────────────────────────────────
    def get_page_widget(self, parent):
        """Страница: сводка, таблица приложений и выбор периода.

        Параметры учёта (правила категорий, пауза AFK) живут
        в отдельном окне «⚙ Настройки» — здесь их нет, чтобы один
        и тот же параметр не правился в двух местах.
        """
        page = QWidget(parent)
        v = QVBoxLayout(page)
        v.setContentsMargins(*CONFIG.margins(24, 24, 24, 24))
        v.setSpacing(CONFIG.spacing(14))

        title = QLabel("📊 Трекер сессий")
        title.setObjectName("PageTitle")
        v.addWidget(title)

        sub = QLabel(
            "Время за приложениями с учётом «любое видимое окно»: "
            "свёрнутые и фоновые окна не считаются."
        )
        sub.setObjectName("PageSubtitle")
        sub.setWordWrap(True)
        v.addWidget(sub)

        # ── Сводка по категориям ────────────────────────────────────────
        card = QFrame()
        card.setObjectName("Card")
        cv = QVBoxLayout(card)
        cv.setContentsMargins(18, 18, 18, 18)
        cv.setSpacing(10)

        head = QLabel("Сводка за сегодня")
        head.setObjectName("SectionTitle")
        cv.addWidget(head)

        summary = QLabel("Данных пока нет.")
        summary.setObjectName("CardTitle")
        summary.setWordWrap(True)
        self._page_summary = summary
        summary.destroyed.connect(lambda: setattr(self, "_page_summary", None))
        cv.addWidget(summary)

        hint = QLabel(
            "Правила категорий и пауза при простое настраиваются "
            "кнопкой «⚙ Настройки» в карточке плагина на странице «Плагины»."
        )
        hint.setObjectName("CardHint")
        hint.setWordWrap(True)
        cv.addWidget(hint)

        v.addWidget(card)

        # ── Период и таблица ────────────────────────────────────────────
        row = QHBoxLayout()
        lbl_period = QLabel("Период:")
        lbl_period.setObjectName("FieldLabel")
        row.addWidget(lbl_period)

        combo = QComboBox()
        combo.addItem("Сегодня", 1)
        combo.addItem("Последние 3 дня", 3)
        combo.addItem("Последние 7 дней", 7)
        combo.currentIndexChanged.connect(self._on_range_changed)
        row.addWidget(combo)
        row.addStretch()
        self._page_range = combo
        combo.destroyed.connect(lambda: setattr(self, "_page_range", None))
        v.addLayout(row)

        table = QTableWidget(0, 3)
        table.setHorizontalHeaderLabels(["Приложение", "Категория", "Время"])
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.setSelectionMode(QTableWidget.NoSelection)
        table.setShowGrid(False)
        header = table.horizontalHeader()
        # Колонки «Категория» и «Время» — фиксированной ширины, а не
        # ResizeToContents: тот считал их по содержимому, но при колонке
        # Stretch слева они сжимались до «...», и заголовок «Время»
        # уезжал за правый край.
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.Fixed)
        header.setSectionResizeMode(2, QHeaderView.Fixed)
        table.setColumnWidth(1, 110)
        table.setColumnWidth(2, 110)
        self._page_table = table
        table.destroyed.connect(lambda: setattr(self, "_page_table", None))
        v.addWidget(table)

        # Подсказка вместо пустой таблицы: в первые секунды после
        # запуска данных ещё нет, и пустой прямоугольник выглядит
        # как поломка, а не как ожидание.
        empty_hint = QLabel(
            "Пока ничего не накопилось. Учёт идёт с шагом 2 секунды — "
            "данные появятся через несколько секунд после открытия окон."
        )
        empty_hint.setObjectName("CardHint")
        empty_hint.setWordWrap(True)
        self._page_empty_hint = empty_hint
        empty_hint.destroyed.connect(lambda: setattr(self, "_page_empty_hint", None))
        v.addWidget(empty_hint)

        v.addStretch()
        self._refresh_table(1)
        self._refresh_labels()
        return page

    def _on_range_changed(self, _index: int):
        combo = self._page_range
        if combo is None or not isValid(combo):
            return
        days = int(combo.currentData() or 1)
        self._refresh_table(days)

    def _refresh_table(self, days: int):
        table = self._page_table
        if table is None or not isValid(table):
            return

        apps = self._today_apps() if days <= 1 else self._range_apps(days)
        items = sorted(
            (
                {"exe": exe, "seconds": int(sec), "category": self._category_of(exe)}
                for exe, sec in apps.items()
                if int(sec or 0) > 0
            ),
            key=lambda it: it["seconds"],
            reverse=True,
        )

        table.setRowCount(0)
        table.setRowCount(len(items))
        for row, it in enumerate(items):
            # Имя exe + читаемое название: по одному exe непонятно,
            # что за программа, а без exe таблица теряет точность
            # при разборе спорных случаев.
            pretty = _pretty_name(it["exe"])
            text = pretty if pretty == it["exe"] else f"{pretty}  ({it['exe']})"
            name = QTableWidgetItem(text)
            name.setToolTip(it["exe"])
            cat = QTableWidgetItem(CATEGORY_LABELS_PLAIN.get(it["category"], "Прочее"))
            dur = QTableWidgetItem(_fmt_duration(it["seconds"]))
            dur.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            table.setItem(row, 0, name)
            table.setItem(row, 1, cat)
            table.setItem(row, 2, dur)

        # Пустой прямоугольник без объяснения выглядел как поломка:
        # в первые секунды после запуска данных ещё нет.
        table.setVisible(bool(items))
        hint = self._page_empty_hint
        if hint is not None and isValid(hint):
            hint.setVisible(not items)
            if not items:
                if days <= 1:
                    hint.setText(
                        "Пока ничего не накопилось. Учёт идёт с шагом 2 секунды — "
                        "данные появятся через несколько секунд после открытия окон."
                    )
                else:
                    hint.setText(
                        f"За последние {days} дн. записей нет. "
                        "Выберите меньший период или подождите."
                    )

    # ── Обновление надписей ─────────────────────────────────────────────
    def _refresh_labels(self, totals: dict = None, items: list = None):
        if totals is None:
            totals, items = self._snapshot_today()

        ordered = sorted(
            totals.items(), key=lambda kv: kv[1], reverse=True
        )
        top = [kv for kv in ordered if kv[1] > 0]

        # Карточка на «Обзор»: топ-3 категории одной строкой.
        if self._dash_lbl is not None:
            if isValid(self._dash_lbl):
                if top:
                    parts = [
                        f"{CATEGORY_LABELS.get(cat, cat)} {_fmt_duration(sec)}"
                        for cat, sec in top[:3]
                    ]
                    self._dash_lbl.setText("  ·  ".join(parts))
                else:
                    self._dash_lbl.setText("Нет данных")
            else:
                self._dash_lbl = None

        # Сводка на странице плагина.
        # Показываем топ-5, а остальное сворачиваем в одну строку:
        # 15 категорий списком не влезли бы в экран, а редкие строки
        # по 5 секунд только мешают читать главное.
        if self._page_summary is not None:
            if isValid(self._page_summary):
                if top:
                    shown = top[:5]
                    rest = top[5:]
                    lines = [
                        f"{CATEGORY_LABELS.get(cat, cat)} — {_fmt_duration(sec)}"
                        for cat, sec in shown
                    ]
                    if rest:
                        rest_sec = sum(sec for _, sec in rest)
                        lines.append(
                            f"Ещё {len(rest)} кат. — {_fmt_duration(rest_sec)}"
                        )
                    total = sum(sec for _, sec in top)
                    lines.append(f"Итого — {_fmt_duration(total)}")
                    self._page_summary.setText("\n".join(lines))
                else:
                    self._page_summary.setText("Данных пока нет.")
            else:
                self._page_summary = None

    # ── Настройки ───────────────────────────────────────────────────────
    def get_settings_widget(self, parent):
        box = QWidget(parent)
        v = QVBoxLayout(box)
        v.setContentsMargins(20, 18, 20, 18)
        v.setSpacing(14)
        self._settings_widget = box

        t = QLabel("Параметры учёта")
        t.setObjectName("SectionTitle")
        v.addWidget(t)

        from PySide6.QtWidgets import QCheckBox, QSpinBox

        chk_afk = QCheckBox("Не считать время, когда пользователь отошёл")
        chk_afk.setCursor(Qt.PointingHandCursor)
        chk_afk.setChecked(bool(self._state.get("afk_pause", False)))
        chk_afk.toggled.connect(self._on_afk_toggled)
        v.addWidget(chk_afk)

        row = QHBoxLayout()
        lbl = QLabel("Порог простоя, минут:")
        lbl.setObjectName("FieldLabel")
        row.addWidget(lbl)
        spin = QSpinBox()
        spin.setRange(1, 120)
        spin.setValue(int(self._state.get("afk_minutes", 10) or 10))
        spin.setFixedWidth(90)
        spin.valueChanged.connect(self._on_afk_minutes_changed)
        row.addWidget(spin)
        row.addStretch()
        v.addLayout(row)

        chk_self = QCheckBox("Не считать время, когда открыт сам Sentinel")
        chk_self.setCursor(Qt.PointingHandCursor)
        chk_self.setChecked(bool(self._state.get("ignore_sentinel", True)))
        chk_self.toggled.connect(self._on_ignore_sentinel_toggled)
        v.addWidget(chk_self)

        # ── Правила категорий ───────────────────────────────────────────
        card = QFrame()
        card.setObjectName("Card")
        cv = QVBoxLayout(card)
        cv.setContentsMargins(16, 14, 16, 14)
        cv.setSpacing(10)

        head = QLabel("Свои правила категорий")
        head.setObjectName("SectionTitle")
        cv.addWidget(head)

        rule_hint = QLabel(
            "Формат: одно правило на строку — exe и категория через «=». "
            "Например: steam.exe = game. "
            "Правило из этой таблицы побеждает встроенный список."
        )
        rule_hint.setObjectName("CardHint")
        rule_hint.setWordWrap(True)
        cv.addWidget(rule_hint)

        # Справка со всеми 15 категориями: без неё пользователю пришлось бы
        # угадывать точный ключ, а он пишется латиницей.
        help_text = "  ·  ".join(
            f"{key} — {CATEGORIES[key][0]}" for key in CATEGORIES
        )
        help_lbl = QLabel(f"Все категории: {help_text}")
        help_lbl.setObjectName("CardHint")
        help_lbl.setWordWrap(True)
        help_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        cv.addWidget(help_lbl)

        from PySide6.QtWidgets import QPlainTextEdit

        editor = QPlainTextEdit()
        editor.setPlaceholderText("steam.exe = game\nobsidian.exe = work")
        editor.setPlainText(self._rules_to_text(self._custom_categories()))
        editor.setFixedHeight(140)
        cv.addWidget(editor)

        # Строка состояния парсера: сколько правил принято и какие
        # строки отброшены. Без неё опечатка в категории пропадала бы
        # молча, и пользователь считал бы, что правило работает.
        rules_status = QLabel("")
        rules_status.setObjectName("CardHint")
        rules_status.setWordWrap(True)
        cv.addWidget(rules_status)

        editor.textChanged.connect(
            lambda: self._on_rules_changed(editor.toPlainText(), rules_status)
        )
        self._update_rules_status(
            editor.toPlainText(), rules_status
        )

        v.addWidget(card)
        v.addStretch()
        return box

    @staticmethod
    def _rules_to_text(rules: dict) -> str:
        return "\n".join(f"{exe} = {cat}" for exe, cat in sorted(rules.items()))

    def _text_to_rules(self, text: str) -> dict:
        """Разбирает текст правил в словарь.

        Некорректные строки не роняют разбор, а возвращаются
        в self._last_rule_errors: пользователь правит текст вручную,
        и падение на опечатке было бы грубым. Но и молча терять
        строку нельзя — об отброшенных сообщает _update_rules_status.
        """
        result = {}
        errors: list[str] = []
        for raw_line in (text or "").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" not in line:
                errors.append(f"Строка «{line}»: нет знака равенства")
                continue
            exe, cat = line.split("=", 1)
            exe = exe.strip().lower()
            cat = cat.strip().lower()
            if not exe:
                errors.append(f"«{line}» — не указан exe")
                continue
            if not exe.endswith(".exe"):
                exe = exe + ".exe"
            # Валидация по CATEGORIES, а не по CATEGORY_LABELS:
            # во втором теперь эмодзи, и ключи по нему не сходятся.
            if cat not in CATEGORIES:
                errors.append(f"«{line}» — нет категории «{cat}»")
                continue
            result[exe] = cat
        self._last_rule_errors = errors
        return result

    def _update_rules_status(self, text: str, label):
        """Показывает, сколько правил принято и что отброшено."""
        if label is None or not isValid(label):
            return
        # Разбираем текст заново без записи в конфиг: так статус
        # соответствует тому, что видно в поле прямо сейчас.
        errors = list(self._last_rule_errors)
        count = len(self._text_to_rules(text))
        if errors:
            label.setText(
                f"Принято правил: {count}. Пропущено:\n" + "\n".join(errors)
            )
            label.setObjectName("CardHint")
        elif count:
            label.setText(f"Принято правил: {count}. Всё разобрано без ошибок.")
        else:
            label.setText(
                "Правил нет — приложения распределяются по встроенным спискам."
            )

    # ── Обработчики настроек ────────────────────────────────────────────
    def _on_afk_toggled(self, value: bool):
        self._state["afk_pause"] = bool(value)
        CONFIG.save()

    def _on_afk_minutes_changed(self, value: int):
        self._state["afk_minutes"] = int(value)
        CONFIG.save()

    def _on_ignore_sentinel_toggled(self, value: bool):
        self._state["ignore_sentinel"] = bool(value)
        CONFIG.save()

    def _on_rules_changed(self, text: str, status_label=None):
        self._state["custom_categories"] = self._text_to_rules(text)
        CONFIG.save()
        if status_label is not None:
            self._update_rules_status(text, status_label)
        # Пересобираем таблицу и сводку сразу: иначе после правки
        # правил старые категории оставались бы на экране.
        try:
            combo = self._page_range
            days = int(combo.currentData() or 1) if combo is not None and isValid(combo) else 1
            self._refresh_table(days)
            self._refresh_labels()
            table = self._page_table
            if table is not None and isValid(table):
                table.viewport().update()
        except Exception as e:
            log.warn(f"[Трекер сессий] Обновление после правки правил: {e}")
