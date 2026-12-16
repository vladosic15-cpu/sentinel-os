"""
Снимки страниц для README.

Запуск из корня проекта:

    python tools/make_screenshots.py                # в docs/screenshots
    python tools/make_screenshots.py --out DIR      # в другую папку

Зачем отдельный инструмент: снимки в README стареют молча. Перерисовать
их вручную — обойти шесть разделов, поймать нужную тему, не засветить
свои данные — а забыть об этом легко, и на странице проекта месяцами
висит интерфейс прошлой версии. Скрипт делает то же самое за несколько
секунд и без живого рабочего стола: интерфейс строится в offscreen-режиме
(QT_QPA_PLATFORM=offscreen), окно не появляется, а grab() сохраняет кадр.

Что попадает в кадр: окно целиком — рейка разделов, шапка страницы
и строка состояния. По такому снимку видно, как программа выглядит
в работе, а не как отдельная таблица в отрыве от интерфейса.

Данные в кадрах — настоящие: те метрики, что есть на машине. Никаких
подставных чисел: снимок с выдуманной температурой процессора обещает
то, чего у человека может не быть.

Отдельно снимается окно «Дополнительные плагины»: это единственный
экран, который целиком принадлежит каталогу готовых плагинов, и по
кнопкам в нём понятно, как они ставятся.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

# Платформу нужно выбрать до импорта PySide6: Qt читает её при создании
# QGuiApplication, позже поменять уже нельзя.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# Отключаем кэш байткода: иначе проверка tests/check.py найдёт __pycache__.
sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Что снимаем: ключ страницы в главном окне и имя файла для README.
# Порядок — как в рейке разделов, чтобы галерея в README читалась
# в том же порядке, что и интерфейс.
PAGES = (
    ("dashboard", "overview"),
    ("sorter", "sorter"),
    ("monitors", "monitors"),
    ("plugins", "plugins"),
    ("history", "history"),
    ("settings", "settings"),
)

WINDOW_SIZE = (1400, 880)      # окно целиком: рейка, страница, статус
CATALOG_SIZE = (780, 640)      # окно каталога дополнительных плагинов


def _pump(app, ms: int = 450):
    """Прокручивает цикл событий ms миллисекунд.

    Без настоящего цикла событий анимации не продвигаются: числа
    на «Обзоре» остались бы недорисованными, а незавершённый fade
    страницы дал бы полупрозрачный кадр. Поэтому здесь локальный
    цикл с таймером, а не processEvents().
    """
    from PySide6.QtCore import QEventLoop, QTimer

    loop = QEventLoop()
    QTimer.singleShot(max(1, int(ms)), loop.quit)
    loop.exec()
    app.processEvents()


def _save(shot, path: Path) -> bool:
    """Сохраняет кадр и печатает строку отчёта."""
    ok = shot.save(str(path), "PNG")
    if not ok or shot.isNull() or shot.width() < 2:
        print(f"  FAIL {path.name}: кадр не сохранился")
        return False
    print(f"  OK   {path.name} — {shot.width()}x{shot.height()}, "
          f"{path.stat().st_size // 1024} КБ")
    return True


def main() -> int:
    ap = argparse.ArgumentParser(description="Снимки страниц Sentinel OS")
    ap.add_argument("--out", default=str(ROOT / "docs" / "screenshots"),
                    help="папка для снимков (по умолчанию docs/screenshots)")
    args = ap.parse_args()

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    try:
        from PySide6.QtWidgets import QApplication
    except Exception as e:
        print(f"PySide6 недоступен: {e}")
        print("Снимки делаются из исходников: pip install -r requirements.txt")
        return 1

    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setQuitOnLastWindowClosed(False)

    # Шрифт и тему ставим так же, как это делает main.pyw: на снимке
    # должен быть тот же интерфейс, что видит пользователь.
    from ui.theme import fonts

    fonts.load()
    fonts.apply_to(app)

    from ui.main_window import MainWindow

    win = MainWindow()
    win.resize(*WINDOW_SIZE)
    win.show()
    # Датчики опрашиваются раз в две секунды, и до первого ответа строки
    # панели «Система» стоят с прочерками. Ждём несколько опросов: иначе
    # на обложке окажутся «—» вместо чисел, и панель будет выглядеть
    # неработающей, хотя она просто не успела спросить железо.
    for _ in range(4):
        _pump(app, 1000)

    print(f"Снимки страниц в {out_dir}")
    failed = 0
    for key, name in PAGES:
        if key not in win.pages:
            print(f"  FAIL нет страницы {key}")
            failed += 1
            continue
        win.sidebar.select(key)
        _pump(app, 550)
        if not _save(win.grab(), out_dir / f"{name}.png"):
            failed += 1

    # ── Каталог дополнительных плагинов ─────────────────────────────────
    # Снимается отдельным окном: именно в нём видно, что готовые плагины
    # едут вместе с программой и ставятся одной кнопкой.
    try:
        from ui.widgets.plugin_catalog_dialog import PluginCatalogDialog

        dlg = PluginCatalogDialog(win, win.theme)
        dlg.resize(*CATALOG_SIZE)
        dlg.show()
        _pump(app, 450)
        if not _save(dlg.grab(), out_dir / "plugin_catalog.png"):
            failed += 1
        dlg.close()
    except Exception as e:
        print(f"  FAIL каталог плагинов: {e.__class__.__name__}: {e}")
        failed += 1

    print()
    if failed:
        print(f"Не снято кадров: {failed}")
        return 1
    print("Готово. Эти же файлы подставлены в README.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
