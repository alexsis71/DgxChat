unit uTransferCodec;

interface

uses
  System.SysUtils;

/// <summary>Стоит ли сжимать файл перед отправкой: по расширению (текстовые форматы сжимаются в разы, а xlsx, pdf, jpg,
/// zip уже сжаты).</summary>
function IsCompressibleName(const AName: string): Boolean;

/// <summary>zlib-сжатие (HTTP Content-Encoding: deflate); быстрый уровень: на телефоне важнее скорость, чем степень.</summary>
function DeflateBytes(const ABytes: TBytes): TBytes;
function InflateBytes(const ABytes: TBytes): TBytes;

/// <summary>sha256 в нижнем регистре, 64 символа: имя файла в кэше песочницы.</summary>
function Sha256Hex(const ABytes: TBytes): string;

implementation

uses
  System.Classes,
  System.IOUtils,
  System.ZLib,
  System.Hash;

function IsCompressibleName(const AName: string): Boolean;
var
  LExt: string;
begin
  LExt := LowerCase(TPath.GetExtension(AName));
  Result := (LExt = '.csv') or (LExt = '.tsv') or (LExt = '.txt') or (LExt = '.json') or (LExt = '.jsonl') or
    (LExt = '.xml') or (LExt = '.md') or (LExt = '.log') or (LExt = '.sql') or (LExt = '.html') or (LExt = '.htm') or
    (LExt = '.py') or (LExt = '.js') or (LExt = '.ts') or (LExt = '.yaml') or (LExt = '.yml') or (LExt = '.ini') or
    (LExt = '.pas') or (LExt = '.sh');
end;

function DeflateBytes(const ABytes: TBytes): TBytes;
var
  LSource: TBytesStream;
  LTarget: TBytesStream;
begin
  LSource := TBytesStream.Create(ABytes);
  try
    LTarget := TBytesStream.Create;
    try
      ZCompressStream(LSource, LTarget, zcFastest);
      Result := Copy(LTarget.Bytes, 0, LTarget.Size);
    finally
      LTarget.Free;
    end;
  finally
    LSource.Free;
  end;
end;

function InflateBytes(const ABytes: TBytes): TBytes;
var
  LSource: TBytesStream;
  LTarget: TBytesStream;
begin
  LSource := TBytesStream.Create(ABytes);
  try
    LTarget := TBytesStream.Create;
    try
      ZDecompressStream(LSource, LTarget);
      Result := Copy(LTarget.Bytes, 0, LTarget.Size);
    finally
      LTarget.Free;
    end;
  finally
    LSource.Free;
  end;
end;

function Sha256Hex(const ABytes: TBytes): string;
var
  LHash: THashSHA2;
begin
  LHash := THashSHA2.Create;
  if Length(ABytes) > 0 then
    LHash.Update(ABytes, Length(ABytes));
  Result := LowerCase(LHash.HashAsString);
end;

end.
