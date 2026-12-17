"""
Пути приложения Sentinel OS.
Все пути к ресурсам, конфигам, папкам сортировки и логам собираются в одном месте.

Модуль работает в двух режимах:
  • запуск из исходников (python main.pyw) — как раньше;
  • запуск из собранного .exe (PyInstaller) — пути к ресурсам берутся
    из временной папки распаковки, а данные и плагины — из %APPDATA%.
"""
import os
import sys
from pathlib import Path

# Собран ли проект в .exe (PyInstaller выставляет sys.frozen и sys._MEIPASS)
IS_FROZEN = bool(getattr(sys, "frozen", False))

if IS_FROZEN:
    # PyInstaller 6.x распаковывает вшитые данные в _internal, и именно
    # туда указывает sys._MEIPASS. Исходники приложения лежат внутри
    # _MEIPASS/sentinel_app, поэтому ROOT — это она.
    # Запасные варианты нужны на случай другой версии упаковщика,
    # иначе приложение не найдёт assets/ и плагины комплекта.
    _MEI = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    _EXE_DIR = Path(sys.executable).resolve().parent

    ROOT = _MEI / "sentinel_app"
    if not ROOT.exists():
        ROOT = _EXE_DIR / "sentinel_app"
    if not ROOT.exists():
        ROOT = _EXE_DIR / "_internal" / "sentinel_app"
    if not ROOT.exists():
        ROOT = _MEI
    APP_DIR = _EXE_DIR
else:
    # Корень проекта (папка с main.pyw)
    ROOT = Path(__file__).resolve().parent.parent
    APP_DIR = ROOT

# Папки ресурсов и сервисных утилит
ASSETS_DIR  = ROOT / "assets"
TOOLS_DIR   = ROOT / "tools"
SCRIPTS_DIR = TOOLS_DIR

# Иконка приложения (с приоритетом assets/sentinel.ico)
_icon_in_assets = ASSETS_DIR / "sentinel.ico"
_icon_in_root   = ROOT / "sentinel.ico"
ICON_FILE = _icon_in_assets if _icon_in_assets.exists() else _icon_in_root

# Пользовательские данные в %APPDATA%\SentinelOS
APP_DATA = Path(os.environ.get("APPDATA", str(Path.home()))) / "SentinelOS"
APP_DATA.mkdir(parents=True, exist_ok=True)

CONFIG_FILE = APP_DATA / "config.json"
LOG_FILE    = APP_DATA / "sentinel.log"

# ── Плагины ─────────────────────────────────────────────────────────────
# BUILTIN_PLUGINS_DIR — вшитые плагины, идущие в комплекте (только чтение).
#                       В поставку идут только примеры для разработчика;
#                       рабочие плагины живут в OPTIONAL_PLUGINS_DIR.
# OPTIONAL_PLUGINS_DIR — дополнительные плагины (FPS, Музыка HUD, Трекер).
#                       Лежат внутри поставки: в собранной программе —
#                       в _internal\sentinel_app\optional_plugins.
#                       Ставятся одной кнопкой со страницы «Плагины».
# USER_PLUGINS_DIR    — плагины, установленные пользователем кнопкой
#                       «📥 Загрузить плагин». Лежат в %APPDATA%, чтобы
#                       не слетать при переустановке и не требовать прав
#                       администратора (Program Files защищена).
BUILTIN_PLUGINS_DIR  = ROOT / "plugins"
OPTIONAL_PLUGINS_DIR = ROOT / "optional_plugins"
USER_PLUGINS_DIR     = APP_DATA / "plugins"
USER_PLUGINS_DIR.mkdir(parents=True, exist_ok=True)

# Стандартная папка загрузок пользователя
DOWNLOADS = Path.home() / "Downloads"

# Папки карантина и недавних файлов (для sorter.py и security.py)

QUARANTINE_DIR    = APP_DATA / "quarantine"
QUARANTINE_FOLDER = QUARANTINE_DIR
QUARANTINE_DIR.mkdir(parents=True, exist_ok=True)

# Буфер «Недавнее» лежит ВНУТРИ «Загрузок», а не в %APPDATA%.
#
# Раньше скачанный файл уходил из «Загрузок» в папку данных, которой
# пользователь не видит: со стороны это выглядело как «файл пропал»,
# и найти буфер можно было только словами из инструкции. В «Загрузках»
# он на виду в Проводнике — там же, где всё скачанное.
#
# Имя папки русское наравне с категориями: она стоит рядом с ними.
RECENT_DIR    = DOWNLOADS / "Недавнее"
RECENT_FOLDER = RECENT_DIR
RECENT_DIR.mkdir(parents=True, exist_ok=True)


# ── Плагины: единая точка входа ─────────────────────────────────────────
def plugins_dir() -> "Path":
    r"""Папка, куда ставятся и откуда грузятся пользовательские плагины.

    Возвращает %APPDATA%\SentinelOS\plugins. Вынесено в функцию,
    потому что страница плагинов и загрузчик должны всегда смотреть
    в одну и ту же папку.
    """
    USER_PLUGINS_DIR.mkdir(parents=True, exist_ok=True)
    return USER_PLUGINS_DIR


def builtin_plugins_dir() -> "Path":
    """Папка с вшитыми плагинами комплекта (только чтение)."""
    return BUILTIN_PLUGINS_DIR


def optional_plugins_dir() -> "Path | None":
    """Папка с дополнительными плагинами (FPS, Музыка HUD, Трекер).

    В собранной программе это _internal\\sentinel_app\\optional_plugins:
    файлы едут вместе с поставкой, поэтому папка находится всегда.
    None возвращается только если её убрали руками — тогда окно каталога
    показывает подсказку вместо списка.

    Ищем в двух местах:
      • внутри корня приложения — основной случай: запуск из
        исходников и собранная программа;
      • на уровень выше корня — если папку положили рядом
        с папкой программы, а не внутрь неё.
    """
    for candidate in (OPTIONAL_PLUGINS_DIR, ROOT.parent / "optional_plugins"):
        try:
            if candidate.exists() and candidate.is_dir():
                return candidate
        except OSError:
            continue
    return None
