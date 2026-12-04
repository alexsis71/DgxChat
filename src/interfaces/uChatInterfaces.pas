unit uChatInterfaces;

interface

uses
  System.SysUtils,
  uChatModels, uImageGeneration;

type
  TChatDeltaProc = reference to procedure(const ADelta: string);
  TChatDoneProc = reference to procedure(AFinish: TChatFinish; const AError: string);

  TGeneratedImageProc = reference to procedure(const ABase64: string; AFinal: Boolean);

  TImageProgressProc = reference to procedure(const AStatus: string; AStep, ATotal: Integer);

  IImageGenerator = interface
    ['{C6E39C3C-7000-4A31-8A89-9AE1A8813C35}']
    function Generate(const AOptions: TImageGenerationOptions;
      const AProgress: TImageProgressProc; const AImage: TGeneratedImageProc): string;
    procedure Cancel;
    function IsCancelled: Boolean;
  end;

  /// <summary>Файл рабочего каталога песочницы: имя (с подкаталогами через «/») и содержимое.</summary>
  TSandboxFile = record
    Name: string;
    Data: TBytes;
    /// <summary>Файл общего чата: содержимое лежит на сервере, песочница берёт его по хешу; Data пусто.</summary>
    Sha256: string;
    Size: Int64;
  end;

  /// <summary>Результат выполнения инструмента в песочнице.</summary>
  TSandboxResult = record
    /// <summary>ok | runtime_error | timeout | resource_limit.</summary>
    Status: string;
    StdOut: string;
    StdErr: string;
    Truncated: Boolean;
    ExitCode: Integer;
    TimedOut: Boolean;
    DurationMs: Integer;
    /// <summary>Выполнение отменено пользователем: результата нет.</summary>
    Cancelled: Boolean;
    /// <summary>Модель просила интернет для этого запуска (и пользователь разрешил).</summary>
    NetworkRequested: Boolean;
    /// <summary>Контейнер реально был с сетью (решает сервер: режим --network-on-request или --allow-network).</summary>
    Network: Boolean;
    /// <summary>Файлы, которые код создал или изменил в рабочем каталоге.</summary>
    Files: TArray<TSandboxFile>;
    /// <summary>Файлы, не вошедшие в ответ из-за размера, в виде «имя (размер)».</summary>
    SkippedFiles: TArray<string>;
    /// <summary>Снимок браузера для текущего цикла модели (не история сообщений).</summary>
    VisionBase64: string;
  end;

  IBrowserSandbox = interface
    ['{8D7F5E42-33C8-4E63-BF42-6CF61400E4D7}']
    function Browse(const AArguments: string; ANetwork: Boolean): TSandboxResult;
  end;

  IAudioSandbox = interface
    ['{CC337A98-6364-4B92-9A24-D3DA8C3BFF62}']
    function Transcribe(const AFile: TSandboxFile; const ALanguage: string): string;
  end;

  TPipPlan = record
    Id, State, Error: string;
    Pins: TArray<string>;
    DownloadBytes, InstalledBytes: Int64;
    Expires: Double;
  end;

  /// <summary>Асинхронная установка: только точный набор версий из плана после решения пользователя.</summary>
  IPipInstaller = interface
    ['{AC02507C-77BA-494C-AD03-41C983AF341E}']
    function PreparePackages(const APackages: TArray<string>): TPipPlan;
    function PollPackages(const AId: string): TPipPlan;
    function DecidePackages(const AId: string; AApprove, ARemember: Boolean): TPipPlan;
    procedure CancelPackages(const AId: string);
  end;

  ICodeSandbox = interface
    ['{3F1D8A52-9C47-4B0E-A6D1-7E2B5C90F418}']
    /// <summary>Выполняет Python-код на сервере (вызывается из рабочего потока).</summary>
    /// <summary>ANetwork — просьба дать коду интернет; сервер вправе отказать (см. TSandboxResult.Network).</summary>
    /// <summary>AFiles — файлы диалога: они кладутся в рабочий каталог перед запуском.</summary>
    function Run(const ACode: string; ANetwork: Boolean; const AFiles: TArray<TSandboxFile>): TSandboxResult;
    /// <summary>Обработчик строки состояния («Загружаю файлы: 1 из 2…»); вызывается из любого потока.</summary>
    procedure SetStatusHandler(const AHandler: TProc<string>);
    /// <summary>Ключ сессии диалога на сервере: служебные файлы кода (имя с «_») живут там между запусками и клиенту
    /// не возвращаются. Пустая строка — без сессии.</summary>
    procedure SetSession(const AKey: string);
    /// <summary>Активные скиллы: сервер добавляет их файлы в .skills перед каждым запуском.</summary>
    procedure SetSkills(const ANames: TArray<string>);
    /// <summary>True: следующий запуск выполняет команду bash (run_bash), а не код Python.</summary>
    procedure SetShell(AEnabled: Boolean);
    /// <summary>Просьба модели о времени выполнения в секундах (0 — по умолчанию); сервер ограничивает её сверху.</summary>
    procedure SetTimeout(ASeconds: Integer);
    procedure Cancel;
  end;

  /// <summary>Картинка, найденная на странице.</summary>
  TPageImage = record
    Url: string;
    Alt: string;
  end;

  /// <summary>Страница, прочитанная по ссылке: текст без разметки.</summary>
  TFetchedPage = record
    /// <summary>Адрес после переходов по редиректам.</summary>
    Url: string;
    Title: string;
    Text: string;
    /// <summary>Страница или документ длиннее, чем взято.</summary>
    Truncated: Boolean;
    /// <summary>Картинки страницы (og:image и <img>), до 20.</summary>
    Images: TArray<TPageImage>;
  end;

  /// <summary>Картинка, скачанная по ссылке и приведённая сервером к JPEG или PNG.</summary>
  TFetchedImage = record
    Url: string;
    /// <summary>Имя файла вида «имя-хеш.jpg»: уникально для ссылки.</summary>
    Name: string;
    Mime: string;
    Width: Integer;
    Height: Integer;
    /// <summary>Для показа пользователю (сторона до 2048).</summary>
    Base64: string;
    /// <summary>Уменьшенный JPEG для модели (сторона до 1280, до 1,5 МБ).</summary>
    VisionBase64: string;
    /// <summary>Только у снимков страниц: номер этой части, сколько всего частей и высота страницы в пикселях.</summary>
    Part: Integer;
    Parts: Integer;
    PageHeight: Integer;
  end;

  IPageFetcher = interface
    ['{4D7A1E93-2B58-4C06-A3F4-91E8C5B07D26}']
    /// <summary>Скачивает страницу на сервере и возвращает её текст (вызывается из рабочего потока).</summary>
    function Fetch(const AUrl: string): TFetchedPage;
    /// <summary>Скачивает картинку на сервере и возвращает её готовой к показу (вызывается из рабочего потока).</summary>
    function FetchImage(const AUrl: string): TFetchedImage;
    /// <summary>Снимок публичной страницы, часть APart (с 1) по 1600 пикселей высоты; вызывается из рабочего потока.</summary>
    function Screenshot(const AUrl: string; APart: Integer): TFetchedImage;
    procedure Cancel;
  end;

  /// <summary>Текст, извлечённый из PDF на сервере.</summary>
  TPdfExtract = record
    Pages: Integer;
    /// <summary>Сколько символов текста нашлось в документе (0 у сканов без текстового слоя).</summary>
    Chars: Integer;
    Text: string;
    Truncated: Boolean;
  end;

  IPdfService = interface
    ['{8B2E4C71-5A39-4F6D-B1E0-2D7C9A4F6E53}']
    /// <summary>Извлекает текст из PDF (рабочий поток).</summary>
    function Extract(const APdf: TBytes): TPdfExtract;
    /// <summary>Создаёт PDF из простого markdown; возвращает байты файла (рабочий поток).</summary>
    function Render(const ATitle, AContent: string): TBytes;
    procedure Cancel;
  end;

  TGeneratedFileProc = reference to procedure(const AName, ABase64: string);

  IChatClient = interface
    ['{6E0B2C1A-7D44-4B8E-9A52-3C1F5D7A9E01}']
    /// <summary>Отправляет историю и стримит ответ кусками через ADelta (вызывается из рабочего потока).</summary>
    /// <summary>ADelta — куски ответа, AReasoning — куски размышлений модели (если thinking включён).</summary>
    /// <summary>AAllowTools=False — не объявлять инструменты (последний круг после поиска). AToolCalls заполняется при cfToolCalls.</summary>
    function StreamChat(const AMessages: TArray<TChatMessage>; const ADelta, AReasoning: TChatDeltaProc;
      AAllowTools: Boolean; out AToolCalls: TArray<TToolCall>; const AStatus: TChatDeltaProc = nil): TChatFinish;
    /// <summary>Список id моделей с сервера (GET /v1/models).</summary>
    function ListModels: TArray<string>;
    procedure Cancel;
    function IsCancelled: Boolean;
    /// <summary>Сумма completion_tokens по кругам запроса; 0, если сервер usage не прислал.</summary>
    function CompletionTokens: Integer;
    /// <summary>Текст и reasoning последнего шага: для полного assistant-сообщения перед результатами инструментов.</summary>
    function LastAssistantMessage: TChatMessage;
  end;

  IWebSearch = interface
    ['{5C8E2A19-7B34-4D60-9F1A-B2D6E4C80A73}']
    function Search(const AQuery: string): TArray<TSearchResult>;
    /// <summary>Прерывает текущий и не даёт начать новые запросы.</summary>
    procedure Cancel;
  end;

  /// <summary>Скиллы пользователя: сохранённые инструкции, которые вызываются словом /имя в начале сообщения.
  /// Лежат на DGX и одинаковы для всех устройств. Вызовы блокирующие: из главного потока допустимы только короткие.</summary>
  ISkillStore = interface
    ['{7A3C5E19-4D82-4B6F-9E07-1C8D2F5A6B34}']
    /// <summary>Текст скилла; False — такого скилла нет. Сетевые сбои — исключением.</summary>
    function LoadSkill(const AName: string; out ABody: string): Boolean;
    /// <summary>Сохраняет скилл; пустая строка — готово, иначе текст ошибки (в том числе «имя занято»).</summary>
    function SaveSkill(const AName, ADescription, ABody: string; AOverwrite: Boolean): string;
  end;

  ISettingsStore = interface
    ['{2B7D9F40-1C35-4E6A-8D13-A94E0B6C7F02}']
    function Load: TChatSettings;
    procedure Save(const ASettings: TChatSettings);
  end;

  IChatRepository = interface
    ['{9A41C6E2-0B7F-4D35-8E19-5F2A7C3B1D04}']
    function ListConversations: TArray<TConversationInfo>;
    function CreateConversation(const ATitle: string): Int64;
    procedure RenameConversation(AConversationId: Int64; const ATitle: string);
    /// <summary>Устойчивый ключ диалога для сессии песочницы: id и время создания (id после переустановки приложения
    /// повторяются, а время — нет).</summary>
    function ConversationKey(AConversationId: Int64): string;
    function LoadMessages(AConversationId: Int64): TArray<TChatMessage>;
    /// <summary>Сообщение вместе со своими файлами (AMessage.Files): они привязываются к нему.</summary>
    procedure AddMessage(AConversationId: Int64; const AMessage: TChatMessage);
    procedure DeleteConversation(AConversationId: Int64);
    /// <summary>Сохраняет файл диалога; к сообщению он привязывается в AddMessage (по Id из результата).</summary>
    function AddFile(AConversationId: Int64; const AName: string; const AData: TBytes): TChatFileRef;
    function LoadFileData(AFileId: Int64): TBytes;
    /// <summary>Рабочий каталог диалога для песочницы: последняя версия каждого файла из живых сообщений.
    /// Берутся самые новые, пока влезают в AMaxBytes и AMaxFiles (столько принимает песочница); не вошедшие
    /// возвращаются в ASkipped как «имя (размер)».</summary>
    function LoadWorkspace(AConversationId: Int64; AMaxBytes: Int64; AMaxFiles: Integer;
      out ASkipped: TArray<string>): TArray<TSandboxFile>;
    /// <summary>Удаляет ACount последних сообщений диалога (вместе с их файлами).</summary>
    procedure DeleteLastMessages(AConversationId: Int64; ACount: Integer);
    /// <summary>Удаляет файл, ещё не привязанный к сообщению (вытесненная версия или остаток неудачного сохранения).</summary>
    procedure DeleteUnlinkedFile(AFileId: Int64);
    /// <summary>Удаляет все непривязанные файлы диалога: вызывается, когда в диалоге нет идущего запроса.</summary>
    procedure DeleteUnlinkedFiles(AConversationId: Int64);
    /// <summary>Заменяет текст последнего сообщения пользователя (правка вопроса).</summary>
    procedure UpdateLastUserMessage(AConversationId: Int64; const AContent: string);
    /// <summary>Правка последнего вопроса и удаление AAfterCount сообщений после него одной операцией: в общем чате она
    /// атомарна и отклоняется, если чат изменили с другого устройства.</summary>
    procedure ReplaceLastUserMessage(AConversationId: Int64; const AContent: string; AAfterCount: Integer);
    /// <summary>Сколько сообщений в диалоге: перед отправкой в общем чате по нему видно, что другое устройство добавило свои.</summary>
    function MessageCount(AConversationId: Int64): Integer;
  end;

/// <summary>Размер файла рабочего каталога: байты в памяти или размер файла общего чата, лежащего на сервере.</summary>
function SandboxFileSize(const AFile: TSandboxFile): Int64;

implementation

function SandboxFileSize(const AFile: TSandboxFile): Int64;
begin
  if (Length(AFile.Data) = 0) and (AFile.Sha256 <> '') then
    Result := AFile.Size
  else
    Result := Length(AFile.Data);
end;

end.
