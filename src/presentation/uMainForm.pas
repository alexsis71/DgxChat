unit uMainForm;

interface

uses
  System.SysUtils,
  System.Types,
  System.UITypes,
  System.Classes,
  System.Math,
  FMX.Types,
  FMX.Controls,
  FMX.Forms,
  FMX.Dialogs,
  FMX.Objects,
  FMX.Edit,
  FMX.Memo,
  FMX.Memo.Types,
  FMX.ScrollBox,
  FMX.Layouts,
  FMX.Platform,
  FMX.VirtualKeyboard,
  uChatModels,
  uChatInterfaces,
  uChatService,
  uChatView;

type
  TfrmMain = class(TForm)
    procedure FormCreate(Sender: TObject);
    procedure FormDestroy(Sender: TObject);
  private
    FStore: ISettingsStore;
    FService: TChatService;
    FView: TChatView;
    FTop: TRectangle;
    FBtnHistory: TRectangle;
    FBtnModel: TRectangle;
    FBtnNew: TRectangle;
    FBtnSettings: TRectangle;
    FScroll: TVertScrollBox;
    FBottom: TRectangle;
    FInputBox: TRectangle;
    FInput: TMemo;
    FBusyUi: Boolean;
    FBtnSend: TRectangle;
    FBtnThink: TRectangle;
    FBtnSearch: TRectangle;
    FToast: TRectangle;
    FToastTimer: TTimer;
    FCurrentBubble: TChatBubble;
    FReply: string;
    FThought: string;
    FStartupWarning: string;
    procedure BuildUi;
    procedure LayoutBars;
    procedure FormResized(Sender: TObject);
    procedure InputKeyDown(Sender: TObject; var Key: Word; var KeyChar: WideChar;
      Shift: TShiftState);
    procedure SendClick(Sender: TObject);
    procedure NewClick(Sender: TObject);
    procedure HistoryClick(Sender: TObject);
    procedure ModelClick(Sender: TObject);
    procedure SettingsClick(Sender: TObject);
    procedure ThinkClick(Sender: TObject);
    procedure SearchClick(Sender: TObject);
    procedure UpdateSearchCaption;
    procedure UpdateThinkCaption;
    procedure CopyText(const AText: string);
    procedure ShowToast(const AText: string);
    procedure ToastTimerTick(Sender: TObject);
    procedure UpdateModelCaption;
    procedure SetBusyUi(ABusy: Boolean);
    procedure UpdateSendCaption;
    procedure InputChanged(Sender: TObject);
    procedure StartRequest(const AText: string; ARetry: Boolean);
    procedure HideKeyboard;
    procedure AddHistoryMessage(const AMessage: TChatMessage);
    procedure ResetChatView;
    procedure ShowModalAndFree(AForm: TForm; const AOnClose: TProc<TModalResult>);
  end;

var
  frmMain: TfrmMain;

implementation

{$R *.fmx}

uses
  uChatUi,
  uChatSettingsStore,
  uSqliteChatRepository,
  uNullChatRepository,
  uSettingsForm,
  uListForm;

const
  BAR_HEIGHT = 52;
  INPUT_BAR_HEIGHT = 112;
  INPUT_HEIGHT = 64;
  CHIP_HEIGHT = 26;
  SEND_WIDTH = 96;

resourcestring
  SSend = 'Отправить';
  SStop = 'Стоп';
  SRetry = 'Повторить';
  SFooterFirst = 'до текста %s с';
  SFooterTotal = 'всего %s с';
  SFooterSpeed = '~%d ток/с';
  SInputHint = 'Сообщение...';
  SThinking = '…';
  SErrorPrefix = 'Ошибка: ';
  SModelAuto = 'модель: авто';
  SModelsLoading = 'загрузка…';
  SHistoryTitle = 'История';
  SModelsTitle = 'Модель';
  SNewChat = 'Новый';
  SAutoModel = 'Авто (первая с сервера)';
  SThinkTitle = 'Размышления';
  SThinkOff = 'Выкл';
  SThinkLow = 'Низкий';
  SThinkMedium = 'Средний';
  SThinkHigh = 'Максимальный';
  SThinkSubOff = 'Отвечает сразу; на многошаговых расчётах может ошибаться';
  SThinkSubLow = 'Думает кратко';
  SThinkSubMedium = 'Обычный режим';
  SThinkSubHigh = 'Тщательно, проверяет допущения (по умолчанию на сервере)';
  SThinkChip = 'Думать: ';
  SCopied = 'Скопировано';
  SHistoryUnavailable = 'История диалогов недоступна: ';
  SSearchChip = 'Поиск: ';
  SSearchOn = 'вкл';
  SSearchOff = 'выкл';
  SStopped = '(остановлено)';
  SLengthNote = '[Ответ обрезан: достигнут лимит токенов]';

{ TfrmMain }

procedure TfrmMain.FormCreate(Sender: TObject);
var
  LRepository: IChatRepository;
begin
  FStore := TIniSettingsStore.Create;
  try
    LRepository := TSqliteChatRepository.Create;
  except
    on E: Exception do
    begin
      // История недоступна, но чат должен работать; причину пишем в logcat и показываем после старта.
      FStartupWarning := SHistoryUnavailable + E.ClassName + ': ' + E.Message;
      Log.d('DgxChat: ' + FStartupWarning);
      LRepository := TNullChatRepository.Create;
    end;
  end;
  FService := TChatService.Create(FStore, LRepository);
  BuildUi;
  FView := TChatView.Create(FScroll);
  FView.OnCopy :=
    procedure(AText: string)
    begin
      CopyText(AText);
    end;
  UpdateModelCaption;
  UpdateThinkCaption;
  UpdateSearchCaption;
  SetBusyUi(False);
  if FStartupWarning <> '' then
    TThread.ForceQueue(nil,
      procedure
      begin
        ShowMessage(FStartupWarning);
      end);
end;

procedure TfrmMain.FormDestroy(Sender: TObject);
begin
  FService.Free;
  FView.Free;
end;

procedure TfrmMain.BuildUi;
begin
  ApplyDarkForm(Self);
  TKeyboardAvoider.Create(Self);
  OnResize := FormResized;

  FTop := CreateRect(Self, clrSidebar, TAlphaColorRec.Null, 0);
  FTop.Align := TAlignLayout.Top;
  FTop.Height := BAR_HEIGHT;
  FBtnHistory := CreateButton(FTop, '☰', clrSidebar, clrAccent2, HistoryClick);
  FBtnModel := CreateButton(FTop, '', clrPanel2, clrAccent2, ModelClick);
  FBtnNew := CreateButton(FTop, '+', clrSidebar, clrAccent2, NewClick);
  FBtnSettings := CreateButton(FTop, '⚙', clrSidebar, clrAccent2, SettingsClick);

  FBottom := CreateRect(Self, clrSidebar, TAlphaColorRec.Null, 0);
  FBottom.Align := TAlignLayout.Bottom;
  FBottom.Height := INPUT_BAR_HEIGHT;
  FInput := CreateMemo(FBottom, SInputHint);
  FInputBox := FInput.Parent as TRectangle;
  FInput.OnKeyDown := InputKeyDown;
  FInput.OnChangeTracking := InputChanged;
  FBtnSend := CreateButton(FBottom, SSend, clrAccent, clrBg, SendClick);
  FBtnThink := CreateButton(FBottom, '', clrPanel2, clrAccent2, ThinkClick);
  ButtonText(FBtnThink).Font.Size := 12;
  FBtnSearch := CreateButton(FBottom, '', clrPanel2, clrAccent2, SearchClick);
  ButtonText(FBtnSearch).Font.Size := 12;

  FScroll := TVertScrollBox.Create(Self);
  FScroll.Parent := Self;
  FScroll.Align := TAlignLayout.Client;

  FToast := CreateRect(Self, clrPanel2, clrAccent, 10);
  FToast.Align := TAlignLayout.None;
  FToast.Visible := False;
  FToast.HitTest := False;
  CreateText(FToast, '', 13, clrText, TTextAlign.Center).Align := TAlignLayout.Client;

  FToastTimer := TTimer.Create(Self);
  FToastTimer.Enabled := False;
  FToastTimer.Interval := 1200;
  FToastTimer.OnTimer := ToastTimerTick;

  LayoutBars;
end;

procedure TfrmMain.LayoutBars;
var
  LWidth: Single;
begin
  LWidth := ClientWidth;
  FBtnHistory.SetBounds(4, 6, 48, 40);
  FBtnSettings.SetBounds(LWidth - 52, 6, 48, 40);
  FBtnNew.SetBounds(LWidth - 104, 6, 48, 40);
  FBtnModel.SetBounds(60, 6, Max(LWidth - 60 - 108, 60), 40);

  FBtnThink.SetBounds(8, 8, 150, CHIP_HEIGHT);
  FBtnSearch.SetBounds(166, 8, 110, CHIP_HEIGHT);
  FBtnSend.SetBounds(LWidth - SEND_WIDTH - 8, 40 + INPUT_HEIGHT - 44, SEND_WIDTH, 44);
  FInputBox.SetBounds(8, 40, Max(LWidth - SEND_WIDTH - 24, 60), INPUT_HEIGHT);
end;

procedure TfrmMain.FormResized(Sender: TObject);
begin
  LayoutBars;
  if FView <> nil then
    FView.Relayout;
end;

procedure TfrmMain.UpdateModelCaption;
var
  LModel: string;
begin
  LModel := FService.CurrentModel;
  if LModel = '' then
    LModel := SModelAuto;
  ButtonText(FBtnModel).Text := LModel + ' ▾';
end;

function ThinkLevelCaption(const ALevel: string): string;
begin
  if SameText(ALevel, 'off') then
    Result := SThinkOff
  else if SameText(ALevel, 'low') then
    Result := SThinkLow
  else if SameText(ALevel, 'xhigh') or SameText(ALevel, 'high') then
    Result := SThinkHigh
  else if SameText(ALevel, 'medium') then
    Result := SThinkMedium
  else
    Result := SThinkHigh;
end;

procedure TfrmMain.UpdateThinkCaption;
var
  LLevel: string;
begin
  LLevel := FService.ThinkingLevel;
  ButtonText(FBtnThink).Text := SThinkChip + ThinkLevelCaption(LLevel) + ' ▾';
  if SameText(LLevel, 'off') then
    ButtonText(FBtnThink).Color := clrMuted
  else
    ButtonText(FBtnThink).Color := clrAccent2;
end;

procedure TfrmMain.UpdateSearchCaption;
begin
  if FService.SearchEnabled then
  begin
    ButtonText(FBtnSearch).Text := SSearchChip + SSearchOn;
    ButtonText(FBtnSearch).Color := clrAccent2;
  end
  else
  begin
    ButtonText(FBtnSearch).Text := SSearchChip + SSearchOff;
    ButtonText(FBtnSearch).Color := clrMuted;
  end;
end;

procedure TfrmMain.SearchClick(Sender: TObject);
begin
  FService.SetSearchEnabled(not FService.SearchEnabled);
  UpdateSearchCaption;
end;

procedure TfrmMain.ThinkClick(Sender: TObject);
var
  LList: TfrmList;
  LEntries: TArray<TListEntry>;
  LCurrent: string;
begin
  LCurrent := FService.ThinkingLevel;
  SetLength(LEntries, 4);
  if SameText(LCurrent, 'high') then
    LCurrent := 'xhigh';
  LEntries[0] := TListEntry.Create('off', SThinkOff, SThinkSubOff, SameText(LCurrent, 'off'));
  LEntries[1] := TListEntry.Create('low', SThinkLow, SThinkSubLow, SameText(LCurrent, 'low'));
  LEntries[2] := TListEntry.Create('medium', SThinkMedium, SThinkSubMedium, SameText(LCurrent, 'medium'));
  LEntries[3] := TListEntry.Create('xhigh', SThinkHigh, SThinkSubHigh, SameText(LCurrent, 'xhigh'));

  LList := TfrmList.Create(Self);
  LList.Setup(SThinkTitle, LEntries, False, '', nil);
  ShowModalAndFree(LList,
    procedure(AResult: TModalResult)
    begin
      if AResult = mrOk then
      begin
        FService.SetThinkingLevel(LList.SelectedKey);
        UpdateThinkCaption;
      end;
    end);
end;

procedure TfrmMain.CopyText(const AText: string);
var
  LClipboard: IFMXClipboardService;
begin
  if (AText <> '') and (AText <> SThinking) and
    TPlatformServices.Current.SupportsPlatformService(IFMXClipboardService, LClipboard) then
  begin
    LClipboard.SetClipboard(AText);
    ShowToast(SCopied);
  end;
end;

procedure TfrmMain.ShowToast(const AText: string);
const
  TOAST_WIDTH = 150;
  TOAST_HEIGHT = 36;
begin
  (FToast.Children[0] as TText).Text := AText;
  FToast.SetBounds((ClientWidth - TOAST_WIDTH) / 2,
    ClientHeight - INPUT_BAR_HEIGHT - TOAST_HEIGHT - 12, TOAST_WIDTH, TOAST_HEIGHT);
  FToast.Visible := True;
  FToast.BringToFront;
  FToastTimer.Enabled := False;
  FToastTimer.Enabled := True;
end;

procedure TfrmMain.ToastTimerTick(Sender: TObject);
begin
  FToastTimer.Enabled := False;
  FToast.Visible := False;
end;

procedure TfrmMain.SetBusyUi(ABusy: Boolean);
begin
  FBusyUi := ABusy;
  UpdateSendCaption;
end;

procedure TfrmMain.UpdateSendCaption;
begin
  if FBusyUi then
    ButtonText(FBtnSend).Text := SStop
  // «Повторить» вместо «Отправить», когда последний вопрос остался без ответа и поле пустое
  else if (Trim(FInput.Text) = '') and (FService <> nil) and FService.CanRetry then
    ButtonText(FBtnSend).Text := SRetry
  else
    ButtonText(FBtnSend).Text := SSend;
end;

procedure TfrmMain.InputChanged(Sender: TObject);
begin
  UpdateSendCaption;
end;

procedure TfrmMain.ResetChatView;
begin
  FCurrentBubble := nil;
  FReply := '';
  FThought := '';
  FView.Clear;
end;

procedure TfrmMain.ShowModalAndFree(AForm: TForm; const AOnClose: TProc<TModalResult>);
begin
  AForm.ShowModal(
    procedure(AResult: TModalResult)
    begin
      AOnClose(AResult);
      TThread.ForceQueue(nil,
        procedure
        begin
          AForm.Free;
        end);
    end);
end;

procedure TfrmMain.InputKeyDown(Sender: TObject; var Key: Word; var KeyChar: WideChar;
  Shift: TShiftState);
begin
  {$IF DEFINED(MSWINDOWS)}
  // Enter — отправить, Shift+Enter — новая строка. На телефоне Enter всегда новая строка, отправка кнопкой.
  if (Key = vkReturn) and not (ssShift in Shift) then
  begin
    Key := 0;
    KeyChar := #0;
    SendClick(Sender);
  end;
  {$ENDIF}
end;

function FooterText(const ARun: TChatRunInfo): string;
var
  LGenerationMs: Int64;
begin
  Result := '';
  if ARun.FirstTextMs >= 0 then
    Result := Format(SFooterFirst, [FormatFloat('0.0', ARun.FirstTextMs / 1000)]) + ' · ';
  Result := Result + Format(SFooterTotal, [FormatFloat('0.0', ARun.TotalMs / 1000)]);
  // Скорость показываем только если сервер прислал usage; время поиска из расчёта исключаем
  LGenerationMs := ARun.TotalMs - ARun.SearchMs;
  if (ARun.CompletionTokens > 0) and (LGenerationMs > 500) then
    Result := Result + ' · ' + Format(SFooterSpeed, [Round(ARun.CompletionTokens * 1000 / LGenerationMs)]);
end;

procedure TfrmMain.AddHistoryMessage(const AMessage: TChatMessage);
var
  LBubble: TChatBubble;
  LBody: string;
  LSources: TArray<TSearchResult>;
begin
  if (AMessage.Role = crAssistant) and SplitSources(AMessage.Content, LBody, LSources) then
  begin
    LBubble := FView.Add(AMessage.Role, LBody);
    FView.SetSources(LBubble, LSources);
  end
  else
    FView.Add(AMessage.Role, AMessage.Content);
end;

procedure TfrmMain.SendClick(Sender: TObject);
var
  LText: string;
begin
  if FService.Busy then
  begin
    FService.Cancel;
    Exit;
  end;

  LText := Trim(FInput.Text);
  if LText = '' then
  begin
    // пустое поле + «Повторить»
    if FService.CanRetry then
      StartRequest('', True);
    Exit;
  end;
  FInput.Text := '';
  StartRequest(LText, False);
end;

procedure TfrmMain.HideKeyboard;
{$IF DEFINED(ANDROID) OR DEFINED(IOS)}
var
  LKeyboard: IFMXVirtualKeyboardService;
begin
  // На телефоне после отправки клавиатура только закрывает ответ; на ПК фокус оставляем в поле
  FInput.ResetFocus;
  if TPlatformServices.Current.SupportsPlatformService(IFMXVirtualKeyboardService, LKeyboard) then
    LKeyboard.HideVirtualKeyboard;
end;
{$ELSE}
begin
end;
{$ENDIF}

procedure TfrmMain.StartRequest(const AText: string; ARetry: Boolean);
var
  LDelta: TChatDeltaProc;
  LReasoning: TChatDeltaProc;
  LStatus: TChatDeltaProc;
  LDone: TChatDoneProc;
begin
  HideKeyboard;
  if ARetry then
    FView.RemoveLastAssistant
  else
    FView.Add(crUser, AText);
  FCurrentBubble := FView.Add(crAssistant, SThinking);
  FReply := '';
  FThought := '';
  FCurrentBubble.Txt.Color := clrText;
  SetBusyUi(True);

  LDelta :=
    procedure(const ADelta: string)
    begin
      FReply := FReply + ADelta;
      if FCurrentBubble <> nil then
      begin
        FCurrentBubble.Txt.Color := clrText;
        FView.SetText(FCurrentBubble, FReply);
      end;
    end;
  LReasoning :=
    procedure(const AThought: string)
    begin
      // Размышления показываем приглушённо, пока не пошёл сам ответ; в историю они не пишутся.
      FThought := FThought + AThought;
      if (FCurrentBubble <> nil) and (FReply = '') then
      begin
        FCurrentBubble.Txt.Color := clrMuted;
        FView.SetText(FCurrentBubble, FThought);
      end;
    end;
  LStatus :=
    procedure(const AStatus: string)
    begin
      // «Ищу: …» — пока идёт поиск, пузырь показывает статус приглушённо;
      // размышления следующего круга начинаются заново, а не дописываются к прошлым
      FThought := '';
      if (FCurrentBubble <> nil) and (FReply = '') then
      begin
        FCurrentBubble.Txt.Color := clrMuted;
        FView.SetText(FCurrentBubble, AStatus);
      end;
    end;
  LDone :=
    procedure(AFinish: TChatFinish; const AError: string)
    var
      LRun: TChatRunInfo;
    begin
      if FCurrentBubble <> nil then
      begin
        if AError <> '' then
        begin
          FCurrentBubble.Txt.Color := clrDanger;
          if FReply = '' then
            FView.SetText(FCurrentBubble, SErrorPrefix + AError)
          else
            FView.SetText(FCurrentBubble, FReply + sLineBreak + sLineBreak + SErrorPrefix + AError);
        end
        else if AFinish = cfLength then
          FView.SetText(FCurrentBubble, FReply + sLineBreak + sLineBreak + SLengthNote)
        else if FReply = '' then
        begin
          if AFinish = cfStopped then
            FView.SetText(FCurrentBubble, SStopped)
          else
            FView.SetText(FCurrentBubble, SThinking);
        end;

        // Время ответа и источники — только у нормально завершённого ответа с текстом
        if (AError = '') and (FReply <> '') and (AFinish in [cfComplete, cfLength]) then
        begin
          LRun := FService.LastRun;
          FView.SetFooter(FCurrentBubble, FooterText(LRun));
          if Length(LRun.Sources) > 0 then
            FView.SetSources(FCurrentBubble, LRun.Sources);
        end;
      end;
      FCurrentBubble := nil;
      SetBusyUi(False);
    end;

  if ARetry then
    FService.Retry(LDelta, LReasoning, LStatus, LDone)
  else
    FService.Send(AText, LDelta, LReasoning, LStatus, LDone);
end;

procedure TfrmMain.NewClick(Sender: TObject);
begin
  FService.NewConversation;
  ResetChatView;
  SetBusyUi(False);
  FInput.SetFocus;
end;

procedure TfrmMain.HistoryClick(Sender: TObject);
var
  LList: TfrmList;
  LInfos: TArray<TConversationInfo>;
  LEntries: TArray<TListEntry>;
  LIndex: Integer;
begin
  LInfos := FService.Conversations;
  SetLength(LEntries, Length(LInfos));
  for LIndex := 0 to High(LInfos) do
    LEntries[LIndex] := TListEntry.Create(IntToStr(LInfos[LIndex].Id), LInfos[LIndex].Title,
      FormatDateTime('dd.mm.yyyy hh:nn', LInfos[LIndex].UpdatedAt),
      LInfos[LIndex].Id = FService.ConversationId);

  LList := TfrmList.Create(Self);
  LList.Setup(SHistoryTitle, LEntries, True, SNewChat,
    procedure(AKey: string)
    var
      LId: Int64;
    begin
      LId := StrToInt64(AKey);
      if LId = FService.ConversationId then
      begin
        ResetChatView;
        SetBusyUi(False);
      end;
      FService.DeleteConversation(LId);
    end);

  ShowModalAndFree(LList,
    procedure(AResult: TModalResult)
    var
      LMessage: TChatMessage;
      LMessages: TArray<TChatMessage>;
    begin
      if AResult = mrYes then
        NewClick(nil)
      else if AResult = mrOk then
      begin
        LMessages := FService.OpenConversation(StrToInt64(LList.SelectedKey));
        ResetChatView;
        SetBusyUi(False);
        for LMessage in LMessages do
          AddHistoryMessage(LMessage);
      end;
    end);
end;

procedure TfrmMain.ModelClick(Sender: TObject);
begin
  ButtonText(FBtnModel).Text := SModelsLoading;
  FService.LoadModels(
    procedure(const AModels: TArray<string>; const AError: string)
    var
      LList: TfrmList;
      LEntries: TArray<TListEntry>;
      LCurrent: string;
      LIndex: Integer;
    begin
      UpdateModelCaption;
      if AError <> '' then
      begin
        ShowMessage(AError);
        Exit;
      end;

      LCurrent := FService.CurrentModel;
      SetLength(LEntries, Length(AModels) + 1);
      LEntries[0] := TListEntry.Create('', SAutoModel, '', LCurrent = '');
      for LIndex := 0 to High(AModels) do
        LEntries[LIndex + 1] := TListEntry.Create(AModels[LIndex], AModels[LIndex], '',
          AModels[LIndex] = LCurrent);

      LList := TfrmList.Create(Self);
      LList.Setup(SModelsTitle, LEntries, False, '', nil);
      ShowModalAndFree(LList,
        procedure(AResult: TModalResult)
        begin
          if AResult = mrOk then
          begin
            FService.SelectModel(LList.SelectedKey);
            UpdateModelCaption;
          end;
        end);
    end);
end;

procedure TfrmMain.SettingsClick(Sender: TObject);
var
  LForm: TfrmSettings;
begin
  LForm := TfrmSettings.Create(Self);
  LForm.Settings := FStore.Load;
  ShowModalAndFree(LForm,
    procedure(AResult: TModalResult)
    begin
      if AResult = mrOk then
      begin
        FStore.Save(LForm.Settings);
        UpdateModelCaption;
      end;
    end);
end;

end.
