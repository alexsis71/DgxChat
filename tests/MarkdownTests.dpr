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

begin
  try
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
