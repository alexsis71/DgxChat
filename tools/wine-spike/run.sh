#!/bin/bash
# Запускает DgxChat.exe в Xvfb под Wine (Hangover), по желанию отдаёт экран в браузер (noVNC) и пробует чат.
# Переменные: HODLL (libwow64fex.dll — FEX, wowbox64.dll — Box64), WAIT, VNC=1 (noVNC на 6080), BASEURL (адрес сервера модели),
# CHAT=текст (набрать и отправить после старта), KEEP=1 (не завершаться, пока работает noVNC).
set -u
OUT=/out
mkdir -p "$OUT"
EXE=${EXE:-/app/DgxChat.exe}
WAIT=${WAIT:-25}
export HODLL=${HODLL:-libwow64fex.dll}
# при --network host абстрактные сокеты X общие у всех контейнеров: для параллельных запусков задавайте разные DISPLAY
export DISPLAY=${DISPLAY:-:99}
Xvfb "$DISPLAY" -screen 0 1280x900x24 >"$OUT/xvfb.log" 2>&1 &
sleep 2
{
  echo "emulator: $HODLL"
  wine --version 2>&1
  date
} >"$OUT/info.txt"
START=$(date +%s)
wineboot -i >"$OUT/wineboot.log" 2>&1
echo "wineboot: $(( $(date +%s) - START )) s" >>"$OUT/info.txt"

# Отрисовка Direct3D в Wine: gdi (программная), vulkan, gl; пусто — по умолчанию
D3D_RENDERER=${D3D_RENDERER-gdi}
if [ -n "${D3D_RENDERER:-}" ]; then
  wine reg add "HKCU\Software\Wine\Direct3D" /v renderer /d "$D3D_RENDERER" /f >/dev/null 2>&1
  echo "d3d renderer: $D3D_RENDERER" >>"$OUT/info.txt"
fi

# Раскладки X (KBD_LAYOUT=us,ru): после создания префикса, иначе wineboot не стартует (нет kbdru)
if [ -n "${KBD_LAYOUT:-}" ]; then
  setxkbmap -display "$DISPLAY" -layout "$KBD_LAYOUT" -option "${KBD_OPTION:-grp:alt_shift_toggle}" >"$OUT/xkb.log" 2>&1
  echo "xkb: $KBD_LAYOUT" >>"$OUT/info.txt"
fi

# Шрифт с символами (☰ ▾ ⚙ в интерфейсе) вместо отсутствующего Segoe UI
wine reg add "HKCU\\Software\\Wine\\Fonts\\Replacements" /v "Segoe UI" /d "DejaVu Sans" /f >/dev/null 2>&1
wine reg add "HKCU\\Software\\Wine\\Fonts\\Replacements" /v "Segoe UI Symbol" /d "DejaVu Sans" /f >/dev/null 2>&1

# Настройки приложения: %APPDATA%\dgxchat.ini
APPDATA_DIR=$(find /wine/drive_c/users -maxdepth 3 -type d -name Roaming | head -1)
if [ -n "${BASEURL:-}" ] && [ -n "$APPDATA_DIR" ]; then
  printf '[Server]\r\nBaseUrl=%s\r\nSearch=0\r\nCode=0\r\n' "$BASEURL" >"$APPDATA_DIR/dgxchat.ini"
  echo "ini: $APPDATA_DIR/dgxchat.ini -> $BASEURL" >>"$OUT/info.txt"
fi

if [ "${VNC:-0}" = "1" ]; then
  x11vnc -display "$DISPLAY" -forever -shared -nopw -quiet -rfbport 5900 >"$OUT/x11vnc.log" 2>&1 &
  websockify --web /usr/share/novnc 6080 localhost:5900 >"$OUT/novnc.log" 2>&1 &
fi

cd "$(dirname "$EXE")"
wine "$EXE" >"$OUT/app.log" 2>&1 &
APP=$!
sleep "$WAIT"
import -window root "$OUT/screen1.png" 2>>"$OUT/info.txt"

if [ -n "${CHAT:-}" ]; then
  # окно приложения 400x750 в левом верхнем углу: поле ввода внизу, «Отправить» справа от него
  xdotool mousemove 180 740 click 1
  sleep 1
  xdotool type --delay 40 "$CHAT"
  sleep 1
  xdotool mousemove 350 752 click 1
  T0=$(date +%s)
  sleep "${CHAT_WAIT:-30}"
  import -window root "$OUT/screen2.png" 2>>"$OUT/info.txt"
  echo "chat wait: $(( $(date +%s) - T0 )) s" >>"$OUT/info.txt"
fi

{
  echo "--- processes"
  ps -eo pid,etimes,pcpu,pmem,rss,cmd | grep -i -E "wine|DgxChat|fex|box" | grep -v grep | cut -c1-140
  echo "--- app alive: $(kill -0 $APP 2>/dev/null && echo yes || echo no)"
  echo "--- app.log"; head -c 600 "$OUT/app.log"
} >>"$OUT/info.txt"

if [ "${KEEP:-0}" = "1" ]; then
  wait "$APP"
fi
