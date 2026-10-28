program CameraVisionTests;

{$APPTYPE CONSOLE}

uses
  System.SysUtils, System.Classes, System.IOUtils, System.JSON, System.NetEncoding,
  System.Net.HttpClient,
  FireDAC.Comp.Client,
  uChatModels in '..\src\model\uChatModels.pas',
  uChatInterfaces in '..\src\interfaces\uChatInterfaces.pas',
  uImageGeneration in '..\src\shared\uImageGeneration.pas',
  uChatExceptions in '..\src\shared\uChatExceptions.pas',
  uChatVision in '..\src\shared\uChatVision.pas',
  uHttpRetry in '..\src\shared\uHttpRetry.pas',
  uImageHeader in '..\src\shared\uImageHeader.pas',
  uTransferCodec in '..\src\shared\uTransferCodec.pas',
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
  // Несколько изображений сообщения хранятся в одном поле через перевод строки и уходят отдельными частями image_url
  LMessage.ImageBase64 := AImage + #10 + AImage;
  Check(ImageCount(LMessage.ImageBase64) = 2, 'Two images in one field');
  Check(FirstImage(LMessage.ImageBase64) = AImage, 'First image of two');
  LContent := BuildMessageContent(LMessage);
  try
    Check(TJSONArray(LContent).Count = 3, 'Text and two image parts');
    Check(LContent.GetValue<string>('[2].image_url.url') = 'data:image/jpeg;base64,' + AImage, 'Second image part');
  finally
    LContent.Free;
  end;
  LMessage.ImageBase64 := AImage;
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
    LRepository.RenameConversation(LId, 'Новое название');
    Check((Length(LRepository.ListConversations) > 0) and (LRepository.ListConversations[0].Title = 'Новое название'),
      'Conversation rename is stored');
    Check(LRepository.ConversationKey(LId).StartsWith(IntToStr(LId) + '-') and not LRepository.ConversationKey(LId).EndsWith('-0'),
      'Conversation key carries creation time');
    Check(LRepository.MessageCount(LId) = 1, 'Message count of the conversation');
    Check(not IsSharedConversation(LId) and IsSharedConversation(SHARED_ID_BASE + 5), 'Shared conversation ids are offset');
    LRepository := nil;
  finally
    LRepository := nil;
    if TFile.Exists(LDatabase) then TFile.Delete(LDatabase);
  end;
  WriteLn('PASS: SQLite persistence, deletion and migration; legacy=', ALegacy);
end;

procedure TestTransferCodec;
var
  LData, LPacked, LBack: TBytes;
  LText: string;
  LIndex: Integer;
begin
  Check(Sha256Hex(TEncoding.UTF8.GetBytes('abc')) = 'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad',
    'SHA-256 of abc');
  Check(Sha256Hex(nil) = 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855', 'SHA-256 of empty data');

  // текст сжимается в разы и разворачивается без потерь (в том числе кириллица)
  LText := '';
  for LIndex := 1 to 2000 do
    LText := LText + 'строка,значение,' + IntToStr(LIndex) + #10;
  LData := TEncoding.UTF8.GetBytes(LText);
  LPacked := DeflateBytes(LData);
  Check(Length(LPacked) < Length(LData) div 4, 'Text data shrinks at least fourfold');
  LBack := InflateBytes(LPacked);
  Check((Length(LBack) = Length(LData)) and (Sha256Hex(LBack) = Sha256Hex(LData)), 'Deflate and inflate round trip');

  Check(IsCompressibleName('data.CSV') and IsCompressibleName('notes.txt') and IsCompressibleName('a.json'),
    'Text files are compressed');
  Check(not IsCompressibleName('table.xlsx') and not IsCompressibleName('doc.pdf') and not IsCompressibleName('photo.jpg') and
    not IsCompressibleName('archive.zip') and not IsCompressibleName('noextension'), 'Already compressed files are not');
  WriteLn('PASS: transfer codec (sha256, deflate, names)');
end;

procedure TestImageHeader;

  function Png(AWidth, AHeight: Integer): TBytes;
  var
    LIndex: Integer;
  begin
    SetLength(Result, 64);
    Result[0] := $89; Result[1] := $50; Result[2] := $4E; Result[3] := $47;
    Result[12] := $49; Result[13] := $48; Result[14] := $44; Result[15] := $52;
    for LIndex := 0 to 3 do
    begin
      Result[16 + LIndex] := (AWidth shr ((3 - LIndex) * 8)) and $FF;
      Result[20 + LIndex] := (AHeight shr ((3 - LIndex) * 8)) and $FF;
    end;
  end;

var
  LBytes: TBytes;
  LWidth, LHeight, LBits: Integer;
  LRejected: Boolean;
begin
  Check(TryReadImageSize(Png(640, 480), LWidth, LHeight) and (LWidth = 640) and (LHeight = 480), 'PNG size from the header');

  // JPEG: SOI, затем сегмент SOF0 (высота 300, ширина 500)
  SetLength(LBytes, 64);
  LBytes[0] := $FF; LBytes[1] := $D8;
  LBytes[2] := $FF; LBytes[3] := $C0; LBytes[4] := 0; LBytes[5] := 17; LBytes[6] := 8;
  LBytes[7] := 300 shr 8; LBytes[8] := 300 and $FF; LBytes[9] := 500 shr 8; LBytes[10] := 500 and $FF;
  Check(TryReadImageSize(LBytes, LWidth, LHeight) and (LWidth = 500) and (LHeight = 300), 'JPEG size from SOF0');

  // GIF: ширина 320, высота 200 little-endian
  SetLength(LBytes, 64);
  LBytes[0] := $47; LBytes[1] := $49; LBytes[2] := $46; LBytes[3] := $38;
  LBytes[6] := 320 and $FF; LBytes[7] := 320 shr 8; LBytes[8] := 200; LBytes[9] := 0;
  Check(TryReadImageSize(LBytes, LWidth, LHeight) and (LWidth = 320) and (LHeight = 200), 'GIF size');

  Check(not TryReadImageSize(TEncoding.UTF8.GetBytes('<html>this is not an image at all, just text....</html>'), LWidth, LHeight),
    'Unknown format is not recognized');

  // обычная картинка проходит; 10000×10000 (вес файла ~100 КБ, в памяти ~380 МБ) и неизвестный формат отклоняются
  EnsureDecodable(Png(4000, 4000));
  LRejected := False;
  try
    EnsureDecodable(Png(10000, 10000));
  except
    on Exception do LRejected := True;
  end;
  Check(LRejected, 'A huge bitmap is rejected before decoding');
  LRejected := False;
  try
    EnsureDecodable(TEncoding.UTF8.GetBytes('plain text that is long enough to pass the length check...'));
  except
    on Exception do LRejected := True;
  end;
  Check(LRejected, 'Unknown data is rejected');

  // WebP lossless (VP8L) 4000×5000: 28 бит размеров, высота не должна обрезаться до 14+ бит
  SetLength(LBytes, 64);
  LBytes[0] := $52; LBytes[1] := $49; LBytes[2] := $46; LBytes[3] := $46;
  LBytes[8] := $57; LBytes[9] := $45; LBytes[10] := $42; LBytes[11] := $50;
  LBytes[12] := $56; LBytes[13] := $50; LBytes[14] := $38; LBytes[15] := $4C;
  LBytes[20] := $2F;
  LBits := (3999) or (4999 shl 14);
  LBytes[21] := LBits and $FF; LBytes[22] := (LBits shr 8) and $FF;
  LBytes[23] := (LBits shr 16) and $FF; LBytes[24] := (LBits shr 24) and $FF;
  Check(TryReadImageSize(LBytes, LWidth, LHeight) and (LWidth = 4000) and (LHeight = 5000), 'Lossless WebP full height');
  LRejected := False;
  try
    EnsureDecodable(LBytes);
  except
    on Exception do LRejected := True;
  end;
  Check(LRejected, 'A 20 megapixel lossless WebP is rejected');
  WriteLn('PASS: image size from headers');
end;

procedure TestRetry;
var
  LCalls: Integer;
  LFailed: Boolean;
  LNotCancelled, LCancelled: TFunc<Boolean>;
  LNoBytes, LSomeBytes: TFunc<Int64>;
begin
  LNotCancelled := function: Boolean begin Result := False; end;
  LCancelled := function: Boolean begin Result := True; end;
  LNoBytes := function: Int64 begin Result := 0; end;
  LSomeBytes := function: Int64 begin Result := 10; end;

  // правила
  Check(ShouldRetryEarly(1, 100, 0, False), 'Fast failure without data is retried');
  Check(not ShouldRetryEarly(2, 100, 0, False), 'Only one retry');
  Check(not ShouldRetryEarly(1, RETRY_EARLY_MS, 0, False), 'A slow failure is not retried');
  Check(not ShouldRetryEarly(1, 100, 1, False), 'A failure after data was received is not retried');
  Check(not ShouldRetryEarly(1, 100, 0, True), 'A cancelled request is not retried');

  // оборвалось один раз: второй вызов проходит
  LCalls := 0;
  HttpWithEarlyRetry(
    function: IHTTPResponse
    begin
      Inc(LCalls);
      if LCalls = 1 then
        raise Exception.Create('connection reset');
      Result := nil;
    end, LNotCancelled, LNoBytes);
  Check(LCalls = 2, 'One failure is retried once');

  // оборвалось всегда: после одной повторной попытки исключение доходит до вызывающего
  LCalls := 0;
  LFailed := False;
  try
    HttpWithEarlyRetry(
      function: IHTTPResponse
      begin
        Inc(LCalls);
        raise Exception.Create('connection reset');
      end, LNotCancelled, nil);
  except
    on E: Exception do
      LFailed := E.Message = 'connection reset';
  end;
  Check(LFailed and (LCalls = 2), 'A persistent failure is raised after one retry');

  // данные уже пошли или запрос отменён: повтора нет
  LCalls := 0;
  LFailed := False;
  try
    HttpWithEarlyRetry(
      function: IHTTPResponse
      begin
        Inc(LCalls);
        raise Exception.Create('reset mid-stream');
      end, LNotCancelled, LSomeBytes);
  except
    on Exception do
      LFailed := True;
  end;
  Check(LFailed and (LCalls = 1), 'No retry once data arrived');

  LCalls := 0;
  LFailed := False;
  try
    HttpWithEarlyRetry(
      function: IHTTPResponse
      begin
        Inc(LCalls);
        raise Exception.Create('cancelled');
      end, LCancelled, LNoBytes);
  except
    on Exception do
      LFailed := True;
  end;
  Check(LFailed and (LCalls = 1), 'No retry after cancel');
  WriteLn('PASS: early retry of dropped connections');
end;

procedure TestFiles;
var
  LDatabase: string;
  LRepository: IChatRepository;
  LId: Int64;
  LFirst, LSecond, LReport, LExtra, LStale: TChatFileRef;
  LIndex: Integer;
  LMessage: TChatMessage;
  LMessages: TArray<TChatMessage>;
  LWorkspace: TArray<TSandboxFile>;
  LSkipped: TArray<string>;
  LV1, LV2, LRep: TBytes;
begin
  LDatabase := TPath.GetTempFileName;
  TFile.Delete(LDatabase);
  try
    LRepository := TSqliteChatRepository.Create(LDatabase);
    LId := LRepository.CreateConversation('files');
    LV1 := TEncoding.UTF8.GetBytes('a,b'#10'1,2'#10);
    LV2 := TEncoding.UTF8.GetBytes('a,b'#10'1,2'#10'3,4'#10);
    LRep := TEncoding.UTF8.GetBytes('report body');

    LFirst := LRepository.AddFile(LId, 'data.csv', LV1);
    Check(LFirst.Size = Length(LV1), 'File ref has the size');
    LMessage := TChatMessage.Create(crUser, 'look at the file');
    LMessage.Files := [LFirst];
    LRepository.AddMessage(LId, LMessage);

    // файл без сообщения (оборванный запрос) в рабочий каталог не попадает
    LRepository.AddFile(LId, 'lost.txt', TEncoding.UTF8.GetBytes('x'));
    LSecond := LRepository.AddFile(LId, 'data.csv', LV2);
    LReport := LRepository.AddFile(LId, 'report.txt', LRep);
    LMessage := TChatMessage.Create(crAssistant, 'done');
    LMessage.Files := [LSecond, LReport];
    LRepository.AddMessage(LId, LMessage);

    LRepository := nil;
    LRepository := TSqliteChatRepository.Create(LDatabase);
    LMessages := LRepository.LoadMessages(LId);
    Check((Length(LMessages) = 2) and (Length(LMessages[0].Files) = 1) and (Length(LMessages[1].Files) = 2),
      'Message files survive reopen');
    Check((LMessages[0].Files[0].Id = LFirst.Id) and (LMessages[1].Files[1].Name = 'report.txt'), 'File refs are intact');
    Check(Length(LRepository.LoadFileData(LFirst.Id)) = Length(LV1), 'File content is stored and returned');

    LWorkspace := LRepository.LoadWorkspace(LId, 1024 * 1024, 8, LSkipped);
    Check((Length(LWorkspace) = 2) and (Length(LSkipped) = 0), 'Workspace has latest versions only');
    Check((LWorkspace[0].Name = 'data.csv') and (Length(LWorkspace[0].Data) = Length(LV2)), 'Workspace has the newest data.csv');
    // лимит: самые новые файлы остаются, остальные уходят в список пропущенных
    LWorkspace := LRepository.LoadWorkspace(LId, Length(LRep), 8, LSkipped);
    Check((Length(LWorkspace) = 1) and (LWorkspace[0].Name = 'report.txt') and (Length(LSkipped) = 1),
      'Workspace respects the size limit');

    // правка вопроса и удаление ответа возвращают прежнюю версию файла
    LRepository.UpdateLastUserMessage(LId, 'edited question');
    LRepository.DeleteLastMessages(LId, 1);
    LMessages := LRepository.LoadMessages(LId);
    Check((Length(LMessages) = 1) and (LMessages[0].Content = 'edited question'), 'Edit and trim of the last messages');
    Check(Length(LRepository.LoadFileData(LSecond.Id)) = 0, 'Files of a deleted message are deleted');
    LWorkspace := LRepository.LoadWorkspace(LId, 1024 * 1024, 8, LSkipped);
    Check((Length(LWorkspace) = 1) and (Length(LWorkspace[0].Data) = Length(LV1)), 'Older version is back after trim');

    // накопление: после 9 файлов песочница не должна получать больше 8, а лишний уходит в список пропущенных (и после переоткрытия)
    for LIndex := 1 to 8 do
    begin
      LExtra := LRepository.AddFile(LId, Format('f%d.txt', [LIndex]), LRep);
      LMessage := TChatMessage.Create(crAssistant, 'file ' + IntToStr(LIndex));
      LMessage.Files := [LExtra];
      LRepository.AddMessage(LId, LMessage);
    end;
    LRepository := nil;
    LRepository := TSqliteChatRepository.Create(LDatabase);
    LWorkspace := LRepository.LoadWorkspace(LId, 1024 * 1024, 8, LSkipped);
    Check((Length(LWorkspace) = 8) and (Length(LSkipped) = 1), 'Nine files: the newest eight are loaded, one is reported');
    Check(LWorkspace[7].Name = 'f8.txt', 'The newest file is kept');

    // вытесненная версия и остатки неудачных сохранений удаляются, привязанные файлы остаются
    LStale := LRepository.AddFile(LId, 'report.csv', LRep);
    LRepository.DeleteUnlinkedFile(LStale.Id);
    Check(Length(LRepository.LoadFileData(LStale.Id)) = 0, 'A superseded unlinked file is deleted');
    LRepository.DeleteUnlinkedFile(LFirst.Id);
    Check(Length(LRepository.LoadFileData(LFirst.Id)) = Length(LV1), 'A linked file is not deleted as unlinked');
    LStale := LRepository.AddFile(LId, 'lost.csv', LRep);
    LRepository.DeleteUnlinkedFiles(LId);
    Check(Length(LRepository.LoadFileData(LStale.Id)) = 0, 'Unlinked leftovers are deleted');
    Check(Length(LRepository.LoadFileData(LFirst.Id)) = Length(LV1), 'Linked files survive the cleanup');

    // исходный образец для правки хранится рядом с уменьшенным фото
    LMessage := TChatMessage.Create(crUser, '/image blue');
    LMessage.ImageBase64 := 'JPEGDATA';
    LMessage.RefBase64 := 'PNGORIGINAL';
    LRepository.AddMessage(LId, LMessage);
    LMessages := LRepository.LoadMessages(LId);
    Check((LMessages[High(LMessages)].RefBase64 = 'PNGORIGINAL') and (LMessages[High(LMessages)].ImageBase64 = 'JPEGDATA'),
      'Reference image is stored separately from the vision photo');

    LRepository.DeleteConversation(LId);
    Check(Length(LRepository.LoadFileData(LFirst.Id)) = 0, 'Deleting the conversation deletes its files');
    LRepository := nil;
  finally
    LRepository := nil;
    if TFile.Exists(LDatabase) then TFile.Delete(LDatabase);
  end;
  WriteLn('PASS: conversation files, workspace, trim and edit');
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
    TestFiles;
    TestRetry;
    TestImageHeader;
    TestTransferCodec;
    WriteLn('ALL PASSED');
  except
    on E: Exception do
    begin
      WriteLn(E.ClassName + ': ' + E.Message);
      ExitCode := 1;
    end;
  end;
end.
