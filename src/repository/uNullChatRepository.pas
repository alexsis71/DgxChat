unit uNullChatRepository;

interface

uses
  System.SysUtils,
  uChatModels,
  uChatInterfaces;

type
  /// <summary>Запасной репозиторий: диалоги не сохраняются. Нужен, чтобы сбой SQLite не убивал приложение.</summary>
  TNullChatRepository = class(TInterfacedObject, IChatRepository)
  private
    FNextId: Int64;
  public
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

{ TNullChatRepository }

function TNullChatRepository.ListConversations: TArray<TConversationInfo>;
begin
  Result := nil;
end;

function TNullChatRepository.CreateConversation(const ATitle: string): Int64;
begin
  Inc(FNextId);
  Result := FNextId;
end;

procedure TNullChatRepository.RenameConversation(AConversationId: Int64; const ATitle: string);
begin
end;

function TNullChatRepository.MessageCount(AConversationId: Int64): Integer;
begin
  Result := 0;
end;

function TNullChatRepository.ConversationKey(AConversationId: Int64): string;
begin
  Result := IntToStr(AConversationId) + '-0';
end;

function TNullChatRepository.LoadMessages(AConversationId: Int64): TArray<TChatMessage>;
begin
  Result := nil;
end;

procedure TNullChatRepository.AddMessage(AConversationId: Int64; const AMessage: TChatMessage);
begin
end;

procedure TNullChatRepository.DeleteConversation(AConversationId: Int64);
begin
end;

function TNullChatRepository.AddFile(AConversationId: Int64; const AName: string; const AData: TBytes): TChatFileRef;
begin
  // Без базы файлы не хранятся: вложение пользователя нельзя было бы передать коду
  raise Exception.Create('История недоступна: файлы не сохраняются.');
end;

function TNullChatRepository.LoadFileData(AFileId: Int64): TBytes;
begin
  Result := nil;
end;

function TNullChatRepository.LoadWorkspace(AConversationId: Int64; AMaxBytes: Int64; AMaxFiles: Integer;
  out ASkipped: TArray<string>): TArray<TSandboxFile>;
begin
  ASkipped := nil;
  Result := nil;
end;

procedure TNullChatRepository.DeleteLastMessages(AConversationId: Int64; ACount: Integer);
begin
end;

procedure TNullChatRepository.DeleteUnlinkedFile(AFileId: Int64);
begin
end;

procedure TNullChatRepository.DeleteUnlinkedFiles(AConversationId: Int64);
begin
end;

procedure TNullChatRepository.UpdateLastUserMessage(AConversationId: Int64; const AContent: string);
begin
end;

procedure TNullChatRepository.ReplaceLastUserMessage(AConversationId: Int64; const AContent: string; AAfterCount: Integer);
begin
end;

end.
