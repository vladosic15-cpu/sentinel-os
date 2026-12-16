"""
Проверка конфликтов горячих клавиш.

Одна и та же комбинация может оказаться назначенной сразу нескольким
источникам: глобальному хоткею затемнения и биндам плагинов. Тогда
одно нажатие срабатывает везде сразу — в случае HUD-оверлеев они
включаются одновременно и накладываются друг на друга.

Раньше конфликт обнаруживался только глазами: дефолты затемнения и
«Музыка HUD» оба были F9, и это никак не подсвечивалось.
"""
from typing import Dict, List, NamedTuple

from core.config import CONFIG
from core.logger import log


class HotkeyOwner(NamedTuple):
    """Кто занимает комбинацию."""
    source: str      # машинный идентификатор: "core:shade", "plugin:fps_overlay.py"
    label: str       # человекочитаемое название для сообщения
    combo: str       # нормализованная комбинация


# Ключи в состоянии плагина, которые являются горячими клавишами.
# Список нужен, чтобы не сканировать весь конфиг плагина: там лежат
# и обычные настройки вроде monitor_idx, которые клавишами не являются.
#
# ВАЖНО: «combo» есть только у FPS-оверлея. У «Музыка HUD» этот ключ
# остался от версии 2.2 — код его больше не читает (там только bind_*),
# но в старом конфиге он может лежать со значением F9. Считать его
# конфликтом нельзя: пользователя бы предупреждали о ключе, который
# ничего не делает.
PLUGIN_BIND_KEYS = (
    "combo",
    "bind_toggle_hud",
    "bind_play_pause",
    "bind_next_track",
    "bind_prev_track",
)

# Плагин -> список ключей, которые его код реально читает.
# Если плагина нет в таблице, берутся все PLUGIN_BIND_KEYS.
PLUGIN_ACTIVE_BIND_KEYS = {
    "fps_overlay.py": ("combo",),
    "now_playing_hud.py": (
        "bind_toggle_hud", "bind_play_pause",
        "bind_next_track", "bind_prev_track",
    ),
}

# Как называть бинды в сообщении о конфликте
BIND_LABELS = {
    "combo":            "переключение HUD",
    "bind_toggle_hud":  "показать/скрыть HUD",
    "bind_play_pause":  "пауза/продолжить",
    "bind_next_track":  "следующий трек",
    "bind_prev_track":  "предыдущий трек",
}


def normalize(combo: str) -> str:
    """Приводит комбинацию к сравнимому виду.

    «ctrl+z», «Ctrl + Z» и «CTRL+Z» — одна и та же комбинация,
    поэтому регистр и пробелы не должны влиять на сравнение.
    Порядок токенов намеренно НЕ сортируется: `CTRL+Z` и `Z+CTRL`
    технически одно и то же, но в интерфейсе не встречаются,
    а сортировка усложнила бы чтение сообщения.
    """
    if not combo:
        return ""
    parts = [p.strip().upper() for p in str(combo).split("+")]
    parts = [p for p in parts if p]
    return "+".join(parts)


def collect_owners() -> List[HotkeyOwner]:
    """Собирает все назначенные комбинации: ядро и все плагины.

    Плагины берутся из загрузчика. Для выключенных плагинов запись
    в конфиге всё равно остаётся, и её тоже надо учитывать: иначе
    пользователь назначит комбинацию выключенному плагину и получит
    конфликт при его включении.
    """
    owners: List[HotkeyOwner] = []

    # Глобальный хоткей затемнения
    shade = normalize(getattr(CONFIG, "hotkey_combo", ""))
    if shade:
        owners.append(HotkeyOwner("core:shade", "Затемнение мониторов", shade))

    # Плагины: и загруженные, и выключенные — по записям конфига
    for filename, state in (getattr(CONFIG, "plugins", {}) or {}).items():
        if not isinstance(state, dict):
            continue
        # Имя плагина: из кэша метаданных, иначе имя файла
        meta = state.get("meta") or {}
        plugin_name = meta.get("name") or filename
        # Только те ключи, которые код плагина читает на самом деле:
        # иначе мёртвые ключи от старых версий давали бы ложные конфликты.
        keys = PLUGIN_ACTIVE_BIND_KEYS.get(filename, PLUGIN_BIND_KEYS)
        for key in keys:
            combo = normalize(state.get(key, ""))
            if not combo:
                continue
            what = BIND_LABELS.get(key, key)
            owners.append(HotkeyOwner(
                source=f"plugin:{filename}:{key}",
                label=f"{plugin_name} — {what}",
                combo=combo,
            ))

    return owners


def find_conflicts(owners: List[HotkeyOwner] = None) -> Dict[str, List[HotkeyOwner]]:
    """Возвращает {комбинация: [кто её занимает]} только для конфликтов."""
    if owners is None:
        owners = collect_owners()
    by_combo: Dict[str, List[HotkeyOwner]] = {}
    for o in owners:
        by_combo.setdefault(o.combo, []).append(o)
    return {combo: who for combo, who in by_combo.items() if len(who) > 1}


def conflicts_for(combo: str, ignore_source: str = None) -> List[HotkeyOwner]:
    """Кто ещё занял эту комбинацию, кроме указанного источника.

    ignore_source — источник, который сейчас назначает комбинацию:
    без него только что сохранённый бинд конфликтовал бы сам с собой.
    """
    want = normalize(combo)
    if not want:
        return []
    out = []
    for o in collect_owners():
        if o.combo != want:
            continue
        if ignore_source is not None and o.source == ignore_source:
            continue
        out.append(o)
    return out


def describe_conflict(combo: str, owners: List[HotkeyOwner]) -> str:
    """Текст предупреждения для диалога."""
    names = "\n".join(f"  • {o.label}" for o in owners)
    return (
        f"Комбинация {normalize(combo)} уже назначена:\n{names}\n\n"
        "Одно нажатие будет срабатывать у всех сразу — для HUD-оверлеев "
        "это означает, что они включатся одновременно и наложатся.\n\n"
        "Всё равно назначить?"
    )


def log_conflicts():
    """Пишет найденные конфликты в лог при старте.

    Вызывается один раз после загрузки плагинов: так оставшиеся
    от старых версий пересечения видно в логе, а не только по симптомам.
    """
    conflicts = find_conflicts()
    if not conflicts:
        return
    for combo, owners in conflicts.items():
        names = ", ".join(o.label for o in owners)
        log.warn(f"[ХОТКЕЙ] Конфликт: {combo} занята ({names})")
