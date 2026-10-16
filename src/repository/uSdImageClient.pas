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
    function Request(const AMethod, APath, ABody: string): TJSONValue;
    function Pause(AMilliseconds: Integer): Boolean;
  public
    constructor Create(const ASettings: TChatSettings);
    function Generate(const AOptions: TImageGenerationOptions;
      const AProgress: TImageProgressProc; const AImage: TGeneratedImageProc): string;
    procedure Cancel;
    function IsCancelled: Boolean;
  end;

implementation

uses System.Diagnostics, uChatAuth;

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
  Url := Trim(FSettings.ImageBaseUrl).TrimRight(['/']);
  if Url = '' then Url := Trim(FSettings.BaseUrl).TrimRight(['/']) + '/images';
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

function TSdImageClient.Generate(const AOptions: TImageGenerationOptions;
  const AProgress: TImageProgressProc; const AImage: TGeneratedImageProc): string;
var
  J, Capabilities, CancelReply: TJSONValue;
  JobId, Body, Status, Preview, LastPreview, ErrorText: string;
  Step, Total, Failures: Integer;
  Watch: TStopwatch;
  Finished: Boolean;
begin
  Result := '';
  if IsCancelled then Exit;
  if Assigned(AProgress) then AProgress('Изображение: подключаюсь к серверу…', 0, 0);
  Capabilities := Request('GET', '/sdcpp/v1/capabilities', '');
  try Body := BuildImageJob(AOptions, Capabilities);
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
