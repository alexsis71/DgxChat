unit uSettingsForm;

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
  FMX.Objects,
  FMX.Layouts,
  FMX.Edit,
  uChatModels;

type
  TfrmSettings = class(TForm)
  private
    FTop: TRectangle;
    FBack: TRectangle;
    FTitle: TText;
    FUrl: TEdit;
    FUser: TEdit;
    FPassword: TEdit;
    FModel: TEdit;
    FSystemPrompt: TEdit;
    FSave: TRectangle;
    FFieldCount: Integer;
    FScroll: TVertScrollBox;
    FOriginal: TChatSettings;
    procedure BackClick(Sender: TObject);
    procedure SaveClick(Sender: TObject);
    procedure FormResized(Sender: TObject);
    function AddField(const APrompt: string; APassword: Boolean): TEdit;
    function GetSettings: TChatSettings;
    procedure SetSettings(const AValue: TChatSettings);
  public
    constructor Create(AOwner: TComponent); override;
    property Settings: TChatSettings read GetSettings write SetSettings;
  end;

implementation

{$R *.fmx}

uses
  uChatUi;

resourcestring
  SCaption = 'Настройки сервера';
  SUrlHint = 'Адрес, например https://host/llm';
  SUserHint = 'Логин (пусто, если вход по API-ключу)';
  SPasswordHint = 'Пароль или API-ключ';
  SModelHint = 'Модель (пусто = первая с сервера)';
  SSystemHint = 'Системный промпт (необязательно)';
  SSave = 'Сохранить';

{ TfrmSettings }

constructor TfrmSettings.Create(AOwner: TComponent);
begin
  inherited Create(AOwner);
  Caption := SCaption;
  ApplyDarkForm(Self);
  TKeyboardAvoider.Create(Self);
  OnResize := FormResized;

  FTop := CreateRect(Self, clrSidebar, TAlphaColorRec.Null, 0);
  FTop.Align := TAlignLayout.Top;
  FTop.Height := 52;
  FBack := CreateButton(FTop, '←', clrSidebar, clrAccent2, BackClick);
  FBack.SetBounds(4, 6, 48, 40);
  FTitle := CreateText(FTop, SCaption, 17, clrText, TTextAlign.Center);

  FScroll := TVertScrollBox.Create(Self);
  FScroll.Parent := Self;
  FScroll.Align := TAlignLayout.Client;

  FUrl := AddField(SUrlHint, False);
  FUser := AddField(SUserHint, False);
  FPassword := AddField(SPasswordHint, True);
  FModel := AddField(SModelHint, False);
  FSystemPrompt := AddField(SSystemHint, False);

  FSave := CreateButton(FScroll, SSave, clrAccent, clrBg, SaveClick);
  FSave.Align := TAlignLayout.Top;
  FSave.Height := 48;
  FSave.Position.Y := 1000;
  FSave.Margins.Rect := TRectF.Create(12, 24, 12, 24);
end;

function TfrmSettings.AddField(const APrompt: string; APassword: Boolean): TEdit;
var
  LBox: TRectangle;
begin
  Inc(FFieldCount);
  Result := CreateEdit(FScroll, APrompt, APassword);
  LBox := Result.Parent as TRectangle;
  LBox.Align := TAlignLayout.Top;
  LBox.Position.Y := 100 + FFieldCount;
  LBox.Margins.Rect := TRectF.Create(12, 12, 12, 0);
end;

procedure TfrmSettings.FormResized(Sender: TObject);
begin
  FTitle.SetBounds(60, 0, Max(FTop.Width - 120, 40), FTop.Height);
end;

procedure TfrmSettings.BackClick(Sender: TObject);
begin
  ModalResult := mrCancel;
end;

procedure TfrmSettings.SaveClick(Sender: TObject);
begin
  ModalResult := mrOk;
end;

function TfrmSettings.GetSettings: TChatSettings;
begin
  Result := FOriginal; // поля, которых нет на форме (уровень thinking), не теряем
  Result.BaseUrl := Trim(FUrl.Text);
  Result.UserName := Trim(FUser.Text);
  Result.Password := FPassword.Text;
  Result.ModelName := Trim(FModel.Text);
  Result.SystemPrompt := Trim(FSystemPrompt.Text);
end;

procedure TfrmSettings.SetSettings(const AValue: TChatSettings);
begin
  FOriginal := AValue;
  FUrl.Text := AValue.BaseUrl;
  FUser.Text := AValue.UserName;
  FPassword.Text := AValue.Password;
  FModel.Text := AValue.ModelName;
  FSystemPrompt.Text := AValue.SystemPrompt;
end;

end.
