unit uImageHeader;

interface

uses
  System.SysUtils;

const
  /// <summary>Больше пикселей полностью декодировать нельзя: RGBA-буфер 16 Мпикс занимает 64 МБ.</summary>
  MAX_DECODE_PIXELS = 16 * 1000 * 1000;

/// <summary>Размер картинки по заголовку, без декодирования: PNG, JPEG, GIF, WebP. False — формат не узнан.</summary>
function TryReadImageSize(const ABytes: TBytes; out AWidth, AHeight: Integer): Boolean;

/// <summary>Бросает исключение, если формат не узнан или в картинке больше MAX_DECODE_PIXELS пикселей: размер файла в
/// байтах про размер bitmap ничего не говорит (PNG 10000×10000 весит ~100 КБ, а в памяти — ~380 МБ).</summary>
procedure EnsureDecodable(const ABytes: TBytes);

implementation

/// <summary>Число из ACount байт little-endian (до 4): считаем в Integer явно, сдвиг байта проверять не надо.</summary>
function ReadLittleEndian(const ABytes: TBytes; AOffset, ACount: Integer): Integer;
var
  LIndex: Integer;
begin
  Result := 0;
  for LIndex := ACount - 1 downto 0 do
    Result := Result * 256 + Integer(ABytes[AOffset + LIndex]);
end;

function ReadBigEndian16(const ABytes: TBytes; AOffset: Integer): Integer;
begin
  Result := Integer(ABytes[AOffset]) * 256 + Integer(ABytes[AOffset + 1]);
end;

function ReadBigEndian32(const ABytes: TBytes; AOffset: Integer): Int64;
begin
  Result := (Int64(ABytes[AOffset]) shl 24) or (Int64(ABytes[AOffset + 1]) shl 16) or
    (Int64(ABytes[AOffset + 2]) shl 8) or ABytes[AOffset + 3];
end;

function TryReadImageSize(const ABytes: TBytes; out AWidth, AHeight: Integer): Boolean;
var
  LPos: Integer;
  LLength: Integer;
  LMarker: Byte;
  LBits: Integer;
begin
  Result := False;
  AWidth := 0;
  AHeight := 0;
  if Length(ABytes) < 30 then
    Exit;

  // PNG: сигнатура, затем IHDR с шириной и высотой (4 байта big-endian)
  if (ABytes[0] = $89) and (ABytes[1] = $50) and (ABytes[2] = $4E) and (ABytes[3] = $47) then
  begin
    if (ReadBigEndian32(ABytes, 16) > 0) and (ReadBigEndian32(ABytes, 16) <= MaxInt) and
      (ReadBigEndian32(ABytes, 20) > 0) and (ReadBigEndian32(ABytes, 20) <= MaxInt) then
    begin
      AWidth := ReadBigEndian32(ABytes, 16);
      AHeight := ReadBigEndian32(ABytes, 20);
      Result := True;
    end;
    Exit;
  end;

  // GIF: «GIF8», ширина и высота — 2 байта little-endian
  if (ABytes[0] = $47) and (ABytes[1] = $49) and (ABytes[2] = $46) and (ABytes[3] = $38) then
  begin
    AWidth := ReadLittleEndian(ABytes, 6, 2);
    AHeight := ReadLittleEndian(ABytes, 8, 2);
    Result := (AWidth > 0) and (AHeight > 0);
    Exit;
  end;

  // WebP: RIFF....WEBP, затем один из кусков VP8X, VP8 или VP8L
  if (ABytes[0] = $52) and (ABytes[1] = $49) and (ABytes[2] = $46) and (ABytes[3] = $46) and
    (ABytes[8] = $57) and (ABytes[9] = $45) and (ABytes[10] = $42) and (ABytes[11] = $50) then
  begin
    if (ABytes[12] = $56) and (ABytes[13] = $50) and (ABytes[14] = $38) and (ABytes[15] = $58) then
    begin
      // VP8X: размеры холста минус один, по 3 байта little-endian
      AWidth := ReadLittleEndian(ABytes, 24, 3) + 1;
      AHeight := ReadLittleEndian(ABytes, 27, 3) + 1;
      Result := True;
    end
    else if (ABytes[12] = $56) and (ABytes[13] = $50) and (ABytes[14] = $38) and (ABytes[15] = $20) then
    begin
      // VP8: 14 бит ширины и 14 бит высоты после стартового кода
      AWidth := ReadLittleEndian(ABytes, 26, 2) and $3FFF;
      AHeight := ReadLittleEndian(ABytes, 28, 2) and $3FFF;
      Result := (AWidth > 0) and (AHeight > 0);
    end
    else if (ABytes[12] = $56) and (ABytes[13] = $50) and (ABytes[14] = $38) and (ABytes[15] = $4C) then
    begin
      // VP8L: после байта-сигнатуры 14 бит ширины-1 и 14 бит высоты-1 (28 бит: четыре байта, старшие 4 бита высоты в 4-м)
      LBits := ReadLittleEndian(ABytes, 21, 3);
      AWidth := (LBits and $3FFF) + 1;
      AHeight := (((LBits shr 14) and $3FF) or ((Integer(ABytes[24]) and $F) shl 10)) + 1;
      Result := True;
    end;
    Exit;
  end;

  // JPEG: сегменты до первого SOF (кадра), в нём высота и ширина (2 байта big-endian)
  if (ABytes[0] = $FF) and (ABytes[1] = $D8) then
  begin
    LPos := 2;
    while LPos + 9 < Length(ABytes) do
    begin
      if ABytes[LPos] <> $FF then
        Break;
      while (LPos < Length(ABytes)) and (ABytes[LPos] = $FF) do
        Inc(LPos);
      if LPos + 2 >= Length(ABytes) then
        Break;
      LMarker := ABytes[LPos];
      Inc(LPos);
      LLength := ReadBigEndian16(ABytes, LPos);
      if (LLength < 2) or (LPos + LLength > Length(ABytes)) then
        Break;
      if (LMarker >= $C0) and (LMarker <= $CF) and (LMarker <> $C4) and (LMarker <> $C8) and (LMarker <> $CC) then
      begin
        if LLength < 8 then
          Break;
        AHeight := ReadBigEndian16(ABytes, LPos + 3);
        AWidth := ReadBigEndian16(ABytes, LPos + 5);
        Exit((AWidth > 0) and (AHeight > 0));
      end;
      Inc(LPos, LLength);
    end;
  end;
end;

procedure EnsureDecodable(const ABytes: TBytes);
var
  LWidth: Integer;
  LHeight: Integer;
begin
  if not TryReadImageSize(ABytes, LWidth, LHeight) then
    raise Exception.Create('формат изображения не распознан');
  if Int64(LWidth) * LHeight > MAX_DECODE_PIXELS then
    raise Exception.CreateFmt('изображение слишком большое для показа (%d×%d пикселей)', [LWidth, LHeight]);
end;

end.
