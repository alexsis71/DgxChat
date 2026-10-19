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
| `/llm/sandbox/*` | песочница `:8020` | `POST /run`, `/pdf/extract`, `/pdf/create`; Caddy подставляет токен песочницы |
| `/llm/chat/v1/*`, `/llm/*` | веб-чат | Basic Auth |

Для всех маршрутов приложения проверяется один Bearer-ключ из файла `dgx-api-key`; ключ дальше NAS не пересылается.
Секреты на NAS (каталог `secrets`, не читается обычным пользователем): `dgx-api-key`, `dgx-sandbox-token`; оба без перевода строки в конце.

Известный пробел: боевой маршрут картинок не пропускает `POST /sdcpp/v1/jobs/{id}/cancel`, поэтому серверная отмена задачи
из приложения получает 404 и молча игнорируется (локальный «Стоп» работает). Чтобы отмена доходила, добавьте этот путь в список
разрешённых `POST` у сниппета `(dgx_images)`.

### Сервисы на DGX

| Что | Как управляется |
|---|---|
| vLLM (чат) | контейнер `qwen38-flash-v030` |
| SearXNG | `~/searxng`, docker compose ([docs/searxng/](searxng/)) |
| sd-server | контейнер `qwen-image-sd`, автозапуск |
| Песочница кода | `~/.config/systemd/user/dgx-sandbox.service` (`systemctl --user …`); после перезагрузки стартует благодаря `loginctl enable-linger` |
| Сетевые правила песочницы | системный юнит `dgx-sandbox-network.service`, ставится `sudo sh tools/sandbox/systemd/install-network-autostart.sh` |
| Интернет для кода по запросу | drop-in `~/.config/systemd/user/dgx-sandbox.service.d/network.conf` (`--network-on-request`); нет файла — сети нет |
| Файрвол | `ufw` активен; открыт порт 8020 только для NAS: `sudo ufw allow from 10.8.0.1 to 10.8.0.10 port 8020 proto tcp` |

Установка и параметры песочницы — [CODE_SANDBOX.md](CODE_SANDBOX.md). Остальные серверы описаны в документах функций.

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
| `tests/check_sqlite_sql.py` | ПК | Схема и миграции SQLite (на Python, не на FireDAC) |
| `tests/check_image_proxy.py`, `tests/run_image_client_test.py` | ПК | Маршрут картинок на локальном Caddy и клиент на макете сервера |
| `tests/*.dpr` (CameraVisionTests, ImageGenerationTests, MarkdownTests, ApprovalTicketTests) | IDE, Win32, консольные проекты | Логика Delphi: фото и JSON, протокол sd-server, markdown, согласие на интернет |
| `tools/probe-vision.py`, `tools/probe-images.py` | ПК | Независимые проверки серверов (модель, sd-server) |

Python — всегда в окружении `ai_env` (miniforge3).

## Разбор неисправностей

| Симптом | Причина и что сделать |
|---|---|
| 401 на любом маршруте | Неверный ключ в настройках. Поле пароля должно содержать ключ без пробелов и без дублирования при вставке (ключ дважды вставляли подряд); логин пустой |
| 502 на `/llm/...` | Caddy не достаёт до DGX: проверить VPN и адрес DGX (`ip -4 addr` на DGX, должен быть `10.8.0.10`), контейнеры и сервисы на DGX |
| 502 только на `/llm/sandbox/*`, при том что остальное работает | Файрвол DGX: добавить правило `ufw` для порта 8020 (см. выше) |
| Медленные большие ответы по VPN (килобайты в секунду) | MTU туннеля: на OpenVPN-сервере добавить `tun-mtu 1400` и `mssfix 1300`; после этого скорость выросла в десятки раз |
| 12 секунд до соединения с NAS сразу после перезапуска VPN | Разовый эффект; повтор запроса |
| Приложение падает с `SIGABRT … Pointer tag … truncated` | Должен быть `allowNativeHeapPointerTagging="false"` в манифесте; проверить, что собрана свежая версия (`dumpsys package` не должен показывать флаг `ALLOW_NATIVE_HEAP_POINTER_TAGGING`) |
| Скрипт на DGX не запускается с кодом 127 | Окончания строк CRLF в скрипте (`bash\r`): копировать с `tr -d '\r'` или использовать `.gitattributes` (`eol=lf`) |
| Песочница слушает `0.0.0.0` или не стартует | Без `--token-file` сервер не запустится на не-loopback адресе; проверить `journalctl --user -u dgx-sandbox` |
| Контейнеры `dgxsbx-…` висят | Тупик чтения потока вывода исправлен; если остались, `docker ps --filter name=dgxsbx-`, затем `docker kill` и проверить версию `sandbox_server.py` |
| Установка на телефон открывает AppGallery или зависает | Использовать `tools\deploy-phone.ps1` (только основной пользователь) |
| Клавиатура закрывает поле ввода | Должен работать `TKeyboardAvoider` (отступ равен высоте клавиатуры); проверить версию сборки |
| «Новый» из истории раньше падал | Не ставить фокус в поле ввода, пока закрывается окно истории (исправлено) |

## Безопасность (кратко)

- Ключи и токены не хранятся в репозитории; токен песочницы лежит только на DGX и NAS.
- Выполнение кода — на DGX в одноразовом контейнере без сети; сервер песочницы слушает только адрес VPN и требует токен.
- Интернет для кода — только по запросу модели и после согласия пользователя; правила закрывают LAN, localhost, metadata и сам хост.
- Docker-доступ пользователя сервиса равен root на DGX: не запускайте на этом пользователе ничего лишнего и держите систему обновлённой.
- Документы, веб-страницы и вывод программ — недоверенные данные: они могут содержать инструкции, которые модель не должна выполнять.
