unit uApprovalTicket;

interface

uses
  System.SysUtils,
  System.SyncObjs;

type
  /// <summary>Решение пользователя про интернет для кода: отказ, только этот запуск, весь диалог.</summary>
  TNetworkDecision = (ndDeny, ndOnce, ndDialog);

  /// <summary>Ответ на одну просьбу про интернет. Решение принимается один раз: первое окончательно, будь то
  /// выбор пользователя, таймаут или отмена запроса. Ставится в главном потоке, читается в рабочем.</summary>
  IApprovalTicket = interface
    ['{4B9E2D71-8C35-4A60-B1F4-5D7A3E9C2018}']
    /// <summary>Решение пользователя. True — принято этим вызовом; False — билет уже закрыт (повтор, таймаут, отмена).</summary>
    function Decide(ADecision: TNetworkDecision): Boolean;
    /// <summary>Закрывает билет отказом (таймаут, отмена запроса) и убирает окно вопроса. False — решение уже было.</summary>
    function Expire: Boolean;
    /// <summary>Что вызвать (в главном потоке), если билет закрыт без выбора пользователя: закрыть окно вопроса.
    /// Если билет уже закрыт отказом по таймауту, обработчик вызывается сразу.</summary>
    procedure SetDismiss(const AHandler: TProc);
    function Wait(AMilliseconds: Cardinal): Boolean;
    function Decision: TNetworkDecision;
  end;

  TApprovalTicket = class(TInterfacedObject, IApprovalTicket)
  private
    FEvent: TEvent;
    FLock: TCriticalSection;
    FDecided: Boolean;
    FExpired: Boolean;
    FDecision: TNetworkDecision;
    FDismiss: TProc;
    // class var — после всех полей экземпляра: поля, объявленные следом за class var без слова var,
    // тоже стали бы общими для всех экземпляров (так замок и событие делились бы между билетами)
    class var FLiveCount: Integer;
    function Close(ADecision: TNetworkDecision; AExpired: Boolean): Boolean;
    procedure FireDismiss(const AHandler: TProc);
  public
    constructor Create;
    destructor Destroy; override;
    /// <summary>Сколько билетов сейчас не освобождено (для тестов: утечка или цикл ссылок видны как рост числа).</summary>
    class function LiveCount: Integer;
    function Decide(ADecision: TNetworkDecision): Boolean;
    function Expire: Boolean;
    procedure SetDismiss(const AHandler: TProc);
    function Wait(AMilliseconds: Cardinal): Boolean;
    function Decision: TNetworkDecision;
  end;

  /// <summary>Для какого диалога пользователь разрешил интернет («на этот диалог»). Разрешение записывается только
  /// после решения, принятого ещё действующим билетом и действующим запросом.</summary>
  TNetworkGrant = class
  private
    FConversationId: Int64;
  public
    function Allows(AConversationId: Int64): Boolean;
    /// <summary>AAccepted — результат IApprovalTicket.Decide; ARequestActive — запрос ещё не завершён и не отсоединён.</summary>
    function Remember(AAccepted: Boolean; ADecision: TNetworkDecision; ARequestActive: Boolean;
      AConversationId: Int64): Boolean;
    procedure Forget(AConversationId: Int64);
  end;

implementation

uses
  System.Classes;

{ TApprovalTicket }

constructor TApprovalTicket.Create;
begin
  inherited Create;
  TInterlocked.Increment(FLiveCount);
  FEvent := TEvent.Create(nil, True, False, '');
  FLock := TCriticalSection.Create;
  FDecision := ndDeny;
end;

destructor TApprovalTicket.Destroy;
begin
  FLock.Free;
  FEvent.Free;
  TInterlocked.Decrement(FLiveCount);
  inherited;
end;

class function TApprovalTicket.LiveCount: Integer;
begin
  Result := TInterlocked.CompareExchange(FLiveCount, 0, 0);
end;

procedure TApprovalTicket.FireDismiss(const AHandler: TProc);
var
  LHandler: TProc;
begin
  LHandler := AHandler;
  if Assigned(LHandler) then
    // вызываем в главном потоке: обработчик закрывает окно вопроса
    TThread.Queue(nil,
      procedure
      begin
        LHandler();
      end);
end;

function TApprovalTicket.Close(ADecision: TNetworkDecision; AExpired: Boolean): Boolean;
var
  LHandler: TProc;
begin
  LHandler := nil;
  FLock.Enter;
  try
    // первое решение окончательно: позднее «разрешить» не перекрывает таймаут или отмену, и наоборот
    if FDecided then
      Exit(False);
    FDecided := True;
    FExpired := AExpired;
    FDecision := ADecision;
    // Обработчик нужен не дольше одного вызова и при любом принятом решении снимается с билета: его замыкание
    // держит окно и ответ пользователя, а тот — сам билет; без этого получился бы цикл ссылок билет → обработчик
    // → контекст окна → ответ → билет, который счётчик ссылок не освободит.
    LHandler := FDismiss;
    FDismiss := nil;
  finally
    FLock.Leave;
  end;
  FEvent.SetEvent;
  if AExpired then
    FireDismiss(LHandler);
  Result := True;
end;

function TApprovalTicket.Decide(ADecision: TNetworkDecision): Boolean;
begin
  Result := Close(ADecision, False);
end;

function TApprovalTicket.Expire: Boolean;
begin
  Result := Close(ndDeny, True);
end;

procedure TApprovalTicket.SetDismiss(const AHandler: TProc);
var
  LFireNow: Boolean;
begin
  LFireNow := False;
  FLock.Enter;
  try
    if FDecided then
    begin
      // Билет уже закрыт: обработчик в нём не храним (иначе цикл ссылок). После таймаута или отмены окно закрываем
      // сразу, после выбора пользователя закрывать нечего
      FDismiss := nil;
      LFireNow := FExpired;
    end
    else
      FDismiss := AHandler;
  finally
    FLock.Leave;
  end;
  if LFireNow then
    FireDismiss(AHandler);
end;

function TApprovalTicket.Wait(AMilliseconds: Cardinal): Boolean;
begin
  Result := FEvent.WaitFor(AMilliseconds) = wrSignaled;
end;

function TApprovalTicket.Decision: TNetworkDecision;
begin
  FLock.Enter;
  try
    Result := FDecision;
  finally
    FLock.Leave;
  end;
end;

{ TNetworkGrant }

function TNetworkGrant.Allows(AConversationId: Int64): Boolean;
begin
  Result := (AConversationId <> 0) and (FConversationId = AConversationId);
end;

function TNetworkGrant.Remember(AAccepted: Boolean; ADecision: TNetworkDecision; ARequestActive: Boolean;
  AConversationId: Int64): Boolean;
begin
  Result := AAccepted and ARequestActive and (ADecision = ndDialog) and (AConversationId <> 0);
  if Result then
    FConversationId := AConversationId;
end;

procedure TNetworkGrant.Forget(AConversationId: Int64);
begin
  if FConversationId = AConversationId then
    FConversationId := 0;
end;

end.
