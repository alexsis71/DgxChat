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
  при отрисовке Direct3D по умолчанию нижняя панель (чип «Думать», «＋», «Отправить») пропадала после клика в поле ввода; с
  `D3D_RENDERER=gdi` (теперь по умолчанию в `run.sh`) или `vulkan` панель на месте. Предупреждение Vulkan про `apiVersion` в логе безвредно.
* Параллельные контейнеры с `--network host` делят абстрактные сокеты X: у каждого свой `DISPLAY` (иначе приложения путаются; из-за этого
  прогон Box64 в первый раз «упал»).
* Доступ из браузера: порт 6080 на DGX закрыт межсетевым экраном (открыты только 8002/8010/8020…), поэтому SSH-туннель:
  `ssh -N -L 6080:127.0.0.1:6080 dgx-sl`, затем `http://127.0.0.1:6080/vnc.html?autoconnect=1&resize=scale`.
* Кириллица: нужна UTF-8-локаль в контейнере (`LANG=C.UTF-8 LC_ALL=C.UTF-8`, задано в Dockerfile). Без неё Wine не принимает русские буквы
  от x11vnc, а переменные окружения с кириллицей (например, `CHAT` в автотесте) роняют `wineboot` с кодом `c0000135`.
  Проверено автоматическим вводом «Привет, как дела?», ответ на русском показан. Раскладку X (`KBD_LAYOUT`) ставить не нужно:
  русские клавиши с клавиатуры браузера приходят как коды символов.
