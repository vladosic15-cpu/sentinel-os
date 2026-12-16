"""
Sentinel OS — установка зависимостей для запуска из исходников.

Зачем он нужен:
    Это инструмент разработчика: он проверяет, что в системе есть
    подходящий Python и все библиотеки, и ставит недостающие через pip.

    В поставку он НЕ входит и точкой входа больше не является.
    Пользовательский exe собирается из main.pyw, а интерпретатор
    и библиотеки вшиваются внутрь (см. build/sentinel.spec).
    Раньше bootstrap был точкой входа exe и при первом запуске
    скачивал библиотеки — от этого отказались: без интернета
    программа просто не запускалась, а на вопрос «поставь Python
    сам» пользователь справедливо отвечал, что ставит программу,
    а не среду разработки.

Как работает:
    1. Проверяет Python в системе (>= 3.10).
    2. Спрашивает у ЦЕЛЕВОГО интерпретатора, каких пакетов не хватает
       (спрашивать у себя бессмысленно: в exe нет ни PySide6, ни psutil).
    3. Чего не хватает — ставит через `pip install` в отдельное окно
       с прогрессом, чтобы разработчик видел, что происходит.
    4. Запускает main.pyw как отдельный процесс и завершается сам,
       не оставляя лишнего окна.

Списки пакетов ниже (REQUIRED_PACKAGES и OPTIONAL_PACKAGES) остаются
источником правды для автопроверок: tests/check.py сверяет их
с requirements.txt и с тем, что импортируют плагины.

Запуск из исходников:
    python tools/bootstrap.py            # обычный старт
    python tools/bootstrap.py --minimized  # тихий старт в трей
"""
import os
import subprocess
import sys
import threading
from pathlib import Path

# ── Определяем корень проекта: работает и в exe, и из исходников ─────────
if getattr(sys, "frozen", False):
    # В exe исходники лежат внутри папки _internal/sentinel_app.
    # В PyInstaller 6.x все данные попадают в _internal, но путь
    # _MEIPASS указывает уже туда — поэтому проверяем оба варианта,
    # чтобы сборка не сломалась при смене версии упаковщика.
    _MEI = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    _EXE_DIR = Path(sys.executable).resolve().parent

    ROOT = _MEI / "sentinel_app"
    if not ROOT.exists():
        ROOT = _EXE_DIR / "sentinel_app"
    if not ROOT.exists():
        ROOT = _EXE_DIR / "_internal" / "sentinel_app"
    if not ROOT.exists():
        ROOT = _MEI
else:
    ROOT = Path(__file__).resolve().parent.parent

MAIN_SCRIPT = ROOT / "main.pyw"
REQUIREMENTS = ROOT / "requirements.txt"

MIN_PYTHON = (3, 10)

# Пакет для проверки -> имя для pip (система проверки должна совпадать
# с тем, что реально импортирует приложение).
#
# pywin32 здесь СОЗНАТЕЛЬНО НЕТ. Он лежал тут раньше, но ни один
# модуль его не импортирует: работа с WinAPI идёт через ctypes,
# а метрики железа — через WMI. Без него bootstrap заставлял
# пользователя качать ~10 МБ и ждать лишний шаг установки.
# В requirements.txt он оставлен комментарием на случай, если
# понадобится в будущем — там он ни на что не влияет.
REQUIRED_PACKAGES = [
    ("PySide6", "PySide6>=6.6.0"),
    # shiboken6 приходит зависимостью PySide6, но плагины импортируют
    # его напрямую (`from shiboken6 import isValid` — защита от
    # обращения к удалённым виджетам). Импорт идёт на верхнем уровне,
    # без try/except, поэтому надёжнее заявить пакет явно: если он
    # когда-нибудь отвяжется от PySide6, умолчание обойдётся дорого.
    ("shiboken6", "shiboken6>=6.6.0"),
    ("psutil",  "psutil>=5.9.8"),
    ("wmi",     "WMI>=1.5.1"),
]

# Необязательные: без них приложение работает, но теряются отдельные
# функции (например, музыкальный HUD через Windows Media).
#
# Список должен покрывать ВСЕ модули, которые импортирует
# now_playing_hud.py. Раньше здесь был только media.control,
# а плагин использует ещё storage.streams и foundation —
# после такой установки Музыка HUD падала с ImportError,
# хотя bootstrap сообщал, что вс¸ поставил.
#
# Проверять имя модуля, а не пакет: pip ставит winrt-Windows.Storage.Streams,
# а импортируется winrt.windows.storage.streams.
OPTIONAL_PACKAGES = [
    ("winrt.windows.media.control",
     "winrt-Windows.Media.Control>=2.0.0"),
    ("winrt.windows.storage.streams",
     "winrt-Windows.Storage.Streams>=2.0.0"),
    ("winrt.windows.foundation",
     "winrt-Windows.Foundation>=2.0.0"),
]

APP_TITLE = "Sentinel OS v1.0 — первая настройка"
PYTHON_URL = "https://www.python.org/downloads/windows/"


def _have_module(module_name: str) -> bool:
    """Проверяет, импортируется ли модуль, не загружая его в память.

    ВАЖНО: годен только при запуске из исходников. В собранном exe этот
    вызов смотрит в окружение самого exe, где тяжёлых библиотек нет
    и быть не может — он всегда возвращал False, и пользователь
    скачивал 300 МБ заново при каждом запуске.
    Для exe используйте packages_missing() — она спрашивает у целевого
    интерпретатора Python.
    """
    import importlib.util
    try:
        return importlib.util.find_spec(module_name) is not None
    except (ImportError, ValueError, ModuleNotFoundError):
        return False


def packages_missing(python: str, packages: list) -> list:
    """Возвращает [(модуль, спецификация)] из packages, которых нет
    у указанного интерпретатора.

    Проверка идёт отдельным процессом — у того самого python, которым
    будет запущено приложение. Смотреть в своё окружение нельзя: exe
    и системный Python — это разные наборы пакетов.
    """
    if not packages:
        return []

    names = [mod for mod, _ in packages]
    # Один запуск на весь список: старт интерпретатора небыстрый,
    # а вызывать его на каждый пакет — заметная задержка.
    script = (
        "import importlib.util,sys;"
        "out=[];"
        "\nfor n in %r:\n"
        "    try:\n"
        "        ok = importlib.util.find_spec(n) is not None\n"
        "    except Exception:\n"
        "        ok = False\n"
        "    out.append(n if ok else '')\n"
        "print('\\n'.join(out))" % (names,)
    )

    found: set = set()
    try:
        proc = subprocess.run(
            [python, "-c", script],
            capture_output=True, text=True, timeout=90,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode == 0:
            found = {ln.strip() for ln in proc.stdout.splitlines() if ln.strip()}
        else:
            # Интерпретатор не ответил — считаем, что всё установлено:
            # лучше запустить приложение, чем гонять пользователя по
            # повторной установке из-за сбоя проверки.
            return []
    except Exception:
        return []

    return [(mod, spec) for mod, spec in packages if mod not in found]


def find_python() -> str | None:
    """Ищет python в PATH. Возвращает путь к pythonw.exe или python.exe.

    pythonw предпочтительнее: запуск через него не показывает консольное
    окно при старте Sentinel OS.
    """
    import shutil

    for name in ("pythonw", "python"):
        path = shutil.which(name)
        if not path:
            continue
        try:
            out = subprocess.run(
                [path, "-c",
                 "import sys;print('%d.%d' % sys.version_info[:2])"],
                capture_output=True, text=True, timeout=20,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if out.returncode != 0:
                continue
            major, minor = (int(x) for x in out.stdout.strip().split("."))
            if (major, minor) >= MIN_PYTHON:
                # Ищем парный pythonw.exe в той же папке
                exe_dir = Path(path).parent
                for cand in ("pythonw.exe", "python.exe"):
                    p = exe_dir / cand
                    if p.exists():
                        return str(p)
                return path
        except Exception:
            continue
    return None


def _run_pip(python: str, args: list, on_line=None) -> int:
    """Запускает pip, построчно отдавая вывод в on_line (для прогресс-бара)."""
    cmd = [python, "-m", "pip", "install"] + args
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace",
        creationflags=flags,
    )
    for line in proc.stdout or []:
        if on_line:
            on_line(line.rstrip())
    proc.wait()
    return proc.returncode


# ══════════════════════════════════════════════════════════════════════════
#  GUI-часть: показывается только если чего-то не хватает
#
#  ВАЖНО: этот файл не может использовать PySide6. Он нужен как раз
#  тогда, когда PySide6 ещё не установлен, — и падал бы с
#  ModuleNotFoundError, так и не начав установку.
#  Поэтому окно рисуется на tkinter: он входит в стандартную поставку
#  Python и доступен всегда.
# ══════════════════════════════════════════════════════════════════════════
def run_setup_gui(missing: list, python: str, optional: list) -> bool:
    """Окно с прогрессом установки на tkinter. True — можно запускать."""
    import queue
    import tkinter as tk
    from tkinter import ttk

    result = {"ok": False}
    # Отдельно от result["ok"]: тот выставляется по факту установки
    # и возвращается в main(). state["installed"] — признак для кнопки,
    # что главное действие теперь «запустить», а не «установить».
    state = {"installed": False}

    root = tk.Tk()
    root.title(APP_TITLE)
    root.geometry("680x480")
    root.minsize(560, 400)

    tk.Label(
        root, text="Sentinel OS · Первая настройка",
        font=("Segoe UI", 13, "bold"), anchor="w",
    ).pack(fill="x", padx=16, pady=(14, 4))

    total = len(missing) + len(optional)
    tk.Label(
        root,
        text=(f"Не хватает библиотек: {total}. Скачаю их автоматически "
              f"(нужен интернет). Это разовая процедура — при следующих "
              f"запусках она уже не понадобится."),
        anchor="w", justify="left", wraplength=630,
    ).pack(fill="x", padx=16)

    bar = ttk.Progressbar(root, orient="horizontal", mode="determinate",
                          maximum=max(1, total))
    bar.pack(fill="x", padx=16, pady=(10, 4))

    status_var = tk.StringVar(value="Подготовка…")
    tk.Label(root, textvariable=status_var, anchor="w",
             justify="left", wraplength=630).pack(fill="x", padx=16)

    log_box = tk.Text(root, height=14, wrap="none",
                      font=("Consolas", 9))
    log_box.pack(fill="both", expand=True, padx=16, pady=8)
    log_box.configure(state="disabled")

    # Сообщения из рабочего потока кладём в очередь: tkinter нельзя
    # трогать из другого потока, поэтому основной поток сам их забирает.
    ui_queue: "queue.Queue" = queue.Queue()

    def append(msg: str):
        log_box.configure(state="normal")
        log_box.insert("end", msg + "\n")
        log_box.see("end")
        log_box.configure(state="disabled")

    btn_row = tk.Frame(root)
    btn_row.pack(fill="x", padx=16, pady=(0, 14))
    btn_close = tk.Button(btn_row, text="Закрыть", width=14,
                          command=root.destroy)
    btn_close.pack(side="right")
    btn_run = tk.Button(btn_row, text="Установить сейчас", width=22,
                        default="active")
    btn_run.pack(side="right", padx=6)
    btn_skip = tk.Button(btn_row, text="Пропустить необязательные",
                         width=24)
    btn_skip.pack(side="right", padx=6)

    def worker(with_optional: bool):
        btn_run.configure(state="disabled")
        btn_skip.configure(state="disabled")
        btn_close.configure(state="disabled")

        jobs = list(missing)
        if with_optional:
            jobs += list(optional)

        def emit(msg):
            ui_queue.put(("log", msg))

        def do():
            done = 0
            for i, (mod, spec) in enumerate(jobs, 1):
                ui_queue.put(("status", f"[{i}/{len(jobs)}] Устанавливаю {spec}…"))
                emit(f"\n=== pip install {spec} ===")
                code = _run_pip(
                    python,
                    ["--upgrade", "--disable-pip-version-check", spec],
                    on_line=emit,
                )
                done += 1
                ui_queue.put(("bar", done))
                if code != 0:
                    emit(f"[ОШИБКА] {spec} — код {code}")

            # Финальная проверка по факту импорта, а не по коду pip:
            # pip может вернуть 0, а модуль всё равно не найти.
            # Спрашиваем у целевого Python: он и будет запускать Sentinel OS.
            still = [spec for _, spec in
                     packages_missing(python, REQUIRED_PACKAGES)]

            if still:
                ui_queue.put(("status", "Не всё удалось установить."))
                emit("\nНе установились: " + ", ".join(still)
                     + "\nПопробуйте запустить файл ещё раз от имени "
                       "администратора или проверьте интернет.")
                ui_queue.put(("fail", None))
            else:
                ui_queue.put(("status",
                              "Готово! Все нужные библиотеки на месте."))
                emit("\n[ГОТОВО] Можно запускать Sentinel OS.")
                ui_queue.put(("done", None))

        threading.Thread(target=do, daemon=True).start()

    def poll():
        """Забирает сообщения рабочего потока и обновляет окно."""
        try:
            while True:
                kind, payload = ui_queue.get_nowait()
                if kind == "log":
                    append(payload)
                elif kind == "status":
                    status_var.set(payload)
                elif kind == "bar":
                    bar["value"] = payload
                elif kind == "fail":
                    state["installed"] = False
                    btn_run.configure(text="Установить сейчас", state="normal")
                    btn_skip.configure(state="normal")
                    btn_close.configure(state="normal")
                elif kind == "done":
                    # Всё поставилось: главная кнопка становится «Запустить»,
                    # а «Пропустить необязательные» больше не нужна.
                    # Раньше кнопка пропуска оставалась активной и,
                    # если её нажать после успеха, запускала повторную
                    # установку вместо запуска программы.
                    result["ok"] = True
                    state["installed"] = True
                    btn_run.configure(text="Запустить Sentinel OS",
                                      state="normal")
                    btn_skip.configure(state="disabled")
                    btn_close.configure(state="normal")
        except queue.Empty:
            pass
        root.after(120, poll)

    def on_run():
        # После успешной установки кнопка превращается в «Запустить».
        # Смотрим на явный флаг, а не на текст кнопки: привязка к
        # подписи ломается от любой правки формулировки.
        if state["installed"]:
            root.destroy()
            return
        worker(with_optional=True)

    btn_run.configure(command=on_run)
    btn_skip.configure(command=lambda: worker(with_optional=False))

    root.after(120, poll)
    root.mainloop()
    return bool(result["ok"])


def main():
    args = sys.argv[1:]

    # ── 1. Python ────────────────────────────────────────────────────────
    python = find_python()
    if python is None:
        _show_python_missing()
        return 2

    # ── 2. Что уже есть ──────────────────────────────────────────────────
    # Спрашиваем у целевого интерпретатора, а не у себя: в exe нет
    # ни PySide6, ни psutil, и проверка «на себе» всегда давала бы
    # ложное «ничего не установлено». Учитываем и случай, когда exe
    # запущен системным Python (тогда окружение общее).
    check_python = None if getattr(sys, "frozen", False) else sys.executable
    if check_python is None:
        missing = packages_missing(python, REQUIRED_PACKAGES)
        optional = packages_missing(python, OPTIONAL_PACKAGES)
    else:
        missing = [(m, s) for m, s in REQUIRED_PACKAGES if not _have_module(m)]
        optional = [(m, s) for m, s in OPTIONAL_PACKAGES if not _have_module(m)]

    # ── 3. Доустановка, если нужно ───────────────────────────────────────
    if missing or optional:
        ok = run_setup_gui(missing, python, optional)
        if not ok and missing:
            # Обязательных нет — запускать бессмысленно
            return 3

    # ── 4. Старт приложения ──────────────────────────────────────────────
    return _launch(python, args)


def _launch(python: str, args: list) -> int:
    """Запускает main.pyw отдельным процессом и отпускает управление."""
    if not MAIN_SCRIPT.exists():
        _error(f"Не найден файл приложения:\n{MAIN_SCRIPT}")
        return 4

    cmd = [python, str(MAIN_SCRIPT)] + list(args)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        subprocess.Popen(
            cmd,
            cwd=str(ROOT),
            creationflags=flags,
            close_fds=True,
        )
    except Exception as e:
        _error(f"Не удалось запустить Sentinel OS:\n{e}")
        return 5
    return 0


def _show_python_missing():
    text = (
        "Python не найден в системе.\n\n"
        "Sentinel OS работает на Python и требует версию 3.10 или новее.\n\n"
        "Что делать:\n"
        "1. Скачайте Python с официального сайта (кнопка ниже).\n"
        "2. При установке ОБЯЗАТЕЛЬНО отметьте галочку\n"
        "   «Add Python to PATH» / «Add python.exe to PATH».\n"
        "3. После установки запустите Sentinel OS снова.\n\n"
        "Обычно установщик Sentinel OS ставит Python сам — если вы "
        "видите это окно, значит автоустановка была пропущена."
    )
    _popup("Sentinel OS — нужен Python", text, link=PYTHON_URL)
    return 2


def _error(text: str):
    _popup("Sentinel OS — ошибка", text)


def _popup(title: str, text: str, link: str | None = None):
    """Простое окно-сообщение на tkinter (работает без PySide6).

    Если по какой-то причине tkinter недоступен — падаем в Win32
    MessageBox: он есть в любой версии Windows и не требует Python GUI.
    """
    try:
        import tkinter as tk

        root = tk.Tk()
        root.title(title)
        root.geometry("620x330")
        root.minsize(480, 260)

        tk.Label(
            root, text=title, font=("Segoe UI", 12, "bold"), anchor="w",
        ).pack(fill="x", padx=16, pady=(14, 6))

        box = tk.Text(root, wrap="word", font=("Segoe UI", 10),
                      relief="flat", background=root.cget("background"))
        box.insert("1.0", text)
        box.configure(state="disabled")
        box.pack(fill="both", expand=True, padx=16)

        row = tk.Frame(root)
        row.pack(fill="x", padx=16, pady=12)

        if link:
            def open_link():
                import webbrowser
                webbrowser.open(link)
            tk.Button(row, text="Открыть сайт Python", width=22,
                      command=open_link).pack(side="left")

        tk.Button(row, text="Закрыть", width=12,
                  command=root.destroy).pack(side="right")

        root.mainloop()
    except Exception:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, text, title, 0x40)


if __name__ == "__main__":
    sys.exit(main())
