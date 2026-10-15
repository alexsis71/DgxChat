unit uOpenUrl;

interface

/// <summary>Открывает http/https-ссылку во внешнем приложении (браузере). Другие схемы игнорируются:
/// ссылки приходят из результатов поиска, то есть из недоверенных данных.</summary>
procedure OpenUrl(const AUrl: string);

implementation

uses
  {$IF DEFINED(ANDROID)}
  Androidapi.Helpers,
  Androidapi.JNI.GraphicsContentViewText,
  Androidapi.JNI.JavaTypes,
  Androidapi.JNI.Net,
  {$ELSEIF DEFINED(MSWINDOWS)}
  Winapi.Windows,
  Winapi.ShellAPI,
  {$ENDIF}
  System.SysUtils;

procedure OpenUrl(const AUrl: string);
{$IF DEFINED(ANDROID)}
var
  LIntent: JIntent;
begin
  if not (AUrl.StartsWith('http://', True) or AUrl.StartsWith('https://', True)) then
    Exit;
  LIntent := TJIntent.JavaClass.init(TJIntent.JavaClass.ACTION_VIEW,
    TJnet_Uri.JavaClass.parse(StringToJString(AUrl)));
  LIntent.addFlags(TJIntent.JavaClass.FLAG_ACTIVITY_NEW_TASK);
  TAndroidHelper.Context.startActivity(LIntent);
end;
{$ELSEIF DEFINED(MSWINDOWS)}
begin
  if not (AUrl.StartsWith('http://', True) or AUrl.StartsWith('https://', True)) then
    Exit;
  ShellExecute(0, 'open', PChar(AUrl), nil, nil, SW_SHOWNORMAL);
end;
{$ELSE}
begin
end;
{$ENDIF}

end.
