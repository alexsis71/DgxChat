unit uChatModels;

interface

type
  TChatRole = (crSystem, crUser, crAssistant, crTool);

  /// <summary>Файл диалога: вложение пользователя или результат работы кода. Содержимое лежит в базе, в сообщении — ссылка.</summary>
  TChatFileRef = record
    Id: Int64;
    Name: string;
    Size: Int64;
  end;

  TChatMessage = record
    Role: TChatRole;
    Content: string;
    /// <summary>Размышления текущего шага: возвращаются модели вместе с tool_calls, в базу истории не записываются.</summary>
    ReasoningContent: string;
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
    /// <summary>Файлы сообщения: вложения пользователя (для кода в песочнице) или файлы, созданные кодом ассистента.</summary>
    Files: TArray<TChatFileRef>;
    /// <summary>Образец для правки через sd-server в исходном виде (PNG с прозрачностью, полный размер). Модели не
    /// отправляется: для vision служит ImageBase64 (уменьшенный JPEG). Пусто — образцом служит ImageBase64.</summary>
    RefBase64: string;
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
    ImageBackend: string;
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
    /// <summary>Ответ оборван лимитом запусков кода или кругов инструментов: работу можно продолжить новым сообщением.</summary>
    LimitReached: Boolean;
  end;

  TConversationInfo = record
    Id: Int64;
    Title: string;
    UpdatedAt: TDateTime;
  end;

const
  /// <summary>Смещение идентификаторов общих чатов (см. IsSharedConversation); локальные номера до него не доходят.</summary>
  SHARED_ID_BASE = Int64(1000000000000);
  /// <summary>Заголовок блока источников в сохранённом тексте ответа (по нему блок находят при открытии истории).</summary>
  SOURCES_HEADER = 'Источники:';
  /// <summary>Метка для отображения фото и чтения истории ранних версий без сохранённого JPEG.</summary>
  PHOTO_MARK = '[Фото] ';

function ChatRoleToStr(ARole: TChatRole): string;
/// <summary>Список файлов сообщения в JSON для базы: [{"id":1,"name":"a.csv","size":123}].</summary>
function ChatFilesToJson(const AFiles: TArray<TChatFileRef>): string;
function ChatFilesFromJson(const AJson: string): TArray<TChatFileRef>;
/// <summary>«512 Б», «12 КБ», «3,4 МБ».</summary>
function FormatFileSize(ASize: Int64): string;
/// <summary>Файл-картинка по расширению (.jpg, .jpeg, .png, .webp, .gif).</summary>
function IsImageFileName(const AName: string): Boolean;
/// <summary>Служебный файл кода (имя начинается с «_», например _helpers.py, _cache_data.pkl): сервер хранит его в сессии
/// диалога и подкладывает коду в следующих запусках, клиенту он не возвращается. Если всё же пришёл (старый сервер, запрос
/// без сессии), пользователю не показывается.</summary>
function IsHiddenFileName(const AName: string): Boolean;
/// <summary>Общий чат на DGX (вкладка «Общие»): его идентификатор в приложении — номер на сервере плюс SHARED_ID_BASE, поэтому
/// не пересекается с номерами локальных диалогов и по нему видно, в каком хранилище диалог.</summary>
function IsSharedConversation(AId: Int64): Boolean;
/// <summary>Блок «Источники: [n] заголовок — ссылка» — одинаков для базы, контекста модели и копирования.</summary>
function FormatSourcesBlock(const ASources: TArray<TSearchResult>): string;

implementation

uses
  System.SysUtils,
  System.JSON;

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

function ChatFilesToJson(const AFiles: TArray<TChatFileRef>): string;
var
  LArray: TJSONArray;
  LItem: TJSONObject;
  LFile: TChatFileRef;
begin
  if Length(AFiles) = 0 then
    Exit('');
  LArray := TJSONArray.Create;
  try
    for LFile in AFiles do
    begin
      LItem := TJSONObject.Create;
      LItem.AddPair('id', TJSONNumber.Create(LFile.Id));
      LItem.AddPair('name', LFile.Name);
      LItem.AddPair('size', TJSONNumber.Create(LFile.Size));
      LArray.AddElement(LItem);
    end;
    Result := LArray.ToJSON;
  finally
    LArray.Free;
  end;
end;

function ChatFilesFromJson(const AJson: string): TArray<TChatFileRef>;
var
  LValue: TJSONValue;
  LItem: TJSONValue;
  LFile: TChatFileRef;
begin
  Result := nil;
  if AJson = '' then
    Exit;
  LValue := TJSONObject.ParseJSONValue(AJson);
  try
    if not (LValue is TJSONArray) then
      Exit;
    for LItem in TJSONArray(LValue) do
    begin
      LFile := Default(TChatFileRef);
      if LItem.TryGetValue<Int64>('id', LFile.Id) and LItem.TryGetValue<string>('name', LFile.Name) then
      begin
        LItem.TryGetValue<Int64>('size', LFile.Size);
        Result := Result + [LFile];
      end;
    end;
  finally
    LValue.Free;
  end;
end;

function IsImageFileName(const AName: string): Boolean;
var
  LExt: string;
begin
  LExt := LowerCase(ExtractFileExt(AName));
  Result := (LExt = '.jpg') or (LExt = '.jpeg') or (LExt = '.png') or (LExt = '.webp') or (LExt = '.gif');
end;

function IsSharedConversation(AId: Int64): Boolean;
begin
  Result := AId >= SHARED_ID_BASE;
end;

function IsHiddenFileName(const AName: string): Boolean;
begin
  Result := AName.StartsWith('_');
end;

function FormatFileSize(ASize: Int64): string;
begin
  if ASize < 1024 then
    Result := Format('%d Б', [ASize])
  else if ASize < 1024 * 1024 then
    Result := Format('%d КБ', [Round(ASize / 1024)])
  else
    Result := FormatFloat('0.0', ASize / (1024 * 1024)) + ' МБ';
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
  Result.ReasoningContent := '';
  Result.ToolCallsJson := '';
  Result.ToolCallId := '';
  Result.ImageBase64 := '';
  Result.DocName := '';
  Result.DocText := '';
  Result.FileName := '';
  Result.FileBase64 := '';
  Result.Files := nil;
  Result.RefBase64 := '';
end;

end.
