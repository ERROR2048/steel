#!/bin/sh
# Linux-аналог start_rx590.bat. ВНИМАНИЕ: в этом репозитории лежит только
# Windows-сборка (realsteel.exe). Скрипт сработает, когда рядом появится
# нативная Linux-сборка ./realsteel (как в README.txt: start.sh у upstream).
cd "$(dirname "$0")" || exit 1
if [ -x ./realsteel ]; then
  exec ./realsteel "$@"
fi
echo "./realsteel (Linux-сборка) не найден." >&2
echo "В этом репозитории только Windows realsteel.exe - под Linux нужен билд upstream." >&2
exit 1
