unit uMarkdown;

interface

type
  TMdStyle = (msBold, msItalic, msCode, msLink, msMuted, msStrike);
  TMdStyles = set of TMdStyle;

  /// <summary>Фрагмент итогового текста со своим оформлением; Start — с нуля, как в TTextRange.</summary>
  TMdSpan = record
    Start: Integer;
    Length: Integer;
    Styles: TMdStyles;
    /// <summary>0 — обычный текст, 1..3 — заголовок (1 — самый крупный).</summary>
    Heading: Integer;
    Url: string;
  end;

  /// <summary>Результат разбора: обычный текст без разметки и список оформленных фрагментов.</summary>
  /// <summary>Длинный блок кода, скрытый в тексте: его можно отдать пользователем файлом.</summary>
  TMdHiddenBlock = record
    Language: string;
    Text: string;
  end;

  TMarkdownDoc = record
    Text: string;
    Spans: TArray<TMdSpan>;
    /// <summary>Блоки кода, которые не поместились на экран и заменены в тексте строкой «Код скрыт».</summary>
    Hidden: TArray<TMdHiddenBlock>;
  end;

/// <summary>Разбирает markdown, который обычно выдаёт модель: заголовки, списки, цитаты, таблицы, блоки кода,
/// **жирный**, *курсив*, `код`, ~~зачёркнутый~~, [ссылки](url). Незакрытая разметка (ответ ещё печатается)
/// остаётся буквальным текстом, незакрытый блок кода считается кодом до конца.</summary>
function ParseMarkdown(const ASource: string): TMarkdownDoc;

/// <summary>Файл со скрытым кодом одного языка (или явно текстовый документ для неизвестных языков).</summary>
type
  THiddenCodeFile = record
    Name: string;
    Text: string;
    constructor Create(const AName, AText: string);
  end;

/// <summary>Имена файлов для скрытых блоков, по одному на язык (code.py, code.sql, …) в порядке появления.</summary>
function HiddenCodeFileNames(const ADoc: TMarkdownDoc): TArray<string>;
/// <summary>Файлы со скрытым кодом. Блоки разных языков НЕ смешиваются: у каждого расширения свой файл. Несколько блоков
/// одного языка идут в один файл с комментариями-разделителями; неизвестные языки собираются в code.txt с заголовками.</summary>
function BuildHiddenCodeFiles(const ADoc: TMarkdownDoc): TArray<THiddenCodeFile>;

const
  /// <summary>Блок кода с указанным языком длиннее этого (строк или символов) скрывается: примерно один экран телефона.</summary>
  CODE_INLINE_MAX_LINES = 25;
  CODE_INLINE_MAX_CHARS = 1800;
  /// <summary>Блок без языка (обычно вывод программы) длиннее этого показывается только началом.</summary>
  OUTPUT_INLINE_MAX_LINES = 30;
  OUTPUT_PREVIEW_LINES = 12;

implementation

uses
  System.SysUtils,
  System.StrUtils,
  System.Character,
  System.Classes,
  System.Generics.Collections;

type
  TMdBuilder = class
  private
    FText: TStringBuilder;
    FSpans: TList<TMdSpan>;
    FHidden: TList<TMdHiddenBlock>;
    FLineOpen: Boolean;
    FLastBlank: Boolean;
    procedure AddRun(const AText: string; AStyles: TMdStyles; AHeading: Integer; const AUrl: string);
    procedure NewLine;
    procedure BlankLine;
    procedure ParseInline(const S: string; AStyles: TMdStyles; AHeading: Integer; const AUrl: string);
    function TryLink(const S: string; AIndex: Integer; out ALabel, AUrl: string; out ANext: Integer): Boolean;
    function FindCloser(const S, AMarker: string; AFrom: Integer): Integer;
    procedure EmitTable(const ARows: TArray<TArray<string>>);
    procedure EmitFence(const AInfo: string; const ALines: TArray<string>);
  public
    constructor Create;
    destructor Destroy; override;
    function Build(const ASource: string): TMarkdownDoc;
  end;

const
  ESCAPABLE = '\`*_{}[]()#+-.!|~<>';
  RULE_LINE = '────────────────';

function StyleOfMarker(ALength: Integer; AChar: Char): TMdStyles;
begin
  if AChar = '~' then
    Exit([msStrike]);
  case ALength of
    1: Result := [msItalic];
    2: Result := [msBold];
  else
    Result := [msBold, msItalic];
  end;
end;

/// <summary>Длина тега <br>, <br/> или <br /> (без учёта регистра) с позиции AIndex; 0 — тут другой текст.</summary>
function BreakTagLength(const S: string; AIndex: Integer): Integer;
const
  TAGS: array[0..2] of string = ('<br>', '<br/>', '<br />');
var
  LTag: string;
begin
  Result := 0;
  if (AIndex > Length(S)) or (S[AIndex] <> '<') then
    Exit;
  for LTag in TAGS do
    if SameText(Copy(S, AIndex, Length(LTag)), LTag) then
      Exit(Length(LTag));
end;

/// <summary>Открывающее ограждение блока кода: три и больше «`» или «~» подряд. Информационная строка («python») идёт
/// после них; у «`»-ограждения в ней не может быть «`» (иначе это обычная строка с инлайн-кодом).</summary>
function ParseFenceOpen(const ATrim: string; out AChar: Char; out ALength: Integer; out AInfo: string): Boolean;
begin
  Result := False;
  ALength := 0;
  AInfo := '';
  if (ATrim = '') or not CharInSet(ATrim[1], ['`', '~']) then
    Exit;
  AChar := ATrim[1];
  while (ALength < Length(ATrim)) and (ATrim[ALength + 1] = AChar) do
    Inc(ALength);
  if ALength < 3 then
    Exit;
  AInfo := Trim(Copy(ATrim, ALength + 1, MaxInt));
  if (AChar = '`') and (Pos('`', AInfo) > 0) then
    Exit;
  Result := True;
end;

/// <summary>Закрывающее ограждение: тот же символ, не короче открывающего и после него только пробелы.</summary>
function IsFenceClose(const ATrim: string; AChar: Char; ALength: Integer): Boolean;
var
  LCount: Integer;
begin
  LCount := 0;
  while (LCount < Length(ATrim)) and (ATrim[LCount + 1] = AChar) do
    Inc(LCount);
  Result := (LCount >= ALength) and (LCount = Length(ATrim));
end;

function IsWordChar(AChar: Char): Boolean;
begin
  Result := AChar.IsLetterOrDigit;
end;

function IsRuleLine(const ALine: string): Boolean;
var
  LTrim: string;
  LChar: Char;
  LIndex: Integer;
begin
  LTrim := Trim(ALine);
  Result := False;
  if Length(LTrim) < 3 then
    Exit;
  LChar := LTrim[1];
  if not CharInSet(LChar, ['-', '*', '_']) then
    Exit;
  for LIndex := 1 to Length(LTrim) do
    if (LTrim[LIndex] <> LChar) and (LTrim[LIndex] <> ' ') then
      Exit;
  Result := True;
end;

function IsTableSeparator(const ALine: string): Boolean;
var
  LTrim: string;
  LIndex: Integer;
  LDash: Boolean;
begin
  Result := False;
  LTrim := Trim(ALine);
  if (LTrim = '') or (LTrim[1] <> '|') then
    Exit;
  LDash := False;
  for LIndex := 1 to Length(LTrim) do
    case LTrim[LIndex] of
      '-': LDash := True;
      '|', ':', ' ': ;
    else
      Exit;
    end;
  Result := LDash;
end;

function SplitCells(const ALine: string): TArray<string>;
var
  LTrim: string;
  LParts: TArray<string>;
  LIndex: Integer;
begin
  LTrim := Trim(ALine);
  if LTrim.StartsWith('|') then
    LTrim := LTrim.Substring(1);
  if LTrim.EndsWith('|') then
    LTrim := LTrim.Substring(0, Length(LTrim) - 1);
  LParts := LTrim.Split(['|']);
  SetLength(Result, Length(LParts));
  for LIndex := 0 to High(LParts) do
    Result[LIndex] := Trim(LParts[LIndex]).Replace('**', '').Replace('`', '');
end;

{ TMdBuilder }

constructor TMdBuilder.Create;
begin
  inherited Create;
  FText := TStringBuilder.Create;
  FSpans := TList<TMdSpan>.Create;
  FHidden := TList<TMdHiddenBlock>.Create;
end;

destructor TMdBuilder.Destroy;
begin
  FHidden.Free;
  FSpans.Free;
  FText.Free;
  inherited;
end;

procedure TMdBuilder.AddRun(const AText: string; AStyles: TMdStyles; AHeading: Integer; const AUrl: string);
var
  LSpan: TMdSpan;
begin
  if AText = '' then
    Exit;
  if (AStyles <> []) or (AHeading > 0) or (AUrl <> '') then
  begin
    LSpan.Start := FText.Length;
    LSpan.Length := Length(AText);
    LSpan.Styles := AStyles;
    LSpan.Heading := AHeading;
    LSpan.Url := AUrl;
    FSpans.Add(LSpan);
  end;
  FText.Append(AText);
  FLineOpen := True;
  FLastBlank := False;
end;

procedure TMdBuilder.NewLine;
begin
  // Переход на следующую строку блока: перед первой строкой текста перевод не нужен
  if FText.Length > 0 then
    FText.Append(#10);
  FLineOpen := False;
  FLastBlank := False;
end;

procedure TMdBuilder.BlankLine;
begin
  // Подряд идущие пустые строки схлопываем в одну, пустые строки в начале не нужны
  if (FText.Length = 0) or FLastBlank then
    Exit;
  FText.Append(#10);
  FLastBlank := True;
  FLineOpen := False;
end;

function TMdBuilder.TryLink(const S: string; AIndex: Integer; out ALabel, AUrl: string;
  out ANext: Integer): Boolean;
var
  LClose: Integer;
  LPos: Integer;
  LDepth: Integer;
  LChar: Char;
  LTarget: string;
  LInTitle: Boolean;
  LFound: Boolean;
begin
  Result := False;
  LClose := PosEx(']', S, AIndex + 1);
  if (LClose <= AIndex + 1) or (LClose >= Length(S)) or (S[LClose + 1] <> '(') then
    Exit;

  // Адрес читаем по символам: скобки внутри него парные (wiki/Delphi_(software)), \( и \) — просто символы,
  // первая непарная «)» закрывает ссылку; после пробела идёт необязательный заголовок, его пропускаем
  LPos := LClose + 2;
  LDepth := 0;
  LTarget := '';
  LInTitle := False;
  LFound := False;
  while LPos <= Length(S) do
  begin
    LChar := S[LPos];
    if (LChar = '\') and (LPos < Length(S)) and (Pos(S[LPos + 1], ESCAPABLE) > 0) then
    begin
      if not LInTitle then
        LTarget := LTarget + S[LPos + 1];
      Inc(LPos, 2);
      Continue;
    end;
    if LChar = '(' then
      Inc(LDepth)
    else if LChar = ')' then
    begin
      if LDepth = 0 then
      begin
        LFound := True;
        Break;
      end;
      Dec(LDepth);
    end
    else if (LChar = ' ') or (LChar = #9) then
    begin
      if LTarget <> '' then
        LInTitle := True;
      Inc(LPos);
      Continue;
    end;
    if not LInTitle then
      LTarget := LTarget + LChar;
    Inc(LPos);
  end;
  if (not LFound) or (LTarget = '') then
    Exit;

  ALabel := Copy(S, AIndex + 1, LClose - AIndex - 1);
  AUrl := LTarget;
  ANext := LPos + 1;
  Result := True;
end;

function TMdBuilder.FindCloser(const S, AMarker: string; AFrom: Integer): Integer;
var
  LPos: Integer;
  LBefore: Char;
  LAfter: Char;
  LChar: Char;
begin
  Result := 0;
  LChar := AMarker[1];
  LPos := PosEx(AMarker, S, AFrom);
  while LPos > 0 do
  begin
    LBefore := S[LPos - 1];
    if LPos + Length(AMarker) <= Length(S) then
      LAfter := S[LPos + Length(AMarker)]
    else
      LAfter := ' ';
    // закрывающий маркер не стоит после пробела; для «_» после него не должно быть буквы (snake_case);
    // одиночный маркер не должен быть частью двойного
    if (LBefore <> ' ') and (LBefore <> #10) and
       not ((LChar = '_') and IsWordChar(LAfter)) and
       not ((Length(AMarker) = 1) and ((LBefore = LChar) or (LAfter = LChar))) then
      Exit(LPos);
    LPos := PosEx(AMarker, S, LPos + 1);
  end;
end;

procedure TMdBuilder.ParseInline(const S: string; AStyles: TMdStyles; AHeading: Integer; const AUrl: string);
var
  LIndex: Integer;
  LLength: Integer;
  LRun: string;
  LChar: Char;
  LEnd: Integer;
  LCount: Integer;
  LMarker: string;
  LCloser: Integer;
  LLabel: string;
  LLinkUrl: string;
  LNext: Integer;
  LPrev: Char;
  LAfter: Char;
  LBreak: Integer;

  procedure Flush;
  begin
    if LRun <> '' then
    begin
      AddRun(LRun, AStyles, AHeading, AUrl);
      LRun := '';
    end;
  end;

begin
  LLength := Length(S);
  LIndex := 1;
  LRun := '';
  while LIndex <= LLength do
  begin
    LChar := S[LIndex];

    // \* и другие экранированные символы
    if (LChar = '\') and (LIndex < LLength) and (Pos(S[LIndex + 1], ESCAPABLE) > 0) then
    begin
      LRun := LRun + S[LIndex + 1];
      Inc(LIndex, 2);
      Continue;
    end;

    // <br> — перенос строки; в блоках кода и `коде` сюда не попадаем, там тег остаётся текстом
    LBreak := BreakTagLength(S, LIndex);
    if LBreak > 0 then
    begin
      LRun := LRun + #10;
      Inc(LIndex, LBreak);
      Continue;
    end;

    // `код`: внутри разметка не разбирается
    if LChar = '`' then
    begin
      LEnd := PosEx('`', S, LIndex + 1);
      if LEnd > LIndex + 1 then
      begin
        Flush;
        AddRun(Copy(S, LIndex + 1, LEnd - LIndex - 1), AStyles + [msCode], AHeading, AUrl);
        LIndex := LEnd + 1;
        Continue;
      end;
    end;

    // [текст](ссылка)
    if (LChar = '[') and (AUrl = '') and TryLink(S, LIndex, LLabel, LLinkUrl, LNext) then
    begin
      Flush;
      ParseInline(LLabel, AStyles + [msLink], AHeading, LLinkUrl);
      LIndex := LNext;
      Continue;
    end;

    // ** __ * _ ~~
    if CharInSet(LChar, ['*', '_', '~']) then
    begin
      LCount := 1;
      while (LIndex + LCount <= LLength) and (S[LIndex + LCount] = LChar) do
        Inc(LCount);
      if LIndex > 1 then
        LPrev := S[LIndex - 1]
      else
        LPrev := ' ';
      if LIndex + LCount <= LLength then
        LAfter := S[LIndex + LCount]
      else
        LAfter := ' ';

      if (LCount <= 3) and (LAfter <> ' ') and (LAfter <> #10) and
         not ((LChar = '~') and (LCount <> 2)) and
         not ((LChar = '_') and IsWordChar(LPrev)) then
      begin
        LMarker := StringOfChar(LChar, LCount);
        LCloser := FindCloser(S, LMarker, LIndex + LCount + 1);
        if LCloser > 0 then
        begin
          Flush;
          ParseInline(Copy(S, LIndex + LCount, LCloser - LIndex - LCount),
            AStyles + StyleOfMarker(LCount, LChar), AHeading, AUrl);
          LIndex := LCloser + LCount;
          Continue;
        end;
      end;
      // не разметка — выводим символы как есть
      LRun := LRun + StringOfChar(LChar, LCount);
      Inc(LIndex, LCount);
      Continue;
    end;

    LRun := LRun + LChar;
    Inc(LIndex);
  end;
  Flush;
end;

procedure TMdBuilder.EmitFence(const AInfo: string; const ALines: TArray<string>);
var
  LLanguage: string;
  LSpace: Integer;
  LChars: Integer;
  LIndex: Integer;
  LBlock: TMdHiddenBlock;
begin
  // язык — первое слово после ```: «python», «py title=…» и т. п.
  LLanguage := Trim(AInfo);
  LSpace := Pos(' ', LLanguage);
  if LSpace > 0 then
    LLanguage := Copy(LLanguage, 1, LSpace - 1);
  LLanguage := LowerCase(LLanguage);

  LChars := 0;
  for LIndex := 0 to High(ALines) do
    Inc(LChars, Length(ALines[LIndex]) + 1);

  // Длинный код в чате не нужен: оставляем строку-заметку, а сам код отдаётся файлом (см. BuildHiddenCodeFiles)
  if (LLanguage <> '') and ((Length(ALines) > CODE_INLINE_MAX_LINES) or (LChars > CODE_INLINE_MAX_CHARS)) then
  begin
    LBlock.Language := LLanguage;
    LBlock.Text := string.Join(#10, ALines);
    FHidden.Add(LBlock);
    NewLine;
    AddRun(Format('▸ Код скрыт: %d строк, он в файле ниже', [Length(ALines)]), [msMuted, msItalic], 0, '');
    Exit;
  end;

  // Длинный вывод без языка: только начало, остальное доступно через «Копировать»
  if (LLanguage = '') and (Length(ALines) > OUTPUT_INLINE_MAX_LINES) then
  begin
    for LIndex := 0 to OUTPUT_PREVIEW_LINES - 1 do
    begin
      NewLine;
      AddRun(ALines[LIndex].Replace(#9, '    '), [msCode], 0, '');
    end;
    NewLine;
    AddRun(Format('… ещё %d строк (полный текст копируется долгим нажатием)', [Length(ALines) - OUTPUT_PREVIEW_LINES]),
      [msMuted, msItalic], 0, '');
    Exit;
  end;

  for LIndex := 0 to High(ALines) do
  begin
    NewLine;
    AddRun(ALines[LIndex].Replace(#9, '    '), [msCode], 0, '');
  end;
end;

procedure TMdBuilder.EmitTable(const ARows: TArray<TArray<string>>);
var
  LWidths: TArray<Integer>;
  LRow: TArray<string>;
  LRowIndex: Integer;
  LColumn: Integer;
  LLine: string;
  LCell: string;
  LColumns: Integer;
begin
  // Таблица выводится моноширинным текстом: выровненные столбцы читаются и на узком экране
  LColumns := 0;
  for LRow in ARows do
    if Length(LRow) > LColumns then
      LColumns := Length(LRow);
  SetLength(LWidths, LColumns);
  for LRow in ARows do
    for LColumn := 0 to High(LRow) do
      if Length(LRow[LColumn]) > LWidths[LColumn] then
        LWidths[LColumn] := Length(LRow[LColumn]);

  for LRowIndex := 0 to High(ARows) do
  begin
    LRow := ARows[LRowIndex];
    LLine := '';
    for LColumn := 0 to LColumns - 1 do
    begin
      if LColumn < Length(LRow) then
        LCell := LRow[LColumn]
      else
        LCell := '';
      if LColumn > 0 then
        LLine := LLine + ' │ ';
      LLine := LLine + LCell + StringOfChar(' ', LWidths[LColumn] - Length(LCell));
    end;
    NewLine;
    if LRowIndex = 0 then
      AddRun(TrimRight(LLine), [msCode, msBold], 0, '')
    else
      AddRun(TrimRight(LLine), [msCode], 0, '');
    if LRowIndex = 0 then
    begin
      LLine := '';
      for LColumn := 0 to LColumns - 1 do
      begin
        if LColumn > 0 then
          LLine := LLine + '─┼─';
        LLine := LLine + StringOfChar('─', LWidths[LColumn]);
      end;
      NewLine;
      AddRun(LLine, [msCode, msMuted], 0, '');
    end;
  end;
end;

function TMdBuilder.Build(const ASource: string): TMarkdownDoc;
var
  LSource: string;
  LLines: TArray<string>;
  LIndex: Integer;
  LLine: string;
  LTrim: string;
  LFenceChar: Char;
  LFenceLength: Integer;
  LFenceInfo: string;
  LFenceLines: TArray<string>;
  LLevel: Integer;
  LContent: string;
  LIndent: Integer;
  LRest: string;
  LRows: TArray<TArray<string>>;
  LDigits: Integer;
  LSpan: TMdSpan;
begin
  LSource := ASource.Replace(#13#10, #10).Replace(#13, #10);
  LLines := LSource.Split([#10]);
  LIndex := 0;
  while LIndex < Length(LLines) do
  begin
    LLine := LLines[LIndex];
    LTrim := Trim(LLine);

    // ограждение блока кода: собираем строки до закрывающего ограждения (или до конца текста — ответ ещё печатается)
    if ParseFenceOpen(LTrim, LFenceChar, LFenceLength, LFenceInfo) then
    begin
      LFenceLines := nil;
      Inc(LIndex);
      while (LIndex < Length(LLines)) and not IsFenceClose(Trim(LLines[LIndex]), LFenceChar, LFenceLength) do
      begin
        LFenceLines := LFenceLines + [LLines[LIndex]];
        Inc(LIndex);
      end;
      if LIndex < Length(LLines) then
        Inc(LIndex);
      EmitFence(LFenceInfo, LFenceLines);
      Continue;
    end;

    if LTrim = '' then
    begin
      BlankLine;
      Inc(LIndex);
      Continue;
    end;

    // таблица: строка с «|», за которой идёт строка-разделитель
    if LTrim.StartsWith('|') and (LIndex + 1 < Length(LLines)) and IsTableSeparator(LLines[LIndex + 1]) then
    begin
      LRows := nil;
      LRows := LRows + [SplitCells(LLine)];
      Inc(LIndex, 2);
      while (LIndex < Length(LLines)) and Trim(LLines[LIndex]).StartsWith('|') do
      begin
        LRows := LRows + [SplitCells(LLines[LIndex])];
        Inc(LIndex);
      end;
      EmitTable(LRows);
      Continue;
    end;

    // горизонтальная линия
    if IsRuleLine(LLine) then
    begin
      NewLine;
      AddRun(RULE_LINE, [msMuted], 0, '');
      Inc(LIndex);
      Continue;
    end;

    // заголовок
    LLevel := 0;
    while (LLevel < Length(LTrim)) and (LTrim[LLevel + 1] = '#') do
      Inc(LLevel);
    if (LLevel >= 1) and (LLevel <= 6) and (Length(LTrim) > LLevel) and (LTrim[LLevel + 1] = ' ') then
    begin
      LContent := Trim(Copy(LTrim, LLevel + 2, MaxInt)).TrimRight(['#', ' ']);
      if LLevel > 3 then
        LLevel := 3;
      BlankLine;
      NewLine;
      ParseInline(LContent, [msBold], LLevel, '');
      Inc(LIndex);
      Continue;
    end;

    // цитата
    if LTrim.StartsWith('>') then
    begin
      LContent := Trim(Copy(LTrim, 2, MaxInt));
      NewLine;
      AddRun('▎ ', [msMuted], 0, '');
      ParseInline(LContent, [msMuted], 0, '');
      Inc(LIndex);
      Continue;
    end;

    // отступ и маркер списка
    LIndent := 0;
    while (LIndent < Length(LLine)) and CharInSet(LLine[LIndent + 1], [' ', #9]) do
      Inc(LIndent);
    LRest := Copy(LLine, LIndent + 1, MaxInt);
    if (Length(LRest) > 1) and CharInSet(LRest[1], ['-', '*', '+']) and (LRest[2] = ' ') then
    begin
      NewLine;
      if LIndent > 0 then
        AddRun(StringOfChar(' ', (LIndent div 2) * 2 + 2) + '◦ ', [], 0, '')
      else
        AddRun('• ', [], 0, '');
      ParseInline(Trim(Copy(LRest, 3, MaxInt)), [], 0, '');
      Inc(LIndex);
      Continue;
    end;
    LDigits := 0;
    while (LDigits < Length(LRest)) and CharInSet(LRest[LDigits + 1], ['0'..'9']) do
      Inc(LDigits);
    if (LDigits > 0) and (Length(LRest) > LDigits + 1) and CharInSet(LRest[LDigits + 1], ['.', ')']) and
       (LRest[LDigits + 2] = ' ') then
    begin
      NewLine;
      AddRun(StringOfChar(' ', (LIndent div 2) * 2) + Copy(LRest, 1, LDigits) + '. ', [], 0, '');
      ParseInline(Trim(Copy(LRest, LDigits + 3, MaxInt)), [], 0, '');
      Inc(LIndex);
      Continue;
    end;

    // обычная строка абзаца
    NewLine;
    ParseInline(LLine, [], 0, '');
    Inc(LIndex);
  end;

  // Хвостовые переводы строк не нужны (в фрагментах их нет)
  Result.Text := FText.ToString.TrimRight([#10]);
  Result.Hidden := FHidden.ToArray;
  Result.Spans := nil;
  for LSpan in FSpans do
    if LSpan.Start + LSpan.Length <= Length(Result.Text) then
      Result.Spans := Result.Spans + [LSpan];
end;

constructor THiddenCodeFile.Create(const AName, AText: string);
begin
  Name := AName;
  Text := AText;
end;

procedure LanguageFileInfo(const ALanguage: string; out AExtension, ACommentPrefix: string);
begin
  AExtension := 'txt';
  ACommentPrefix := '# ';
  if (ALanguage = 'python') or (ALanguage = 'py') or (ALanguage = 'python3') then
    AExtension := 'py'
  else if (ALanguage = 'javascript') or (ALanguage = 'js') then
  begin
    AExtension := 'js';
    ACommentPrefix := '// ';
  end
  else if (ALanguage = 'typescript') or (ALanguage = 'ts') then
  begin
    AExtension := 'ts';
    ACommentPrefix := '// ';
  end
  else if (ALanguage = 'pascal') or (ALanguage = 'delphi') then
  begin
    AExtension := 'pas';
    ACommentPrefix := '// ';
  end
  else if ALanguage = 'sql' then
  begin
    AExtension := 'sql';
    ACommentPrefix := '-- ';
  end
  else if (ALanguage = 'bash') or (ALanguage = 'sh') or (ALanguage = 'shell') then
    AExtension := 'sh';
end;

function HiddenCodeFileNames(const ADoc: TMarkdownDoc): TArray<string>;
var
  LIndex: Integer;
  LExtension: string;
  LPrefix: string;
  LName: string;
begin
  Result := nil;
  for LIndex := 0 to High(ADoc.Hidden) do
  begin
    LanguageFileInfo(ADoc.Hidden[LIndex].Language, LExtension, LPrefix);
    LName := 'code.' + LExtension;
    if not MatchText(LName, Result) then
      Result := Result + [LName];
  end;
end;

function BuildHiddenCodeFiles(const ADoc: TMarkdownDoc): TArray<THiddenCodeFile>;
var
  LNames: TArray<string>;
  LFile: Integer;
  LIndex: Integer;
  LExtension: string;
  LPrefix: string;
  LTotal: Integer;
  LNumber: Integer;
  LText: string;
begin
  Result := nil;
  LNames := HiddenCodeFileNames(ADoc);
  for LFile := 0 to High(LNames) do
  begin
    // блоки этого файла: тот же расширение; номер блока считаем внутри файла
    LTotal := 0;
    for LIndex := 0 to High(ADoc.Hidden) do
    begin
      LanguageFileInfo(ADoc.Hidden[LIndex].Language, LExtension, LPrefix);
      if 'code.' + LExtension = LNames[LFile] then
        Inc(LTotal);
    end;
    LText := '';
    LNumber := 0;
    for LIndex := 0 to High(ADoc.Hidden) do
    begin
      LanguageFileInfo(ADoc.Hidden[LIndex].Language, LExtension, LPrefix);
      if 'code.' + LExtension <> LNames[LFile] then
        Continue;
      Inc(LNumber);
      // при нескольких блоках каждый получает заголовок-комментарий, чтобы файл читался как есть
      if LTotal > 1 then
      begin
        if LNumber > 1 then
          LText := LText + #10;
        LText := LText + LPrefix + Format('----- Блок %d из %d (%s) -----', [LNumber, LTotal,
          ADoc.Hidden[LIndex].Language]) + #10;
      end;
      LText := LText + ADoc.Hidden[LIndex].Text + #10;
    end;
    Result := Result + [THiddenCodeFile.Create(LNames[LFile], LText)];
  end;
end;

function ParseMarkdown(const ASource: string): TMarkdownDoc;
var
  LBuilder: TMdBuilder;
begin
  LBuilder := TMdBuilder.Create;
  try
    Result := LBuilder.Build(ASource);
  finally
    LBuilder.Free;
  end;
end;

end.
