@echo off
chcp 65001 >nul
title Sentinel OS v8 — Установка всех зависимостей

cd /d "%~dp0"

echo ========================================================
echo   SENTINEL OS v8 — УСТАНОВКА ВСЕХ ЗАВИСИМОСТЕЙ
echo ========================================================
echo.

python --version >nul 2>&1
if errorlevel 1 (
    echo [ОШИБКА] Python не найден в системе!
    echo Установи Python 3.10+ с галочкой "Add Python to PATH" и запусти скрипт снова.
    echo.
    pause
    exit /b 1
)

echo [1/4] Обновление менеджера пакетов pip...
python -m pip install --upgrade pip setuptools wheel
echo.

if exist "requirements.txt" (
    echo [2/4] Установка пакетов из requirements.txt...
    python -m pip install -r requirements.txt
) else (
    echo [2/4] Файл requirements.txt не найден, пропускаем этот шаг...
)
echo.

echo [3/4] Установка основных библиотек интерфейса и системы...
python -m pip install --upgrade PySide6 shiboken6 psutil pywin32 WMI keyboard
echo.

echo [4/4] Установка модулей Windows Media (для плагина Музыка HUD)...
python -m pip install --upgrade winrt-runtime winrt-Windows.Foundation winrt-Windows.Media.Control winrt-Windows.Storage.Streams
echo.

echo ========================================================
echo   [ГОТОВО] Все зависимости успешно установлены!
echo   Теперь можно запускать Sentinel OS.
echo ========================================================
echo.
pause