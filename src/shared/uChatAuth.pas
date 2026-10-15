unit uChatAuth;

interface

uses
  System.SysUtils,
  System.NetEncoding,
  uChatModels;

/// <summary>Значение заголовка Authorization по настройкам: Basic при заданном логине, иначе Bearer-ключ.</summary>
function BuildAuthHeader(const ASettings: TChatSettings): string;

implementation

function BuildAuthHeader(const ASettings: TChatSettings): string;
var
  LCredentials: TBytes;
begin
  if ASettings.UserName = '' then
  begin
    // Без логина поле «пароль» — API-ключ (Bearer), как требует /llm/v1/* и /llm/search
    if ASettings.Password = '' then
      Exit('');
    Exit('Bearer ' + ASettings.Password);
  end;
  LCredentials := TEncoding.UTF8.GetBytes(ASettings.UserName + ':' + ASettings.Password);
  Result := 'Basic ' + TNetEncoding.Base64String.EncodeBytesToString(LCredentials);
end;

end.
