unit uFileExport;

interface

uses
  System.SysUtils,
  FMX.Controls;

/// <summary>Отдаёт файл пользователю: на телефоне — системное меню «Поделиться», на ПК — диалог «Сохранить».
/// Передаются исходные байты без преобразований.</summary>
procedure ExportFile(AAnchor: TControl; const ABytes: TBytes; const AFileName, AFilter: string);

implementation

uses
  System.Classes,
  System.IOUtils,
  System.UITypes,
  FMX.Dialogs,
  FMX.MediaLibrary,
  FMX.Platform;

procedure ExportFile(AAnchor: TControl; const ABytes: TBytes; const AFileName, AFilter: string);
{$IF DEFINED(ANDROID) OR DEFINED(IOS)}
var
  LSharing: IFMXShareSheetActionsService;
  LStream: TBytesStream;
begin
  if TPlatformServices.Current.SupportsPlatformService(IFMXShareSheetActionsService, LSharing) then
  begin
    LStream := TBytesStream.Create(ABytes);
    try
      LSharing.Share(AAnchor, '', TArray<TStream>.Create(LStream),
        TArray<string>.Create(TPath.GetExtension(AFileName)));
    finally
      LStream.Free;
    end;
  end
  else
    ShowMessage('Обмен файлами недоступен на этом устройстве.');
end;
{$ELSE}
var
  LDialog: TSaveDialog;
begin
  LDialog := TSaveDialog.Create(nil);
  try
    LDialog.FileName := AFileName;
    LDialog.DefaultExt := Copy(TPath.GetExtension(AFileName), 2, MaxInt);
    LDialog.Filter := AFilter;
    LDialog.Options := [TOpenOption.ofOverwritePrompt];
    if LDialog.Execute then
      TFile.WriteAllBytes(LDialog.FileName, ABytes);
  finally
    LDialog.Free;
  end;
end;
{$ENDIF}

end.
