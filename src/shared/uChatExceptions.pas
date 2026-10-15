unit uChatExceptions;

interface

uses
  System.SysUtils;

type
  EChatException = class(Exception);

  EChatConfigException = class(EChatException);

  EChatNetworkException = class(EChatException);

  EChatHttpException = class(EChatNetworkException)
  private
    FStatusCode: Integer;
  public
    constructor Create(AStatusCode: Integer; const AMessage: string);
    property StatusCode: Integer read FStatusCode;
  end;

implementation

{ EChatHttpException }

constructor EChatHttpException.Create(AStatusCode: Integer; const AMessage: string);
begin
  inherited Create(AMessage);
  FStatusCode := AStatusCode;
end;

end.
