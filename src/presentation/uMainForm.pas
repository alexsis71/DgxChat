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
  {$IF DEFINED(ANDROID)}
  System.Permissions,
  {$ENDIF}
  uChatModels,
  uChatInterfaces,
  uChatService,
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
    FLife: ILifetime;
    FPhotoBusy: Boolean;
    FCameraAction: TTakePhotoFromCameraAction;
    FLibraryAction: TTakePhotoFromLibraryAction;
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
    procedure StartRequest(const AText: string; ARetry: Boolean; const AImage: string = '');
    procedure HideKeyboard;
    procedure PhotoClick(Sender: TObject);
    procedure TakeFromCamera;
    procedure TakeFromLibrary;
    procedure TakeFromFile;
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
  uSqliteChatRepository,
  uNullChatRepository,
  uSettingsForm,
  uListForm;

const
  BAR_HEIGHT = 52;
  INPUT_BAR_HEIGHT = 112;
  INPUT_HEIGHT = 64;
  CHIP_HEIGHT = 26;
  SEND_WIDTH = 88;
  PHOTO_BUTTON = 44;

resourcestring
  SSend = 'Отправить';
  SStop = 'Стоп';
  SRetry = 'Повторить';
  SPhoto = 'Фото';
  SPhotoTitle = 'Фото к вопросу';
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
  FInput := CreateMemo(FBottom, SInputHint);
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
  FCameraAction.OnDidFinishTaking := PhotoTaken;
  FCameraAction.OnDidFailTaking := PhotoFailed;
  FCameraAction.OnDidCancelTaking := PhotoCancelled;
  FCameraAction.NeedSaveToAlbum := False;
  FLibraryAction := TTakePhotoFromLibraryAction.Create(Self);
  FLibraryAction.MaxWidth := MAX_PHOTO_SIDE;
  FLibraryAction.MaxHeight := MAX_PHOTO_SIDE;
  FLibraryAction.OnDidFinishTaking := PhotoTaken;
  FLibraryAction.OnDidFailTaking := PhotoFailed;
  FLibraryAction.OnDidCancelTaking := PhotoCancelled;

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
  FBtnPhoto.Enabled := not (FBusyUi or FPhotoBusy);
  UpdateSendCaption;
end;

procedure TfrmMain.UpdateSendCaption;
begin
  if FBusyUi then
    ButtonText(FBtnSend).Text := SStop
  // «Повторить» вместо «Отправить», когда последний вопрос остался без ответа и поле пустое
  else if (Trim(FInput.Text) = '') and (FPendingImage = '') and (FService <> nil) and FService.CanRetry then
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
  ClearPhoto;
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
  end
  else
  begin
    LBubble := FView.Add(AMessage.Role, AMessage.Content);
    if AMessage.ImageBase64 <> '' then
      FView.SetImage(LBubble, AMessage.ImageBase64);
  end;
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
  if (LText = '') and (FPendingImage = '') then
  begin
    // пустое поле + «Повторить»
    if FService.CanRetry then
      StartRequest('', True);
    Exit;
  end;
  if LText = '' then
    LText := SPhotoQuestion;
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
  {$IF DEFINED(ANDROID) OR DEFINED(IOS)}
  LEntries := LEntries + [TListEntry.Create('camera', SPhotoCamera, SPhotoCameraSub, False),
    TListEntry.Create('library', SPhotoLibrary, '', False)];
  {$ELSE}
  LEntries := LEntries + [TListEntry.Create('file', SPhotoFile, '', False)];
  {$ENDIF}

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

procedure TfrmMain.StartRequest(const AText: string; ARetry: Boolean; const AImage: string);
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
  begin
    var LUserBubble := FView.Add(crUser, AText);
    if AImage <> '' then
      FView.SetImage(LUserBubble, AImage);
  end;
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
    FService.Send(AText, AImage, LDelta, LReasoning, LStatus, LDone);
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
