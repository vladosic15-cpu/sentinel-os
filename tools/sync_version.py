"""
Синхронизация версии по всем файлам сборки.

Запуск (из корня проекта):
    python tools/sync_version.py

Что делает:
    1. Читает версию из core/version.py (единственный источник).
    2. Обновляет build/version_info.txt  — свойства exe-файла.
    3. Обновляет build/installer.iss     — имя setup-файла и версия
       в списке установленных программ.
    4. Собирает dist/README.txt         — инструкцию для пользователя
       из шаблона build/README.template.txt.
    5. Печатает, что изменилось.

Зачем это нужно:
    Версия влияет на четыре разные вещи — на экран «Сведения»,
    на свойства exe, на имя файла установщика и на запись
    в «Параметры → Приложения». Если обновить не все места,
    пользователь видит одну версию, а Windows — другую.

Почему README генерируется, а не лежит готовым:
    dist/ целиком в .gitignore, и раньше «Краткая инструкция»
    существовала только там — файл, на который ссылается
    installer.iss строчкой Source: "..\\dist\\README.txt".
    После клонирования репозитория его не было, и сборка
    установщика падала. Теперь источник — build/README.template.txt
    (он в git), а dist/README.txt получается из него.

Запускать ПЕРЕД сборкой. Порядок выпуска новой версии целиком —
в docs/RELEASE.md.
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.version import __version__, version_tuple  # noqa: E402

VERSION_INFO = ROOT / "build" / "version_info.txt"
INSTALLER_ISS = ROOT / "build" / "installer.iss"
README_TEMPLATE = ROOT / "build" / "README.template.txt"
README_OUT = ROOT / "dist" / "README.txt"

changed = []


def sync_version_info():
    """Обновляет filevers/prodvers и строки версии в version_info.txt."""
    if not VERSION_INFO.exists():
        print(f"[пропуск] нет файла {VERSION_INFO}")
        return

    text = VERSION_INFO.read_text(encoding="utf-8")
    original = text
    major, minor, patch, build = version_tuple()

    # Кортежи (1, 0, 0, 0)
    text = re.sub(
        r"filevers=\([^)]*\)", f"filevers=({major}, {minor}, {patch}, {build})", text
    )
    text = re.sub(
        r"prodvers=\([^)]*\)", f"prodvers=({major}, {minor}, {patch}, {build})", text
    )

    # Строковые поля
    text = re.sub(
        r"StringStruct\('FileVersion',\s*'[^']*'\)",
        f"StringStruct('FileVersion', '{major}.{minor}.{patch}.{build}')",
        text,
    )
    text = re.sub(
        r"StringStruct\('ProductVersion',\s*'[^']*'\)",
        f"StringStruct('ProductVersion', '{__version__}')",
        text,
    )

    if text != original:
        VERSION_INFO.write_text(text, encoding="utf-8")
        changed.append(f"version_info.txt -> {major}.{minor}.{patch}.{build}")
    else:
        print("version_info.txt: уже актуален")


def sync_installer():
    """Обновляет #define MyAppVersion в installer.iss."""
    if not INSTALLER_ISS.exists():
        print(f"[пропуск] нет файла {INSTALLER_ISS}")
        return

    text = INSTALLER_ISS.read_text(encoding="utf-8")
    original = text

    text = re.sub(
        r'#define MyAppVersion "[^"]*"',
        f'#define MyAppVersion "{__version__}"',
        text,
    )

    if text != original:
        INSTALLER_ISS.write_text(text, encoding="utf-8")
        changed.append(f"installer.iss -> {__version__}")
    else:
        print("installer.iss: уже актуален")


def sync_readme():
    """Собирает dist/README.txt из шаблона, подставляя версию.

    Плейсхолдер {VERSION} в шаблоне — единственный, что подставляется.
    Сделано так, чтобы номер версии в инструкции не приходилось
    править руками при каждом выпуске.
    """
    if not README_TEMPLATE.exists():
        print(f"[пропуск] нет шаблона {README_TEMPLATE.relative_to(ROOT)}")
        return

    text = README_TEMPLATE.read_text(encoding="utf-8")
    if "{VERSION}" not in text:
        print("README: в шаблоне нет плейсхолдера {VERSION}")

    text = text.replace("{VERSION}", __version__)

    README_OUT.parent.mkdir(parents=True, exist_ok=True)

    # Пишем только при изменении: лишняя запись сбивала бы
    # время файла и мешала видеть, что действительно обновилось.
    if README_OUT.exists() and README_OUT.read_text(encoding="utf-8") == text:
        print("dist/README.txt: уже актуален")
        return

    README_OUT.write_text(text, encoding="utf-8")
    changed.append(f"dist/README.txt <- шаблон, версия {__version__}")


def main():
    print(f"Версия из core/version.py: {__version__} "
          f"(Windows: {'.'.join(str(x) for x in version_tuple())})")
    print()

    sync_version_info()
    sync_installer()
    sync_readme()

    print()
    if changed:
        print("Обновлено:")
        for line in changed:
            print(f"  • {line}")
    else:
        print("Все файлы уже содержат нужную версию.")

    print()
    print("Дальше: собрать exe и установщик (см. docs/RELEASE.md).")


if __name__ == "__main__":
    main()
