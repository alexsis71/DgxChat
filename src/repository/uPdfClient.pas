unit uPdfClient;

interface

uses
  System.SysUtils,
  System.Character,
  System.Classes,
  System.JSON,
  System.SyncObjs,
  System.NetEncoding,
  System.Net.HttpClient,
  System.Net.URLClient,
  uChatModels,
  uChatInterfaces,
  uChatExceptions;

type
  /// <summary>Чтение и создание PDF на сервере: POST {BaseUrl}/sandbox/pdf/extract и /sandbox/pdf/create.
  /// Разбор файла и вёрстка идут в изолированном контейнере без сети.</summary>
  TPdfClient = class(TInterfacedObject, IPdfService)
  private
    FSettings: TChatSettings;
    FCancelFlag: Integer;
    function IsCancelled: Boolean;
    procedure HandleReceiveData(const Sender: TObject; AContentLength, AReadCount: Int64;
      var AAbort: Boolean);
    function Post(const APath, ABody: string; ATimeoutMs: Integer): TJSONObject;
  public
    constructor Create(const ASettings: TChatSettings);
    function Extract(const APdf: TBytes): TPdfExtract;
    function Render(const ATitle, AContent: string): TBytes;
    procedure Cancel;
  end;

/// <summary>Достаёт title и content из аргументов вызова create_pdf.</summary>
procedure ParsePdfToolArgs(const AArguments: string; out ATitle, AContent: string);
/// <summary>Безопасное имя файла по заголовку документа: только буквы, цифры, пробел, «_» и «-».</summary>
function SafePdfFileName(const ATitle: string): string;

const
  /// <summary>Максимальный размер PDF, отправляемого на разбор.</summary>
  MAX_PDF_BYTES = 16 * 1024 * 1024;
  /// <summary>Сколько символов документа попадает в контекст модели.</summary>
  MAX_DOC_CHARS = 60000;

implementation

uses
  uChatAuth;

const
  EXTRACT_TIMEOUT_MS = 60000;
  RENDER_TIMEOUT_MS = 60000;

procedure ParsePdfToolArgs(const AArguments: string; out ATitle, AContent: string);
var
  LJson: TJSONValue;
begin
  ATitle := '';
  AContent := '';
  LJson := TJSONObject.ParseJSONValue(AArguments);
  try
    if LJson <> nil then
    begin
      LJson.TryGetValue<string>('title', ATitle);
      LJson.TryGetValue<string>('content', AContent);
    end;
  finally
    LJson.Free;
  end;
  ATitle := Trim(ATitle);
  if Trim(AContent) = '' then
    AContent := '';
end;

function SafePdfFileName(const ATitle: string): string;
var
  LChar: Char;
begin
  Result := '';
  for LChar in Trim(ATitle) do
    if LChar.IsLetterOrDigit or (LChar = ' ') or (LChar = '_') or (LChar = '-') then
      Result := Result + LChar;
  Result := Trim(Result).Replace(' ', '_');
  if Result.Length > 60 then
    Result := Result.Substring(0, 60);
  if Result = '' then
    Result := 'document';
  Result := Result + '.pdf';
end;

{ TPdfClient }

constructor TPdfClient.Create(const ASettings: TChatSettings);
begin
  inherited Create;
  FSettings := ASettings;
end;

procedure TPdfClient.Cancel;
begin
  TInterlocked.Exchange(FCancelFlag, 1);
end;

function TPdfClient.IsCancelled: Boolean;
begin
  Result := TInterlocked.CompareExchange(FCancelFlag, 0, 0) <> 0;
end;

procedure TPdfClient.HandleReceiveData(const Sender: TObject; AContentLength,
  AReadCount: Int64; var AAbort: Boolean);
begin
  AAbort := IsCancelled;
end;

function TPdfClient.Post(const APath, ABody: string; ATimeoutMs: Integer): TJSONObject;
var
  LHttp: THTTPClient;
  LResponse: IHTTPResponse;
  LRequestBody: TStringStream;
  LHeaders: TNetHeaders;
  LAuth: string;
  LJson: TJSONValue;
  LReason: string;
begin
  Result := nil;
  LHeaders := [TNetHeader.Create('Content-Type', 'application/json')];
  LAuth := BuildAuthHeader(FSettings);
  if LAuth <> '' then
    LHeaders := LHeaders + [TNetHeader.Create('Authorization', LAuth)];

  LRequestBody := TStringStream.Create(ABody, TEncoding.UTF8);
  LHttp := THTTPClient.Create;
  try
    LHttp.ConnectionTimeout := 5000;
    LHttp.ResponseTimeout := ATimeoutMs;
    LHttp.HandleRedirects := False;
    LHttp.OnReceiveData := HandleReceiveData;
    try
      LResponse := LHttp.Post(Trim(FSettings.BaseUrl).TrimRight(['/']) + '/sandbox' + APath,
        LRequestBody, nil, LHeaders);
    except
      on E: Exception do
        if IsCancelled then
          Exit
        else
          raise EChatNetworkException.Create('Нет связи с сервером PDF: ' + E.Message);
    end;
    if IsCancelled then
      Exit;

    LJson := TJSONObject.ParseJSONValue(LResponse.ContentAsString(TEncoding.UTF8));
    try
      case LResponse.StatusCode of
        200: ;
        401: raise EChatHttpException.Create(401, 'Сервер PDF отклонил ключ (401)');
        404: raise EChatHttpException.Create(404, 'Работа с PDF не настроена на сервере (404)');
        429: raise EChatHttpException.Create(429, 'Сервер PDF занят, попробуйте позже (429)');
        413: raise EChatHttpException.Create(413, 'Файл слишком большой для сервера (413)');
      else
        begin
          LReason := '';
          if LJson is TJSONObject then
            TJSONObject(LJson).TryGetValue<string>('error', LReason);
          if LReason <> '' then
            raise EChatHttpException.Create(LResponse.StatusCode, 'Ошибка обработки PDF: ' + LReason)
          else
            raise EChatHttpException.Create(LResponse.StatusCode,
              Format('Сервер PDF вернул ошибку %d', [LResponse.StatusCode]));
        end;
      end;
      if not (LJson is TJSONObject) then
        raise EChatNetworkException.Create('Сервер PDF вернул некорректный ответ.');
      Result := TJSONObject(LJson);
      LJson := nil;
    finally
      LJson.Free;
    end;
  finally
    LRequestBody.Free;
    LHttp.Free;
  end;
end;

function TPdfClient.Extract(const APdf: TBytes): TPdfExtract;
var
  LBody: TJSONObject;
  LReply: TJSONObject;
begin
  Result := Default(TPdfExtract);
  if Length(APdf) = 0 then
    raise EChatConfigException.Create('Файл пустой.');
  if Length(APdf) > MAX_PDF_BYTES then
    raise EChatConfigException.Create('PDF слишком большой: максимум 16 МиБ.');
  LBody := TJSONObject.Create;
  try
    LBody.AddPair('pdf_base64', TNetEncoding.Base64String.EncodeBytesToString(APdf));
    LReply := Post('/pdf/extract', LBody.ToJSON, EXTRACT_TIMEOUT_MS);
  finally
    LBody.Free;
  end;
  if LReply = nil then
    Exit;
  try
    LReply.TryGetValue<Integer>('pages', Result.Pages);
    LReply.TryGetValue<Integer>('chars', Result.Chars);
    LReply.TryGetValue<string>('text', Result.Text);
    LReply.TryGetValue<Boolean>('truncated', Result.Truncated);
  finally
    LReply.Free;
  end;
  if Result.Text.Length > MAX_DOC_CHARS then
  begin
    Result.Text := Result.Text.Substring(0, MAX_DOC_CHARS);
    Result.Truncated := True;
  end;
end;

function TPdfClient.Render(const ATitle, AContent: string): TBytes;
var
  LBody: TJSONObject;
  LReply: TJSONObject;
  LBase64: string;
begin
  Result := nil;
  LBody := TJSONObject.Create;
  try
    LBody.AddPair('title', ATitle);
    LBody.AddPair('content', AContent);
    LReply := Post('/pdf/create', LBody.ToJSON, RENDER_TIMEOUT_MS);
  finally
    LBody.Free;
  end;
  if LReply = nil then
    Exit;
  try
    LReply.TryGetValue<string>('pdf_base64', LBase64);
  finally
    LReply.Free;
  end;
  if LBase64 = '' then
    raise EChatNetworkException.Create('Сервер не вернул PDF.');
  Result := TNetEncoding.Base64String.DecodeStringToBytes(LBase64);
end;

end.
