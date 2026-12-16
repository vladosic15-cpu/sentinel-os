"""
Загрузчик плагинов Sentinel OS.
Сканирует plugins/ и plugins/builtin/, управляет жизненным циклом,
горячей перезагрузкой (HOT_RELOAD), подпиской на шину bus и защитой от дубликатов.
"""
import gc
import importlib.util
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from core.config import CONFIG
from core.event_bus import bus
from core.logger import log
from core.paths import IS_FROZEN, ROOT, builtin_plugins_dir, plugins_dir
from plugins.base import SentinelPlugin

# Не засорять папку плагинов файлами __pycache__ / .pyc
sys.dont_write_bytecode = True


@dataclass
class LoadedPlugin:
    filename: str
    filepath: Path
    plugin: Optional[SentinelPlugin] = None
    mtime: float = 0.0
    error: Optional[str] = None
    subscriptions: List[Tuple[str, Callable]] = field(default_factory=list)
    # Пакеты, которых не хватило плагину. Хранится отдельно от error,
    # чтобы UI мог показать не только общую строку ошибки, но и что
    # именно нужно этому плагину (см. _missing_message).
    missing_deps: List[str] = field(default_factory=list)


def _missing_dependencies(names) -> List[str]:
    """Возвращает список пакетов из DEPENDENCIES, которых нет в системе.

    Проверка идёт через importlib.util.find_spec — без импорта самого
    пакета. Импортировать нельзя: тяжёлые модули (winrt, torch) при
    проверке грузились бы в память и замедляли старт.

    Имена сопоставляются с модулями по упрощённому правилу: дефисы
    превращаются в подчёркивания, а часть «>=1.2» отбрасывается.
    """
    missing: List[str] = []
    for raw in names or []:
        if not raw or not isinstance(raw, str):
            continue
        spec_name = raw.strip()
        # Отбрасываем версию: "psutil>=5.9" -> "psutil"
        for sep in ("==", ">=", "<=", "!=", ">", "<", "["):
            if sep in spec_name:
                spec_name = spec_name.split(sep, 1)[0]
        spec_name = spec_name.strip().replace("-", "_")
        if not spec_name:
            continue
        try:
            found = importlib.util.find_spec(spec_name) is not None
        except (ImportError, ValueError, ModuleNotFoundError):
            found = False
        if not found:
            missing.append(raw.strip())
    return missing


def _missing_message(missing: List[str]) -> str:
    """Что сказать про нехватку пакетов — зависит от того, как запущено.

    Из исходников совет «поставьте pip install» работает. В собранной
    программе — нет: интерпретатор и библиотеки лежат внутри exe,
    дописать туда пакет нельзя. Раньше текст был один на оба случая,
    и пользователь получал совет, который невозможно выполнить.
    """
    names = ", ".join(missing)
    if IS_FROZEN:
        return (f"не хватает пакетов: {names} — в собранной версии их "
                "добавить нельзя: нужна сборка с этими библиотеками "
                "или запуск из исходников")
    return (f"не хватает пакетов: {names} — установите: "
            "pip install " + " ".join(missing))


class PluginLoader:
    def __init__(self):
        self.plugins: Dict[str, LoadedPlugin] = {}
        self._app = None

    def active_plugins(self) -> List[LoadedPlugin]:
        return [
            lp for lp in self.plugins.values()
            if lp.plugin is not None and lp.error is None
        ]

    def load_all(self, app):
        self._app = app

        # Два источника плагинов:
        #   builtin — идут в комплекте, лежат рядом с программой;
        #   user    — поставлены пользователем через «📥 Загрузить плагин»,
        #             живут в %APPDATA%\SentinelOS\plugins.
        # Порядок важен: пользовательский плагин с тем же именем файла
        # загрузится позже и переопределит вшитый.
        builtin_root = builtin_plugins_dir()
        user_root = plugins_dir()

        candidates: List[Path] = []
        for base in (builtin_root, user_root):
            if not base:
                continue
            base = Path(base)
            builtin_dir = base / "builtin"
            if builtin_dir.exists():
                candidates.extend(sorted(builtin_dir.glob("*.py")))
            if base.exists():
                candidates.extend(sorted(base.glob("*.py")))

        skip = {"__init__.py", "base.py", "loader.py"}
        seen: set = set()
        for path in candidates:
            if path.name in skip or path.name.startswith("_"):
                continue
            if path.name in seen:
                # Одноимённый плагин уже взят из вшитой папки
                log.warn(f"[ПЛАГИНЫ] {path.name}: пропущен дубликат по имени файла")
                continue
            seen.add(path.name)
            self.load_one(path, app)

    def load_one(self, path: Path, app=None):
        if app is not None:
            self._app = app

        fname = path.name
        state = CONFIG.plugin_state(fname)
        if not state.get("enabled", True):
            # Плагин выключен: держим запись-заглушку, чтобы строка
            # оставалась в списке и её можно было включить обратно.
            self.unload_one(fname, keep_record=True)
            if fname not in self.plugins:
                self.plugins[fname] = LoadedPlugin(
                    filename=fname, filepath=path, mtime=path.stat().st_mtime
                )
            return

        # Если уже загружен — сначала корректно выгружаем старую версию
        if fname in self.plugins and self.plugins[fname].plugin is not None:
            self.unload_one(fname)

        try:
            mtime = path.stat().st_mtime
            mod_name = f"sentinel_plugin_{path.stem}_{int(mtime * 1000)}"
            spec = importlib.util.spec_from_file_location(mod_name, str(path))
            if spec is None or spec.loader is None:
                raise RuntimeError("Не удалось создать spec модуля")

            module = importlib.util.module_from_spec(spec)
            sys.modules[mod_name] = module
            spec.loader.exec_module(module)

            plugin_cls = None
            for obj in vars(module).values():
                if (
                    isinstance(obj, type)
                    and issubclass(obj, SentinelPlugin)
                    and obj is not SentinelPlugin
                ):
                    plugin_cls = obj
                    break

            if plugin_cls is None:
                raise RuntimeError("Класс наследник SentinelPlugin не найден")

            instance = plugin_cls()

            # Проверка зависимостей ДО on_load: без неё плагин падал
            # внутри on_load с невнятным ImportError, и в списке
            # плагинов появлялась просто «on_load failed».
            missing = _missing_dependencies(getattr(instance, "DEPENDENCIES", []))
            if missing:
                raise RuntimeError(_missing_message(missing))

            # Защита от запуска дубликатов с одинаковым NAME
            existing_names = {
                lp.plugin.NAME for lp in self.active_plugins() if lp.filename != fname
            }
            if instance.NAME in existing_names:
                log.warn(f"[ПЛАГИНЫ] Пропущен дубликат «{instance.NAME}» из {fname}")
                self.plugins[fname] = LoadedPlugin(
                    filename=fname,
                    filepath=path,
                    mtime=mtime,
                    error=f"Дубликат активного плагина «{instance.NAME}»",
                )
                return

            instance.on_load(self._app)

            # Тема передаётся сразу после on_load, а не только при смене
            # темы: при Hot-Reload плагин создаётся заново и без этого
            # оставался в дефолтной палитре, пока пользователь не
            # переключит тему вручную.
            self._apply_theme_to_plugin(instance)

            # Подписываем плагин на события через штатный bus.on(...)
            subs: List[Tuple[str, Callable]] = []
            for ev_name in getattr(instance, "LISTENS_EVENTS", []) or []:
                def _make_handler(inst, ev, fn):
                    def _handler(data):
                        try:
                            inst.on_event(ev, data if isinstance(data, dict) else {})
                        except Exception as err:
                            log.warn(f"[ПЛАГИНЫ] {fn} on_event({ev}): {err}")
                    return _handler

                cb = _make_handler(instance, ev_name, fname)
                bus.on(ev_name, cb)
                subs.append((ev_name, cb))

            self.plugins[fname] = LoadedPlugin(
                filename=fname,
                filepath=path,
                plugin=instance,
                mtime=mtime,
                error=None,
                subscriptions=subs,
            )
            # Кэшируем имя/иконку/описание: при выключении плагина
            # объекта в памяти уже не будет, а карточка должна
            # показывать нормальное название, а не имя файла.
            CONFIG.cache_plugin_meta(fname, instance)
            bus.emit("plugin_loaded", filename=fname, name=instance.NAME)
            log.ok(f"[ПЛАГИНЫ] Загружен: {instance.NAME} ({fname})")

        except Exception as e:
            err_msg = f"on_load failed: {e}"
            log.error(f"[ПЛАГИНЫ] {fname}: {err_msg}")
            # Дублируем в notifications-часть лога отдельным вызовом:
            # без строки с именем пакета в логе причину было не найти
            # по общему сообщению «on_load failed».
            if isinstance(e, RuntimeError) and "не хватает пакетов" in str(e):
                log.warn(f"[ПЛАГИНЫ] {fname}: {e}")
            self.plugins[fname] = LoadedPlugin(
                filename=fname,
                filepath=path,
                plugin=None,
                mtime=path.stat().st_mtime if path.exists() else 0.0,
                error=err_msg,
            )

    def _apply_theme_to_plugin(self, instance):
        """Отдаёт плагину текущую тему.

        Тема берётся не из импорта напрямую, а из приложения: только
        MainWindow знает, какая палитра действует прямо сейчас.
        Если приложения нет (тесты, загрузка без UI) — молча выходим.
        """
        fn = getattr(instance, "apply_theme", None)
        theme = getattr(self._app, "theme", None) if self._app is not None else None
        if fn is None or not theme:
            return
        try:
            fn(theme)
        except Exception as e:
            log.warn(f"[ТЕМА] {getattr(instance, 'NAME', '?')}: {e}")

    def unload_one(self, filename: str, keep_record: bool = False):
        """Выгружает плагин.

        keep_record=True — оставить запись в списке (плагин выключен
        галочкой, а не удалён): строка не должна исчезать из UI,
        иначе вернуть его без перезапуска невозможно.
        """
        lp = self.plugins.pop(filename, None)
        if lp is None:
            return

        # Отписываем плагин от шины bus
        for ev_name, cb in lp.subscriptions:
            try:
                bus.off(ev_name, cb)
            except Exception:
                pass
        lp.subscriptions.clear()

        name = getattr(lp.plugin, "NAME", filename) if lp.plugin is not None else filename
        if lp.plugin is not None:
            try:
                lp.plugin.on_unload()
            except Exception as e:
                log.warn(f"[ПЛАГИНЫ] Ошибка при выгрузке {filename}: {e}")
            lp.plugin = None
            bus.emit("plugin_unloaded", filename=filename, name=name)

        if keep_record:
            # Возвращаем запись-заглушку: файл на месте, но не загружен
            lp.mtime = lp.filepath.stat().st_mtime if lp.filepath.exists() else lp.mtime
            self.plugins[filename] = lp

        gc.collect()

    def unload_all(self):
        for fname in list(self.plugins.keys()):
            self.unload_one(fname)
        gc.collect()

    def check_hot_reload(self, app=None):
        if app is not None:
            self._app = app
        for fname, lp in list(self.plugins.items()):
            if not lp.filepath.exists():
                self.unload_one(fname)
                continue
            if not self._wants_hot_reload(lp):
                continue
            try:
                cur_mtime = lp.filepath.stat().st_mtime
                if cur_mtime > lp.mtime + 0.05:
                    log.sys(f"[ПЛАГИНЫ] Hot-Reload: {fname}")
                    self.load_one(lp.filepath, self._app)
            except Exception:
                pass

    @staticmethod
    def _wants_hot_reload(lp: LoadedPlugin) -> bool:
        """Стоит ли перезагружать файл при изменении.

        Для загруженного плагина смотрим его собственный флаг.
        Для выключенного или упавшего объекта в памяти нет, поэтому
        читаем файл и ищем HOT_RELOAD = True в тексте: без этого
        правка выключенного плагина не подхватывалась до перезапуска.
        """
        if lp.plugin is not None:
            return bool(getattr(lp.plugin, "HOT_RELOAD", False))
        if lp.error is not None:
            return False
        try:
            src = lp.filepath.read_text(encoding="utf-8-sig", errors="replace")
        except Exception:
            return False
        # Быстрая проверка без регулярных выражений: строка объявления
        # должна присутствовать в файле целиком.
        return "HOT_RELOAD" in src and "True" in src


plugin_loader = PluginLoader()