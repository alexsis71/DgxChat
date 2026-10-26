unit uSqliteChatRepository;

interface

uses
  System.SysUtils,
  System.Classes,
  System.IOUtils,
  System.DateUtils,
  System.NetEncoding,
  System.Variants,
  System.Generics.Collections,
  Data.DB,
  FireDAC.Stan.Intf,
  FireDAC.Stan.Option,
  FireDAC.Stan.Error,
  FireDAC.UI.Intf,
  FireDAC.Phys.Intf,
  FireDAC.Stan.Def,
  FireDAC.Stan.Pool,
  FireDAC.Stan.Async,
  FireDAC.Phys,
  FireDAC.Phys.SQLite,
  FireDAC.Phys.SQLiteWrapper.Stat,
  FireDAC.FMXUI.Wait,
  FireDAC.Stan.Param,
  FireDAC.DatS,
  FireDAC.DApt.Intf,
  FireDAC.DApt,
  FireDAC.Comp.DataSet,
  FireDAC.Comp.Client,
  uChatModels,
  uChatInterfaces;

type
  TSqliteChatRepository = class(TInterfacedObject, IChatRepository)
  private
    FConnection: TFDConnection;
    procedure EnsureSchema;
    function NowUnix: Int64;
  public
    constructor Create(const ADatabasePath: string = '');
    destructor Destroy; override;
    function ListConversations: TArray<TConversationInfo>;
    function CreateConversation(const ATitle: string): Int64;
    procedure RenameConversation(AConversationId: Int64; const ATitle: string);
    function ConversationKey(AConversationId: Int64): string;
    function LoadMessages(AConversationId: Int64): TArray<TChatMessage>;
    procedure AddMessage(AConversationId: Int64; const AMessage: TChatMessage);
    procedure DeleteConversation(AConversationId: Int64);
    function AddFile(AConversationId: Int64; const AName: string; const AData: TBytes): TChatFileRef;
    function LoadFileData(AFileId: Int64): TBytes;
    function LoadWorkspace(AConversationId: Int64; AMaxBytes: Int64; AMaxFiles: Integer;
      out ASkipped: TArray<string>): TArray<TSandboxFile>;
    procedure DeleteLastMessages(AConversationId: Int64; ACount: Integer);
    procedure DeleteUnlinkedFile(AFileId: Int64);
    procedure DeleteUnlinkedFiles(AConversationId: Int64);
    procedure UpdateLastUserMessage(AConversationId: Int64; const AContent: string);
    procedure ReplaceLastUserMessage(AConversationId: Int64; const AContent: string; AAfterCount: Integer);
    function MessageCount(AConversationId: Int64): Integer;
  end;

implementation

{ TSqliteChatRepository }

constructor TSqliteChatRepository.Create(const ADatabasePath: string);
begin
  inherited Create;
  FConnection := TFDConnection.Create(nil);
  FConnection.LoginPrompt := False;
  FConnection.DriverName := 'SQLite';
  if ADatabasePath = '' then
    FConnection.Params.Values['Database'] := TPath.Combine(TPath.GetHomePath, 'dgxchat.db')
  else
    FConnection.Params.Values['Database'] := ADatabasePath;
  FConnection.Connected := True;
  FConnection.ExecSQL('PRAGMA foreign_keys = ON');
  EnsureSchema;
end;

destructor TSqliteChatRepository.Destroy;
begin
  FConnection.Free;
  inherited;
end;

procedure TSqliteChatRepository.EnsureSchema;
var
  LVersion: Integer;
begin
  FConnection.ExecSQL(
    'CREATE TABLE IF NOT EXISTS conversations (' +
    'id INTEGER PRIMARY KEY AUTOINCREMENT, ' +
    'title TEXT NOT NULL, ' +
    'created_at INTEGER NOT NULL, ' +
    'updated_at INTEGER NOT NULL)');
  FConnection.ExecSQL(
    'CREATE TABLE IF NOT EXISTS messages (' +
    'id INTEGER PRIMARY KEY AUTOINCREMENT, ' +
    'conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE, ' +
    'role INTEGER NOT NULL, ' +
    'content TEXT NOT NULL, ' +
    'created_at INTEGER NOT NULL)');

  // v1: первая версия таблицы messages была без внешнего ключа — пересобираем, отбросив сирот.
  LVersion := FConnection.ExecSQLScalar('PRAGMA user_version');
  if LVersion < 1 then
  begin
    FConnection.StartTransaction;
    try
      FConnection.ExecSQL('DROP TABLE IF EXISTS messages_v1');
      FConnection.ExecSQL(
        'CREATE TABLE messages_v1 (' +
        'id INTEGER PRIMARY KEY AUTOINCREMENT, ' +
        'conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE, ' +
        'role INTEGER NOT NULL, ' +
        'content TEXT NOT NULL, ' +
        'created_at INTEGER NOT NULL)');
      FConnection.ExecSQL(
        'INSERT INTO messages_v1 (id, conversation_id, role, content, created_at) ' +
        'SELECT id, conversation_id, role, content, created_at FROM messages ' +
        'WHERE conversation_id IN (SELECT id FROM conversations)');
      FConnection.ExecSQL('DROP TABLE messages');
      FConnection.ExecSQL('ALTER TABLE messages_v1 RENAME TO messages');
      FConnection.Commit;
    except
      FConnection.Rollback;
      raise;
    end;
    FConnection.ExecSQL('PRAGMA user_version = 1');
  end;

  // v2: фото хранится с сообщением; старые текстовые диалоги сохраняются без изменений.
  if LVersion < 2 then
  begin
    FConnection.StartTransaction;
    try
      FConnection.ExecSQL('ALTER TABLE messages ADD COLUMN image_base64 TEXT NOT NULL DEFAULT ' + QuotedStr(''));
      FConnection.ExecSQL('PRAGMA user_version = 2');
      FConnection.Commit;
    except
      FConnection.Rollback;
      raise;
    end;
  end;

  // v3: вложенный PDF пользователя (имя и текст) и PDF, созданный ассистентом (имя и base64).
  if LVersion < 3 then
  begin
    FConnection.StartTransaction;
    try
      FConnection.ExecSQL('ALTER TABLE messages ADD COLUMN doc_name TEXT NOT NULL DEFAULT ' + QuotedStr(''));
      FConnection.ExecSQL('ALTER TABLE messages ADD COLUMN doc_text TEXT NOT NULL DEFAULT ' + QuotedStr(''));
      FConnection.ExecSQL('ALTER TABLE messages ADD COLUMN file_name TEXT NOT NULL DEFAULT ' + QuotedStr(''));
      FConnection.ExecSQL('ALTER TABLE messages ADD COLUMN file_base64 TEXT NOT NULL DEFAULT ' + QuotedStr(''));
      FConnection.ExecSQL('PRAGMA user_version = 3');
      FConnection.Commit;
    except
      FConnection.Rollback;
      raise;
    end;
  end;

  // v4: файлы диалога (вложения пользователя и результаты кода). message_id пуст, пока файл не привязан к сохранённому
  // сообщению; такие файлы в рабочий каталог не попадают. Удаление сообщения удаляет и его файлы.
  if LVersion < 4 then
  begin
    FConnection.StartTransaction;
    try
      FConnection.ExecSQL('ALTER TABLE messages ADD COLUMN files_json TEXT NOT NULL DEFAULT ' + QuotedStr(''));
      FConnection.ExecSQL(
        'CREATE TABLE IF NOT EXISTS files (' +
        'id INTEGER PRIMARY KEY AUTOINCREMENT, ' +
        'conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE, ' +
        'message_id INTEGER REFERENCES messages(id) ON DELETE CASCADE, ' +
        'name TEXT NOT NULL, ' +
        'size INTEGER NOT NULL, ' +
        'data_base64 TEXT NOT NULL, ' +
        'created_at INTEGER NOT NULL)');
      FConnection.ExecSQL('PRAGMA user_version = 4');
      FConnection.Commit;
    except
      FConnection.Rollback;
      raise;
    end;
  end;

  // v5: образец для правки картинки в исходном виде (PNG с прозрачностью, полный размер); для vision остаётся image_base64
  if LVersion < 5 then
  begin
    FConnection.StartTransaction;
    try
      FConnection.ExecSQL('ALTER TABLE messages ADD COLUMN ref_base64 TEXT NOT NULL DEFAULT ' + QuotedStr(''));
      FConnection.ExecSQL('PRAGMA user_version = 5');
      FConnection.Commit;
    except
      FConnection.Rollback;
      raise;
    end;
  end;

  FConnection.ExecSQL(
    'CREATE INDEX IF NOT EXISTS ix_messages_conversation ON messages (conversation_id)');
  FConnection.ExecSQL(
    'CREATE INDEX IF NOT EXISTS ix_files_conversation ON files (conversation_id)');
  FConnection.ExecSQL(
    'CREATE INDEX IF NOT EXISTS ix_files_message ON files (message_id)');
end;

function TSqliteChatRepository.NowUnix: Int64;
begin
  Result := DateTimeToUnix(Now, False);
end;

function TSqliteChatRepository.ListConversations: TArray<TConversationInfo>;
var
  LQuery: TFDQuery;
  LList: TList<TConversationInfo>;
  LInfo: TConversationInfo;
begin
  LList := TList<TConversationInfo>.Create;
  LQuery := TFDQuery.Create(nil);
  try
    LQuery.Connection := FConnection;
    LQuery.SQL.Text := 'SELECT id, title, updated_at FROM conversations ORDER BY updated_at DESC, id DESC';
    LQuery.Open;
    while not LQuery.Eof do
    begin
      LInfo.Id := LQuery.FieldByName('id').AsLargeInt;
      LInfo.Title := LQuery.FieldByName('title').AsString;
      LInfo.UpdatedAt := UnixToDateTime(LQuery.FieldByName('updated_at').AsLargeInt, False);
      LList.Add(LInfo);
      LQuery.Next;
    end;
    Result := LList.ToArray;
  finally
    LQuery.Free;
    LList.Free;
  end;
end;

function TSqliteChatRepository.CreateConversation(const ATitle: string): Int64;
var
  LNow: Int64;
begin
  LNow := NowUnix;
  FConnection.ExecSQL(
    'INSERT INTO conversations (title, created_at, updated_at) VALUES (:t, :c, :u)',
    [ATitle, LNow, LNow]);
  Result := FConnection.ExecSQLScalar('SELECT last_insert_rowid()');
end;

procedure TSqliteChatRepository.RenameConversation(AConversationId: Int64; const ATitle: string);
begin
  // updated_at не трогаем: переименование не должно поднимать диалог в списке истории
  FConnection.ExecSQL('UPDATE conversations SET title = :t WHERE id = :id', [ATitle, AConversationId]);
end;

function TSqliteChatRepository.MessageCount(AConversationId: Int64): Integer;
begin
  Result := FConnection.ExecSQLScalar('SELECT COUNT(*) FROM messages WHERE conversation_id = :id', [AConversationId]);
end;

function TSqliteChatRepository.ConversationKey(AConversationId: Int64): string;
var
  LCreated: Variant;
begin
  LCreated := FConnection.ExecSQLScalar('SELECT created_at FROM conversations WHERE id = :id', [AConversationId]);
  if VarIsNull(LCreated) or VarIsEmpty(LCreated) then
    Result := IntToStr(AConversationId) + '-0'
  else
    Result := IntToStr(AConversationId) + '-' + IntToStr(Int64(LCreated));
end;

function TSqliteChatRepository.LoadMessages(AConversationId: Int64): TArray<TChatMessage>;
var
  LQuery: TFDQuery;
  LList: TList<TChatMessage>;
  LMessage: TChatMessage;
begin
  LList := TList<TChatMessage>.Create;
  LQuery := TFDQuery.Create(nil);
  try
    LQuery.Connection := FConnection;
    LQuery.SQL.Text := 'SELECT role, content, image_base64, doc_name, doc_text, file_name, file_base64, files_json, ref_base64 FROM messages WHERE conversation_id = :id ORDER BY id';
    LQuery.ParamByName('id').AsLargeInt := AConversationId;
    LQuery.Open;
    while not LQuery.Eof do
    begin
      LMessage := TChatMessage.Create(
        TChatRole(LQuery.FieldByName('role').AsInteger),
        LQuery.FieldByName('content').AsString);
      LMessage.ImageBase64 := LQuery.FieldByName('image_base64').AsString;
      LMessage.DocName := LQuery.FieldByName('doc_name').AsString;
      LMessage.DocText := LQuery.FieldByName('doc_text').AsString;
      LMessage.FileName := LQuery.FieldByName('file_name').AsString;
      LMessage.FileBase64 := LQuery.FieldByName('file_base64').AsString;
      LMessage.Files := ChatFilesFromJson(LQuery.FieldByName('files_json').AsString);
      LMessage.RefBase64 := LQuery.FieldByName('ref_base64').AsString;
      LList.Add(LMessage);
      LQuery.Next;
    end;
    Result := LList.ToArray;
  finally
    LQuery.Free;
    LList.Free;
  end;
end;

procedure TSqliteChatRepository.AddMessage(AConversationId: Int64; const AMessage: TChatMessage);
var
  LNow: Int64;
  LMessageId: Int64;
  LFile: TChatFileRef;
begin
  LNow := NowUnix;
  FConnection.StartTransaction;
  try
    FConnection.ExecSQL(
      'INSERT INTO messages (conversation_id, role, content, created_at, image_base64, doc_name, doc_text, file_name, file_base64, files_json, ref_base64) VALUES (:c, :r, :t, :n, :i, :dn, :dt, :fn, :fb, :fj, :rb)',
      [AConversationId, Ord(AMessage.Role), AMessage.Content, LNow, AMessage.ImageBase64,
       AMessage.DocName, AMessage.DocText, AMessage.FileName, AMessage.FileBase64,
       ChatFilesToJson(AMessage.Files), AMessage.RefBase64]);
    if Length(AMessage.Files) > 0 then
    begin
      LMessageId := FConnection.ExecSQLScalar('SELECT last_insert_rowid()');
      for LFile in AMessage.Files do
        FConnection.ExecSQL('UPDATE files SET message_id = :m WHERE id = :f AND conversation_id = :c',
          [LMessageId, LFile.Id, AConversationId]);
    end;
    FConnection.ExecSQL('UPDATE conversations SET updated_at = :u WHERE id = :id',
      [LNow, AConversationId]);
    FConnection.Commit;
  except
    FConnection.Rollback;
    raise;
  end;
end;

procedure TSqliteChatRepository.DeleteConversation(AConversationId: Int64);
begin
  FConnection.ExecSQL('DELETE FROM messages WHERE conversation_id = :id', [AConversationId]);
  FConnection.ExecSQL('DELETE FROM conversations WHERE id = :id', [AConversationId]);
end;

function TSqliteChatRepository.AddFile(AConversationId: Int64; const AName: string;
  const AData: TBytes): TChatFileRef;
begin
  FConnection.ExecSQL(
    'INSERT INTO files (conversation_id, name, size, data_base64, created_at) VALUES (:c, :n, :s, :d, :t)',
    [AConversationId, AName, Length(AData), TNetEncoding.Base64String.EncodeBytesToString(AData), NowUnix]);
  Result.Id := FConnection.ExecSQLScalar('SELECT last_insert_rowid()');
  Result.Name := AName;
  Result.Size := Length(AData);
end;

function TSqliteChatRepository.LoadFileData(AFileId: Int64): TBytes;
var
  LEncoded: string;
begin
  LEncoded := VarToStr(FConnection.ExecSQLScalar('SELECT data_base64 FROM files WHERE id = :id', [AFileId]));
  if LEncoded = '' then
    Exit(nil);
  Result := TNetEncoding.Base64String.DecodeStringToBytes(LEncoded);
end;

function TSqliteChatRepository.LoadWorkspace(AConversationId: Int64; AMaxBytes: Int64; AMaxFiles: Integer;
  out ASkipped: TArray<string>): TArray<TSandboxFile>;
var
  LQuery: TFDQuery;
  LList: TList<TSandboxFile>;
  LFile: TSandboxFile;
  LTotal: Int64;
  LSize: Int64;
  LName: string;
begin
  ASkipped := nil;
  LTotal := 0;
  LList := TList<TSandboxFile>.Create;
  LQuery := TFDQuery.Create(nil);
  try
    LQuery.Connection := FConnection;
    // Последняя версия каждого имени среди файлов сохранённых сообщений. Сначала файлы пользователя (данные, ради которых
    // идёт разговор), затем созданные ответами; внутри группы самые новые первыми. Так графики и картинки из ответов
    // не вытесняют прикреплённые данные.
    LQuery.SQL.Text :=
      'SELECT f.id, f.name, f.size FROM files f JOIN messages m ON m.id = f.message_id ' +
      'WHERE f.conversation_id = :c AND f.message_id IS NOT NULL AND f.id = (' +
      'SELECT MAX(g.id) FROM files g WHERE g.conversation_id = f.conversation_id AND g.name = f.name ' +
      'AND g.message_id IS NOT NULL) ORDER BY (m.role = 1) DESC, f.id DESC';
    LQuery.ParamByName('c').AsLargeInt := AConversationId;
    LQuery.Open;
    while not LQuery.Eof do
    begin
      LName := LQuery.FieldByName('name').AsString;
      LSize := LQuery.FieldByName('size').AsLargeInt;
      if (LTotal + LSize > AMaxBytes) or (LList.Count >= AMaxFiles) then
        ASkipped := ASkipped + [Format('%s (%s)', [LName, FormatFileSize(LSize)])]
      else
      begin
        Inc(LTotal, LSize);
        LFile.Name := LName;
        LFile.Data := LoadFileData(LQuery.FieldByName('id').AsLargeInt);
        LList.Insert(0, LFile);
      end;
      LQuery.Next;
    end;
    Result := LList.ToArray;
  finally
    LQuery.Free;
    LList.Free;
  end;
end;

procedure TSqliteChatRepository.DeleteUnlinkedFile(AFileId: Int64);
begin
  FConnection.ExecSQL('DELETE FROM files WHERE id = :id AND message_id IS NULL', [AFileId]);
end;

procedure TSqliteChatRepository.DeleteUnlinkedFiles(AConversationId: Int64);
begin
  FConnection.ExecSQL('DELETE FROM files WHERE conversation_id = :c AND message_id IS NULL', [AConversationId]);
end;

procedure TSqliteChatRepository.DeleteLastMessages(AConversationId: Int64; ACount: Integer);
begin
  if ACount <= 0 then
    Exit;
  // файлы удалённых сообщений уходят каскадом
  FConnection.ExecSQL(
    'DELETE FROM messages WHERE id IN (SELECT id FROM messages WHERE conversation_id = :c ORDER BY id DESC LIMIT :n)',
    [AConversationId, ACount]);
end;

procedure TSqliteChatRepository.UpdateLastUserMessage(AConversationId: Int64; const AContent: string);
begin
  FConnection.ExecSQL(
    'UPDATE messages SET content = :t WHERE id = (SELECT MAX(id) FROM messages WHERE conversation_id = :c AND role = :r)',
    [AContent, AConversationId, Ord(crUser)]);
end;

procedure TSqliteChatRepository.ReplaceLastUserMessage(AConversationId: Int64; const AContent: string; AAfterCount: Integer);
begin
  UpdateLastUserMessage(AConversationId, AContent);
  DeleteLastMessages(AConversationId, AAfterCount);
end;

end.
