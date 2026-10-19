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
  FMX.Graphics,
  FMX.Surfaces,
  FMX.MediaLibrary,
  FMX.MediaLibrary.Actions,
  System.NetEncoding,
  System.Diagnostics,
  System.Character,
  {$IF DEFINED(ANDROID)}
  System.Permissions,
  {$ENDIF}
  uChatModels,
  uChatInterfaces,
  uChatService,
  uApprovalTicket,
  uLifetime,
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
    FBtnPhoto: TRectangle;
    FPendingImage: string;
    FFileFinal: Boolean;
    FLife: ILifetime;
    FPhotoBusy: Boolean;
    FCameraAction: TTakePhotoFromCameraAction;
    FLibraryAction: TTakePhotoFromLibraryAction;
    FBtnThink: TRectangle;
    FBtnSearch: TRectangle;
    FBtnCode: TRectangle;
    FBtnQuick: TRectangle;
    FRequestWatch: TStopwatch;
    FStatus: string;
    FQuickMode: Boolean;
    FThinkingOff: Boolean;
    FImageRequest: Boolean;
    FImageFinal: Boolean;
    /// <summary>Уровень размышлений активного запроса (с учётом «Ответить быстрее»), а не сохранённая настройка.</summary>
    FRequestLevel: string;
    FShown: Integer;
    FToast: TRectangle;
    FToastTimer: TTimer;
    FRenderTimer: TTimer;
    FRenderDirty: Boolean;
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
    procedure QuickClick(Sender: TObject);
    function ThinkingHeader: string;
    procedure UpdateSearchCaption;
    procedure UpdateCodeCaption;
    procedure SetChipsVisible(AValue: Boolean);
    procedure CodeClick(Sender: TObject);
    procedure UpdateThinkCaption;
    procedure CopyText(const AText: string);
    procedure ShowToast(const AText: string);
    procedure ToastTimerTick(Sender: TObject);
    procedure RenderTick(Sender: TObject);
    procedure RenderStreaming(AFlush: Boolean = False);
    procedure UpdateModelCaption;
    procedure SetBusyUi(ABusy: Boolean);
    procedure UpdateSendCaption;
    procedure InputChanged(Sender: TObject);
    procedure StartRequest(const AText: string; ARetry: Boolean; const AImage: string = '';
      const AThinkingOverride: string = '');
    procedure HideKeyboard;
    procedure OpenImage(const ABase64: string);
    procedure AskNetworkApproval(const ACode: string; ADecide: TProc<TNetworkDecision>;
      ARegisterDismiss: TProc<TProc>);
    procedure PhotoClick(Sender: TObject);
    procedure TakeFromCamera;
    procedure TakeFromLibrary;
    procedure TakeFromFile;
    procedure AttachPdf;
    procedure OpenFile(const AName, ABase64: string);
    procedure PhotoTaken(Image: TBitmap);
    procedure PhotoFailed(AFailureCause: TTakingFailureCause);
    procedure PhotoCancelled;
    procedure SetPhotoBusy(AValue: Boolean);
    procedure AttachBitmap(ABitmap: TBitmap);
    procedure ClearPhoto;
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
  uChatVision,
  uImageGeneration,
  uImagePreview,
  uNetworkApprovalForm,
  uSqliteChatRepository,
  uNullChatRepository,
  uFileExport,
  uFilePicker,
  uPdfClient,
  uSettingsForm,
  uListForm;

const
  BAR_HEIGHT = 52;
  INPUT_BAR_HEIGHT = 112;
  INPUT_HEIGHT = 64;
  CHIP_HEIGHT = 26;
  SEND_WIDTH = 88;
  // Пузырь обновляется по кадрам (~30 в секунду); текст размышлений не показываем
  RENDER_INTERVAL_MS = 33;
  // Доля ещё не показанного текста, раскрываемая за кадр: ответ «печатается» плавно и догоняет сервер за ~0,3 с
  REVEAL_FRACTION = 0.2;
  // Токены размышлений на лету неизвестны (usage приходит в конце), оцениваем по длине: в среднем ~2,5 символа на токен
  CHARS_PER_TOKEN = 2.5;
  PHOTO_BUTTON = 44;

resourcestring
  SSend = 'Отправить';
  SStop = 'Стоп';
  SRetry = 'Повторить';
  SPhoto = 'Фото';
  SPhotoTitle = 'Вложение к вопросу';
  SPdfAttach = 'Прикрепить PDF';
  SPdfAttachSub = 'Модель получит текст документа';
  SPdfRemove = 'Убрать PDF';
  SPdfReading = 'Читаю PDF…';
  SPdfAttached = 'PDF прикреплён: %s (%d стр.)';
  SPdfTruncated = 'PDF прикреплён: %s (%d стр., текст обрезан)';
  SPdfQuestion = 'Кратко перескажи этот документ.';
  SPdfPrefix = '[PDF: %s]';
  SPhotoCamera = 'Сделать фото';
  SPhotoCameraSub = 'Откроется камера';
  SPhotoLibrary = 'Выбрать из галереи';
  SPhotoFile = 'Выбрать файл…';
  SPhotoRemove = 'Убрать фото';
  SPhotoRemoveSub = 'Фото к вопросу уже прикреплено';
  SPhotoQuestion = 'Что на этом изображении?';
  SCameraDenied = 'Нет доступа к камере. Разрешите её в настройках приложения.';
  SPhotoFailed = 'Не удалось получить снимок.';
  SPhotoFilter = 'Изображения|*.jpg;*.jpeg;*.png;*.bmp';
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
  SThinkSubMedium = 'Обычный режим (по умолчанию)';
  SThinkSubHigh = 'Тщательно, проверяет допущения; на сложных вопросах может думать минутами';
  SThinkingNow = 'Размышляю';
  SWaitingNow = 'Жду ответ';
  SQuickAnswer = 'Ответить быстрее';
  SFooterQuick = 'без долгих размышлений';
  STokensApprox = '~%s ток.';
  SThinkChip = 'Думать: ';
  SCopied = 'Скопировано';
  SHistoryUnavailable = 'История диалогов недоступна: ';
  SSearchChip = 'Поиск: ';
  SCodeChip = 'Код: ';
  SSearchOn = 'вкл';
  SSearchOff = 'выкл';
  SStopped = '(остановлено)';
  SLengthNote = '[Ответ обрезан: достигнут лимит токенов]';

{ TfrmMain }

procedure TfrmMain.FormCreate(Sender: TObject);
var
  LRepository: IChatRepository;
begin
  FLife := TLifetime.Create;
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
  // Модель просит интернет для кода: решает пользователь (на диалог, один раз или отказ)
  FService.OnNetworkRequest :=
    procedure(const ACode: string; ADecide: TProc<TNetworkDecision>; ARegisterDismiss: TProc<TProc>)
    begin
      AskNetworkApproval(ACode, ADecide, ARegisterDismiss);
    end;
  FView.OnOpenImage :=
    procedure(ABase64: string)
    begin
      OpenImage(ABase64);
    end;
  FView.OnOpenFile :=
    procedure(AName: string; ABase64: string)
    begin
      OpenFile(AName, ABase64);
    end;
  FView.OnCopy :=
    procedure(AText: string)
    begin
      CopyText(AText);
    end;
  UpdateModelCaption;
  UpdateThinkCaption;
  UpdateSearchCaption;
  UpdateCodeCaption;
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
  if FLife <> nil then
    FLife.Kill;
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
  FInput := CreateMemo(FBottom, SInputHint + ' · /image описание — создать картинку');
  FInputBox := FInput.Parent as TRectangle;
  FInput.OnKeyDown := InputKeyDown;
  FInput.OnChangeTracking := InputChanged;
  FBtnSend := CreateButton(FBottom, SSend, clrAccent, clrBg, SendClick);
  FBtnPhoto := CreateButton(FBottom, SPhoto, clrPanel2, clrAccent2, PhotoClick);
  ButtonText(FBtnPhoto).Font.Size := 12;
  FBtnThink := CreateButton(FBottom, '', clrPanel2, clrAccent2, ThinkClick);
  ButtonText(FBtnThink).Font.Size := 12;
  FBtnSearch := CreateButton(FBottom, '', clrPanel2, clrAccent2, SearchClick);
  ButtonText(FBtnSearch).Font.Size := 12;
  FBtnCode := CreateButton(FBottom, '', clrPanel2, clrAccent2, CodeClick);
  ButtonText(FBtnCode).Font.Size := 12;
  FBtnQuick := CreateButton(FBottom, SQuickAnswer, clrAccent, clrBg, QuickClick);
  ButtonText(FBtnQuick).Font.Size := 12;
  FBtnQuick.Visible := False;

  FScroll := TVertScrollBox.Create(Self);
  FScroll.Parent := Self;
  FScroll.Align := TAlignLayout.Client;

  FToast := CreateRect(Self, clrPanel2, clrAccent, 10);
  FToast.Align := TAlignLayout.None;
  FToast.Visible := False;
  FToast.HitTest := False;
  CreateText(FToast, '', 13, clrText, TTextAlign.Center).Align := TAlignLayout.Client;

  FCameraAction := TTakePhotoFromCameraAction.Create(Self);
  FCameraAction.MaxWidth := MAX_PHOTO_SIDE;
  FCameraAction.MaxHeight := MAX_PHOTO_SIDE;
  // Снимок остаётся и в галерее телефона, а не только во вложении
  FCameraAction.NeedSaveToAlbum := True;
  FCameraAction.OnDidFinishTaking := PhotoTaken;
  FCameraAction.OnDidFailTaking := PhotoFailed;
  FCameraAction.OnDidCancelTaking := PhotoCancelled;
  FLibraryAction := TTakePhotoFromLibraryAction.Create(Self);
  FLibraryAction.MaxWidth := MAX_PHOTO_SIDE;
  FLibraryAction.MaxHeight := MAX_PHOTO_SIDE;
  FLibraryAction.OnDidFinishTaking := PhotoTaken;
  FLibraryAction.OnDidFailTaking := PhotoFailed;
  FLibraryAction.OnDidCancelTaking := PhotoCancelled;

  FRenderTimer := TTimer.Create(Self);
  FRenderTimer.Enabled := False;
  FRenderTimer.Interval := RENDER_INTERVAL_MS;
  FRenderTimer.OnTimer := RenderTick;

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

  FBtnThink.SetBounds(8, 8, 132, CHIP_HEIGHT);
  FBtnSearch.SetBounds(148, 8, 92, CHIP_HEIGHT);
  FBtnCode.SetBounds(248, 8, Max(FBottom.Width - 248 - 8, 80), CHIP_HEIGHT);
  FBtnQuick.SetBounds(148, 8, 146, CHIP_HEIGHT);
  FBtnPhoto.SetBounds(8, 40 + INPUT_HEIGHT - PHOTO_BUTTON, PHOTO_BUTTON, PHOTO_BUTTON);
  FBtnSend.SetBounds(LWidth - SEND_WIDTH - 8, 40 + INPUT_HEIGHT - 44, SEND_WIDTH, 44);
  FInputBox.SetBounds(8 + PHOTO_BUTTON + 6, 40,
    Max(LWidth - SEND_WIDTH - PHOTO_BUTTON - 28, 60), INPUT_HEIGHT);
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

procedure TfrmMain.QuickClick(Sender: TObject);
var
  LOverride: string;
begin
  // Кнопка скрывается по таймеру с задержкой кадра, поэтому условия проверяем заново: если ответ уже пошёл
  // или идёт поиск, отмена только оборвала бы начатое
  if (not FService.Busy) or (FReply <> '') or (FStatus <> '') or FThinkingOff or FImageRequest then
    Exit;
  // Ступенями вниз от уровня именно этого запроса: «Максимальный»/«Средний» -> «Низкий» -> «Выкл»
  if SameText(FRequestLevel, 'low') then
    LOverride := 'off'
  else
    LOverride := 'low';
  FService.Cancel;
  if FService.CanRetry then
    StartRequest('', True, '', LOverride);
end;

procedure TfrmMain.UpdateCodeCaption;
begin
  if FService.CodeEnabled then
  begin
    ButtonText(FBtnCode).Text := SCodeChip + SSearchOn;
    ButtonText(FBtnCode).Color := clrAccent2;
  end
  else
  begin
    ButtonText(FBtnCode).Text := SCodeChip + SSearchOff;
    ButtonText(FBtnCode).Color := clrMuted;
  end;
end;

procedure TfrmMain.SetChipsVisible(AValue: Boolean);
begin
  // «Ответить быстрее» занимает место чипов поиска и кода
  FBtnSearch.Visible := AValue;
  FBtnCode.Visible := AValue;
end;

procedure TfrmMain.CodeClick(Sender: TObject);
begin
  FService.SetCodeEnabled(not FService.CodeEnabled);
  UpdateCodeCaption;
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

function TfrmMain.ThinkingHeader: string;
var
  LSeconds: Integer;
  LHead: string;
  LTokens: Integer;
begin
  LSeconds := FRequestWatch.ElapsedMilliseconds div 1000;
  if FStatus <> '' then
    LHead := FStatus
  else if FThought <> '' then
    LHead := SThinkingNow
  else
    LHead := SWaitingNow;
  Result := Format('%s %d:%.2d', [LHead, LSeconds div 60, LSeconds mod 60]);
  // Объём размышлений показывает, что модель работает, а не зависла; округляем, чтобы число не мелькало
  if (FStatus = '') and (Length(FThought) > 0) then
  begin
    LTokens := Round(Length(FThought) / CHARS_PER_TOKEN);
    if LTokens >= 1000 then
      LTokens := Round(LTokens / 100) * 100
    else
      LTokens := Round(LTokens / 10) * 10;
    Result := Result + ' · ' + Format(STokensApprox, [FormatFloat('#,##0', LTokens)]);
  end;
end;

procedure TfrmMain.RenderStreaming(AFlush: Boolean);
var
  LSeconds: Integer;
begin
  FRenderDirty := False;
  if FCurrentBubble = nil then
    Exit;
  if FReply <> '' then
  begin
    FView.SetThinking(FCurrentBubble, False);
    FCurrentBubble.Txt.Color := clrText;
    if AFlush then
      FShown := Length(FReply)
    else
      FShown := Min(Length(FReply), FShown + Max(1, Round((Length(FReply) - FShown) * REVEAL_FRACTION)));
    // не разрываем суррогатную пару (эмодзи) посреди кадра
    if (FShown > 0) and (FShown < Length(FReply)) and FReply[FShown].IsHighSurrogate then
      Inc(FShown);
    FView.SetText(FCurrentBubble, Copy(FReply, 1, FShown));
  end
  else
  begin
    // Пока ответа нет: крутилка и строка «Размышляю 2:15 · ~3 400 ток.» — без самого текста размышлений
    FCurrentBubble.Txt.Color := clrMuted;
    FView.SetThinking(FCurrentBubble, True);
    FView.SetText(FCurrentBubble, ThinkingHeader);
  end;

  // «Ответить быстрее» — пока идёт размышление дольше нескольких секунд и ответа нет
  LSeconds := FRequestWatch.ElapsedMilliseconds div 1000;
  FBtnQuick.Visible := (FReply = '') and (LSeconds >= 8) and (FStatus = '') and not FThinkingOff and not FImageRequest;
  SetChipsVisible(not FBtnQuick.Visible);
end;

procedure TfrmMain.RenderTick(Sender: TObject);
begin
  if FCurrentBubble = nil then
  begin
    FRenderTimer.Enabled := False;
    FRenderDirty := False;
    Exit;
  end;
  if FRenderDirty or (FReply = '') or (FShown < Length(FReply)) then
    RenderStreaming;
end;

procedure TfrmMain.ToastTimerTick(Sender: TObject);
begin
  FToastTimer.Enabled := False;
  FToast.Visible := False;
end;

procedure TfrmMain.SetBusyUi(ABusy: Boolean);
begin
  FBusyUi := ABusy;
  FBtnPhoto.Enabled := not (FBusyUi or FPhotoBusy);
  UpdateSendCaption;
end;

procedure TfrmMain.UpdateSendCaption;
begin
  if FBusyUi then
    ButtonText(FBtnSend).Text := SStop
  // «Повторить» вместо «Отправить», когда последний вопрос остался без ответа и поле пустое
  else if (Trim(FInput.Text) = '') and (FPendingImage = '') and (FService <> nil) and (FService.DocumentName = '') and FService.CanRetry then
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
  FService.ClearDocument;
  ClearPhoto;
  // Запрос отсоединён (Detach), его завершение интерфейсу уже не придёт: всё, что оно возвращало, сбрасываем здесь
  FRenderTimer.Enabled := False;
  FRenderDirty := False;
  FShown := 0;
  FStatus := '';
  FQuickMode := False;
  FBtnQuick.Visible := False;
  SetChipsVisible(True);
  FCurrentBubble := nil;
  FReply := '';
  FThought := '';
  FView.Clear;
end;

procedure TfrmMain.ShowModalAndFree(AForm: TForm; const AOnClose: TProc<TModalResult>);
var
  LLife: ILifetime;
begin
  LLife := FLife;
  AForm.ShowModal(
    procedure(AResult: TModalResult)
    begin
      if not LLife.Alive then
        Exit;
      try
        AOnClose(AResult);
      finally
        TThread.ForceQueue(nil,
          procedure
          begin
            if LLife.Alive then
              AForm.Free;
          end);
      end;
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
    if AMessage.ImageBase64 <> '' then FView.SetImage(LBubble, AMessage.ImageBase64);
  end
  else
  begin
    if AMessage.DocName <> '' then
      LBubble := FView.Add(AMessage.Role, Format(SPdfPrefix, [AMessage.DocName]) + sLineBreak + AMessage.Content)
    else
      LBubble := FView.Add(AMessage.Role, AMessage.Content);
    if AMessage.ImageBase64 <> '' then
      FView.SetImage(LBubble, AMessage.ImageBase64);
  end;
  if (AMessage.Role = crAssistant) and (AMessage.FileBase64 <> '') then
    FView.SetFile(LBubble, AMessage.FileName, AMessage.FileBase64);
end;

procedure TfrmMain.SendClick(Sender: TObject);
var
  LText: string;
  LImage: string;
begin
  if FService.Busy then
  begin
    FService.Cancel;
    Exit;
  end;

  LText := Trim(FInput.Text);
  if (LText = '') and (FPendingImage = '') and (FService.DocumentName = '') then
  begin
    // пустое поле + «Повторить»
    if FService.CanRetry then
      StartRequest('', True);
    Exit;
  end;
  if LText = '' then
  begin
    if (FPendingImage = '') and (FService.DocumentName <> '') then
      LText := SPdfQuestion
    else
      LText := SPhotoQuestion;
  end;
  LImage := FPendingImage;
  FInput.Text := '';
  StartRequest(LText, False, LImage);
  if FService.Busy then
    ClearPhoto
  else
    // Ошибка до запуска запроса (настройки/SQLite): оставляем фото и вопрос для исправления.
    FInput.Text := LText;
end;

procedure TfrmMain.ClearPhoto;
begin
  FPendingImage := '';
  FBtnPhoto.Fill.Bitmap.Bitmap.SetSize(0, 0);
  FBtnPhoto.Fill.Kind := TBrushKind.Solid;
  FBtnPhoto.Fill.Color := clrPanel2;
  if (FService <> nil) and (FService.DocumentName <> '') then
    ButtonText(FBtnPhoto).Text := 'PDF'
  else
    ButtonText(FBtnPhoto).Text := SPhoto;
  UpdateSendCaption;
end;

procedure TfrmMain.AttachBitmap(ABitmap: TBitmap);
var
  LSide: Integer;
  LScale: Single;
  LSurface: TBitmapSurface;
  LStream: TMemoryStream;
  LParams: TBitmapCodecSaveParams;
  LBitmap: TBitmap;
  LEncoded: string;
begin
  if (ABitmap = nil) or ABitmap.IsEmpty then
    raise Exception.Create(SPhotoFailed);
  LBitmap := TBitmap.Create;
  try
    LBitmap.Assign(ABitmap);
    LSide := Max(LBitmap.Width, LBitmap.Height);
    if LSide > MAX_PHOTO_SIDE then
    begin
      LScale := MAX_PHOTO_SIDE / LSide;
      LBitmap.Resize(Max(1, Round(LBitmap.Width * LScale)), Max(1, Round(LBitmap.Height * LScale)));
    end;

    LSurface := TBitmapSurface.Create;
    try
      LStream := TMemoryStream.Create;
      try
        LSurface.Assign(LBitmap);
        LParams.Quality := PHOTO_JPEG_QUALITY;
        if not TBitmapCodecManager.SaveToStream(LStream, LSurface, '.jpg', @LParams) then
          raise Exception.Create(SPhotoFailed);
        LEncoded := TNetEncoding.Base64String.EncodeBytesToString(LStream.Memory, LStream.Size);
        ValidateChatImage(LEncoded);
      finally
        LStream.Free;
      end;
    finally
      LSurface.Free;
    end;

    // Миниатюра вместо подписи «Фото»; нажатие снова открывает меню с удалением вложения.
    FBtnPhoto.Fill.Kind := TBrushKind.Bitmap;
    FBtnPhoto.Fill.Bitmap.WrapMode := TWrapMode.TileStretch;
    FBtnPhoto.Fill.Bitmap.Bitmap.Assign(LBitmap);
    FPendingImage := LEncoded;
    ButtonText(FBtnPhoto).Text := '';
    UpdateSendCaption;
  finally
    LBitmap.Free;
  end;
end;

procedure TfrmMain.PhotoTaken(Image: TBitmap);
begin
  SetPhotoBusy(False);
  try
    AttachBitmap(Image);
  except
    on E: Exception do
      ShowMessage(E.Message);
  end;
end;

procedure TfrmMain.PhotoFailed(AFailureCause: TTakingFailureCause);
begin
  SetPhotoBusy(False);
  ShowMessage(SPhotoFailed);
end;

procedure TfrmMain.PhotoCancelled;
begin
  SetPhotoBusy(False);
end;

procedure TfrmMain.SetPhotoBusy(AValue: Boolean);
begin
  FPhotoBusy := AValue;
  FBtnSend.Enabled := not AValue;
  FBtnPhoto.Enabled := not (AValue or FBusyUi);
  FBtnHistory.Enabled := not AValue;
  FBtnNew.Enabled := not AValue;
end;

procedure TfrmMain.TakeFromCamera;
{$IF DEFINED(ANDROID)}
var
  LLife: ILifetime;
{$ENDIF}
begin
  SetPhotoBusy(True);
  {$IF DEFINED(ANDROID)}
  LLife := FLife;
  PermissionsService.RequestPermissions(['android.permission.CAMERA'],
    procedure(const APermissions: TClassicStringDynArray; const AGrantResults: TClassicPermissionStatusDynArray)
    begin
      if not LLife.Alive then
        Exit;
      if (Length(AGrantResults) = 1) and (AGrantResults[0] = TPermissionStatus.Granted) then
      begin
        try
          if not FCameraAction.Execute then
            PhotoFailed(TTakingFailureCause.UnknownError);
        except
          on E: Exception do
          begin
            SetPhotoBusy(False);
            ShowMessage(SPhotoFailed + ' ' + E.Message);
          end;
        end;
      end
      else
      begin
        SetPhotoBusy(False);
        ShowMessage(SCameraDenied);
      end;
    end);
  {$ELSE}
  if not FCameraAction.Execute then
    PhotoFailed(TTakingFailureCause.UnknownError);
  {$ENDIF}
end;

procedure TfrmMain.TakeFromLibrary;
begin
  SetPhotoBusy(True);
  if not FLibraryAction.Execute then
    PhotoFailed(TTakingFailureCause.UnknownError);
end;

procedure TfrmMain.TakeFromFile;
var
  LDialog: TOpenDialog;
  LBitmap: TBitmap;
begin
  LDialog := TOpenDialog.Create(Self);
  try
    LDialog.Filter := SPhotoFilter;
    if not LDialog.Execute then
      Exit;
    LBitmap := TBitmap.Create;
    try
      LBitmap.LoadThumbnailFromFile(LDialog.FileName, MAX_PHOTO_SIDE, MAX_PHOTO_SIDE, False);
      PhotoTaken(LBitmap);
    finally
      LBitmap.Free;
    end;
  finally
    LDialog.Free;
  end;
end;

procedure TfrmMain.PhotoClick(Sender: TObject);
var
  LList: TfrmList;
  LEntries: TArray<TListEntry>;
  LLife: ILifetime;
begin
  if FBusyUi or FPhotoBusy then
    Exit;
  LLife := FLife;
  LEntries := nil;
  if FPendingImage <> '' then
    LEntries := LEntries + [TListEntry.Create('remove', SPhotoRemove, SPhotoRemoveSub, False)];
  if FService.DocumentName <> '' then
    LEntries := LEntries + [TListEntry.Create('removepdf', SPdfRemove, FService.DocumentName, False)];
  {$IF DEFINED(ANDROID) OR DEFINED(IOS)}
  LEntries := LEntries + [TListEntry.Create('camera', SPhotoCamera, SPhotoCameraSub, False),
    TListEntry.Create('library', SPhotoLibrary, '', False)];
  {$ELSE}
  LEntries := LEntries + [TListEntry.Create('file', SPhotoFile, '', False)];
  {$ENDIF}
  LEntries := LEntries + [TListEntry.Create('pdf', SPdfAttach, SPdfAttachSub, False)];

  LList := TfrmList.Create(Self);
  LList.Setup(SPhotoTitle, LEntries, False, '', nil);
  ShowModalAndFree(LList,
    procedure(AResult: TModalResult)
    var
      LKey: string;
    begin
      if AResult <> mrOk then
        Exit;
      LKey := LList.SelectedKey;
      // Системные экраны камеры и галереи открываем уже после закрытия нашего меню
      TThread.ForceQueue(nil,
        procedure
        begin
          if not LLife.Alive then
            Exit;
          try
            if LKey = 'remove' then
              ClearPhoto
            else if LKey = 'camera' then
              TakeFromCamera
            else if LKey = 'library' then
              TakeFromLibrary
            else if LKey = 'removepdf' then
            begin
              FService.ClearDocument;
              if FPendingImage = '' then
                ClearPhoto
              else
                UpdateSendCaption;
            end
            else if LKey = 'pdf' then
              AttachPdf
            else if LKey = 'file' then
              TakeFromFile;
          except
            on E: Exception do
            begin
              SetPhotoBusy(False);
              ShowMessage(E.Message);
            end;
          end;
        end);
    end);
end;

procedure TfrmMain.AttachPdf;
var
  LLife: ILifetime;
begin
  LLife := FLife;
  SetPhotoBusy(True);
  PickPdf(MAX_PDF_BYTES,
    procedure(const AName: string; const ABytes: TBytes)
    begin
      if not LLife.Alive then
        Exit;
      ShowToast(SPdfReading);
      FService.ReadPdf(AName, ABytes,
        procedure(const ADocName: string; APages: Integer; ATruncated: Boolean; const AError: string;
          AStale: Boolean)
        begin
          // Занятость снимаем, только если не идёт более новое чтение (устаревший колбэк не должен её сбросить)
          if not FService.PdfReading then
            SetPhotoBusy(False);
          // Диалог сменился или чтение вытеснено: вложение, подпись кнопки и сообщения не трогаем
          if AStale then
            Exit;
          if AError <> '' then
          begin
            ShowMessage(AError);
            Exit;
          end;
          // Фото в кнопке важнее подписи: пока фото прикреплено, миниатюра остаётся
          if FPendingImage = '' then
            ButtonText(FBtnPhoto).Text := 'PDF';
          UpdateSendCaption;
          if ATruncated then
            ShowToast(Format(SPdfTruncated, [ADocName, APages]))
          else
            ShowToast(Format(SPdfAttached, [ADocName, APages]));
        end);
    end,
    procedure
    begin
      if LLife.Alive then
        SetPhotoBusy(False);
    end,
    procedure(const AMessage: string)
    begin
      if not LLife.Alive then
        Exit;
      SetPhotoBusy(False);
      ShowMessage(AMessage);
    end);
end;

procedure TfrmMain.OpenFile(const AName, ABase64: string);
begin
  try
    ExportFile(FScroll, TNetEncoding.Base64String.DecodeStringToBytes(ABase64), AName, 'PDF|*.pdf');
  except
    on E: Exception do
      ShowMessage('Не удалось открыть файл: ' + E.Message);
  end;
end;

procedure TfrmMain.AskNetworkApproval(const ACode: string; ADecide: TProc<TNetworkDecision>;
  ARegisterDismiss: TProc<TProc>);
var
  LForm: TfrmNetworkApproval;
  LDecide: TProc<TNetworkDecision>;
  LClosed: Boolean;
begin
  LDecide := ADecide;
  LClosed := False;
  HideKeyboard;
  LForm := TfrmNetworkApproval.CreateApproval(Self, ACode);
  // Если запрос истёк (60 с без ответа) или отменён, пока окно открыто, сервис просит закрыть его: иначе поздний
  // выбор «Разрешить» висел бы без последствий, но вводил бы в заблуждение
  ARegisterDismiss(
    procedure
    begin
      if not LClosed then
        LForm.ModalResult := mrCancel;
    end);
  ShowModalAndFree(LForm,
    procedure(AResult: TModalResult)
    begin
      LClosed := True;
      // Закрытие окна кнопкой «Назад» — отказ; после таймаута или отмены билет уже закрыт и решение игнорируется
      if AResult = mrYes then
        LDecide(ndDialog)
      else if AResult = mrOk then
        LDecide(ndOnce)
      else
        LDecide(ndDeny);
    end);
end;

procedure TfrmMain.OpenImage(const ABase64: string);
var Preview: TfrmImagePreview;
begin
  try
    Preview := TfrmImagePreview.CreateImage(Self, ABase64);
    ShowModalAndFree(Preview, procedure(AResult: TModalResult) begin end);
  except
    on E: Exception do ShowMessage('Не удалось открыть изображение: ' + E.Message);
  end;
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

procedure TfrmMain.StartRequest(const AText: string; ARetry: Boolean; const AImage: string;
  const AThinkingOverride: string);
var
  LDelta: TChatDeltaProc;
  LReasoning: TChatDeltaProc;
  LStatus: TChatDeltaProc;
  LDone: TChatDoneProc;
  LImageReceived: TGeneratedImageProc;
  LImageProgress: TImageProgressProc;
  LFileReceived: TGeneratedFileProc;
  LDocName: string;
begin
  HideKeyboard;
  // Имя вложения запоминаем до отправки: сервис сбрасывает его, когда вопрос ушёл в историю
  LDocName := FService.DocumentName;
  if ARetry then
    FView.RemoveLastAssistant
  else
  begin
    var LUserBubble: TChatBubble;
    if LDocName <> '' then
      LUserBubble := FView.Add(crUser, Format(SPdfPrefix, [LDocName]) + sLineBreak + AText)
    else
      LUserBubble := FView.Add(crUser, AText);
    if AImage <> '' then
      FView.SetImage(LUserBubble, AImage);
  end;
  FCurrentBubble := FView.Add(crAssistant, SThinking);
  FReply := '';
  FThought := '';
  FImageRequest := IsImageCommand(AText);
  FImageFinal := False;
  FFileFinal := False;
  FCurrentBubble.Txt.Color := clrText;
  FRenderDirty := False;
  FShown := 0;
  FStatus := '';
  FQuickMode := AThinkingOverride <> '';
  // Читаем настройку один раз на запрос: таймер перерисовки не должен ходить за ней в файл
  if AThinkingOverride <> '' then
    FRequestLevel := AThinkingOverride
  else
    FRequestLevel := FService.ThinkingLevel;
  FThinkingOff := SameText(FRequestLevel, 'off');
  FRequestWatch := TStopwatch.StartNew;
  FBtnQuick.Visible := False;
  SetChipsVisible(True);
  FRenderTimer.Enabled := True;
  FView.SetStreaming(FCurrentBubble, True);
  SetBusyUi(True);
  RenderStreaming;

  LDelta :=
    procedure(const ADelta: string)
    begin
      FReply := FReply + ADelta;
      FStatus := '';
      FRenderDirty := True;
      // Ответ пошёл: «Ответить быстрее» больше не нужна, не ждём следующего кадра таймера
      if FBtnQuick.Visible then
      begin
        FBtnQuick.Visible := False;
        SetChipsVisible(True);
      end;
    end;
  LReasoning :=
    procedure(const AThought: string)
    begin
      // Размышления показываем приглушённо, пока не пошёл сам ответ; в историю они не пишутся.
      FThought := FThought + AThought;
      FStatus := '';
      if FReply = '' then
        FRenderDirty := True;
    end;
  LStatus :=
    procedure(const AStatus: string)
    begin
      // «Ищу: …» — размышления следующего круга начинаются заново, а не дописываются к прошлым
      FThought := '';
      FStatus := AStatus;
      if AStatus.StartsWith('Изображение') or AStatus.StartsWith('Рисую:') then
        FImageRequest := True;
      FRenderDirty := True;
    end;
  LDone :=
    procedure(AFinish: TChatFinish; const AError: string)
    var
      LRun: TChatRunInfo;
    begin
      FRenderTimer.Enabled := False;
      FStatus := '';
      if FCurrentBubble <> nil then
      begin
        FView.SetThinking(FCurrentBubble, False);
        FView.SetStreaming(FCurrentBubble, False);
        if not FImageFinal then FView.ClearImage(FCurrentBubble);
        FView.SetImageProgress(FCurrentBubble, 0, 0);
      end;
      FBtnQuick.Visible := False;
      SetChipsVisible(True);
      // Дорисовываем то, что ещё не раскрыто
      if FReply <> '' then
        RenderStreaming(True);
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
          if FImageFinal then
            FView.SetText(FCurrentBubble, 'Изображение создано.')
          else if FFileFinal then
            FView.SetText(FCurrentBubble, 'PDF создан.')
          else if AFinish = cfStopped then
            FView.SetText(FCurrentBubble, SStopped)
          else
            FView.SetText(FCurrentBubble, SThinking);
        end;

        // Время ответа и источники — только у нормально завершённого ответа с текстом
        if (AError = '') and (FReply <> '') and (AFinish in [cfComplete, cfLength]) then
        begin
          LRun := FService.LastRun;
          if FQuickMode then
            FView.SetFooter(FCurrentBubble, FooterText(LRun) + ' · ' + SFooterQuick)
          else
            FView.SetFooter(FCurrentBubble, FooterText(LRun));
          if Length(LRun.Sources) > 0 then
            FView.SetSources(FCurrentBubble, LRun.Sources);
        end;
      end;
      FCurrentBubble := nil;
      SetBusyUi(False);
    end;

  LImageReceived :=
    procedure(const ABase64: string; AFinal: Boolean)
    begin
      if FCurrentBubble = nil then Exit;
      FImageRequest := True;
      FImageFinal := AFinal;
      FView.SetImage(FCurrentBubble, ABase64);
      if AFinal then FView.SetImageProgress(FCurrentBubble, 0, 0);
      FBtnQuick.Visible := False;
      SetChipsVisible(True);
    end;

  LImageProgress :=
    procedure(const AStatus: string; AStep, ATotal: Integer)
    begin
      FImageRequest := True;
      if FCurrentBubble <> nil then FView.SetImageProgress(FCurrentBubble, AStep, ATotal);
    end;

  LFileReceived :=
    procedure(const AName: string; const ABase64: string)
    begin
      if FCurrentBubble = nil then Exit;
      FFileFinal := True;
      FView.SetFile(FCurrentBubble, AName, ABase64);
    end;

  if ARetry then
    FService.Retry(LDelta, LReasoning, LStatus, LDone, AThinkingOverride, LImageReceived, LImageProgress, LFileReceived)
  else
    FService.Send(AText, AImage, LDelta, LReasoning, LStatus, LDone, LImageReceived, LImageProgress, LFileReceived);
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
      begin
        // Фокус в поле ввода не ставим: окно истории ещё закрывается, а фокус на поле другой формы в этот момент небезопасен
        FService.NewConversation;
        ResetChatView;
        SetBusyUi(False);
      end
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
