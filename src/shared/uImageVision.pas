unit uImageVision;

interface

uses
  System.SysUtils;

/// <summary>Делает из картинки (JPEG, PNG, WebP, GIF) уменьшенный JPEG для модели: сторона до MAX_PHOTO_SIDE, в формате
/// вложения чата. Возвращает base64 или пустую строку, если картинку не удалось декодировать или она слишком велика.
/// Главный поток (использует FMX).</summary>
function MakeVisionJpegBase64(const ABytes: TBytes): string;

implementation

uses
  System.Classes,
  System.Math,
  System.NetEncoding,
  FMX.Graphics,
  FMX.Surfaces,
  uChatVision,
  uImageHeader;

function MakeVisionJpegBase64(const ABytes: TBytes): string;
var
  LStream: TBytesStream;
  LBitmap: TBitmap;
  LSurface: TBitmapSurface;
  LOutput: TMemoryStream;
  LParams: TBitmapCodecSaveParams;
  LSide: Integer;
  LScale: Single;
begin
  Result := '';
  try
    // размер проверяем по заголовку: гигантская картинка не должна декодироваться целиком
    EnsureDecodable(ABytes);
    LStream := TBytesStream.Create(ABytes);
    try
      LBitmap := TBitmap.Create;
      try
        // Размер уже проверен по заголовку (не больше MAX_DECODE_PIXELS), поэтому полное декодирование безопасно
        LBitmap.LoadFromStream(LStream);
        LSide := Max(LBitmap.Width, LBitmap.Height);
        if LSide > MAX_PHOTO_SIDE then
        begin
          LScale := MAX_PHOTO_SIDE / LSide;
          LBitmap.Resize(Max(1, Round(LBitmap.Width * LScale)), Max(1, Round(LBitmap.Height * LScale)));
        end;
        LSurface := TBitmapSurface.Create;
        try
          LSurface.Assign(LBitmap);
          LOutput := TMemoryStream.Create;
          try
            LParams.Quality := PHOTO_JPEG_QUALITY;
            if TBitmapCodecManager.SaveToStream(LOutput, LSurface, '.jpg', @LParams) then
            begin
              Result := TNetEncoding.Base64String.EncodeBytesToString(LOutput.Memory, LOutput.Size);
              // не подходит под ограничения вложения чата (JPEG до 2 МБ): отдавать модели нечего
              ValidateChatImage(Result);
            end;
          finally
            LOutput.Free;
          end;
        finally
          LSurface.Free;
        end;
      finally
        LBitmap.Free;
      end;
    finally
      LStream.Free;
    end;
  except
    Result := '';
  end;
end;

end.
