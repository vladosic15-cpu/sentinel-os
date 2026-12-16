"""
Точка входа Sentinel OS v8 (фоновый режим без консольного окна).

Поддерживаемые аргументы:
    --minimized   запуск сразу в системный трей, окно не показывается
                  (используется при автозапуске с входом в Windows)
    --tray        синоним --minimized

Порядок инициализации важен и менять его нельзя:
    1. AppUserModelID (только Windows) — до QApplication: значок на
       кнопке панели задач система выбирает в момент создания окна;
    2. QApplication — без него не работает ни шрифт, ни сокет;
    3. шрифт (ui/theme/fonts.py) — ДО создания окон: Qt запоминает
       семейство в момент создания виджета, и подмена после первого
       показа даёт «прыжок» подписей в уже нарисованном окне;
    4. одиночный экземпляр (core/instance.py) — ДО MainWindow: второй
       экземпляр не должен успеть запустить плагины, поллеры и
       сортировщик, иначе они начнут работать дважды.
"""
import argparse
import os
import sys
import traceback
from pathlib import Path

# Отключаем генерацию __pycache__ в папке проекта
sys.dont_write_bytecode = True

ROOT_DIR = Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from core.logger import log
from core.paths import ICON_FILE
from core.instance import SingleInstance
from ui.theme import fonts
from ui.main_window import MainWindow


def _parse_args(argv):
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--minimized", "--tray", "--silent",
                        action="store_true", dest="minimized")
    args, _unknown = parser.parse_known_args(argv)
    return args


def _claim_app_id():
    """Свой идентификатор приложения для панели задач Windows.

    Значок на кнопке панели задач берётся у исполняемого файла, а при
    запуске из исходников это `python.exe` — то есть иконка Python,
    а не наша.
    Явный AppUserModelID переключает систему на значок окна
    (его ставят через `setWindowIcon`), и заодно перестаёт склеивать
    нашу кнопку с чужими скриптами на том же интерпретаторе.
    """
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            "SentinelOS.Center")
    except Exception:
        pass          # не критично: останется системное поведение


def main():
    os.chdir(str(ROOT_DIR))

    args = _parse_args(sys.argv[1:])

    _claim_app_id()

    app = QApplication(sys.argv)
    app.setApplicationName("Sentinel OS")
    app.setQuitOnLastWindowClosed(False)

    # ── Типографика ──────────────────────────────────────────────────────
    # Регистрируем Inter из assets/fonts/InterVariable.ttf и ставим его
    # шрифтом приложения. Если файл не нашёлся, работаем на системном
    # Segoe UI Variable — интерфейс меняет рисунок букв, но не ломается.
    loaded = fonts.load()
    fonts.apply_to(app)
    if fonts.is_loaded():
        log.sys(f"[UI] Шрифт: {loaded}")
    else:
        log.warn("[UI] Inter не найден — использую системный шрифт.")

    if ICON_FILE.exists():
        app.setWindowIcon(QIcon(str(ICON_FILE)))

    # ── Одиночный экземпляр ──────────────────────────────────────────────
    # Приложение сворачивается в трей, а не завершается, поэтому без этой
    # проверки запуск с ярлыка поднимал второй процесс: две иконки в трее,
    # два сортировщика, два поллера — и «Экстренный выход» убивал только
    # один из них.
    instance = SingleInstance()
    if not instance.try_claim():
        if not args.minimized:
            # Обычный запуск с ярлыка: первый экземпляр уже получил
            # команду показать окно, этому процессу делать нечего.
            log.sys("[APP] Уже запущено — окно поднято из трея.")
        else:
            # Тихий запуск (автозагрузка): окно показывать не просили.
            log.sys("[APP] Уже запущено — тихий запуск пропущен.")
        return

    win = MainWindow()
    # Второй экземпляр просит показать окно — поднимаем существующее,
    # а не открываем новое.
    instance.show_requested.connect(win._show_from_tray)

    if ICON_FILE.exists():
        win.setWindowIcon(QIcon(str(ICON_FILE)))

    if args.minimized:
        # Тихий старт: окно не показываем, работаем из трея.
        log.sys("[APP] Тихий запуск в трей (--minimized).")
        try:
            win.tray.message(
                "Sentinel OS",
                "Запущен в фоне. Клик по иконке — открыть центр управления.",
            )
        except Exception:
            pass
    else:
        win.show()
        # Строка «готов к работе» пишется в конце сборки окна, то есть
        # ещё до показа. Если после неё в журнале ничего нет, значит
        # окно так и не появилось — раньше это было незаметно.
        log.ok("[APP] Окно на экране.")

    sys.exit(app.exec())


if __name__ == "__main__":
    try:
        main()
    except Exception:
        # Падение до появления окна PyInstaller показывает диалогом, а в
        # журнал не пишет ничего: со стороны кажется, что приложение просто
        # не открылось, хотя все строки запуска в журнале уже есть. Так уже
        # вышел выпуск с пропавшей строкой разбора аргументов — поэтому
        # подробности сбоя идут в тот же файл журнала.
        log.error("[APP] Сбой при запуске:\n" + traceback.format_exc())
        raise
