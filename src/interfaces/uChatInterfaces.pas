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

  /// <summary>Результат выполнения кода в песочнице.</summary>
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
  end;

  ICodeSandbox = interface
    ['{3F1D8A52-9C47-4B0E-A6D1-7E2B5C90F418}']
    /// <summary>Выполняет Python-код на сервере (вызывается из рабочего потока).</summary>
    /// <summary>ANetwork — просьба дать коду интернет; сервер вправе отказать (см. TSandboxResult.Network).</summary>
    function Run(const ACode: string; ANetwork: Boolean): TSandboxResult;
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
      AAllowTools: Boolean; out AToolCalls: TArray<TToolCall>): TChatFinish;
    /// <summary>Список id моделей с сервера (GET /v1/models).</summary>
    function ListModels: TArray<string>;
    procedure Cancel;
    function IsCancelled: Boolean;
    /// <summary>Сумма completion_tokens по кругам запроса; 0, если сервер usage не прислал.</summary>
    function CompletionTokens: Integer;
  end;

  IWebSearch = interface
    ['{5C8E2A19-7B34-4D60-9F1A-B2D6E4C80A73}']
    function Search(const AQuery: string): TArray<TSearchResult>;
    /// <summary>Прерывает текущий и не даёт начать новые запросы.</summary>
    procedure Cancel;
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
    function LoadMessages(AConversationId: Int64): TArray<TChatMessage>;
    procedure AddMessage(AConversationId: Int64; const AMessage: TChatMessage);
    procedure DeleteConversation(AConversationId: Int64);
  end;

implementation

end.
