; ============================================================================
;  Sentinel OS v1.0 — скрипт установщика для Inno Setup 6
; ============================================================================
;  Сборка:  iscc /DSourceDir="..\dist\SentinelOS" build\installer.iss
;  Результат: dist\installer\SentinelOS_Setup_1.0.exe
;
;  Что делает установщик:
;    1. Спрашивает папку установки (по умолчанию — Program Files).
;    2. Копирует туда SentinelOS.exe и папку _internal целиком —
;       вместе с Python, PySide6 и остальными библиотеками.
;    3. Ставит ярлыки в меню «Пуск» (всегда) и на рабочий стол (по галочке).
;    4. По желанию прописывает автозапуск при входе в Windows.
;    5. Показывает галочку «Запустить Sentinel OS» в конце установки.
;
;  Чего установщик НЕ делает (и почему):
;    • не проверяет и не ставит Python — он больше не нужен:
;      интерпретатор и все библиотеки вшиты в exe;
;    • не скачивает ничего из интернета — установка работает офлайн;
;    • не ставит никаких драйверов и сторонних программ: температура
;      видеокарты берётся у самого драйвера NVIDIA, нагрузка — из счётчиков
;      производительности Windows, и прав администратора для этого
;      не нужно (см. core/sensors.py);
;    • не кладёт рядом с exe ни одного .py-файла программы: код лежит
;      внутри exe байткодом, поэтому открыть и отредактировать его
;      «как текст» нельзя.
;
;  Текстовыми рядом с программой остаются только:
;    • README.txt — инструкция;
;    • _internal\sentinel_app\plugins\builtin\*.py — примеры плагинов:
;      их смысл в том, чтобы человек взял файл за образец.
; ============================================================================

#define MyAppName "Sentinel OS"
#define MyAppVersion "1.0"
#define MyAppPublisher "Sentinel OS"
#define MyAppExeName "SentinelOS.exe"
#define MyAppId "{{8F3C1A24-7B5E-4D91-9C2A-6E4F0B7D3A58}"
; Имя мьютекса программы — по нему установщик и удалялка закрывают
; работающую копию (см. AppMutex ниже). Должно совпадать с MUTEX_NAME
; в core/instance.py.
#define MyAppMutex "SentinelOS.CommandCenter"

; Папка с собранным приложением. Можно переопределить ключом /DSourceDir=...
#ifndef SourceDir
  #define SourceDir "..\dist\SentinelOS"
#endif

[Setup]
AppId={#MyAppId}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
VersionInfoVersion={#MyAppVersion}.0.0
VersionInfoProductName={#MyAppName}
VersionInfoProductVersion={#MyAppVersion}

; Куда ставим по умолчанию. Пользователь может изменить на шаге выбора папки.
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=no
AllowNoIcons=yes

; Привилегии: установка в Program Files требует прав администратора.
PrivilegesRequired=admin
PrivilegesRequiredOverridesAllowed=dialog

; ── Закрытие работающей копии ────────────────────────────────────
; Программа сворачивается в трей, а не завершается, и живёт там до
; «Экстренного выхода». Из-за этого установка поверх работающей копии
; не могла заменить занятые файлы, а удаление оставляло в папке
; _internal вместе с exe — и человек видел, что «программа не
; удалилась», хотя иконка в трее продолжала висеть.
;
; AppMutex — имя мьютекса, который создаёт сама программа
; (MUTEX_NAME в core/instance.py; совпадение проверяет tests/check.py).
; Этот мьютекс проверяют и установщик, и удалялка при запуске: если
; программа работает, пользователь получит требование закрыть её.
; CloseApplications=force — второй рубеж: занятые файлы установщик
; закрывает сам, средствами Restart Manager Windows, не спрашивая.
; RestartApplications=no — после установки программу не поднимать:
; она сворачивается в трей и своё окно показывает сама.
AppMutex={#MyAppMutex}
CloseApplications=force
RestartApplications=no

OutputDir=..\dist\installer
OutputBaseFilename=SentinelOS_Setup_{#MyAppVersion}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
SetupIconFile=..\assets\sentinel.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName} {#MyAppVersion}

; Приложение 64-битное: PyInstaller собрал сборку под x64.
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

; Минимальная версия Windows — 10.
MinVersion=10.0

[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
; Ярлык на рабочем столе — включён по умолчанию (просьба пользователя).
;
; Флаг checkedonce НЕ ставим. С ним при обновлении поверх старой версии
; галочка не появлялась бы заново, если пользователь снял её при первой
; установке, — ярлык терялся бы молча. unchecked нужен только для
; автозапуска: это личное решение пользователя.
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; \
      GroupDescription: "{cm:AdditionalIcons}"
; Автозапуск — выключен по умолчанию.
Name: "autostart"; Description: "Запускать {#MyAppName} при входе в Windows (в трей)"; \
      GroupDescription: "Автозапуск:"; Flags: unchecked

[InstallDelete]
; ── Очистка при обновлении ───────────────────────────────────────────
; Inno Setup при установке поверх старой версии НЕ удаляет файлы,
; которых нет в новой. Если в 1.0 был плагин abc.py, а в 1.1 его убрали,
; файл останется в _internal\sentinel_app\plugins и продолжит грузиться —
; приложение будет работать со старым кодом и падать на исчезнувших
; импортах.
;
; Поэтому папку с данными приложения сносим целиком перед копированием.
; При этом НЕ трогаем то, что пользователь мог положить рядом
; с программой сам, и не касаемся %APPDATA%.
;
; ВАЖНО: этот блок выполняется ДО [Files], поэтому данные, которые
; пользователь создал в папке установки, будут потеряны. Сейчас
; приложение пишет всё в %APPDATA%\SentinelOS, так что это безопасно.
; Если когда-нибудь приложение начнёт писать что-то рядом с exe —
; эту строку нужно пересмотреть.
;
; Заодно это чистит исходники прежних версий: до 1.0 в sentinel_app
; лежали .py-файлы программы.
Type: filesandordirs; Name: "{app}\_internal\sentinel_app"
; Старый exe заменяем принудительно (обычно это делает сам установщик,
; но при частично удалённом процессе файл мог остаться заблокированным).
Type: files; Name: "{app}\{#MyAppExeName}"

; Остатки монитора датчиков от прежних версий: до 1.0 установщик клал
; в ProgramData стороннюю программу LibreHardwareMonitor (десятки
; мегабайт) и заводил для неё задачу в планировщике. Датчики теперь
; читаются без неё, поэтому файлы убираем при обновлении: иначе они
; останутся на диске навсегда, а задача при каждом входе в систему
; будет искать несуществующий exe.
Type: filesandordirs; Name: "{commonappdata}\SentinelOS\lhm"

[Files]
; Основная сборка: exe + папка _internal со всем содержимым.
; recursesubdirs и createallsubdirs обязательны: без них сборка
; развалится — библиотеки и данные лежат в подпапках _internal.
Source: "{#SourceDir}\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#SourceDir}\_internal\*"; DestDir: "{app}\_internal"; \
        Flags: ignoreversion recursesubdirs createallsubdirs
; Краткая инструкция на видном месте рядом с приложением.
Source: "..\dist\README.txt"; DestDir: "{app}"; Flags: ignoreversion isreadme
; Лицензия — обязательна при распространении MIT-продукта.
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\Краткая инструкция"; Filename: "{app}\README.txt"
Name: "{group}\Удалить {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; \
      Tasks: desktopicon

[Registry]
; Автозапуск при входе в Windows — только если отмечена галочка.
; --minimized означает «стартовать сразу в трей, окно не показывать».
;
; HKCU пишется в профиль того, кто запустил установщик. Поэтому в [Setup]
; добавлено PrivilegesRequiredOverridesAllowed=dialog: пользователь может
; выбрать установку «только для меня», и тогда и автозапуск, и ярлыки
; попадут именно в его профиль, без прав администратора.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; \
      ValueType: string; ValueName: "SentinelOS"; \
      ValueData: """{app}\{#MyAppExeName}"" --minimized"; \
      Flags: uninsdeletevalue; Tasks: autostart

[Run]
; Галочка «Запустить Sentinel OS» на последней странице мастера.
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#MyAppName}}"; \
      Flags: nowait postinstall skipifsilent

; Задача прежней версии (монитор датчиков) — снимаем, если она осталась.
; Команда идёт через cmd и всегда завершается успехом: если задачи нет,
; schtasks возвращает ошибку, а установка из-за этого прерываться
; не должна. Задача на поиск несуществующего exe — ровно то, из-за чего
; старые версии оставляли после себя мусор в системе.
Filename: "{cmd}"; Parameters: "/c schtasks /Delete /F /TN ""SentinelOS Hardware Monitor"" >nul 2>&1 & exit 0"; \
      Flags: runhidden waituntilterminated; \
      StatusMsg: "Убираем задачу прежней версии..."

[UninstallRun]
; ── Закрытие программы перед удалением ──────────────────────────────
; Основную работу делают AppMutex и CloseApplications=force в [Setup]:
; удалялка проверяет мьютекс и требует закрыть программу, а занятые
; файлы закрывает сама через Restart Manager Windows. Здесь — грубая
; подстраховка на случай, когда проверка не сработала: тихое удаление
; (/SILENT) сообщений не показывает, а процесс мог остаться от прежней
; версии, не знавшей про мьютекс.
;
; Порядок относительно удаления файлов в Inno Setup не задан, так что
; полагаться на эту строку как на основную нельзя: нечего закрывать —
; ничего и не произойдёт.
Filename: "{sys}\taskkill.exe"; Parameters: "/F /IM {#MyAppExeName}"; \
      RunOnceId: "CloseApplication"; Flags: runhidden

[UninstallDelete]
; Пустая папка может остаться от прежних версий: приложение в ней
; больше ничего не создаёт — все данные живут в %APPDATA%\SentinelOS.
Type: filesandordirs; Name: "{app}\_internal\sentinel_app"

; Папку с библиотеками убираем целиком, а не только то, что перечислено
; в списке установленных файлов. Так удаление добирает и остатки от
; прерванного обновления, из-за которых прошлая версия застревала
; в трее — в папке оставались exe и _internal.
Type: filesandordirs; Name: "{app}\_internal"

; Папка монитора датчиков от прежних версий: они держали её
; в ProgramData. Программа её больше не создаёт, но у тех, кто
; обновляется со старой версии, она может остаться — убираем.
; Если пользователь поставил такой монитор сам и в другое место
; (Program Files\LibreHardwareMonitor), это не наша папка — её не трогаем.
Type: filesandordirs; Name: "{commonappdata}\SentinelOS\lhm"

; Папку установки убираем, если она опустела. Без этой строки после
; удаления остаётся пустая папка программы: из неё всё убрано, а сама
; она на месте — со стороны это читается как недоудалённая программа.
; Если папка не пуста (пользователь положил туда что-то своё), она
; остаётся как есть.
Type: dirifempty; Name: "{app}"

; ============================================================================
;  Секции [Code] здесь больше нет — и это осознанно.
;
;  Раньше она искала Python в системе и, если его не было, скачивала
;  установщик с python.org и запускала его молча. Это ломалось на машинах
;  без интернета и в сетях с фильтрацией загрузок: пользователь видел
;  сообщение «не удалось установить Python» и должен был ставить его сам.
;
;  Теперь интерпретатор и все библиотеки лежат внутри exe, проверять
;  и доустанавливать нечего. Если понадобится проверка окружения перед
;  установкой (например, свободного места) — она пишется здесь.
; ============================================================================
