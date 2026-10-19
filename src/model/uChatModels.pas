unit uChatModels;

interface

type
  TChatRole = (crSystem, crUser, crAssistant, crTool);

  TChatMessage = record
    Role: TChatRole;
    Content: string;
    /// <summary>Для сообщения ассистента с вызовами инструментов: JSON-массив tool_calls.</summary>
    ToolCallsJson: string;
    /// <summary>Для сообщения роли tool: id вызова, на который это ответ.</summary>
    ToolCallId: string;
    /// <summary>Вложение в base64: JPEG у пользователя, JPEG/PNG у ассистента. Сохраняется вместе с сообщением.</summary>
    ImageBase64: string;
    /// <summary>Вложенный PDF пользователя: имя и извлечённый текст (уходит модели вместе с вопросом, в пузыре не показывается).</summary>
    DocName: string;
    DocText: string;
    /// <summary>Файл, созданный ассистентом (PDF): имя и содержимое в base64.</summary>
    FileName: string;
    FileBase64: string;
    class function Create(ARole: TChatRole; const AContent: string): TChatMessage; static;
  end;

  /// <summary>Чем закончилась генерация.</summary>
  TChatFinish = (
    cfComplete,  // модель дошла до конца ответа
    cfStopped,   // остановлено пользователем или сменой диалога
    cfLength,    // ответ обрезан лимитом токенов
    cfAborted,   // ошибка до завершения
    cfToolCalls); // модель просит вызвать инструмент (поиск)

  TChatSettings = record
    BaseUrl: string;
    /// <summary>Пусто = BaseUrl + /images; для LAN: http://10.0.0.231:8010.</summary>
    ImageBaseUrl: string;
    /// <summary>Размер картинки по умолчанию WIDTHxHEIGHT; пусто = 1024x1024. Для правки фото берётся размер фото.</summary>
    ImageSize: string;
    UserName: string;
    Password: string;
    ModelName: string;
    /// <summary>off | low | medium | xhigh (на сервере по умолчанию xhigh, в приложении — medium)</summary>
    ThinkingLevel: string;
    SystemPrompt: string;
    SearchEnabled: Boolean;
    /// <summary>Модель может вызывать run_python (выполнение кода в песочнице на DGX). По умолчанию включено
    /// (личный инструмент); доступ кода в интернет запрашивается у пользователя отдельно.</summary>
    CodeEnabled: Boolean;
  end;

  TToolCall = record
    Id: string;
    Name: string;
    Arguments: string;
  end;

  TSearchResult = record
    Title: string;
    Url: string;
    Snippet: string;
  end;

  /// <summary>Итоги последнего ответа: время до первого текста, общее время, токены, найденные источники.</summary>
  TChatRunInfo = record
    FirstTextMs: Int64;      // -1, если текста не было
    TotalMs: Int64;
    SearchMs: Int64;         // сколько из TotalMs ушло на поиск
    CompletionTokens: Integer; // 0, если сервер не сообщил usage
    Sources: TArray<TSearchResult>;
  end;

  TConversationInfo = record
    Id: Int64;
    Title: string;
    UpdatedAt: TDateTime;
  end;

const
  /// <summary>Заголовок блока источников в сохранённом тексте ответа (по нему блок находят при открытии истории).</summary>
  SOURCES_HEADER = 'Источники:';
  /// <summary>Метка для отображения фото и чтения истории ранних версий без сохранённого JPEG.</summary>
  PHOTO_MARK = '[Фото] ';

function ChatRoleToStr(ARole: TChatRole): string;
/// <summary>Блок «Источники: [n] заголовок — ссылка» — одинаков для базы, контекста модели и копирования.</summary>
function FormatSourcesBlock(const ASources: TArray<TSearchResult>): string;

implementation

uses
  System.SysUtils;

function ChatRoleToStr(ARole: TChatRole): string;
begin
  case ARole of
    crSystem:    Result := 'system';
    crAssistant: Result := 'assistant';
    crTool:      Result := 'tool';
  else
    Result := 'user';
  end;
end;

function FormatSourcesBlock(const ASources: TArray<TSearchResult>): string;
var
  LIndex: Integer;
begin
  if Length(ASources) = 0 then
    Exit('');
  Result := sLineBreak + sLineBreak + SOURCES_HEADER;
  for LIndex := 0 to High(ASources) do
    Result := Result + sLineBreak + Format('[%d] %s — %s',
      [LIndex + 1, ASources[LIndex].Title, ASources[LIndex].Url]);
end;

{ TChatMessage }

class function TChatMessage.Create(ARole: TChatRole; const AContent: string): TChatMessage;
begin
  Result.Role := ARole;
  Result.Content := AContent;
  Result.ToolCallsJson := '';
  Result.ToolCallId := '';
  Result.ImageBase64 := '';
  Result.DocName := '';
  Result.DocText := '';
  Result.FileName := '';
  Result.FileBase64 := '';
end;

end.
