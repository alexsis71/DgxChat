unit uImageGeneration;

interface

uses System.SysUtils, System.JSON, System.Generics.Collections;

type
  TImageGenerationOptions = record
    Prompt: string;
    Size: string;
    OutputFormat: string;
    ReferenceImage: string;
    Backend: string;
  end;

function ParseImageTool(const AArguments, AReference: string): TImageGenerationOptions;
function BuildImageJob(const AOptions: TImageGenerationOptions; ACapabilities: TJSONValue): string;
function CompletedImage(AJob: TJSONValue): string;
procedure ValidateGeneratedImage(const ABase64: string);
/// <summary>Размер картинки WIDTHxHEIGHT (разделитель x, х, ×, *): пустая строка допустима (размер по умолчанию),
/// иначе стороны кратны 32 в пределах 64..4096. ANormalized — «1024x768» в нижнем регистре.</summary>
function TryNormalizeImageSize(const ASize: string; out ANormalized: string): Boolean;
function IsImageCommand(const AText: string): Boolean;
function ImageCommandPrompt(const AText: string): string;
function ParseImageCommand(const AText, AReference: string): TImageGenerationOptions;

implementation

uses System.NetEncoding;

const MAX_GENERATED_BYTES = 16 * 1024 * 1024;

function TryNormalizeImageSize(const ASize: string; out ANormalized: string): Boolean;
var
  LText: string;
  LSeparator: Integer;
  LWidth, LHeight: Integer;
begin
  ANormalized := '';
  LText := Trim(ASize).ToLower.Replace('х', 'x').Replace('×', 'x').Replace('*', 'x').Replace(' ', '');
  if LText = '' then
    Exit(True);
  LSeparator := Pos('x', LText);
  Result := (LSeparator > 1) and TryStrToInt(Copy(LText, 1, LSeparator - 1), LWidth) and
    TryStrToInt(Copy(LText, LSeparator + 1, MaxInt), LHeight) and
    (LWidth >= 64) and (LWidth <= 4096) and (LHeight >= 64) and (LHeight <= 4096) and
    (LWidth mod 32 = 0) and (LHeight mod 32 = 0);
  if Result then
    ANormalized := IntToStr(LWidth) + 'x' + IntToStr(LHeight);
end;

function IsImageCommand(const AText: string): Boolean;
begin
  Result := SameText(Trim(AText), '/image') or
    SameText(Copy(Trim(AText), 1, 7), '/image ');
end;

function ImageCommandPrompt(const AText: string): string;
begin
  Result := Trim(Copy(Trim(AText), 7, MaxInt));
  if Result = '' then
    raise EArgumentException.Create('После /image укажите описание изображения.');
end;

function ParseImageTool(const AArguments, AReference: string): TImageGenerationOptions;
var J, SizeValue: TJSONValue; Transparent: Boolean; Normalized: string;
begin
  Result := Default(TImageGenerationOptions);
  Result.OutputFormat := 'jpeg';
  Result.ReferenceImage := AReference;
  J := TJSONObject.ParseJSONValue(AArguments);
  try
    if not (J is TJSONObject) then
      raise EArgumentException.Create('Некорректные аргументы generate_image.');
    J.TryGetValue<string>('prompt', Result.Prompt);
    if Trim(Result.Prompt) = '' then
      raise EArgumentException.Create('Нужно описание изображения.');
    SizeValue := TJSONObject(J).GetValue('size');
    if (SizeValue <> nil) and not (SizeValue is TJSONNull) then
    begin
      if not (SizeValue is TJSONString) then
        raise EArgumentException.Create('Размер изображения должен быть строкой WIDTHxHEIGHT.');
      Result.Size := SizeValue.Value;
    end;
    if not TryNormalizeImageSize(Result.Size, Normalized) then
      raise EArgumentException.Create('Размер изображения: WIDTHxHEIGHT, стороны кратны 32, от 64 до 4096.');
    Result.Size := Normalized;
    J.TryGetValue<string>('backend', Result.Backend);
    if (Result.Backend <> '') and (Result.Backend <> 'q8') and (Result.Backend <> 'comfy') then
      raise EArgumentException.Create('Генератор изображений: q8 или comfy.');
    Transparent := False;
    J.TryGetValue<Boolean>('transparent', Transparent);
    if Transparent then
    begin
      Result.OutputFormat := 'png';
      Result.Prompt := 'This is an RGBA image with transparency. ' + Result.Prompt +
        ' The background is transparent.';
    end;
  finally
    J.Free;
  end;
end;

function ParseImageCommand(const AText, AReference: string): TImageGenerationOptions;
var P: Integer; First: string;
begin
  Result := Default(TImageGenerationOptions);
  Result.Prompt := ImageCommandPrompt(AText);
  Result.ReferenceImage := AReference;
  Result.OutputFormat := 'jpeg';
  while Result.Prompt.StartsWith('--') do
  begin
    P := Pos(' ', Result.Prompt);
    if P = 0 then P := Length(Result.Prompt) + 1;
    First := Copy(Result.Prompt, 1, P - 1);
    Result.Prompt := Trim(Copy(Result.Prompt, P + 1, MaxInt));
    if First = '--png' then
      Result.OutputFormat := 'png'
    else if First.StartsWith('--backend=') then
    begin
      Result.Backend := Copy(First, 11, MaxInt);
      if (Result.Backend <> 'q8') and (Result.Backend <> 'comfy') then
        raise EArgumentException.Create('Генератор изображений: q8 или comfy.');
    end
    else raise EArgumentException.Create('Неизвестный параметр /image: ' + First);
  end;
  P := Pos(' ', Result.Prompt);
  First := Copy(Result.Prompt, 1, P - 1);
  if (First <> '') and CharInSet(First[1], ['0'..'9']) and (Pos('x', First) > 0) then
  begin
    Result.Size := First;
    Result.Prompt := Trim(Copy(Result.Prompt, P + 1, MaxInt));
  end;
  if Trim(Result.Prompt) = '' then raise EArgumentException.Create('Нужно описание изображения.');
  if Result.OutputFormat = 'png' then
    Result.Prompt := 'This is an RGBA image with transparency. ' + Result.Prompt +
      ' The background is transparent.';
end;

procedure ReferenceSize(const ABase64: string; out AWidth, AHeight: Integer);
var B: TBytes; P, N, Marker: Integer;
begin
  // Camera attachments are JPEG; a reused result may be PNG. Read the header without creating FMX objects in a worker.
  B := TNetEncoding.Base64String.DecodeStringToBytes(ABase64);
  if (Length(B) >= 24) and (B[0] = $89) and (B[1] = $50) and (B[2] = $4E) and (B[3] = $47) then
  begin
    // PNG: IHDR сразу после сигнатуры, ширина и высота — 4 байта big-endian со смещений 16 и 20
    AWidth := (Integer(B[16]) shl 24) or (Integer(B[17]) shl 16) or (Integer(B[18]) shl 8) or B[19];
    AHeight := (Integer(B[20]) shl 24) or (Integer(B[21]) shl 16) or (Integer(B[22]) shl 8) or B[23];
    if (AWidth > 0) and (AHeight > 0) then
      Exit;
  end;
  P := 2;
  while P + 8 < Length(B) do
  begin
    if B[P] <> $FF then Break;
    while (P < Length(B)) and (B[P] = $FF) do Inc(P);
    if P + 2 >= Length(B) then Break;
    Marker := B[P];
    Inc(P);
    N := B[P] * 256 + B[P + 1];
    if (N < 2) or (P + N > Length(B)) then Break;
    if Marker in [$C0, $C1, $C2] then
    begin
      if N < 8 then Break;
      AHeight := B[P + 3] * 256 + B[P + 4];
      AWidth := B[P + 5] * 256 + B[P + 6];
      Exit;
    end;
    Inc(P, N);
  end;
  raise EArgumentException.Create('Не удалось определить размер фото-образца.');
end;

function BuildImageJob(const AOptions: TImageGenerationOptions; ACapabilities: TJSONValue): string;
var
  W, H, MinW, MinH, MaxW, MaxH, P: Integer;
  Body: TJSONObject;
  Previews, Formats: TJSONArray;
  PreviewMode: string;
  FormatSupported: Boolean;
begin
  if Trim(AOptions.Prompt) = '' then
    raise EArgumentException.Create('Нужно описание изображения.');
  if (AOptions.OutputFormat <> 'jpeg') and (AOptions.OutputFormat <> 'png') then
    raise EArgumentException.Create('Поддерживаются jpeg и png.');
  if (ACapabilities <> nil) and
    (ACapabilities.TryGetValue<TJSONArray>('output_formats_by_mode.img_gen', Formats) or
     ACapabilities.TryGetValue<TJSONArray>('output_formats', Formats)) then
  begin
    FormatSupported := False;
    for var Format in Formats do
      if Format.Value = AOptions.OutputFormat then FormatSupported := True;
    if not FormatSupported then
      raise EArgumentException.Create('sd-server не поддерживает формат ' + AOptions.OutputFormat + '.');
  end;
  if (ACapabilities = nil) or
    not ACapabilities.TryGetValue<Integer>('limits.min_width', MinW) or
    not ACapabilities.TryGetValue<Integer>('limits.min_height', MinH) or
    not ACapabilities.TryGetValue<Integer>('limits.max_width', MaxW) or
    not ACapabilities.TryGetValue<Integer>('limits.max_height', MaxH) then
    raise EArgumentException.Create('sd-server не сообщил допустимые размеры.');
  W := 1024;
  H := 1024;
  if AOptions.Size <> '' then
  begin
    P := Pos('x', LowerCase(AOptions.Size));
    if (P = 0) or not TryStrToInt(Copy(AOptions.Size, 1, P - 1), W) or
      not TryStrToInt(Copy(AOptions.Size, P + 1, MaxInt), H) then
      raise EArgumentException.Create('Размер должен иметь вид 1024x1024.');
  end
  else if AOptions.ReferenceImage <> '' then
  begin
    ReferenceSize(AOptions.ReferenceImage, W, H);
    W := ((W + 16) div 32) * 32;
    H := ((H + 16) div 32) * 32;
  end;
  if (W < MinW) or (W > MaxW) or (H < MinH) or (H > MaxH) or
    (W mod 32 <> 0) or (H mod 32 <> 0) then
    raise EArgumentException.CreateFmt('Размер должен быть кратен 32: ширина %d–%d, высота %d–%d.',
      [MinW, MaxW, MinH, MaxH]);
  PreviewMode := 'none';
  if ACapabilities.TryGetValue<TJSONArray>('preview_modes', Previews) then
    for var V in Previews do
      if V.Value = 'proj' then PreviewMode := 'proj';
  Body := TJSONObject.Create;
  try
    Body.AddPair('prompt', AOptions.Prompt);
    if AOptions.Backend <> '' then Body.AddPair('image_backend', AOptions.Backend);
    Body.AddPair('width', TJSONNumber.Create(W));
    Body.AddPair('height', TJSONNumber.Create(H));
    Body.AddPair('batch_count', TJSONNumber.Create(1));
    Body.AddPair('output_format', AOptions.OutputFormat);
    Body.AddPair('output_compression', TJSONNumber.Create(85));
    Body.AddPair('preview', PreviewMode);
    Body.AddPair('preview_interval', TJSONNumber.Create(1));
    if AOptions.ReferenceImage <> '' then
      Body.AddPair('ref_images', TJSONArray.Create(TJSONString.Create(AOptions.ReferenceImage)));
    // sample_params deliberately absent: Turbo schedule/steps/CFG belong to the server.
    Result := Body.ToJSON;
  finally
    Body.Free;
  end;
end;

procedure ValidateGeneratedImage(const ABase64: string);
var B: TBytes; IsJpeg, IsPng: Boolean;
begin
  if (ABase64 = '') or (Length(ABase64) > ((MAX_GENERATED_BYTES + 2) div 3) * 4) then
    raise EArgumentException.Create('Недопустимый размер сгенерированного изображения (максимум 16 МБ).');
  B := TNetEncoding.Base64String.DecodeStringToBytes(ABase64);
  if (Length(B) < 8) or (Length(B) > MAX_GENERATED_BYTES) then
    raise EArgumentException.Create('Пустое или слишком большое изображение.');
  IsJpeg := (B[0] = $FF) and (B[1] = $D8) and
    (B[Length(B) - 2] = $FF) and (B[Length(B) - 1] = $D9);
  IsPng := (B[0] = 137) and (B[1] = 80) and (B[2] = 78) and (B[3] = 71) and
    (B[4] = 13) and (B[5] = 10) and (B[6] = 26) and (B[7] = 10);
  if not (IsJpeg or IsPng) then
    raise EArgumentException.Create('sd-server вернул изображение неизвестного формата.');
end;

function CompletedImage(AJob: TJSONValue): string;
var Items: TJSONArray;
begin
  Result := '';
  if not AJob.TryGetValue<TJSONArray>('result.images', Items) or (Items.Count <> 1) or
    not Items.Items[0].TryGetValue<string>('b64_json', Result) then
    raise EArgumentException.Create('В завершённой задаче нет изображения.');
  ValidateGeneratedImage(Result);
end;

end.
