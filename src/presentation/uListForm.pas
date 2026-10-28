unit uListForm;

interface

uses
  System.SysUtils,
  System.Types,
  System.UITypes,
  System.Classes,
  System.Generics.Collections,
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
    /// <summary>Подпись кнопки действия над строкой (например, «☁» — копировать в общие); пусто — кнопки нет.</summary>
    ActionCaption: string;
    class function Create(const AKey, ACaption, ASub: string; AActive: Boolean): TListEntry; static;
  end;

  /// <summary>Загрузчик строк вкладки: ATab — номер вкладки; AError — причина, если загрузить не удалось (она показывается
  /// вместо строк).</summary>
  TListLoader = reference to function(ATab: Integer; out AError: string): TArray<TListEntry>;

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
    FRows: TList<TControl>;
    FTabBar: TRectangle;
    FTabButtons: TArray<TRectangle>;
    FRefresh: TRectangle;
    FStatus: TText;
    FLoader: TListLoader;
    FOnRowAction: TProc<string>;
    FCurrentTab: Integer;
    procedure TabClick(Sender: TObject);
    procedure RefreshClick(Sender: TObject);
    procedure RowActionClick(Sender: TObject);
    procedure SelectTab(AIndex: Integer);
    procedure LoadCurrent;
    procedure Rebuild(const AEntries: TArray<TListEntry>; const AError: string);
    procedure LayoutTabs;
    procedure BackClick(Sender: TObject);
    procedure ActionClick(Sender: TObject);
    procedure RowClick(Sender: TObject);
    procedure DeleteClick(Sender: TObject);
    procedure AddRow(const AEntry: TListEntry);
    procedure FormResized(Sender: TObject);
  public
    constructor Create(AOwner: TComponent); override;
    destructor Destroy; override;
    /// <summary>Экран с вкладками (история: «Мои» и «Общие»): строки каждой вкладки даёт ALoader, кнопка ARefreshCaption
    /// перечитывает текущую вкладку, AOnRowAction вызывается по кнопке действия строки (ActionCaption).
    /// Удаление строки на вкладках после первой просит второе нажатие: оно действует на всех устройствах.</summary>
    procedure SetupTabs(const ATitle: string; const ATabs: TArray<string>; const ALoader: TListLoader;
      ACanDelete: Boolean; const AActionCaption: string; const AOnDelete: TProc<string>;
      const ARefreshCaption: string; const AOnRowAction: TProc<string>);
    /// <summary>Короткое сообщение под вкладками (итог копирования, ошибка); пустая строка скрывает его.</summary>
    procedure ShowStatus(const AText: string);
    /// <summary>Перечитывает текущую вкладку (например, после действия над строкой, чтобы вернуть значок на место).</summary>
    procedure Reload;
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
  SConfirmDelete = 'Да?';

{ TListEntry }

class function TListEntry.Create(const AKey, ACaption, ASub: string; AActive: Boolean): TListEntry;
begin
  Result.Key := AKey;
  Result.Caption := ACaption;
  Result.Sub := ASub;
  Result.Active := AActive;
  Result.ActionCaption := '';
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

  FRows := TList<TControl>.Create;
end;

destructor TfrmList.Destroy;
begin
  FRows.Free;
  inherited;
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
  LayoutTabs;
end;

procedure TfrmList.LayoutTabs;
const
  REFRESH_WIDTH = 110;
var
  LWidth: Single;
  LIndex: Integer;
begin
  if FTabBar = nil then
    Exit;
  FRefresh.SetBounds(FTabBar.Width - REFRESH_WIDTH - 8, 4, REFRESH_WIDTH, 36);
  if Length(FTabButtons) = 0 then
    Exit;
  LWidth := (FTabBar.Width - REFRESH_WIDTH - 28) / Length(FTabButtons);
  if LWidth < 40 then
    LWidth := 40;
  for LIndex := 0 to High(FTabButtons) do
    FTabButtons[LIndex].SetBounds(8 + LIndex * (LWidth + 4), 4, LWidth, 36);
end;

procedure TfrmList.SetupTabs(const ATitle: string; const ATabs: TArray<string>; const ALoader: TListLoader;
  ACanDelete: Boolean; const AActionCaption: string; const AOnDelete: TProc<string>;
  const ARefreshCaption: string; const AOnRowAction: TProc<string>);
var
  LIndex: Integer;
begin
  FTitle.Text := ATitle;
  FLoader := ALoader;
  FCanDelete := ACanDelete;
  FOnDelete := AOnDelete;
  FOnRowAction := AOnRowAction;
  if AActionCaption <> '' then
  begin
    FAction.Visible := True;
    ButtonText(FAction).Text := AActionCaption;
  end;

  FTabBar := CreateRect(Self, clrSidebar, TAlphaColorRec.Null, 0);
  FTabBar.Align := TAlignLayout.Top;
  FTabBar.Height := 44;
  FTabBar.Position.Y := 60;
  SetLength(FTabButtons, Length(ATabs));
  for LIndex := 0 to High(ATabs) do
  begin
    FTabButtons[LIndex] := CreateButton(FTabBar, ATabs[LIndex], clrSidebar, clrMuted, TabClick);
    FTabButtons[LIndex].Tag := LIndex;
  end;
  FRefresh := CreateButton(FTabBar, ARefreshCaption, clrPanel2, clrAccent2, RefreshClick);

  FStatus := CreateText(Self, '', 13, clrAccent2, TTextAlign.Leading);
  FStatus.Align := TAlignLayout.Top;
  FStatus.Height := 30;
  FStatus.Position.Y := 110;
  FStatus.Margins.Rect := TRectF.Create(14, 0, 14, 0);
  FStatus.WordWrap := True;
  FStatus.Visible := False;

  FormResized(nil);
  SelectTab(0);
end;

procedure TfrmList.Reload;
begin
  LoadCurrent;
end;

procedure TfrmList.ShowStatus(const AText: string);
begin
  if FStatus = nil then
    Exit;
  FStatus.Text := AText;
  FStatus.Visible := AText <> '';
end;

procedure TfrmList.SelectTab(AIndex: Integer);
var
  LIndex: Integer;
begin
  FCurrentTab := AIndex;
  for LIndex := 0 to High(FTabButtons) do
    if LIndex = AIndex then
    begin
      FTabButtons[LIndex].Fill.Color := clrUserBubble;
      ButtonText(FTabButtons[LIndex]).Color := clrText;
    end
    else
    begin
      FTabButtons[LIndex].Fill.Color := clrSidebar;
      ButtonText(FTabButtons[LIndex]).Color := clrMuted;
    end;
  ShowStatus('');
  LoadCurrent;
end;

procedure TfrmList.LoadCurrent;
var
  LError: string;
  LEntries: TArray<TListEntry>;
begin
  LError := '';
  LEntries := nil;
  if Assigned(FLoader) then
    LEntries := FLoader(FCurrentTab, LError);
  Rebuild(LEntries, LError);
end;

procedure TfrmList.Rebuild(const AEntries: TArray<TListEntry>; const AError: string);
var
  LRow: TControl;
  LEntry: TListEntry;
  LText: TText;
begin
  for LRow in FRows do
    LRow.Free;
  FRows.Clear;
  FRowCount := 0;
  // Новый список всегда с начала: иначе остаётся прежняя прокрутка и сверху видны не первые строки
  FScroll.ViewportPosition := TPointF.Create(0, 0);
  if (AError <> '') or (Length(AEntries) = 0) then
  begin
    if AError <> '' then
      LText := CreateText(FScroll, AError, 14, clrDanger, TTextAlign.Center)
    else
      LText := CreateText(FScroll, SEmpty, 15, clrMuted, TTextAlign.Center);
    LText.Align := TAlignLayout.Top;
    LText.Height := 120;
    LText.WordWrap := True;
    FRows.Add(LText);
    Exit;
  end;
  for LEntry in AEntries do
    AddRow(LEntry);
end;

procedure TfrmList.TabClick(Sender: TObject);
begin
  SelectTab((Sender as TFmxObject).Tag);
end;

procedure TfrmList.RefreshClick(Sender: TObject);
begin
  ShowStatus('');
  LoadCurrent;
end;

procedure TfrmList.RowActionClick(Sender: TObject);
var
  LKey: string;
begin
  LKey := (Sender as TFmxObject).TagString;
  // повторное нажатие, пока идёт действие, не нужно
  (Sender as TText).Text := '…';
  (Sender as TText).HitTest := False;
  if Assigned(FOnRowAction) then
    FOnRowAction(LKey);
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
  LHolder: TLayout;
  LAct: TText;
  LHasAction: Boolean;
begin
  Inc(FRowCount);
  LHasAction := FCanDelete and (AEntry.ActionCaption <> '') and Assigned(FOnRowAction);
  if AEntry.Active then
    LRow := CreateRect(FScroll, clrPanel2, clrAccent, 10)
  else
    LRow := CreateRect(FScroll, clrPanel, clrLine, 10);
  FRows.Add(LRow);
  // Позиция раньше выравнивания и больше позиций уже выровненных строк (те после выравнивания стоят на своих местах, до
  // ROW_HEIGHT_WRAP + отступ на строку): при перечитывании на показанном окне новая строка с малой позицией вставала выше
  // прежних, и список шёл задом наперёд (от ранних чатов к поздним)
  LRow.Position.Y := FRowCount * 1000;
  LRow.Align := TAlignLayout.Top;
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
  // Значки справа выровнены по правому краю строки и сами вычитаются из области колонки: запас под них здесь не нужен
  // (иначе ширина вычитается дважды и название обрезается на трети строки)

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
    if LHasAction then
    begin
      // справа два значка: действие (слева) и удаление
      LHolder := TLayout.Create(LRow);
      LHolder.Parent := LRow;
      LHolder.Align := TAlignLayout.Right;
      LHolder.Width := DELETE_WIDTH * 2;
      LAct := CreateText(LHolder, AEntry.ActionCaption, 18, clrAccent2, TTextAlign.Center);
      LAct.Align := TAlignLayout.Left;
      LAct.Width := DELETE_WIDTH;
      LAct.HitTest := True;
      LAct.Cursor := crHandPoint;
      LAct.TagString := AEntry.Key;
      LAct.OnClick := RowActionClick;
      LDelete := CreateText(LHolder, '✕', 16, clrDanger, TTextAlign.Center);
      LDelete.Align := TAlignLayout.Client;
    end
    else
    begin
      LDelete := CreateText(LRow, '✕', 16, clrDanger, TTextAlign.Center);
      LDelete.Align := TAlignLayout.Right;
      LDelete.Width := DELETE_WIDTH;
    end;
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
  LText: TText;
begin
  LKey := (Sender as TFmxObject).TagString;
  LText := Sender as TText;
  // На вкладках после первой (общие чаты) удаление действует на всех устройствах: нужно второе нажатие
  if (FCurrentTab > 0) and (LText.Tag = 0) then
  begin
    LText.Tag := 1;
    LText.Text := SConfirmDelete;
    Exit;
  end;
  if Assigned(FOnDelete) then
    try
      FOnDelete(LKey);
    except
      on E: Exception do
      begin
        // не удалилось (сеть, сервер): строку не прячем
        LText.Tag := 0;
        LText.Text := '✕';
        ShowStatus(E.Message);
        Exit;
      end;
    end;
  LRow := LText.ParentControl;
  while (LRow <> nil) and not (LRow is TRectangle) do
    LRow := LRow.ParentControl;
  if LRow <> nil then
    LRow.Visible := False;
end;

end.
