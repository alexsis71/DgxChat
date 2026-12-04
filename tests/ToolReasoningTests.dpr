program ToolReasoningTests;

{$APPTYPE CONSOLE}

// Build in RAD Studio, then run: python tests/run_tool_reasoning_test.py <path-to-exe>
uses
  System.SysUtils, System.JSON,
  uChatModels in '..\src\model\uChatModels.pas',
  uChatInterfaces in '..\src\interfaces\uChatInterfaces.pas',
  uImageGeneration in '..\src\shared\uImageGeneration.pas',
  uChatVision in '..\src\shared\uChatVision.pas',
  uChatExceptions in '..\src\shared\uChatExceptions.pas',
  uChatAuth in '..\src\shared\uChatAuth.pas',
  uHttpRetry in '..\src\shared\uHttpRetry.pas',
  uOpenAiChatClient in '..\src\repository\uOpenAiChatClient.pas';

procedure Check(AValue: Boolean; const AMessage: string);
begin
  if not AValue then raise Exception.Create(AMessage);
end;

var
  Settings: TChatSettings;
  Client: IChatClient;
  Messages: TArray<TChatMessage>;
  Calls: TArray<TToolCall>;
  Assistant, Tool: TChatMessage;
  Turn: Integer;
  Statuses: TArray<string>;
  Item, Func: TJSONObject;
  Items: TJSONArray;
begin
  try
    Settings := Default(TChatSettings);
    Settings.BaseUrl := ParamStr(1);
    Settings.ModelName := 'fake-model';
    Settings.ThinkingLevel := 'low';
    Settings.CodeEnabled := True;
    Client := TOpenAiChatClient.Create(Settings);
    Messages := [TChatMessage.Create(crUser, 'tool reasoning regression')];
    for Turn := 1 to 2 do
    begin
      Check(Client.StreamChat(Messages,
        procedure(const AText: string) begin end,
        procedure(const AText: string) begin end, True, Calls,
        procedure(const AText: string) begin Statuses := Statuses + [AText] end) = cfToolCalls, 'Expected a tool call');
      Check(Length(Statuses) = 2, 'Expected status only on cold start');
      Check(Statuses[0].Contains('fake-model') and Statuses[1].Contains('fake-model'), 'Status should name the model');
      Check(Length(Calls) = 1, 'One call per turn');
      Assistant := Client.LastAssistantMessage;
      Check(Assistant.ReasoningContent = 'thought-' + IntToStr(Turn), 'Reasoning lost or mixed between turns');
      if Turn = 1 then Check(Assistant.Content = 'plan', 'Assistant text lost')
      else Check(Assistant.Content = '', 'Assistant text not reset');
      Items := TJSONArray.Create;
      try
        Item := TJSONObject.Create;
        Items.AddElement(Item);
        Item.AddPair('id', Calls[0].Id);
        Item.AddPair('type', 'function');
        Func := TJSONObject.Create;
        Item.AddPair('function', Func);
        Func.AddPair('name', Calls[0].Name);
        Func.AddPair('arguments', Calls[0].Arguments);
        Assistant.ToolCallsJson := Items.ToJSON;
      finally
        Items.Free;
      end;
      Tool := TChatMessage.Create(crTool, '42');
      Tool.ToolCallId := Calls[0].Id;
      Messages := Messages + [Assistant, Tool];
    end;
    Check(Client.StreamChat(Messages,
      procedure(const AText: string) begin end,
      procedure(const AText: string) begin end, True, Calls) = cfComplete, 'Expected final text');
    Assistant := Client.LastAssistantMessage;
    Check(Assistant.Content = 'done', 'Final text');
    Check(Assistant.ReasoningContent = '', 'Previous reasoning leaked into final turn');
    Writeln('ToolReasoningTests: OK');
  except
    on E: Exception do
    begin
      Writeln(E.ClassName, ': ', E.Message);
      ExitCode := 1;
    end;
  end;
end.
