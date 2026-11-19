# DGX Chat

Личный чат-клиент на Delphi 13 (FMX) для Android и Windows к модели на вашем DGX: потоковые ответы с markdown, размышления,
история с названиями по смыслу, поиск и чтение страниц, снимки веб-страниц, фото, генерация картинок, выполнение кода и
команд bash в песочнице, работа с файлами, PDF (в том числе сканы с распознаванием текста). В Delphi и Web генерация и правка изображений используют
[ComfyUI с Qwen‑Image‑2.1‑Turbo NVFP4](docs/IMAGE_GENERATION.md), на DGX сохранён профиль sd-server с Q8_0 для отката.

Полная документация в [docs/README.md](docs/README.md): возможности и настройки, [архитектура](docs/ARCHITECTURE.md),
[эксплуатация и разбор неисправностей](docs/OPERATIONS.md), описания функций.

Быстрый старт: открыть `DgxChat.dproj` в RAD Studio 13 (Win32 или Android64), указать адрес и ключ в настройках;
для телефона Huawei: `powershell -File tools\deploy-phone.ps1`.
