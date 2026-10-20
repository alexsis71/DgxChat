unit uFileExport;

interface

uses
  System.SysUtils,
  FMX.Controls;

/// <summary>Отдаёт файл пользователю с его настоящим именем: на Android — системный диалог «Сохранить как» (имя уже
/// подставлено, место выбирает пользователь), на Windows — диалог «Сохранить», на iOS — меню «Поделиться».
/// Передаются исходные байты без преобразований.</summary>
procedure ExportFile(AAnchor: TControl; const ABytes: TBytes; const AFileName, AFilter: string);

implementation

uses
  System.Classes,
  System.IOUtils,
  System.UITypes,
  FMX.Dialogs,
  {$IF DEFINED(ANDROID)}
  System.Messaging,
  Androidapi.Helpers,
  Androidapi.JNIBridge,
  Androidapi.JNI.App,
  Androidapi.JNI.GraphicsContentViewText,
  Androidapi.JNI.JavaTypes,
  Androidapi.JNI.Net,
  FMX.Platform.Android;
  {$ELSEIF DEFINED(IOS)}
  FMX.MediaLibrary,
  FMX.Platform;
  {$ELSE}
  FMX.Platform;
  {$ENDIF}

{$IF DEFINED(ANDROID)}
const
  REQUEST_SAVE_FILE = 7422;
  WRITE_CHUNK = 65536;

type
  /// <summary>Сохранение файла через системный выбор места (Storage Access Framework, разрешения не нужны).</summary>
  TAndroidSaver = class
  private
    FSubscription: Integer;
    FActive: Boolean;
    FBytes: TBytes;
    procedure HandleResult(const ASender: TObject; const AMessage: TMessage);
    procedure WriteTo(const AUri: Jnet_Uri);
  public
    constructor Create;
    destructor Destroy; override;
    procedure Start(const ABytes: TBytes; const AFileName: string);
  end;

var
  GSaver: TAndroidSaver;

function MimeFor(const AFileName: string): string;
var
  LExt: string;
begin
  LExt := LowerCase(TPath.GetExtension(AFileName));
  if LExt = '.pdf' then Result := 'application/pdf'
  else if LExt = '.xlsx' then Result := 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
  else if LExt = '.docx' then Result := 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
  else if LExt = '.csv' then Result := 'text/csv'
  else if LExt = '.json' then Result := 'application/json'
  else if (LExt = '.txt') or (LExt = '.md') or (LExt = '.py') or (LExt = '.js') or (LExt = '.ts') or
    (LExt = '.sql') or (LExt = '.sh') or (LExt = '.pas') then Result := 'text/plain'
  else if LExt = '.png' then Result := 'image/png'
  else if (LExt = '.jpg') or (LExt = '.jpeg') then Result := 'image/jpeg'
  else Result := 'application/octet-stream';
end;

constructor TAndroidSaver.Create;
begin
  inherited Create;
  FSubscription := TMessageManager.DefaultManager.SubscribeToMessage(TMessageResultNotification, HandleResult);
end;

destructor TAndroidSaver.Destroy;
begin
  TMessageManager.DefaultManager.Unsubscribe(TMessageResultNotification, FSubscription);
  inherited;
end;

procedure TAndroidSaver.Start(const ABytes: TBytes; const AFileName: string);
var
  LIntent: JIntent;
begin
  FBytes := ABytes;
  FActive := True;
  LIntent := TJIntent.JavaClass.init(TJIntent.JavaClass.ACTION_CREATE_DOCUMENT);
  LIntent.addCategory(TJIntent.JavaClass.CATEGORY_OPENABLE);
  LIntent.setType(StringToJString(MimeFor(AFileName)));
  // имя предлагается сразу: пользователь выбирает только место
  LIntent.putExtra(TJIntent.JavaClass.EXTRA_TITLE, StringToJString(AFileName));
  TAndroidHelper.Activity.startActivityForResult(LIntent, REQUEST_SAVE_FILE);
end;

procedure TAndroidSaver.HandleResult(const ASender: TObject; const AMessage: TMessage);
var
  LResult: TMessageResultNotification;
begin
  if not (AMessage is TMessageResultNotification) then
    Exit;
  LResult := TMessageResultNotification(AMessage);
  if (LResult.RequestCode <> REQUEST_SAVE_FILE) or not FActive then
    Exit;
  FActive := False;
  if (LResult.ResultCode <> TJActivity.JavaClass.RESULT_OK) or (LResult.Value = nil) or
    (LResult.Value.getData = nil) then
  begin
    FBytes := nil;
    Exit;
  end;
  try
    WriteTo(LResult.Value.getData);
  except
    on E: Exception do
      ShowMessage('Не удалось сохранить файл: ' + E.Message);
  end;
  FBytes := nil;
end;

procedure TAndroidSaver.WriteTo(const AUri: Jnet_Uri);
var
  LOutput: JOutputStream;
  LBuffer: TJavaArray<Byte>;
  LOffset: Integer;
  LCount: Integer;
begin
  LOutput := TAndroidHelper.Context.getContentResolver.openOutputStream(AUri);
  if LOutput = nil then
    raise Exception.Create('место для записи недоступно');
  LBuffer := TJavaArray<Byte>.Create(WRITE_CHUNK);
  try
    try
      LOffset := 0;
      while LOffset < Length(FBytes) do
      begin
        LCount := Length(FBytes) - LOffset;
        if LCount > WRITE_CHUNK then
          LCount := WRITE_CHUNK;
        Move(FBytes[LOffset], LBuffer.Data^, LCount);
        LOutput.write(LBuffer, 0, LCount);
        Inc(LOffset, LCount);
      end;
      LOutput.flush;
    finally
      LOutput.close;
    end;
  finally
    LBuffer.Free;
  end;
end;
{$ENDIF}

procedure ExportFile(AAnchor: TControl; const ABytes: TBytes; const AFileName, AFilter: string);
{$IF DEFINED(ANDROID)}
begin
  if GSaver = nil then
    GSaver := TAndroidSaver.Create;
  GSaver.Start(ABytes, AFileName);
end;
{$ELSEIF DEFINED(IOS)}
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

{$IF DEFINED(ANDROID)}
initialization

finalization
  GSaver.Free;
{$ENDIF}

end.
