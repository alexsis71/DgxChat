unit uLifetime;

interface

type
  /// <summary>Токен жизни владельца: фоновые колбэки проверяют Alive перед обращением к нему.</summary>
  ILifetime = interface
    ['{D3A5C7E1-4B28-4F96-A0D3-7E1C9B5F2A60}']
    function GetAlive: Boolean;
    procedure Kill;
    property Alive: Boolean read GetAlive;
  end;

  TLifetime = class(TInterfacedObject, ILifetime)
  private
    FAlive: Boolean;
  public
    constructor Create;
    function GetAlive: Boolean;
    procedure Kill;
  end;

implementation

{ TLifetime }

constructor TLifetime.Create;
begin
  inherited Create;
  FAlive := True;
end;

function TLifetime.GetAlive: Boolean;
begin
  Result := FAlive;
end;

procedure TLifetime.Kill;
begin
  FAlive := False;
end;

end.
