@echo off
rem Запуск ReCompiled Steel с профилем RX 590 (настройки - в realsteel_settings.cfg,
rem см. OPTIMIZATION_RX590.md). Никаких env-хаков: REALSTEEL_VK_COMPAT не ставим -
rem это compat-путь для слабых драйверов, на Vulkan 1.3 у RX 590 он только медленнее.
cd /d "%~dp0"
if not exist realsteel.exe (
  echo realsteel.exe не найден рядом со скриптом.
  pause
  exit /b 1
)
rem Не даём игре воевать за CPU с фоновыми задачами, но и не поднимаем приоритет
rem выше нормы: рендер-поток один, а гостевые потоки эмуляции тоже нужны вовремя.
call :checkpower
start "RealSteel (RX 590 profile)" /normal realsteel.exe %*
exit /b 0

:checkpower
rem Подсказка, а не изменение системы: на RX 590 схема питания "Энергопитание"
rem часто душит GPU/CPU. Проверить можно: powercfg /getactivescheme
for /f "tokens=2 delims=:" %%i in ('powercfg /getactivescheme ^| findstr /i "GUID"') do set _scheme=%%i
echo Активная схема питания:%_scheme%
echo Если там библиотека/экономия - переключите на "Высокая производительность":
echo   powercfg /setactive SCHEME_MIN
exit /b 0
