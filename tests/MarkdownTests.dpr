program MarkdownTests;

{$APPTYPE CONSOLE}

uses
  System.SysUtils,
  uMarkdown in '..\src\shared\uMarkdown.pas';

procedure Check(AValue: Boolean; const AName: string);
begin
  if not AValue then
    raise Exception.Create(AName);
end;

function FindSpan(const ADoc: TMarkdownDoc; AStyle: TMdStyle; out ASpan: TMdSpan): Boolean;
var
  LSpan: TMdSpan;
begin
  for LSpan in ADoc.Spans do
    if AStyle in LSpan.Styles then
    begin
      ASpan := LSpan;
      Exit(True);
    end;
  Result := False;
end;

function SpanText(const ADoc: TMarkdownDoc; const ASpan: TMdSpan): string;
begin
  Result := Copy(ADoc.Text, ASpan.Start + 1, ASpan.Length);
end;

procedure TestInline;
var
  LDoc: TMarkdownDoc;
  LSpan: TMdSpan;
begin
  LDoc := ParseMarkdown('Это **важно** и *очень*, `x := 1`, ~~нет~~.');
  Check(LDoc.Text = 'Это важно и очень, x := 1, нет.', 'inline: text without markers');
  Check(FindSpan(LDoc, msBold, LSpan) and (SpanText(LDoc, LSpan) = 'важно'), 'inline: bold');
  Check(FindSpan(LDoc, msItalic, LSpan) and (SpanText(LDoc, LSpan) = 'очень'), 'inline: italic');
  Check(FindSpan(LDoc, msCode, LSpan) and (SpanText(LDoc, LSpan) = 'x := 1'), 'inline: code');
  Check(FindSpan(LDoc, msStrike, LSpan) and (SpanText(LDoc, LSpan) = 'нет'), 'inline: strike');
end;

procedure TestUnclosedAndSnakeCase;
var
  LDoc: TMarkdownDoc;
begin
  // ответ ещё печатается: незакрытая разметка остаётся буквальной
  LDoc := ParseMarkdown('Это **жир');
  Check(LDoc.Text = 'Это **жир', 'unclosed bold stays literal');
  Check(Length(LDoc.Spans) = 0, 'unclosed bold has no spans');
  LDoc := ParseMarkdown('имя snake_case_name и 2 * 3 * 4');
  Check(LDoc.Text = 'имя snake_case_name и 2 * 3 * 4', 'snake_case and spaced stars are not emphasis');
end;

procedure TestBlocks;
var
  LDoc: TMarkdownDoc;
  LSpan: TMdSpan;
begin
  LDoc := ParseMarkdown('# Заголовок' + #10 + 'текст' + #10 + '- один' + #10 + '- два' + #10 + '1. первый');
  Check(FindSpan(LDoc, msBold, LSpan) and (LSpan.Heading = 1) and (SpanText(LDoc, LSpan) = 'Заголовок'), 'heading');
  Check(LDoc.Text.Contains('• один'), 'bullet 1');
  Check(LDoc.Text.Contains('• два'), 'bullet 2');
  Check(LDoc.Text.Contains('1. первый'), 'ordered item');

  LDoc := ParseMarkdown('до' + #10 + '```pascal' + #10 + 'a := 1;' + #10 + '  b := 2;' + #10 + '```' + #10 + 'после');
  Check(LDoc.Text = 'до' + #10 + 'a := 1;' + #10 + '  b := 2;' + #10 + 'после', 'fenced code keeps lines and drops fences');
  Check(FindSpan(LDoc, msCode, LSpan) and (SpanText(LDoc, LSpan) = 'a := 1;'), 'fenced code span');

  LDoc := ParseMarkdown('```' + #10 + 'не закрыт');
  Check(LDoc.Text = 'не закрыт', 'unclosed fence is code to the end');
end;

procedure TestTableAndLink;
var
  LDoc: TMarkdownDoc;
  LSpan: TMdSpan;
begin
  LDoc := ParseMarkdown('| Имя | Кол |' + #10 + '|---|---|' + #10 + '| а | 10 |');
  Check(LDoc.Text.Contains('Имя │ Кол'), 'table header is aligned');
  Check(LDoc.Text.Contains('а   │ 10'), 'table row is aligned');
  Check(FindSpan(LDoc, msCode, LSpan), 'table is monospace');

  LDoc := ParseMarkdown('смотри [сайт](https://example.com/a) тут');
  Check(LDoc.Text = 'смотри сайт тут', 'link text only');
  Check(FindSpan(LDoc, msLink, LSpan) and (LSpan.Url = 'https://example.com/a') and
    (SpanText(LDoc, LSpan) = 'сайт'), 'link span carries url');
end;

procedure TestBreakTags;
var
  LDoc: TMarkdownDoc;
  LSpan: TMdSpan;
begin
  LDoc := ParseMarkdown('первая<br>вторая<BR/>третья<br />четвёртая');
  Check(LDoc.Text = 'первая' + #10 + 'вторая' + #10 + 'третья' + #10 + 'четвёртая', '<br> in plain text is a line break');

  // в блоке кода и во встроенном коде тег остаётся текстом
  LDoc := ParseMarkdown('```' + #10 + 'S := ''<br>'';' + #10 + '```');
  Check(LDoc.Text = 'S := ''<br>'';', '<br> inside fenced code is unchanged');
  LDoc := ParseMarkdown('пишите `<br>` для переноса');
  Check(LDoc.Text = 'пишите <br> для переноса', '<br> inside inline code is unchanged');
  Check(FindSpan(LDoc, msCode, LSpan) and (SpanText(LDoc, LSpan) = '<br>'), 'inline code span keeps <br>');
  LDoc := ParseMarkdown('\<br> не перенос');
  Check(LDoc.Text = '<br> не перенос', 'escaped <br> is literal');
end;

procedure TestLinkParentheses;
var
  LDoc: TMarkdownDoc;
  LSpan: TMdSpan;
begin
  LDoc := ParseMarkdown('[Delphi](https://en.wikipedia.org/wiki/Delphi_(software)) дальше');
  Check(LDoc.Text = 'Delphi дальше', 'nested parens: service parens are not shown');
  Check(FindSpan(LDoc, msLink, LSpan) and (LSpan.Url = 'https://en.wikipedia.org/wiki/Delphi_(software)'),
    'nested parens: full url');

  LDoc := ParseMarkdown('[a](https://example.com/x\)y) конец');
  Check(LDoc.Text = 'a конец', 'escaped paren: text');
  Check(FindSpan(LDoc, msLink, LSpan) and (LSpan.Url = 'https://example.com/x)y'), 'escaped paren: url');

  LDoc := ParseMarkdown('[a](https://example.com/p \(1\))!');
  Check(FindSpan(LDoc, msLink, LSpan) and (LSpan.Url = 'https://example.com/p'), 'url stops at space before title');

  LDoc := ParseMarkdown('[a](https://example.com/u "заголовок (1)")!');
  Check(LDoc.Text = 'a!', 'title is not shown');
  Check(FindSpan(LDoc, msLink, LSpan) and (LSpan.Url = 'https://example.com/u'), 'title is not part of url');

  LDoc := ParseMarkdown('[a](https://example.com/(без закрытия');
  Check(LDoc.Text = '[a](https://example.com/(без закрытия', 'unbalanced link stays literal');
  Check(Length(LDoc.Spans) = 0, 'unbalanced link has no spans');
end;

function FenceBlock(const ALanguage: string; ALines: Integer; const ALine: string = 'x = 1'): string;
var
  LIndex: Integer;
begin
  Result := '```' + ALanguage + #10;
  for LIndex := 1 to ALines do
    Result := Result + ALine + ' # ' + IntToStr(LIndex) + #10;
  Result := Result + '```';
end;

function SingleFile(const ADoc: TMarkdownDoc; out AName: string): string;
var
  LFiles: TArray<THiddenCodeFile>;
begin
  LFiles := BuildHiddenCodeFiles(ADoc);
  Check(Length(LFiles) = 1, 'ожидался один файл, получено ' + IntToStr(Length(LFiles)));
  AName := LFiles[0].Name;
  Result := LFiles[0].Text;
end;

procedure TestHiddenCode;
var
  LDoc: TMarkdownDoc;
  LFile, LName: string;
  LFiles: TArray<THiddenCodeFile>;
begin
  // короткий код остаётся в тексте
  LDoc := ParseMarkdown('Вот код:' + #10 + FenceBlock('python', 5));
  Check(Length(LDoc.Hidden) = 0, 'короткий код не скрывается');
  Check(LDoc.Text.Contains('x = 1 # 5'), 'короткий код виден');

  // ровно по границе строк: ещё виден, на одну больше — скрыт
  LDoc := ParseMarkdown(FenceBlock('python', CODE_INLINE_MAX_LINES));
  Check(Length(LDoc.Hidden) = 0, 'граница по строкам: код виден');
  LDoc := ParseMarkdown('Код:' + #10 + FenceBlock('python', CODE_INLINE_MAX_LINES + 1));
  Check(Length(LDoc.Hidden) = 1, 'длинный код скрыт');
  Check(not LDoc.Text.Contains('x = 1'), 'строки скрытого кода не попали в текст');
  Check(LDoc.Text.Contains('Код скрыт: ' + IntToStr(CODE_INLINE_MAX_LINES + 1) + ' строк'), 'в тексте заметка о скрытом коде');
  Check(LDoc.Text.StartsWith('Код:'), 'текст вокруг блока сохранён');

  // файл: имя по языку, содержимое — исходные строки
  LFile := SingleFile(LDoc, LName);
  Check(LName = 'code.py', 'имя файла для python');
  Check(LFile.StartsWith('x = 1 # 1' + #10) and LFile.EndsWith('x = 1 # ' + IntToStr(CODE_INLINE_MAX_LINES + 1) + #10),
    'файл содержит весь код');

  // по числу символов: мало строк, но длинные
  LDoc := ParseMarkdown(FenceBlock('python', 5, StringOfChar('a', 500)));
  Check(Length(LDoc.Hidden) = 1, 'длинные строки скрыты по числу символов');

  // блок без языка (вывод программы) не скрывается, а только сокращается
  LDoc := ParseMarkdown(FenceBlock('', OUTPUT_INLINE_MAX_LINES + 10, 'вывод'));
  Check(Length(LDoc.Hidden) = 0, 'вывод в файл не уходит');
  Check(LDoc.Text.Contains('вывод # ' + IntToStr(OUTPUT_PREVIEW_LINES)) and
    not LDoc.Text.Contains('вывод # ' + IntToStr(OUTPUT_PREVIEW_LINES + 1) + #10), 'показано только начало вывода');
  Check(LDoc.Text.Contains('ещё ' + IntToStr(OUTPUT_INLINE_MAX_LINES + 10 - OUTPUT_PREVIEW_LINES) + ' строк'), 'сколько строк скрыто');
  LDoc := ParseMarkdown(FenceBlock('', OUTPUT_INLINE_MAX_LINES, 'вывод'));
  Check(LDoc.Text.Contains('вывод # ' + IntToStr(OUTPUT_INLINE_MAX_LINES)), 'вывод на границе виден целиком');

  // два длинных блока одного языка: один файл с заголовками
  LDoc := ParseMarkdown(FenceBlock('python', 30, 'a = 1') + #10 + 'и ещё:' + #10 + FenceBlock('python', 30, 'b = 2'));
  Check(Length(LDoc.Hidden) = 2, 'два скрытых блока');
  LFile := SingleFile(LDoc, LName);
  Check(LName = 'code.py', 'один файл на язык');
  Check(LFile.Contains('# ----- Блок 1 из 2 (python) -----') and LFile.Contains('# ----- Блок 2 из 2 (python) -----'),
    'блоки разделены комментариями');
  Check(LFile.Contains('a = 1 # 30') and LFile.Contains('b = 2 # 30'), 'в файле оба блока');

  // РАЗНЫЕ языки не смешиваются: Python и SQL — два файла, каждый исполняем сам по себе
  LDoc := ParseMarkdown(FenceBlock('python', 30, 'a = 1') + #10 + FenceBlock('sql', 30, 'SELECT 1'));
  LFiles := BuildHiddenCodeFiles(LDoc);
  Check(Length(LFiles) = 2, 'Python и SQL — два файла');
  Check((LFiles[0].Name = 'code.py') and (LFiles[1].Name = 'code.sql'), 'имена по языкам, порядок появления');
  Check(LFiles[0].Text.Contains('a = 1 # 30') and not LFiles[0].Text.Contains('SELECT'), 'в code.py только Python');
  Check(LFiles[1].Text.Contains('SELECT 1 # 30') and not LFiles[1].Text.Contains('a = 1'), 'в code.sql только SQL');
  Check(not LFiles[0].Text.Contains('-----') and not LFiles[1].Text.Contains('-----'), 'один блок — без заголовков');
  Check(string.Join('|', HiddenCodeFileNames(LDoc)) = 'code.py|code.sql', 'имена для кнопок');

  // Python, JavaScript и снова Python: python-файл из двух блоков, js отдельно
  LDoc := ParseMarkdown(FenceBlock('python', 30, 'a = 1') + #10 + FenceBlock('js', 30, 'let b = 2;') + #10 +
    FenceBlock('python', 30, 'c = 3'));
  LFiles := BuildHiddenCodeFiles(LDoc);
  Check((Length(LFiles) = 2) and (LFiles[0].Name = 'code.py') and (LFiles[1].Name = 'code.js'), 'файлы py и js');
  Check(LFiles[0].Text.Contains('a = 1 # 30') and LFiles[0].Text.Contains('c = 3 # 30') and
    LFiles[0].Text.Contains('# ----- Блок 2 из 2 (python) -----') and not LFiles[0].Text.Contains('let b'), 'в py два блока без js');
  Check(LFiles[1].Text.Contains('let b = 2; # 30') and not LFiles[1].Text.Contains('-----'), 'в js один блок');

  // неизвестные языки собираются в явно текстовый документ с названиями языков
  LDoc := ParseMarkdown(FenceBlock('brainfuck', 30, '+++') + #10 + FenceBlock('cobol', 30, 'MOVE 1'));
  LFile := SingleFile(LDoc, LName);
  Check(LName = 'code.txt', 'неизвестные языки — code.txt');
  Check(LFile.Contains('(brainfuck)') and LFile.Contains('(cobol)') and LFile.Contains('+++ # 30') and
    LFile.Contains('MOVE 1 # 30'), 'в code.txt оба блока с названиями языков');
  Check(Length(BuildHiddenCodeFiles(ParseMarkdown('просто текст'))) = 0, 'без скрытого кода файлов нет');

  // ответ ещё печатается: незакрытый длинный блок тоже скрывается
  LDoc := ParseMarkdown('Пишу:' + #10 + '```python' + #10 + string.Join(#10, [
    'a1', 'a2', 'a3', 'a4', 'a5', 'a6', 'a7', 'a8', 'a9', 'a10', 'a11', 'a12', 'a13', 'a14', 'a15', 'a16', 'a17', 'a18',
    'a19', 'a20', 'a21', 'a22', 'a23', 'a24', 'a25', 'a26', 'a27']));
  Check((Length(LDoc.Hidden) = 1) and LDoc.Text.Contains('Код скрыт: 27 строк'), 'незакрытый длинный блок скрыт');
end;

procedure TestFences;
var
  LDoc: TMarkdownDoc;
  LInner, LSource: string;
  LIndex: Integer;
begin
  // внешнее ограждение из четырёх «`» с внутренним тройным: язык «markdown», внутренний блок остаётся содержимым
  LInner := '```python' + #10 + 'print(1)' + #10 + '```';
  LSource := '````markdown' + #10 + LInner;
  for LIndex := 1 to 24 do
    LSource := LSource + #10 + 'текст ' + IntToStr(LIndex);
  LSource := LSource + #10 + '````' + #10 + 'после';
  LDoc := ParseMarkdown(LSource);
  Check(Length(LDoc.Hidden) = 1, 'внешний блок скрыт целиком (27 строк)');
  Check(LDoc.Hidden[0].Language = 'markdown', 'язык не испорчен четвёртой кавычкой: ' + LDoc.Hidden[0].Language);
  Check(LDoc.Hidden[0].Text.StartsWith('```python' + #10 + 'print(1)' + #10 + '```' + #10 + 'текст 1'),
    'внутреннее тройное ограждение не закрыло блок');
  Check(LDoc.Hidden[0].Text.EndsWith('текст 24'), 'в экспортируемом блоке всё содержимое до внешнего закрытия');
  Check(LDoc.Text.EndsWith('после'), 'текст после внешнего блока сохранён');

  // короткий внешний блок виден как код вместе с внутренними ограждениями
  LDoc := ParseMarkdown('````markdown' + #10 + LInner + #10 + '````');
  Check(Length(LDoc.Hidden) = 0, 'короткий блок не скрывается');
  Check(LDoc.Text = '```python' + #10 + 'print(1)' + #10 + '```', 'внутренние ограждения показаны как текст кода: ' + LDoc.Text);

  // закрывающее ограждение: не короче открывающего; после него только пробелы
  LDoc := ParseMarkdown('````' + #10 + 'a' + #10 + '`````' + #10 + 'после');
  Check(LDoc.Text = 'a' + #10 + 'после', 'пять кавычек закрывают блок из четырёх');
  LDoc := ParseMarkdown('````' + #10 + 'a' + #10 + '```` x' + #10 + 'b' + #10 + '````');
  Check(LDoc.Text = 'a' + #10 + '```` x' + #10 + 'b', 'ограждение с текстом после него не закрывает блок');
  LDoc := ParseMarkdown('````' + #10 + 'a' + #10 + '```' + #10 + 'b' + #10 + '````  ');
  Check(LDoc.Text = 'a' + #10 + '```' + #10 + 'b', 'более короткое ограждение не закрывает, пробелы после закрывающего допустимы');

  // другой символ ограждения не закрывает
  LDoc := ParseMarkdown('~~~~' + #10 + 'a' + #10 + '````' + #10 + 'b' + #10 + '~~~~');
  Check(LDoc.Text = 'a' + #10 + '````' + #10 + 'b', 'тильды закрываются только тильдами');

  // «```code``` в тексте» — обычная строка с инлайн-кодом, а не начало блока
  LDoc := ParseMarkdown('```code``` в тексте' + #10 + 'дальше');
  Check((Length(LDoc.Hidden) = 0) and LDoc.Text.Contains('в тексте') and LDoc.Text.Contains('дальше'),
    'строка с тройными кавычками и текстом не открывает блок');
end;

begin
  try
    TestHiddenCode;
    TestFences;
    TestBreakTags;
    TestLinkParentheses;
    TestInline;
    TestUnclosedAndSnakeCase;
    TestBlocks;
    TestTableAndLink;
    Writeln('OK');
  except
    on E: Exception do
    begin
      Writeln('FAILED: ', E.Message);
      ExitCode := 1;
    end;
  end;
end.
