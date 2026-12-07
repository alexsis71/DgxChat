# Переключение моделей DGX

DgxChat Web и Delphi показывают модель, которую DGX сейчас обслуживает. В настройках выберите профиль и нажмите «Переключить модель». Страница `/app/?models` открывает отдельную панель управления. Для чтения состояния и переключения используется действующий ключ API DgxChat. Выбор общий для всех клиентов этого DGX.

| Профиль | Идентификатор API | Контейнер | Порт на DGX |
| --- | --- | --- | --- |
| Qwen Flash Next | `qwen3.8-flash-next` | `qwen38-fp4local` | 8002 |
| Qwen4 | `qwen4-35b-a3b-nvfp4` | `qwen4-cfky-candidate` (SGLang с DFlash2) | 18042 (loopback) |
| Hy4 | `hy4-flash` | `hy4-flash` | 8002 |
| Mistral | `mistral-small-4` | `mistral-small4-llama-swap` | 18003 |

Профиль Qwen4 запускает подготовленный контейнер `qwen4-cfky-candidate`. Для его создания используется `serve_1x_spark.sh` из [сборки cfkydev](https://huggingface.co/cfkydev/Qwen4-35B-A3B-NVFP4-DGX-Spark/tree/1b5bad2f9b682f72337aeda93d4b5c74a45b853f) с черновой моделью `RadixArk/Qwen4-35B-A3B-Dflash2` (`cb9d9b21871526620506c9a6fb4d3f5ffff1bdc7`) и ARM64-образом `lmsysorg/sglang:qwen4` (`sha256:a574b8c4d271459718a64f9dacd5ba373fcd4e75ee99770abeab4203557eccbd`).

При создании контейнера используются `CONTAINER_NAME=qwen4-cfky-candidate`, `SERVED_NAME=qwen4-35b-a3b-nvfp4`, `BIND_HOST=127.0.0.1`, `HTTP_PORT=18042`, `CONTEXT_LENGTH=262144`, `MAX_TOTAL_TOKENS=270336`, `MAX_RUNNING_REQUESTS=4`, `CUDA_GRAPH_MAX_BS_DECODE=4`, `MEM_FRACTION_STATIC=0.78`. На DGX веса лежат в `~/qwen4-cfky-test/checkpoint` и `~/qwen4-cfky-test/draft`, кэши компиляции — в `~/qwen4-cfky-test/cache`. Публичные клиенты используют прежний маршрут через NAS.

## API

Базовый путь NAS — `/llm`. `GET /llm/v1/model-switch` возвращает `status`, `active_model`, `target_model`, `phase`, `error` и `models`. `active_model` содержит идентификатор готовой модели или `null`. Во время смены `phase` показывает остановку, запуск или восстановление (`stopping`, `starting`, `rollback`). Если запуск не удался, `status=failed` сохраняет сообщение об ошибке, а `active_model` показывает модель, которую удалось восстановить.

`POST /llm/v1/model-switch` принимает `{"model":"qwen3.8-flash-next"}`. `202` означает, что запрос принят и состояние надо читать через `GET`. `200` означает, что выбранная модель уже готова. `409` означает, что действует другое переключение или обработка текущих запросов ещё не закончилась. Опрос раз в 2–3 секунды достаточен.

`GET /llm/v1/models` возвращает зарегистрированные профили. Готовая модель стоит первой. Запрос к `/v1/chat/completions` с другим идентификатором получает `409`. Во время переключения запросы инференса получают `503`. Клиенты закрепляют активную модель за циклом ответа, в том числе за вызовами инструментов.

## Развёртывание

1. На DGX разместите `config.yaml`, `Caddyfile`, `lifecycle.py`, `model_control.py` и `pass_through.py` из `tools/dgx/llama-swap` в `~/model-switch/llama-swap-v273`. Сохраните прежние файлы перед заменой. Файл `Caddyfile` смонтирован в контейнер, поэтому обновляется записью в существующий файл.
2. Установите `llama-swap-pass.service` в `~/.config/systemd/user/`, запустите `systemctl --user daemon-reload` и перезапустите `llama-swap.service`, `llama-swap-pass.service` и контейнер `dgx-llama-swap-ingress`, когда нет активных запросов. Изменение конфигурации llama-swap может выгрузить модель, которой он управляет. Проверьте `http://127.0.0.1:8033/v1/model-switch`.
3. На NAS положите `index.html`, `app.js`, `style.css`, `update-app-files.sh` и `enable-model-switch.sh` в один каталог. Запустите `sh enable-model-switch.sh --check`, затем `sudo sh enable-model-switch.sh`. Скрипт проверяет и публикует маршрут внутри существующего Bearer-гейта и сохраняет резервные копии.
4. Соберите Delphi-клиент. У старых сборок оставшийся локальный выбор модели может потребовать ручной замены на активный идентификатор.

Перед холодной загрузкой любой текстовой модели останавливается генератор изображений. Активная или неопределённая генерация блокирует смену модели до остановки текущего текстового контейнера. После готовности Qwen или Qwen4 генератор восстанавливается, если раньше был запущен и на хосте доступно хотя бы 20 GiB. После выбора Hy4 или Mistral генератор остаётся выключенным. При переходе обратно на совместимую модель он также доступен через обычный запуск по запросу.

## Резервный ручной режим Qwen и Mistral

Эта часть описывает исходные отдельные контейнеры и ручной скрипт. Перед ручным переключением остановите `llama-swap.service`, чтобы освободить файл `switch.lock` и исключить одновременное управление контейнерами.

На DGX подготовлен дополнительный контейнер `mistral-small4-nvfp4` с
`mistralai/Mistral-Small-4-119B-2603-NVFP4`, revision `45331841b631f4e281df8e959ea3cc9beb84298a`.
Файлы модели: `/home/alex/models/Mistral-Small-4-119B-2603-NVFP4`, около 70,85 GB / 65,98 GiB.
Работающий Qwen сохраняется в исходном контейнере `qwen38-fp4local`, вместе с Froggeric и его кэшами.

### Переключение

Команды выполняются на DGX от пользователя `alex`, sudo не нужен:

```bash
python3 ~/model-switch/model_switch.py status
python3 ~/model-switch/model_switch.py mistral --dry-run
python3 ~/model-switch/model_switch.py mistral
python3 ~/model-switch/model_switch.py qwen
python3 ~/model-switch/model_switch.py mistral-eager  # откат Mistral на eager
```

Обе модели используют порт **8002**, OpenAI API `/v1`. Текущий LAN-адрес: `http://192.168.1.70:8002/v1`;
адрес DGX в VPN: `http://10.8.0.10:8002/v1`. Опубликованный маршрут Caddy `/llm/v1` остаётся прежним.
Одновременно эти профили не запускают. На время загрузки модели API недоступен; первый запуск может быть длительным.

Переключатель проверяет завершённость загрузки Mistral, активные задачи Web и текущие запросы vLLM. При активных запросах
или недоступной проверке он отказывается переключать; `--force` позволяет явно обойти проверку занятости. Новые запросы
могут поступить после проверки, поэтому перед переключением остановите отправку из клиентов. После остановки прежней модели
проверяется `MemAvailable` (не менее 82 GiB для Mistral / 86 GiB для Qwen); эти пороги — предварительный запас, не гарантия
успешного GPU-запуска. Перед остановкой текущей текстовой модели скрипт останавливает сервер изображений через
API песочницы, освобождая около 16 GiB. При активной или неизвестной генерации переключение отклоняется, в том числе с
`--force`: текущая текстовая модель остаётся нетронутой. После переключения и при откате сервер изображений остаётся
остановленным; его можно запустить отдельно по необходимости. Не начинайте генерацию изображений во время переключения.
Контейнеры обучения скрипт не останавливает.

Контроллер ждёт появления ожидаемого имени модели в `/v1/models` до 1800 секунд; для обоих профилей Mistral
проверяет `max_model_len=262144`, затем делает короткий запрос генерации
(до 32 токенов, таймаут 180 с). Ошибка запуска, генерации или нехватка памяти приводит
к остановке неудачно запущенного контейнера и возврату прежнего. Изменения защищены `flock` от одновременных переключений.
Настройка `unless-stopped` применяется выбранному контейнеру после успешной загрузки; остановленный вручную предыдущий
контейнер самостоятельно не поднимается. До первого запуска Mistral имеет `restart=no`.

### Настройки Mistral

* Образ `dgx-mistral-small4:20261107-tf5161` построен из закреплённого образа Spark vLLM
  `sha256:a7f76ae9f18c7701c9cde5f72c606393d9a21ca94dd8e53b27589935f64fcbe2` с Transformers **5.16.1**.
  Это устраняет несовместимость старого импорта `PixtralRotaryEmbedding` и API Transformers 5.17+.
  Dockerfile: `tools/dgx/mistral-small4/Dockerfile`. Образ и зависимости Qwen не обновляются.
* Один GPU, контекст 262144, до двух одновременных последовательностей, batch до 4096 токенов.
* Квантизация `compressed-tensors` (исходный NVFP4), MLA `TRITON_MLA`, MoE/linear `b12x`, BF16 для неквантизованных слоёв.
* Общий KV-кэш явно ограничен 8 GiB; `--gpu-memory-utilization 0.72`.
  По умолчанию включены CUDA Graphs: `--compilation-config '{"mode":0,"cudagraph_mode":"FULL_DECODE_ONLY","cudagraph_capture_sizes":[1,2,4,8]}'`;
  `--enforce-eager` отсутствует. Inductor не включается. Запасной профиль `mistral-eager` сохраняет прежний eager.
  Для MLA с BF16 предварительный расчёт: 36 × (256+64) × 2 = 23040 байт на токен, около 5,63 GiB на 262144 токена,
  без накладных расходов. Два полностью заполненных контекста по 262К одновременно в 8 GiB не помещаются.
* Файлы модели подключены только для чтения; отдельные рабочие кэши находятся в `~/model-switch/mistral-cache`.
* Официальные Mistral tokenizer, reasoning parser и tool-call parser; шаблон Froggeric к Mistral не применяется.

Основной model ID в API — `mistral-small-4`. Также принят `qwen3.8-flash-next` как совместимый псевдоним, чтобы не менять
сохранённые настройки Qwen Code, DgxChat и веб-оркестратора при каждом переключении. По этому псевдониму после переключения
отвечает **Mistral**. Для явного выбора в клиенте укажите `mistral-small-4`.

У Mistral отличаются управляющие параметры thinking. Middleware `dgx_mistral_compat.ReasoningCompatibility` работает только
в его контейнере и только на `/v1/chat/completions`: Qwen `enable_thinking=false` превращается в `reasoning_effort=none`,
а `low`/`medium`/`xhigh` — в `high`. Ответ SSE не буферизуется. Неизвестные параметры остаются на штатной валидации vLLM.
Этот адаптер не добавляет поддержку `/v1/responses`.

При thinking модели нужен полный assistant-ход перед результатом инструмента: `content`, `reasoning_content`, `tool_calls`,
а затем сообщение `tool` с исходным `tool_call_id`. Отбрасывание reasoning воспроизводило повторный `print(42)` на Mistral;
передача reasoning завершала тот же цикл одним вызовом. Delphi и Web сохраняют эти поля внутри текущего цикла инструментов;
reasoning не добавляется в постоянную историю. После этой правки Delphi требует полной пересборки.

### Диагностика и восстановление

```bash
docker logs --tail 100 mistral-small4-nvfp4
cat ~/model-switch/mistral-download.json
cat ~/model-switch/mistral-verification.json
journalctl --user -u dgx-download-mistral-small4.service -n 20 --no-pager
```

Исходный inspect Qwen сохранён в `~/model-switch/qwen-container-before-mistral.json` с правами 600.
Контейнер Qwen переключателем не пересоздаётся. В крайнем случае остановите Mistral и верните Qwen вручную:

```bash
docker stop mistral-small4-nvfp4
docker stop mistral-small4-nvfp4-eager
docker start qwen38-fp4local
```

Воспроизводимая подготовка: скопировать Python-файлы `tools/dgx/` в `~/model-switch/`. Скачивание:
`~/jupyterlab/.venv/bin/python ~/model-switch/download_mistral_small4.py` (используется уже установленный huggingface_hub);
затем `python3 ~/model-switch/verify_mistral_small4.py` проверяет SHA-256 всех 13 шардов.
После этого выполните `python3 ~/model-switch/prepare_mistral_small4.py`.
Перед подготовкой контейнера соберите совместимый образ:
`docker build -t dgx-mistral-small4:20261107-tf5161 ~/model-switch/mistral-build`
(Dockerfile нужно скопировать в указанный каталог, базовый тег `dgx-mistral-small4:20261107` должен указывать на исходный Spark image).
Подготовка создаёт основной контейнер с CUDA Graphs и отдельный eager-контейнер, но не запускает их;
при отличии уже существующего контейнера скрипт требует ручной проверки.

### CUDA Graphs по умолчанию и откат

Команда `mistral` использует `mistral-small4-nvfp4` с CUDA Graphs. `mistral-eager` использует
`mistral-small4-nvfp4-eager`, исходный рабочий контейнер, сохранённый переименованием.
Они входят в общий набор взаимоисключающих профилей вместе с Qwen. При нескольких запущенных профилях
переключатель отказывается менять состояние. При неудачном старте возвращается именно предыдущий профиль,
в том числе eager. Сервер изображений останавливается перед переключением; занятая генерация блокирует переключение.

```bash
# Откат исполнения Mistral (с ожиданием загрузки и проверкой API):
python3 ~/model-switch/model_switch.py mistral-eager
# Возврат к основному профилю с графами:
python3 ~/model-switch/model_switch.py mistral
```

Резервная копия до включения графов: `~/model-switch/before-cuda-graphs-20261107-230534/`:
исходные скрипты, `profiles.json`, спецификация контейнера и его inspect (каталог 700, inspect 600).
`sh ~/model-switch/before-cuda-graphs-20261107-230534/rollback-eager.sh` вызывает штатный eager-откат.
Состояние установки записывается в `~/model-switch/cuda-graphs-deployment.json`.
Для первого перехода предназначен `tools/dgx/enable_mistral_cuda_graphs.py`; повторный запуск миграции отклоняется.

Предварительные замеры: графы 33.38 токена/с против eager 19.96 до опыта / 22.33 после опыта.
Методика и ограничения: [MISTRAL_SPEC_BENCHMARK.md](MISTRAL_SPEC_BENCHMARK.md).
EAGLE не включён; сочетание полного CUDA Graphs и EAGLE текущий TRITON_MLA отключает.

Живая проверка после установки: успешный переход eager → основной профиль, API 262144, подтверждён захват FULL-графов
(1 с, 0.05 GiB), KV-ёмкость 372816 токенов. Три потоковых запроса по 384 выходных токена:
медиана decode **33.35 токена/с**. Совместимый alias `qwen3.8-flash-next` с Qwen thinking-параметрами отвечает;
реальный цикл `run_python → 42 → финальный ответ` с reasoning завершается одним вызовом инструмента.
Сохранность исходного eager проверена по ID, образу, Config и томам. Сервер изображений остаётся остановленным.

Повторная проверка (включает короткие генерации и реальный вызов Python):
`python3 ~/model-switch/verify_mistral_cuda_graphs.py`. Результат: `~/model-switch/cuda-graphs-check.json`.
Это проверка API и конфигурации окна; полный вход на 262К токенов здесь не прогоняется.
Команды `status`, `mistral` при уже активной модели и dry-run для `qwen`/`mistral-eager` проверены на DGX;
ID и время старта работающего контейнера при этих проверках сохранились. Реальный переход в этом проходе — eager → CUDA Graphs.

`python3 tests/check_model_switch.py` проверяет нормализацию thinking, сохранение SSE, отказ при занятости/неполной загрузке,
возврат Qwen при ошибке и нехватке памяти. Переключения в тестах подменены; это не проверка GPU-инференса Mistral.
Также проверяется остановка сервера изображений раньше Qwen и отказ при занятой генерации даже с `--force`.
Проверяется переключение на eager, возврат eager при ошибке graph-профиля, отказ при нескольких запущенных профилях
и отклонение API с неправильным размером окна.

Источники: [карточка Mistral](https://huggingface.co/mistralai/Mistral-Small-4-119B-2603-NVFP4),
[Spark vLLM](https://github.com/eugr/spark-vllm-docker).
