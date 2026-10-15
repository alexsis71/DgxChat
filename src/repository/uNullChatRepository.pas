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
    function LoadMessages(AConversationId: Int64): TArray<TChatMessage>;
    procedure AddMessage(AConversationId: Int64; const AMessage: TChatMessage);
    procedure DeleteConversation(AConversationId: Int64);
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

end.
