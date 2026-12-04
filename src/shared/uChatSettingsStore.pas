unit uChatSettingsStore;

interface

uses
  System.SysUtils,
  System.IOUtils,
  System.IniFiles,
  System.NetEncoding,
  uChatModels,
  uChatInterfaces;

type
  /// <summary>Настройки в ini внутри приватной папки приложения (на Android недоступна другим приложениям).</summary>
  TIniSettingsStore = class(TInterfacedObject, ISettingsStore)
  private
    FFileName: string;
  public
    constructor Create;
    function Load: TChatSettings;
    procedure Save(const ASettings: TChatSettings);
  end;

const
  DEFAULT_BASE_URL = 'https://ds888.dscloud.me:8002/llm';

implementation

const
  SECTION_SERVER = 'Server';

{ TIniSettingsStore }

constructor TIniSettingsStore.Create;
begin
  inherited Create;
  FFileName := TPath.Combine(TPath.GetHomePath, 'dgxchat.ini');
end;

function TIniSettingsStore.Load: TChatSettings;
var
  LIni: TIniFile;
  LEncoded: string;
begin
  LIni := TIniFile.Create(FFileName);
  try
    Result.BaseUrl := LIni.ReadString(SECTION_SERVER, 'BaseUrl', DEFAULT_BASE_URL);
    Result.ImageBaseUrl := LIni.ReadString(SECTION_SERVER, 'ImageBaseUrl', '');
    Result.ImageSize := LIni.ReadString(SECTION_SERVER, 'ImageSize', '');
    Result.ImageBackend := LIni.ReadString(SECTION_SERVER, 'ImageBackend', '');
    Result.UserName := LIni.ReadString(SECTION_SERVER, 'UserName', '');
    Result.Password := LIni.ReadString(SECTION_SERVER, 'Password', '');
    Result.ModelName := LIni.ReadString(SECTION_SERVER, 'Model', '');
    Result.ThinkingLevel := LIni.ReadString(SECTION_SERVER, 'ThinkingLevel', 'medium');
    // Многострочный текст в ini не хранится: промпт лежит в Base64 (UTF-8); прежний однострочный ключ читаем как раньше
    LEncoded := LIni.ReadString(SECTION_SERVER, 'SystemPromptB64', '');
    if LEncoded <> '' then
    begin
      try
        Result.SystemPrompt := TEncoding.UTF8.GetString(TNetEncoding.Base64String.DecodeStringToBytes(LEncoded));
      except
        Result.SystemPrompt := '';
      end;
    end
    else
      Result.SystemPrompt := LIni.ReadString(SECTION_SERVER, 'SystemPrompt', '');
    Result.SearchEnabled := LIni.ReadBool(SECTION_SERVER, 'Search', True);
    Result.CodeEnabled := LIni.ReadBool(SECTION_SERVER, 'Code', True);
  finally
    LIni.Free;
  end;
end;

procedure TIniSettingsStore.Save(const ASettings: TChatSettings);
var
  LIni: TIniFile;
begin
  LIni := TIniFile.Create(FFileName);
  try
    LIni.WriteString(SECTION_SERVER, 'BaseUrl', ASettings.BaseUrl);
    LIni.WriteString(SECTION_SERVER, 'ImageBaseUrl', ASettings.ImageBaseUrl);
    LIni.WriteString(SECTION_SERVER, 'ImageSize', ASettings.ImageSize);
    LIni.WriteString(SECTION_SERVER, 'ImageBackend', ASettings.ImageBackend);
    LIni.WriteString(SECTION_SERVER, 'UserName', ASettings.UserName);
    LIni.WriteString(SECTION_SERVER, 'Password', ASettings.Password);
    LIni.WriteString(SECTION_SERVER, 'Model', ASettings.ModelName);
    LIni.WriteString(SECTION_SERVER, 'ThinkingLevel', ASettings.ThinkingLevel);
    // старый однострочный ключ убираем: иначе после очистки поля промпт «воскресал» бы из него
    LIni.DeleteKey(SECTION_SERVER, 'SystemPrompt');
    if ASettings.SystemPrompt <> '' then
      LIni.WriteString(SECTION_SERVER, 'SystemPromptB64',
        TNetEncoding.Base64String.EncodeBytesToString(TEncoding.UTF8.GetBytes(ASettings.SystemPrompt)))
    else
      LIni.DeleteKey(SECTION_SERVER, 'SystemPromptB64');
    LIni.WriteBool(SECTION_SERVER, 'Search', ASettings.SearchEnabled);
    LIni.WriteBool(SECTION_SERVER, 'Code', ASettings.CodeEnabled);
  finally
    LIni.Free;
  end;
end;

end.
