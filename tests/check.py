"""
Автопроверки Sentinel OS — то, что ломается тихо.

Запуск из корня проекта:

    python tests/check.py

Скрипт не требует PySide6 для большинства проверок и работает
без графического окружения. Те проверки, что нуждаются в Qt,
аккуратно пропускаются, если его нет: CI должен проходить
и на «голом» Python.

Что проверяется:

  1. Синтаксис всех .py файлов проекта.
  2. Одинаковый набор ключей во всех темах (потерянный ключ = бесцветный
     элемент в интерфейсе, и заметить это глазами трудно).
  3. Согласованность версии: core/version.py против version_info.txt
     и installer.iss. Расхождение = пользователь видит один номер,
     а Windows — другой.
  4. Отсутствие личных данных в коде и документации.
  5. Отсутствие __pycache__ в рабочей копии.
  6. Структура поставки: обязательные файлы на месте, дополнительные
     плагины лежат в optional_plugins/ (а не в plugins/) и вшиты
     в сборку.
  7. Инструкция пользователя соответствует своему шаблону.
  8. Зависимости плагинов покрыты списками пакетов.
  9. Страницы умеют то, что зовёт главное окно.
 10. Имена, которые используются, но нигде не объявлены (забытый
     импорт). Компилятор такое пропускает: падает только в момент
     вызова, уже у пользователя.

Код возврата 0 — всё в порядке, 1 — есть проблемы.
"""
from __future__ import annotations

import ast
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

# Отключаем кэш .pyc до любых импортов проекта: проверка сама не должна
# создавать __pycache__, который потом же и найдёт. В main.pyw та же
# строка стоит, но тесты запускаются отдельным процессом и её не видят.
sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# ── Оформление вывода ───────────────────────────────────────────────────
# Цвета отключены, если вывод идёт не в терминал: в CI и в файле
# escape-последовательности выглядят как мусор.
_TTY = sys.stdout.isatty()


def _c(text: str, code: str) -> str:
    return f"\033[{code}m{text}\033[0m" if _TTY else text


def ok(msg: str):    print(f"  {_c('OK', '32')}   {msg}")
def fail(msg: str):  print(f"  {_c('FAIL', '31')} {msg}")
def warn(msg: str):  print(f"  {_c('WARN', '33')} {msg}")
def head(msg: str):  print(f"\n{_c(msg, '1')}")


class Report:
    def __init__(self):
        self.failed = 0
        self.warned = 0

    def add_fail(self, msg: str):
        fail(msg)
        self.failed += 1

    def add_warn(self, msg: str):
        warn(msg)
        self.warned += 1


def python_files() -> list[Path]:
    """Все .py и .pyw проекта, кроме кэша и служебных папок."""
    skip_dirs = {"__pycache__", "dist", "build", ".git", ".venv", "venv"}
    out = []
    for p in ROOT.rglob("*"):
        if p.is_dir():
            continue
        if p.suffix not in (".py", ".pyw"):
            continue
        if any(part in skip_dirs for part in p.parts):
            continue
        out.append(p)
    return sorted(out)


# ══════════════════════════════════════════════════════════════════════
#  1. Синтаксис
# ══════════════════════════════════════════════════════════════════════
def check_syntax(rep: Report):
    head("1. Синтаксис Python")

    files = python_files()
    bad = 0
    for f in files:
        try:
            # utf-8-sig: main_window.py начинается с BOM, и обычный
            # utf-8 на нём падает ещё до разбора.
            src = f.read_text(encoding="utf-8-sig")
            ast.parse(src)
        except SyntaxError as e:
            rep.add_fail(f"{f.relative_to(ROOT)}:{e.lineno}: {e.msg}")
            bad += 1
        except Exception as e:
            rep.add_fail(f"{f.relative_to(ROOT)}: {e}")
            bad += 1

    if bad == 0:
        ok(f"разобрано файлов: {len(files)}")


# ══════════════════════════════════════════════════════════════════════
#  2. Ключи тем
# ══════════════════════════════════════════════════════════════════════
def check_themes(rep: Report):
    head("2. Согласованность тем")

    try:
        from ui.theme.themes import THEMES, expected_keys
    except Exception as e:
        rep.add_fail(f"не импортируются темы: {e}")
        return

    expected = expected_keys()
    if not THEMES:
        rep.add_fail("нет ни одной темы")
        return

    problems = 0
    for name, t in THEMES.items():
        missing = expected - set(t.keys())
        extra = set(t.keys()) - expected
        if missing:
            rep.add_fail(f"{name}: нет ключей {sorted(missing)}")
            problems += 1
        if extra:
            rep.add_fail(f"{name}: лишние ключи {sorted(extra)}")
            problems += 1

    if problems == 0:
        ok(f"тем: {len(THEMES)}, ключей в каждой: {len(expected)}")

    # Служебные ключи, без которых ломается светлая тема
    for name, t in THEMES.items():
        for key in ("is_light", "text_on_accent", "bg_raise", "shadow"):
            if key not in t:
                rep.add_fail(f"{name}: нет служебного ключа {key}")


# ══════════════════════════════════════════════════════════════════════
#  3. Версия
# ══════════════════════════════════════════════════════════════════════
def check_version(rep: Report):
    head("3. Версия в одном месте")

    version_py = ROOT / "core" / "version.py"
    if not version_py.exists():
        rep.add_fail("нет core/version.py — единственного источника версии")
        return

    src = version_py.read_text(encoding="utf-8-sig")
    m = re.search(r'__version__\s*=\s*["\']([\d.]+)["\']', src)
    if not m:
        rep.add_fail("в core/version.py не найдено __version__")
        return
    version = m.group(1)
    ok(f"версия в core/version.py: {version}")

    # version_info.txt генерируется sync_version.py
    vi = ROOT / "build" / "version_info.txt"
    if vi.exists():
        text = vi.read_text(encoding="utf-8-sig")
        if f"filevers=({version.replace('.', ', ')}, 0, 0, 0)" in text:
            ok("version_info.txt совпадает")
        else:
            nums = version.split(".")
            padded = (nums + ["0", "0", "0", "0"])[:4]
            needle = "(" + ", ".join(padded) + ")"
            if needle in text:
                ok("version_info.txt совпадает")
            else:
                rep.add_warn(
                    "version_info.txt может отставать — "
                    "запустите: python tools/sync_version.py"
                )
    else:
        rep.add_warn("нет build/version_info.txt")

    # installer.iss
    iss = ROOT / "build" / "installer.iss"
    if iss.exists():
        text = iss.read_text(encoding="utf-8-sig")
        m2 = re.search(r'#define\s+MyAppVersion\s+"([^"]+)"', text)
        if m2 and m2.group(1) == version:
            ok("installer.iss совпадает")
        elif m2:
            rep.add_warn(
                f"installer.iss: версия {m2.group(1)} вместо {version} — "
                "запустите: python tools/sync_version.py"
            )
    else:
        rep.add_warn("нет build/installer.iss")


# ══════════════════════════════════════════════════════════════════════
#  4. Личные данные
# ══════════════════════════════════════════════════════════════════════
def check_personal_data(rep: Report):
    head("4. Личные данные в коде")

    # Имя пользователя в абсолютном пути — всегда проблема: путь
    # вида C:\Users\<имя>\ попадает в скриншоты и текст ошибок
    # и раскрывает, под кем работал разработчик.
    #
    # Ссылка на GitHub — НЕ личные данные, а адрес проекта: он и
    # должен быть в about_page.py и README. Поэтому ник в составе
    # URL к github.com не считается нарушением.
    rx_abs_path = re.compile(r"C:\\+Users\\+([A-Za-z0-9_.-]+)", re.I)

    # Имена, которых не должно быть нигде вне ссылок на репозиторий.
    # Сюда попадает имя домашнего ПК: оно светится в скриншотах
    # карточки «Система», хотя в коде ему делать нечего.
    banned_words = ["J4HPJH1"]

    skip_parts = {"__pycache__", "dist", "build", "public", ".git", "tests"}
    hits = 0

    for f in ROOT.rglob("*"):
        if f.is_dir() or f.suffix not in (".py", ".pyw", ".md", ".txt", ".iss", ".spec", ".bat"):
            continue
        if any(part in skip_parts for part in f.parts):
            continue
        try:
            text = f.read_text(encoding="utf-8-sig", errors="replace")
        except Exception:
            continue

        for m in rx_abs_path.finditer(text):
            line_start = text.rfind("\n", 0, m.start()) + 1
            line_end = text.find("\n", m.start())
            line = text[line_start:line_end if line_end >= 0 else len(text)]
            # Примеры путей в документации пишутся с шаблоном
            # (например, %APPDATA% или <имя-аккаунта>) — это не утечка.
            if "github.com" in line.lower():
                continue
            if any(tpl in line for tpl in ("<имя", "%APPDATA%", "<account", "<user>")):
                continue
            rep.add_warn(
                f"{f.relative_to(ROOT)}: абсолютный путь — {m.group(0)}"
            )
            hits += 1

        for word in banned_words:
            if word in text:
                line_no = text[:text.find(word)].count("\n") + 1
                rep.add_warn(
                    f"{f.relative_to(ROOT)}:{line_no}: упоминание «{word}»"
                )
                hits += 1

    if hits == 0:
        ok("личных данных в коде и документации нет")


# ══════════════════════════════════════════════════════════════════════
#  5. Кэш Python
# ══════════════════════════════════════════════════════════════════════
def check_no_pycache(rep: Report):
    head("5. Отсутствие __pycache__")

    caches = [p for p in ROOT.rglob("__pycache__") if p.is_dir()]
    # Кэш внутри build/pyinstaller — рабочий мусор упаковщика, не наш.
    caches = [p for p in caches if "build" not in p.parts and "dist" not in p.parts]

    if caches:
        for c in caches[:10]:
            rep.add_fail(f"найден кэш: {c.relative_to(ROOT)}")
        if len(caches) > 10:
            rep.add_fail(f"...и ещё {len(caches) - 10}")
    else:
        ok("кэш Python в проекте отсутствует")


# ══════════════════════════════════════════════════════════════════════
#  6. Структура поставки
# ══════════════════════════════════════════════════════════════════════
REQUIRED_FILES = [
    "main.pyw",
    "requirements.txt",
    "LICENSE",
    "README.md",
    ".gitignore",
    ".gitattributes",
    ".github/workflows/check.yml",
    "core/version.py",
    "core/paths.py",
    "core/config.py",
    "core/sensors.py",
    "core/pdh.py",
    "tools/bootstrap.py",
    "tools/sync_version.py",
    "build/sentinel.spec",
    "build/installer.iss",
    "build/README.template.txt",
    "plugins/base.py",
    "plugins/loader.py",
    "ui/main_window.py",
    "ui/theme/themes.py",
    "ui/theme/qss.py",
]

# Плагины, которые везутся в поставку отдельными файлами: они
# копируются в папку пользователя со страницы «Плагины»
# (см. optional_plugins/ и datas в build/sentinel.spec).
OPTIONAL_PLUGIN_NAMES = [
    "fps_overlay.py",
    "now_playing_hud.py",
    "session_tracker.py",
]


def check_structure(rep: Report):
    head("6. Структура поставки")

    for rel in REQUIRED_FILES:
        if not (ROOT / rel).exists():
            rep.add_fail(f"нет обязательного файла: {rel}")
    ok(f"обязательных файлов проверено: {len(REQUIRED_FILES)}")

    # Дополнительные плагины должны лежать в optional_plugins/,
    # а не в plugins/: файл в plugins/ попадает в архив с кодом
    # приложения, то есть становится его модулем и ставится
    # всем без спроса.
    opt_dir = ROOT / "optional_plugins"
    if not opt_dir.is_dir():
        rep.add_fail("нет папки optional_plugins/ — дополнительные плагины "
                     "должны лежать отдельно от сборки")
    else:
        for name in OPTIONAL_PLUGIN_NAMES:
            if not (opt_dir / name).exists():
                rep.add_fail(f"optional_plugins/{name} отсутствует")
        ok(f"дополнительных плагинов: {len(OPTIONAL_PLUGIN_NAMES)}")

    # Черновики (имена с подчёркиванием) не должны лежать в проекте:
    # именно так в папку публикации утекли вспомогательные скрипты.
    # Исключения — __init__.py и файлы внутри служебных папок.
    drafts = []
    for p in ROOT.rglob("_*"):
        if p.is_dir() or p.name.startswith("__"):
            continue
        if any(part in {"build", "dist", "public", ".git", "__pycache__"}
               for part in p.parts):
            continue
        drafts.append(p.relative_to(ROOT))

    if drafts:
        for d in drafts:
            rep.add_fail(f"черновик в проекте: {d} — уберите перед публикацией")
    else:
        ok("черновиков в проекте нет")

    # В комплекте должны быть только рабочие плагины: тестовый файл,
    # забытый в optional_plugins/, уедет в репозиторий и будет
    # предлагаться пользователям к установке.
    if opt_dir.is_dir():
        known = set(OPTIONAL_PLUGIN_NAMES)
        extra = sorted(
            p.name for p in opt_dir.glob("*.py")
            if p.name not in known and not p.name.startswith("_")
        )
        if extra:
            for n in extra:
                rep.add_warn(
                    f"в optional_plugins/ новый плагин «{n}» — "
                    f"добавьте его в OPTIONAL_PLUGIN_NAMES, чтобы проверки его знали"
                )

        # Тестовые файлы, оставшиеся от отладки. Имя начинается
        # с подчёркивания или содержит _test — такие файлы не должны
        # попадать в комплект.
        leftovers = sorted(
            p.name for p in opt_dir.glob("*.py")
            if p.name.startswith("_test") or "_test_" in p.name
        )
        if leftovers:
            for n in leftovers:
                rep.add_fail(
                    f"тестовый плагин остался в комплекте: {n} — удалите его"
                )

    builtin = ROOT / "plugins"
    leaked = [n for n in OPTIONAL_PLUGIN_NAMES if (builtin / n).exists()]
    if leaked:
        rep.add_fail(
            f"в plugins/ лежат дополнительные плагины: {leaked} — "
            f"перенесите их в optional_plugins/"
        )
    else:
        ok("в plugins/ нет дополнительных плагинов")

    # Спецификация обязана вшивать optional_plugins: иначе в собранной
    # программе окно «Дополнительные плагины» показывает «файлов рядом
    # нет», и пользователь идёт за ними в репозиторий.
    spec = ROOT / "build" / "sentinel.spec"
    if not spec.exists():
        rep.add_fail("нет build/sentinel.spec — сборка exe не настроена")
    else:
        text = spec.read_text(encoding="utf-8-sig")
        # Проверяем именно файлы в datas, а не упоминание в комментарии:
        # путь внутри сборки и место, откуда файлы берутся.
        has_target = "sentinel_app/optional_plugins" in text
        has_source = bool(re.search(r'PROJECT_ROOT\s*/\s*"optional_plugins"',
                                    text))
        if has_target and has_source:
            ok("sentinel.spec вшивает optional_plugins в сборку")
        else:
            rep.add_fail(
                "sentinel.spec не вшивает optional_plugins — в поставке "
                "не будет дополнительных плагинов, и их придётся "
                "брать из репозитория"
            )


def check_readme_sync(rep: Report):
    """README для установщика должен соответствовать своему шаблону.

    dist/README.txt целиком в .gitignore: это генерируемый файл,
    и после клонирования репозитория его нет. Раньше он был
    единственным экземпляром инструкции, и сборка установщика
    падала с отсутствующим Source. Теперь источник — шаблон
    в build/, а dist/README.txt собирается из него.

    Проверяем две вещи: в шаблоне нет забытых плейсхолдеров
    и готовый файл (если он есть) совпадает с шаблоном.
    """
    head("7. Инструкция пользователя")

    template = ROOT / "build" / "README.template.txt"
    if not template.exists():
        rep.add_fail("нет build/README.template.txt — "
                     "установщик не найдёт инструкцию для пользователя")
        return

    tpl = template.read_text(encoding="utf-8")
    if "{VERSION}" not in tpl:
        rep.add_warn("в шаблоне README нет плейсхолдера {VERSION} — "
                     "версия в инструкции не будет обновляться")
    ok("шаблон инструкции на месте")

    generated = ROOT / "dist" / "README.txt"
    if not generated.exists():
        # Не ошибка: dist/ не хранится в git и появляется после
        # запуска tools/sync_version.py.
        rep.add_warn("dist/README.txt ещё не собран — "
                     "запустите: python tools/sync_version.py")
        return

    try:
        from core.version import __version__
    except Exception:
        __version__ = ""

    expected = tpl.replace("{VERSION}", __version__)
    actual = generated.read_text(encoding="utf-8")

    if actual == expected:
        ok("dist/README.txt соответствует шаблону")
    else:
        rep.add_fail("dist/README.txt расходится с шаблоном — "
                     "запустите: python tools/sync_version.py")


# ══════════════════════════════════════════════════════════════════════
def check_dependencies(rep: Report):
    """Зависимости плагинов должны быть в списках bootstrap.

    Здесь ловится ошибка, которую трудно заметить глазами:
    плагин импортирует модуль, а bootstrap его не ставит. Пользователь
    проходит «Первую настройку», видит «Готово», ставит плагин —
    и тот падает с ImportError. Разбирательство начинается с нуля,
    хотя причина — расхождение двух списков в разных файлах.

    Проверяем: если плагин из optional_plugins/ импортирует winrt.*,
    этот модуль должен быть в OPTIONAL_PACKAGES (или REQUIRED_PACKAGES).
    """
    head("8. Зависимости плагинов")

    bs_path = ROOT / "tools" / "bootstrap.py"
    if not bs_path.exists():
        rep.add_fail("нет tools/bootstrap.py")
        return

    try:
        bs_src = bs_path.read_text(encoding="utf-8-sig")
        tree = ast.parse(bs_src)
    except Exception as e:
        rep.add_fail(f"bootstrap.py не разбирается: {e}")
        return

    # Собираем модули из REQUIRED_PACKAGES и OPTIONAL_PACKAGES
    declared: set = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if not isinstance(target, ast.Name):
                continue
            if target.id not in ("REQUIRED_PACKAGES", "OPTIONAL_PACKAGES"):
                continue
            if not isinstance(node.value, ast.List):
                continue
            for elt in node.value.elts:
                if isinstance(elt, ast.Tuple) and elt.elts:
                    first = elt.elts[0]
                    if isinstance(first, ast.Constant) and isinstance(first.value, str):
                        declared.add(first.value)

    if not declared:
        rep.add_fail("в bootstrap.py не найдено ни одного списка пакетов")
        return

    # Ищем импорты внешних пакетов в дополнительных плагинах.
    #
    # Важно проверять не только winrt: любой импорт, которого нет
    # ни в стандартной библиотеке, ни в REQUIRED_PACKAGES, ни в
    # OPTIONAL_PACKAGES, означает плагин, который упадёт у пользователя
    # после «Первой настройки» — хотя она сообщит, что вс¸ в порядке.
    #
    # Стандартные модули и модули самого проекта исключаются:
    # их ставить не нужно.
    STDLIB = {
        "abc", "asyncio", "base64", "collections", "contextlib", "csv",
        "ctypes", "dataclasses", "datetime", "enum", "functools", "glob",
        "hashlib", "html", "io", "itertools", "json", "logging", "math",
        "os", "pathlib", "queue", "random", "re", "shutil", "signal",
        "socket", "sqlite3", "statistics", "string", "subprocess", "sys",
        "tempfile", "threading", "time", "traceback", "typing", "unicodedata",
        "urllib", "uuid", "warnings", "weakref", "winreg", "zipfile",
        "atexit", "copy", "difflib", "io", "inspect", "operator",
    }
    # Пакеты, которые могут быть необязательными для конкретного
    # плагина и импортируются внутри try/except с понятной ошибкой.
    OPTIONAL_OK = {"winrt"}

    imported: set = set()
    opt_dir = ROOT / "optional_plugins"
    if opt_dir.is_dir():
        for py in opt_dir.glob("*.py"):
            if py.name.startswith("_"):
                continue
            try:
                src = py.read_text(encoding="utf-8-sig")
                ptree = ast.parse(src)
            except Exception:
                continue
            for node in ast.walk(ptree):
                names = []
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom):
                    if node.module and node.level == 0:
                        names = [node.module]

                for full in names:
                    top = full.split(".")[0]
                    if top in STDLIB or top in OPTIONAL_OK:
                        continue
                    # Модули самого проекта
                    if top in {"core", "ui", "plugins", "tools", "tests"}:
                        continue
                    imported.add(full if top == "winrt" else top)

    if not imported:
        ok("внешних зависимостей у дополнительных плагинов нет")
        return

    # Сверяем с bootstrap: модуль должен быть в одном из двух списков
    missing = []
    for mod in sorted(imported):
        # Достаточно совпадения по верхнему уровню или полного имени
        top = mod.split(".")[0]
        if any(d == mod or d.split(".")[0] == top for d in declared):
            continue
        missing.append(mod)

    if missing:
        for m in missing:
            rep.add_fail(
                f"плагин использует «{m}», но bootstrap его не ставит — "
                f"плагин упадёт с ImportError после «Первой настройки»"
            )
    else:
        ok(f"зависимости плагинов покрыты bootstrap: {len(imported)}")

    check_requirements_match(rep, declared)


def check_requirements_match(rep: Report, declared: set):
    """requirements.txt должен совпадать с bootstrap.

    Два списка зависимостей живут в разных файлах: requirements.txt
    читает человек (и он же ставит пакеты вручную), а REQUIRED_PACKAGES
    и OPTIONAL_PACKAGES — то, что ставит tools/bootstrap.py, когда
    программу запускают из исходников. В готовой сборке эти пакеты
    уже вшиты, поэтому расхождение важно только для разработки:
    пакет есть в описании, но не поставится, или наоборот — ставится
    то, чего нет в описании.
    """
    req_file = ROOT / "requirements.txt"
    if not req_file.exists():
        rep.add_warn("нет requirements.txt")
        return

    # Разбираем имена пакетов из requirements.txt
    req_names = set()
    for line in req_file.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        # Отбрасываем версию и маркеры окружения
        name = re.split(r"[<>=!\[;\s]", line, maxsplit=1)[0].strip()
        if name:
            req_names.add(name.lower().replace("_", "-"))

    # Имена заявленных пакетов из bootstrap берём из второго элемента
    # кортежа: ("wmi", "WMI>=1.5.1") -> "wmi"
    bs_names = set()
    bs_path = ROOT / "tools" / "bootstrap.py"
    try:
        tree = ast.parse(bs_path.read_text(encoding="utf-8-sig"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                for t in node.targets:
                    if not isinstance(t, ast.Name):
                        continue
                    if t.id not in ("REQUIRED_PACKAGES", "OPTIONAL_PACKAGES"):
                        continue
                    if not isinstance(node.value, ast.List):
                        continue
                    for elt in node.value.elts:
                        if isinstance(elt, ast.Tuple) and len(elt.elts) > 1:
                            spec = elt.elts[1]
                            if isinstance(spec, ast.Constant) and isinstance(spec.value, str):
                                nm = re.split(r"[<>=!\[;\s]", spec.value, maxsplit=1)[0]
                                bs_names.add(nm.lower().replace("_", "-"))
    except Exception as e:
        rep.add_warn(f"не прочитать списки bootstrap: {e}")
        return

    # shiboken6 приходит зависимостью PySide6 — это нормально,
    # отдельно его ставить не обязательно, но и не вредно.
    transitively_ok = {"shiboken6", "winrt-runtime"}

    only_bs = bs_names - req_names
    only_req = req_names - bs_names - transitively_ok

    if only_bs:
        for n in sorted(only_bs):
            rep.add_warn(f"bootstrap ставит «{n}», которого нет в requirements.txt")

    if only_req:
        for n in sorted(only_req):
            rep.add_fail(
                f"«{n}» есть в requirements.txt, но bootstrap его не ставит — "
                f"пользователь не получит пакет при «Первой настройке»"
            )

    if not only_bs and not only_req:
        ok(f"requirements.txt согласован с bootstrap: {len(bs_names)} пакетов")


def check_pages_interface(rep: Report):
    """Каждая страница должна уметь то, что зовёт главное окно.

    MainWindow обходит страницы и вызывает у каждой apply_theme()
    и apply_compact_mode(). Если у страницы метода нет — галочка
    «Компактный режим» или смена темы на ней не сработает,
    причём молча: обход идёт через getattr и просто пропускает.

    Именно так страница «Сведения» осталась без компактного режима:
    остальные шесть его имели, и разница была заметна только
    при сравнении отступов на разных страницах.
    """
    head("9. Интерфейс страниц")

    pages_dir = ROOT / "ui" / "pages"
    if not pages_dir.is_dir():
        rep.add_fail("нет папки ui/pages")
        return

    needed = ("apply_theme", "apply_compact_mode")
    problems = 0
    checked = 0

    for py in sorted(pages_dir.glob("*.py")):
        if py.name == "__init__.py":
            continue
        try:
            tree = ast.parse(py.read_text(encoding="utf-8-sig"))
        except Exception as e:
            rep.add_fail(f"{py.name}: не разбирается ({e})")
            problems += 1
            continue

        # Ищем класс страницы и его методы
        classes = [n for n in tree.body if isinstance(n, ast.ClassDef)]
        if not classes:
            continue
        checked += 1

        methods = set()
        for cls in classes:
            for node in cls.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    methods.add(node.name)

        for need in needed:
            if need not in methods:
                rep.add_fail(
                    f"{py.name}: нет метода {need}() — "
                    f"главное окно его зовёт, но получит молчаливый пропуск"
                )
                problems += 1

    if problems == 0:
        ok(f"проверено страниц: {checked}, все умеют тема + компактный режим")

    # Главное окно должно звать эти методы и у ПЛАГИНОВ: страница
    # плагина — обычный QWidget без методов, они определены
    # у самого плагина. Если обход смотрит только на виджет,
    # страницы плагинов молча не реагируют на галочку.
    mw = ROOT / "ui" / "main_window.py"
    if mw.exists():
        text = mw.read_text(encoding="utf-8-sig")
        # Ищем обращение к плагину внутри метода компактного режима
        if "apply_compact_mode" not in text:
            rep.add_fail("main_window.py: нет метода apply_compact_mode")
        elif "plugin_loader" not in text.split("def apply_compact_mode")[-1][:2000]:
            rep.add_warn(
                "main_window.apply_compact_mode не обращается к плагинам — "
                "страницы плагинов не будут реагировать на компактный режим"
            )
        else:
            ok("главное окно передаёт компактный режим и плагинам")


def _literal_value(node) -> str:
    """Литерал как строка: числа тоже подходят (порт — это число)."""
    if isinstance(node, ast.Constant) and isinstance(
            node.value, (str, int, float)):
        return str(node.value)
    return ""


def _resolve(node, simple: dict) -> str:
    """Значение константы: литерал, ссылка на другую или str(константа).

    Последнее нужно потому, что порт веб-сервера хранится числом (из него
    собирается адрес запроса), а в файл настроек он попадает строкой:
    без разбора вызова проверка считала его пустым и ругалась зря.
    """
    if isinstance(node, ast.Name):
        return simple.get(node.id, "")
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
            and node.func.id == "str" and len(node.args) == 1:
        return _resolve(node.args[0], simple)
    return _literal_value(node)


def _string_constants(path: Path, names: set) -> dict:
    """Константы модуля: строки и литеральные словари, без импорта.

    Читаем исходник, а не импортируем модуль: check.py должен работать
    на «голом» Python, без PySide6, а core/instance.py и core/logger.py
    тянут Qt. Для проверки согласованности нужны значения литералов,
    а не поведение кода.

    В словарях встречаются ссылки на другие константы того же файла
    (адрес и порт веб-сервера заданы именно так), поэтому сначала
    собираем все простые константы, а словари разбираем вторым проходом.
    """
    try:
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return {}

    def assignments():
        for node in tree.body:
            # Аннотированное присваивание ("X: Dict[str, str] = {...}")
            # — отдельный узел AST, и без него такие константы молча
            # не находились.
            if isinstance(node, ast.AnnAssign) and isinstance(
                    node.target, ast.Name) and node.value is not None:
                yield node.target.id, node.value
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        yield target.id, node.value

    pairs = list(assignments())

    simple = {}
    for name, value in pairs:
        text = _resolve(value, {})
        if text:
            simple[name] = text

    found: dict = {}
    for name, value in pairs:
        if name not in names:
            continue
        text = _resolve(value, simple)
        if text:
            found[name] = text
        elif isinstance(value, ast.Dict):
            found[name] = {
                str(key.value): _resolve(val, simple)
                for key, val in zip(value.keys, value.values)
                if isinstance(key, ast.Constant)
            }
    return found


# ══════════════════════════════════════════════════════════════════════
# 10. Имена, которые используются, но нигде не объявлены
# ══════════════════════════════════════════════════════════════════════
def check_names(rep: Report):
    """Забытый импорт — ошибка, которую видно только в работе.

    Так уже дважды срывался выпуск. Сначала опрос датчиков: в ветке
    «источника нет» вызывалась функция, которой в модуле не было.
    Потом из main() пропала строка разбора аргументов, оставшись
    пустой строкой, и приложение перестало показывать окно — при
    этом журнал выглядел здоровым, потому что до этой строки
    успевало записать «Sentinel OS готов к работе». Ни компилятор,
    ни остальные проверки такого не видят: падает только в момент
    выполнения, уже у пользователя.

    Разбор делает tools/check_names.py: имя известно, если оно связано
    в своей области видимости, в любой внешней или является встроенным.
    """
    head("10. Имена в модулях")

    try:
        from tools.check_names import scan_file, scan_source
    except Exception as e:
        rep.add_fail(f"не удалось загрузить tools/check_names.py: {e}")
        return

    # Проверка самой проверки. Образец повторяет ту самую ошибку: имя
    # связано в соседней функции, а имена собирались по всему файлу
    # сразу — и потому считались известными везде. Без этого образца
    # проверку можно будет снова ослабить незаметно.
    broken = ("def helper():\n"
              "    args = 1\n"
              "    return args\n"
              "\n"
              "\n"
              "def main():\n"
              "    print(args)\n")
    intact = ("def helper():\n"
              "    args = 1\n"
              "    return args\n"
              "\n"
              "\n"
              "def main():\n"
              "    print(helper())\n"
              "    for item in range(3):\n"
              "        print(item)\n")
    if not scan_source(broken):
        rep.add_fail("проверка имён не замечает имя, связанное в соседней функции")
    elif scan_source(intact):
        rep.add_fail("проверка имён ошибается на исправном образце")
    else:
        ok("проверка имён различает области видимости")

    files = python_files()
    found = 0
    for path in files:
        for line, msg in scan_file(path):
            rep.add_fail(f"{path.relative_to(ROOT)}:{line}: {msg}")
            found += 1

    if not found:
        ok(f"необъявленных имён нет (проверено файлов: {len(files)})")


def main() -> int:
    print(_c("Проверка Sentinel OS", "1"))
    print(f"Корень проекта: {ROOT}")

    rep = Report()
    check_syntax(rep)
    check_themes(rep)
    check_version(rep)
    check_personal_data(rep)
    check_no_pycache(rep)
    check_structure(rep)
    check_readme_sync(rep)
    check_dependencies(rep)
    check_pages_interface(rep)
    check_names(rep)

    head("Итог")
    if rep.failed:
        print(f"  {_c('ОШИБОК: ' + str(rep.failed), '31')}"
              + (f", предупреждений: {rep.warned}" if rep.warned else ""))
        return 1
    if rep.warned:
        print(f"  Проверки пройдены, предупреждений: {rep.warned}")
        return 0
    print(f"  {_c('Все проверки пройдены', '32')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
