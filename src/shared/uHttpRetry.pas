unit uHttpRetry;

interface

uses
  System.SysUtils,
  System.Net.HttpClient;

const
  /// <summary>Всего попыток: исходная и одна повторная.</summary>
  RETRY_MAX_ATTEMPTS = 2;
  /// <summary>Повторяем только быстрый отказ: обрыв при установке соединения случается за секунды, а долгое ожидание
  /// ответа модели повторять нельзя (оно удвоилось бы).</summary>
  RETRY_EARLY_MS = 8000;
  RETRY_PAUSE_MS = 800;

type
  THttpAction = reference to function: IHTTPResponse;

/// <summary>Нужно ли повторить запрос: ещё есть попытки, отказ пришёл быстро, от сервера не получено ни байта и запрос
/// не отменён. Тогда сервер не мог начать обработку, и повтор безопасен для запросов без побочных эффектов.</summary>
function ShouldRetryEarly(AAttempt: Integer; AElapsedMs, ABytesReceived: Int64; ACancelled: Boolean): Boolean;

/// <summary>Выполняет запрос и один раз повторяет его, если соединение оборвалось сразу (переключение сети, VPN).
/// ABytes — сколько байт ответа уже получено (nil — ни одного). Любое другое исключение уходит вызывающему как есть.
/// Только для запросов, которые можно выполнить дважды: не для выполнения кода и не для генерации картинок.</summary>
function HttpWithEarlyRetry(const AAction: THttpAction; const AIsCancelled: TFunc<Boolean>;
  const ABytes: TFunc<Int64>): IHTTPResponse;

implementation

uses
  System.Diagnostics,
  uChatExceptions;

function ShouldRetryEarly(AAttempt: Integer; AElapsedMs, ABytesReceived: Int64; ACancelled: Boolean): Boolean;
begin
  Result := (AAttempt < RETRY_MAX_ATTEMPTS) and (AElapsedMs < RETRY_EARLY_MS) and (ABytesReceived = 0) and
    not ACancelled;
end;

function HttpWithEarlyRetry(const AAction: THttpAction; const AIsCancelled: TFunc<Boolean>;
  const ABytes: TFunc<Int64>): IHTTPResponse;
var
  LAttempt: Integer;
  LWatch: TStopwatch;
  LBytes: Int64;
begin
  LAttempt := 1;
  while True do
  begin
    LWatch := TStopwatch.StartNew;
    try
      Exit(AAction());
    except
      on Exception do
      begin
        LBytes := 0;
        if Assigned(ABytes) then
          LBytes := ABytes();
        if not ShouldRetryEarly(LAttempt, LWatch.ElapsedMilliseconds, LBytes,
          Assigned(AIsCancelled) and AIsCancelled()) then
          raise;
      end;
    end;
    Inc(LAttempt);
    Sleep(RETRY_PAUSE_MS);
    if Assigned(AIsCancelled) and AIsCancelled() then
      raise EChatNetworkException.Create('Запрос отменён');
  end;
end;

end.
