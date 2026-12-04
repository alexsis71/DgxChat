unit uSdImageClient;

interface

uses System.SysUtils, System.Classes, System.JSON, System.SyncObjs,
  System.Net.HttpClient, System.Net.URLClient, uChatModels, uChatInterfaces,
  uImageGeneration;

type
  TSdImageClient = class(TInterfacedObject, IImageGenerator)
  private
    FSettings: TChatSettings;
    FCancelFlag: Integer;
    FManaged: Boolean;
    function Request(const AMethod, APath, ABody: string): TJSONValue;
    function PrepareServer(const AProfile: string; const AProgress: TImageProgressProc): Boolean;
    function Pause(AMilliseconds: Integer): Boolean;
  public
    constructor Create(const ASettings: TChatSettings);
    function Generate(const AOptions: TImageGenerationOptions;
      const AProgress: TImageProgressProc; const AImage: TGeneratedImageProc): string;
    procedure Cancel;
    function IsCancelled: Boolean;
  end;

implementation

uses System.Diagnostics, uChatAuth, uSandboxClient;

constructor TSdImageClient.Create(const ASettings: TChatSettings);
begin
  inherited Create;
  FSettings := ASettings;
end;

procedure TSdImageClient.Cancel;
begin
  TInterlocked.Exchange(FCancelFlag, 1);
end;

function TSdImageClient.IsCancelled: Boolean;
begin
  Result := TInterlocked.CompareExchange(FCancelFlag, 0, 0) <> 0;
end;

function TSdImageClient.Pause(AMilliseconds: Integer): Boolean;
begin
  for var I := 1 to AMilliseconds div 100 do
  begin
    if IsCancelled then Exit(False);
    TThread.Sleep(100);
  end;
  Result := not IsCancelled;
end;

function TSdImageClient.Request(const AMethod, APath, ABody: string): TJSONValue;
var
  Http: THTTPClient;
  Response: IHTTPResponse;
  Body: TStringStream;
  Headers: TNetHeaders;
  Url, Auth: string;
begin
  if FManaged then
    Url := Trim(FSettings.BaseUrl).TrimRight(['/']) + '/sandbox/services/images/api'
  else
  begin
    Url := Trim(FSettings.ImageBaseUrl).TrimRight(['/']);
    if Url = '' then Url := Trim(FSettings.BaseUrl).TrimRight(['/']) + '/images';
  end;
  Url := Url + APath;
  Headers := [TNetHeader.Create('Content-Type', 'application/json')];
  Auth := BuildAuthHeader(FSettings);
  if Auth <> '' then Headers := Headers + [TNetHeader.Create('Authorization', Auth)];
  Http := THTTPClient.Create;
  Body := TStringStream.Create(ABody, TEncoding.UTF8);
  try
    Http.ConnectionTimeout := 5000;
    Http.ResponseTimeout := 10000;
    Http.HandleRedirects := False;
    if AMethod = 'POST' then Response := Http.Post(Url, Body, nil, Headers)
    else Response := Http.Get(Url, nil, Headers);
    if (Response.StatusCode <> 200) and (Response.StatusCode <> 202) then
      raise EInvalidOperation.CreateFmt('sd-server: HTTP %d (%s).', [Response.StatusCode, APath]);
    Result := TJSONObject.ParseJSONValue(Response.ContentAsString(TEncoding.UTF8));
    if not (Result is TJSONObject) then
    begin
      Result.Free;
      raise EInvalidOperation.Create('sd-server вернул некорректный JSON.');
    end;
  finally
    Body.Free;
    Http.Free;
  end;
end;

function TSdImageClient.PrepareServer(const AProfile: string; const AProgress: TImageProgressProc): Boolean;
var
  Control: TSandboxClient;
  Reply: TPostReply;
  Json: TJSONValue;
  State, Profile, SwitchError: string;
  Requested: Boolean;
  Watch: TStopwatch;
begin
  Result := False;
  FManaged := False;
  // An explicit external image endpoint has its own lifecycle.
  if Trim(FSettings.ImageBaseUrl) <> '' then
  begin
    if AProfile <> '' then
      raise EInvalidOperation.Create('Выбор профиля требует управляемого API. Очистите поле сервера картинок.');
    Exit(True);
  end;
  Requested := False;
  Control := TSandboxClient.Create(FSettings);
  try
    Reply := Control.ImageService('status');
    if (Reply.StatusCode = 404) or
      ((Reply.StatusCode = 503) and (Pos('Image lifecycle is not configured', Reply.Text) > 0)) then
    begin
      if AProfile <> '' then
        raise EInvalidOperation.Create('Сервер не поддерживает переключение генератора.');
      Exit(True);
    end;
    Watch := TStopwatch.StartNew;
    while not IsCancelled do
    begin
      if Reply.StatusCode <> 200 then
        raise EInvalidOperation.Create('Сервер изображений: ' + Reply.Text);
      Json := TJSONObject.ParseJSONValue(Reply.Text);
      try
        State := '';
        Profile := '';
        SwitchError := '';
        if Json <> nil then
        begin
          Json.TryGetValue<string>('status', State);
          Json.TryGetValue<string>('profile', Profile);
          Json.TryGetValue<string>('switch_error', SwitchError);
        end;
      finally
        Json.Free;
      end;
      if (State = 'ready') and ((AProfile = '') or (Profile = AProfile)) then
      begin
        FManaged := True;
        Exit(True);
      end;
      if Watch.ElapsedMilliseconds >= 240000 then
        raise EInvalidOperation.Create('Истекло время загрузки модели изображений.');
      if Requested and (SwitchError <> '') then
        raise EInvalidOperation.Create(SwitchError);
      if not Requested and ((State = 'stopped') or ((AProfile <> '') and (Profile <> AProfile))) then
      begin
        Requested := True;
        Reply := Control.ImageService('start', AProfile);
      end
      else
      begin
        if Assigned(AProgress) then AProgress('Загрузка модели изображений…', 0, 0);
        if not Pause(1000) then Exit;
        Reply := Control.ImageService('status');
      end;
    end;
  finally
    Control.Free;
  end;
end;

function TSdImageClient.Generate(const AOptions: TImageGenerationOptions;
  const AProgress: TImageProgressProc; const AImage: TGeneratedImageProc): string;
var
  J, Capabilities, CancelReply: TJSONValue;
  JobId, Body, Status, Preview, LastPreview, ErrorText: string;
  Step, Total, Failures: Integer;
  Watch: TStopwatch;
  Finished: Boolean;
  Options: TImageGenerationOptions;
begin
  Result := '';
  if IsCancelled then Exit;
  Options := AOptions;
  if Options.Backend = '' then Options.Backend := FSettings.ImageBackend;
  if not PrepareServer(Options.Backend, AProgress) then Exit;
  if Assigned(AProgress) then AProgress('Изображение: подключаюсь к серверу…', 0, 0);
  Capabilities := Request('GET', '/sdcpp/v1/capabilities', '');
  try Body := BuildImageJob(Options, Capabilities);
  finally Capabilities.Free; end;
  if IsCancelled then Exit;
  // Never retry submission: a timeout can mean the server already accepted the job.
  J := Request('POST', '/sdcpp/v1/img_gen', Body);
  try
    if not J.TryGetValue<string>('id', JobId) or (JobId = '') then
      raise EInvalidOperation.Create('sd-server не вернул id задачи.');
    for var Ch in JobId do
      if not CharInSet(Ch, ['a'..'z', 'A'..'Z', '0'..'9', '_', '-']) then
        raise EInvalidOperation.Create('Недопустимый id задачи sd-server.');
  finally J.Free; end;
  Finished := False;
  Watch := TStopwatch.StartNew;
  Failures := 0;
  LastPreview := '';
  try
    while not IsCancelled do
    begin
      if Watch.ElapsedMilliseconds > 15 * 60 * 1000 then
        raise EInvalidOperation.Create('Истекло время ожидания изображения (15 минут).');
      try
        J := Request('GET', '/sdcpp/v1/jobs/' + JobId, '');
        Failures := 0;
      except
        Inc(Failures);
        if Failures >= 6 then raise;
        if Assigned(AProgress) then AProgress('Связь потеряна, восстанавливаю задачу ' + JobId + '…', 0, 0);
        if not Pause(1000) then Break;
        Continue;
      end;
      try
        Status := J.GetValue<string>('status', '');
        if Status = 'completed' then
        begin
          Result := CompletedImage(J);
          Finished := True;
          if not IsCancelled and Assigned(AImage) then AImage(Result, True);
          Exit;
        end;
        if (Status = 'failed') or (Status = 'cancelled') then
        begin
          Finished := True;
          ErrorText := J.GetValue<string>('error.message', Status);
          raise EInvalidOperation.Create('Генерация: ' + ErrorText);
        end;
        if (Status <> 'queued') and (Status <> 'generating') then
          raise EInvalidOperation.Create('Неизвестное состояние задачи: ' + Status);
        Step := J.GetValue<Integer>('preview.step', 0);
        Total := J.GetValue<Integer>('preview.total_steps', 0);
        if Assigned(AProgress) then
          if Total > 0 then AProgress(Format('Рисую: шаг %d из %d', [Step, Total]), Step, Total)
          else if Status = 'generating' then AProgress('Изображение: генерация…', 0, 0)
          else AProgress('Изображение в очереди…', 0, 0);
        Preview := J.GetValue<string>('preview.b64_json', '');
        if (Preview <> '') and (Preview <> LastPreview) and not IsCancelled then
        begin
          // Preview is transient; only the completed frame is persisted by the service.
          ValidateGeneratedImage(Preview);
          LastPreview := Preview;
          if Assigned(AImage) then AImage(Preview, False);
        end;
      finally J.Free; end;
      if not Pause(1000) then Break;
    end;
  finally
    if not Finished then
      try
        CancelReply := Request('POST', '/sdcpp/v1/jobs/' + JobId + '/cancel', '{}');
        CancelReply.Free;
      except
        // Stop/new conversation must remain usable if the network disappeared.
      end;
  end;
end;

end.
