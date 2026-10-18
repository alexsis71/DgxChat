unit uSqliteChatRepository;

interface

uses
  System.SysUtils,
  System.Classes,
  System.IOUtils,
  System.DateUtils,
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
    function LoadMessages(AConversationId: Int64): TArray<TChatMessage>;
    procedure AddMessage(AConversationId: Int64; const AMessage: TChatMessage);
    procedure DeleteConversation(AConversationId: Int64);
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

  FConnection.ExecSQL(
    'CREATE INDEX IF NOT EXISTS ix_messages_conversation ON messages (conversation_id)');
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
    LQuery.SQL.Text := 'SELECT role, content, image_base64, doc_name, doc_text, file_name, file_base64 FROM messages WHERE conversation_id = :id ORDER BY id';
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
begin
  LNow := NowUnix;
  FConnection.StartTransaction;
  try
    FConnection.ExecSQL(
      'INSERT INTO messages (conversation_id, role, content, created_at, image_base64, doc_name, doc_text, file_name, file_base64) VALUES (:c, :r, :t, :n, :i, :dn, :dt, :fn, :fb)',
      [AConversationId, Ord(AMessage.Role), AMessage.Content, LNow, AMessage.ImageBase64,
       AMessage.DocName, AMessage.DocText, AMessage.FileName, AMessage.FileBase64]);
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

end.
