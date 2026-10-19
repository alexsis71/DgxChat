unit uNetworkApprovalForm;

interface

uses
  System.Classes,
  FMX.Forms;

type
  /// <summary>Просьба модели дать коду доступ в интернет: показывает код и адреса из него.
  /// ModalResult: mrYes — разрешить на этот диалог, mrOk — только один раз, mrCancel — отказать
  /// (кнопка «Назад» тоже отказ).</summary>
  TfrmNetworkApproval = class(TForm)
  private
    procedure AllowDialogClick(Sender: TObject);
    procedure AllowOnceClick(Sender: TObject);
    procedure DenyClick(Sender: TObject);
  public
    constructor CreateApproval(AOwner: TComponent; const ACode: string);
  end;

/// <summary>Уникальные хосты из http(s)-адресов в коде (до восьми).</summary>
function ExtractCodeHosts(const ACode: string): TArray<string>;

implementation

uses
  System.SysUtils,
  System.Types,
  System.UITypes,
  System.RegularExpressions,
  FMX.Types,
  FMX.Controls,
  FMX.Objects,
  FMX.Layouts,
  FMX.Memo,
  uChatUi;

const
  MAX_HOSTS = 8;
  MAX_CODE_PREVIEW = 3000;
  BUTTON_HEIGHT = 48;

resourcestring
  STitle = 'Интернет для кода';
  SIntro = 'Модель просит доступ в интернет для запуска этого кода. Без вашего согласия запуск не начнётся.';
  SHostsLabel = 'Адреса в коде: ';
  SNoHosts = 'адресов в тексте кода не найдено (обращение может быть и по имени библиотеки или построено на лету)';
  SCodeLabel = 'Код:';
  SCodeCut = '… [код показан не полностью]';
  SAllowDialog = 'Разрешить на этот диалог';
  SAllowOnce = 'Только один раз';
  SDeny = 'Отказать';

function ExtractCodeHosts(const ACode: string): TArray<string>;
var
  LMatch: TMatch;
  LHost: string;
  LSeen: string;
begin
  Result := nil;
  LSeen := '|';
  for LMatch in TRegEx.Matches(ACode, 'https?://([A-Za-z0-9._-]+)', [roIgnoreCase]) do
  begin
    LHost := LowerCase(LMatch.Groups[1].Value);
    if Pos('|' + LHost + '|', LSeen) > 0 then
      Continue;
    LSeen := LSeen + LHost + '|';
    Result := Result + [LHost];
    if Length(Result) >= MAX_HOSTS then
      Break;
  end;
end;

{ TfrmNetworkApproval }

constructor TfrmNetworkApproval.CreateApproval(AOwner: TComponent; const ACode: string);
var
  LTop: TRectangle;
  LTitle: TText;
  LBottom: TLayout;
  LButton: TRectangle;
  LMemo: TMemo;
  LBox: TRectangle;
  LHosts: TArray<string>;
  LHostsText: string;
  LCode: string;
begin
  inherited CreateNew(AOwner);
  Caption := STitle;
  ApplyDarkForm(Self);

  LTop := CreateRect(Self, clrSidebar, TAlphaColorRec.Null, 0);
  LTop.Align := TAlignLayout.Top;
  LTop.Height := 52;
  LTitle := CreateText(LTop, STitle, 17, clrText, TTextAlign.Center);
  LTitle.Align := TAlignLayout.Client;

  // Кнопки внизу: «Назад» на телефоне закрывает окно с отказом
  LBottom := TLayout.Create(Self);
  LBottom.Parent := Self;
  LBottom.Align := TAlignLayout.Bottom;
  LBottom.Height := 3 * (BUTTON_HEIGHT + 8) + 12;

  LButton := CreateButton(LBottom, SAllowDialog, clrAccent, clrBg, AllowDialogClick);
  LButton.Align := TAlignLayout.Top;
  LButton.Height := BUTTON_HEIGHT;
  LButton.Position.Y := 1;
  LButton.Margins.Rect := TRectF.Create(12, 8, 12, 0);
  LButton := CreateButton(LBottom, SAllowOnce, clrPanel2, clrAccent2, AllowOnceClick);
  LButton.Align := TAlignLayout.Top;
  LButton.Height := BUTTON_HEIGHT;
  LButton.Position.Y := 2;
  LButton.Margins.Rect := TRectF.Create(12, 8, 12, 0);
  LButton := CreateButton(LBottom, SDeny, clrPanel2, clrDanger, DenyClick);
  LButton.Align := TAlignLayout.Top;
  LButton.Height := BUTTON_HEIGHT;
  LButton.Position.Y := 3;
  LButton.Margins.Rect := TRectF.Create(12, 8, 12, 0);

  LHosts := ExtractCodeHosts(ACode);
  if Length(LHosts) = 0 then
    LHostsText := SNoHosts
  else
    LHostsText := string.Join(', ', LHosts);
  LCode := Trim(ACode);
  if Length(LCode) > MAX_CODE_PREVIEW then
    LCode := Copy(LCode, 1, MAX_CODE_PREVIEW) + sLineBreak + SCodeCut;

  // Код читается в неизменяемом поле с прокруткой: любой длины, без расчёта высоты вручную
  LMemo := CreateMemo(Self, '');
  LBox := LMemo.Parent as TRectangle;
  LBox.Align := TAlignLayout.Client;
  LBox.Margins.Rect := TRectF.Create(12, 12, 12, 4);
  LMemo.ReadOnly := True;
  LMemo.Font.Size := 13;
  LMemo.Text := SIntro + sLineBreak + sLineBreak + SHostsLabel + LHostsText + sLineBreak + sLineBreak +
    SCodeLabel + sLineBreak + LCode;
end;

procedure TfrmNetworkApproval.AllowDialogClick(Sender: TObject);
begin
  ModalResult := mrYes;
end;

procedure TfrmNetworkApproval.AllowOnceClick(Sender: TObject);
begin
  ModalResult := mrOk;
end;

procedure TfrmNetworkApproval.DenyClick(Sender: TObject);
begin
  ModalResult := mrCancel;
end;

end.
