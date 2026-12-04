unit uChatView;

interface

uses
  System.SysUtils,
  System.Types,
  System.UITypes,
  System.Classes,
  System.Math,
  System.Generics.Collections,
  FMX.Types,
  FMX.StdCtrls,
  FMX.Controls,
  FMX.Objects,
  FMX.Ani,
  FMX.Layouts,
  FMX.Graphics,
  FMX.TextLayout,
  uChatModels,
  uLifetime,
  uMdText;

type
  /// <summary>Что известно о пузыре, на котором открыли меню (долгое нажатие или правая кнопка).</summary>
  TBubbleMenuRequest = record
    /// <summary>Текст пузыря вместе с источниками: то, что копируется в буфер.</summary>
    Text: string;
    Role: TChatRole;
    /// <summary>Последний пузырь ленты.</summary>
    IsLast: Boolean;
    /// <summary>Последний вопрос пользователя.</summary>
    IsLastUser: Boolean;
  end;

  TChatBubble = class
  public
    Role: TChatRole;
    Row: TLayout;
    Box: TRectangle;
    Txt: TMdText;
    Photo: TImage;
    ImageBase64: string;
    /// <summary>Кнопка файла, созданного ассистентом (PDF).</summary>
    FileButton: TRectangle;
    FilesArea: TLayout;
    /// <summary>Кнопка «[Код] code.py — открыть»: длинный код из текста ответа отдаётся файлом.</summary>
    CodeButtons: TArray<TRectangle>;
    /// <summary>Имена файлов кнопок через «|»: по ним понимаем, что набор кнопок изменился.</summary>
    CodeNames: string;
    FileName: string;
    FileBase64: string;
    /// <summary>Файлы, созданные кодом (кнопки «[Файл] имя — открыть»); содержимое открывается по Id.</summary>
    AttachRefs: TArray<TChatFileRef>;
    AttachButtons: TArray<TRectangle>;
    /// <summary>Файлы-картинки показываются миниатюрами (график из кода, картинка со страницы), остальные — кнопками.</summary>
    AttachImages: TArray<TImage>;
    Progress: TProgressBar;
    /// <summary>Крутилка «модель думает»: слева от заголовка, пока ответа нет.</summary>
    Spinner: TArc;
    SpinnerAnimation: TFloatAnimation;
    TextLeftExtra: Single;
    /// <summary>Идёт потоковый ответ: высота пузыря меняется плавно, а не скачком на строку.</summary>
    Streaming: Boolean;
    TargetHeight: Single;
    /// <summary>Нижняя часть пузыря: ссылки на источники и строка со временем ответа.</summary>
    Extra: TLayout;
    LinkBox: TLayout;
    Foot: TText;
    LinkCount: Integer;
    Sources: TArray<TSearchResult>;
  end;

  /// <summary>Лента сообщений-пузырей поверх TVertScrollBox.</summary>
  TChatView = class
  private
    FScroll: TVertScrollBox;
    FItems: TObjectList<TChatBubble>;
    FOnCopy: TProc<string>;
    FOnOpenImage: TProc<string>;
    FOnOpenFile: TProc<string, string>;
    FOnOpenCode: TProc<string, string>;
    FOnOpenAttachment: TProc<Int64, string>;
    FOnLoadFile: TFunc<Int64, TBytes>;
    FOnBubbleMenu: TProc<TBubbleMenuRequest>;
    FLastCopyTick: UInt64;
    FLastMenuTick: UInt64;
    FLife: ILifetime;
    FScrollPending: Boolean;
    FTapPoint: TPointF;
    procedure ImageClick(Sender: TObject);
    procedure CodeClick(Sender: TObject);
    procedure UpdateCodeButton(ABubble: TChatBubble);
    procedure FileClick(Sender: TObject);
    procedure AttachClick(Sender: TObject);
    procedure AttachImageClick(Sender: TObject);
    function CreateFileThumbnail(ABubble: TChatBubble; AFileId: Int64; AIndex: Integer): TImage;
    procedure ShowBubbleMenu(Sender: TObject);
    procedure CopyBubble(Sender: TObject);
    procedure BubbleDblClick(Sender: TObject);
    procedure BubbleGesture(Sender: TObject; const EventInfo: TGestureEventInfo; var Handled: Boolean);
    procedure LinkClick(Sender: TObject);
    procedure BubbleMouseDown(Sender: TObject; Button: TMouseButton; Shift: TShiftState; X, Y: Single);
    procedure BubbleClick(Sender: TObject);
    procedure LayoutBubble(ABubble: TChatBubble);
  public
    constructor Create(AScroll: TVertScrollBox);
    destructor Destroy; override;
    function Add(ARole: TChatRole; const AText: string): TChatBubble;
    procedure SetText(ABubble: TChatBubble; const AText: string);
    /// <summary>Включает или выключает крутилку «модель думает» в пузыре.</summary>
    procedure SetThinking(ABubble: TChatBubble; AActive: Boolean);
    /// <summary>Режим потокового ответа: плавное изменение высоты пузыря.</summary>
    procedure SetStreaming(ABubble: TChatBubble; AActive: Boolean);
    procedure SetImageProgress(ABubble: TChatBubble; AStep, ATotal: Integer);
    procedure ClearImage(ABubble: TChatBubble);
    procedure SetImage(ABubble: TChatBubble; const ABase64: string);
    /// <summary>Добавляет в пузырь кнопку файла (PDF); нажатие вызывает OnOpenFile(имя, base64).</summary>
    procedure SetFile(ABubble: TChatBubble; const AName, ABase64: string);
    /// <summary>Заменяет кнопки файлов, созданных кодом; нажатие вызывает OnOpenAttachment(id, имя).</summary>
    procedure SetFiles(ABubble: TChatBubble; const AFiles: TArray<TChatFileRef>);
    /// <summary>Текст последнего пузыря пользователя (вместе с пометками о вложениях); пусто, если его нет.</summary>
    function LastUserText: string;
    procedure SetLastUserText(const AText: string);
    procedure SetFooter(ABubble: TChatBubble; const AText: string);
    procedure SetSources(ABubble: TChatBubble; const ASources: TArray<TSearchResult>);
    /// <summary>Убирает последний пузырь, если это ответ ассистента (для «Повторить»).</summary>
    procedure RemoveLastAssistant;
    procedure Clear;
    procedure Relayout;
    procedure ScrollToEnd;
    /// <summary>Нажатие на миниатюру: открыть исходное изображение.</summary>
    property OnOpenImage: TProc<string> read FOnOpenImage write FOnOpenImage;
    /// <summary>Нажатие на кнопку файла: имя и содержимое в base64.</summary>
    property OnOpenFile: TProc<string, string> read FOnOpenFile write FOnOpenFile;
    /// <summary>Нажатие на «[Код] …»: вызывается с именем файла и текстом скрытого кода.</summary>
    property OnOpenCode: TProc<string, string> read FOnOpenCode write FOnOpenCode;
    /// <summary>Нажатие на «[Файл] …»: идентификатор файла в базе и имя.</summary>
    property OnOpenAttachment: TProc<Int64, string> read FOnOpenAttachment write FOnOpenAttachment;
    /// <summary>Содержимое файла диалога по Id: нужно, чтобы показать файлы-картинки миниатюрами.</summary>
    property OnLoadFile: TFunc<Int64, TBytes> read FOnLoadFile write FOnLoadFile;
    /// <summary>Долгое нажатие или правая кнопка по пузырю: меню действий. Без обработчика долгое нажатие копирует текст.</summary>
    property OnBubbleMenu: TProc<TBubbleMenuRequest> read FOnBubbleMenu write FOnBubbleMenu;
    /// <summary>Двойной тап (двойной клик на ПК) по пузырю: передаёт его текст для копирования.</summary>
    property OnCopy: TProc<string> read FOnCopy write FOnCopy;
  end;

/// <summary>Делит сохранённый ответ на текст и блок «Источники: [n] заголовок — ссылка».</summary>
function SplitSources(const AText: string; out ABody: string; out ASources: TArray<TSearchResult>): Boolean;

implementation

uses
  System.NetEncoding,
  uChatUi,
  uChatVision, uImageGeneration,
  uImageHeader,
  uOpenUrl;

const
  BUBBLE_PADDING = 12;
  BUBBLE_MARGIN_H = 12;
  BUBBLE_MARGIN_V = 4;
  USER_WIDTH_RATIO = 0.85;
  FONT_SIZE = 15;
  SPINNER_SIZE = 20;
  SPINNER_GAP = 10;
  LINK_HEIGHT = 26;
  FOOT_HEIGHT = 18;
  FILE_BUTTON_HEIGHT = 40;
  FILE_IMAGE_HEIGHT = 180;
  // Порядок элементов с Align=Top задаёт Position.Y (при равных значениях они выстраиваются в обратном порядке создания):
  // кнопки кода, файлы и картинки получают возрастающие Y, чтобы шли сверху вниз так, как созданы
  CODE_BUTTON_Y = 500;
  ATTACH_Y = 2000;
  EXTRA_GAP = 8;
  URL_SEPARATOR = ' — ';

function SplitSources(const AText: string; out ABody: string; out ASources: TArray<TSearchResult>): Boolean;
var
  LMarker: string;
  LPos: Integer;
  LLine: string;
  LSeparator: Integer;
  LItem: TSearchResult;
  LTail: string;
begin
  ABody := AText;
  ASources := nil;
  Result := False;
  LMarker := sLineBreak + sLineBreak + SOURCES_HEADER;
  LPos := AText.LastIndexOf(LMarker);
  if LPos < 0 then
    Exit;
  LTail := AText.Substring(LPos + LMarker.Length);
  for LLine in LTail.Split([sLineBreak, #10]) do
  begin
    if not LLine.Trim.StartsWith('[') then
      Continue;
    LSeparator := LLine.LastIndexOf(URL_SEPARATOR);
    if LSeparator < 0 then
      Continue;
    LItem := Default(TSearchResult);
    LItem.Url := LLine.Substring(LSeparator + URL_SEPARATOR.Length).Trim;
    LItem.Title := LLine.Substring(0, LSeparator).Trim;
    LItem.Title := LItem.Title.Substring(LItem.Title.IndexOf(']') + 1).Trim;
    if LItem.Url <> '' then
      ASources := ASources + [LItem];
  end;
  if Length(ASources) > 0 then
  begin
    ABody := AText.Substring(0, LPos);
    Result := True;
  end;
end;

{ TChatView }

constructor TChatView.Create(AScroll: TVertScrollBox);
begin
  inherited Create;
  FScroll := AScroll;
  FItems := TObjectList<TChatBubble>.Create(True);
  FLife := TLifetime.Create;
end;

destructor TChatView.Destroy;
begin
  FLife.Kill;
  FItems.Free;
  inherited;
end;

procedure TChatView.LayoutBubble(ABubble: TChatBubble);
var
  LAvailable: Single;
  LBubbleMax: Single;
  LTextW: Single;
  LTextH: Single;
  LBubbleW: Single;
  LBubbleH: Single;
  LExtraH: Single;
  LFilesH: Single;
  LRowH: Single;
begin
  LAvailable := FScroll.Width - 2 * BUBBLE_MARGIN_H;
  if LAvailable < 120 then
    LAvailable := 120;
  if ABubble.Role = crUser then
    LBubbleMax := LAvailable * USER_WIDTH_RATIO
  else
    LBubbleMax := LAvailable;

  ABubble.Txt.Measure(LBubbleMax - 2 * BUBBLE_PADDING - ABubble.TextLeftExtra, LTextW, LTextH);
  LBubbleW := Min(LBubbleMax, LTextW + 2 * BUBBLE_PADDING + ABubble.TextLeftExtra + 2);
  LBubbleH := LTextH + 2 * BUBBLE_PADDING + 2;
  LFilesH := 0;
  if ABubble.Photo <> nil then
  begin
    LBubbleW := Min(LBubbleMax, Max(LBubbleW, 240));
    LBubbleH := LBubbleH + ABubble.Photo.Height + EXTRA_GAP;
    LFilesH := LFilesH + ABubble.Photo.Height + EXTRA_GAP;
  end;

  if ABubble.FileButton <> nil then
  begin
    LBubbleW := Min(LBubbleMax, Max(LBubbleW, 240));
    LBubbleH := LBubbleH + FILE_BUTTON_HEIGHT + EXTRA_GAP;
    LFilesH := LFilesH + FILE_BUTTON_HEIGHT + EXTRA_GAP;
  end;

  if Length(ABubble.CodeButtons) > 0 then
  begin
    LBubbleW := Min(LBubbleMax, Max(LBubbleW, 240));
    LBubbleH := LBubbleH + Length(ABubble.CodeButtons) * (FILE_BUTTON_HEIGHT + EXTRA_GAP);
    LFilesH := LFilesH + Length(ABubble.CodeButtons) * (FILE_BUTTON_HEIGHT + EXTRA_GAP);
  end;

  if Length(ABubble.AttachButtons) > 0 then
  begin
    LBubbleW := Min(LBubbleMax, Max(LBubbleW, 240));
    LBubbleH := LBubbleH + Length(ABubble.AttachButtons) * (FILE_BUTTON_HEIGHT + EXTRA_GAP);
    LFilesH := LFilesH + Length(ABubble.AttachButtons) * (FILE_BUTTON_HEIGHT + EXTRA_GAP);
  end;

  if Length(ABubble.AttachImages) > 0 then
  begin
    LBubbleW := Min(LBubbleMax, Max(LBubbleW, 240));
    LBubbleH := LBubbleH + Length(ABubble.AttachImages) * (FILE_IMAGE_HEIGHT + EXTRA_GAP);
    LFilesH := LFilesH + Length(ABubble.AttachImages) * (FILE_IMAGE_HEIGHT + EXTRA_GAP);
  end;

  if (ABubble.Progress <> nil) and ABubble.Progress.Visible then
    LBubbleH := LBubbleH + ABubble.Progress.Height + EXTRA_GAP;

  LExtraH := ABubble.LinkCount * LINK_HEIGHT;
  if ABubble.Foot.Text <> '' then
    LExtraH := LExtraH + FOOT_HEIGHT;
  ABubble.FilesArea.Height := LFilesH;
  ABubble.FilesArea.Visible := LFilesH > 0;
  ABubble.Extra.BeginUpdate;
  try
    ABubble.FilesArea.Position.Y := 0;
    ABubble.LinkBox.Position.Y := 100000;
    ABubble.Foot.Position.Y := 200000;
  finally
    ABubble.Extra.EndUpdate;
  end;
  ABubble.Extra.Visible := LExtraH + LFilesH > 0;
  if LExtraH + LFilesH > 0 then
  begin
    ABubble.Extra.Height := LExtraH + LFilesH;
    LBubbleH := LBubbleH + LExtraH + EXTRA_GAP;
    // подпись и ссылки читаются лучше в полную ширину
    if (ABubble.LinkCount > 0) or (LBubbleW < 240) then
      LBubbleW := Min(LBubbleMax, Max(LBubbleW, 240));
  end;

  // Ответ ассистента всегда во всю ширину: иначе пузырь растёт вбок вместе с текстом и «дышит»
  if ABubble.Role = crAssistant then
    LBubbleW := LBubbleMax;
  ABubble.Box.Width := LBubbleW;

  LRowH := LBubbleH + 2 * BUBBLE_MARGIN_V;
  if ABubble.Streaming and (Abs(LRowH - ABubble.Row.Height) > 0.5) then
  begin
    if Abs(LRowH - ABubble.TargetHeight) > 0.5 then
    begin
      ABubble.TargetHeight := LRowH;
      TAnimator.AnimateFloat(ABubble.Row, 'Height', LRowH, 0.16, TAnimationType.Out,
        TInterpolationType.Quadratic);
    end;
  end
  else
  begin
    TAnimator.StopPropertyAnimation(ABubble.Row, 'Height');
    ABubble.TargetHeight := LRowH;
    ABubble.Row.Height := LRowH;
  end;
end;

procedure TChatView.BubbleDblClick(Sender: TObject);
begin
  CopyBubble(Sender);
end;

procedure TChatView.BubbleGesture(Sender: TObject; const EventInfo: TGestureEventInfo;
  var Handled: Boolean);
begin
  if EventInfo.GestureID = igiLongTap then
  begin
    ShowBubbleMenu(Sender);
    Handled := True;
  end
  else if EventInfo.GestureID = igiDoubleTap then
  begin
    CopyBubble(Sender);
    Handled := True;
  end;
end;

procedure TChatView.ShowBubbleMenu(Sender: TObject);
var
  LItem: TChatBubble;
  LBubble: TChatBubble;
  LRequest: TBubbleMenuRequest;
  LIndex: Integer;
  LNow: UInt64;
begin
  // Долгое нажатие приходит как жест несколько раз подряд, а на ПК вместе с правой кнопкой: одно меню на нажатие
  LNow := TThread.GetTickCount64;
  if LNow - FLastMenuTick < 1000 then
    Exit;
  FLastMenuTick := LNow;
  // Без обработчика меню остаётся прежнее поведение: долгое нажатие копирует
  if not Assigned(FOnBubbleMenu) then
  begin
    CopyBubble(Sender);
    Exit;
  end;
  LBubble := nil;
  for LItem in FItems do
    if LItem.Box = Sender then
      LBubble := LItem;
  if LBubble = nil then
    Exit;
  LRequest.Text := LBubble.Txt.Text + FormatSourcesBlock(LBubble.Sources);
  LRequest.Role := LBubble.Role;
  LRequest.IsLast := FItems.Last = LBubble;
  LRequest.IsLastUser := False;
  if LBubble.Role = crUser then
  begin
    LIndex := FItems.Count - 1;
    while (LIndex >= 0) and (FItems[LIndex].Role <> crUser) do
      Dec(LIndex);
    LRequest.IsLastUser := (LIndex >= 0) and (FItems[LIndex] = LBubble);
  end;
  FOnBubbleMenu(LRequest);
end;

procedure TChatView.CopyBubble(Sender: TObject);
var
  LItem: TChatBubble;
  LNow: UInt64;
begin
  if not Assigned(FOnCopy) then
    Exit;
  // Двойной тап приходит и как жест, и как двойной клик: не копируем дважды подряд
  LNow := TThread.GetTickCount64;
  if LNow - FLastCopyTick < 700 then
    Exit;
  FLastCopyTick := LNow;
  for LItem in FItems do
    if LItem.Box = Sender then
    begin
      // В буфер — ответ вместе с источниками (они лежат отдельными ссылками, а не в тексте пузыря)
      FOnCopy(LItem.Txt.Text + FormatSourcesBlock(LItem.Sources));
      Exit;
    end;
end;

function TChatView.Add(ARole: TChatRole; const AText: string): TChatBubble;
begin
  Result := TChatBubble.Create;
  Result.Role := ARole;

  Result.Row := TLayout.Create(FScroll);
  Result.Row.Parent := FScroll;
  Result.Row.Align := TAlignLayout.Top;
  // Порядок Align=Top определяется Position.Y: новые строки должны идти ниже старых.
  Result.Row.Position.Y := 1000000 + FItems.Count;
  Result.Row.HitTest := False;

  if ARole = crUser then
    Result.Box := CreateRect(Result.Row, clrUserBubble, clrLine2, 14)
  else
    Result.Box := CreateRect(Result.Row, clrPanel, clrLine, 14);
  if ARole = crUser then
    Result.Box.Align := TAlignLayout.Right
  else
    Result.Box.Align := TAlignLayout.Left;
  Result.Box.Margins.Left := BUBBLE_MARGIN_H;
  Result.Box.Margins.Right := BUBBLE_MARGIN_H;
  Result.Box.Margins.Top := BUBBLE_MARGIN_V;
  Result.Box.Margins.Bottom := BUBBLE_MARGIN_V;
  Result.Box.HitTest := True;
  // Копирование — долгим нажатием или двойным тапом, чтобы не срабатывало при прокрутке и случайных касаниях
  Result.Box.Touch.InteractiveGestures := [TInteractiveGesture.LongTap, TInteractiveGesture.DoubleTap];
  Result.Box.OnGesture := BubbleGesture;
  Result.Box.OnDblClick := BubbleDblClick;
  Result.Box.OnMouseDown := BubbleMouseDown;
  Result.Box.OnClick := BubbleClick;

  Result.Txt := TMdText.Create(Result.Box);
  Result.Txt.Parent := Result.Box;
  Result.Txt.Font.Size := FONT_SIZE;
  Result.Txt.Color := clrText;
  // Ответы модели — markdown, сообщения пользователя показываем как набраны
  Result.Txt.Markdown := ARole = crAssistant;
  Result.Txt.Text := AText;
  Result.Txt.Align := TAlignLayout.Client;
  Result.Txt.Margins.Rect := TRectF.Create(BUBBLE_PADDING, BUBBLE_PADDING,
    BUBBLE_PADDING, BUBBLE_PADDING);

  Result.Extra := TLayout.Create(Result.Box);
  Result.Extra.Parent := Result.Box;
  Result.Extra.Align := TAlignLayout.Bottom;
  Result.Extra.Height := 0;
  Result.Extra.Visible := False;
  Result.Extra.HitTest := False;
  Result.Extra.Margins.Rect := TRectF.Create(BUBBLE_PADDING, 0, BUBBLE_PADDING, EXTRA_GAP);

  // Результаты и кнопки скачивания — после текста, перед источниками и подписью.
  Result.FilesArea := TLayout.Create(Result.Extra);
  Result.FilesArea.Parent := Result.Extra;
  Result.FilesArea.Align := TAlignLayout.Top;
  Result.FilesArea.Position.Y := 0;
  Result.FilesArea.Height := 0;
  Result.FilesArea.Visible := False;
  Result.FilesArea.HitTest := False;

  Result.LinkBox := TLayout.Create(Result.Extra);
  Result.LinkBox.Parent := Result.Extra;
  Result.LinkBox.Align := TAlignLayout.Top;
  Result.LinkBox.Position.Y := 100000;
  Result.LinkBox.Height := 0;
  Result.LinkBox.HitTest := False;

  Result.Foot := CreateText(Result.Extra, '', 11, clrMuted, TTextAlign.Leading);
  Result.Foot.Align := TAlignLayout.Top;
  Result.Foot.Position.Y := 200000;
  Result.Foot.Height := FOOT_HEIGHT;
  Result.Foot.Trimming := TTextTrimming.Character;
  Result.Foot.Visible := False;

  FItems.Add(Result);
  LayoutBubble(Result);
  UpdateCodeButton(Result);
  ScrollToEnd;
end;

procedure TChatView.SetText(ABubble: TChatBubble; const AText: string);
begin
  if ABubble.Txt.Text = AText then
    Exit;
  ABubble.Txt.Text := AText;
  LayoutBubble(ABubble);
  UpdateCodeButton(ABubble);
  ScrollToEnd;
end;

procedure TChatView.ImageClick(Sender: TObject);
begin
  if Assigned(FOnOpenImage) then
    FOnOpenImage(TChatBubble((Sender as TImage).TagObject).ImageBase64);
end;

procedure TChatView.CodeClick(Sender: TObject);
var
  LButton: TRectangle;
  LBubble: TChatBubble;
  LName: string;
  LText: string;
begin
  LButton := Sender as TRectangle;
  LBubble := TChatBubble(LButton.TagObject);
  LText := LBubble.Txt.HiddenCodeFile(StrToIntDef(LButton.TagString, 0), LName);
  if Assigned(FOnOpenCode) and (LText <> '') then
    FOnOpenCode(LName, LText);
end;

procedure TChatView.UpdateCodeButton(ABubble: TChatBubble);
var
  LNames: TArray<string>;
  LKey: string;
  LIndex: Integer;
  LButton: TRectangle;
begin
  // Вызывается после каждого изменения текста: пересоздаём кнопки, только если изменился набор файлов
  LNames := nil;
  if ABubble.Txt.HasHiddenCode then
    LNames := ABubble.Txt.HiddenCodeFileNames;
  LKey := string.Join('|', LNames);
  if LKey = ABubble.CodeNames then
    Exit;
  ABubble.CodeNames := LKey;
  for LButton in ABubble.CodeButtons do
    LButton.Free;
  ABubble.CodeButtons := nil;
  for LIndex := 0 to High(LNames) do
  begin
    LButton := CreateButton(ABubble.FilesArea, '', clrPanel2, clrAccent2, CodeClick);
    LButton.Align := TAlignLayout.Top;
    LButton.Height := FILE_BUTTON_HEIGHT;
    LButton.Position.Y := CODE_BUTTON_Y + LIndex;
    LButton.Margins.Rect := TRectF.Create(0, EXTRA_GAP, 0, 0);
    LButton.HitTest := True;
    LButton.TagObject := ABubble;
    LButton.TagString := IntToStr(LIndex);
    ButtonText(LButton).Text := '[Код] ' + LNames[LIndex] + '  —  открыть';
    ABubble.CodeButtons := ABubble.CodeButtons + [LButton];
  end;
  LayoutBubble(ABubble);
end;

procedure TChatView.FileClick(Sender: TObject);
var
  LBubble: TChatBubble;
begin
  LBubble := TChatBubble((Sender as TRectangle).TagObject);
  if Assigned(FOnOpenFile) and (LBubble.FileBase64 <> '') then
    FOnOpenFile(LBubble.FileName, LBubble.FileBase64);
end;

procedure TChatView.AttachClick(Sender: TObject);
var
  LButton: TRectangle;
  LBubble: TChatBubble;
  LIndex: Integer;
begin
  LButton := Sender as TRectangle;
  LBubble := TChatBubble(LButton.TagObject);
  LIndex := StrToIntDef(LButton.TagString, -1);
  if Assigned(FOnOpenAttachment) and (LIndex >= 0) and (LIndex <= High(LBubble.AttachRefs)) then
    FOnOpenAttachment(LBubble.AttachRefs[LIndex].Id, LBubble.AttachRefs[LIndex].Name);
end;

function TChatView.CreateFileThumbnail(ABubble: TChatBubble; AFileId: Int64; AIndex: Integer): TImage;
var
  LBytes: TBytes;
  LStream: TBytesStream;
  LBitmap: TBitmap;
  LThumbnail: TBitmap;
begin
  Result := nil;
  if not Assigned(FOnLoadFile) then
    Exit;
  try
    LBytes := FOnLoadFile(AFileId);
    if Length(LBytes) = 0 then
      Exit;
    // Размер проверяем по заголовку, до декодирования: файл в сотню килобайт может распаковаться в сотни мегабайт
    EnsureDecodable(LBytes);
    LStream := TBytesStream.Create(LBytes);
    try
      LBitmap := TBitmap.Create;
      try
        // размер проверен по заголовку (не больше MAX_DECODE_PIXELS), дальше остаётся только уменьшенная копия
        LBitmap.LoadFromStream(LStream);
        LThumbnail := LBitmap.CreateThumbnail(640, 360);
        try
          Result := TImage.Create(ABubble.Box);
          Result.Parent := ABubble.FilesArea;
          Result.Align := TAlignLayout.Top;
          Result.Height := FILE_IMAGE_HEIGHT;
          Result.Position.Y := ATTACH_Y + AIndex;
          Result.Margins.Rect := TRectF.Create(0, EXTRA_GAP, 0, 0);
          Result.WrapMode := TImageWrapMode.Fit;
          Result.HitTest := True;
          Result.TagObject := ABubble;
          Result.TagString := IntToStr(AIndex);
          Result.OnClick := AttachImageClick;
          Result.Bitmap.Assign(LThumbnail);
        finally
          LThumbnail.Free;
        end;
      finally
        LBitmap.Free;
      end;
    finally
      LStream.Free;
    end;
  except
    // файл не картинка или повреждён: вместо миниатюры будет кнопка
    FreeAndNil(Result);
  end;
end;

procedure TChatView.AttachImageClick(Sender: TObject);
var
  LImage: TImage;
  LBubble: TChatBubble;
  LIndex: Integer;
  LBytes: TBytes;
begin
  LImage := Sender as TImage;
  LBubble := TChatBubble(LImage.TagObject);
  LIndex := StrToIntDef(LImage.TagString, -1);
  if (LIndex < 0) or (LIndex > High(LBubble.AttachRefs)) or not Assigned(FOnLoadFile) or not Assigned(FOnOpenImage) then
    Exit;
  LBytes := FOnLoadFile(LBubble.AttachRefs[LIndex].Id);
  if Length(LBytes) > 0 then
    FOnOpenImage(TNetEncoding.Base64String.EncodeBytesToString(LBytes));
end;

procedure TChatView.SetFiles(ABubble: TChatBubble; const AFiles: TArray<TChatFileRef>);
var
  LButton: TRectangle;
  LImage: TImage;
  LIndex: Integer;
  LVisible: TArray<TChatFileRef>;
begin
  for LButton in ABubble.AttachButtons do
    LButton.Free;
  ABubble.AttachButtons := nil;
  for LImage in ABubble.AttachImages do
    LImage.Free;
  ABubble.AttachImages := nil;
  // служебные файлы кода (_cache_*) пользователю не показываем
  LVisible := nil;
  for LIndex := 0 to High(AFiles) do
    if not IsHiddenFileName(AFiles[LIndex].Name) then
      LVisible := LVisible + [AFiles[LIndex]];
  ABubble.AttachRefs := LVisible;
  for LIndex := 0 to High(LVisible) do
  begin
    // Картинки (график из кода, картинка со страницы) показываем миниатюрой, остальное — кнопкой
    LImage := nil;
    if IsImageFileName(LVisible[LIndex].Name) then
      LImage := CreateFileThumbnail(ABubble, LVisible[LIndex].Id, LIndex);
    if LImage <> nil then
    begin
      ABubble.AttachImages := ABubble.AttachImages + [LImage];
      Continue;
    end;
    LButton := CreateButton(ABubble.FilesArea, '', clrPanel2, clrAccent2, AttachClick);
    LButton.Align := TAlignLayout.Top;
    LButton.Height := FILE_BUTTON_HEIGHT;
    LButton.Position.Y := ATTACH_Y + LIndex;
    LButton.Margins.Rect := TRectF.Create(0, EXTRA_GAP, 0, 0);
    LButton.HitTest := True;
    LButton.TagObject := ABubble;
    LButton.TagString := IntToStr(LIndex);
    ButtonText(LButton).Text := '[Файл] ' + LVisible[LIndex].Name + ' (' + FormatFileSize(LVisible[LIndex].Size) +
      ')  —  открыть';
    ABubble.AttachButtons := ABubble.AttachButtons + [LButton];
  end;
  LayoutBubble(ABubble);
  ScrollToEnd;
end;

function TChatView.LastUserText: string;
var
  LIndex: Integer;
begin
  Result := '';
  for LIndex := FItems.Count - 1 downto 0 do
    if FItems[LIndex].Role = crUser then
      Exit(FItems[LIndex].Txt.Text);
end;

procedure TChatView.SetLastUserText(const AText: string);
var
  LIndex: Integer;
begin
  for LIndex := FItems.Count - 1 downto 0 do
    if FItems[LIndex].Role = crUser then
    begin
      SetText(FItems[LIndex], AText);
      Exit;
    end;
end;

procedure TChatView.SetFile(ABubble: TChatBubble; const AName, ABase64: string);
begin
  if ABase64 = '' then
    Exit;
  ABubble.FileName := AName;
  ABubble.FileBase64 := ABase64;
  if ABubble.FileButton = nil then
  begin
    ABubble.FileButton := CreateButton(ABubble.FilesArea, '', clrPanel2, clrAccent2, FileClick);
    ABubble.FileButton.Align := TAlignLayout.Top;
    ABubble.FileButton.Height := FILE_BUTTON_HEIGHT;
    ABubble.FileButton.Position.Y := 1000;
    ABubble.FileButton.Margins.Rect := TRectF.Create(0, EXTRA_GAP, 0, 0);
    ABubble.FileButton.HitTest := True;
    ABubble.FileButton.TagObject := ABubble;
  end;
  ButtonText(ABubble.FileButton).Text := '[PDF] ' + AName + '  —  открыть';
  LayoutBubble(ABubble);
  ScrollToEnd;
end;

procedure TChatView.SetImageProgress(ABubble: TChatBubble; AStep, ATotal: Integer);
begin
  if (ATotal > 0) and (ABubble.Progress = nil) then
  begin
    ABubble.Progress := TProgressBar.Create(ABubble.Box);
    ABubble.Progress.Parent := ABubble.Box;
    ABubble.Progress.Align := TAlignLayout.Bottom;
    ABubble.Progress.Height := 8;
    ABubble.Progress.Margins.Rect := TRectF.Create(BUBBLE_PADDING, 0, BUBBLE_PADDING, EXTRA_GAP);
    ABubble.Progress.HitTest := False;
  end;
  if ABubble.Progress <> nil then
  begin
    ABubble.Progress.Visible := ATotal > 0;
    if ATotal > 0 then
    begin
      ABubble.Progress.Max := ATotal;
      ABubble.Progress.Value := EnsureRange(AStep, 0, ATotal);
    end;
    LayoutBubble(ABubble);
  end;
end;

procedure TChatView.ClearImage(ABubble: TChatBubble);
begin
  FreeAndNil(ABubble.Photo);
  ABubble.ImageBase64 := '';
  LayoutBubble(ABubble);
end;

procedure TChatView.BubbleMouseDown(Sender: TObject; Button: TMouseButton; Shift: TShiftState; X, Y: Single);
begin
  FTapPoint := TPointF.Create(X, Y);
  // правая кнопка мыши на ПК — то же меню, что долгое нажатие на телефоне
  if Button = TMouseButton.mbRight then
    ShowBubbleMenu(Sender);
end;

procedure TChatView.BubbleClick(Sender: TObject);
var
  LItem: TChatBubble;
  LUrl: string;
begin
  for LItem in FItems do
    if LItem.Box = Sender then
    begin
      // Ссылка в тексте ответа: точку нажатия переводим из координат пузыря в координаты текста
      LUrl := LItem.Txt.LinkAt(LItem.Txt.AbsoluteToLocal(LItem.Box.LocalToAbsolute(FTapPoint)));
      if LUrl <> '' then
        OpenUrl(LUrl);
      Exit;
    end;
end;

procedure TChatView.SetImage(ABubble: TChatBubble; const ABase64: string);
var
  LBytes: TBytes;
  LStream: TBytesStream;
  LBitmap, LThumbnail: TBitmap;
begin
  if ABase64 = '' then
    Exit;
  try
    if ABubble.Role = crAssistant then ValidateGeneratedImage(ABase64)
    else ValidateChatImage(ABase64);
    LBytes := TNetEncoding.Base64String.DecodeStringToBytes(ABase64);
    EnsureDecodable(LBytes);
    LStream := TBytesStream.Create(LBytes);
    try
      LBitmap := TBitmap.Create;
      try
        LBitmap.LoadFromStream(LStream);
        LThumbnail := LBitmap.CreateThumbnail(320, 180);
        try
          if ABubble.Photo = nil then
          begin
            ABubble.Photo := TImage.Create(ABubble.Box);
            ABubble.Photo.Parent := ABubble.FilesArea;
            ABubble.Photo.Align := TAlignLayout.Top;
            ABubble.Photo.Height := 180;
            ABubble.Photo.Margins.Rect := TRectF.Create(0, EXTRA_GAP, 0, 0);
            ABubble.Photo.WrapMode := TImageWrapMode.Fit;
            ABubble.Photo.HitTest := True;
            ABubble.Photo.TagObject := ABubble;
            ABubble.Photo.OnClick := ImageClick;
          end;
          ABubble.Photo.Bitmap.Assign(LThumbnail);
          ABubble.ImageBase64 := ABase64;
        finally
          LThumbnail.Free;
        end;
      finally
        LBitmap.Free;
      end;
    finally
      LStream.Free;
    end;
  except
    // Повреждённое вложение в старой БД не должно блокировать открытие всего диалога.
    on E: Exception do
    begin
      if ABubble.Photo <> nil then
        FreeAndNil(ABubble.Photo);
      ABubble.Txt.Text := ABubble.Txt.Text + sLineBreak + '[Фото недоступно: прикрепите его заново]';
    end;
  end;
  LayoutBubble(ABubble);
  ScrollToEnd;
end;

procedure TChatView.SetThinking(ABubble: TChatBubble; AActive: Boolean);
begin
  // Вызывается таймером перерисовки: если крутилка уже включена, ничего не пересчитываем
  if AActive and (ABubble.Spinner <> nil) and ABubble.Spinner.Visible then
    Exit;
  if AActive then
  begin
    if ABubble.Spinner = nil then
    begin
      ABubble.Spinner := TArc.Create(ABubble.Box);
      ABubble.Spinner.Parent := ABubble.Box;
      ABubble.Spinner.Align := TAlignLayout.None;
      ABubble.Spinner.SetBounds(BUBBLE_PADDING, BUBBLE_PADDING + 1, SPINNER_SIZE, SPINNER_SIZE);
      ABubble.Spinner.HitTest := False;
      ABubble.Spinner.Fill.Kind := TBrushKind.None;
      ABubble.Spinner.Stroke.Kind := TBrushKind.Solid;
      ABubble.Spinner.Stroke.Color := clrAccent2;
      ABubble.Spinner.Stroke.Thickness := 2.5;
      ABubble.Spinner.Stroke.Cap := TStrokeCap.Round;
      ABubble.Spinner.StartAngle := 0;
      ABubble.Spinner.EndAngle := 270;
      ABubble.SpinnerAnimation := TFloatAnimation.Create(ABubble.Spinner);
      ABubble.SpinnerAnimation.Parent := ABubble.Spinner;
      ABubble.SpinnerAnimation.PropertyName := 'RotationAngle';
      ABubble.SpinnerAnimation.StartValue := 0;
      ABubble.SpinnerAnimation.StopValue := 360;
      ABubble.SpinnerAnimation.Duration := 0.9;
      ABubble.SpinnerAnimation.Loop := True;
      ABubble.SpinnerAnimation.Interpolation := TInterpolationType.Linear;
    end;
    if ABubble.TextLeftExtra = 0 then
    begin
      ABubble.TextLeftExtra := SPINNER_SIZE + SPINNER_GAP;
      ABubble.Txt.Margins.Left := BUBBLE_PADDING + ABubble.TextLeftExtra;
    end;
    ABubble.Spinner.Visible := True;
    ABubble.SpinnerAnimation.Enabled := True;
  end
  else if ABubble.Spinner <> nil then
  begin
    ABubble.SpinnerAnimation.Enabled := False;
    ABubble.Spinner.Visible := False;
    if ABubble.TextLeftExtra <> 0 then
    begin
      ABubble.TextLeftExtra := 0;
      ABubble.Txt.Margins.Left := BUBBLE_PADDING;
    end;
  end
  else
    Exit;
  LayoutBubble(ABubble);
end;

procedure TChatView.SetStreaming(ABubble: TChatBubble; AActive: Boolean);
begin
  ABubble.Streaming := AActive;
  // На выходе из режима сразу ставим точную высоту
  if not AActive then
    LayoutBubble(ABubble);
end;

procedure TChatView.SetFooter(ABubble: TChatBubble; const AText: string);
begin
  ABubble.Foot.Text := AText;
  ABubble.Foot.Visible := AText <> '';
  LayoutBubble(ABubble);
  ScrollToEnd;
end;

procedure TChatView.LinkClick(Sender: TObject);
begin
  OpenUrl((Sender as TFmxObject).TagString);
end;

procedure TChatView.SetSources(ABubble: TChatBubble; const ASources: TArray<TSearchResult>);
var
  LIndex: Integer;
  LLink: TText;
  LTitle: string;
begin
  while ABubble.LinkBox.ChildrenCount > 0 do
    ABubble.LinkBox.Children[0].Free;
  ABubble.Sources := ASources;
  ABubble.LinkCount := Length(ASources);
  ABubble.LinkBox.Height := ABubble.LinkCount * LINK_HEIGHT;

  for LIndex := 0 to High(ASources) do
  begin
    LTitle := ASources[LIndex].Title;
    if LTitle = '' then
      LTitle := ASources[LIndex].Url;
    LLink := CreateText(ABubble.LinkBox, Format('[%d] %s', [LIndex + 1, LTitle]), 13, clrAccent2, TTextAlign.Leading);
    LLink.Align := TAlignLayout.Top;
    LLink.Position.Y := LIndex * LINK_HEIGHT;
    LLink.Height := LINK_HEIGHT;
    LLink.Trimming := TTextTrimming.Character;
    LLink.HitTest := True;
    LLink.Cursor := crHandPoint;
    LLink.TagString := ASources[LIndex].Url;
    LLink.OnClick := LinkClick;
  end;
  LayoutBubble(ABubble);
  ScrollToEnd;
end;

procedure TChatView.RemoveLastAssistant;
var
  LItem: TChatBubble;
begin
  if (FItems.Count = 0) or (FItems.Last.Role <> crAssistant) then
    Exit;
  LItem := FItems.Last;
  LItem.Row.Free;
  FItems.Remove(LItem);
end;

procedure TChatView.Clear;
var
  LItem: TChatBubble;
begin
  for LItem in FItems do
    LItem.Row.Free;
  FItems.Clear;
end;

procedure TChatView.Relayout;
var
  LItem: TChatBubble;
begin
  for LItem in FItems do
    LayoutBubble(LItem);
end;

procedure TChatView.ScrollToEnd;
var
  LLife: ILifetime;
begin
  // Одна задача прокрутки в очереди: при потоковом ответе их иначе накапливались сотни
  if FScrollPending then
    Exit;
  FScrollPending := True;
  LLife := FLife;
  TThread.ForceQueue(nil,
    procedure
    begin
      if not LLife.Alive then
        Exit;
      FScrollPending := False;
      FScroll.ViewportPosition := TPointF.Create(0,
        Max(0, FScroll.ContentBounds.Height - FScroll.Height));
    end);
end;

end.
