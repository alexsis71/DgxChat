# Спайк: Win32-сборка DgxChat в контейнере на DGX (ARM64)

Проверка, можно ли запускать `DgxChat.exe` (Delphi, Win32 Release) в Docker на ARM64 через Hangover (Wine 11 + FEX или Box64)
и отдавать экран в браузер (Xvfb → x11vnc → noVNC). Результат 2026-10-28 описан ниже.

## Сборка и запуск (на DGX)

```bash
# 1. пакеты Hangover для Ubuntu 24.04 (arm64) из GitHub-релиза AndreRH/hangover
mkdir -p ~/spike-wine/deb && cd ~/spike-wine
curl -L -o hangover.tar https://github.com/AndreRH/hangover/releases/download/hangover-11.16/hangover_11.16_ubuntu2404_noble_arm64.tar
tar -xf hangover.tar -C deb
# 2. рядом: Dockerfile, run.sh, local.conf (эта папка) и app/DgxChat.exe (Win32\Release из Delphi)
docker build -t dgx-wine-spike .
# 3. экран в браузере: http://<адрес DGX>:6080/vnc.html?autoconnect=1&resize=scale (VNC без пароля: только для проверки в LAN!)
docker run -d --name spike-vnc --network host -v $PWD/app:/app:ro -v $PWD/out:/out \
  -e VNC=1 -e KEEP=1 -e BASEURL=http://10.8.0.10:8002 dgx-wine-spike
```

`HODLL=libwow64fex.dll` (по умолчанию, FEX) или `wowbox64.dll` (Box64) выбирает эмулятор. `CHAT="текст"` набирает и отправляет сообщение
после старта (для автоматической проверки), снимки в `out/screen1.png`, `out/screen2.png`, сведения в `out/info.txt`.

## Результат

* Приложение стартует, окно «DGX Chat» создаётся, отрисовывается, ввод xdotool работает.
* Чат работает: сообщение уходит в vLLM по LAN, ответ идёт потоком («OK», 1,5 с на FEX и 0,5 с на Box64).
* Wine-префикс создаётся за ~5 с, приложение в простое ~8 % одного ядра и ~340 МБ памяти (FEX).
* Замечания: символы ☰ ▾ ⚙ показываются квадратами (нет резервного шрифта у DirectWrite в Wine, подмена шрифтов fontconfig не помогла);
  после отправки сообщения нижняя панель (чип «Думать», «＋», «Отправить») на снимке исчезает, похоже на сбой перерисовки FMX;
  вариант с Box64 в одном из прогонов завершился после ответа (FEX стабилен). Предупреждение Vulkan про `apiVersion` в логе безвредно.
