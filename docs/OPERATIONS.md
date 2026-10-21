# Эксплуатация

## Схема

```
телефон / ПК (DGX Chat)
   │  HTTPS :8002, Authorization: Bearer <ключ API>
   ▼
роутер → Synology NAS: Caddy (TLS, сертификат DSM)           ds888.dscloud.me:8002
   │  OpenVPN (адрес DGX в VPN закреплён: 10.8.0.10)
   ▼
DGX
   :8002  vLLM, контейнер qwen38-flash-v030 (чат)
   :8888  SearXNG, docker (поиск)
   :8010  sd-server, контейнер qwen-image-sd (картинки)
   :8020  sandbox_server.py, пользовательский сервис systemd (код и PDF), только на адресе VPN и с токеном
```

Порты 443 и 8787 на NAS заняты другим проектом и не затрагиваются.

### Маршруты Caddy (`/llm/…`)

| Путь | Куда | Что разрешено |
|---|---|---|
| `/llm/v1/*` | vLLM `10.8.0.10:8002` | `GET /v1/models`, `POST /v1/chat/completions` и `/v1/completions` (тело до 8 МБ) |
| `/llm/search` | SearXNG `:8888` | только `GET` |
| `/llm/images/*` | sd-server `:8010` | чтение `capabilities`, `jobs/*`, `POST img_gen` и генерации OpenAI (тело до 32 МБ) |
| `/llm/sandbox/*` | песочница `:8020` | `POST /run` (тело до 32 МБ: файлы диалога), `/fetch` (чтение страницы), `/image` (картинка со страницы), `/pdf/extract`, `/pdf/create`; Caddy подставляет токен песочницы |
| `/llm/chat/v1/*`, `/llm/*` | веб-чат | Basic Auth |

Для всех маршрутов приложения проверяется один Bearer-ключ из файла `dgx-api-key`; ключ дальше NAS не пересылается.
Секреты на NAS (каталог `secrets`, не читается обычным пользователем): `dgx-api-key`, `dgx-sandbox-token`; оба без перевода строки в конце.

Известный пробел: боевой маршрут картинок не пропускает `POST /sdcpp/v1/jobs/{id}/cancel`, поэтому серверная отмена задачи
из приложения получает 404 и молча игнорируется (локальный «Стоп» работает). Чтобы отмена доходила, добавьте этот путь в список
разрешённых `POST` у сниппета `(dgx_images)`.

### Сервисы на DGX

| Что | Как управляется |
|---|---|
| vLLM (чат) | с 2026-10-20 контейнер `qwen38-fp4local` (nvidia/Qwen3.8-Flash-Next-FP4-Local на `eugr/spark-vllm-b12x`, порт 8002, имя модели `qwen3.8-flash-next`, `restart unless-stopped`); запуск — `PORT=8002 SERVED=qwen3.8-flash-next RESTART=unless-stopped bash tools/dgx/run-qwen38-fp4local.sh`. Прежний `qwen38-flash-v030` остановлен и оставлен для отката: `docker rm -f qwen38-fp4local && docker start qwen38-flash-v030` |
| SearXNG | `~/searxng`, docker compose ([docs/searxng/](searxng/)) |
| sd-server | контейнер `qwen-image-sd`, автозапуск |
| Песочница кода | `~/.config/systemd/user/dgx-sandbox.service` (`systemctl --user …`); после перезагрузки стартует благодаря `loginctl enable-linger` |
| Сетевые правила песочницы | системный юнит `dgx-sandbox-network.service`, ставится `sudo sh tools/sandbox/systemd/install-network-autostart.sh` |
| Интернет для кода по запросу | drop-in `~/.config/systemd/user/dgx-sandbox.service.d/network.conf` (`--network-on-request`); нет файла — сети нет |
| Файрвол | `ufw` активен; порты, опубликованные Docker (`-p`), он не трогает, а порты контейнеров с `--network host` закрывает. Открыты только для NAS: 8020 (песочница) и 8002 (чат): `sudo ufw allow from 10.8.0.1 to 10.8.0.10 port 8020 proto tcp`, то же для `8002`; для клиентов по локальной сети — `sudo ufw allow from 10.0.0.0/24 to any port 8002 proto tcp`. Без правила для 8002 приложение получает 502, хотя модель на DGX отвечает |

Установка и параметры песочницы — [CODE_SANDBOX.md](CODE_SANDBOX.md). Остальные серверы описаны в документах функций.

### Обновление песочницы после правок в `tools/sandbox`

    scp/tar tools/sandbox → ~/dgx-sandbox/tools/sandbox на DGX
    cd ~/dgx-sandbox/tools/sandbox && docker build -t dgx-sandbox:latest .      # образ: библиотеки и worker/*.py
    systemctl --user restart dgx-sandbox
    sudo sh ~/caddy-bundle/caddy-update-files-route.sh                           # на NAS: /run до 32 МБ и /fetch

Образ и сервер совместимы назад: старое приложение работает с новым сервером, а новое приложение со старым сервером теряет
только файлы (и получит 404 на `fetch_url`).

## Сборка и установка

### Сборка

Только из IDE (RAD Studio 13, Community: консольная сборка `dcc32`/`msbuild` недоступна, `build.bat` это определяет и
сообщает «не валидировано»).

- Win32: быстрая проверка на ПК; Android64 — боевая платформа (minSdk 23, targetSdk 35, пакет `com.dgxchat.app`).
- Android: в шаблоне манифеста (`AndroidManifest.template.xml`) камера необязательна, `networkSecurityConfig` разрешает
  HTTP только для адреса sd-server в LAN, а `allowNativeHeapPointerTagging="false"` лечит аварию `SIGABRT: Pointer tag was truncated`
  на Android 12 (теги указателей кучи включаются по умолчанию для targetSdk ≥ 30).
- Подпись: хранилище `keys\dgxchat-release.keystore` (в репозиторий не попадает), параметры в `DgxChat.dproj`.
- Иконки: `python tools\make_icons.py` создаёт набор в `resources\icons`.
- Файлы проекта хранятся в UTF-8 с BOM; в репозитории окончания строк LF (`.gitattributes` закрепляет LF для скриптов и юнитов).

### Установка на телефон

Телефон Huawei с Private Space: обычный Run из IDE ставит приложение и во второе пространство, из-за чего зависает. Поэтому:

```powershell
powershell -File tools\deploy-phone.ps1            # самый свежий APK; ставит с --user 0 и запускает
powershell -File tools\deploy-phone.ps1 -Log       # ещё и логи приложения
```

Тип сборки «Development» делает APK отладочным: через `adb shell run-as com.dgxchat.app` можно читать `dgxchat.ini` и `dgxchat.db`.

## Тесты

| Тест | Где запускать | Что проверяет |
|---|---|---|
| `tests/check_sandbox_server.py` | ПК или DGX, `conda ai_env` | Контракт песочницы, токен, режимы сети, пределы и поведение вывода (PDF-проверки пропускаются без `pypdf`/`reportlab`) |
| `tests/check_sandbox_isolation.py` | **на DGX** с Docker | Память, сеть, `docker.sock`, запись в корень, таймаут, лимит параллелизма, утечки контейнеров |
| `tests/check_sandbox_network.py` | **на DGX** после установки сетевых правил | Интернет есть, LAN/хост/localhost/metadata закрыты |
| `tests/check_fetch_workers.py` | ПК (с Pillow) или в образе песочницы | Приведение картинок (JPEG/PNG/GIF, прозрачность, уменьшение), имена файлов, поиск картинок в HTML (нужны bs4/lxml: запускать `docker run --rm -v $PWD:/w:ro --entrypoint python dgx-sandbox:latest /w/tests/check_fetch_workers.py`) |
| `tests/check_sqlite_sql.py` | ПК | Схема и миграции SQLite (v4: файлы диалога), рабочий каталог, удаление ответов (на Python, не на FireDAC) |
| `tests/check_image_proxy.py`, `tests/run_image_client_test.py` | ПК | Маршрут картинок на локальном Caddy и клиент на макете сервера |
| `tests/*.dpr` (CameraVisionTests, ImageGenerationTests, MarkdownTests, ApprovalTicketTests) | IDE, Win32, консольные проекты | Логика Delphi: фото и JSON, настоящий репозиторий SQLite (в том числе файлы диалога), протокол sd-server, markdown, согласие на интернет |
| `tools/probe-vision.py`, `tools/probe-images.py` | ПК | Независимые проверки серверов (модель, sd-server) |

Python — всегда в окружении `ai_env` (miniforge3).

## Разбор неисправностей

| Симптом | Причина и что сделать |
|---|---|
| 401 на любом маршруте | Неверный ключ в настройках. Поле пароля должно содержать ключ без пробелов и без дублирования при вставке (ключ дважды вставляли подряд); логин пустой |
| 502 на `/llm/...` | Caddy не достаёт до DGX: проверить VPN и адрес DGX (`ip -4 addr` на DGX, должен быть `10.8.0.10`), контейнеры и сервисы на DGX |
| 502 только на `/llm/sandbox/*`, при том что остальное работает | Файрвол DGX: добавить правило `ufw` для порта 8020 (см. выше) |
| Медленные большие ответы по VPN (килобайты в секунду) | На NAS в DSM (VPN Server → OpenVPN, дополнительные параметры) задан `mssfix 1300`: он ограничивает размер TCP-сегментов в туннеле. После этой правки и переподключения скорость выросла в десятки раз, но причину это не доказывает: замеры не показали предела MTU (пакеты с запретом фрагментации проходят до 1472 байт), зато были случайные потери и скачки задержки на пути через интернет. `tun-mtu` в интерфейсе DSM не настраивается и не нужен. При повторении замерьте потери и задержку по туннелю (`ping`, `mtr`) |
| 12 секунд до соединения с NAS сразу после перезапуска VPN | Разовый эффект; повтор запроса |
| Приложение падает с `SIGABRT … Pointer tag … truncated` | Должен быть `allowNativeHeapPointerTagging="false"` в манифесте; проверить, что собрана свежая версия (`dumpsys package` не должен показывать флаг `ALLOW_NATIVE_HEAP_POINTER_TAGGING`) |
| Скрипт на DGX не запускается с кодом 127 | Окончания строк CRLF в скрипте (`bash\r`): копировать с `tr -d '\r'` или использовать `.gitattributes` (`eol=lf`) |
| Песочница слушает `0.0.0.0` или не стартует | Без `--token-file` сервер не запустится на не-loopback адресе; проверить `journalctl --user -u dgx-sandbox` |
| Контейнеры `dgxsbx-…` висят | Тупик чтения потока вывода исправлен; если остались, `docker ps --filter name=dgxsbx-`, затем `docker kill` и проверить версию `sandbox_server.py` |
| Установка на телефон открывает AppGallery или зависает | Использовать `tools\deploy-phone.ps1` (только основной пользователь) |
| Клавиатура закрывает поле ввода | Должен работать `TKeyboardAvoider` (отступ равен высоте клавиатуры); проверить версию сборки |
| «Новый» из истории раньше падал | Не ставить фокус в поле ввода, пока закрывается окно истории (исправлено) |

## Сравнение моделей и отвергнутые идеи

`tools/model_compare.py` (копия на DGX: `~/model-compare`) прогоняет 12 коротких задач в режимах рассуждения off/low/medium: `run --tag <имя> --url <адрес>/v1 --model <модель>`, затем `compare <файлы.json>`. Замер 2026-10-19:

| Модель | верно из 12 (off / low / medium) | скорость, ток/с | время на задачу в low/medium | запуск контейнера |
|---|---|---|---|---|
| flash-next | 11 / 11 / 11 | 38–47 | 9–10 с | 147 с |
| Qwen3.6-35B-A3B | 10 / 8 / 9 | ~110 | 16–17 с | 84 с |

35B быстрее по токенам, но в режимах с рассуждением тратит больше времени на задачу и чаще ошибается, поэтому переключение «быстрая 35B ↔ flash-next» не оправдано.

Замер 2026-10-20 на тех же задачах, flash-next (NVFP4, fp8hybrid) против nvidia/Qwen3.8-Flash-Next-FP4-Local (контейнер `eugr/spark-vllm-b12x`, утилизация 0,72, контекст 131072):

| Модель | верно из 12 (off / low / medium) | скорость, ток/с | время на задачу в low/medium | запуск |
|---|---|---|---|---|
| flash-next | 11 / 11 / 11 | 38–47 | 9,0 / 10,3 с | 132–147 с |
| FP4-Local | 11 / 11 / 11 | 50–55 | 7,7 / 9,0 с | 450 с с готовым кэшем b12x (первый запуск ~14 мин: автотюнинг 208 ядер) |

Веса FP4-Local: 95,1 GiB на диске, на GPU ~68–72 GiB (PLE-таблица 4-битная, 26,9 GiB вместо 47,7, лежит на диске: `VLLM_PLE_TABLE_MEMORY=disk`); KV-кэш 354 856 токенов. Рядом с `qwen-image-sd` работает (занято 108 из 121 ГБ), но **при первом запуске с запущенным `qwen-image-sd` памяти не хватило**: компиляция ядер b12x выбрала память, драйвер вернул `NV_ERR_NO_MEMORY`, контейнер убит, GPU сбросился и `qwen-image-sd` перезапустился. Первый запуск с новым кэшем b12x делайте с остановленным `qwen-image-sd`. Размеры групп тензоров любого чекпойнта считает `tools/hf_tensor_sizes.py`.

Сохранение прогретого контейнера отвергнуто: `docker commit` не хранит загруженные веса и состояние CUDA; для чекпойнта процесса нужны CRIU 4.x (в Ubuntu 24.04 arm64 пакета нет) и `cuda-checkpoint`, чья сборка для ARM появилась только с драйвера 595 (стоит 580) и который не поддерживает UVM-память. Режим сна vLLM на единой памяти GB10 физическую память не освобождает.

## Безопасность (кратко)

- Ключи и токены не хранятся в репозитории; токен песочницы лежит только на DGX и NAS.
- Выполнение кода — на DGX в одноразовом контейнере без сети; сервер песочницы слушает только адрес VPN и требует токен.
- Интернет для кода — только по запросу модели и после согласия пользователя; правила закрывают LAN, localhost, metadata и сам хост.
- Docker-доступ пользователя сервиса равен root на DGX: не запускайте на этом пользователе ничего лишнего и держите систему обновлённой.
- Документы, веб-страницы и вывод программ — недоверенные данные: они могут содержать инструкции, которые модель не должна выполнять.
