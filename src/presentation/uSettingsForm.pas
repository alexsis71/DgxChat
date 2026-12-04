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
  FMX.ComboEdit,
  FMX.ListBox,
  FMX.Memo,
  FMX.Memo.Types,
  FMX.ScrollBox,
  uChatModels,
  uSharedChatRepository;

type
  TfrmSettings = class(TForm)
  private
    FTop: TRectangle;
    FBack: TRectangle;
    FTitle: TText;
    FUrl: TEdit;
    FImageUrl: TEdit;
    FImageSize: TEdit;
    FImageBackend: TComboBox;
    FUser: TEdit;
    FPassword: TEdit;
    FModel: TComboEdit;
    FSystemPrompt: TMemo;
    FSearchToggle: TRectangle;
    FCodeToggle: TRectangle;
    FSearchOn: Boolean;
    FCodeOn: Boolean;
    FSave: TRectangle;
    FFieldCount: Integer;
    FScroll: TVertScrollBox;
    FOriginal: TChatSettings;
    FPromptTarget: TChatSettings;
    FPromptRevision: Int64;
    procedure ReloadPromptClick(Sender: TObject);
    procedure BackClick(Sender: TObject);
    procedure SaveClick(Sender: TObject);
    procedure FormResized(Sender: TObject);
    function AddField(const APrompt: string; APassword: Boolean): TEdit;
    function AddMemo(const APrompt: string; AHeight: Single): TMemo;
    function AddToggle(AOnClick: TNotifyEvent): TRectangle;
    procedure UpdateToggles;
    procedure SearchToggleClick(Sender: TObject);
    procedure CodeToggleClick(Sender: TObject);
    function GetSettings: TChatSettings;
    procedure SetSettings(const AValue: TChatSettings);
  public
    constructor Create(AOwner: TComponent); override;
    property Settings: TChatSettings read GetSettings write SetSettings;
  end;

implementation

{$R *.fmx}

uses
  FMX.Dialogs,
  uChatUi,
  uImageGeneration;

const
  // Промпт на несколько абзацев: поле высокое и прокручивается внутри себя
  SYSTEM_PROMPT_HEIGHT = 200;

resourcestring
  SCaption = 'Настройки сервера';
  SUrlHint = 'Адрес, например https://host/llm';
  SUserHint = 'Логин (пусто, если вход по API-ключу)';
  SPasswordHint = 'Пароль или API-ключ';
  SModelHint = 'Модель чата (пусто = первая с сервера)';
  SSystemHint = 'Общий системный промпт (на сервере)';
  SSave = 'Сохранить';
  SSearchToggle = 'Поиск в интернете';
  SCodeToggle = 'Выполнение кода (Python)';
  SToggleOn = 'вкл';
  SToggleOff = 'выкл';
  SBadImageSize = 'Размер картинки: ширина и высота кратны 32, от 64 до 4096, например 1024x768.';

{ TfrmSettings }

constructor TfrmSettings.Create(AOwner: TComponent);
var
  LReload: TRectangle;
{$IFDEF ANDROID}
  LIndex: Integer;
  LItem: TListBoxItem;
{$ENDIF}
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
  FImageUrl := AddField('Сервер картинок (пусто = адрес выше + /images)', False);
  FImageSize := AddField('Размер картинки по умолчанию, например 1024x768 (пусто = 1024x1024)', False);
  FUser := AddField(SUserHint, False);
  FPassword := AddField(SPasswordHint, True);
  FModel := TComboEdit.Create(Self);
  FModel.Parent := FScroll;
  FModel.Align := TAlignLayout.Top;
  Inc(FFieldCount);
  FModel.Position.Y := 100 + FFieldCount;
  FModel.Height := 44;
  FModel.Margins.Rect := TRectF.Create(12, 12, 12, 0);
  FModel.TextPrompt := SModelHint;
  FModel.Items.Add('qwen3.8-flash-next');
  FModel.Items.Add('mistral-small-4');
  FImageBackend := TComboBox.Create(Self);
  FImageBackend.Parent := FScroll;
  FImageBackend.Align := TAlignLayout.Top;
  Inc(FFieldCount);
  FImageBackend.Position.Y := 100 + FFieldCount;
  FImageBackend.Height := 44;
  FImageBackend.Margins.Rect := TRectF.Create(12, 12, 12, 0);
  FImageBackend.Items.Add('Генератор: текущий профиль DGX');
  FImageBackend.Items.Add('Генератор: стандартный (Q8_0)');
  FImageBackend.Items.Add('Генератор: ComfyUI');
{$IFDEF ANDROID}
  // Светлый стиль FMX задаёт тёмный текст поверх фона формы. В закрытом
  // TComboBox рисуется выбранный элемент, а Android-список берёт только строки.
  FModel.StyledSettings := FModel.StyledSettings - [TStyledSetting.FontColor, TStyledSetting.Size];
  FModel.TextSettings.FontColor := clrText;
  FModel.Font.Size := 15;
  for LIndex := 0 to FImageBackend.Count - 1 do
  begin
    LItem := FImageBackend.ListItems[LIndex];
    LItem.StyledSettings := LItem.StyledSettings - [TStyledSetting.FontColor, TStyledSetting.Size];
    LItem.TextSettings.FontColor := clrText;
    LItem.Font.Size := 15;
  end;
{$ENDIF}
  FSystemPrompt := AddMemo(SSystemHint, SYSTEM_PROMPT_HEIGHT);
  FPromptRevision := -1;
  LReload := CreateButton(FScroll, 'Загрузить с сервера (заменить текст)', clrPanel2, clrAccent2, ReloadPromptClick);
  Inc(FFieldCount);
  LReload.Align := TAlignLayout.Top;
  LReload.Position.Y := 100 + FFieldCount;
  LReload.Height := 44;
  LReload.Margins.Rect := TRectF.Create(12, 12, 12, 0);
  FSearchToggle := AddToggle(SearchToggleClick);
  FCodeToggle := AddToggle(CodeToggleClick);

  FSave := CreateButton(FScroll, SSave, clrAccent, clrBg, SaveClick);
  FSave.Align := TAlignLayout.Top;
  FSave.Height := 48;
  FSave.Position.Y := 1000;
  FSave.Margins.Rect := TRectF.Create(12, 24, 12, 24);
end;

function TfrmSettings.AddToggle(AOnClick: TNotifyEvent): TRectangle;
begin
  Inc(FFieldCount);
  Result := CreateButton(FScroll, '', clrPanel2, clrAccent2, AOnClick);
  Result.Align := TAlignLayout.Top;
  Result.Height := 44;
  Result.Position.Y := 100 + FFieldCount;
  Result.Margins.Rect := TRectF.Create(12, 12, 12, 0);
end;

procedure TfrmSettings.UpdateToggles;
  procedure ShowState(AButton: TRectangle; const ACaption: string; AOn: Boolean);
  begin
    if AOn then
    begin
      ButtonText(AButton).Text := ACaption + ': ' + SToggleOn;
      ButtonText(AButton).Color := clrAccent2;
    end
    else
    begin
      ButtonText(AButton).Text := ACaption + ': ' + SToggleOff;
      ButtonText(AButton).Color := clrMuted;
    end;
  end;
begin
  ShowState(FSearchToggle, SSearchToggle, FSearchOn);
  ShowState(FCodeToggle, SCodeToggle, FCodeOn);
end;

procedure TfrmSettings.SearchToggleClick(Sender: TObject);
begin
  FSearchOn := not FSearchOn;
  UpdateToggles;
end;

procedure TfrmSettings.CodeToggleClick(Sender: TObject);
begin
  FCodeOn := not FCodeOn;
  UpdateToggles;
end;

function TfrmSettings.AddMemo(const APrompt: string; AHeight: Single): TMemo;
var
  LBox: TRectangle;
begin
  Inc(FFieldCount);
  Result := CreateMemo(FScroll, APrompt);
  LBox := Result.Parent as TRectangle;
  LBox.Align := TAlignLayout.Top;
  LBox.Height := AHeight;
  LBox.Position.Y := 100 + FFieldCount;
  LBox.Margins.Rect := TRectF.Create(12, 12, 12, 0);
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
var
  LSize: string;
  LSettings: TChatSettings;
  LPrompt: TSharedSystemPrompt;
begin
  // Размер проверяем до закрытия окна: ошибку иначе увидели бы только при первой генерации
  if not TryNormalizeImageSize(FImageSize.Text, LSize) then
  begin
    ShowMessage(SBadImageSize);
    FImageSize.SetFocus;
    Exit;
  end;
  LSettings := GetSettings;
  try
    if (FPromptRevision < 0) or (LSettings.BaseUrl <> FPromptTarget.BaseUrl) or
       (LSettings.UserName <> FPromptTarget.UserName) or (LSettings.Password <> FPromptTarget.Password) then
    begin
      ReloadPromptClick(nil);
      if FPromptRevision >= 0 then
        ShowMessage('Загружен промпт выбранного сервера. Проверьте текст и нажмите «Сохранить» ещё раз.');
      Exit;
    end;
    LPrompt := TSharedChatRepository.WriteSystemPrompt(LSettings, LSettings.SystemPrompt, FPromptRevision);
    FPromptRevision := LPrompt.Revision;
    FSystemPrompt.Text := LPrompt.Text;
    ModalResult := mrOk;
  except
    on E: Exception do ShowMessage(E.Message);
  end;
end;

procedure TfrmSettings.ReloadPromptClick(Sender: TObject);
var
  LTarget: TChatSettings;
  LPrompt: TSharedSystemPrompt;
begin
  try
    LTarget := GetSettings;
    LPrompt := TSharedChatRepository.ReadSystemPrompt(LTarget);
    FPromptTarget := LTarget;
    FPromptRevision := LPrompt.Revision;
    FSystemPrompt.Text := LPrompt.Text;
  except
    on E: Exception do
    begin
      FPromptRevision := -1;
      ShowMessage(E.Message);
    end;
  end;
end;

function TfrmSettings.GetSettings: TChatSettings;
begin
  Result := FOriginal; // поля, которых нет на форме (уровень thinking), не теряем
  Result.BaseUrl := Trim(FUrl.Text);
  Result.ImageBaseUrl := Trim(FImageUrl.Text);
  TryNormalizeImageSize(FImageSize.Text, Result.ImageSize);
  Result.UserName := Trim(FUser.Text);
  Result.Password := FPassword.Text;
  Result.ModelName := Trim(FModel.Text);
  Result.ImageBackend := '';
  case FImageBackend.ItemIndex of
    1: Result.ImageBackend := 'q8';
    2: Result.ImageBackend := 'comfy';
  end;
  // переводы строк приводим к одному виду: на Windows поле отдаёт CRLF
  Result.SystemPrompt := FSystemPrompt.Text.Replace(#13#10, #10).Replace(#13, #10);
  Result.SearchEnabled := FSearchOn;
  Result.CodeEnabled := FCodeOn;
end;

procedure TfrmSettings.SetSettings(const AValue: TChatSettings);
begin
  FOriginal := AValue;
  FUrl.Text := AValue.BaseUrl;
  FImageUrl.Text := AValue.ImageBaseUrl;
  FImageSize.Text := AValue.ImageSize;
  FUser.Text := AValue.UserName;
  FPassword.Text := AValue.Password;
  FModel.Text := AValue.ModelName;
  FImageBackend.ItemIndex := 0;
  if AValue.ImageBackend = 'q8' then FImageBackend.ItemIndex := 1
  else if AValue.ImageBackend = 'comfy' then FImageBackend.ItemIndex := 2;
  FSystemPrompt.Text := AValue.SystemPrompt;
  FSearchOn := AValue.SearchEnabled;
  FCodeOn := AValue.CodeEnabled;
  UpdateToggles;
  ReloadPromptClick(nil);
end;

end.
