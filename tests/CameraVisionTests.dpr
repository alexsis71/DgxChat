program CameraVisionTests;

{$APPTYPE CONSOLE}

uses
  System.SysUtils, System.Classes, System.IOUtils, System.JSON, System.NetEncoding,
  FireDAC.Comp.Client,
  uChatModels in '..\src\model\uChatModels.pas',
  uChatInterfaces in '..\src\interfaces\uChatInterfaces.pas',
  uImageGeneration in '..\src\shared\uImageGeneration.pas',
  uChatExceptions in '..\src\shared\uChatExceptions.pas',
  uChatVision in '..\src\shared\uChatVision.pas',
  uSqliteChatRepository in '..\src\repository\uSqliteChatRepository.pas';

procedure Check(AValue: Boolean; const AName: string);
begin
  if not AValue then
    raise Exception.Create(AName);
end;

procedure ExpectBadImage(const AImage: string);
var
  LRejected: Boolean;
begin
  LRejected := False;
  try
    ValidateChatImage(AImage);
  except
    on E: EChatConfigException do LRejected := True;
  end;
  Check(LRejected, 'Invalid or oversized image must be rejected');
end;

procedure TestJson(const AImage: string);
var
  LMessage: TChatMessage;
  LContent: TJSONValue;
  LBody: TJSONObject;
  LMessages: TJSONArray;
  LItem: TJSONObject;
begin
  LMessage := TChatMessage.Create(crUser, 'Describe the two colored shapes and their positions.');
  LContent := BuildMessageContent(LMessage);
  try
    Check(LContent is TJSONString, 'Text chat must retain string content');
  finally
    LContent.Free;
  end;
  LMessage.ImageBase64 := AImage;
  LContent := BuildMessageContent(LMessage);
  try
    Check(LContent is TJSONArray, 'Photo must produce multimodal content');
    Check(TJSONArray(LContent).Count = 2, 'Exactly text and image parts');
    Check(LContent.GetValue<string>('[0].text') = LMessage.Content, 'Prompt preserved');
    Check(LContent.GetValue<string>('[1].image_url.url') = 'data:image/jpeg;base64,' + AImage,
      'JPEG bytes preserved without line breaks or double encoding');
  finally
    LContent.Free;
  end;
  // Optional live probe consumes this actual production serializer output.
  LBody := TJSONObject.Create;
  try
    LBody.AddPair('model', 'qwen3.8-flash-next');
    LBody.AddPair('max_tokens', TJSONNumber.Create(160));
    LBody.AddPair('stream', TJSONBool.Create(True));
    LBody.AddPair('chat_template_kwargs', TJSONObject.Create.AddPair('enable_thinking', TJSONBool.Create(False)));
    LMessages := TJSONArray.Create;
    LBody.AddPair('messages', LMessages);
    LItem := TJSONObject.Create;
    LMessages.AddElement(LItem);
    LItem.AddPair('role', 'user');
    LItem.AddPair('content', BuildMessageContent(LMessage));
    TFile.WriteAllText(TPath.Combine(ExtractFilePath(ParamStr(0)), 'vision-payload.json'), LBody.ToJSON, TEncoding.UTF8);
  finally
    LBody.Free;
  end;
  ExpectBadImage('not an image');
  ExpectBadImage(TNetEncoding.Base64String.EncodeBytesToString(TEncoding.UTF8.GetBytes('plain text')));
  ExpectBadImage(StringOfChar('A', MAX_PHOTO_BASE64 + 1));
  WriteLn('PASS: serialization, text compatibility, invalid and oversized inputs');
end;

procedure TestRepository(const AImage: string; ALegacy: Boolean; AVersion: Integer = 0);
var
  LDatabase: string;
  LConnection: TFDConnection;
  LRepository: IChatRepository;
  LId: Int64;
  LMessages: TArray<TChatMessage>;
  LMessage: TChatMessage;
  LRejected: Boolean;
begin
  LDatabase := TPath.GetTempFileName;
  TFile.Delete(LDatabase);
  try
    if ALegacy then
    begin
      LConnection := TFDConnection.Create(nil);
      try
        LConnection.LoginPrompt := False;
        LConnection.DriverName := 'SQLite';
        LConnection.Params.Values['Database'] := LDatabase;
        LConnection.Connected := True;
        LConnection.ExecSQL('PRAGMA foreign_keys = ON');
        LConnection.ExecSQL('CREATE TABLE conversations (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL)');
        if AVersion = 1 then
          LConnection.ExecSQL('CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE, role INTEGER NOT NULL, content TEXT NOT NULL, created_at INTEGER NOT NULL)')
        else
          LConnection.ExecSQL('CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id INTEGER NOT NULL, role INTEGER NOT NULL, content TEXT NOT NULL, created_at INTEGER NOT NULL)');
        LConnection.ExecSQL('INSERT INTO conversations VALUES (1, ''legacy'', 1, 1)');
        LConnection.ExecSQL('INSERT INTO messages VALUES (1, 1, 1, ''old question'', 1)');
        if AVersion = 0 then
          LConnection.ExecSQL('INSERT INTO messages VALUES (2, 999, 1, ''orphan'', 1)');
        if AVersion = 1 then
          LConnection.ExecSQL('PRAGMA user_version = 1');
      finally
        LConnection.Free;
      end;
    end;
    LRepository := TSqliteChatRepository.Create(LDatabase);
    if ALegacy then
    begin
      LMessages := LRepository.LoadMessages(1);
      Check((Length(LMessages) = 1) and (LMessages[0].Content = 'old question'), 'Legacy text survives migration');
      Check(LMessages[0].ImageBase64 = '', 'Legacy text has no invented image');
      Check(Length(LRepository.LoadMessages(999)) = 0, 'v0 orphan cleaned');
    end;
    LId := LRepository.CreateConversation('photo test');
    LMessage := TChatMessage.Create(crUser, 'What is in the photo?');
    LMessage.ImageBase64 := AImage;
    LRepository.AddMessage(LId, LMessage);
    LRepository := nil;
    // Reopen exercises migration idempotence and retry payload after application restart.
    LRepository := TSqliteChatRepository.Create(LDatabase);
    LMessages := LRepository.LoadMessages(LId);
    Check(Length(LMessages) = 1, 'Exactly one user message after reopen');
    Check(LMessages[0].ImageBase64 = AImage, 'Photo survives reopen unchanged');
    LRepository.DeleteConversation(LId);
    Check(Length(LRepository.LoadMessages(LId)) = 0, 'Deleting conversation deletes photo');
    LRejected := False;
    try
      LRepository.AddMessage(LId, LMessage);
    except
      on E: Exception do LRejected := True;
    end;
    Check(LRejected, 'Foreign key rejects a photo for a deleted conversation');
    LId := LRepository.CreateConversation('after rollback');
    LRepository.AddMessage(LId, LMessage);
    Check(Length(LRepository.LoadMessages(LId)) = 1, 'Connection usable after rollback');
    LRepository := nil;
  finally
    LRepository := nil;
    if TFile.Exists(LDatabase) then TFile.Delete(LDatabase);
  end;
  WriteLn('PASS: SQLite persistence, deletion and migration; legacy=', ALegacy);
end;

var
  LFixture, LImage: string;
begin
  try
    if ParamCount > 0 then LFixture := ParamStr(1)
    else LFixture := TPath.Combine(ExtractFilePath(ParamStr(0)), 'fixtures\vision-shapes.jpg');
    LImage := TNetEncoding.Base64String.EncodeBytesToString(TFile.ReadAllBytes(LFixture));
    TestJson(LImage);
    TestRepository(LImage, False);
    TestRepository(LImage, True);
    TestRepository(LImage, True, 1);
    WriteLn('ALL PASSED');
  except
    on E: Exception do
    begin
      WriteLn(E.ClassName + ': ' + E.Message);
      ExitCode := 1;
    end;
  end;
end.
