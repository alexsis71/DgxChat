unit uListForm;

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
  FMX.Layouts;

type
  TListEntry = record
    Key: string;
    Caption: string;
    Sub: string;
    Active: Boolean;
    class function Create(const AKey, ACaption, ASub: string; AActive: Boolean): TListEntry; static;
  end;

  /// <summary>Универсальный экран-список: история диалогов и выбор модели.
  /// ModalResult: mrOk — выбрана строка (SelectedKey), mrYes — нажата кнопка действия, mrCancel — назад.</summary>
  TfrmList = class(TForm)
  private
    FTop: TRectangle;
    FBack: TRectangle;
    FAction: TRectangle;
    FTitle: TText;
    FScroll: TVertScrollBox;
    FSelectedKey: string;
    FCanDelete: Boolean;
    FOnDelete: TProc<string>;
    FRowCount: Integer;
    procedure BackClick(Sender: TObject);
    procedure ActionClick(Sender: TObject);
    procedure RowClick(Sender: TObject);
    procedure DeleteClick(Sender: TObject);
    procedure AddRow(const AEntry: TListEntry);
    procedure FormResized(Sender: TObject);
  public
    constructor Create(AOwner: TComponent); override;
    procedure Setup(const ATitle: string; const AEntries: TArray<TListEntry>;
      ACanDelete: Boolean; const AActionCaption: string; const AOnDelete: TProc<string>);
    property SelectedKey: string read FSelectedKey;
  end;

implementation

{$R *.fmx}

uses
  uChatUi;

const
  ROW_HEIGHT = 60;
  ROW_HEIGHT_WRAP = 82;
  SUB_WRAP_CHARS = 34;
  DELETE_WIDTH = 48;

resourcestring
  SEmpty = 'Пока пусто';

{ TListEntry }

class function TListEntry.Create(const AKey, ACaption, ASub: string; AActive: Boolean): TListEntry;
begin
  Result.Key := AKey;
  Result.Caption := ACaption;
  Result.Sub := ASub;
  Result.Active := AActive;
end;

{ TfrmList }

constructor TfrmList.Create(AOwner: TComponent);
begin
  inherited Create(AOwner);
  ApplyDarkForm(Self);
  OnResize := FormResized;

  FTop := CreateRect(Self, clrSidebar, TAlphaColorRec.Null, 0);
  FTop.Align := TAlignLayout.Top;
  FTop.Height := 52;

  FBack := CreateButton(FTop, '←', clrSidebar, clrAccent2, BackClick);
  FBack.SetBounds(4, 6, 48, 40);

  FTitle := CreateText(FTop, '', 17, clrText, TTextAlign.Center);
  FTitle.Trimming := TTextTrimming.Character;

  FAction := CreateButton(FTop, '', clrPanel2, clrAccent2, ActionClick);
  FAction.Visible := False;

  FScroll := TVertScrollBox.Create(Self);
  FScroll.Parent := Self;
  FScroll.Align := TAlignLayout.Client;
end;

procedure TfrmList.FormResized(Sender: TObject);
var
  LActionWidth: Single;
begin
  LActionWidth := 0;
  if FAction.Visible then
  begin
    LActionWidth := 96;
    FAction.SetBounds(FTop.Width - LActionWidth - 8, 6, LActionWidth, 40);
  end;
  FTitle.SetBounds(60, 0, Max(FTop.Width - 60 - LActionWidth - 16, 40), FTop.Height);
end;

procedure TfrmList.Setup(const ATitle: string; const AEntries: TArray<TListEntry>;
  ACanDelete: Boolean; const AActionCaption: string; const AOnDelete: TProc<string>);
var
  LEntry: TListEntry;
  LEmpty: TText;
begin
  FTitle.Text := ATitle;
  FCanDelete := ACanDelete;
  FOnDelete := AOnDelete;
  if AActionCaption <> '' then
  begin
    FAction.Visible := True;
    ButtonText(FAction).Text := AActionCaption;
  end;
  FormResized(nil);

  if Length(AEntries) = 0 then
  begin
    LEmpty := CreateText(FScroll, SEmpty, 15, clrMuted, TTextAlign.Center);
    LEmpty.Align := TAlignLayout.Top;
    LEmpty.Height := 80;
    Exit;
  end;
  for LEntry in AEntries do
    AddRow(LEntry);
end;

procedure TfrmList.AddRow(const AEntry: TListEntry);
var
  LRow: TRectangle;
  LColumn: TLayout;
  LCaption: TText;
  LSub: TText;
  LDelete: TText;
begin
  Inc(FRowCount);
  if AEntry.Active then
    LRow := CreateRect(FScroll, clrPanel2, clrAccent, 10)
  else
    LRow := CreateRect(FScroll, clrPanel, clrLine, 10);
  LRow.Align := TAlignLayout.Top;
  LRow.Position.Y := FRowCount;
  // Длинное пояснение переносится на вторую строку: строке нужна высота побольше
  if Length(AEntry.Sub) > SUB_WRAP_CHARS then
    LRow.Height := ROW_HEIGHT_WRAP
  else
    LRow.Height := ROW_HEIGHT;
  LRow.Margins.Rect := TRectF.Create(12, 8, 12, 0);
  LRow.Cursor := crHandPoint;
  LRow.TagString := AEntry.Key;
  LRow.OnClick := RowClick;

  LColumn := TLayout.Create(LRow);
  LColumn.Parent := LRow;
  LColumn.Align := TAlignLayout.Client;
  LColumn.HitTest := False;
  LColumn.Margins.Rect := TRectF.Create(14, 8, 8, 8);
  if FCanDelete then
    LColumn.Margins.Right := DELETE_WIDTH;

  LCaption := CreateText(LColumn, AEntry.Caption, 15, clrText, TTextAlign.Leading);
  LCaption.Align := TAlignLayout.Top;
  LCaption.Height := 24;
  // Заголовок в одну строку: длинное название обрезается многоточием, а не переносится под подпись
  LCaption.WordWrap := False;
  LCaption.Trimming := TTextTrimming.Character;

  LSub := CreateText(LColumn, AEntry.Sub, 12, clrMuted, TTextAlign.Leading);
  LSub.Align := TAlignLayout.Client;
  LSub.WordWrap := True;
  LSub.Trimming := TTextTrimming.Character;

  if FCanDelete then
  begin
    LDelete := CreateText(LRow, '✕', 16, clrDanger, TTextAlign.Center);
    LDelete.Align := TAlignLayout.Right;
    LDelete.Width := DELETE_WIDTH;
    LDelete.HitTest := True;
    LDelete.Cursor := crHandPoint;
    LDelete.TagString := AEntry.Key;
    LDelete.OnClick := DeleteClick;
  end;
end;

procedure TfrmList.BackClick(Sender: TObject);
begin
  ModalResult := mrCancel;
end;

procedure TfrmList.ActionClick(Sender: TObject);
begin
  ModalResult := mrYes;
end;

procedure TfrmList.RowClick(Sender: TObject);
begin
  FSelectedKey := (Sender as TFmxObject).TagString;
  ModalResult := mrOk;
end;

procedure TfrmList.DeleteClick(Sender: TObject);
var
  LKey: string;
  LRow: TControl;
begin
  LKey := (Sender as TFmxObject).TagString;
  if Assigned(FOnDelete) then
    FOnDelete(LKey);
  LRow := (Sender as TControl).ParentControl;
  if LRow <> nil then
    LRow.Visible := False;
end;

end.
