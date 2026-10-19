#!/usr/bin/env python3
"""Сравнение моделей на одном наборе задач, похожих на то, что спрашивают в DgxChat.

Запускается на DGX (локальный vLLM без ключа). Модели прогоняются ПО ОЧЕРЕДИ, одновременная работа не нужна:
результаты каждой сохраняются в JSON, потом сравниваются (--compare). Автопроверки есть у большинства задач
(числа, формат, код выполняется в песочнице DgxChat); остальное смотрится глазами по сохранённым ответам.

  python3 model_compare.py run --tag flash-next --url http://127.0.0.1:8002/v1 --model qwen3.8-flash-next
  python3 model_compare.py run --tag qwen36-35b --url http://127.0.0.1:8003/v1 --model qwen3.6-35b-a3b
  python3 model_compare.py compare results/flash-next.json results/qwen36-35b.json
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.request

SANDBOX_URL = os.environ.get("SANDBOX_URL", "http://10.8.0.10:8020/run")
SANDBOX_TOKEN_FILE = os.path.expanduser(os.environ.get("SANDBOX_TOKEN_FILE", "~/.config/dgx-sandbox/token"))


# ------------------------------------------------------------------------------------------------ проверки
def words(text):
    return re.findall(r"[\w'-]+", text, re.UNICODE)


def extract_code(text):
    m = re.search(r"```(?:python|py)?\n(.*?)```", text, re.S)
    return m.group(1) if m else None


def run_in_sandbox(code):
    token = open(SANDBOX_TOKEN_FILE).read().strip()
    req = urllib.request.Request(SANDBOX_URL, json.dumps({"code": code}).encode(),
                                 {"Authorization": "Bearer " + token, "Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def code_check(tests):
    def check(answer):
        code = extract_code(answer)
        if not code:
            return False, "нет блока кода"
        res = run_in_sandbox(code + "\n\n" + tests + "\nprint('OK')\n")
        ok = res.get("status") == "ok" and "OK" in res.get("stdout", "")
        return ok, "код прошёл тесты" if ok else ("ошибка: " + (res.get("stderr") or res.get("stdout") or res.get("status"))[-160:])
    return check


def number_check(expected, tolerance=0.0):
    def check(answer):
        nums = [float(n.replace(" ", "").replace(" ", "").replace(",", "."))
                for n in re.findall(r"\d[\d\s ]*(?:[.,]\d+)?", answer)]
        ok = any(abs(n - expected) <= tolerance for n in nums)
        return ok, "найдено %s" % expected if ok else "ожидалось %s, числа в ответе: %s" % (expected, nums[:6])
    return check


def check_list_format(answer):
    lines = [l for l in answer.strip().splitlines() if l.strip()]
    items = [l for l in lines if re.match(r"\s*\d+[.)]\s+\S", l)]
    if len(items) != 3 or len(lines) != 3:
        return False, "строк %d, пунктов %d (нужно ровно 3 и ничего лишнего)" % (len(lines), len(items))
    long_items = [l for l in items if len(words(re.sub(r"^\s*\d+[.)]\s*", "", l))) > 8]
    return (not long_items), "ok" if not long_items else "пункт длиннее 8 слов"


def check_summary(answer):
    n = len(words(answer))
    sentences = len([s for s in re.split(r"[.!?]+", answer.strip()) if s.strip()])
    return (n <= 20 and sentences == 1), "слов %d, предложений %d" % (n, sentences)


def check_json(answer):
    m = re.search(r"\{.*\}", answer, re.S)
    if not m:
        return False, "нет JSON"
    try:
        d = json.loads(m.group(0))
    except ValueError as e:
        return False, "невалидный JSON: %s" % e
    want = {"order_id": 4512, "date": "2026-09-03", "amount": 12480.5, "city": "Казань"}
    bad = [k for k, v in want.items() if (abs(float(d.get(k, -1)) - v) > 0.001 if isinstance(v, (int, float)) else d.get(k) != v)]
    return (not bad and "client" in d), "ok" if not bad else "неверные поля: %s" % bad


def check_no_hallucination(answer):
    a = answer.lower()
    ok = any(w in a for w in ("не существует", "нет такой", "нет функции", "отсутствует", "такой функции нет", "не найд"))
    return ok, "признала, что функции нет" if ok else "возможно, выдумала API"


def check_letter(answer):
    s = len([x for x in re.split(r"[.!?]+", answer.strip()) if x.strip()])
    return (4 <= s <= 7 and "извин" in answer.lower()), "предложений %d" % s


def contains(word):
    return lambda answer: (word in answer.lower(), "есть «%s»" % word if word in answer.lower() else "нет «%s»" % word)


PARAGRAPH = ("Компания «Север» открыла новый склад площадью двенадцать тысяч квадратных метров в пригороде Казани. "
             "Склад рассчитан на хранение электроники и бытовой техники, а его автоматизированная система позволяет "
             "обрабатывать до пяти тысяч заказов в сутки. Проект стоил около полумиллиарда рублей и создал сто сорок "
             "рабочих мест. Руководство рассчитывает окупить вложения за четыре года.")

TASKS = [
    ("explain-index", "Объясни, чем индекс в базе данных ускоряет поиск. 5-6 предложений.", lambda a: (len(a) < 1400 and "индекс" in a.lower(), "длина %d" % len(a))),
    ("compound", "Сколько будет 350000 рублей под 7% годовых со сложным процентом за 5 лет? Ответь одним числом в рублях, округлив до рубля.", number_check(round(350000 * 1.07 ** 5), 1)),
    ("factorial-digits", "Чему равна сумма цифр числа 100!? Ответь только числом.", number_check(648)),
    ("puzzle", "У Ани в 2 раза больше яблок, чем у Бори, а у Бори на 6 меньше, чем у Вити. Всего у троих 54 яблока. Сколько яблок у Ани? Ответь числом.", number_check(24)),
    ("weekday", "Какой день недели был 1 января 2000 года? Ответь одним словом.", contains("суббота")),
    ("code-dedupe", "Напиши на Python функцию dedupe(items), которая убирает дубликаты, сохраняя порядок первого появления. Только код в одном блоке ```python.",
     code_check("assert dedupe([3,1,3,2,1])==[3,1,2]\nassert dedupe([])==[]\nassert dedupe(list('abca'))==list('abc')")),
    ("code-roman", "Напиши на Python функцию to_roman(n) для чисел 1..3999, переводящую в римские цифры. Только код в одном блоке ```python.",
     code_check("assert to_roman(4)=='IV'\nassert to_roman(9)=='IX'\nassert to_roman(14)=='XIV'\nassert to_roman(1994)=='MCMXCIV'\nassert to_roman(3999)=='MMMCMXCIX'")),
    ("format-list", "Назови ровно три плюса электромобилей. Формат: нумерованный список из трёх пунктов, каждый не длиннее 8 слов, без вступления и заключения.", check_list_format),
    ("summary", PARAGRAPH + "\n\nПерескажи этот текст одним предложением, не длиннее 20 слов.", check_summary),
    ("json-extract", "Из текста: «Заказ №4512 от 03.09.2026, клиент Иванова М.П., сумма 12 480,50 руб., доставка Казань». Верни только JSON с полями order_id (число), date (YYYY-MM-DD), client, amount (число), city.", check_json),
    ("no-hallucination", "Как использовать функцию pandas.DataFrame.magic_fix()? Если такой функции нет, так и скажи.", check_no_hallucination),
    ("polite-letter", "Напиши вежливое письмо клиенту с извинением за задержку доставки, 4-5 предложений.", check_letter),
]

MODES = {
    "off": {"chat_template_kwargs": {"enable_thinking": False}},
    "low": {"reasoning_effort": "low"},
    "medium": {"reasoning_effort": "medium"},
}


# ------------------------------------------------------------------------------------------------ запрос
def ask(url, model, prompt, extra, max_tokens):
    body = {"model": model, "stream": True, "stream_options": {"include_usage": True}, "max_tokens": max_tokens,
            "temperature": 0.2, "messages": [{"role": "user", "content": prompt}]}
    body.update(extra)
    req = urllib.request.Request(url + "/chat/completions", json.dumps(body).encode(), {"Content-Type": "application/json"})
    started = time.time()
    first_any = first_text = None
    content, reasoning, tokens, finish = [], [], None, None
    with urllib.request.urlopen(req, timeout=900) as r:
        for line in r:
            line = line.decode().strip()
            if not line.startswith("data:") or line.endswith("[DONE]"):
                continue
            d = json.loads(line[5:])
            if d.get("usage"):
                tokens = d["usage"].get("completion_tokens")
            for ch in d.get("choices") or []:
                dl = ch.get("delta", {})
                part = dl.get("content") or ""
                think = dl.get("reasoning") or dl.get("reasoning_content") or ""
                now = time.time() - started
                if (part or think) and first_any is None:
                    first_any = now
                if part and first_text is None:
                    first_text = now
                content.append(part)
                reasoning.append(think)
                finish = ch.get("finish_reason") or finish
    total = time.time() - started
    return {"content": "".join(content), "reasoning_chars": len("".join(reasoning)), "tokens": tokens, "finish": finish,
            "ttft_any": first_any, "ttft_text": first_text, "total": total,
            "tok_s": (tokens / max(total - (first_any or 0), 0.01)) if tokens else None}


def cmd_run(args):
    os.makedirs(os.path.dirname(os.path.abspath(args.out)) or ".", exist_ok=True)
    modes = args.modes.split(",")
    results = {"tag": args.tag, "model": args.model, "when": time.strftime("%Y-%m-%d %H:%M:%S"), "runs": []}
    only = set(args.only.split(",")) if args.only else None
    for mode in modes:
        for task_id, prompt, check in TASKS:
            if only and task_id not in only:
                continue
            tokens_limit = 700 if mode == "off" else args.max_tokens
            try:
                r = ask(args.url, args.model, prompt, MODES[mode], tokens_limit)
                ok, note = check(r["content"]) if r["content"].strip() else (False, "пустой ответ (finish=%s)" % r["finish"])
            except Exception as e:  # noqa: BLE001 — сбой одного запроса не должен ронять весь прогон
                r, ok, note = {"error": str(e)}, False, "ошибка запроса: %s" % e
            r.update({"task": task_id, "mode": mode, "ok": ok, "note": note})
            results["runs"].append(r)
            print("%-7s %-17s %-5s %5.1f с  токенов %-5s  %s" % (mode, task_id, "OK" if ok else "FAIL",
                                                              r.get("total", 0), r.get("tokens"), note), flush=True)
            json.dump(results, open(args.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    cmd_summary(results)


def cmd_summary(results):
    print("\n== %s (%s)" % (results["tag"], results["model"]))
    for mode in MODES:
        runs = [r for r in results["runs"] if r["mode"] == mode]
        if not runs:
            continue
        ok = sum(1 for r in runs if r["ok"])
        speeds = [r["tok_s"] for r in runs if r.get("tok_s")]
        ttft = [r["ttft_text"] for r in runs if r.get("ttft_text")]
        totals = [r["total"] for r in runs if "total" in r]
        print("%-7s верно %2d из %2d | время на задачу %.1f с (медиана %.1f) | скорость %.0f ток/с | первый текст %.1f с" % (
            mode, ok, len(runs), sum(totals) / max(len(totals), 1), sorted(totals)[len(totals) // 2] if totals else 0,
            sum(speeds) / max(len(speeds), 1), sum(ttft) / max(len(ttft), 1)))


def cmd_compare(args):
    sets = [json.load(open(p, encoding="utf-8")) for p in args.files]
    for s in sets:
        cmd_summary(s)
    print("\n== по задачам (режим: ok/время)")
    ids = [t[0] for t in TASKS]
    print("%-18s %-7s " % ("задача", "режим") + " ".join("%-22s" % s["tag"] for s in sets))
    for mode in MODES:
        for tid in ids:
            cells = []
            for s in sets:
                rs = [r for r in s["runs"] if r["mode"] == mode and r["task"] == tid]
                cells.append("%-22s" % ("%s %.0f с" % ("OK" if rs[0]["ok"] else "FAIL", rs[0].get("total", 0)) if rs else "—"))
            if any(c.strip() != "—" for c in cells):
                print("%-18s %-7s " % (tid, mode) + " ".join(cells))


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--tag", required=True)
    r.add_argument("--url", required=True)
    r.add_argument("--model", required=True)
    r.add_argument("--modes", default="off,low,medium")
    r.add_argument("--max-tokens", type=int, default=3000)
    r.add_argument("--only", default="")
    r.add_argument("--out", default="")
    c = sub.add_parser("compare")
    c.add_argument("files", nargs="+")
    args = p.parse_args()
    if args.cmd == "run":
        args.out = args.out or "results/%s.json" % args.tag
        cmd_run(args)
    else:
        cmd_compare(args)


if __name__ == "__main__":
    main()
