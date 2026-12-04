program SandboxResultTests;

{$APPTYPE CONSOLE}
{$CODEPAGE UTF8}

uses
  System.SysUtils, System.JSON,
  uChatModels in '..\src\model\uChatModels.pas',
  uChatInterfaces in '..\src\interfaces\uChatInterfaces.pas',
  uImageGeneration in '..\src\shared\uImageGeneration.pas',
  uChatVision in '..\src\shared\uChatVision.pas',
  uChatExceptions in '..\src\shared\uChatExceptions.pas',
  uChatAuth in '..\src\shared\uChatAuth.pas',
  uHttpRetry in '..\src\shared\uHttpRetry.pas',
  uTransferCodec in '..\src\shared\uTransferCodec.pas',
  uSandboxClient in '..\src\repository\uSandboxClient.pas';

procedure CheckReply(const AText: string; const AExpectedError: string);
var
  LJson: TJSONValue;
  LError: string;
begin
  LError := '';
  LJson := TJSONObject.ParseJSONValue(AText);
  try
    try
      ValidateSandboxReply(LJson);
    except
      on E: EChatNetworkException do LError := E.Message;
    end;
    if AExpectedError = '' then
    begin
      if LError <> '' then raise Exception.Create('Valid reply rejected: ' + LError);
    end
    else if not LError.Contains(AExpectedError) then
      raise Exception.Create('Expected error "' + AExpectedError + '", got "' + LError + '"');
  finally
    LJson.Free;
  end;
end;

begin
  try
    // Actual server-side refusals previously became a blank result + misleading "network disabled".
    CheckReply('{"error":"Host bash has no network access; use the Docker sandbox for network requests"}',
      'Host bash has no network access');
    CheckReply('{"error":"Cannot load skill resources: unknown skill"}', 'Cannot load skill resources');
    CheckReply('{"error":{"message":"backend unavailable"}}', 'backend unavailable');
    CheckReply('{}', 'статус');
    CheckReply('{"status":42}', 'статус');
    CheckReply('{"status":"unexpected"}', 'Неизвестный статус');
    CheckReply('[]', 'JSON');
    CheckReply('not json', 'JSON');
    CheckReply('{"status":"ok","stdout":"","network":false}', '');
    CheckReply('{"status":"runtime_error","stderr":"NameError","network":true}', '');
    CheckReply('{"status":"timeout"}', '');
    CheckReply('{"status":"resource_limit"}', '');
    Writeln('SandboxResultTests: OK');
  except
    on E: Exception do
    begin
      Writeln(E.ClassName, ': ', E.Message);
      ExitCode := 1;
    end;
  end;
end.
