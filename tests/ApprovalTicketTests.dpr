program ApprovalTicketTests;

{$APPTYPE CONSOLE}

// Проверки согласия на интернет для кода (uApprovalTicket): первое решение окончательно, таймаут и отмена
// не оставляют разрешения, поздний выбор «на диалог» ничего не сохраняет.

uses
  System.SysUtils, System.Classes, System.SyncObjs,
  uApprovalTicket in '..\src\shared\uApprovalTicket.pas';

var
  GDismissCount: Integer;

procedure Check(AValue: Boolean; const AName: string);
begin
  if not AValue then
    raise Exception.Create(AName);
end;

procedure CountDismiss;
begin
  TInterlocked.Increment(GDismissCount);
end;

procedure PumpQueue;
begin
  // обработчики закрытия идут через TThread.Queue: в консоли очередь разбираем вручную
  CheckSynchronize(200);
end;

procedure TestOrdinaryDecisions;
var
  LTicket: IApprovalTicket;
  LDecision: TNetworkDecision;
begin
  for LDecision := Low(TNetworkDecision) to High(TNetworkDecision) do
  begin
    LTicket := TApprovalTicket.Create;
    Check(not LTicket.Wait(10), 'ожидание без решения истекает');
    Check(LTicket.Decide(LDecision), 'первое решение принято');
    Check(LTicket.Wait(0), 'после решения ожидание завершено');
    Check(LTicket.Decision = LDecision, 'решение сохранено');
    // повторный вызов (двойное нажатие, повторный callback) ничего не меняет
    Check(not LTicket.Decide(ndDeny), 'повторное решение отвергнуто');
    Check(not LTicket.Decide(LDecision), 'то же решение повторно отвергнуто');
    Check(not LTicket.Expire, 'после решения таймаут уже ничего не закрывает');
    Check(LTicket.Decision = LDecision, 'решение не изменилось');
  end;
end;

procedure TestTimeoutThenLateDialog;
var
  LTicket: IApprovalTicket;
  LGrant: TNetworkGrant;
begin
  LGrant := TNetworkGrant.Create;
  try
    LTicket := TApprovalTicket.Create;
    Check(LTicket.Expire, 'таймаут закрыл билет');
    Check(LTicket.Decision = ndDeny, 'после таймаута отказ');
    // окно оставалось открытым: поздний «Разрешить на этот диалог»
    Check(not LTicket.Decide(ndDialog), 'поздний выбор отвергнут');
    Check(not LGrant.Remember(False, ndDialog, True, 7), 'разрешение не записано');
    Check(not LGrant.Allows(7), 'следующий запуск снова потребует согласия');
    Check(LTicket.Decision = ndDeny, 'отказ остался');
  finally
    LGrant.Free;
  end;
end;

procedure TestCancelThenLateConsent;
var
  LTicket: IApprovalTicket;
  LGrant: TNetworkGrant;
begin
  LGrant := TNetworkGrant.Create;
  try
    LTicket := TApprovalTicket.Create;
    // отмена запроса закрывает билет тем же способом, что и таймаут
    Check(LTicket.Expire, 'отмена закрыла билет');
    Check(not LTicket.Decide(ndOnce), 'позднее «один раз» отвергнуто');
    Check(not LTicket.Decide(ndDialog), 'позднее «на диалог» отвергнуто');
    Check(not LGrant.Remember(False, ndDialog, True, 3), 'разрешение не записано');
    Check(not LGrant.Allows(3), 'разрешения нет');
    Check(LTicket.Decision = ndDeny, 'отказ остался');
  finally
    LGrant.Free;
  end;
end;

procedure TestGrantRules;
var
  LGrant: TNetworkGrant;
begin
  LGrant := TNetworkGrant.Create;
  try
    Check(not LGrant.Allows(5), 'вначале разрешения нет');
    Check(not LGrant.Allows(0), 'диалог 0 не получает разрешения');
    // «один раз» и отказ диалогу ничего не дают
    Check(not LGrant.Remember(True, ndOnce, True, 5), 'один раз не запоминается');
    Check(not LGrant.Remember(True, ndDeny, True, 5), 'отказ не запоминается');
    // решение, принятое закрытым билетом, или запрос, который уже не действует
    Check(not LGrant.Remember(False, ndDialog, True, 5), 'непринятое решение не запоминается');
    Check(not LGrant.Remember(True, ndDialog, False, 5), 'недействующий запрос не запоминается');
    Check(not LGrant.Remember(True, ndDialog, True, 0), 'диалог 0 не запоминается');
    Check(not LGrant.Allows(5), 'ничего не записано');
    // обычное «на диалог»
    Check(LGrant.Remember(True, ndDialog, True, 5), 'на диалог запомнено');
    Check(LGrant.Allows(5), 'диалог 5 разрешён');
    Check(not LGrant.Allows(6), 'другой диалог не разрешён');
    // повторный callback с непринятым решением не перезаписывает и не стирает разрешение
    Check(not LGrant.Remember(False, ndDialog, True, 9), 'повторный callback не записал другой диалог');
    Check(LGrant.Allows(5) and not LGrant.Allows(9), 'разрешение осталось прежним');
    // удаление диалога снимает разрешение
    LGrant.Forget(6);
    Check(LGrant.Allows(5), 'чужой диалог не снимает разрешение');
    LGrant.Forget(5);
    Check(not LGrant.Allows(5), 'удалённый диалог больше не разрешён');
  finally
    LGrant.Free;
  end;
end;

procedure TestDismiss;
var
  LTicket: IApprovalTicket;
begin
  // таймаут закрывает окно вопроса
  GDismissCount := 0;
  LTicket := TApprovalTicket.Create;
  LTicket.SetDismiss(CountDismiss);
  Check(LTicket.Expire, 'таймаут');
  PumpQueue;
  Check(GDismissCount = 1, 'окно закрыто один раз');
  Check(not LTicket.Expire, 'повторный таймаут ничего не делает');
  PumpQueue;
  Check(GDismissCount = 1, 'повторно окно не закрывается');

  // выбор пользователя окно не закрывает (оно уже закрыто самим пользователем)
  GDismissCount := 0;
  LTicket := TApprovalTicket.Create;
  LTicket.SetDismiss(CountDismiss);
  Check(LTicket.Decide(ndDialog), 'выбор пользователя');
  Check(not LTicket.Expire, 'после выбора таймаут бесполезен');
  PumpQueue;
  Check(GDismissCount = 0, 'после выбора окно не закрывается повторно');

  // окно открылось уже после таймаута: закрывается сразу
  GDismissCount := 0;
  LTicket := TApprovalTicket.Create;
  Check(LTicket.Expire, 'таймаут до показа окна');
  LTicket.SetDismiss(CountDismiss);
  PumpQueue;
  Check(GDismissCount = 1, 'окно, открытое после таймаута, закрылось');

  // билет, закрытый выбором, не закрывает окно, зарегистрированное позже
  GDismissCount := 0;
  LTicket := TApprovalTicket.Create;
  Check(LTicket.Decide(ndOnce), 'выбор до регистрации');
  LTicket.SetDismiss(CountDismiss);
  PumpQueue;
  Check(GDismissCount = 0, 'обработчик не вызывался');
end;

type
  // Как в форме подтверждения: обработчик закрытия захватывает ответ пользователя, а тот — билет
  TCaptureScenario = (csUserDecides, csTimeout, csLateRegistration, csDecidedThenRegister, csUserDeniesThenExpire);

// Обработчики создаются в отдельных функциях-фабриках: у каждой свой контекст захвата. Если бы тест держал
// LDecide в той же процедуре, что и замыкания, захватывающие LDecide, он сам создал бы цикл контекста и сообщал бы
// об утечке, которой у билета нет.
function MakeDecide(ATicket: IApprovalTicket): TProc<TNetworkDecision>;
begin
  Result :=
    procedure(ADecision: TNetworkDecision)
    begin
      ATicket.Decide(ADecision);
    end;
end;

function MakeDismiss(ADecide: TProc<TNetworkDecision>): TProc;
begin
  Result :=
    procedure
    begin
      ADecide(ndDeny);
    end;
end;

procedure RunCaptureScenario(AScenario: TCaptureScenario);
var
  LTicket: IApprovalTicket;
begin
  LTicket := TApprovalTicket.Create;
  case AScenario of
    csUserDecides:
      begin
        LTicket.SetDismiss(MakeDismiss(MakeDecide(LTicket)));
        LTicket.Decide(ndDialog);
      end;
    csTimeout:
      begin
        LTicket.SetDismiss(MakeDismiss(MakeDecide(LTicket)));
        LTicket.Expire;
      end;
    csLateRegistration:
      begin
        LTicket.Expire;
        LTicket.SetDismiss(MakeDismiss(MakeDecide(LTicket)));
      end;
    csDecidedThenRegister:
      begin
        LTicket.Decide(ndOnce);
        LTicket.SetDismiss(MakeDismiss(MakeDecide(LTicket)));
      end;
    csUserDeniesThenExpire:
      begin
        LTicket.SetDismiss(MakeDismiss(MakeDecide(LTicket)));
        LTicket.Decide(ndDeny);
        LTicket.Expire;
      end;
  end;
end;

procedure TestNoReferenceCycle;
var
  LScenario: TCaptureScenario;
  LBefore: Integer;
begin
  for LScenario := Low(TCaptureScenario) to High(TCaptureScenario) do
  begin
    LBefore := TApprovalTicket.LiveCount;
    RunCaptureScenario(LScenario);
    // обработчики закрытия идут через очередь главного потока: разбираем её, затем проверяем освобождение
    PumpQueue;
    Check(TApprovalTicket.LiveCount = LBefore,
      Format('билет освобождён после сценария %d (живых: %d, было: %d)',
        [Ord(LScenario), TApprovalTicket.LiveCount, LBefore]));
  end;
  // без захвата и без обработчика билет тоже освобождается
  LBefore := TApprovalTicket.LiveCount;
  begin
    var LPlain: IApprovalTicket := TApprovalTicket.Create;
    LPlain.Decide(ndOnce);
  end;
  Check(TApprovalTicket.LiveCount = LBefore, 'простой билет освобождён');
end;

type
  TRaceThread = class(TThread)
  private
    FTicket: IApprovalTicket;
    FStart: TEvent;
    FUserSide: Boolean;
  public
    Won: Boolean;
    constructor Create(const ATicket: IApprovalTicket; AStart: TEvent; AUserSide: Boolean);
  protected
    procedure Execute; override;
  end;

constructor TRaceThread.Create(const ATicket: IApprovalTicket; AStart: TEvent; AUserSide: Boolean);
begin
  // Поток создаётся остановленным; запускает его вызывающий код (Start) после конструктора. Start внутри конструктора
  // нельзя: TThread.AfterConstruction стартовал бы поток второй раз («Cannot call Start on a running thread»). А без
  // остановки Execute мог бы стартовать с ещё пустыми FTicket и FStart.
  inherited Create(True);
  FTicket := ATicket;
  FStart := AStart;
  FUserSide := AUserSide;
end;

procedure TRaceThread.Execute;
begin
  FStart.WaitFor(INFINITE);
  if FUserSide then
    Won := FTicket.Decide(ndDialog)
  else
    Won := FTicket.Expire;
end;

const
  RACE_ITERATIONS = 300;

procedure TestRace;
var
  LIteration: Integer;
  LTicket: IApprovalTicket;
  LStart: TEvent;
  LUser, LTimer: TRaceThread;
  LUserWins, LTimerWins: Integer;
begin
  LUserWins := 0;
  LTimerWins := 0;
  // 300 итераций с двумя новыми потоками каждая: этого хватает для гонки, а под отладчиком IDE (каждое событие потока
  // пишется в журнал) 2000 итераций шли бы минутами. Без отладчика (Shift+Ctrl+F9) тест занимает секунды.
  for LIteration := 1 to RACE_ITERATIONS do
  begin
    if LIteration mod 50 = 0 then
      Write('.');
    LTicket := TApprovalTicket.Create;
    LStart := TEvent.Create(nil, True, False, '');
    try
      LUser := TRaceThread.Create(LTicket, LStart, True);
      LTimer := TRaceThread.Create(LTicket, LStart, False);
      LUser.Start;
      LTimer.Start;
      LStart.SetEvent;
      LUser.WaitFor;
      LTimer.WaitFor;
      // ровно один победитель, и билет хранит именно его решение
      Check(LUser.Won <> LTimer.Won, 'ровно одно решение принято');
      if LUser.Won then
      begin
        Inc(LUserWins);
        Check(LTicket.Decision = ndDialog, 'выиграл выбор пользователя');
      end
      else
      begin
        Inc(LTimerWins);
        Check(LTicket.Decision = ndDeny, 'выиграл таймаут');
      end;
      LUser.Free;
      LTimer.Free;
    finally
      LStart.Free;
    end;
  end;
  Writeln;
  Writeln(Format('гонка: выбор пользователя выиграл %d раз, таймаут %d', [LUserWins, LTimerWins]));
end;

procedure RunTest(const AName: string; AProc: TProc);
begin
  Write(AName, ' ... ');
  AProc();
  Writeln('ok');
end;

begin
  try
    RunTest('обычные решения', TestOrdinaryDecisions);
    RunTest('таймаут и позднее «на диалог»', TestTimeoutThenLateDialog);
    RunTest('отмена и позднее согласие', TestCancelThenLateConsent);
    RunTest('политика запоминания разрешения', TestGrantRules);
    RunTest('закрытие окна', TestDismiss);
    RunTest('освобождение билета (без цикла ссылок)', TestNoReferenceCycle);
    RunTest('гонка согласия с таймаутом', TestRace);
    Writeln('OK');
  except
    on E: Exception do
    begin
      Writeln;
      Writeln('FAILED: ', E.ClassName, ': ', E.Message);
      ExitCode := 1;
    end;
  end;
  // консольное окно из IDE закрывается сразу: даём прочитать результат
  if DebugHook <> 0 then
  begin
    Writeln('Нажмите Enter для выхода');
    Readln;
  end;
end.
