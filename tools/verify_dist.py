"""
Проверка собранной поставки: в dist/ не должно быть исходников.

Запуск (из корня проекта):
    python tools/verify_dist.py            # проверить dist/SentinelOS
    python tools/verify_dist.py --path DIR # проверить другую папку

Зачем проверка:
    Сборка Sentinel OS идёт через PyInstaller: код уезжает в архив
    внутри exe и на диске .py-файлами не лежит. Это свойство легко
    потерять незаметно — достаточно один раз дописать папку в datas
    спецификации, и рядом с программой появятся читаемые исходники,
    а заметит это только тот, кому они помешают.

    Поэтому после каждой сборки есть смысл прогнать эту проверку:
    она отвечает на один вопрос — «видно ли код снаружи?».

    Одно исключение сделано осознанно: плагины. Два примера для
    разработчика и дополнительные плагины (FPS Оверлей, Музыка HUD,
    Трекер сессий) лежат в поставке именно файлами — их копируют
    в папку пользователя и читают глазами. См. ALLOWED_PY ниже.

Что считается ошибкой:
    • любой .py/.pyw, кроме примеров плагинов в plugins\\builtin
      и дополнительных плагинов в optional_plugins;
    • файлы разработки: requirements.txt, main.pyw, docs/, tests/.

Скрипт ничего не меняет: только читает и печатает.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DIST = ROOT / "dist" / "SentinelOS"

# Единственные .py, которым положено быть в поставке:
#   • примеры плагинов — их смысл в том, чтобы человек открыл файл
#     и написал по образцу свой;
#   • дополнительные плагины (FPS Оверлей, Музыка HUD, Трекер сессий) —
#     их копирует в папку пользователя окно «Дополнительные плагины»,
#     а после установки тот же текст и так лежит открытым .py в %APPDATA%.
# Сравнение идёт по концу пути: у собранной папки впереди стоит
# _internal/sentinel_app/, а у установленной — ещё и папка программы.
ALLOWED_PY = (
    "plugins/builtin/example_counter.py",
    "plugins/builtin/example_dashboard.py",
)
# Дополнительные плагины перечислять по именам не нужно: в поставку едут
# все файлы из optional_plugins/ (исключение — имена с подчёркиванием:
# это черновики, их и спецификация сборки не берёт).
ALLOWED_PY_DIRS = ("optional_plugins/",)

# Файлы и папки, которых в поставке быть не должно ни в каком виде.
FORBIDDEN_NAMES = {"main.pyw", "requirements.txt", "bootstrap.py"}


def _relative(path: Path, base: Path) -> str:
    """Путь внутри сборки в едином виде: прямые слэши, без учёта регистра."""
    return str(path.relative_to(base)).replace("\\", "/").lower()


def verify(dist: Path) -> int:
    """Возвращает число найденных нарушений."""
    if not dist.exists():
        print(f"Нет папки сборки: {dist}")
        print("Сначала соберите exe (см. docs/RELEASE.md).")
        return 1

    problems: list[str] = []
    py_files: list[str] = []
    pyc_files: list[str] = []

    for path in sorted(dist.rglob("*")):
        if not path.is_file():
            continue
        rel = _relative(path, dist)

        if path.suffix.lower() in (".py", ".pyw"):
            if not (any(rel.endswith(a) for a in ALLOWED_PY)
                    or any(d in rel for d in ALLOWED_PY_DIRS)):
                py_files.append(rel)
            continue

        # .pyc рядом с программой — тоже форма исходника: байткод
        # разбирается обратно в код. Штатная сборка его не создаёт
        # (sys.dont_write_bytecode включён, а модули лежат в архиве).
        if path.suffix.lower() == ".pyc":
            pyc_files.append(rel)
            continue

        if path.name.lower() in FORBIDDEN_NAMES:
            problems.append(rel)
        # Внутрь программы не должны попадать ни тесты, ни документация
        # разработчика: и то и другое про внутреннее устройство.
        if any(part in ("tests", "docs") for part in rel.split("/")):
            problems.append(rel)

    total = sum(1 for p in dist.rglob("*") if p.is_file())
    size_mb = sum(p.stat().st_size for p in dist.rglob("*") if p.is_file()) / 1024 / 1024

    print(f"Проверяю: {dist}")
    print(f"  файлов: {total}, объём: {size_mb:.1f} МБ")
    print()

    for missed in py_files:
        print(f"  ИСХОДНИК в поставке: {missed}")
    for missed in pyc_files:
        print(f"  БАЙТКОД файлом в поставке: {missed}")
    for missed in problems:
        print(f"  ФАЙЛ РАЗРАБОТКИ в поставке: {missed}")

    found = len(py_files) + len(pyc_files) + len(problems)
    if found:
        print()
        print(f"ОШИБОК: {found} — код виден снаружи, поставку публиковать нельзя.")
        print("Проверьте раздел datas в build/sentinel.spec: туда попали файлы,")
        print("которые должны лежать внутри exe, а не рядом с ним.")
        return found

    print("  читаемых исходников программы нет: код внутри exe")
    optional = sum(
        1 for p in dist.rglob("*.py")
        if any(d in _relative(p, dist) for d in ALLOWED_PY_DIRS)
    )
    print(f"  плагинов файлами: примеров {len(ALLOWED_PY)}, "
          f"дополнительных {optional}")
    print()
    print("Поставка закрыта: на диске только программа, библиотеки и плагины.")
    return 0


def main():
    ap = argparse.ArgumentParser(description="Проверка поставки на исходники")
    ap.add_argument("--path", default=str(DEFAULT_DIST),
                    help="папка сборки (по умолчанию dist/SentinelOS)")
    args = ap.parse_args()
    sys.exit(1 if verify(Path(args.path)) else 0)


if __name__ == "__main__":
    main()
