"""
Версия Sentinel OS — единственное место, где она задана.

Зачем отдельный файл: раньше версия была вписана в четырёх местах
(version_info.txt, installer.iss, about_page.py и в названии exe),
и при выпуске новой версии что-то одно забывалось. Тогда
на экране «Сведения» было одно число, в свойствах exe — другое,
а в списке программ — третье.

Как менять версию при выпуске:
    1. Поменять __version__ здесь.
    2. Запустить:  python tools/sync_version.py
       Скрипт сам обновит version_info.txt и installer.iss.

Формат: MAJOR.MINOR — 1.0, 1.1, 2.0.
Третье число (сборка) не используется: для десктопного
приложения оно ничего не даёт.
"""

__version__ = "1.0"

# Полная версия в формате Windows: нужно ровно четыре числа
# для свойств файла (filevers / prodvers).
def windows_version() -> str:
    """'1.0' -> '1.0.0.0'"""
    parts = (__version__.split(".") + ["0", "0", "0", "0"])[:4]
    return ".".join(parts)


def version_tuple() -> tuple:
    """'1.0' -> (1, 0, 0, 0) — для version_info.txt"""
    return tuple(int(p) for p in windows_version().split("."))


APP_NAME = "Sentinel OS"
