unit uChatUi;

interface

uses
  System.SysUtils,
  System.Types,
  System.UITypes,
  System.Classes,
  System.Math,
  FMX.Types,
  FMX.Controls,
  FMX.Objects,
  FMX.Edit,
  FMX.Memo,
  FMX.Memo.Types,
  FMX.ScrollBox,
  FMX.Graphics,
  FMX.Forms;

const
  // Палитра тёмной темы ai-balances
  clrBg = TAlphaColor($FF07100E);
  clrSidebar = TAlphaColor($FF0B1512);
  clrPanel = TAlphaColor($FF101C19);
  clrPanel2 = TAlphaColor($FF14231F);
  clrLine = TAlphaColor($FF29443D);
  clrLine2 = TAlphaColor($FF385A51);
  clrAccent = TAlphaColor($FF46CFB8);
  clrAccent2 = TAlphaColor($FF8FE8D8);
  clrText = TAlphaColor($FFE8F5F1);
  clrMuted = TAlphaColor($FF91AAA3);
  clrDanger = TAlphaColor($FFEF8D82);
  clrUserBubble = TAlphaColor($FF1B4D44);

type
  /// <summary>Поднимает содержимое формы над экранной клавиатурой (на Android она перекрывает нижние поля).
  /// На настольных платформах события не приходят и компонент ничего не делает.</summary>
  TKeyboardAvoider = class(TComponent)
  private
    FForm: TCommonCustomForm;
    procedure KeyboardShown(Sender: TObject; AKeyboardVisible: Boolean; const ABounds: TRect);
    procedure KeyboardHidden(Sender: TObject; AKeyboardVisible: Boolean; const ABounds: TRect);
  public
    constructor Create(AForm: TCommonCustomForm); reintroduce;
  end;

/// <summary>Многострочное поле в тёмной рамке; рамка — это Result.Parent.</summary>
function CreateMemo(AParent: TFmxObject; const APrompt: string): TMemo;
procedure ApplyDarkForm(AForm: TCustomForm);
function CreateRect(AParent: TFmxObject; AFill, AStroke: TAlphaColor; ARadius: Single): TRectangle;
function CreateText(AParent: TFmxObject; const AText: string; ASize: Single;
  AColor: TAlphaColor; AAlign: TTextAlign): TText;
/// <summary>Кнопка-прямоугольник с подписью; возвращает прямоугольник, подпись — через ButtonText.</summary>
function CreateButton(AParent: TFmxObject; const ACaption: string; AFill, ATextColor: TAlphaColor;
  AOnClick: TNotifyEvent): TRectangle;
function ButtonText(AButton: TRectangle): TText;
/// <summary>Поле ввода в тёмной рамке; рамка — это Result.Parent.</summary>
function CreateEdit(AParent: TFmxObject; const APrompt: string; APassword: Boolean): TEdit;

implementation

type
  /// <summary>Убирает светлую подложку стиля у TMemo, чтобы был виден тёмный фон нашей рамки.</summary>
  TMemoStyler = class(TComponent)
  public
    procedure ApplyStyle(Sender: TObject);
  end;

procedure TMemoStyler.ApplyStyle(Sender: TObject);
var
  LBackground: TFmxObject;
begin
  LBackground := (Sender as TStyledControl).FindStyleResource('background');
  if LBackground is TShape then
  begin
    TShape(LBackground).Fill.Kind := TBrushKind.None;
    TShape(LBackground).Stroke.Kind := TBrushKind.None;
  end
  else if LBackground is TControl then
    TControl(LBackground).Visible := False;
end;

function CreateMemo(AParent: TFmxObject; const APrompt: string): TMemo;
var
  LBox: TRectangle;
  LStyler: TMemoStyler;
begin
  LBox := CreateRect(AParent, clrPanel2, clrLine, 10);
  LBox.Height := 64;
  Result := TMemo.Create(LBox);
  Result.Parent := LBox;
  Result.Align := TAlignLayout.Client;
  Result.Margins.Left := 4;
  Result.Margins.Right := 4;
  Result.StyledSettings := Result.StyledSettings - [TStyledSetting.FontColor, TStyledSetting.Size];
  Result.TextSettings.FontColor := clrText;
  Result.Font.Size := 15;
  Result.TextSettings.WordWrap := True;
  Result.TextPrompt := APrompt;
  LStyler := TMemoStyler.Create(Result);
  Result.OnApplyStyleLookup := LStyler.ApplyStyle;
end;

{ TKeyboardAvoider }

constructor TKeyboardAvoider.Create(AForm: TCommonCustomForm);
begin
  inherited Create(AForm);
  FForm := AForm;
  FForm.OnVirtualKeyboardShown := KeyboardShown;
  FForm.OnVirtualKeyboardHidden := KeyboardHidden;
end;

procedure TKeyboardAvoider.KeyboardShown(Sender: TObject; AKeyboardVisible: Boolean;
  const ABounds: TRect);
begin
  // ABounds — область клавиатуры в координатах ЭКРАНА, а не формы: на Android форма начинается ниже
  // строки состояния, поэтому ClientHeight - Top даёт отступ на её высоту меньше. Берём высоту клавиатуры.
  FForm.Padding.Bottom := Max(0, Min(ABounds.Height, FForm.ClientHeight));
end;

procedure TKeyboardAvoider.KeyboardHidden(Sender: TObject; AKeyboardVisible: Boolean;
  const ABounds: TRect);
begin
  FForm.Padding.Bottom := 0;
end;

procedure ApplyDarkForm(AForm: TCustomForm);
begin
  AForm.Fill.Kind := TBrushKind.Solid;
  AForm.Fill.Color := clrBg;
end;

function CreateRect(AParent: TFmxObject; AFill, AStroke: TAlphaColor; ARadius: Single): TRectangle;
begin
  Result := TRectangle.Create(AParent);
  Result.Parent := AParent;
  Result.Fill.Kind := TBrushKind.Solid;
  Result.Fill.Color := AFill;
  if AStroke = TAlphaColorRec.Null then
    Result.Stroke.Kind := TBrushKind.None
  else
  begin
    Result.Stroke.Kind := TBrushKind.Solid;
    Result.Stroke.Color := AStroke;
    Result.Stroke.Thickness := 1;
  end;
  Result.XRadius := ARadius;
  Result.YRadius := ARadius;
end;

function CreateText(AParent: TFmxObject; const AText: string; ASize: Single;
  AColor: TAlphaColor; AAlign: TTextAlign): TText;
begin
  Result := TText.Create(AParent);
  Result.Parent := AParent;
  Result.Text := AText;
  Result.Font.Size := ASize;
  Result.Color := AColor;
  Result.HorzTextAlign := AAlign;
  Result.HitTest := False;
end;

function CreateButton(AParent: TFmxObject; const ACaption: string; AFill, ATextColor: TAlphaColor;
  AOnClick: TNotifyEvent): TRectangle;
var
  LText: TText;
begin
  Result := CreateRect(AParent, AFill, TAlphaColorRec.Null, 10);
  Result.Cursor := crHandPoint;
  Result.OnClick := AOnClick;
  LText := CreateText(Result, ACaption, 15, ATextColor, TTextAlign.Center);
  LText.Align := TAlignLayout.Client;
  LText.Trimming := TTextTrimming.Character;
end;

function ButtonText(AButton: TRectangle): TText;
begin
  Result := AButton.Children[0] as TText;
end;

function CreateEdit(AParent: TFmxObject; const APrompt: string; APassword: Boolean): TEdit;
var
  LBox: TRectangle;
begin
  LBox := CreateRect(AParent, clrPanel2, clrLine, 10);
  LBox.Height := 44;
  Result := TEdit.Create(LBox);
  Result.Parent := LBox;
  Result.StyleLookup := 'transparentedit';
  Result.Align := TAlignLayout.Client;
  Result.Margins.Left := 8;
  Result.Margins.Right := 8;
  Result.StyledSettings := Result.StyledSettings - [TStyledSetting.FontColor, TStyledSetting.Size];
  Result.TextSettings.FontColor := clrText;
  Result.Font.Size := 15;
  Result.TextPrompt := APrompt;
  Result.Password := APassword;
end;

end.
