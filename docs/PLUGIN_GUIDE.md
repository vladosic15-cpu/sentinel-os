# Руководство по разработке плагинов для Sentinel OS

> **⚠️ ОБЯЗАТЕЛЬНЫЙ ПРОТОКОЛ ДЛЯ ИИ / НОВОГО ЧАТА:**
> 1. **Запрос файлов контекста:** Если для выполнения задачи тебе нужно увидеть текущую реализацию какого-либо модуля (`core/paths.py`, `core/config.py`, `core/hotkeys.py`, `plugins/base.py`, `plugins/loader.py`, `ui/pages/plugins_page.py` или существующий плагин) — **не выдумывай несуществующие методы и константы**, а сразу попроси пользователя скинуть нужные ему файлы перед началом работы.
> 2. **Сначала вопросы — потом код:** Когда пользователь просит создать новый плагин, **ЗАПРЕЩЕНО сразу писать код**. Сначала задай **4–6 конкретных наводящих вопросов** о функционале будущего плагина:
>    - **Интерфейс и отображение:** Нужна ли отдельная вкладка в сайдбаре (`HAS_PAGE`), карточка на странице «Обзор» (`HAS_DASHBOARD`) или плавающий HUD-оверлей поверх окон/игр?
>    - **Управление и триггеры:** Как плагин запускается и управляется — автоматически, по глобальному бинду клавиш/кнопок мыши (`MOUSE3/4/5`, `F1–F12`, `CTRL/SHIFT/ALT`), по таймеру или по событию шины `bus`?
>    - **Настройки пользователя:** Какие параметры вынести на страницу плагина (выбор монитора, угол экрана, прозрачность, цвет подсветки, режим пропуска кликов в играх, пороги срабатывания, пути)?
>    - **Логика и реакции:** Что именно должно происходить при срабатывании или ошибках (уведомление в трей, запись в лог терминала, запуск скрипта, изменение состояния)?
> 3. **Формат выдачи:** После получения ответов выдавай **только полные, готовые к замене файлы целиком** (в кодировке UTF-8, без сокращений, обрывков и лишнего экранирования кавычек). Язык интерфейса — **русский**, без лишних англицизмов.

---

## Быстрый старт — минимальный плагин

### Где лежат плагины: два разных места

В проекте есть три папки, и путать их нельзя — от места зависит,
попадёт ли плагин в установщик.

| Папка | Назначение | Попадает в exe? |
|---|---|---|
| `plugins/` | Каркас системы (`base.py`, `loader.py`) и примеры для разработчика | **Да** |
| `optional_plugins/` | Готовые плагины для пользователя: FPS Оверлей, Музыка HUD, Трекер сессий | **Да, файлами** |
| `%APPDATA%\SentinelOS\plugins` | Всё, что поставил пользователь | Нет (это его данные) |

**Правило:** если плагин нужен не каждому или тянет тяжёлую библиотеку —
его место в `optional_plugins/`. Файлы оттуда едут в поставку отдельными
данными (`datas` в `build/sentinel.spec`), а пользователь ставит нужный
со страницы «Плагины» кнопкой **🧩 Дополнительные** — в репозиторий
за файлами ходить не нужно.

Механика установки: `ui/widgets/plugin_catalog_dialog.py` копирует файл
в пользовательскую папку и зовёт `plugin_loader.load_one()`. Плагину
не нужно ничего знать про это — он обычный `.py`.

Автопроверка (`tests/check.py`, раздел 6) падает в двух случаях: файл
из `optional_plugins/` оказался в `plugins/` (тогда он уедет в архив
с кодом приложения) или из спецификации сборки пропали файлы
дополнительных плагинов (тогда они не доедут до пользователя).

---

### Создание

1. Создай файл в `optional_plugins/my_plugin.py` (имя не должно
   начинаться с `_` и содержать `_old`, `_bak`, `copy`).
   Для собственного использования — можно сразу через кнопку
   **«📥 Загрузить плагин»** на вкладке «Плагины».
2. Базовый шаблон:

~~~python
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel
from plugins.base import SentinelPlugin


class MyPlugin(SentinelPlugin):
    NAME = "Мой плагин"
    VERSION = "1.0"
    AUTHOR = "Operator"
    DESCRIPTION = "Краткое описание плагина"
    ICON = "✨"
    HAS_PAGE = True
    HOT_RELOAD = True

    def get_page_widget(self, parent):
        lbl = QLabel("Привет, Operator!")
        lbl.setAlignment(Qt.AlignCenter)
        return lbl
~~~

3. При `HOT_RELOAD = True` плагин автоматически перезагружается при сохранении файла без генерации `__pycache__`.

---

## Метаданные (классовые атрибуты `SentinelPlugin`)

| Атрибут | Тип | По умолч. | Назначение |
|---|---|---|---|
| `NAME` | `str` | `"Unnamed plugin"` | Уникальное имя в интерфейсе (дубликаты с тем же `NAME` блокируются загрузчиком) |
| `VERSION` | `str` | `"1.0"` | Версия модуля |
| `AUTHOR` | `str` | `"Operator"` | Автор |
| `DESCRIPTION` | `str` | `""` | Описание для карточки на вкладке «Плагины» |
| `ICON` | `str` | `"🧩"` | Emoji-иконка для меню и заголовка |
| `HAS_PAGE` | `bool` | `False` | Добавить отдельную страницу в боковое меню (`Sidebar`) |
| `HAS_DASHBOARD` | `bool` | `False` | Добавить компактную карточку на страницу «Обзор» |
| `HAS_SETTINGS` | `bool` | `False` | Кнопка **⚙ Настройки** в карточке плагина (нужен `get_settings_widget`) |
| `HOT_RELOAD` | `bool` | `False` | Автоматическая перезагрузка при изменении `.py` файла |
| `DEPENDENCIES` | `list[str]` | `[]` | Список pip-зависимостей. Загрузчик проверит их **до** `on_load` и покажет, чего не хватает, вместо невнятного `ImportError` внутри плагина |
| `LISTENS_EVENTS` | `list[str]` | `[]` | Список событий шины `bus`, на которые подписывается плагин |

---

## Методы жизненного цикла и UI

~~~python
def on_load(self, app):
    """Вызывается при загрузке плагина. app — экземпляр MainWindow."""
    pass

def on_unload(self):
    """Вызывается при выключении, Hot-Reload или экстренном выходе.
    Обязательно останавливай фоновые потоки (threading.Event().set()),
    отключай Qt-сигналы, скрывай и удаляй все плавающие HUD-окна
    (.hide(), .close(), .deleteLater())."""
    pass

def on_tick(self):
    """Вызывается раз в секунду в главном потоке. Не выполнять долгие операции!"""
    pass

def on_event(self, name: str, data: dict):
    """Вызывается при наступлении любого события из LISTENS_EVENTS."""
    pass

def get_page_widget(self, parent) -> QWidget | None:
    """Возвращает виджет страницы плагина для бокового меню (если HAS_PAGE = True)."""

def get_dashboard_widget(self, parent) -> QWidget | None:
    """Возвращает виджет карточки для главного экрана «Обзор» (высота ≤ 100px)."""

def get_settings_widget(self, parent) -> QWidget | None:
    """Возвращает панель настроек для окна «⚙ Настройки» (если HAS_SETTINGS)."""

def apply_theme(self, theme: dict):
    """Вызывается при смене темы. Нужен виджетам с QPainter."""
    pass
~~~

### Настройки плагина (`HAS_SETTINGS` + `get_settings_widget`)

Окно настроек открывается кнопкой **⚙ Настройки** в карточке плагина
на странице «Плагины» — это отдельное модальное окно с рамкой темы,
шапкой и кнопкой «Готово».

#### ❗ Главное правило: настройки живут в ОДНОМ месте

**Параметр настраивается либо на странице плагина, либо в окне `⚙` —
но не в обоих сразу.** Это правило проекта, а не пожелание.

Почему оно появилось: у «Музыка HUD» настройки были и на странице,
и в окне одновременно. Получались **два независимых набора контролов,
пишущих в один конфиг**:

- меняешь значение в окне — на странице осталось старое (и наоборот);
- расхождение видно глазами, но непонятно, какое значение настоящее;
- проверка конфликтов клавиш работает только в окне — на странице
  предупредить негде, потому что виджет не знает о своём окне.

#### Как делить (делай как в `fps_overlay.py` и `now_playing_hud.py`)

| Что | Где живёт | Примеры |
|---|---|---|
| **Параметры** | Окно `⚙ Настройки` | клавиша, угол, размер, цвет, бинды |
| **Статус** | Страница плагина | «сейчас играет: …», «оверлей: ВКЛ» |
| **Действия сейчас** | Страница плагина | «Переключить HUD», «Обновить поток», ⏮ ⏯ ⏭ |

Формулировка для себя: **страница — для действий и наблюдения,
окно — для параметров.**

Если настроек мало (1–2) и они меняются постоянно, допустимо оставить
их на странице, а окно не делать вообще (`HAS_SETTINGS = False`).
Но если параметр есть и там, и там — это баг.

#### Пример

~~~python
class MyPlugin(SentinelPlugin):
    HAS_PAGE = True
    HAS_SETTINGS = True

    # ── Страница: только статус и действия ────────────────────────────
    def get_page_widget(self, parent):
        page = QWidget(parent)
        v = QVBoxLayout(page)

        self._status_lbl = QLabel("Статус: выключено")
        self._status_lbl.setObjectName("CardTitle")
        v.addWidget(self._status_lbl)

        btn = QPushButton("Переключить сейчас")
        btn.setObjectName("AccentBtn")
        btn.clicked.connect(self._toggle_now)
        v.addWidget(btn)

        hint = QLabel("Параметры — в кнопке «⚙ Настройки» на странице «Плагины».")
        hint.setObjectName("CardHint")
        hint.setWordWrap(True)
        v.addWidget(hint)
        return page

    # ── Окно: ВСЕ параметры ─────────────────────────────────────────
    def get_settings_widget(self, parent):
        box = QWidget(parent)
        v = QVBoxLayout(box)

        chk = QCheckBox("Включить что-нибудь")
        chk.setChecked(bool(self._state().get("my_flag", True)))
        chk.toggled.connect(self._on_flag)
        v.addWidget(chk)
        return box

    def _on_flag(self, value: bool):
        self._state()["my_flag"] = bool(value)
        CONFIG.save()          # сохранять надо самому
        self._apply_now()      # и применять сразу, без перезагрузки
~~~

#### Остальные правила

- **Плагин сам сохраняет настройки** (`CONFIG.plugin_state("файл.py")` +
  `CONFIG.save()`) и сам применяет их — окно только показывает виджет.
- **Окно само пересобирается при каждом открытии** — виджет создаётся заново,
  хранить ссылки на контролы между открытиями нельзя.
- **Тема применяется дважды**: окно вызывает `apply_theme` и у виджета,
  и у самого плагина. Второе нужно, если настройки содержат кнопки, рисующие
  себя инлайном (как `_ComboCaptureBtn` в FPS и Музыке HUD).
- **Цвета — из темы.** Если задаёшь цвет через `setStyleSheet`, не пиши hex
  напрямую: на светлой теме (`light-day`) жёстко прописанный светлый текст
  становится невидимым. Используй `objectName` (`PageTitle`, `CardTitle`,
  `CardHint`, `SectionTitle`) — QSS покрасит сам.
- Если вернуть `None` или не переопределить метод, кнопки настроек не будет —
  даже при `HAS_SETTINGS = True`. Проверяется именно переопределение метода,
  без пробного вызова.
- У **выключенного** плагина объекта в памяти нет, поэтому кнопка настроек
  у него не показывается вообще.
- **Горячие клавиши проверяются на конфликт**: перед сохранением бинда зови
  `confirm_hotkey_assignment` из `ui.widgets.plugin_settings_dialog`. Без неё
  два плагина молча займут одну клавишу, и одно нажатие включит оба HUD
  сразу — они наложатся.

~~~

---

## Шина событий (`core.event_bus.bus`)

Подписка через `LISTENS_EVENTS = [...]` в классе плагина (загрузчик сам регистрирует и снимает подписки через `bus.on` / `bus.off`), либо вручную:

~~~python
from core.event_bus import bus

bus.emit("my_custom_event", foo=1, bar="hello")
bus.on("my_custom_event", lambda d: print(d["foo"], d["bar"]))
~~~

### Стандартные события ядра

| Событие | Словарь `data` | Источник |
|---|---|---|
| `telemetry_update` | `cpu` (`float`, %), `ram` (`float`, %) | `MainWindow` (раз в 0.8 сек) |
| `sensors_update` | `snapshot` (`SensorsSnapshot`: `gpu_temp`, `gpu_load`, `gpu_temp_ready`, `gpu_load_ready` — см. ниже) | `MainWindow` (раз в 2 сек) |
| `file_sorted` | `path`, `category`, `sub`, `ext` | `core.sorter` |
| `file_buffered` | `path` | `core.sorter` |
| `duplicate_removed` | `path`, `freed` (байт) | `core.sorter` |
| `sorter_toggled` | `enabled` (`bool`) | UI / Трей |
| `shade_module_toggled` | `enabled` (`bool`) | UI / Трей |
| `shade_toggle_requested` | — | Трей / Хоткей |
| `plugin_loaded` | `filename`, `name` | `plugins.loader` |
| `plugin_unloaded` | `filename`, `name` | `plugins.loader` |

Состояние датчиков в `SensorsSnapshot` (важно для панелей, которые
показывают железо): `gpu_temp` — температура видеокарты или `None`,
`gpu_load` — её загрузка в процентах или `None`, а флаги
`gpu_temp_ready` / `gpu_load_ready` отвечают на другой вопрос: есть ли
такой датчик на машине вообще. Разница существенная. Температуру
видеокарты отдаёт только драйвер NVIDIA, а значение может пропасть
на один замер — например, пока пересобирается набор счётчиков
производительности. Прятать строку из-за этого не нужно: достаточно
оставить последнее известное число. А вот строку без датчика лучше
не показывать совсем — прочерк читается как поломка программы, а не как
«здесь такого датчика не бывает». Температуры процессора в снимке нет:
на Windows её нельзя получить без драйвера уровня ядра и прав
администратора. Пример разбора — `ui/pages/dashboard.py`.

---

## Конфигурация плагина (`core.config.CONFIG`)

Чтобы настройки всегда читались и сохранялись без рассинхронизации с интерфейсом, используй helper-метод `_cfg()`:

~~~python
from core.config import CONFIG

class MyPlugin(SentinelPlugin):
    @staticmethod
    def _cfg() -> dict:
        return CONFIG.plugin_state("my_plugin.py")

    def save_setting(self, key: str, value):
        st = self._cfg()
        st[key] = value
        CONFIG.save()
~~~

---

## Доступные модули ядра (`core/`)

* **`core.logger.log`**: `log.info(...)`, `log.ok(...)` (зелёный), `log.warn(...)` (жёлтый), `log.error(...)` (красный), `log.sys(...)` (голубой). Выводятся в терминал UI и `%APPDATA%\SentinelOS\sentinel.log`.
* **`core.monitors`**:
  * `get_all_monitors() -> list[dict]` — список всех подключённых экранов (`x`, `y`, `w`, `h`).
  * `get_monitor_at_cursor(monitors) -> int` — индекс экрана, на котором находится курсор.
* **`core.hotkeys`**:
  * `VK_MAP` и `_is_vk_down(vk_code)` — опрос нажатий клавиш (`F1–F12`, `CTRL`, `SHIFT`, `ALT`, буквы/цифры) и кнопок мыши (`MOUSE3 = 0x04`, `MOUSE4 = 0x05`, `MOUSE5 = 0x06`) в фоновом потоке поверх игр и окон.
* **`core.paths`**:
  * `ROOT` — корень проекта
  * `ASSETS_DIR` (`assets/`), `ICON_FILE` (`assets/sentinel.ico`)
  * `TOOLS_DIR` (`tools/`)
  * `APP_DATA` (`%APPDATA%\SentinelOS`), `CONFIG_FILE`, `LOG_FILE`
  * `QUARANTINE_DIR` (`QUARANTINE_FOLDER`), `RECENT_DIR` (`RECENT_FOLDER`), `DOWNLOADS`

---

## ⚠️ Потоки, HUD-оверлеи и защита от `Internal C++ object already deleted`

1. **Из фона в UI — только через `Signal`:** Прямой вызов `QWidget.setText()` или `show()` из `threading.Thread` приводит к мгновенному падению Qt.
2. **Проверка валидности виджетов (`shiboken6.isValid`):** При `HOT_RELOAD = True` Qt может удалить C++-виджет, пока Python-ссылка ещё жива. Всегда проверяй виджеты и очищай ссылки по сигналу `destroyed`:

~~~python
from PySide6.QtCore import Signal, QObject
from shiboken6 import isValid
from plugins.base import SentinelPlugin


class _Signals(QObject):
    data_ready = Signal(str)


class MyPlugin(SentinelPlugin):
    NAME = "Мой плагин"
    HAS_PAGE = True
    HOT_RELOAD = True

    def __init__(self):
        self._sig = _Signals()
        self._label = None

    def on_load(self, app):
        self._sig.data_ready.connect(self._on_data)

    def on_unload(self):
        try:
            self._sig.data_ready.disconnect()
        except Exception:
            pass
        self._label = None

    def get_page_widget(self, parent):
        from PySide6.QtWidgets import QLabel
        self._label = QLabel("Ожидание...")
        self._label.destroyed.connect(lambda: setattr(self, "_label", None))
        return self._label

    def _on_data(self, text: str):
        if self._label is not None:
            if isValid(self._label):
                self._label.setText(text)
            else:
                self._label = None
~~~

3. **Плавающие HUD-оверлеи поверх игр:**
   * Создаются как независимый `QWidget(None)` с флагами `Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.NoDropShadowWindowHint` и атрибутами `Qt.WA_TranslucentBackground`, `Qt.WA_ShowWithoutActivating`.
   * Для режима пропуска кликов мыши («режим призрака» поверх игр) добавляются `Qt.WindowTransparentForInput` и `Qt.WA_TransparentForMouseEvents`.
   * В `on_unload()` обязательно вызывать `self._hud.hide()`, `self._hud.close()`, `self._hud.deleteLater()` и `self._hud = None`.

---

## Управление плагинами в UI

На вкладке **«Плагины»** (`ui/pages/plugins_page.py`):
* Список плагинов автоматически обновляется при каждом открытии вкладки (`showEvent`).
* **«📥 Загрузить плагин»** — открывает Проводник, копирует выбранный `.py` в `plugins/`, активирует его и добавляет в боковое меню.
* **«✕ Удалить»** — выгружает плагин, убирает вкладку из меню, удаляет файл с диска и чистит запись в `CONFIG.plugins`.
* **«🧹 Очистить кэш»** — удаляет случайные `__pycache__` / `.pyc`, дубликаты (`plugins*.py`, `*_old.py`, `*_bak.py`, `*copy*.py`), мёртвые ключи в конфиге и вызывает `gc.collect()`.