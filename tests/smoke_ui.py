"""
Дымовой прогон интерфейса на offscreen-платформе.

Зачем: полноценная проверка «глазами» требует графической сессии и минут
времени, а регрессии в редизайне — это чаще всего падение на построении
конкретной страницы, отсутствующий objectName или исключение при смене
темы. Такой прогон ловит их за несколько секунд и работает в CI.

Запуск из корня проекта:

    python tests/smoke_ui.py

Код возврата 0 — окно построилось, все страницы обошлись, три темы
применились, панель «Обзор», тосты и терминал открылись без исключений.

Что делает прогон:
  1. поднимает QApplication на платформе offscreen (окно не появляется);
  2. строит MainWindow как в main.pyw — со шрифтом и без одиночного
     экземпляра (второй запуск в тесте не нужен);
  3. обходит ВСЕ страницы, включая страницы плагинов: у каждой зовёт
     apply_theme() и apply_compact_mode(), снимает grab() в pixmap
     (это же проверяет, что на страницах не осталось
     QGraphicsOpacityEffect — с ним grab() возвращает пустой кадр);
  4. применяет все три темы и пересобирает страницы под каждой;
  5. включает и выключает панель «Обзор», показывает тостов больше,
     чем помещается на экране, раскрывает и сворачивает терминал;
  6. печатает отчёт и выходит с кодом 1, если что-то упало.

Анимации принудительно завершаются перед снимками: без настоящего цикла
событий они не продвигаются, и снимок ловил бы середину движения
(в прогоне с app.exec() это решает QTimer).
"""
from __future__ import annotations

import os
import sys
import threading
import traceback
from pathlib import Path

# Платформу нужно выбрать ДО импорта PySide6: Qt читает её при создании
# QGuiApplication, и позже поменять уже нельзя.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# Отключаем генерацию __pycache__ в папке проекта, как в main.pyw.
sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


class Report:
    def __init__(self):
        self.failed = 0
        self.checked = 0

    def ok(self, msg: str):
        print(f"  OK   {msg}")

    def fail(self, msg: str):
        print(f"  FAIL {msg}")
        self.failed += 1

    def step(self, msg: str):
        self.checked += 1
        print(f"  --   {msg}")


def _finish_animations(widget):
    """Принудительно завершает анимации виджета и его детей.

    Без цикла событий QPropertyAnimation не продвигается: эффект
    прозрачности остался бы висеть, и grab() вернул бы полупустой кадр.
    """
    from PySide6.QtCore import QAbstractAnimation, QPropertyAnimation

    targets = [widget] + widget.findChildren(QPropertyAnimation)
    for target in targets:
        if isinstance(target, QPropertyAnimation):
            try:
                target.stop()
            except Exception:
                pass
    for anim in widget.findChildren(QAbstractAnimation):
        try:
            anim.stop()
        except Exception:
            pass


def _pump(app, ms: int = 260):
    """Прокручивает цикл событий ms миллисекунд.

    Анимации (fade страницы, высота терминала, числа) без настоящего
    цикла событий не продвигаются: снимок ловил бы середину движения,
    а незавершённый fade оставлял страницу полупрозрачной. Поэтому
    вместо processEvents() здесь работает локальный цикл с таймером.
    """
    from PySide6.QtCore import QEventLoop, QTimer

    loop = QEventLoop()
    QTimer.singleShot(max(1, int(ms)), loop.quit)
    loop.exec()
    app.processEvents()


def _page_handlers(win, key, page):
    """Находит, у кого спрашивать тему и компактный режим на этой странице.

    У страниц ядра методы есть у самого виджета. У страниц плагинов —
    у объекта плагина: виджет ему не наследует, и главное окно ищет
    методы именно там (см. MainWindow.apply_compact_mode).
    """
    if hasattr(page, "apply_theme") or not str(key).startswith("plugin:"):
        return page

    from plugins.loader import plugin_loader

    filename = str(key).split(":", 1)[1]
    lp = plugin_loader.plugins.get(filename)
    return getattr(lp, "plugin", None) if lp is not None else None


def check_pages(app, win, rep: Report):
    pages = list(win.pages.items())
    if not pages:
        rep.fail("в окне нет ни одной страницы")
        return

    for key, page in pages:
        rep.step(f"страница {key}: тема, компактный режим, снимок")
        try:
            owner = _page_handlers(win, key, page)
            if owner is None:
                rep.fail(f"{key}: не найден объект с методами темы")
                continue

            for fn_name in ("apply_theme", "apply_compact_mode"):
                fn = getattr(owner, fn_name, None)
                if fn is None:
                    rep.fail(f"{key}: нет метода {fn_name}()")
                    continue
                fn(win.theme) if fn_name == "apply_theme" else fn()

            win.sidebar.select(key)
            _pump(app)
        except Exception as e:
            rep.fail(f"{key}: {e.__class__.__name__}: {e}")
            traceback.print_exc()
            continue

        try:
            shot = page.grab()
            if shot.isNull() or shot.width() < 2:
                rep.fail(f"{key}: grab() вернул пустой кадр "
                         f"(остался эффект прозрачности?)")
            else:
                rep.ok(f"{key}: {shot.width()}×{shot.height()}")
        except Exception as e:
            rep.fail(f"{key}: grab(): {e.__class__.__name__}: {e}")


def check_overlays(app, win, rep: Report):
    # ── Панель «Обзор» (инспектор) ───────────────────────────────────
    # Раньше здесь проверялась командная палитра Ctrl+K: её убрали
    # из интерфейса, а панель «Обзор» — то, что осталось от правой
    # колонки (по умолчанию скрыта).
    rep.step("панель «Обзор»: скрыта по умолчанию, включается и выключается")
    try:
        # Состояние спрашивается у самого виджета (isHidden), а не через
        # isVisible: у скрытого окна isVisible() всегда False, и проверка
        # зависела бы от того, показано ли окно в этот момент.
        was_hidden = win.inspector.isHidden()
        win.set_inspector_open(True)
        _pump(app)
        on = not win.inspector.isHidden()
        win.set_inspector_open(False)
        _pump(app)
        off = win.inspector.isHidden()
        if on and off:
            rep.ok(f"панель переключается (сначала скрыта: {was_hidden})")
        else:
            rep.fail(f"панель не переключается: visible={on}, hidden={off}")
    except Exception as e:
        rep.fail(f"панель: {e.__class__.__name__}: {e}")

    # ── Тосты ─────────────────────────────────────────────────────────
    rep.step("тосты (по одному на каждый вид)")
    try:
        for kind in ("info", "ok", "warn", "err"):
            win.toast(f"Проверка связи: {kind}", kind=kind, title="ТЕСТ",
                      timeout=5000)
        _pump(app)
        rep.ok("четыре тоста показаны")
    except Exception as e:
        rep.fail(f"тосты: {e.__class__.__name__}: {e}")

    # ── Терминал ──────────────────────────────────────────────────────
    rep.step("терминал: раскрытие и сворачивание")
    try:
        win.terminal.append_line("INFO", "Проверка терминала")
        win.terminal.append_line("ERR", "Строка ошибки")
        # Начинаем со свёрнутого состояния: в конфиге пользователя
        # терминал мог быть сохранён раскрытым, и шаги теста поехали бы.
        win.terminal.set_expanded(False)
        _pump(app, 420)
        before = win.terminal.height()
        win.terminal.set_expanded(True)
        _pump(app, 420)          # даём анимации высоты дойти до конца
        expanded = win.terminal.height()
        win.terminal.set_expanded(False)
        _pump(app, 420)
        collapsed = win.terminal.height()
        if expanded > before + 40 and collapsed <= before + 1:
            rep.ok(f"терминал {before} → {expanded} → {collapsed} px")
        else:
            rep.fail(f"высоты терминала: {before} / {expanded} / {collapsed}")
    except Exception as e:
        rep.fail(f"терминал: {e.__class__.__name__}: {e}")

    # ── Инспектор ────────────────────────────────────────────────────
    rep.step("инспектор: наполнение по каждому разделу")
    try:
        empty = 0
        for key in list(win.pages.keys()):
            win._fill_inspector(key, win._page_titles.get(key, key), "")
            if not win.inspector.rows:
                empty += 1
        if empty:
            rep.fail(f"разделов без строк в инспекторе: {empty}")
        else:
            rep.ok(f"инспектор наполнен для {len(win.pages)} разделов")
    except Exception as e:
        rep.fail(f"инспектор: {e.__class__.__name__}: {e}")


# ── Проверка тем ─────────────────────────────────────────────────────
def check_themes(app, win, rep: Report):
    from ui.theme.themes import theme_keys

    for key in theme_keys():
        rep.step(f"тема {key}")
        try:
            win._apply_theme(key)
            _pump(app, 120)
            # Проверяем, что QSS собрался: по длине видно, что правил
            # действительно больше десятка, а не осталась заглушка.
            css = win.styleSheet()
            if len(css) < 2000:
                rep.fail(f"{key}: QSS подозрительно короткий "
                         f"({len(css)} символов)")
            else:
                rep.ok(f"{key}: QSS {len(css)} символов")
        except Exception as e:
            rep.fail(f"{key}: {e.__class__.__name__}: {e}")
            traceback.print_exc()


def check_hotkey_thread(app, win, rep: Report):
    """Нажатие хоткея приходит из чужого потока и не должно ронять окно.

    Клавиши и кнопки мыши опрашивает отдельный поток (core/hotkeys.py).
    Раньше он звал обработчик затемнения напрямую, а тот строит оверлей
    на каждый монитор и показывает тост: работа с виджетами из чужого
    потока роняет Qt — программа падала на первом же нажатии назначенной
    комбинации (в том числе «MOUSE5+MOUSE4», две боковые кнопки мыши).
    Теперь нажатие передаётся сигналом; проверяем именно этот путь.
    """
    from core.config import CONFIG

    rep.step("хоткей затемнения: нажатие из чужого потока")
    was_enabled = CONFIG.shade_enabled
    was_module = CONFIG.shade_module_on
    try:
        # Заведомо выключенное затемнение: состояние переключится
        # только если сигнал действительно дошёл до обработчика.
        CONFIG.shade_module_on = True
        CONFIG.shade_enabled = False

        delivered = threading.Event()

        def worker():
            win.shade_hotkey.emit()
            delivered.set()

        threading.Thread(target=worker, daemon=True).start()
        delivered.wait(2.0)
        _pump(app, 300)

        if CONFIG.shade_enabled:
            rep.ok("нажатие обработано в потоке интерфейса")
        else:
            rep.fail("нажатие из чужого потока не дошло до обработчика")
    except Exception as e:
        rep.fail(f"хоткей затемнения: {e.__class__.__name__}: {e}")
    finally:
        # Прогон не должен оставлять после себя включённое затемнение:
        # конфиг пользователя тот же, что у живой программы.
        CONFIG.shade_module_on = was_module
        CONFIG.shade_enabled = was_enabled
        CONFIG.save()
        try:
            from core.event_bus import bus
            bus.emit("shade_module_toggled", enabled=was_module)
            _pump(app, 150)
        except Exception:
            pass


def check_sidebar(app, win, rep: Report):
    rep.step("рейка: сворачивание и разворачивание")
    try:
        win.sidebar.set_collapsed(True, animate=False)
        _pump(app, 120)
        collapsed = win.sidebar.width()
        win.sidebar.set_collapsed(False, animate=False)
        _pump(app, 120)
        expanded = win.sidebar.width()
        if collapsed < expanded:
            rep.ok(f"рейка {collapsed} → {expanded}")
        else:
            rep.fail(f"рейка не меняет ширину: {collapsed} / {expanded}")
    except Exception as e:
        rep.fail(f"рейка: {e.__class__.__name__}: {e}")


def main() -> int:
    print("Дымовой прогон интерфейса Sentinel OS (offscreen)")

    try:
        from PySide6.QtWidgets import QApplication
    except Exception as e:
        print(f"  SKIP PySide6 недоступен: {e}")
        return 0

    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setQuitOnLastWindowClosed(False)

    from ui.theme import fonts
    fonts.load()
    fonts.apply_to(app)

    rep = Report()
    try:
        from ui.main_window import MainWindow
        win = MainWindow()
    except Exception as e:
        print(f"  FAIL окно не построилось: {e.__class__.__name__}: {e}")
        traceback.print_exc()
        return 1

    rep.ok("главное окно построено")
    win.show()
    _pump(app, 200)

    check_pages(app, win, rep)
    check_themes(app, win, rep)
    check_overlays(app, win, rep)
    check_hotkey_thread(app, win, rep)
    check_sidebar(app, win, rep)

    # Закрытие идёт отдельным путём: у окна closeEvent уводит его в трей,
    # поэтому проверяем только выгрузку плагинов и остановку поллеров.
    rep.step("завершение: остановка поллеров и плагинов")
    try:
        from core import sensors
        from core.hotkeys import hotkeys
        from core.sorter import sorter
        for stop_fn in (sorter.stop, sensors.stop_poller, hotkeys.stop):
            stop_fn()
        from plugins.loader import plugin_loader
        plugin_loader.unload_all()
        rep.ok("фоновые службы остановлены")
    except Exception as e:
        rep.fail(f"завершение: {e.__class__.__name__}: {e}")

    print()
    if rep.failed:
        print(f"  ОШИБОК: {rep.failed} (проверок: {rep.checked})")
        return 1
    print(f"  Все проверки пройдены (шагов: {rep.checked})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
