# -*- mode: python ; coding: utf-8 -*-
"""
Спецификация сборки Sentinel OS в exe (PyInstaller).

Главное правило этой поставки: **exe самодостаточен**.

  Что уходит В архив (байткод внутри exe, файлов .py на диске нет):
    • код приложения — core/, ui/ и каркас плагинов (base.py, loader.py);
    • PySide6 (только QtCore, QtGui, QtNetwork, QtWidgets), shiboken6;
    • psutil, WMI + pywin32, winrt — системная телеметрия и мультимедиа.

  Что копируется РЯДОМ с exe (данные, а не код):
    • assets/ — иконка и шрифт Inter;
    • plugins/builtin/*.py — два примера плагинов для разработчика;
    • optional_plugins/*.py — дополнительные плагины (FPS Оверлей,
      Музыка HUD, Трекер сессий): лежат внутри поставки и ставятся
      одной кнопкой из окна «Дополнительные плагины».

  Что не попадает в поставку вообще:
    • docs/, tests/, tools/, requirements.txt — это для разработчика.

Почему всё-таки архив, а не файлы исходников (как было раньше):
    • установщик не требует ни Python в системе, ни интернета — все
      библиотеки уже внутри;
    • .py-файлов в поставке нет: приложение лежит байткодом, читать
      и править его «как текст» нельзя (см. tools/verify_dist.py —
      проверка этого свойства после сборки).

Текстовыми остаются три места, и это осознанно:
    • plugins/builtin/*.py — примеры плагинов: их смысл в том, чтобы
      человек открыл файл и написал по образцу свой;
    • optional_plugins/*.py — дополнительные плагины: их не импортируют
      из архива, а копируют в пользовательскую папку файлом. Прятать
      исходник бессмысленно: после установки тот же текст лежит
      открытым файлом в %APPDATA%\\SentinelOS\\plugins;
    • папка %APPDATA%\\SentinelOS\\plugins — сюда пользователь кладёт
      свои плагины, они всегда .py.

Собирается в режиме onedir (папка, а не один файл):
    • в onefile папка распаковки удаляется при выходе, и плагины,
      установленные кнопкой «Загрузить плагин», терялись бы;
    • onedir стартует заметно быстрее: не надо распаковывать
      сотни мегабайт при каждом запуске.

Запуск:  python -m PyInstaller --clean --noconfirm \
             --distpath .\\dist --workpath .\\build\\pyinstaller \\
             .\\build\\sentinel.spec
"""
from pathlib import Path

from PyInstaller.building.datastruct import TOC
from PyInstaller.utils.hooks import collect_submodules

# Корень проекта (папка, где лежат main.pyw, core/, ui/, ...).
# __file__ здесь недоступен, поэтому берём расположение spec-файла.
PROJECT_ROOT = Path(SPECPATH).resolve().parent

OUTPUT_NAME = "SentinelOS"
DIST_DIR = str(PROJECT_ROOT / "dist")
WORK_DIR = str(PROJECT_ROOT / "build" / "pyinstaller")

# Точка входа — само приложение. Раньше точкой входа был лаунчер
# tools/bootstrap.py: он проверял Python, ставил библиотеки через pip
# и запускал main.pyw. Теперь этого не требуется ни на одном шаге.
ENTRY_SCRIPT = PROJECT_ROOT / "main.pyw"

# ── Данные рядом с exe ──────────────────────────────────────────────────
# Путь внутри сборки важен: core/paths.py в собранном виде считает
# корнем приложения папку _internal/sentinel_app, поэтому там должны
# лежать ровно те подпапки, которые приложение ищет.
datas = [
    # Иконка и шрифт: ui/theme/fonts.py читает InterVariable.ttf с диска
    (str(PROJECT_ROOT / "assets"), "sentinel_app/assets"),
    # Примеры плагинов: загрузчик читает файлы из папки, а не импортирует.
    # Перечисляем их поимённо, а не папкой: __init__.py в поставке
    # не нужен — это не пакет, а папка с примерами.
    (str(PROJECT_ROOT / "plugins" / "builtin" / "example_counter.py"),
     "sentinel_app/plugins/builtin"),
    (str(PROJECT_ROOT / "plugins" / "builtin" / "example_dashboard.py"),
     "sentinel_app/plugins/builtin"),
]

# ── Дополнительные плагины ─────────────────────────────────────────────
# FPS Оверлей, Музыка HUD и Трекер сессий едут внутри поставки: файлы
# копируются в _internal/sentinel_app/optional_plugins/, откуда их
# находит core/paths.optional_plugins_dir(), а окно «Дополнительные
# плагины» ставит любой из них одной кнопкой — за файлами в репозиторий
# пользователь не ходит.
#
# Список берём из папки, а не перечисляем поимённо: новый плагин
# подхватится сам. Имя с подчёркиванием — черновик, в поставку он
# не попадает (то же условие в PluginCatalogDialog._available_files).
_OPTIONAL_PLUGINS = sorted(
    p for p in (PROJECT_ROOT / "optional_plugins").glob("*.py")
    if not p.name.startswith("_")
)
datas += [(str(p), "sentinel_app/optional_plugins") for p in _OPTIONAL_PLUGINS]

# ── Скрытые импорты ─────────────────────────────────────────────────────
# Приложение подгружает часть модулей по имени (страницы разделов,
# темы, виджеты), а часть библиотек зовёт отложенно — внутри функций.
# Статический анализ такие импорты либо не видит, либо боится
# потерять, поэтому перечисляем их явно.
hiddenimports = []

# Весь код приложения: страницы, темы, виджеты, ядро.
hiddenimports += collect_submodules("core")
hiddenimports += collect_submodules("ui")
hiddenimports += collect_submodules("plugins")

# Примеры плагинов — это данные (datas выше), их не импортируем:
# иначе код был бы загружен дважды и пример попал бы в список
# два раза под разными именами.
hiddenimports = [
    name for name in hiddenimports
    if not name.startswith("plugins.builtin")
]

# Отложенные импорты внутри функций: система, железо, мультимедиа.
hiddenimports += [
    "wmi",
    "win32com.client",
    "pythoncom",
    "pywintypes",
    "winrt",
    "winrt.windows.foundation",
    "winrt.windows.foundation.collections",
    "winrt.windows.media.control",
    "winrt.windows.storage.streams",
]

# ── Что выкидываем из сборки ────────────────────────────────────────────
# Интерфейс использует ровно четыре модуля Qt (QtCore, QtGui,
# QtNetwork, QtWidgets). Всё остальное — это сотни мегабайт
# в установщике и лишние файлы рядом с exe.
_QT_UNUSED = [
    "PySide6.Qt3DAnimation", "PySide6.Qt3DCore", "PySide6.Qt3DExtras",
    "PySide6.Qt3DInput", "PySide6.Qt3DLogic", "PySide6.Qt3DRender",
    "PySide6.QtBluetooth", "PySide6.QtCharts", "PySide6.QtConcurrent",
    "PySide6.QtDataVisualization", "PySide6.QtDesigner",
    "PySide6.QtGraphs", "PySide6.QtHelp", "PySide6.QtHttpServer",
    "PySide6.QtLocation", "PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets",
    "PySide6.QtNfc", "PySide6.QtOpenGL", "PySide6.QtOpenGLWidgets",
    "PySide6.QtPdf", "PySide6.QtPdfWidgets", "PySide6.QtPositioning",
    "PySide6.QtPrintSupport", "PySide6.QtQml", "PySide6.QtQuick",
    "PySide6.QtQuick3D", "PySide6.QtQuickControls2", "PySide6.QtQuickWidgets",
    "PySide6.QtRemoteObjects", "PySide6.QtScxml", "PySide6.QtSensors",
    "PySide6.QtSerialPort", "PySide6.QtSpatialAudio", "PySide6.QtSql",
    "PySide6.QtStateMachine", "PySide6.QtSvg", "PySide6.QtSvgWidgets",
    "PySide6.QtTest", "PySide6.QtTextToSpeech", "PySide6.QtUiTools",
    "PySide6.QtWebChannel", "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineQuick", "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebSockets", "PySide6.QtXml",
]
# Сами библиотеки Qt лежат рядом с exe всё равно, поэтому сборка
# всё равно весит сотни мегабайт — но без лишних модулей.
_OTHER_UNUSED = [
    "PyQt5", "PyQt6", "PySide2", "numpy", "matplotlib", "scipy", "pandas",
    "tkinter", "pydoc", "pytest", "IPython", "pip", "wheel",
    # Тесты и сервисные скрипты разработчика: в поставку не входят.
    "tests",
]

excludes = _QT_UNUSED + _OTHER_UNUSED

# ── Обрезка лишних библиотек Qt ────────────────────────────────────────
# Хук PySide6 копирует часть библиотек «на всякий случай»: движок QML,
# PDF, виртуальную клавиатуру, плагины SVG-иконок. Интерфейсу Sentinel OS
# ничего из этого не нужно, а в установщике это около 25 МБ.
#
# Фильтр работает по имени файла внутри сборки (без учёта регистра).
# Список намеренно короткий: всё, что вызывает сомнение, остаётся —
# выкинуть важную библиотеку хуже, чем оставить лишнюю.
_QT_DROPPED = (
    "qt6qml", "qt6quick", "qt6pdf", "qt6webengine", "qt6virtualkeyboard",
    "qpdf.dll", "qsvg.dll", "qsvgicon.dll",
    "qtuiotouchplugin", "qtvirtualkeyboard",
)

block_cipher = None

a = Analysis(
    [str(ENTRY_SCRIPT)],
    pathex=[str(PROJECT_ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    # optimize=2 — уровень -OO: из байткода убираются строки
    # документации и проверки assert. Код становится компактнее
    # и заметно менее «читаемым» при попытке разобрать его обратно.
    optimize=2,
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    # noarchive=False — код лежит в архиве PYZ, а не файлами рядом с exe.
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

# Обрезаем библиотеки Qt из ANALYSIS до того, как их увидит COLLECT.
a.binaries = TOC(
    entry for entry in a.binaries
    if not any(mark in str(entry[0]).lower() for mark in _QT_DROPPED)
)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=OUTPUT_NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    # UPX не используем: сжатый exe чаще ловят антивирусы как
    # подозрительный, а выигрыш в размере небольшой.
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(PROJECT_ROOT / "assets" / "sentinel.ico"),
    version=str(PROJECT_ROOT / "build" / "version_info.txt")
    if (PROJECT_ROOT / "build" / "version_info.txt").exists() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name=OUTPUT_NAME,
)
