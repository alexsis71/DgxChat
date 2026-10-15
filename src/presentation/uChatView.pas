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
  FMX.Controls,
  FMX.Objects,
  FMX.Layouts,
  FMX.Graphics,
  FMX.TextLayout,
  uChatModels,
  uLifetime;

type
  TChatBubble = class
  public
    Role: TChatRole;
    Row: TLayout;
    Box: TRectangle;
    Txt: TText;
    Photo: TImage;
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
    FLastCopyTick: UInt64;
    FLife: ILifetime;
    procedure CopyBubble(Sender: TObject);
    procedure BubbleDblClick(Sender: TObject);
    procedure BubbleGesture(Sender: TObject; const EventInfo: TGestureEventInfo; var Handled: Boolean);
    procedure LinkClick(Sender: TObject);
    procedure LayoutBubble(ABubble: TChatBubble);
    procedure MeasureText(const AText: string; AFont: TFont; AMaxWidth: Single;
      out AWidth, AHeight: Single);
  public
    constructor Create(AScroll: TVertScrollBox);
    destructor Destroy; override;
    function Add(ARole: TChatRole; const AText: string): TChatBubble;
    procedure SetText(ABubble: TChatBubble; const AText: string);
    procedure SetImage(ABubble: TChatBubble; const ABase64: string);
    procedure SetFooter(ABubble: TChatBubble; const AText: string);
    procedure SetSources(ABubble: TChatBubble; const ASources: TArray<TSearchResult>);
    /// <summary>Убирает последний пузырь, если это ответ ассистента (для «Повторить»).</summary>
    procedure RemoveLastAssistant;
    procedure Clear;
    procedure Relayout;
    procedure ScrollToEnd;
    /// <summary>Долгое нажатие или двойной тап (двойной клик на ПК) по пузырю: передаёт его текст для копирования.</summary>
    property OnCopy: TProc<string> read FOnCopy write FOnCopy;
  end;

/// <summary>Делит сохранённый ответ на текст и блок «Источники: [n] заголовок — ссылка».</summary>
function SplitSources(const AText: string; out ABody: string; out ASources: TArray<TSearchResult>): Boolean;

implementation

uses
  System.NetEncoding,
  uChatUi,
  uChatVision,
  uOpenUrl;

const
  BUBBLE_PADDING = 12;
  BUBBLE_MARGIN_H = 12;
  BUBBLE_MARGIN_V = 4;
  USER_WIDTH_RATIO = 0.85;
  FONT_SIZE = 15;
  LINK_HEIGHT = 26;
  FOOT_HEIGHT = 18;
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

procedure TChatView.MeasureText(const AText: string; AFont: TFont; AMaxWidth: Single;
  out AWidth, AHeight: Single);
var
  LLayout: TTextLayout;
  LText: string;
begin
  LText := AText;
  if LText = '' then
    LText := ' ';
  LLayout := TTextLayoutManager.DefaultTextLayout.Create;
  try
    LLayout.BeginUpdate;
    try
      LLayout.Text := LText;
      LLayout.Font.Assign(AFont);
      LLayout.WordWrap := True;
      LLayout.HorizontalAlign := TTextAlign.Leading;
      LLayout.MaxSize := TPointF.Create(Max(AMaxWidth, 20), 100000);
    finally
      LLayout.EndUpdate;
    end;
    AWidth := LLayout.TextRect.Width;
    AHeight := LLayout.TextRect.Height;
  finally
    LLayout.Free;
  end;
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
begin
  LAvailable := FScroll.Width - 2 * BUBBLE_MARGIN_H;
  if LAvailable < 120 then
    LAvailable := 120;
  if ABubble.Role = crUser then
    LBubbleMax := LAvailable * USER_WIDTH_RATIO
  else
    LBubbleMax := LAvailable;

  MeasureText(ABubble.Txt.Text, ABubble.Txt.Font, LBubbleMax - 2 * BUBBLE_PADDING,
    LTextW, LTextH);
  LBubbleW := Min(LBubbleMax, LTextW + 2 * BUBBLE_PADDING + 2);
  LBubbleH := LTextH + 2 * BUBBLE_PADDING + 2;
  if ABubble.Photo <> nil then
  begin
    LBubbleW := Min(LBubbleMax, Max(LBubbleW, 240));
    LBubbleH := LBubbleH + ABubble.Photo.Height + EXTRA_GAP;
  end;

  LExtraH := ABubble.LinkCount * LINK_HEIGHT;
  if ABubble.Foot.Text <> '' then
    LExtraH := LExtraH + FOOT_HEIGHT;
  ABubble.Extra.Visible := LExtraH > 0;
  if LExtraH > 0 then
  begin
    ABubble.Extra.Height := LExtraH;
    LBubbleH := LBubbleH + LExtraH + EXTRA_GAP;
    // подпись и ссылки читаются лучше в полную ширину
    if (ABubble.LinkCount > 0) or (LBubbleW < 240) then
      LBubbleW := Min(LBubbleMax, Max(LBubbleW, 240));
  end;

  ABubble.Box.Width := LBubbleW;
  ABubble.Row.Height := LBubbleH + 2 * BUBBLE_MARGIN_V;
end;

procedure TChatView.BubbleDblClick(Sender: TObject);
begin
  CopyBubble(Sender);
end;

procedure TChatView.BubbleGesture(Sender: TObject; const EventInfo: TGestureEventInfo;
  var Handled: Boolean);
begin
  if (EventInfo.GestureID = igiLongTap) or (EventInfo.GestureID = igiDoubleTap) then
  begin
    CopyBubble(Sender);
    Handled := True;
  end;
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

  Result.Txt := CreateText(Result.Box, AText, FONT_SIZE, clrText, TTextAlign.Leading);
  Result.Txt.Align := TAlignLayout.Client;
  Result.Txt.Margins.Rect := TRectF.Create(BUBBLE_PADDING, BUBBLE_PADDING,
    BUBBLE_PADDING, BUBBLE_PADDING);
  Result.Txt.WordWrap := True;
  Result.Txt.VertTextAlign := TTextAlign.Leading;

  Result.Extra := TLayout.Create(Result.Box);
  Result.Extra.Parent := Result.Box;
  Result.Extra.Align := TAlignLayout.Bottom;
  Result.Extra.Height := 0;
  Result.Extra.Visible := False;
  Result.Extra.HitTest := False;
  Result.Extra.Margins.Rect := TRectF.Create(BUBBLE_PADDING, 0, BUBBLE_PADDING, EXTRA_GAP);

  Result.LinkBox := TLayout.Create(Result.Extra);
  Result.LinkBox.Parent := Result.Extra;
  Result.LinkBox.Align := TAlignLayout.Top;
  Result.LinkBox.Position.Y := 0;
  Result.LinkBox.Height := 0;
  Result.LinkBox.HitTest := False;

  Result.Foot := CreateText(Result.Extra, '', 11, clrMuted, TTextAlign.Leading);
  Result.Foot.Align := TAlignLayout.Top;
  Result.Foot.Position.Y := 100000;
  Result.Foot.Height := FOOT_HEIGHT;
  Result.Foot.Trimming := TTextTrimming.Character;
  Result.Foot.Visible := False;

  FItems.Add(Result);
  LayoutBubble(Result);
  ScrollToEnd;
end;

procedure TChatView.SetText(ABubble: TChatBubble; const AText: string);
begin
  ABubble.Txt.Text := AText;
  LayoutBubble(ABubble);
  ScrollToEnd;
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
    ValidateChatImage(ABase64);
    LBytes := TNetEncoding.Base64String.DecodeStringToBytes(ABase64);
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
            ABubble.Photo.Parent := ABubble.Box;
            ABubble.Photo.Align := TAlignLayout.Top;
            ABubble.Photo.Height := 180;
            ABubble.Photo.Margins.Rect := TRectF.Create(BUBBLE_PADDING, EXTRA_GAP, BUBBLE_PADDING, 0);
            ABubble.Photo.WrapMode := TImageWrapMode.Fit;
            ABubble.Photo.HitTest := False;
          end;
          ABubble.Photo.Bitmap.Assign(LThumbnail);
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
  LLife := FLife;
  TThread.ForceQueue(nil,
    procedure
    begin
      if not LLife.Alive then
        Exit;
      FScroll.ViewportPosition := TPointF.Create(0,
        Max(0, FScroll.ContentBounds.Height - FScroll.Height));
    end);
end;

end.
