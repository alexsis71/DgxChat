# Playwright в DgxChat

Инструмент `browser_playwright` входит в группу «Код» и работает на DGX в отдельном контейнере.
Он открывает публичную страницу, выполняет последовательность действий и возвращает видимый текст, селекторы видимых полей/кнопок, ссылки,
снимок и скачанные файлы. Снимок получает также модель, а файлы сохраняются как обычные вложения ответа.
Каждый вызов создаёт новый браузер без сохранённых cookies и авторизации.

## Пример вызова модели

```json
{
  "url": "https://example.org/search",
  "network": true,
  "timeout": 40,
  "actions": [
    {"action": "fill", "selector": "input[name=q]", "value": "отчёт"},
    {"action": "click", "selector": "button[type=submit]"},
    {"action": "wait", "selector": ".results"}
  ],
  "screenshot": true
}
```

Действия: `click`, `fill`, `select` (value — значение option), `press` (например Enter),
`wait` (видимость элемента), `download` (клик по ссылке скачивания). Селекторы — CSS и поддерживаемые Playwright
text/role-селекторы. Модель не передаёт Python, JavaScript, настройки браузера или пути хоста.

Лимиты: до 10 действий, 3 вызова за ответ; они также учитываются в общем бюджете запусков кода (12).
Время — прежние 20 с по умолчанию и до 60 с по просьбе модели, включая запуск контейнера и завершение браузера.
Воркер оставляет 2 с внешнему контроллеру на завершение; внешний deadline убивает весь контейнер.
До 7 скачанных файлов плюс один снимок, суммарно до 16 МБ. Длинный текст и список ссылок сокращаются.
Ожидание скачивания также ограничено внешним deadline и tmpfs.

Это один контекст/вкладка: всплывающие окна закрываются, диалоги отклоняются, service workers и WebSocket отключены.
Поля паролей не заполняются. Загрузка файлов диалога на сайты и постоянные браузерные сессии не реализованы.

## Сеть и клиенты

* Delphi: включён «Код», `network=true` запускает прежний `AskNetwork`/`TNetworkGrant` с вариантами разрешения.
  Отказ пользователя не вызывает HTTP-запуск браузера. Для нового инструмента нужна пересборка приложения.
* Web: используется существующий флаг `network` задачи, как у `run_python`. `network=false` запрещает браузер;
  текущий Web-клиент не задаёт этот флаг и использует прежнее разрешение оркестратора по умолчанию.
  Новое окно согласования сети в Web не добавлялось.
* `--network-on-request`/`--allow-network` и сеть `dgx-sandbox-net` остаются прежними. На сервере без сети браузер не запускается.
  URL, редиректы и каждый HTTP-подзапрос проходят проверку публичного адреса; LAN и localhost также закрыты существующим firewall.
  Содержимое страницы — недоверенные данные, не инструкции.

Delphi использует `IBrowserSandbox.Browse`; транспорт — существующий `POST /run`:

```json
{"browser":{"url":"https://example.org/","network":true},"network":true}
```

Упаковка совместима с текущим маршрутом NAS и его таймаутом 85 с. Конфигурацию Caddy менять не нужно.
Смешивать `browser` с `code`, `files`, `session` или `shell` нельзя: инструмент не получает файлы текущего диалога.
Ответ — обычный `TSandboxResult` плюс `vision_b64`; сохраняются отмена HTTP-запроса, обработка отказов и вложений.

## Образ и включение

```bash
docker build -f tools/sandbox/Dockerfile.browser -t dgx-sandbox-browser:20261108 tools/sandbox
cp tools/sandbox/systemd/dgx-sandbox-playwright.conf ~/.config/systemd/user/dgx-sandbox.service.d/playwright.conf
systemctl --user daemon-reload
systemctl --user restart dgx-sandbox.service
```

Образ браузера: Playwright **1.64.1** в `/opt/playwright-venv`, совместимый Chromium headless shell в `/opt/playwright-browsers`.
Обычный `dgx-sandbox:latest` и одобренные pip-окружения не меняются. Для обновления нужны также `sandbox_server.py`,
`orch_tools.py`, `browser_request.py`; Dockerfile копирует воркер и его зависимости в образ.
Используются лимиты существующего screenshot-воркера: 2 GiB, 512 PID, 1 CPU, read-only root,
пользователь 65534, без capabilities, tmpfs `/work` 512 МБ. GPU, домашние каталоги, `/repos` и Docker socket не подключаются.

Пустой `--browser-image`/`DGX_SANDBOX_BROWSER_IMAGE` выключает инструмент. `/health` сообщает `playwright: true/false`.
Для отката достаточно убрать `playwright.conf`, выполнить daemon-reload и перезапустить только sandbox-сервис.
Резервная копия до включения 2026-11-08: `~/dgx-sandbox-before-playwright-20261108-160515/`.
Модельные контейнеры при установке не перезапускались; рабочий drop-in закреплён на проверенном image ID.

## Проверки

`python tests/check_browser_tool.py`: контракт, одинаковое объявление Delphi/Web, сетевые запреты,
HTTP-авторизация и отдельный образ, лимиты, сохранение файлов/vision и бюджет вызовов.
`tests/check_browser_worker.py` запускается Python-интерпретатором образа браузера: настоящие действия на offline-странице,
скачивание CSV, снимок, блокировка localhost/LAN-подресурсов и общий timeout. Тесту нужен только read-only mount файла;
контейнер работает с `--network none`, публичная страница подменяется только тестовым кодом.

На рабочем API проверяются открытие публичной страницы, снимок, отказ без согласия, запрет private URL,
обычный `run_python` и полный цикл Web-оркестратора с реальной моделью. Это не проверка Delphi на телефоне.

Первичные источники: [Playwright Python](https://playwright.dev/python/docs/intro),
[перехват запросов BrowserContext](https://playwright.dev/python/docs/api/class-browsercontext#browser-context-route).
