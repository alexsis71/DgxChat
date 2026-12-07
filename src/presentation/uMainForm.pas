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
    FBtnRefresh: TRectangle;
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
    /// <summary>Код создал файлы в текущем ответе (если текста нет, показываем «Файлы готовы»).</summary>
    FRunFiles: Boolean;
    /// <summary>В поле ввода правится последний вопрос: «Отправить» превращается в «Изменить».</summary>
    FEditing: Boolean;
    /// <summary>Меню сообщения уже открыто или только что закрыто: долгое нажатие присылает жест не один раз, и без
    /// этого поверх друг друга открывалось несколько окон меню (мерцание, закрытие только после нескольких нажатий).</summary>
    FMenuOpen: Boolean;
    FMenuBlockUntil: UInt64;
    FLife: ILifetime;
    FPhotoBusy: Boolean;
    FCameraAction: TTakePhotoFromCameraAction;
    FLibraryAction: TTakePhotoFromLibraryAction;
    FBtnThink: TRectangle;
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
    FModelTimer: TTimer;
    FModelQueryPending: Boolean;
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
    procedure RefreshClick(Sender: TObject);
    procedure UpdateSharedUi;
    procedure SettingsClick(Sender: TObject);
    procedure ThinkClick(Sender: TObject);
    procedure QuickClick(Sender: TObject);
    function ThinkingHeader: string;
    procedure UpdateThinkCaption;
    procedure CopyText(const AText: string);
    procedure ShowToast(const AText: string);
    procedure ToastTimerTick(Sender: TObject);
    procedure RenderTick(Sender: TObject);
    procedure RenderStreaming(AFlush: Boolean = False);
    procedure UpdateModelCaption;
    procedure RefreshModelCaption(Sender: TObject);
    procedure SetBusyUi(ABusy: Boolean);
    procedure UpdateSendCaption;
    procedure InputChanged(Sender: TObject);
    procedure StartRequest(const AText: string; ARetry: Boolean; const AImage: string = '';
      const AThinkingOverride: string = ''; AContinue: Boolean = False);
    procedure HideKeyboard;
    procedure OpenImage(const ABase64: string);
    procedure UseImage(const ABase64: string; AEdit: Boolean);
    procedure AskNetworkApproval(const ACode: string; ADecide: TProc<TNetworkDecision>;
      ARegisterDismiss: TProc<TProc>; APackages: Boolean = False);
    procedure PhotoClick(Sender: TObject);
    procedure TakeFromCamera;
    procedure TakeFromLibrary;
    procedure TakeFromFile;
    procedure AttachPdf;
    procedure AttachAnyFile;
    procedure UpdateAttachCaption;
    procedure OpenAttachment(AId: Int64; const AName: string);
    procedure BubbleMenu(const ARequest: TBubbleMenuRequest);
    procedure SendEdit;
    procedure OpenFile(const AName, ABase64: string);
    procedure OpenCode(const AName, AText: string);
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
  uSharedChatRepository,
  uFileExport,
  uFilePicker,
  uImageHeader,
  uPdfClient,
  uSettingsForm,
  uOpenAiChatClient,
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
  // Значки верхней панели и «+» вложения крупнее обычного текста кнопок
  TOP_GLYPH_SIZE = 22;
  PLUS_GLYPH_SIZE = 26;
  // Столько принимает песочница на все файлы диалога вместе
  MAX_ATTACH_BYTES = 16 * 1024 * 1024;

resourcestring
  SSend = 'Отправить';
  SStop = 'Стоп';
  SRetry = 'Повторить';
  // короче «Продолжить»: на кнопке «Отправить» это слово переносилось на вторую строку
  SContinue = 'Дописать';
  SPhoto = '📎';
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
  SPhotoRemoveManySub = 'Прикреплено фото: %d (убираются все)';
  SImagesPrefix = '[Фото: %d]';
  SImagesLimit = 'Не больше %d фото в сообщении';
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
  SModelAutoShort = 'авто';
  SLimitHint = 'Лимит запусков кода исчерпан. «Отправить» продолжит работу: файлы диалога сохранены.';
  SLimitContinue = 'Продолжай';
  SHistoryTitle = 'История';
  SNewChat = 'Новый';
  STabMine = 'Мои';
  STabShared = 'Общие';
  SHistoryRefresh = 'Обновить';
  SCopying = 'Копирую в общие…';
  SCopiedShared = 'Скопировано в «Общие»';
  SCopyFailed = 'Не удалось скопировать: ';
  SSharedLoadFailed = 'Не удалось загрузить общие чаты: ';
  SSharedOpenFailed = 'Не удалось открыть общий чат: ';
  SSharedRefreshed = 'Чат обновлён';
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
  SStopped = '(остановлено)';
  SLengthNote = '[Ответ обрезан: достигнут лимит токенов]';
  SFileAttach = 'Прикрепить файл';
  SFileAttachSub = 'Документы, таблицы или аудио для команды /transcribe';
  SFileRemove = 'Убрать файлы';
  SFileAttached = 'Прикреплено файлов: %d. Новый: %s';
  SFilesPrefix = '[Файлы: %s]';
  SFilesQuestion = 'Что в этих файлах?';
  SFilesFilter = 'Все файлы|*.*';
  SFileNeedsCode = 'Файлы обрабатываются кодом. Включите «Выполнение кода (Python)» в настройках.';
  SMsgTitle = 'Сообщение';
  SMsgCopy = 'Копировать';
  SMsgRegen = 'Повторить ответ';
  SMsgRegenSub = 'Другой ответ на тот же вопрос';
  SMsgEdit = 'Изменить вопрос';
  SMsgEditSub = 'Исправить текст и спросить заново';
  SEditHint = 'Исправьте вопрос и нажмите «Изменить»';
  SImageAttached = 'Изображение прикреплено к сообщению';
  SImageEditHint = 'Опишите, что изменить, и нажмите «Отправить»';
  SSendEdit = 'Изменить';

function IfThenFiles(ACount: Integer): string;
begin
  if ACount = 1 then
    Result := 'Файл'
  else
    Result := 'Файлы';
end;

function StartsWithAttachMark(const AText: string): Boolean;
begin
  Result := AText.StartsWith(Copy(SPdfPrefix, 1, Pos('%', SPdfPrefix) - 1)) or
    AText.StartsWith(Copy(SFilesPrefix, 1, Pos('%', SFilesPrefix) - 1));
end;

/// <summary>У вопроса с вложениями первые строки — пометки «[PDF: …]» и «[Файлы: …]»: при правке текста они остаются.</summary>
function KeepAttachPrefix(const AOld, ANew: string): string;
var
  LRest: string;
  LPos: Integer;
begin
  Result := '';
  LRest := AOld;
  while StartsWithAttachMark(LRest) do
  begin
    LPos := LRest.IndexOf(sLineBreak);
    if LPos < 0 then
      Break;
    Result := Result + LRest.Substring(0, LPos + Length(sLineBreak));
    LRest := LRest.Substring(LPos + Length(sLineBreak));
  end;
  Result := Result + ANew;
end;

{ TfrmMain }

procedure TfrmMain.FormCreate(Sender: TObject);
var
  LRepository: IChatRepository;
  LLife: ILifetime;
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
  FService := TChatService.Create(FStore, LRepository, TSharedChatRepository.Create(FStore));
  BuildUi;
  FView := TChatView.Create(FScroll);
  // Модель просит интернет для кода: решает пользователь (на диалог, один раз или отказ)
  FService.OnNetworkRequest :=
    procedure(const ACode: string; ADecide: TProc<TNetworkDecision>; ARegisterDismiss: TProc<TProc>)
    begin
      AskNetworkApproval(ACode, ADecide, ARegisterDismiss);
    end;
  FService.OnPackageRequest :=
    procedure(const ACode: string; ADecide: TProc<TNetworkDecision>; ARegisterDismiss: TProc<TProc>)
    begin
      AskNetworkApproval(ACode, ADecide, ARegisterDismiss, True);
    end;
  FView.OnOpenImage :=
    procedure(ABase64: string)
    begin
      OpenImage(ABase64);
    end;
  FView.OnOpenCode :=
    procedure(AName: string; AText: string)
    begin
      OpenCode(AName, AText);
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
  FView.OnOpenAttachment :=
    procedure(AId: Int64; AName: string)
    begin
      OpenAttachment(AId, AName);
    end;
  FView.OnLoadFile :=
    function(AId: Int64): TBytes
    begin
      Result := FService.LoadFileData(AId);
    end;
  FView.OnBubbleMenu :=
    procedure(ARequest: TBubbleMenuRequest)
    begin
      BubbleMenu(ARequest);
    end;
  // Код создал файлы: кнопки появляются в текущем ответе сразу, не дожидаясь конца
  FService.OnFilesCreated :=
    procedure(const AFiles: TArray<TChatFileRef>)
    begin
      FRunFiles := True;
      if FCurrentBubble <> nil then
        FView.SetFiles(FCurrentBubble, AFiles);
    end;
  UpdateModelCaption;
  UpdateThinkCaption;
  SetBusyUi(False);
  LLife := FLife;
  TThread.ForceQueue(nil,
    procedure
    var
      LSettings: TChatSettings;
      LPrompt: TSharedSystemPrompt;
    begin
      if not LLife.Alive then Exit;
      try
        LSettings := FStore.Load;
        if Trim(LSettings.BaseUrl) = '' then Exit;
        LPrompt := TSharedChatRepository.ReadSystemPrompt(LSettings);
        if not LLife.Alive then Exit;
        LSettings.SystemPrompt := LPrompt.Text;
        FStore.Save(LSettings);
      except
        on E: Exception do Log.d('DgxChat: общий промпт не загружен: ' + E.Message);
      end;
    end);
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
  FBtnModel := CreateButton(FTop, '', clrSidebar, clrAccent2, nil);
  FBtnModel.HitTest := False;
  FBtnNew := CreateButton(FTop, '+', clrSidebar, clrAccent2, NewClick);
  FBtnSettings := CreateButton(FTop, '⚙', clrSidebar, clrAccent2, SettingsClick);
  // Обновить открытый общий чат (сообщения с других устройств): видна только в общем чате
  FBtnRefresh := CreateButton(FTop, '↻', clrSidebar, clrAccent2, RefreshClick);
  FBtnRefresh.Visible := False;
  ButtonText(FBtnRefresh).Font.Size := TOP_GLYPH_SIZE;
  ButtonText(FBtnHistory).Font.Size := TOP_GLYPH_SIZE;
  ButtonText(FBtnNew).Font.Size := TOP_GLYPH_SIZE;
  ButtonText(FBtnSettings).Font.Size := TOP_GLYPH_SIZE;

  FBottom := CreateRect(Self, clrSidebar, TAlphaColorRec.Null, 0);
  FBottom.Align := TAlignLayout.Bottom;
  FBottom.Height := INPUT_BAR_HEIGHT;
  FInput := CreateMemo(FBottom, SInputHint + ' · /image описание — создать картинку · /имя — скилл');
  FInputBox := FInput.Parent as TRectangle;
  FInput.OnKeyDown := InputKeyDown;
  FInput.OnChangeTracking := InputChanged;
  FBtnSend := CreateButton(FBottom, SSend, clrAccent, clrBg, SendClick);
  FBtnPhoto := CreateButton(FBottom, SPhoto, clrPanel2, clrAccent2, PhotoClick);
  ButtonText(FBtnPhoto).Font.Size := PLUS_GLYPH_SIZE;
  FBtnThink := CreateButton(FBottom, '', clrPanel2, clrAccent2, ThinkClick);
  ButtonText(FBtnThink).Font.Size := 12;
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
  FModelTimer := TTimer.Create(Self);
  FModelTimer.Interval := 8000;
  FModelTimer.OnTimer := RefreshModelCaption;
  FModelTimer.Enabled := True;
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
  LRefreshWidth: Single;
begin
  LWidth := ClientWidth;
  FBtnHistory.SetBounds(4, 6, 48, 40);
  FBtnSettings.SetBounds(LWidth - 52, 6, 48, 40);
  FBtnNew.SetBounds(LWidth - 104, 6, 48, 40);
  LRefreshWidth := 0;
  if FBtnRefresh.Visible then
  begin
    LRefreshWidth := 52;
    FBtnRefresh.SetBounds(LWidth - 156, 6, 48, 40);
  end;
  FBtnModel.SetBounds(60, 6, Max(LWidth - 60 - 108 - LRefreshWidth, 60), 40);

  FBtnThink.SetBounds(8, 8, 132, CHIP_HEIGHT);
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
  // В общем чате в панели лишняя кнопка «↻»: подпись «модель: авто» не помещается и переносилась на вторую строку
  if (LModel = SModelAuto) and (FBtnRefresh <> nil) and FBtnRefresh.Visible then
    LModel := SModelAutoShort;
  ButtonText(FBtnModel).WordWrap := False;
  ButtonText(FBtnModel).Trimming := TTextTrimming.Character;
  ButtonText(FBtnModel).Text := LModel;
  RefreshModelCaption(nil);
end;

procedure TfrmMain.RefreshModelCaption(Sender: TObject);
var
  LTarget: TChatSettings;
  LLife: ILifetime;
begin
  if FModelQueryPending then Exit;
  LTarget := FStore.Load;
  if Trim(LTarget.BaseUrl) = '' then Exit;
  FModelQueryPending := True;
  LLife := FLife;
  TOpenAiChatClient.QueryModelStateAsync(LTarget, '',
    procedure(AState: TModelSwitchState; AError: string)
    var
      LCurrent: TChatSettings;
    begin
      if not LLife.Alive then Exit;
      FModelQueryPending := False;
      LCurrent := FStore.Load;
      if (LCurrent.BaseUrl <> LTarget.BaseUrl) or (LCurrent.UserName <> LTarget.UserName) or
        (LCurrent.Password <> LTarget.Password) then Exit;
      if AState.ActiveModel <> '' then
        ButtonText(FBtnModel).Text := AState.ActiveModel
      else if AState.Supported then
        ButtonText(FBtnModel).Text := AState.Caption
      else if AError <> '' then
        ButtonText(FBtnModel).Text := 'Модель DGX недоступна';
    end);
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
var
  LWidth: Single;
begin
  (FToast.Children[0] as TText).Text := AText;
  // Длинные сообщения («Файл прикреплён: имя») шире стандартной плашки, но не шире экрана
  LWidth := Min(ClientWidth - 24, Max(TOAST_WIDTH, Round(Length(AText) * 8.5) + 24));
  FToast.SetBounds((ClientWidth - LWidth) / 2,
    ClientHeight - INPUT_BAR_HEIGHT - TOAST_HEIGHT - 12, LWidth, TOAST_HEIGHT);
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
  FBtnRefresh.Enabled := not ABusy;
  FBtnPhoto.Enabled := not (FBusyUi or FPhotoBusy);
  UpdateSendCaption;
end;

procedure TfrmMain.UpdateSendCaption;
begin
  if FBusyUi then
    ButtonText(FBtnSend).Text := SStop
  else if FEditing then
    ButtonText(FBtnSend).Text := SSendEdit
  // «Повторить» вместо «Отправить», когда последний вопрос остался без ответа и поле пустое
  else if (Trim(FInput.Text) = '') and (FPendingImage = '') and (FService <> nil) and (FService.DocumentName = '') and
    (FService.PendingFileCount = 0) and FService.CanContinue then
    ButtonText(FBtnSend).Text := SContinue
  else if (Trim(FInput.Text) = '') and (FPendingImage = '') and (FService <> nil) and (FService.DocumentName = '') and
    (FService.PendingFileCount = 0) and FService.CanRetry then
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
  // Текст правки относился к вопросу прежнего диалога: при смене диалога поле очищаем (обычный черновик не трогаем)
  if FEditing then
    FInput.Text := '';
  FEditing := False;
  FService.ClearDocument;
  FService.ClearFiles;
  ClearPhoto;
  // Запрос отсоединён (Detach), его завершение интерфейсу уже не придёт: всё, что оно возвращало, сбрасываем здесь
  FRenderTimer.Enabled := False;
  FRenderDirty := False;
  FShown := 0;
  FStatus := '';
  FQuickMode := False;
  FBtnQuick.Visible := False;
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
  LPrefix: string;
  LNames: string;
  LFile: TChatFileRef;
begin
  if (AMessage.Role = crAssistant) and SplitSources(AMessage.Content, LBody, LSources) then
  begin
    LBubble := FView.Add(AMessage.Role, LBody);
    FView.SetSources(LBubble, LSources);
    if AMessage.ImageBase64 <> '' then FView.SetImage(LBubble, AMessage.ImageBase64);
  end
  else
  begin
    LPrefix := '';
    if AMessage.DocName <> '' then
      LPrefix := Format(SPdfPrefix, [AMessage.DocName]) + sLineBreak;
    if (AMessage.Role = crUser) and (Length(AMessage.Files) > 0) then
    begin
      LNames := '';
      for LFile in AMessage.Files do
      begin
        if LNames <> '' then
          LNames := LNames + ', ';
        LNames := LNames + LFile.Name;
      end;
      LPrefix := LPrefix + Format(SFilesPrefix, [LNames]) + sLineBreak;
    end;
    if (AMessage.Role = crUser) and (ImageCount(AMessage.ImageBase64) > 1) then
      LPrefix := LPrefix + Format(SImagesPrefix, [ImageCount(AMessage.ImageBase64)]) + sLineBreak;
    LBubble := FView.Add(AMessage.Role, LPrefix + AMessage.Content);
    if AMessage.ImageBase64 <> '' then
      FView.SetImage(LBubble, FirstImage(AMessage.ImageBase64));
  end;
  if (AMessage.Role = crAssistant) and (AMessage.FileBase64 <> '') then
    FView.SetFile(LBubble, AMessage.FileName, AMessage.FileBase64);
  if (AMessage.Role = crAssistant) and (Length(AMessage.Files) > 0) then
    FView.SetFiles(LBubble, AMessage.Files);
end;

procedure TfrmMain.SendClick(Sender: TObject);
var
  LText: string;
  LImage: string;
  LHasAttachment: Boolean;
begin
  if FService.Busy then
  begin
    FService.Cancel;
    Exit;
  end;
  if FEditing then
  begin
    SendEdit;
    Exit;
  end;

  LText := Trim(FInput.Text);
  LHasAttachment := (FPendingImage <> '') or (FService.DocumentName <> '') or (FService.PendingFileCount > 0);
  if (LText = '') and not LHasAttachment then
  begin
    // пустое поле + «Продолжить» (оборванный ответ) или «Повторить»
    if FService.CanContinue then
      StartRequest('', False, '', '', True)
    else if FService.CanRetry then
      StartRequest('', True);
    Exit;
  end;
  if LText = '' then
  begin
    if FPendingImage <> '' then
      LText := SPhotoQuestion
    else if FService.DocumentName <> '' then
      LText := SPdfQuestion
    else
      LText := SFilesQuestion;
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
  if FService <> nil then
    FService.ClearReference;
  FBtnPhoto.Fill.Bitmap.Bitmap.SetSize(0, 0);
  FBtnPhoto.Fill.Kind := TBrushKind.Solid;
  FBtnPhoto.Fill.Color := clrPanel2;
  UpdateAttachCaption;
end;

procedure TfrmMain.UpdateAttachCaption;
begin
  // Миниатюра фото важнее подписи
  // Скрепка — крупный значок, подписи «PDF» и «Файл» — обычным мелким текстом
  ButtonText(FBtnPhoto).Font.Size := 12;
  if FPendingImage <> '' then
  begin
    if ImageCount(FPendingImage) > 1 then
      ButtonText(FBtnPhoto).Text := '×' + IntToStr(ImageCount(FPendingImage))
    else
      ButtonText(FBtnPhoto).Text := '';
  end
  else if (FService <> nil) and (FService.DocumentName <> '') then
  begin
    // PDF и файлы вместе: под «PDF» второй строкой число файлов
    ButtonText(FBtnPhoto).Text := 'PDF';
    if FService.PendingFileCount > 0 then
      ButtonText(FBtnPhoto).Text := 'PDF' + sLineBreak + '+' + IntToStr(FService.PendingFileCount);
  end
  else if (FService <> nil) and (FService.PendingFileCount > 0) then
    // «Файл 1», «Файлы 3»: число прикреплённых файлов второй строкой
    ButtonText(FBtnPhoto).Text := IfThenFiles(FService.PendingFileCount) + sLineBreak +
      IntToStr(FService.PendingFileCount)
  else
  begin
    ButtonText(FBtnPhoto).Text := SPhoto;
    ButtonText(FBtnPhoto).Font.Size := PLUS_GLYPH_SIZE;
  end;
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
  // Фото добавляются по одному, до предела; образец для правки сбрасывается только при первом
  if ImageCount(FPendingImage) >= MAX_MESSAGE_IMAGES then
  begin
    ShowToast(Format(SImagesLimit, [MAX_MESSAGE_IMAGES]));
    Exit;
  end;
  if FPendingImage = '' then
    FService.ClearReference;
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

    // Миниатюра первого фото вместо подписи «Фото» (при нескольких на ней число); нажатие открывает меню с удалением вложений.
    if FPendingImage = '' then
    begin
      FBtnPhoto.Fill.Kind := TBrushKind.Bitmap;
      FBtnPhoto.Fill.Bitmap.WrapMode := TWrapMode.TileStretch;
      FBtnPhoto.Fill.Bitmap.Bitmap.Assign(LBitmap);
      FPendingImage := LEncoded;
    end
    else
      FPendingImage := FPendingImage + #10 + LEncoded;
    UpdateAttachCaption;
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
  LRemoveSub: string;
begin
  if FBusyUi or FPhotoBusy then
    Exit;
  LLife := FLife;
  LEntries := nil;
  if FPendingImage <> '' then
  begin
    LRemoveSub := SPhotoRemoveSub;
    if ImageCount(FPendingImage) > 1 then
      LRemoveSub := Format(SPhotoRemoveManySub, [ImageCount(FPendingImage)]);
    LEntries := LEntries + [TListEntry.Create('remove', SPhotoRemove, LRemoveSub, False)];
  end;
  if FService.DocumentName <> '' then
    LEntries := LEntries + [TListEntry.Create('removepdf', SPdfRemove, FService.DocumentName, False)];
  if FService.PendingFileCount > 0 then
    LEntries := LEntries + [TListEntry.Create('removefiles', SFileRemove, FService.PendingFileNames, False)];
  {$IF DEFINED(ANDROID) OR DEFINED(IOS)}
  LEntries := LEntries + [TListEntry.Create('camera', SPhotoCamera, SPhotoCameraSub, False),
    TListEntry.Create('library', SPhotoLibrary, '', False)];
  {$ELSE}
  LEntries := LEntries + [TListEntry.Create('file', SPhotoFile, '', False)];
  {$ENDIF}
  LEntries := LEntries + [TListEntry.Create('pdf', SPdfAttach, SPdfAttachSub, False),
    TListEntry.Create('attach', SFileAttach, SFileAttachSub, False)];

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
            else if LKey = 'removefiles' then
            begin
              FService.ClearFiles;
              UpdateAttachCaption;
            end
            else if LKey = 'pdf' then
              AttachPdf
            else if LKey = 'attach' then
              AttachAnyFile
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
          UpdateAttachCaption;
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

procedure TfrmMain.AttachAnyFile;
var
  LLife: ILifetime;
begin
  // Файлы читает код в песочнице: без него прикреплять нечего
  if not FService.CodeEnabled then
  begin
    ShowMessage(SFileNeedsCode);
    Exit;
  end;
  LLife := FLife;
  SetPhotoBusy(True);
  PickFile(MAX_ATTACH_BYTES, '*/*', SFilesFilter,
    procedure(const AName: string; const ABytes: TBytes)
    var
      LError: string;
    begin
      if not LLife.Alive then
        Exit;
      SetPhotoBusy(False);
      LError := FService.AttachFile(AName, ABytes);
      if LError <> '' then
      begin
        ShowMessage(LError);
        Exit;
      end;
      UpdateAttachCaption;
      ShowToast(Format(SFileAttached, [FService.PendingFileCount, AName]));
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

procedure TfrmMain.OpenAttachment(AId: Int64; const AName: string);
var
  LBytes: TBytes;
  LExt: string;
begin
  try
    LBytes := FService.LoadFileData(AId);
    if Length(LBytes) = 0 then
      raise Exception.Create('файл не найден в истории');
    LExt := ExtractFileExt(AName);
    if LExt = '' then
      LExt := '.*';
    ExportFile(FScroll, LBytes, AName, 'Файл|*' + LExt);
  except
    on E: Exception do
      ShowMessage('Не удалось открыть файл: ' + E.Message);
  end;
end;

procedure TfrmMain.BubbleMenu(const ARequest: TBubbleMenuRequest);
var
  LList: TfrmList;
  LEntries: TArray<TListEntry>;
  LText: string;
begin
  if FMenuOpen or (TThread.GetTickCount64 < FMenuBlockUntil) then
    Exit;
  FMenuOpen := True;
  LText := ARequest.Text;
  LEntries := [TListEntry.Create('copy', SMsgCopy, '', False)];
  // Повтор и правка — только пока ничего не генерируется
  if not FService.Busy then
  begin
    if ARequest.IsLast and (ARequest.Role = crAssistant) and FService.CanRegenerate then
      LEntries := LEntries + [TListEntry.Create('regen', SMsgRegen, SMsgRegenSub, False)];
    if ARequest.IsLastUser and FService.CanEditLast then
      LEntries := LEntries + [TListEntry.Create('edit', SMsgEdit, SMsgEditSub, False)];
  end;
  LList := TfrmList.Create(Self);
  LList.Setup(SMsgTitle, LEntries, False, '', nil);
  ShowModalAndFree(LList,
    procedure(AResult: TModalResult)
    var
      LKey: string;
    begin
      // Жест долгого нажатия и отпускание пальца могут прийти уже после закрытия: ещё немного новое меню не открываем
      FMenuOpen := False;
      FMenuBlockUntil := TThread.GetTickCount64 + 700;
      if AResult <> mrOk then
        Exit;
      LKey := LList.SelectedKey;
      if LKey = 'copy' then
        CopyText(LText)
      else if (LKey = 'regen') and (not FService.Busy) and FService.CanRegenerate then
        StartRequest('', True)
      else if (LKey = 'edit') and (not FService.Busy) and FService.CanEditLast then
      begin
        // Фокус в поле не ставим: окно меню ещё закрывается
        FEditing := True;
        FInput.Text := FService.LastUserText;
        UpdateSendCaption;
        ShowToast(SEditHint);
      end;
    end);
end;

procedure TfrmMain.SendEdit;
var
  LText: string;
  LError: string;
begin
  FEditing := False;
  LText := Trim(FInput.Text);
  // Пустое поле — отказ от правки
  if LText = '' then
  begin
    UpdateSendCaption;
    Exit;
  end;
  LError := FService.EditLastUser(LText);
  if LError <> '' then
  begin
    ShowMessage(LError);
    UpdateSendCaption;
    Exit;
  end;
  FInput.Text := '';
  // Ответ на старый вопрос убираем; пузырь вопроса получает новый текст, пометки о вложениях остаются
  FView.RemoveLastAssistant;
  FView.SetLastUserText(KeepAttachPrefix(FView.LastUserText, LText));
  StartRequest('', True);
end;

procedure TfrmMain.OpenCode(const AName, AText: string);
begin
  try
    // Код отдаётся как есть, в UTF-8: на телефоне — «Поделиться», на ПК — «Сохранить»
    ExportFile(FScroll, TEncoding.UTF8.GetBytes(AText), AName, 'Код|*' + ExtractFileExt(AName));
  except
    on E: Exception do
      ShowMessage('Не удалось отдать код: ' + E.Message);
  end;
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
  ARegisterDismiss: TProc<TProc>; APackages: Boolean);
var
  LForm: TfrmNetworkApproval;
  LDecide: TProc<TNetworkDecision>;
  LClosed: Boolean;
begin
  LDecide := ADecide;
  LClosed := False;
  HideKeyboard;
  LForm := TfrmNetworkApproval.CreateApproval(Self, ACode, APackages);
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
var
  Preview: TfrmImagePreview;
  LImage: string;
begin
  LImage := ABase64;
  try
    Preview := TfrmImagePreview.CreateImage(Self, ABase64);
    ShowModalAndFree(Preview,
      procedure(AResult: TModalResult)
      begin
        // Работает для любого изображения ленты: фото пользователя, результат генерации, сохранённая история
        if AResult = mrYes then
          UseImage(LImage, False)
        else if AResult = mrRetry then
          UseImage(LImage, True);
      end);
  except
    on E: Exception do ShowMessage('Не удалось открыть изображение: ' + E.Message);
  end;
end;

procedure TfrmMain.UseImage(const ABase64: string; AEdit: Boolean);
var
  LBytes: TBytes;
  LStream: TBytesStream;
  LBitmap: TBitmap;
  LText: string;
begin
  try
    LBytes := TNetEncoding.Base64String.DecodeStringToBytes(ABase64);
    // размер по заголовку: огромное изображение не декодируем целиком
    EnsureDecodable(LBytes);
    LStream := TBytesStream.Create(LBytes);
    try
      LBitmap := TBitmap.Create;
      try
        LBitmap.LoadFromStream(LStream);
        // Для vision — то же вложение, что снимок: уменьшение до предела и JPEG. «В сообщение» добавляет фото к уже
        // прикреплённым, «Изменить» заменяет их: образцом для правки служит одна картинка
        if AEdit then
          ClearPhoto;
        AttachBitmap(LBitmap);
      finally
        LBitmap.Free;
      end;
    finally
      LStream.Free;
    end;
  except
    on E: Exception do
    begin
      ShowMessage(E.Message);
      Exit;
    end;
  end;
  // Правка текста вопроса в поле прерывается: к сообщению теперь относится изображение
  FEditing := False;
  if not AEdit then
  begin
    UpdateSendCaption;
    ShowToast(SImageAttached);
    Exit;
  end;
  // «Изменить»: образцом служит исходная картинка (PNG с прозрачностью, полный размер); она не идёт в vision
  FService.AttachReference(ABase64);
  // Пользователь описывает правку командой /image
  LText := Trim(FInput.Text);
  if not IsImageCommand(LText) then
    FInput.Text := Trim('/image ' + LText) + ' ';
  UpdateSendCaption;
  ShowToast(SImageEditHint);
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
  const AThinkingOverride: string; AContinue: Boolean);
var
  LDelta: TChatDeltaProc;
  LReasoning: TChatDeltaProc;
  LStatus: TChatDeltaProc;
  LDone: TChatDoneProc;
  LImageReceived: TGeneratedImageProc;
  LImageProgress: TImageProgressProc;
  LFileReceived: TGeneratedFileProc;
  LDocName: string;
  LFileNames: string;
  LPrefix: string;
  LPartial: string;
begin
  HideKeyboard;
  // Имя вложения запоминаем до отправки: сервис сбрасывает его, когда вопрос ушёл в историю
  LDocName := FService.DocumentName;
  LFileNames := FService.PendingFileNames;
  // Начало дописываемого ответа берём до того, как сервис уберёт его из истории
  LPartial := '';
  if AContinue then
    LPartial := FService.InterruptedText;
  if ARetry or AContinue then
    FView.RemoveLastAssistant
  else
  begin
    var LUserBubble: TChatBubble;
    LPrefix := '';
    if LDocName <> '' then
      LPrefix := Format(SPdfPrefix, [LDocName]) + sLineBreak;
    if LFileNames <> '' then
      LPrefix := LPrefix + Format(SFilesPrefix, [LFileNames]) + sLineBreak;
    // Несколько фото: в пузыре миниатюра первого и число
    if ImageCount(AImage) > 1 then
      LPrefix := LPrefix + Format(SImagesPrefix, [ImageCount(AImage)]) + sLineBreak;
    LUserBubble := FView.Add(crUser, LPrefix + AText);
    if AImage <> '' then
      FView.SetImage(LUserBubble, FirstImage(AImage));
  end;
  FCurrentBubble := FView.Add(crAssistant, SThinking);
  FReply := LPartial;
  FThought := '';
  FImageRequest := IsImageCommand(AText);
  FImageFinal := False;
  FFileFinal := False;
  FRunFiles := False;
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
          else if FRunFiles then
            FView.SetText(FCurrentBubble, 'Файлы готовы.')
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
      // Лимит запусков кода: подставляем «Продолжай», остаётся нажать «Отправить» (бюджет запусков начнётся заново)
      if (AError = '') and (AFinish in [cfComplete, cfLength]) and FService.LastRun.LimitReached and
        (Trim(FInput.Text) = '') then
      begin
        FInput.Text := SLimitContinue;
        ShowToast(SLimitHint);
      end;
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

  if AContinue then
    FService.ContinueAnswer(LDelta, LReasoning, LStatus, LDone, LImageReceived, LImageProgress, LFileReceived)
  else if ARetry then
    FService.Retry(LDelta, LReasoning, LStatus, LDone, AThinkingOverride, LImageReceived, LImageProgress, LFileReceived)
  else
    FService.Send(AText, AImage, LDelta, LReasoning, LStatus, LDone, LImageReceived, LImageProgress, LFileReceived);
end;

procedure TfrmMain.NewClick(Sender: TObject);
begin
  FService.NewConversation;
  ResetChatView;
  SetBusyUi(False);
  UpdateSharedUi;
  FInput.SetFocus;
end;

procedure TfrmMain.UpdateSharedUi;
begin
  FBtnRefresh.Visible := FService.ActiveShared;
  LayoutBars;
  UpdateModelCaption;
end;

procedure TfrmMain.RefreshClick(Sender: TObject);
var
  LMessages: TArray<TChatMessage>;
  LMessage: TChatMessage;
begin
  if FBusyUi or not FService.ActiveShared then
    Exit;
  try
    LMessages := FService.ReloadShared;
  except
    on E: Exception do
    begin
      ShowToast(SSharedOpenFailed + E.Message);
      Exit;
    end;
  end;
  ResetChatView;
  SetBusyUi(False);
  UpdateSharedUi;
  for LMessage in LMessages do
    AddHistoryMessage(LMessage);
  ShowToast(SSharedRefreshed);
end;

procedure TfrmMain.HistoryClick(Sender: TObject);
var
  LList: TfrmList;
  LTabs: TArray<string>;
  LClosed: Boolean;
begin
  LTabs := [STabMine];
  if FService.SharedAvailable then
    LTabs := LTabs + [STabShared];
  LClosed := False;

  LList := TfrmList.Create(Self);
  LList.SetupTabs(SHistoryTitle, LTabs,
    function(ATab: Integer; out AError: string): TArray<TListEntry>
    var
      LInfos: TArray<TConversationInfo>;
      LIndex: Integer;
    begin
      AError := '';
      LInfos := nil;
      try
        if ATab = 0 then
          LInfos := FService.Conversations
        else
          LInfos := FService.SharedConversations;
      except
        on E: Exception do
          AError := SSharedLoadFailed + E.Message;
      end;
      SetLength(Result, Length(LInfos));
      for LIndex := 0 to High(LInfos) do
      begin
        Result[LIndex] := TListEntry.Create(IntToStr(LInfos[LIndex].Id), LInfos[LIndex].Title,
          FormatDateTime('dd.mm.yyyy hh:nn', LInfos[LIndex].UpdatedAt),
          LInfos[LIndex].Id = FService.ConversationId);
        // скопировать в общие можно локальный диалог
        if (ATab = 0) and FService.SharedAvailable then
          Result[LIndex].ActionCaption := '☁';
      end;
    end,
    True, SNewChat,
    procedure(AKey: string)
    var
      LId: Int64;
      LWasCurrent: Boolean;
    begin
      LId := StrToInt64(AKey);
      LWasCurrent := LId = FService.ConversationId;
      // сначала удаляем (у общего чата это запрос на сервер и он может не удаться), потом сбрасываем экран
      FService.DeleteConversation(LId);
      if LWasCurrent then
      begin
        ResetChatView;
        SetBusyUi(False);
        UpdateSharedUi;
      end;
    end,
    SHistoryRefresh,
    procedure(AKey: string)
    begin
      LList.ShowStatus(SCopying);
      FService.CopyToShared(StrToInt64(AKey),
        procedure(ASharedId: Int64; const AError: string)
        var
          LText: string;
        begin
          if AError = '' then
            LText := SCopiedShared
          else
            LText := SCopyFailed + AError;
          // окно истории могли закрыть, пока шло копирование
          if LClosed then
            ShowToast(LText)
          else
          begin
            // значок строки на время копирования был «…»: возвращаем его
            LList.Reload;
            LList.ShowStatus(LText);
          end;
        end);
    end);

  ShowModalAndFree(LList,
    procedure(AResult: TModalResult)
    var
      LMessage: TChatMessage;
      LMessages: TArray<TChatMessage>;
    begin
      LClosed := True;
      if AResult = mrYes then
      begin
        // Фокус в поле ввода не ставим: окно истории ещё закрывается, а фокус на поле другой формы в этот момент небезопасен
        FService.NewConversation;
        ResetChatView;
        SetBusyUi(False);
        UpdateSharedUi;
      end
      else if AResult = mrOk then
      begin
        try
          LMessages := FService.OpenConversation(StrToInt64(LList.SelectedKey));
        except
          on E: Exception do
          begin
            // общий чат не открылся (сеть): текущий диалог остаётся как был
            ShowToast(SSharedOpenFailed + E.Message);
            Exit;
          end;
        end;
        ResetChatView;
        SetBusyUi(False);
        UpdateSharedUi;
        for LMessage in LMessages do
          AddHistoryMessage(LMessage);
      end;
    end);
end;

procedure TfrmMain.SettingsClick(Sender: TObject);
var
  LForm: TfrmSettings;
  LBefore: TChatSettings;
begin
  if FBusyUi then Exit;
  LBefore := FStore.Load;
  LForm := TfrmSettings.Create(Self);
  LForm.Settings := LBefore;
  ShowModalAndFree(LForm,
    procedure(AResult: TModalResult)
    begin
      if AResult = mrOk then
      begin
        if (LBefore.BaseUrl <> LForm.Settings.BaseUrl) or (LBefore.Password <> LForm.Settings.Password) or
          (LBefore.UserName <> LForm.Settings.UserName) then
        begin
          NewClick(nil);
          FStore.Save(LForm.Settings);
          FService.SetSharedRepository(TSharedChatRepository.Create(FStore));
        end
        else
          FStore.Save(LForm.Settings);
        UpdateModelCaption;
      end;
    end);
end;

end.
