unit uFilePicker;

interface

uses
  System.SysUtils;

type
  TPickedFileProc = reference to procedure(const AName: string; const ABytes: TBytes);
  TPickErrorProc = reference to procedure(const AMessage: string);

/// <summary>Выбор файла: на Android — системный выбор документа (Storage Access Framework, разрешения не нужны),
/// на Windows — диалог открытия. Ровно один из колбэков вызывается в главном потоке.
/// AMime — тип для Android ('application/pdf', '*/*'), AFilter — фильтр диалога Windows ('PDF|*.pdf').</summary>
procedure PickFile(AMaxBytes: Integer; const AMime, AFilter: string; const AOnPicked: TPickedFileProc;
  const AOnCancel: TProc; const AOnError: TPickErrorProc);
/// <summary>Выбор PDF: то же, что PickFile для документов PDF.</summary>
procedure PickPdf(AMaxBytes: Integer; const AOnPicked: TPickedFileProc; const AOnCancel: TProc;
  const AOnError: TPickErrorProc);

implementation

uses
  {$IF DEFINED(ANDROID)}
  System.Classes,
  System.Messaging,
  Androidapi.Helpers,
  Androidapi.JNIBridge,
  Androidapi.JNI.App,
  Androidapi.JNI.GraphicsContentViewText,
  Androidapi.JNI.JavaTypes,
  Androidapi.JNI.Net,
  FMX.Platform.Android;
  {$ELSE}
  System.IOUtils,
  FMX.Dialogs;
  {$ENDIF}

{$IF DEFINED(ANDROID)}
const
  REQUEST_PICK_PDF = 7421;

type
  TAndroidPicker = class
  private
    FSubscription: Integer;
    FActive: Boolean;
    FMaxBytes: Integer;
    FOnPicked: TPickedFileProc;
    FOnCancel: TProc;
    FOnError: TPickErrorProc;
    procedure HandleResult(const ASender: TObject; const AMessage: TMessage);
    procedure ReadUri(const AUri: Jnet_Uri);
  public
    constructor Create;
    destructor Destroy; override;
    procedure Start(AMaxBytes: Integer; const AMime: string; const AOnPicked: TPickedFileProc;
      const AOnCancel: TProc; const AOnError: TPickErrorProc);
  end;

var
  GPicker: TAndroidPicker;

constructor TAndroidPicker.Create;
begin
  inherited Create;
  FSubscription := TMessageManager.DefaultManager.SubscribeToMessage(TMessageResultNotification, HandleResult);
end;

destructor TAndroidPicker.Destroy;
begin
  TMessageManager.DefaultManager.Unsubscribe(TMessageResultNotification, FSubscription);
  inherited;
end;

procedure TAndroidPicker.Start(AMaxBytes: Integer; const AMime: string; const AOnPicked: TPickedFileProc;
  const AOnCancel: TProc; const AOnError: TPickErrorProc);
var
  LIntent: JIntent;
begin
  FMaxBytes := AMaxBytes;
  FOnPicked := AOnPicked;
  FOnCancel := AOnCancel;
  FOnError := AOnError;
  FActive := True;
  LIntent := TJIntent.JavaClass.init(TJIntent.JavaClass.ACTION_OPEN_DOCUMENT);
  LIntent.addCategory(TJIntent.JavaClass.CATEGORY_OPENABLE);
  LIntent.setType(StringToJString(AMime));
  TAndroidHelper.Activity.startActivityForResult(LIntent, REQUEST_PICK_PDF);
end;

procedure TAndroidPicker.HandleResult(const ASender: TObject; const AMessage: TMessage);
var
  LResult: TMessageResultNotification;
begin
  if not (AMessage is TMessageResultNotification) then
    Exit;
  LResult := TMessageResultNotification(AMessage);
  if (LResult.RequestCode <> REQUEST_PICK_PDF) or not FActive then
    Exit;
  FActive := False;
  if (LResult.ResultCode <> TJActivity.JavaClass.RESULT_OK) or (LResult.Value = nil) or
    (LResult.Value.getData = nil) then
  begin
    FOnCancel();
    Exit;
  end;
  try
    ReadUri(LResult.Value.getData);
  except
    on E: Exception do
      FOnError('Не удалось прочитать файл: ' + E.Message);
  end;
end;

procedure TAndroidPicker.ReadUri(const AUri: Jnet_Uri);
var
  LResolver: JContentResolver;
  LCursor: JCursor;
  LInput: JInputStream;
  LBuffer: TJavaArray<Byte>;
  LBytes: TBytesStream;
  LName: string;
  LColumn: Integer;
  LRead: Integer;
begin
  LResolver := TAndroidHelper.Context.getContentResolver;
  LName := 'file';
  LCursor := LResolver.query(AUri, nil, nil, nil, nil);
  if LCursor <> nil then
    try
      if LCursor.moveToFirst then
      begin
        LColumn := LCursor.getColumnIndex(StringToJString('_display_name'));
        if LColumn >= 0 then
          LName := JStringToString(LCursor.getString(LColumn));
      end;
    finally
      LCursor.close;
    end;

  LInput := LResolver.openInputStream(AUri);
  if LInput = nil then
    raise Exception.Create('файл недоступен');
  LBuffer := TJavaArray<Byte>.Create(65536);
  LBytes := TBytesStream.Create;
  try
    try
      repeat
        LRead := LInput.read(LBuffer, 0, LBuffer.Length);
        if LRead > 0 then
        begin
          LBytes.WriteBuffer(LBuffer.Data^, LRead);
          if LBytes.Size > FMaxBytes then
            raise Exception.CreateFmt('файл больше %d МБ', [FMaxBytes div (1024 * 1024)]);
        end;
      until LRead < 0;
    finally
      LInput.close;
    end;
    FOnPicked(LName, Copy(LBytes.Bytes, 0, LBytes.Size));
  finally
    LBytes.Free;
    LBuffer.Free;
  end;
end;
{$ENDIF}

procedure PickFile(AMaxBytes: Integer; const AMime, AFilter: string; const AOnPicked: TPickedFileProc;
  const AOnCancel: TProc; const AOnError: TPickErrorProc);
{$IF DEFINED(ANDROID)}
begin
  if GPicker = nil then
    GPicker := TAndroidPicker.Create;
  GPicker.Start(AMaxBytes, AMime, AOnPicked, AOnCancel, AOnError);
end;
{$ELSE}
var
  LDialog: TOpenDialog;
  LBytes: TBytes;
begin
  LDialog := TOpenDialog.Create(nil);
  try
    LDialog.Filter := AFilter;
    if not LDialog.Execute then
    begin
      AOnCancel();
      Exit;
    end;
    try
      LBytes := TFile.ReadAllBytes(LDialog.FileName);
    except
      on E: Exception do
      begin
        AOnError('Не удалось прочитать файл: ' + E.Message);
        Exit;
      end;
    end;
    if Length(LBytes) > AMaxBytes then
      AOnError(Format('Файл больше %d МБ.', [AMaxBytes div (1024 * 1024)]))
    else
      AOnPicked(TPath.GetFileName(LDialog.FileName), LBytes);
  finally
    LDialog.Free;
  end;
end;
{$ENDIF}

procedure PickPdf(AMaxBytes: Integer; const AOnPicked: TPickedFileProc; const AOnCancel: TProc;
  const AOnError: TPickErrorProc);
begin
  PickFile(AMaxBytes, 'application/pdf', 'PDF|*.pdf', AOnPicked, AOnCancel, AOnError);
end;

{$IF DEFINED(ANDROID)}
initialization

finalization
  GPicker.Free;
{$ENDIF}

end.
