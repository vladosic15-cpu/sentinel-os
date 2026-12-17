"""
Сортировщик файлов в Downloads.
"""
import hashlib
import os
import shutil
import tempfile
import threading
import time
from pathlib import Path
from typing import Optional

from core.config import CONFIG
from core.event_bus import bus
from core.logger import log
from core.paths import (
    APP_DATA,
    DOWNLOADS,
    RECENT_FOLDER,
    QUARANTINE_FOLDER,
)


CATEGORIES = {
    "Аудио и Сэмплы":       [".mp3", ".wav", ".flac", ".ogg", ".mid", ".aac", ".m4a"],
    "Проекты FL и Графика": [".flp", ".fst", ".fsc", ".psd", ".kra", ".ai", ".eps", ".svg"],
    "Архивы и Образы":      [".zip", ".rar", ".7z", ".tar", ".gz", ".iso", ".torrent"],
    "Изображения":          [".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".ico"],
    "Видео":                [".mp4", ".mkv", ".avi", ".mov", ".webm", ".wmv"],
    "Программы и Скрипты":  [".exe", ".msi", ".msixbundle", ".bat", ".cmd", ".ps1",
                             ".py", ".pyw", ".reg", ".apk"],
    "Документы и Таблицы":  [".pdf", ".docx", ".doc", ".txt", ".xlsx", ".xls",
                             ".xlsm", ".pptx", ".csv", ".cer", ".rtf"],
    "Моды Minecraft":       [".jar", ".mrpack", ".mcpack", ".mcworld"],
}

TEMP_EXTENSIONS = {".crdownload", ".part", ".tmp", ".download", ".opdownload"}
IGNORED_FILES   = {"desktop.ini", "thumbs.db", ".ds_store", ".sentinel_meta.json"}

# Категория для файлов, которым не нашлось правила. Отдельная константа,
# потому что имя нужно в четырёх местах: при раскладке файла, при разборе
# внутри папок, в списке папок, которые создаются всегда, и в защите
# от удаления пустых папок.
EXTRA_CATEGORY = "Разное"

# Порядок папок в «Загрузках»: сначала правила CATEGORIES, потом «Разное».
# Кортеж, а не выражение на месте: список папок читают и сортировщик,
# и страница «Сортировщик» — оба должны видеть один и тот же набор.
CATEGORY_NAMES = tuple(CATEGORIES.keys()) + (EXTRA_CATEGORY,)


class Sorter:
    def __init__(self, root: Path = DOWNLOADS):
        self.root = root
        # Буфер заводится ВНУТРИ наблюдаемой папки (по умолчанию —
        # «Загрузки\Недавнее»): пользователь видит его в Проводнике.
        # RECENT_FOLDER — абсолютный путь, поэтому берём только имя
        # и склеиваем с корнем: иначе Path.__truediv__ отбросил бы
        # левый операнд и папка оказалась бы вне «Загрузок».
        self.recent_dir = self.root / Path(RECENT_FOLDER).name
        self.recent_dir.mkdir(parents=True, exist_ok=True)
        self._fs_lock = threading.Lock()
        self._cycle_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._timestamps: dict = {}
        self.total_sorted = CONFIG.sorter_total_sorted
        # Разовый переезд буфера из старого места — после того, как
        # готовы пути и счётчики: перенос трогает файлы на диске.
        self._migrate_legacy_recent()

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        log.sys("[СОРТ] Автоцикл запущен.")

    def stop(self):
        self._stop.set()

    def set_interval(self, seconds: int):
        CONFIG.sorter_interval_sec = seconds
        CONFIG.save()

    def run_cycle_now(self) -> int:
        return self._cycle(manual=True)

    def run_subsort(self) -> int:
        return self._deep_subsort()

    def find_duplicates(self, quarantine=False) -> tuple:
        return self._find_duplicates(quarantine=quarantine)

    def clean_temp(self) -> tuple:
        return self._clean_temp()

    def remove_empty_dirs(self) -> int:
        return self._remove_empty_dirs()

    def get_recent_count(self) -> int:
        if not self.recent_dir.exists():
            return 0
        try:
            return sum(1 for f in self.recent_dir.iterdir() if f.is_file())
        except Exception:
            return 0

    def count_category_dirs(self) -> int:
        """Сколько папок-категорий сейчас лежит в наблюдаемой папке."""
        try:
            return sum(1 for name in CATEGORY_NAMES
                       if (self.root / name).is_dir())
        except Exception:
            return 0

    def ensure_category_dirs(self) -> int:
        """Создаёт все папки-категории в наблюдаемой папке.

        Раньше папка появлялась только вместе с первым файлом своей
        категории, поэтому после целого прохода в «Загрузках» стояло
        три-четыре папки из девяти — и со стороны это выглядело так,
        будто сортировщик ничего не разобрал. Теперь раскладка видна
        целиком, а файл попадает в уже готовую папку.

        Возвращает число созданных папок.
        """
        created = 0
        for name in CATEGORY_NAMES:
            folder = self.root / name
            if folder.is_dir():
                continue
            try:
                folder.mkdir(parents=True, exist_ok=True)
                created += 1
            except Exception as e:
                log.warn(f"[СОРТ] Папка «{name}» не создана: {e}")
        if created:
            log.info(f"[СОРТ] Папок категорий создано: {created}")
        return created

    def _migrate_legacy_recent(self) -> int:
        r"""Разово переносит буфер из старого места в «Загрузки».

        До этого этапа «Недавнее» лежало в %APPDATA%\SentinelOS\recent.
        Без переноса файлы, которые уже ждали в буфере, остались бы
        там навсегда: сортировщик смотрит только в новую папку.
        """
        legacy = APP_DATA / "recent"
        if not legacy.is_dir() or legacy == self.recent_dir:
            return 0

        moved = 0
        try:
            for item in list(legacy.iterdir()):
                if not item.is_file():
                    continue
                dest = self._unique_path(self.recent_dir, item.name)
                try:
                    shutil.move(str(item), str(dest))
                    moved += 1
                except Exception:
                    continue
            # Пустую старую папку убираем: в данных программы она
            # больше не нужна и только путает при разборе.
            try:
                if not any(legacy.iterdir()):
                    legacy.rmdir()
            except Exception:
                pass
        except Exception as e:
            log.warn(f"[СОРТ] Перенос буфера не удался: {e}")
            return moved

        if moved:
            log.info(f"[СОРТ] Буфер «Недавнее» переехал в «Загрузки»: "
                     f"{moved} шт.")
        return moved

    def _loop(self):
        while not self._stop.is_set():
            try:
                if CONFIG.sorter_enabled:
                    self._cycle(manual=False)
            except Exception as e:
                log.error(f"[СОРТ] цикл: {e}")
            for _ in range(max(1, int(CONFIG.sorter_interval_sec))):
                if self._stop.is_set():
                    break
                time.sleep(1)

    def _cycle(self, manual=False) -> int:
        if not self._cycle_lock.acquire(blocking=False):
            return 0
        try:
            if not self.root.exists():
                return 0
            # Полный набор папок-категорий — до раскладки файлов:
            # результат прохода должно быть видно и в Проводнике.
            self.ensure_category_dirs()
            new_cnt  = self._incoming_to_recent()
            mature   = self._mature_to_categories()
            total    = new_cnt + mature
            if total > 0:
                log.sys(f"[СОРТ] Обработано: {total} шт.")
            elif manual:
                log.sys("[СОРТ] Новых файлов нет.")
            return total
        finally:
            self._cycle_lock.release()

    def _incoming_to_recent(self) -> int:
        if not self._fs_lock.acquire(blocking=False):
            return 0
        try:
            self.recent_dir.mkdir(exist_ok=True)
            count = 0
            for item in list(self.root.iterdir()):
                if item.is_dir():
                    continue
                if item.name.startswith(".") or item.name.lower() in IGNORED_FILES:
                    continue
                if not self._is_ready(item):
                    continue

                if CONFIG.sorter_recent_retention_sec == 0:
                    if self._dispatch(item):
                        count += 1
                    continue

                dest = self._unique_path(self.recent_dir, item.name)
                try:
                    shutil.move(str(item), str(dest))
                    self._timestamps[dest.name] = time.time()
                    count += 1
                    log.info(f"[СОРТ] → Недавнее/{dest.name}")
                    bus.emit("file_buffered", path=str(dest))
                except Exception:
                    continue
            return count
        finally:
            self._fs_lock.release()

    def _mature_to_categories(self) -> int:
        if not self.recent_dir.exists():
            return 0
        if not self._fs_lock.acquire(blocking=False):
            return 0
        try:
            now = time.time()
            count = 0
            for item in list(self.recent_dir.iterdir()):
                if item.is_dir() or item.name.startswith("."):
                    continue
                if item.name.lower() in IGNORED_FILES:
                    continue
                if not self._is_ready(item):
                    continue

                arrived = self._timestamps.get(item.name)
                if arrived is None:
                    st = item.stat()
                    arrived = max(st.st_ctime, st.st_mtime)
                    self._timestamps[item.name] = arrived

                if (now - arrived) < CONFIG.sorter_recent_retention_sec:
                    continue

                if self._dispatch(item):
                    self._timestamps.pop(item.name, None)
                    count += 1
            return count
        finally:
            self._fs_lock.release()

    def _dispatch(self, item: Path) -> bool:
        ext = item.suffix.lower()
        sub = ext.lstrip(".") if ext else "без_расширения"

        category = EXTRA_CATEGORY
        for cat_name, extensions in CATEGORIES.items():
            if ext in extensions:
                category = cat_name
                break

        target_dir = self.root / category / sub
        target_dir.mkdir(parents=True, exist_ok=True)

        dest = self._unique_path(target_dir, item.name)
        try:
            shutil.move(str(item), str(dest))
            self.total_sorted += 1
            CONFIG.sorter_total_sorted = self.total_sorted
            CONFIG.save()
            log.ok(f"[СОРТ] → {category}/{sub}/{dest.name}")
            bus.emit("file_sorted",
                     path=str(dest),
                     category=category,
                     sub=sub,
                     ext=ext)
            return True
        except Exception as e:
            log.error(f"[СОРТ] {item.name}: {e}")
            return False

    def _deep_subsort(self) -> int:
        if not self._fs_lock.acquire(blocking=False):
            return 0
        try:
            moved = 0
            for category in CATEGORY_NAMES:
                cat_dir = self.root / category
                if not cat_dir.exists():
                    continue
                for item in list(cat_dir.iterdir()):
                    if not item.is_file() or item.name.startswith("."):
                        continue
                    if item.name.lower() in IGNORED_FILES:
                        continue
                    if not self._is_ready(item):
                        continue

                    ext = item.suffix.lower()
                    sub = ext.lstrip(".") if ext else "без_расширения"
                    tdir = cat_dir / sub
                    tdir.mkdir(parents=True, exist_ok=True)
                    dest = self._unique_path(tdir, item.name)
                    try:
                        shutil.move(str(item), str(dest))
                        moved += 1
                        log.info(f"[СОРТ] [{category}] {item.name} → {sub}/")
                    except Exception as e:
                        log.error(f"[СОРТ] {item.name}: {e}")
            if moved > 0:
                log.ok(f"[СОРТ] Subsorts: {moved} шт.")
            else:
                log.sys("[СОРТ] Внутри категорий нечего разбирать.")
            return moved
        finally:
            self._fs_lock.release()

    def _find_duplicates(self, quarantine=False) -> tuple:
        log.sys("[ДУБЛИ] Сканирую Downloads по MD5...")
        q_dir = Path(QUARANTINE_FOLDER).resolve()
        # Буфер «Недавнее» лежит внутри «Загрузок», поэтому его надо
        # пропускать явно: без этого файл, который ждёт в буфере, считался
        # бы дубликатом своей же копии из категории и был бы удалён —
        # буфер опустел бы, а «дубликат» оказался бы тем самым файлом.
        r_dir = self.recent_dir.resolve()
        size_groups: dict = {}

        for f in self.root.rglob("*"):
            try:
                if not f.is_file():
                    continue
                resolved = f.resolve()
                if q_dir in resolved.parents or r_dir in resolved.parents:
                    continue
                if f.suffix.lower() in TEMP_EXTENSIONS:
                    continue
                if f.name.lower() in IGNORED_FILES:
                    continue
                size_groups.setdefault(f.stat().st_size, []).append(f)
            except Exception:
                continue

        def md5(p: Path) -> str:
            h = hashlib.md5()
            with open(p, "rb") as fh:
                for chunk in iter(lambda: fh.read(131072), b""):
                    h.update(chunk)
            return h.hexdigest()

        removed, freed = 0, 0
        for size, files in size_groups.items():
            if len(files) < 2:
                continue
            seen = {}
            for f in files:
                try:
                    h = md5(f)
                except Exception:
                    continue
                if h in seen:
                    orig = seen[h]
                    try:
                        f.unlink()
                        removed += 1
                        freed += size
                        log.info(f"[ДУБЛИ] «{f.name}» == «{orig.name}»")
                        bus.emit("duplicate_removed", path=str(f), freed=size)
                    except Exception as e:
                        log.error(f"[ДУБЛИ] {f.name}: {e}")
                else:
                    seen[h] = f

        if removed == 0:
            log.ok("[ДУБЛИ] Не найдено.")
        else:
            log.ok(f"[ДУБЛИ] Удалено {removed} шт., освобождено {round(freed/1024/1024, 2)} МБ")
        return removed, freed

    def _clean_temp(self) -> tuple:
        tmp = Path(tempfile.gettempdir())
        log.sys(f"[TEMP] Очистка {tmp}")
        deleted, freed = 0, 0
        for item in list(tmp.iterdir()):
            if "sentinel" in item.name.lower():
                continue
            try:
                if item.is_file():
                    sz = item.stat().st_size
                    item.unlink()
                    deleted += 1
                    freed += sz
                elif item.is_dir():
                    shutil.rmtree(item, ignore_errors=True)
                    deleted += 1
            except Exception:
                continue
        log.ok(f"[TEMP] Удалено {deleted} объектов, {round(freed/1024/1024, 2)} МБ")
        return deleted, freed

    def _remove_empty_dirs(self) -> int:
        protected = set(CATEGORY_NAMES) | {
            "Разное",
            Path(RECENT_FOLDER).name,
            Path(QUARANTINE_FOLDER).name,
        }
        removed = 0
        for dirpath, _, _ in os.walk(str(self.root), topdown=False):
            p = Path(dirpath)
            if p == self.root or p.name in protected:
                continue
            try:
                if not any(p.iterdir()):
                    p.rmdir()
                    removed += 1
                    log.info(f"[ПУСТО] Удалена {p.name}")
            except Exception:
                continue
        if removed == 0:
            log.ok("[ПУСТО] Пустых папок нет.")
        return removed

    @staticmethod
    def _is_ready(p: Path) -> bool:
        if p.suffix.lower() in TEMP_EXTENSIONS:
            return False
        try:
            with open(p, "ab"):
                pass
            return True
        except (PermissionError, OSError):
            return False

    @staticmethod
    def _unique_path(folder: Path, name: str) -> Path:
        target = folder / name
        if not target.exists():
            return target
        stem, suffix = Path(name).stem, Path(name).suffix
        i = 1
        while True:
            t = folder / f"{stem} ({i}){suffix}"
            if not t.exists():
                return t
            i += 1


sorter = Sorter()
