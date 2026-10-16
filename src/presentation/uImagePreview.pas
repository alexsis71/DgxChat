unit uImagePreview;

interface

uses System.Classes, System.SysUtils, FMX.Forms, FMX.Objects;

type
  TfrmImagePreview = class(TForm)
  private
    FBase64: string;
    FImage: TImage;
    procedure BackClick(Sender: TObject);
    procedure ExportClick(Sender: TObject);
  public
    constructor CreateImage(AOwner: TComponent; const ABase64: string);
  end;

implementation

uses System.Types, System.UITypes, System.NetEncoding, System.IOUtils,
  FMX.Types, FMX.Controls, FMX.Graphics, FMX.Layouts, FMX.Dialogs, FMX.Platform,
  FMX.MediaLibrary, uChatUi;

constructor TfrmImagePreview.CreateImage(AOwner: TComponent; const ABase64: string);
var Top: TLayout; Button: TRectangle; Stream: TBytesStream;
begin
  inherited CreateNew(AOwner);
  FBase64 := ABase64;
  ApplyDarkForm(Self);
  Top := TLayout.Create(Self);
  Top.Parent := Self;
  Top.Align := TAlignLayout.Top;
  Top.Height := 52;
  Button := CreateButton(Top, 'Назад', clrPanel2, clrAccent2, BackClick);
  Button.Align := TAlignLayout.Left;
  Button.Width := 100;
  {$IF DEFINED(ANDROID) OR DEFINED(IOS)}
  Button := CreateButton(Top, 'Поделиться', clrPanel2, clrAccent2, ExportClick);
  {$ELSE}
  Button := CreateButton(Top, 'Сохранить', clrPanel2, clrAccent2, ExportClick);
  {$ENDIF}
  Button.Align := TAlignLayout.Right;
  Button.Width := 130;
  FImage := TImage.Create(Self);
  FImage.Parent := Self;
  FImage.Align := TAlignLayout.Client;
  FImage.WrapMode := TImageWrapMode.Fit;
  Stream := TBytesStream.Create(TNetEncoding.Base64String.DecodeStringToBytes(FBase64));
  try FImage.Bitmap.LoadFromStream(Stream);
  finally Stream.Free; end;
end;

procedure TfrmImagePreview.BackClick(Sender: TObject);
begin
  ModalResult := mrOk;
end;

procedure TfrmImagePreview.ExportClick(Sender: TObject);
var
  Bytes: TBytes;
  Extension: string;
  {$IF DEFINED(ANDROID) OR DEFINED(IOS)}
  Sharing: IFMXShareSheetActionsService;
  Stream: TBytesStream;
  {$ELSE}
  Dialog: TSaveDialog;
  {$ENDIF}
begin
  try
    Bytes := TNetEncoding.Base64String.DecodeStringToBytes(FBase64);
    if (Length(Bytes) > 0) and (Bytes[0] = 137) then Extension := '.png'
    else Extension := '.jpg';
    {$IF DEFINED(ANDROID) OR DEFINED(IOS)}
    if TPlatformServices.Current.SupportsPlatformService(IFMXShareSheetActionsService, Sharing) then
    begin
      // Share original encoded bytes: no JPEG conversion, PNG transparency survives.
      Stream := TBytesStream.Create(Bytes);
      try Sharing.Share(FImage, '', TArray<TStream>.Create(Stream), TArray<string>.Create(Extension));
      finally Stream.Free; end;
    end
    else ShowMessage('Обмен файлами недоступен на этом устройстве.');
    {$ELSE}
    Dialog := TSaveDialog.Create(Self);
    try
      Dialog.FileName := 'DgxChat' + Extension;
      Dialog.DefaultExt := Copy(Extension, 2, MaxInt);
      Dialog.Filter := 'Изображение|*' + Extension;
      Dialog.Options := [TOpenOption.ofOverwritePrompt];
      if Dialog.Execute then TFile.WriteAllBytes(Dialog.FileName, Bytes);
    finally Dialog.Free; end;
    {$ENDIF}
  except
    on E: Exception do ShowMessage('Не удалось сохранить изображение: ' + E.Message);
  end;
end;

end.
