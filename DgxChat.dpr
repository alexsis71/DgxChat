program DgxChat;

uses
  System.StartUpCopy,
  System.SysUtils,
  FMX.Forms,
  FMX.Types,
  uLifetime in 'src\shared\uLifetime.pas',
  uOpenUrl in 'src\shared\uOpenUrl.pas',
  uChatExceptions in 'src\shared\uChatExceptions.pas',
  uChatAuth in 'src\shared\uChatAuth.pas',
  uChatModels in 'src\model\uChatModels.pas',
  uChatVision in 'src\shared\uChatVision.pas',
  uImageGeneration in 'src\shared\uImageGeneration.pas',
  uSdImageClient in 'src\repository\uSdImageClient.pas',
  uMarkdown in 'src\shared\uMarkdown.pas',
  uApprovalTicket in 'src\shared\uApprovalTicket.pas',
  uChatInterfaces in 'src\interfaces\uChatInterfaces.pas',
  uChatSettingsStore in 'src\shared\uChatSettingsStore.pas',
  uOpenAiChatClient in 'src\repository\uOpenAiChatClient.pas',
  uSearxSearch in 'src\repository\uSearxSearch.pas',
  uSandboxClient in 'src\repository\uSandboxClient.pas',
  uPdfClient in 'src\repository\uPdfClient.pas',
  uPageClient in 'src\repository\uPageClient.pas',
  uHttpRetry in 'src\shared\uHttpRetry.pas',
  uImageHeader in 'src\shared\uImageHeader.pas',
  uTransferCodec in 'src\shared\uTransferCodec.pas',
  uImageVision in 'src\shared\uImageVision.pas',
  uFileExport in 'src\shared\uFileExport.pas',
  uFilePicker in 'src\shared\uFilePicker.pas',
  uNullChatRepository in 'src\repository\uNullChatRepository.pas',
  uSharedChatRepository in 'src\repository\uSharedChatRepository.pas',
  uSqliteChatRepository in 'src\repository\uSqliteChatRepository.pas',
  uChatService in 'src\service\uChatService.pas',
  uChatUi in 'src\presentation\uChatUi.pas',
  uMdText in 'src\presentation\uMdText.pas',
  uChatView in 'src\presentation\uChatView.pas',
  uImagePreview in 'src\presentation\uImagePreview.pas',
  uNetworkApprovalForm in 'src\presentation\uNetworkApprovalForm.pas',
  uListForm in 'src\presentation\uListForm.pas' {frmList},
  uSettingsForm in 'src\presentation\uSettingsForm.pas' {frmSettings},
  uMainForm in 'src\presentation\uMainForm.pas' {frmMain};

{$R *.res}

begin
  try
    Application.Initialize;
    Application.CreateForm(TfrmMain, frmMain);
    Application.Run;
  except
    on E: Exception do
    begin
      // Без этого на Android необработанное исключение при старте убивает процесс молча
      Log.d('DgxChat FATAL: ' + E.ClassName + ': ' + E.Message);
      raise;
    end;
  end;
end.
