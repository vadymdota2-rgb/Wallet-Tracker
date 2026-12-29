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
    ("  const byCode = e.m !== undefined && own(MACRO_KEY, e.m) ? MACRO_KEY[e.m] : undefined;\n  if (byCode) return byCode;\n", "",
     "код — раньше текста"),
    ("e.m !== undefined && own(MACRO_KEY, e.m) ? MACRO_KEY[e.m]", "e.m !== undefined ? MACRO_KEY[e.m]", "код — свой ключ словаря"),
    ('[/ADP Non-?Farm/i, "cal_m_adp"], [/Non-?Farm (Employment|Payrolls)/i, "cal_m_nfp"],',
     '[/Non-?Farm (Employment|Payrolls)/i, "cal_m_nfp"], [/ADP Non-?Farm/i, "cal_m_adp"],', "ADP — раньше NFP"),
    ('return (key && TOPIC[key]) || "cal_x_other";', 'return "cal_x_other";', "объяснение по названию"),
    ('e.k === "unl" || (e.k === "macro" && e.day === true)', 'e.k === "unl"', "событие дня — Банк Японии"),
    ("(allDay(e) ? e.t + 86400 : e.t + 3600) < nowSec", "(allDay(e) ? e.t + 3600 : e.t + 3600) < nowSec", "событие дня проходит с днём"),
    ("(allDay(e) ? e.t + 86400 : e.t + 3600) < nowSec", "(allDay(e) ? e.t + 86400 : e.t + 3600) <= nowSec", "граница «прошло»"),
    ('(e.k === "fomc" ? "USD" : e.cc)', "e.cc", "решение ФРС — США"),
    ('kind === "all" || ccOf(e) === kind', 'kind === "all"', "фильтр по стране"),
    ("return COUNTRIES.filter((c) => seen.has(c));", "return [...COUNTRIES];", "в фильтре — только страны ленты"),
    ('const timed = (e: CalEv) => e.t > nowSec;', 'const timed = (e: CalEv) => e.t >= nowSec;', "в шапке — ещё не наступившее"),
    ('return e.k === "fomc" ? "cal_x_fomc" : "cal_x_other";', 'return "cal_x_fomc";', "объяснение по виду"),
    ('next.find((e) => e.imp === "high" && !allDay(e) && timed(e))', 'next.find((e) => e.imp === "high" && timed(e))', "в шапке — событие на час"),
    ("if (g && g[0] === k) g[1].push(e);", "if (g) g[1].push(e);", "лента по дням"),
    ("d: Math.floor(v / 86400), h: Math.floor((v % 86400) / 3600)", "d: Math.floor(v / 86400), h: Math.floor(v / 3600)", "отсчёт: часы без дней"),
    ("const v = Math.max(0, Math.floor(sec));", "const v = Math.floor(sec);", "отсчёт не уходит в минус"),
    ("v.length > 0 && v.length <= TEXT_MAX && !/[\\u0000-\\u001f\\u007f-\\u009f]/.test(v)",
     "v.length > 0 && v.length <= TEXT_MAX", "текст без управляющих символов"),
    ('typeof r["imp"] !== "string" || !IMP.includes(r["imp"])', 'typeof r["imp"] !== "string"', "важность — из трёх"),
    ('!isInt(r["t"], T_MIN, T_MAX)', '!isInt(r["t"], 0, 1e15)', "время — правдоподобное"),
    ("!own(MACRO_KEY, m) || typeof r[\"cc\"]", "typeof r[\"cc\"]", "код макро — известный"),
    ("!own(MACRO_KEY, m)", "!MACRO_KEY[m]", "код макро — свой ключ словаря"),
    ("!CC.includes(r[\"cc\"])", "false", "страна — из трёх"),
    ('export const COUNTRIES = ["USD", "EUR", "JPY", "CAD", "AUD", "CHF"] as const;',
     'export const COUNTRIES = ["USD", "EUR", "JPY", "CAD", "AUD", "CHF", "GBP"] as const;', "фунта нет — Банк Англии убран"),
    ("if (typeof src !== \"string\" || !own(SRC_NAME, src)) return null;", "", "источник — известный"),
    ("!own(SRC_NAME, src)", "!SRC_NAME[src]", "источник — свой ключ словаря"),
    ('  ECB: "ECB", BOJ: "Bank of Japan",', '  ECB: "ECB", BOE: "Bank of England", BOJ: "Bank of Japan",', "Банка Англии нет"),
    ('    case "fomc":\n      return { k: "fomc", t, imp };', '    case "fomc":\n      return { ...r, k: "fomc", t, imp } as CalEv;',
     "решение ФРС — только свои поля"),
    ('    case "fomc":\n      return { k: "fomc", t, imp };\n', '    case "fomc":\n      return { k: "fomc", t, imp };\n    case "cme":\n      return { k: "cme", t, imp };\n',
     "экспираций CME нет"),
    ('raw["items"].slice(0, ITEMS_MAX)', 'raw["items"]', "событий — не больше ITEMS_MAX"),
    ("items.sort((a, b) => a.t - b.t);", "", "лента по времени"),
    ('if (r["day"] === true) e.day = true;', 'if (r["day"]) e.day = true;', "флаг дня — только true"),
]
PY = [
    ("        if mono < due:\n            continue\n", "", "расписание — раз в SCHED_TTL"),
    ("_st.sched[name] = (mono + RETRY, _st.sched.get(name, (0.0, []))[1])", "_st.sched[name] = (mono + RETRY, [])",
     "молчит ведомство — прошлое расписание"),
    ("if len(evs) >= SOURCE_MIN[name]:", "if evs:", "мало событий — не то расписание"),
    ('SOURCE_MIN = {"bls": 4,', 'SOURCE_MIN = {"bls": 0,', "порог BLS"),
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
    ("                if m.group(1):\n                    mon = MONTHS.get(m.group(1)[:3].lower())\n", "",
     "Банк Японии: месяц второго дня"),
    ('out.append(_macro(t, "JPY", "rate", "high", "BOJ", day=True))', 'out.append(_macro(t, "JPY", "rate", "high", "BOJ"))',
     "Банк Японии — событие дня"),
    ("    return {(1, 1), (6, 19), (7, 4), (11, 11), (12, 25), (thanks.tm_mon, thanks.tm_mday)}",
     "    return {(1, 1), (6, 19), (7, 4), (11, 11), (12, 25)}", "заявки: День благодарения"),
    ("            g = time.gmtime(d - DAY)\n        t = _local(g.tm_year, g.tm_mon, g.tm_mday, 8, 30, NY)",
     "            g = time.gmtime(d)\n        t = _local(g.tm_year, g.tm_mon, g.tm_mday, 8, 30, NY)", "заявки: праздник — в среду"),
    ("timedelta(days=21)", "timedelta(days=14)", "протокол — через три недели"),
    ("and e.get(\"src\") in SRC and set(e) <=", "and set(e) <=", "копия: источник — известный"),
    ('and e.get("day", True) is True)', ")", "копия: флаг дня — только true"),
    ('and e.get("cc") in CCS', 'and e.get("cc") in (*CCS, "GBP")', "копия: фунта нет"),
    ('if not (d and h and tm and h.group(1).strip().startswith("Interest Rate Announcement")):', 'if not (d and h and tm):',
     "Банк Канады: только решения по ставке"),
    ("int(tm.group(1)), int(tm.group(2)), TORONTO)", "int(tm.group(1)), int(tm.group(2)), ZURICH)", "Банк Канады — время Торонто"),
    ("t = _local(int(y), mon, int(last[-1][0]), 14, 30, SYDNEY)", "t = _local(int(y), mon, int(last[0][0]), 14, 30, SYDNEY)",
     "РБА — последний день заседания"),
    ("t = _local(int(y), mon, int(last[-1][0]), 14, 30, SYDNEY)", "t = _local(int(y), mon, int(last[-1][0]), 14, 30, TOKYO)",
     "РБА — 14:30 Сиднея"),
    ('Monetary policy assessment of [^<]*\\(press release\\)', 'Monetary policy assessment of [^<]*', "ШНБ: только пресс-релиз решения"),
    ("int(tm.group(1)), int(tm.group(2)), ZURICH)", "int(tm.group(1)), int(tm.group(2)), TORONTO)", "ШНБ — время Цюриха"),
    ('"rba": 4,', '"rba": 0,', "порог РБА"),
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


# Правило владельца 29.12.2026: календарь бесплатный — ни сервер, ни меню,
# ни экран не прячут его за Премиум.
FREE = [
    (f"{ROOT}/whale_api.py", '"liqs", "oihist", "digest",', '"liqs", "oihist", "calendar", "digest",', "сервер: календарь не платный"),
    (f"{ROOT}/src/lib/upsell.ts", '"autotrade", "bsccopy", "calendar", "macro"] as const;', '"autotrade", "bsccopy", "macro"] as const;',
     "экран: календарь открыт без Премиума"),
    (f"{ROOT}/src/App.tsx", "{locked && !(LOCK_OPEN_SCREENS as readonly string[]).includes(m.name)", "{locked",
     "меню: у календаря нет замка"),
]
a1 = run(f"{ROOT}/src/lib/calendar.ts", ["node", "--test", "tests/calendar.test.ts", "tests/calendar.props.test.ts"], TS)
# Сервер — тесты календаря без фаззинга (он идёт в обычных тестах).
a2 = run(f"{ROOT}/wt_calendar.py", [sys.executable, "-m", "unittest", "tests.test_calendar_api", "tests.test_calendar_security",
                                    "tests.test_calendar_policy"], PY)
a3 = [n for path, x, y, name in FREE for n in run(path, [sys.executable, "-m", "unittest", "tests.test_calendar_policy"], [(x, y, name)])]
alive = a1 + a2 + a3
total = len(TS) + len(PY) + len(FREE) - len(EQUIV)
print(f"ИТОГ: убито {total - len(alive)} из {total}; выжили: {alive}")
sys.exit(1 if alive else 0)
