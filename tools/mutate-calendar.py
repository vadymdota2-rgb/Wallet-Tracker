"""Мутационная проверка календаря: python3 tools/mutate-calendar.py

Как у халвинга и «Страха и жадности»: портим код по одному месту (граница,
знак, константа, защита) и гоняем тесты. Убитая мутация — тесты заметили
порчу; выжившая — дыра в тестах. Файл после каждой мутации возвращается как
был. Эквивалентные мутации (не меняют ничего наблюдаемого) помечены и в счёт
не идут.
"""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EQUIV: set[str] = set()
TS = [
    ('cpi: "cal_m_cpi", ppi: "cal_m_ppi"', 'cpi: "cal_m_ppi", ppi: "cal_m_ppi"', "название по коду"),
    ("  const byCode = e.m === undefined ? undefined : MACRO_KEY[e.m];\n  if (byCode) return byCode;\n", "", "код — раньше текста"),
    ('[/ADP Non-?Farm/i, "cal_m_adp"], [/Non-?Farm (Employment|Payrolls)/i, "cal_m_nfp"],',
     '[/Non-?Farm (Employment|Payrolls)/i, "cal_m_nfp"], [/ADP Non-?Farm/i, "cal_m_adp"],', "ADP — раньше NFP"),
    ('return (key && TOPIC[key]) || "cal_x_other";', 'return "cal_x_other";', "объяснение по названию"),
    ('e.k === "unl" || (e.k === "macro" && e.day === true)', 'e.k === "unl"', "событие дня — Банк Японии"),
    ("(allDay(e) ? e.t + 86400 : e.t + 3600) < nowSec", "(allDay(e) ? e.t + 3600 : e.t + 3600) < nowSec", "событие дня проходит с днём"),
    ("(allDay(e) ? e.t + 86400 : e.t + 3600) < nowSec", "(allDay(e) ? e.t + 86400 : e.t + 3600) <= nowSec", "граница «прошло»"),
    ('if (kind === "macro") return e.k === "macro" || e.k === "fomc";', 'if (kind === "macro") return e.k === "macro";', "макро — с ФРС"),
    ('if (kind === "opt") return e.k === "opt" || e.k === "cme";', 'if (kind === "opt") return e.k === "opt";', "экспирации — с CME"),
    ('const timed = (e: CalEv) => e.t > nowSec && e.k !== "list";', 'const timed = (e: CalEv) => e.t > nowSec;', "листинг — не в шапке"),
    ('next.find((e) => e.imp === "high" && !allDay(e) && timed(e))', 'next.find((e) => e.imp === "high" && timed(e))', "в шапке — событие на час"),
    ("if (g && g[0] === k) g[1].push(e);", "if (g) g[1].push(e);", "лента по дням"),
    ("d: Math.floor(v / 86400), h: Math.floor((v % 86400) / 3600)", "d: Math.floor(v / 86400), h: Math.floor(v / 3600)", "отсчёт: часы без дней"),
    ("const v = Math.max(0, Math.floor(sec));", "const v = Math.floor(sec);", "отсчёт не уходит в минус"),
    ("v.length > 0 && v.length <= TEXT_MAX && !/[\\u0000-\\u001f\\u007f-\\u009f]/.test(v)",
     "v.length > 0 && v.length <= TEXT_MAX", "текст без управляющих символов"),
    ('return u.protocol === "https:" && !u.username', 'return !u.username', "ссылка — только https"),
    ('"www.okx.com", "okx.com", "announcements.bybit.com", "www.bybit.com", "bybit.com"].includes(u.hostname)',
     '"www.okx.com", "okx.com", "announcements.bybit.com", "www.bybit.com", "bybit.com"].length > 0', "ссылка — только на биржу"),
    ('        if (!linkOk(r["url"])) return null;\n', "", "плохая ссылка — без события"),
    ('typeof r["imp"] !== "string" || !IMP.includes(r["imp"])', 'typeof r["imp"] !== "string"', "важность — из трёх"),
    ('!isInt(r["t"], T_MIN, T_MAX)', '!isInt(r["t"], 0, 1e15)', "время — правдоподобное"),
    ("!MACRO_KEY[m] || typeof r[\"cc\"]", "typeof r[\"cc\"]", "код макро — известный"),
    ("!CC.includes(r[\"cc\"])", "false", "страна — из четырёх"),
    ("if (typeof src !== \"string\" || !SRC_NAME[src]) return null;", "", "источник — известный"),
    ('(r["ex"] !== "OKX" && r["ex"] !== "Bybit")', '(typeof r["ex"] !== "string")', "биржа — OKX или Bybit"),
    ('(sym !== "BTC" && sym !== "ETH")', '(typeof sym !== "string")', "экспирации — BTC и ETH"),
    ('!isNum(r["n"], 0, USD_MAX)', '!isNum(r["n"], -USD_MAX, Infinity)', "номинал — конечный и не минус"),
    ('if (pcr !== null && !isNum(pcr, 0, 1e6)) return null;', '', "Put/Call — число или null"),
    ('!SYM.test(sym) || !isNum(r["usd"], 0, USD_MAX)', '!isNum(r["usd"], 0, USD_MAX)', "тикер разлока"),
    ('if (pct !== null && pct !== undefined && !isNum(pct, 0, 100)) return null;', '', "доля разлока — 0–100"),
    ('raw["items"].slice(0, ITEMS_MAX)', 'raw["items"]', "событий — не больше ITEMS_MAX"),
    ("items.sort((a, b) => a.t - b.t);", "", "лента по времени"),
    ('if (r["tent"] === true) e.tent = true;\n      if (r["day"] === true) e.day = true;',
     'if (r["tent"]) e.tent = true;\n      if (r["day"]) e.day = true;', "флаги — только true"),
]
PY = [
    ("        if mono < due:\n            continue\n", "", "расписание — раз в SCHED_TTL"),
    ("_st.sched[name] = (mono + RETRY, _st.sched.get(name, (0.0, []))[1])", "_st.sched[name] = (mono + RETRY, [])",
     "молчит ведомство — прошлое расписание"),
    ("if len(evs) >= SOURCE_MIN[name]:", "if evs:", "мало событий — не то расписание"),
    ('SOURCE_MIN = {"bls": 4,', 'SOURCE_MIN = {"bls": 0,', "порог BLS"),
    ("            if got is not None:\n                _st.feeds[key] = got\n",
     "            _st.feeds[key] = got or []\n", "молчит лента — прошлые объявления"),
    ('out += [e for e in _st.feeds.get(key) or [] if e["t"] >= lo]', 'out += list(_st.feeds.get(key) or [])', "объявления — за неделю"),
    ("fomc = [e[\"t\"] for e in sched.get(\"fed\") or []] or fed_fallback()", "fomc = [e[\"t\"] for e in sched.get(\"fed\") or []]",
     "запасной список ФРС"),
    ("if key in seen or not", "if not", "дубли — одним событием"),
    ('if key in seen or not lo <= e["t"] <= hi:', "if key in seen:", "лента — в своём окне"),
    ('re.search(r"notation|unscheduled", m.group(4), re.I)', "False", "голосование без заседания — не решение"),
    ('t = _local(int(y), mon, int(m.group(3) or m.group(2)), 14, 0, NY)', 't = _local(int(y), mon, int(m.group(2)), 14, 0, NY)',
     "решение ФРС — второй день"),
    ('mon = MONTHS.get(m.group(1).split("/")[-1][:3].lower())', 'mon = MONTHS.get(m.group(1).split("/")[0][:3].lower())',
     "заседание через границу месяцев"),
    ("    for line in text.replace(\"\\r\\n\", \"\\n\").split(\"\\n\"):\n        if line[:1] in (\" \", \"\\t\") and out:",
     "    for line in text.replace(\"\\r\\n\", \"\\n\").split(\"\\n\"):\n        if False:", "перенос строки iCalendar"),
    ("t = _local(y, mo, d, h, mi, NY)\n                if t is not None:\n                    out.append(_macro(t, \"USD\", pick[0]",
     "t = _local(y, mo, d, h, mi, LONDON)\n                if t is not None:\n                    out.append(_macro(t, \"USD\", pick[0]", "BLS — время Нью-Йорка"),
    ('re.fullmatch(r"\\d{4}-\\d{2}-\\d{2}T\\d{2}:\\d{2}:\\d{2}\\+00:00", s)', 'isinstance(s, str)', "BEA — только UTC"),
    ('pick = next((p for p in CENSUS_PICK if name.startswith(p[0])), None)', 'pick = next((p for p in CENSUS_PICK if p[0][:8] in name), None)',
     "Census — по названию выпуска"),
    ('t = _local(int(y), int(mo), int(d), 14, 15, FRANKFURT)', 't = _local(int(y), int(mo), int(d), 14, 15, LONDON)', "ЕЦБ — время Франкфурта"),
    ('and not re.search(r"non-monetary", what, re.I)', "", "ЕЦБ: не денежное заседание"),
    ('re.search(r"Day 2|press conference", what, re.I)', "True", "ЕЦБ: решение — во второй день"),
    ('**({"tent": True} if kind == "provisional" else {})', "", "Банк Англии: предварительные даты"),
    ("t = _local(y, mo, int(d), 12, 0, LONDON) if mo else None", "t = _local(y, mo, int(d), 12, 0, NY) if mo else None",
     "Банк Англии — полдень Лондона"),
    ("                if m.group(1):\n                    mon = MONTHS.get(m.group(1)[:3].lower())\n", "",
     "Банк Японии: месяц второго дня"),
    ('out.append(_macro(t, "JPY", "rate", "high", "BOJ", day=True))', 'out.append(_macro(t, "JPY", "rate", "high", "BOJ"))',
     "Банк Японии — событие дня"),
    ("    return {(1, 1), (6, 19), (7, 4), (11, 11), (12, 25), (thanks.tm_mon, thanks.tm_mday)}",
     "    return {(1, 1), (6, 19), (7, 4), (11, 11), (12, 25)}", "заявки: День благодарения"),
    ("            g = time.gmtime(d - DAY)\n        t = _local(g.tm_year, g.tm_mon, g.tm_mday, 8, 30, NY)",
     "            g = time.gmtime(d)\n        t = _local(g.tm_year, g.tm_mon, g.tm_mday, 8, 30, NY)", "заявки: праздник — в среду"),
    ("timedelta(days=21)", "timedelta(days=14)", "протокол — через три недели"),
    ("if (g.tm_mon, g.tm_mday) in ((12, 25), good_friday(g.tm_year)):", "if (g.tm_mon, g.tm_mday) in ((12, 25),):",
     "CME: Страстная пятница"),
    ("    l7 = (2 * e + 2 * i - h - k + 32) % 7", "    l7 = (2 * e + 2 * i - h - k + 31) % 7", "Пасха по алгоритму"),
    ("t = _local(g.tm_year, g.tm_mon, g.tm_mday, 16, 0, LONDON)", "t = _local(g.tm_year, g.tm_mon, g.tm_mday, 16, 0, NY)",
     "CME — 16:00 Лондона"),
    ("if n < floor or n > USD_MAX:", "if n > USD_MAX:", "экспирации — от порога"),
    ('"pcr": round(p / c, 2) if c else None', '"pcr": round(p / max(c, 1e-9), 2)', "Put/Call без колл-опционов — нет"),
    ('"imp": "high" if n >= 1e9 else "mid"', '"imp": "high" if n > 1e9 else "mid"', "экспирация от миллиарда — важная"),
    ("if not lo <= ts <= hi or usd < UNL_MIN:", "if not lo <= ts <= hi:", "разлоки — от $10M"),
    ('"imp": "high" if (pct or 0) >= 2 or usd >= 50e6 else "mid"', '"imp": "high" if (pct or 0) >= 2 else "mid"', "разлок от $50M — важный"),
    ('re.fullmatch(r"[A-Z0-9]{1,15}", sym)', "True", "тикер разлока — проверен"),
    ('return url if u.scheme == "https" and u.hostname in LINK_HOSTS', 'return url if u.hostname in LINK_HOSTS', "ссылка — только https"),
    ("u.hostname in LINK_HOSTS and not u.username", "not u.username", "ссылка — только на биржу"),
    ('s = re.sub(r"\\s+", " ", "".join(c if c.isprintable() else " " for c in html.unescape(s))).strip()',
     's = html.unescape(s).strip()', "заголовок — без управляющих символов"),
    ("    return s[:TITLE_MAX]", "    return s", "заголовок — не длиннее TITLE_MAX"),
    ("return t if T_MIN <= t <= T_MAX else 0", "return t", "время объявления — правдоподобное"),
    ("    if type(v) is not int:\n        return 0\n    t = v // 1000", "    if not isinstance(v, (int, float)):\n        return 0\n    t = int(v) // 1000",
     "время объявления — целое"),
    ('return [_list_ev(*a) for a in out[:FEED_MAX] if a[1] and a[2]]\n\n\ndef parse_bybit',
     'return [_list_ev(*a) for a in out if a[1] and a[2]]\n\n\ndef parse_bybit', "лента — не больше FEED_MAX"),
    ("and e.get(\"src\") in SRC and set(e) <=", "and set(e) <=", "копия: источник — известный"),
    ('and all(e[k] is True for k in ("tent", "day") if k in e))', ")", "копия: флаги — только true"),
    ("if name not in _st.sched and isinstance(evs, list) and evs and all(_ev_ok(e) for e in evs):",
     "if name not in _st.sched and isinstance(evs, list) and evs:", "копия: каждое событие проверено"),
    ("_st.sched[name] = (float(\"-inf\"), list(evs))", "_st.sched[name] = (time.monotonic() + SCHED_TTL, list(evs))",
     "копия: ведомство спросить сразу"),
    ("return u.scheme in SCHEMES and u.hostname in HOSTS", "return u.hostname in HOSTS", "сеть — только https"),
    ("u.hostname in HOSTS and not u.username", "not u.username", "сеть — только HOSTS"),
    ("while len(buf) <= limit:", "while len(buf) < limit:", "ответ больше limit — не ответ"),
    ("            return None\n    except urllib.error.HTTPError", "            return bytes(buf)\n    except urllib.error.HTTPError",
     "обрезанный ответ — не ответ"),
    ("                if time.monotonic() > end:\n", "                if False:\n", "срок — на весь ответ"),
    ("build_opener(urllib.request.ProxyHandler({}), ", "build_opener(", "прокси из окружения не берётся"),
    ("    if not ua or not ua.isprintable():", "    if not ua:", "контакт — одной строкой"),
    ("ua = os.environ.get(UA_ENV, \"\").strip() if host in UA_HOSTS else UA", "ua = UA", "BLS — с контактом"),
    ('        _log(f"{host}: {type(e).__name__}")\n', '        _log(f"{host}: {type(e).__name__}: {e}")\n', "в журнал — без текста ошибки"),
    ("    with contextlib.suppress(OSError, ValueError):\n        print(", "    if True:\n        print(", "журнал не роняет модуль"),
    ("return json.loads(raw, parse_constant=_reject)", "return json.loads(raw)", "JSON без NaN"),
    ("    except (ValueError, RecursionError):\n        return None\n\n\ndef _local", "    except ValueError:\n        return None\n\n\ndef _local",
     "сверхглубокий JSON — не ответ"),
    ("        if not fresh and job is None and not _busy.is_set():", "        if not fresh:", "сборка — одним потоком"),
    ("fresh = hit is not None and time.monotonic() - hit[0] < TTL", "fresh = False", "свежий ответ — из кэша"),
    ("        if r is not None:\n            _st.hit = (time.monotonic(), r)\n", "        _st.hit = (time.monotonic(), r) if r is not None else None\n",
     "сбой сборки — прошлый ответ"),
]


def run(path, cmd, muts):
    with open(path, encoding="utf-8") as f:
        src = f.read()
    alive = []
    try:
        for a, b, name in muts:
            if src.count(a) != 1:
                sys.exit(f"мутация «{name}»: текст для замены найден {src.count(a)} раз — обновите список")
            with open(path, "w", encoding="utf-8") as f:
                f.write(src.replace(a, b))
            try:
                killed = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=180, check=False).returncode != 0
            except subprocess.TimeoutExpired:
                killed = True
            tag = "убита   " if killed else ("экв.    " if name in EQUIV else "ВЫЖИЛА  ")
            print(tag + name, flush=True)
            if not killed and name not in EQUIV:
                alive.append(name)
    finally:
        with open(path, "w", encoding="utf-8") as f:
            f.write(src)
    return alive


a1 = run(f"{ROOT}/src/lib/calendar.ts", ["node", "--test", "tests/calendar.test.ts", "tests/calendar.props.test.ts"], TS)
# Сервер — тесты календаря без фаззинга (он идёт в обычных тестах).
a2 = run(f"{ROOT}/wt_calendar.py", [sys.executable, "-m", "unittest", "tests.test_calendar_api", "tests.test_calendar_security",
                                    "tests.test_calendar_policy"], PY)
alive = a1 + a2
total = len(TS) + len(PY) - len(EQUIV)
print(f"ИТОГ: убито {total - len(alive)} из {total}; выжили: {alive}")
sys.exit(1 if alive else 0)
