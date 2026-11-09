unit uSharedChatRepository;

interface

uses
  System.SysUtils,
  System.Classes,
  System.Generics.Collections,
  System.SyncObjs,
  System.JSON,
  System.NetEncoding,
  System.DateUtils,
  System.Net.HttpClient,
  System.Net.URLClient,
  uChatModels,
  uChatInterfaces;

type
  TSharedSystemPrompt = record
    Text: string;
    Revision: Int64;
  end;

  /// <summary>Общие чаты на DGX (вкладка «Общие»): тот же IChatRepository, но поверх HTTP к серверу песочницы
  /// ({BaseUrl}/sandbox/shared/...). Идентификаторы диалогов в приложении смещены на SHARED_ID_BASE, файлы и сообщения
  /// лежат на сервере. Каждый вызов блокирует вызывающий поток, пока сетевой запрос идёт в отдельном потоке: на Android сетевой
  /// запрос из главного потока запрещён, а сервис обращается к репозиторию из главного потока.</summary>
  TSharedChatRepository = class(TInterfacedObject, IChatRepository, ISkillStore)
  private
    type
      TCallResult = record
        Status: Integer;
        Body: TBytes;
        Error: string;
      end;
  private
    FSettingsStore: ISettingsStore;
    FKeys: TDictionary<Int64, string>;
    // ревизия каждого открытого чата на момент нашего последнего чтения или записи: по ней сервер отклоняет устаревшие изменения
    FRevisions: TDictionary<Int64, Int64>;
    FLock: TCriticalSection;
    class function ServerId(AId: Int64): Int64; static;
    class function DoExecute(const ASettings: TChatSettings; const AMethod, APath, AContentType: string;
      const ABody: TBytes; ADeflated: Boolean): TCallResult; static;
    function Execute(const AMethod, APath, AContentType: string; const ABody: TBytes; ADeflated: Boolean): TCallResult;
    class function ExecuteWithSettings(const ASettings: TChatSettings; const AMethod, APath, AContentType: string;
      const ABody: TBytes; ADeflated: Boolean): TCallResult; static;
    class function PromptRequest(const ASettings: TChatSettings; AWrite: Boolean; const AText: string;
      ARevision: Int64): TSharedSystemPrompt; static;
    procedure CheckReply(const AReply: TCallResult);
    function CallJson(const AMethod, APath: string; ABody: TJSONObject = nil): TJSONObject;
    procedure Post(const APath: string; ABody: TJSONObject = nil);
    procedure NoteRevision(AConversationId: Int64; AReply: TJSONObject);
    procedure AddExpected(AConversationId: Int64; ABody: TJSONObject);
    procedure PostRevised(AConversationId: Int64; const APath: string; ABody: TJSONObject);
    class function ParseMessage(AItem: TJSONObject): TChatMessage; static;
  public
    class function ReadSystemPrompt(const ASettings: TChatSettings): TSharedSystemPrompt; static;
    class function WriteSystemPrompt(const ASettings: TChatSettings; const AText: string;
      AExpectedRevision: Int64): TSharedSystemPrompt; static;
    constructor Create(const ASettingsStore: ISettingsStore);
    destructor Destroy; override;
    function ListConversations: TArray<TConversationInfo>;
    function CreateConversation(const ATitle: string): Int64;
    procedure RenameConversation(AConversationId: Int64; const ATitle: string);
    function ConversationKey(AConversationId: Int64): string;
    function LoadMessages(AConversationId: Int64): TArray<TChatMessage>;
    procedure AddMessage(AConversationId: Int64; const AMessage: TChatMessage);
    procedure DeleteConversation(AConversationId: Int64);
    function AddFile(AConversationId: Int64; const AName: string; const AData: TBytes): TChatFileRef;
    function LoadFileData(AFileId: Int64): TBytes;
    function LoadWorkspace(AConversationId: Int64; AMaxBytes: Int64; AMaxFiles: Integer;
      out ASkipped: TArray<string>): TArray<TSandboxFile>;
    procedure DeleteLastMessages(AConversationId: Int64; ACount: Integer);
    procedure DeleteUnlinkedFile(AFileId: Int64);
    procedure DeleteUnlinkedFiles(AConversationId: Int64);
    procedure UpdateLastUserMessage(AConversationId: Int64; const AContent: string);
    procedure ReplaceLastUserMessage(AConversationId: Int64; const AContent: string; AAfterCount: Integer);
    function MessageCount(AConversationId: Int64): Integer;
    function LoadSkill(const AName: string; out ABody: string): Boolean;
    function SaveSkill(const AName, ADescription, ABody: string; AOverwrite: Boolean): string;
  end;

implementation

uses
  uChatAuth,
  uChatExceptions,
  uTransferCodec;

const
  CONNECT_TIMEOUT_MS = 8000;
  // файл до 16 МБ по медленному каналу, ответ со всей перепиской с картинками
  RESPONSE_TIMEOUT_MS = 180000;
  // мелкие файлы не сжимаем: выигрыш меньше накладных расходов
  DEFLATE_MIN_BYTES = 8192;
  // непривязанный файл моложе часа не убираем при очистке чата
  UNLINKED_MIN_AGE_SEC = 3600;

{ TSharedChatRepository }

constructor TSharedChatRepository.Create(const ASettingsStore: ISettingsStore);
begin
  inherited Create;
  FSettingsStore := ASettingsStore;
  FKeys := TDictionary<Int64, string>.Create;
  FRevisions := TDictionary<Int64, Int64>.Create;
  FLock := TCriticalSection.Create;
end;

destructor TSharedChatRepository.Destroy;
begin
  FLock.Free;
  FRevisions.Free;
  FKeys.Free;
  inherited;
end;

class function TSharedChatRepository.ServerId(AId: Int64): Int64;
begin
  if not IsSharedConversation(AId) then
    raise EChatException.Create('Это не общий чат');
  Result := AId - SHARED_ID_BASE;
end;

class function TSharedChatRepository.DoExecute(const ASettings: TChatSettings; const AMethod, APath, AContentType: string;
  const ABody: TBytes; ADeflated: Boolean): TCallResult;
var
  LHttp: THTTPClient;
  LRequest: TBytesStream;
  LResponse: TBytesStream;
  LReply: IHTTPResponse;
  LHeaders: TNetHeaders;
  LAuth: string;
  LUrl: string;
begin
  Result := Default(TCallResult);
  LUrl := Trim(ASettings.BaseUrl).TrimRight(['/']) + '/sandbox' + APath;
  LHeaders := [TNetHeader.Create('Accept-Encoding', 'deflate')];
  if AContentType <> '' then
    LHeaders := LHeaders + [TNetHeader.Create('Content-Type', AContentType)];
  if ADeflated then
    LHeaders := LHeaders + [TNetHeader.Create('Content-Encoding', 'deflate')];
  LAuth := BuildAuthHeader(ASettings);
  if LAuth <> '' then
    LHeaders := LHeaders + [TNetHeader.Create('Authorization', LAuth)];

  LHttp := THTTPClient.Create;
  LRequest := TBytesStream.Create(ABody);
  LResponse := TBytesStream.Create;
  try
    LHttp.ConnectionTimeout := CONNECT_TIMEOUT_MS;
    LHttp.ResponseTimeout := RESPONSE_TIMEOUT_MS;
    if APath = '/shared/settings/system-prompt' then
      LHttp.ResponseTimeout := 15000;
    LHttp.HandleRedirects := False;
    if AMethod = 'GET' then
      LReply := LHttp.Get(LUrl, LResponse, LHeaders)
    else if AMethod = 'PUT' then
      LReply := LHttp.Put(LUrl, LRequest, LResponse, LHeaders)
    else
      LReply := LHttp.Post(LUrl, LRequest, LResponse, LHeaders);
    Result.Status := LReply.StatusCode;
    Result.Body := Copy(LResponse.Bytes, 0, LResponse.Size);
    if SameText(LReply.HeaderValue['Content-Encoding'], 'deflate') then
      Result.Body := InflateBytes(Result.Body);
  finally
    LResponse.Free;
    LRequest.Free;
    LHttp.Free;
  end;
end;

function TSharedChatRepository.Execute(const AMethod, APath, AContentType: string; const ABody: TBytes;
  ADeflated: Boolean): TCallResult;
begin
  Result := ExecuteWithSettings(FSettingsStore.Load, AMethod, APath, AContentType, ABody, ADeflated);
end;

class function TSharedChatRepository.ExecuteWithSettings(const ASettings: TChatSettings;
  const AMethod, APath, AContentType: string; const ABody: TBytes; ADeflated: Boolean): TCallResult;
var
  LSettings: TChatSettings;
  LThread: TThread;
  LResult: TCallResult;
begin
  LSettings := ASettings;
  LResult := Default(TCallResult);
  LThread := TThread.CreateAnonymousThread(
    procedure
    begin
      try
        LResult := DoExecute(LSettings, AMethod, APath, AContentType, ABody, ADeflated);
      except
        on E: Exception do
        begin
          LResult.Status := 0;
          LResult.Error := E.Message;
        end;
      end;
    end);
  LThread.FreeOnTerminate := False;
  try
    LThread.Start;
    LThread.WaitFor;
  finally
    LThread.Free;
  end;
  Result := LResult;
end;

class function TSharedChatRepository.PromptRequest(const ASettings: TChatSettings; AWrite: Boolean;
  const AText: string; ARevision: Int64): TSharedSystemPrompt;
var
  LReply: TCallResult;
  LBody: TJSONObject;
  LJson: TJSONValue;
  LBytes: TBytes;
  LMethod, LError: string;
begin
  LMethod := 'GET';
  LBytes := nil;
  if AWrite then
  begin
    LMethod := 'POST';
    LBody := TJSONObject.Create;
    try
      LBody.AddPair('text', AText);
      LBody.AddPair('expected_revision', TJSONNumber.Create(ARevision));
      LBytes := TEncoding.UTF8.GetBytes(LBody.ToJSON);
    finally
      LBody.Free;
    end;
  end;
  LReply := ExecuteWithSettings(ASettings, LMethod, '/shared/settings/system-prompt',
    'application/json; charset=utf-8', LBytes, False);
  if LReply.Error <> '' then
    raise EChatNetworkException.Create('Не удалось загрузить общий системный промпт: ' + LReply.Error);
  LJson := TJSONObject.ParseJSONValue(TEncoding.UTF8.GetString(LReply.Body));
  try
    if LReply.Status <> 200 then
    begin
      LError := 'Ошибка системного промпта (HTTP ' + IntToStr(LReply.Status) + ')';
      if LJson is TJSONObject then
        (LJson as TJSONObject).TryGetValue<string>('error', LError);
      raise EChatHttpException.Create(LReply.Status, LError);
    end;
    Result := Default(TSharedSystemPrompt);
    if not (LJson is TJSONObject) then
      raise EChatException.Create('Некорректный ответ сервера системного промпта');
    if not (LJson as TJSONObject).TryGetValue<string>('text', Result.Text) or
       not (LJson as TJSONObject).TryGetValue<Int64>('revision', Result.Revision) then
      raise EChatException.Create('В ответе нет текста или версии системного промпта');
  finally
    LJson.Free;
  end;
end;

class function TSharedChatRepository.ReadSystemPrompt(const ASettings: TChatSettings): TSharedSystemPrompt;
begin
  Result := PromptRequest(ASettings, False, '', 0);
end;

class function TSharedChatRepository.WriteSystemPrompt(const ASettings: TChatSettings; const AText: string;
  AExpectedRevision: Int64): TSharedSystemPrompt;
begin
  Result := PromptRequest(ASettings, True, AText, AExpectedRevision);
end;

procedure TSharedChatRepository.CheckReply(const AReply: TCallResult);
var
  LJson: TJSONValue;
  LMessage: string;
begin
  if AReply.Error <> '' then
    raise EChatNetworkException.Create('Нет связи с общими чатами: ' + AReply.Error);
  if (AReply.Status >= 200) and (AReply.Status < 300) then
    Exit;
  LMessage := '';
  LJson := TJSONObject.ParseJSONValue(TEncoding.UTF8.GetString(AReply.Body));
  try
    if LJson is TJSONObject then
      (LJson as TJSONObject).TryGetValue<string>('error', LMessage);
  finally
    LJson.Free;
  end;
  case AReply.Status of
    401: raise EChatHttpException.Create(401, 'Сервер отклонил ключ (401)');
    404: raise EChatHttpException.Create(404, 'Общий чат или файл не найден: возможно, удалён с другого устройства (404)');
    409: raise EChatHttpException.Create(409, 'Чат изменён на другом устройстве: обновите его (409)');
    413: raise EChatHttpException.Create(413, 'Слишком большой файл или сообщение для общего чата (413)');
    429: raise EChatHttpException.Create(429, 'Сервер занят, попробуйте позже (429)');
  else
    raise EChatHttpException.Create(AReply.Status, 'Ошибка общих чатов (' + IntToStr(AReply.Status) + '): ' + LMessage);
  end;
end;

function TSharedChatRepository.CallJson(const AMethod, APath: string; ABody: TJSONObject): TJSONObject;
var
  LReply: TCallResult;
  LBytes: TBytes;
  LJson: TJSONValue;
begin
  // у POST тело обязательно: пустой объект
  if ABody <> nil then
    LBytes := TEncoding.UTF8.GetBytes(ABody.ToJSON)
  else
    LBytes := TEncoding.UTF8.GetBytes('{}');
  LReply := Execute(AMethod, APath, 'application/json', LBytes, False);
  CheckReply(LReply);
  LJson := TJSONObject.ParseJSONValue(TEncoding.UTF8.GetString(LReply.Body));
  if not (LJson is TJSONObject) then
  begin
    LJson.Free;
    raise EChatNetworkException.Create('Некорректный ответ сервера общих чатов');
  end;
  Result := LJson as TJSONObject;
end;

procedure TSharedChatRepository.Post(const APath: string; ABody: TJSONObject);
var
  LReply: TJSONObject;
begin
  try
    LReply := CallJson('POST', APath, ABody);
    LReply.Free;
  finally
    ABody.Free;
  end;
end;

procedure TSharedChatRepository.NoteRevision(AConversationId: Int64; AReply: TJSONObject);
var
  LRevision: Int64;
begin
  if not AReply.TryGetValue<Int64>('revision', LRevision) then
    Exit;
  FLock.Enter;
  try
    FRevisions.AddOrSetValue(AConversationId, LRevision);
  finally
    FLock.Leave;
  end;
end;

procedure TSharedChatRepository.AddExpected(AConversationId: Int64; ABody: TJSONObject);
var
  LRevision: Int64;
  LKnown: Boolean;
begin
  FLock.Enter;
  try
    LKnown := FRevisions.TryGetValue(AConversationId, LRevision);
  finally
    FLock.Leave;
  end;
  if LKnown then
    ABody.AddPair('expected_revision', TJSONNumber.Create(LRevision));
end;

procedure TSharedChatRepository.PostRevised(AConversationId: Int64; const APath: string; ABody: TJSONObject);
var
  LReply: TJSONObject;
begin
  try
    AddExpected(AConversationId, ABody);
    LReply := CallJson('POST', APath, ABody);
    try
      NoteRevision(AConversationId, LReply);
    finally
      LReply.Free;
    end;
  finally
    ABody.Free;
  end;
end;

class function TSharedChatRepository.ParseMessage(AItem: TJSONObject): TChatMessage;
var
  LRole: Integer;
  LFiles: TJSONArray;
  LValue: TJSONValue;
  LFile: TJSONObject;
  LRef: TChatFileRef;
begin
  LRole := Ord(crUser);
  AItem.TryGetValue<Integer>('role', LRole);
  Result := TChatMessage.Create(TChatRole(LRole), '');
  AItem.TryGetValue<string>('content', Result.Content);
  AItem.TryGetValue<string>('image_base64', Result.ImageBase64);
  AItem.TryGetValue<string>('doc_name', Result.DocName);
  AItem.TryGetValue<string>('doc_text', Result.DocText);
  AItem.TryGetValue<string>('file_name', Result.FileName);
  AItem.TryGetValue<string>('file_base64', Result.FileBase64);
  AItem.TryGetValue<string>('ref_base64', Result.RefBase64);
  if AItem.TryGetValue<TJSONArray>('files', LFiles) then
    for LValue in LFiles do
    begin
      LFile := LValue as TJSONObject;
      LRef := Default(TChatFileRef);
      LFile.TryGetValue<Int64>('id', LRef.Id);
      LFile.TryGetValue<string>('name', LRef.Name);
      LFile.TryGetValue<Int64>('size', LRef.Size);
      Result.Files := Result.Files + [LRef];
    end;
end;

function TSharedChatRepository.ListConversations: TArray<TConversationInfo>;
var
  LReply: TJSONObject;
  LChats: TJSONArray;
  LValue: TJSONValue;
  LChat: TJSONObject;
  LInfo: TConversationInfo;
  LId: Int64;
  LUpdated: Int64;
begin
  Result := nil;
  LReply := CallJson('GET', '/shared/chats');
  try
    if LReply.TryGetValue<TJSONArray>('chats', LChats) then
      for LValue in LChats do
      begin
        LChat := LValue as TJSONObject;
        LId := 0;
        LUpdated := 0;
        LChat.TryGetValue<Int64>('id', LId);
        LChat.TryGetValue<Int64>('updated_at', LUpdated);
        LInfo := Default(TConversationInfo);
        LInfo.Id := SHARED_ID_BASE + LId;
        LChat.TryGetValue<string>('title', LInfo.Title);
        LInfo.UpdatedAt := UnixToDateTime(LUpdated, False);
        Result := Result + [LInfo];
      end;
  finally
    LReply.Free;
  end;
end;

function TSharedChatRepository.CreateConversation(const ATitle: string): Int64;
var
  LBody: TJSONObject;
  LReply: TJSONObject;
  LId: Int64;
begin
  LBody := TJSONObject.Create;
  try
    LBody.AddPair('title', ATitle);
    LReply := CallJson('POST', '/shared/chats', LBody);
  finally
    LBody.Free;
  end;
  try
    LId := 0;
    LReply.TryGetValue<Int64>('id', LId);
    Result := SHARED_ID_BASE + LId;
    NoteRevision(Result, LReply);
  finally
    LReply.Free;
  end;
end;

procedure TSharedChatRepository.RenameConversation(AConversationId: Int64; const ATitle: string);
var
  LBody: TJSONObject;
begin
  LBody := TJSONObject.Create;
  LBody.AddPair('title', ATitle);
  Post('/shared/chats/' + IntToStr(ServerId(AConversationId)) + '/rename', LBody);
end;

function TSharedChatRepository.ConversationKey(AConversationId: Int64): string;
var
  LReply: TJSONObject;
begin
  FLock.Enter;
  try
    if FKeys.TryGetValue(AConversationId, Result) then
      Exit;
  finally
    FLock.Leave;
  end;
  LReply := CallJson('GET', '/shared/chats/' + IntToStr(ServerId(AConversationId)));
  try
    Result := '';
    LReply.TryGetValue<string>('key', Result);
  finally
    LReply.Free;
  end;
  if Result <> '' then
  begin
    FLock.Enter;
    try
      FKeys.AddOrSetValue(AConversationId, Result);
    finally
      FLock.Leave;
    end;
  end;
end;

function TSharedChatRepository.LoadMessages(AConversationId: Int64): TArray<TChatMessage>;
var
  LReply: TJSONObject;
  LItems: TJSONArray;
  LValue: TJSONValue;
begin
  Result := nil;
  LReply := CallJson('GET', '/shared/chats/' + IntToStr(ServerId(AConversationId)) + '/messages?after=0');
  try
    if LReply.TryGetValue<TJSONArray>('messages', LItems) then
      for LValue in LItems do
        Result := Result + [ParseMessage(LValue as TJSONObject)];
    NoteRevision(AConversationId, LReply);
  finally
    LReply.Free;
  end;
end;

procedure TSharedChatRepository.AddMessage(AConversationId: Int64; const AMessage: TChatMessage);
var
  LBody: TJSONObject;
  LFiles: TJSONArray;
  LFile: TChatFileRef;
  LPath: string;
  LAttempt: Integer;
  LReply: TJSONObject;
begin
  LPath := '/shared/chats/' + IntToStr(ServerId(AConversationId)) + '/messages';
  // client_msg_id делает повтор безопасным: если ответ потерялся, второе сообщение не создаётся
  LBody := TJSONObject.Create;
  try
    LBody.AddPair('role', TJSONNumber.Create(Ord(AMessage.Role)));
    LBody.AddPair('content', AMessage.Content);
    if AMessage.ImageBase64 <> '' then
      LBody.AddPair('image_base64', AMessage.ImageBase64);
    if AMessage.DocName <> '' then
      LBody.AddPair('doc_name', AMessage.DocName);
    if AMessage.DocText <> '' then
      LBody.AddPair('doc_text', AMessage.DocText);
    if AMessage.FileName <> '' then
      LBody.AddPair('file_name', AMessage.FileName);
    if AMessage.FileBase64 <> '' then
      LBody.AddPair('file_base64', AMessage.FileBase64);
    if AMessage.RefBase64 <> '' then
      LBody.AddPair('ref_base64', AMessage.RefBase64);
    LFiles := TJSONArray.Create;
    LBody.AddPair('files', LFiles);
    for LFile in AMessage.Files do
      LFiles.AddElement(TJSONNumber.Create(LFile.Id));
    LBody.AddPair('client_msg_id', TGUID.NewGuid.ToString.Replace('{', '').Replace('}', ''));
    AddExpected(AConversationId, LBody);
    for LAttempt := 1 to 2 do
      try
        LReply := CallJson('POST', LPath, LBody);
        try
          NoteRevision(AConversationId, LReply);
        finally
          LReply.Free;
        end;
        Break;
      except
        on E: EChatHttpException do
          raise;
        on E: EChatNetworkException do
          if LAttempt = 2 then
            raise;
      end;
  finally
    LBody.Free;
  end;
end;

procedure TSharedChatRepository.DeleteConversation(AConversationId: Int64);
begin
  Post('/shared/chats/' + IntToStr(ServerId(AConversationId)) + '/delete');
  FLock.Enter;
  try
    FKeys.Remove(AConversationId);
  finally
    FLock.Leave;
  end;
end;

function TSharedChatRepository.AddFile(AConversationId: Int64; const AName: string; const AData: TBytes): TChatFileRef;
var
  LPath: string;
  LBody: TBytes;
  LDeflated: Boolean;
  LReply: TCallResult;
  LJson: TJSONValue;
begin
  LPath := '/shared/chats/' + IntToStr(ServerId(AConversationId)) + '/files?name=' + TNetEncoding.URL.Encode(AName);
  LBody := AData;
  LDeflated := False;
  if (Length(AData) >= DEFLATE_MIN_BYTES) and IsCompressibleName(AName) then
  begin
    LBody := DeflateBytes(AData);
    LDeflated := True;
  end;
  LReply := Execute('PUT', LPath, 'application/octet-stream', LBody, LDeflated);
  CheckReply(LReply);
  Result := Default(TChatFileRef);
  LJson := TJSONObject.ParseJSONValue(TEncoding.UTF8.GetString(LReply.Body));
  try
    if not (LJson is TJSONObject) then
      raise EChatNetworkException.Create('Некорректный ответ сервера общих чатов');
    (LJson as TJSONObject).TryGetValue<Int64>('id', Result.Id);
    Result.Name := AName;
    Result.Size := Length(AData);
  finally
    LJson.Free;
  end;
end;

function TSharedChatRepository.LoadFileData(AFileId: Int64): TBytes;
var
  LReply: TCallResult;
begin
  LReply := Execute('GET', '/shared/files/' + IntToStr(AFileId), '', nil, False);
  CheckReply(LReply);
  Result := LReply.Body;
end;

function TSharedChatRepository.LoadWorkspace(AConversationId: Int64; AMaxBytes: Int64; AMaxFiles: Integer;
  out ASkipped: TArray<string>): TArray<TSandboxFile>;
var
  LReply: TJSONObject;
  LItems: TJSONArray;
  LValue: TJSONValue;
  LItem: TJSONObject;
  LFile: TSandboxFile;
begin
  Result := nil;
  ASkipped := nil;
  LReply := CallJson('GET', '/shared/chats/' + IntToStr(ServerId(AConversationId)) + '/workspace?max_bytes=' +
    IntToStr(AMaxBytes) + '&max_files=' + IntToStr(AMaxFiles));
  try
    if LReply.TryGetValue<TJSONArray>('files', LItems) then
      for LValue in LItems do
      begin
        LItem := LValue as TJSONObject;
        // содержимое не скачиваем: песочница возьмёт файл из хранилища общих чатов по хешу
        LFile := Default(TSandboxFile);
        LItem.TryGetValue<string>('name', LFile.Name);
        LItem.TryGetValue<string>('sha256', LFile.Sha256);
        LItem.TryGetValue<Int64>('size', LFile.Size);
        Result := Result + [LFile];
      end;
    if LReply.TryGetValue<TJSONArray>('skipped', LItems) then
      for LValue in LItems do
        ASkipped := ASkipped + [LValue.Value];
  finally
    LReply.Free;
  end;
end;

procedure TSharedChatRepository.DeleteLastMessages(AConversationId: Int64; ACount: Integer);
var
  LBody: TJSONObject;
begin
  if ACount <= 0 then
    Exit;
  LBody := TJSONObject.Create;
  LBody.AddPair('count', TJSONNumber.Create(ACount));
  PostRevised(AConversationId, '/shared/chats/' + IntToStr(ServerId(AConversationId)) + '/delete_last', LBody);
end;

procedure TSharedChatRepository.DeleteUnlinkedFile(AFileId: Int64);
begin
  Post('/shared/files/' + IntToStr(AFileId) + '/delete_unlinked');
end;

procedure TSharedChatRepository.DeleteUnlinkedFiles(AConversationId: Int64);
var
  LBody: TJSONObject;
begin
  // только давние остатки: свежие файлы могут принадлежать ответу, который сейчас идёт на другом устройстве
  LBody := TJSONObject.Create;
  LBody.AddPair('min_age', TJSONNumber.Create(UNLINKED_MIN_AGE_SEC));
  Post('/shared/chats/' + IntToStr(ServerId(AConversationId)) + '/delete_unlinked', LBody);
end;

procedure TSharedChatRepository.UpdateLastUserMessage(AConversationId: Int64; const AContent: string);
begin
  ReplaceLastUserMessage(AConversationId, AContent, 0);
end;

procedure TSharedChatRepository.ReplaceLastUserMessage(AConversationId: Int64; const AContent: string; AAfterCount: Integer);
var
  LBody: TJSONObject;
begin
  LBody := TJSONObject.Create;
  LBody.AddPair('content', AContent);
  LBody.AddPair('drop_after', TJSONNumber.Create(AAfterCount));
  PostRevised(AConversationId, '/shared/chats/' + IntToStr(ServerId(AConversationId)) + '/update_last_user', LBody);
end;

function TSharedChatRepository.LoadSkill(const AName: string; out ABody: string): Boolean;
var
  LReply: TJSONObject;
begin
  ABody := '';
  Result := False;
  try
    LReply := CallJson('GET', '/shared/skills/' + AName);
  except
    on E: EChatHttpException do
      // нет такого скилла или имя не годится для скилла (например, это путь «/etc/hosts»)
      if (E.StatusCode = 404) or (E.StatusCode = 400) then
        Exit
      else
        raise;
  end;
  try
    Result := LReply.TryGetValue<string>('body', ABody) and (ABody <> '');
  finally
    LReply.Free;
  end;
end;

function TSharedChatRepository.SaveSkill(const AName, ADescription, ABody: string; AOverwrite: Boolean): string;
var
  LBody: TJSONObject;
begin
  Result := '';
  LBody := TJSONObject.Create;
  try
    LBody.AddPair('description', ADescription);
    LBody.AddPair('body', ABody);
    LBody.AddPair('overwrite', TJSONBool.Create(AOverwrite));
    try
      CallJson('POST', '/shared/skills/' + AName, LBody).Free;
    except
      on E: EChatHttpException do
        if E.StatusCode = 409 then
          Result := 'Скилл с таким именем уже есть.'
        else
          Result := E.Message;
      on E: EChatNetworkException do
        Result := E.Message;
    end;
  finally
    LBody.Free;
  end;
end;

function TSharedChatRepository.MessageCount(AConversationId: Int64): Integer;
var
  LReply: TJSONObject;
begin
  // номера сообщений идут подряд, поэтому последний номер равен их числу
  LReply := CallJson('GET', '/shared/chats/' + IntToStr(ServerId(AConversationId)));
  try
    Result := 0;
    LReply.TryGetValue<Integer>('last_seq', Result);
  finally
    LReply.Free;
  end;
end;

end.
