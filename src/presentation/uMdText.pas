unit uMdText;

interface

uses
  System.SysUtils,
  System.Classes,
  System.Types,
  System.UITypes,
  System.Math,
  System.Generics.Collections,
  FMX.Types,
  FMX.Controls,
  FMX.Graphics,
  FMX.TextLayout,
  uMarkdown;

type
  /// <summary>Текст пузыря с markdown-оформлением (заголовки, жирный, курсив, код, ссылки) на одном TTextLayout.
  /// Text хранит исходный markdown (его же копируют), на экран идёт разобранный вид.</summary>
  TMdText = class(TControl)
  private
    FSource: string;
    FMarkdown: Boolean;
    FColor: TAlphaColor;
    FFont: TFont;
    FDoc: TMarkdownDoc;
    FDocValid: Boolean;
    FLayout: TTextLayout;
    FFonts: TObjectDictionary<Integer, TFont>;
    FLayoutWidth: Single;
    procedure SetText(const AValue: string);
    procedure SetColor(const AValue: TAlphaColor);
    procedure SetMarkdown(AValue: Boolean);
    procedure FontChanged(Sender: TObject);
    procedure ResetLayout;
    procedure EnsureDoc;
    procedure BuildLayout(AMaxWidth: Single);
    function SpanFont(const ASpan: TMdSpan): TFont;
    function SpanColor(const ASpan: TMdSpan): TAlphaColor;
  protected
    procedure Paint; override;
  public
    constructor Create(AOwner: TComponent); override;
    destructor Destroy; override;
    /// <summary>Размер текста при заданной максимальной ширине (перенос по словам).</summary>
    procedure Measure(AMaxWidth: Single; out AWidth, AHeight: Single);
    /// <summary>Ссылка под точкой (координаты контрола) или пустая строка.</summary>
    function LinkAt(const APoint: TPointF): string;
    /// <summary>Есть ли в тексте скрытые длинные блоки кода (они отдаются файлом).</summary>
    function HasHiddenCode: Boolean;
    /// <summary>Имена файлов со скрытым кодом: по одному на язык (code.py, code.sql, …).</summary>
    function HiddenCodeFileNames: TArray<string>;
    /// <summary>Текст файла с номером AIndex из HiddenCodeFileNames.</summary>
    function HiddenCodeFile(AIndex: Integer; out AFileName: string): string;
    property Text: string read FSource write SetText;
    property Color: TAlphaColor read FColor write SetColor;
    property Font: TFont read FFont;
    /// <summary>False — текст выводится как есть (сообщения пользователя).</summary>
    property Markdown: Boolean read FMarkdown write SetMarkdown;
  end;

implementation

uses
  uChatUi;

const
  HEADING_SCALE: array[1..3] of Single = (1.4, 1.25, 1.1);
  CODE_SCALE = 0.92;
  MAX_LAYOUT_HEIGHT = 100000;

function MonospaceFamily: string;
begin
  {$IF DEFINED(ANDROID)}
  Result := 'monospace';
  {$ELSEIF DEFINED(MSWINDOWS)}
  Result := 'Consolas';
  {$ELSE}
  Result := 'Courier';
  {$ENDIF}
end;

{ TMdText }

constructor TMdText.Create(AOwner: TComponent);
begin
  inherited Create(AOwner);
  FMarkdown := True;
  FColor := TAlphaColorRec.White;
  FFont := TFont.Create;
  FFont.OnChanged := FontChanged;
  FFonts := TObjectDictionary<Integer, TFont>.Create([doOwnsValues]);
  HitTest := False;
end;

destructor TMdText.Destroy;
begin
  FLayout.Free;
  FFonts.Free;
  FFont.Free;
  inherited;
end;

procedure TMdText.ResetLayout;
begin
  FreeAndNil(FLayout);
  // шрифты атрибутов живут столько же, сколько раскладка
  FFonts.Clear;
  FLayoutWidth := 0;
  Repaint;
end;

procedure TMdText.FontChanged(Sender: TObject);
begin
  ResetLayout;
end;

procedure TMdText.SetText(const AValue: string);
begin
  if FSource = AValue then
    Exit;
  FSource := AValue;
  FDocValid := False;
  ResetLayout;
end;

procedure TMdText.SetColor(const AValue: TAlphaColor);
begin
  if FColor = AValue then
    Exit;
  FColor := AValue;
  ResetLayout;
end;

procedure TMdText.SetMarkdown(AValue: Boolean);
begin
  if FMarkdown = AValue then
    Exit;
  FMarkdown := AValue;
  FDocValid := False;
  ResetLayout;
end;

procedure TMdText.EnsureDoc;
begin
  if FDocValid then
    Exit;
  if FMarkdown then
    FDoc := ParseMarkdown(FSource)
  else
  begin
    FDoc.Text := FSource;
    FDoc.Spans := nil;
  end;
  FDocValid := True;
end;

function TMdText.SpanFont(const ASpan: TMdSpan): TFont;
var
  LKey: Integer;
begin
  LKey := Byte(ASpan.Styles) or (ASpan.Heading shl 8);
  if FFonts.TryGetValue(LKey, Result) then
    Exit;
  Result := TFont.Create;
  Result.Assign(FFont);
  if msBold in ASpan.Styles then
    Result.Style := Result.Style + [TFontStyle.fsBold];
  if msItalic in ASpan.Styles then
    Result.Style := Result.Style + [TFontStyle.fsItalic];
  if msStrike in ASpan.Styles then
    Result.Style := Result.Style + [TFontStyle.fsStrikeOut];
  if msLink in ASpan.Styles then
    Result.Style := Result.Style + [TFontStyle.fsUnderline];
  if msCode in ASpan.Styles then
  begin
    Result.Family := MonospaceFamily;
    Result.Size := FFont.Size * CODE_SCALE;
  end;
  if (ASpan.Heading >= Low(HEADING_SCALE)) and (ASpan.Heading <= High(HEADING_SCALE)) then
    Result.Size := FFont.Size * HEADING_SCALE[ASpan.Heading];
  FFonts.Add(LKey, Result);
end;

function TMdText.SpanColor(const ASpan: TMdSpan): TAlphaColor;
begin
  if msLink in ASpan.Styles then
    Result := clrAccent
  else if msCode in ASpan.Styles then
  begin
    if msMuted in ASpan.Styles then
      Result := clrMuted
    else
      Result := clrAccent2;
  end
  else if msMuted in ASpan.Styles then
    Result := clrMuted
  else
    Result := FColor;
end;

procedure TMdText.BuildLayout(AMaxWidth: Single);
var
  LSpan: TMdSpan;
  LText: string;
begin
  EnsureDoc;
  FreeAndNil(FLayout);
  FFonts.Clear;
  LText := FDoc.Text;
  if LText = '' then
    LText := ' ';
  FLayout := TTextLayoutManager.DefaultTextLayout.Create;
  FLayout.BeginUpdate;
  try
    FLayout.Text := LText;
    FLayout.Font.Assign(FFont);
    FLayout.Color := FColor;
    FLayout.WordWrap := True;
    FLayout.HorizontalAlign := TTextAlign.Leading;
    FLayout.VerticalAlign := TTextAlign.Leading;
    FLayout.MaxSize := TPointF.Create(Max(AMaxWidth, 20), MAX_LAYOUT_HEIGHT);
    FLayout.TopLeft := TPointF.Create(0, 0);
    for LSpan in FDoc.Spans do
      FLayout.AddAttribute(TTextRange.Create(LSpan.Start, LSpan.Length),
        TTextAttribute.Create(SpanFont(LSpan), SpanColor(LSpan)));
  finally
    FLayout.EndUpdate;
  end;
  FLayoutWidth := AMaxWidth;
end;

procedure TMdText.Measure(AMaxWidth: Single; out AWidth, AHeight: Single);
begin
  if (FLayout = nil) or (Abs(FLayoutWidth - AMaxWidth) > 0.5) then
    BuildLayout(AMaxWidth);
  AWidth := FLayout.TextRect.Width;
  AHeight := FLayout.TextRect.Height;
end;

procedure TMdText.Paint;
begin
  // Раскладка строится в Measure по ширине пузыря; без неё (первый кадр) берём ширину самого контрола
  if FLayout = nil then
    BuildLayout(Width);
  FLayout.TopLeft := TPointF.Create(0, 0);
  FLayout.Opacity := AbsoluteOpacity;
  FLayout.RenderLayout(Canvas);
end;

function TMdText.HasHiddenCode: Boolean;
begin
  if not FMarkdown then
    Exit(False);
  EnsureDoc;
  Result := Length(FDoc.Hidden) > 0;
end;

function TMdText.HiddenCodeFileNames: TArray<string>;
begin
  EnsureDoc;
  Result := uMarkdown.HiddenCodeFileNames(FDoc);
end;

function TMdText.HiddenCodeFile(AIndex: Integer; out AFileName: string): string;
var
  LFiles: TArray<THiddenCodeFile>;
begin
  Result := '';
  AFileName := '';
  EnsureDoc;
  LFiles := BuildHiddenCodeFiles(FDoc);
  if (AIndex >= 0) and (AIndex <= High(LFiles)) then
  begin
    AFileName := LFiles[AIndex].Name;
    Result := LFiles[AIndex].Text;
  end;
end;

function TMdText.LinkAt(const APoint: TPointF): string;
var
  LPosition: Integer;
  LSpan: TMdSpan;
begin
  Result := '';
  if (FLayout = nil) or (not FMarkdown) then
    Exit;
  if (APoint.Y < 0) or (APoint.Y > FLayout.TextRect.Bottom) then
    Exit;
  LPosition := FLayout.PositionAtPoint(APoint);
  for LSpan in FDoc.Spans do
    if (LSpan.Url <> '') and (LPosition >= LSpan.Start) and (LPosition < LSpan.Start + LSpan.Length) then
      Exit(LSpan.Url);
end;

end.
