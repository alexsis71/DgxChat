unit uSearxSearch;

interface

uses
  System.SysUtils,
  System.Classes,
  System.JSON,
  System.NetEncoding,
  System.Net.HttpClient,
  System.Net.URLClient,
  System.SyncObjs,
  uChatModels,
  uChatInterfaces,
  uChatExceptions,
  uHttpRetry;

type
  /// <summary>Поиск через SearXNG, опубликованный на том же хосте: GET {BaseUrl}/search?format=json.</summary>
  TSearxSearch = class(TInterfacedObject, IWebSearch)
  private
    FSettings: TChatSettings;
    FCancelFlag: Integer;
    function IsCancelled: Boolean;
    procedure HandleReceiveData(const Sender: TObject; AContentLength, AReadCount: Int64;
      var AAbort: Boolean);
  public
    constructor Create(const ASettings: TChatSettings);
    function Search(const AQuery: string): TArray<TSearchResult>;
    procedure Cancel;
  end;

implementation

uses
  uChatAuth;

const
  MAX_RESULTS = 5;
  MAX_SNIPPET = 300;

{ TSearxSearch }

constructor TSearxSearch.Create(const ASettings: TChatSettings);
begin
  inherited Create;
  FSettings := ASettings;
end;

procedure TSearxSearch.Cancel;
begin
  TInterlocked.Exchange(FCancelFlag, 1);
end;

function TSearxSearch.IsCancelled: Boolean;
begin
  Result := TInterlocked.CompareExchange(FCancelFlag, 0, 0) <> 0;
end;

procedure TSearxSearch.HandleReceiveData(const Sender: TObject; AContentLength,
  AReadCount: Int64; var AAbort: Boolean);
begin
  AAbort := IsCancelled;
end;

function TSearxSearch.Search(const AQuery: string): TArray<TSearchResult>;
var
  LHttp: THTTPClient;
  LResponse: IHTTPResponse;
  LJson: TJSONValue;
  LItems: TJSONArray;
  LItem: TJSONValue;
  LResult: TSearchResult;
  LUrl: string;
  LAuth: string;
  LHeaders: TNetHeaders;
  LList: TArray<TSearchResult>;
begin
  if IsCancelled then
    Exit(nil);

  LUrl := Trim(FSettings.BaseUrl).TrimRight(['/']) + '/search?format=json&language=ru&q=' +
    TNetEncoding.URL.Encode(AQuery);

  LHeaders := nil;
  LAuth := BuildAuthHeader(FSettings);
  if LAuth <> '' then
    LHeaders := [TNetHeader.Create('Authorization', LAuth)];

  LHttp := THTTPClient.Create;
  try
    LHttp.ConnectionTimeout := 10000;
    LHttp.ResponseTimeout := 30000;
    LHttp.OnReceiveData := HandleReceiveData;
    try
      LResponse := HttpWithEarlyRetry(
        function: IHTTPResponse
        begin
          Result := LHttp.Get(LUrl, nil, LHeaders);
        end,
        function: Boolean
        begin
          Result := IsCancelled;
        end,
        nil);
    except
      on E: Exception do
        if IsCancelled then
          Exit(nil)
        else
          raise EChatNetworkException.Create('Нет связи с поиском: ' + E.Message);
    end;
    if IsCancelled then
      Exit(nil);

    case LResponse.StatusCode of
      200: ;
      401: raise EChatHttpException.Create(401, 'Поиск отклонил ключ (401)');
      404: raise EChatHttpException.Create(404, 'Поиск не настроен на сервере (404)');
    else
      raise EChatHttpException.Create(LResponse.StatusCode,
        Format('Поиск вернул ошибку %d', [LResponse.StatusCode]));
    end;

    LList := nil;
    LJson := TJSONObject.ParseJSONValue(LResponse.ContentAsString(TEncoding.UTF8));
    try
      if (LJson <> nil) and LJson.TryGetValue<TJSONArray>('results', LItems) then
        for LItem in LItems do
        begin
          LResult := Default(TSearchResult);
          LItem.TryGetValue<string>('title', LResult.Title);
          LItem.TryGetValue<string>('url', LResult.Url);
          LItem.TryGetValue<string>('content', LResult.Snippet);
          if LResult.Snippet.Length > MAX_SNIPPET then
            LResult.Snippet := LResult.Snippet.Substring(0, MAX_SNIPPET) + '…';
          if LResult.Url <> '' then
            LList := LList + [LResult];
          if Length(LList) >= MAX_RESULTS then
            Break;
        end;
      Result := LList;
    finally
      LJson.Free;
    end;
  finally
    LHttp.Free;
  end;
end;

end.
