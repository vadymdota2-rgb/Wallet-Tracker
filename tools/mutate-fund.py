"""Мутационная проверка перекосов фандинга: python3 tools/mutate-fund.py

Как у халвинга и страха и жадности: портим код по одному месту (граница,
знак, константа, защита) и гоняем тесты. Убитая мутация — тесты заметили
порчу; выжившая — дыра в тестах. Файл после каждой мутации возвращается как
был. Эквивалентные мутации (не меняют ничего наблюдаемого) помечены и в счёт
не идут.
"""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Эквивалентные: без «if (!next) return null» время 0 всё равно отсекает
# правило «выплата сутки назад и больше — отсчёта нет» (0 — это 1970 год);
# строка оставлена, чтобы «не знаем» читалось прямо.
EQUIV: set[str] = {"время выплаты неизвестно — нет отсчёта"}
TS = [
    ('  { id: "lighter", name: "Lighter", logo: "/coins/venues/lighter.png" },\n];',
     '  { id: "lighter", name: "Lighter", logo: "/coins/venues/lighter.png" },\n  { id: "okx", name: "OKX", logo: "" },\n];',
     "приложение: только децентрализованные биржи"),
    ("const SYM = /^[A-Z0-9]{1,20}$/;", "const SYM = /^.{1,40}$/;", "приложение: тикер — латиница и цифры"),
    ("!known(ex)", 'typeof ex !== "string"', "чужая биржа — нет строки"),
    ("rate === 0 || ", "", "нулевая ставка — нет строки"),
    ("Math.abs(rate) > RATE_MAX", "Math.abs(rate) > 50", "ставка — до 5 % за выплату"),
    ("per < 1 || per > 24", "per <= 0", "выплат в сутки — от 1 до 24"),
    ("  if (Math.abs(day - rate * per) > 1e-6 * Math.max(1, Math.abs(day))) return null;\n", "", "суточная сходится со ставкой"),
    ("oi < 0 || ", "", "интерес не отрицательный"),
    (" || !Number.isInteger(next)", "", "время выплаты — целое"),
    ("return { sym, ex, rate, day, per, oi, vol, next };", "return r as unknown as FundRow;", "на экран — только поля договора"),
    ('r["ok"] !== true || !isNum(r["total"])', '!isNum(r["total"])', "страница — только при ok"),
    (' || !Number.isInteger(r["total"])', "", "всего строк — целое"),
    ("Math.max(Math.floor(n), first)", "Math.floor(n)", "всего — не меньше первой страницы"),
    ("Math.max(1, Math.ceil(Math.max(0, total) / size))", "Math.ceil(Math.max(0, total) / size)", "хотя бы одна страница"),
    ("(size * Math.abs(f.rate)) / 100", "(size * f.rate) / 100", "деньги за выплату — по модулю ставки"),
    ("(size * Math.abs(f.day)) / 100", "(size * Math.abs(f.rate)) / 100", "деньги в сутки — по суточной ставке"),
    ("24 / (per || 1)", "24 / per", "нет выплат — не деление на ноль"),
    ("  if (!next) return null;\n", "", "время выплаты неизвестно — нет отсчёта"),
    # Отсчёт после выплаты: минуту «сейчас», дальше — до следующей по
    # расписанию; сутки назад и больше — строка старая, отсчёта нет.
    ("  if (late >= PAY_OLD) return null;\n", "", "старая строка — без отсчёта"),
    ("sec = since < PAY_NOW ? 0 : step - since;", "sec = 0;", "прошедшая выплата — до следующей, а не «сейчас»"),
    ("sec = since < PAY_NOW ? 0 : step - since;", "sec = step - since;", "наступившая выплата — минуту «сейчас»"),
    ("  if (late >= 0) {", "  if (late >= PAY_NOW) {", "первую минуту после выплаты — не в минус"),
    ("const step = everyHours(per) * 3600;", "const step = 3600;", "следующая — по шагу биржи"),
    ("  if (sec > step) return null;\n", "", "часы телефона отстают — отсчёта нет"),
    # Точность ставок (ревизия 25.12.2026): ненулевая ставка не выглядит нулём.
    ("  return Math.min(6, 1 - Math.floor(Math.log10(a)));", "  return 2;", "ставка: две значащие цифры"),
    ("  return Math.min(6, 1 - Math.floor(Math.log10(a)));", "  return 1 - Math.floor(Math.log10(a));", "ставка: не больше 6 знаков"),
    ("  if (!(a > 0) || a >= 0.1) return 2;", "  if (!(a > 0)) return 2;", "крупная ставка — два знака"),
    # Поиск монеты (просьба владельца 20.12.2026).
    ('s.toUpperCase().replace(/[^A-Z0-9]/g, "").slice(0, 20)', 's.toUpperCase().slice(0, 20)', "поиск: запрос — только тикер"),
    ('s.toUpperCase().replace(/[^A-Z0-9]/g, "").slice(0, 20)', 's.replace(/[^A-Za-z0-9]/g, "").slice(0, 20)', "поиск: заглавными"),
    ('if (r["ok"] !== true || typeof q !== "string" || !SYM.test(q)) return null;',
     'if (typeof q !== "string") return null;', "поиск: ответ — только ok и тикер"),
    ("validRows(r[\"rows\"]).slice(0, FIND_MAX)", "validRows(r[\"rows\"])", "поиск: строк — не больше FIND_MAX"),
]
PY = [
    # Правило владельца 19.12.2026: только децентрализованные биржи; решение
    # владельца 20.12.2026: без Paradex (их условия запрещают).
    ('VENUES = ("hl", "dydx", "lighter")', 'VENUES = ("hl", "dydx", "lighter", "okx")', "только DEX: биржи"),
    ('VENUES = ("hl", "dydx", "lighter")', 'VENUES = ("hl", "dydx", "paradex", "lighter")', "без Paradex: биржи"),
    ('HOSTS = frozenset({"api.hyperliquid.xyz", "indexer.dydx.trade", "mainnet.zklighter.elliot.ai"})',
     'HOSTS = frozenset({"api.hyperliquid.xyz", "indexer.dydx.trade", "mainnet.zklighter.elliot.ai", "api.orderly.org"})',
     "только DEX: адреса"),
    ('HOSTS = frozenset({"api.hyperliquid.xyz", "indexer.dydx.trade", "mainnet.zklighter.elliot.ai"})',
     'HOSTS = frozenset({"api.hyperliquid.xyz", "indexer.dydx.trade", "mainnet.zklighter.elliot.ai", "api.prod.paradex.trade"})',
     "без Paradex: адреса"),
    # Сеть.
    ("    return u.scheme in SCHEMES and u.hostname in HOSTS and not u.username and not u.password",
     "    return u.scheme in SCHEMES and u.hostname in HOSTS", "адрес без логина и пароля"),
    ("while len(buf) <= limit:", "while len(buf) < limit:", "ответ больше limit — не ответ"),
    ("            return None\n    except (OSError", "            return bytes(buf)\n    except (OSError", "обрезанный ответ — не ответ"),
    ("build_opener(urllib.request.ProxyHandler({}), ", "build_opener(", "прокси из окружения не берётся"),
    ("    ctx.minimum_version = ssl.TLSVersion.TLSv1_2\n", "", "TLS не старше 1.2"),
    ("    if host not in HOSTS:\n        raise OSError", "    if False:\n        raise OSError", "соединение: только HOSTS"),
    ('    """HTTPS-соединение через _connect (вместо socket.create_connection)."""\n\n    def __init__(self, *args: object, **kwargs: object) -> None:\n        super().__init__(*args, **kwargs)  # type: ignore[arg-type]\n        self._create_connection = _connect\n',
     '    """HTTPS-соединение через _connect (вместо socket.create_connection)."""\n\n    def __init__(self, *args: object, **kwargs: object) -> None:\n        super().__init__(*args, **kwargs)  # type: ignore[arg-type]\n',
     "запросы — через _connect"),
    ("    if left <= MIN_LEFT:\n        return None\n    hop", "    hop", "бюджет кончился — в сеть не идём"),
    ('        _log(f"{host}: {type(e).__name__}: {e}")\n', "", "причина сбоя — в журнал"),
    ('_log(f"{host}: ответ больше {limit} байт" if len(buf) > limit else f"{host}: не уложился в {hop:.0f} с")',
     '_log(f"{host}: не уложился в {hop:.0f} с")', "слишком большой ответ — в журнал своими словами"),
    ('clean = "".join(c if c.isprintable() else "?" for c in msg)', "clean = msg", "журнал без управляющих знаков"),
    ("{clean[:LOG_MAX]}", "{clean}", "строка журнала — не длиннее LOG_MAX"),
    ("_DECODER = json.JSONDecoder(parse_float=_finite, parse_int=_short_int, parse_constant=_no_constant)",
     "_DECODER = json.JSONDecoder()", "JSON без NaN и огромных чисел"),
    # Числа и тикеры.
    ("if isinstance(v, bool) or not", "if not", "True — не число"),
    ('_NUM = re.compile(r"-?[0-9]{1,20}', '_NUM = re.compile(r"[-+]?[0-9_]{1,20}', "число строкой — без + и _"),
    ("0 <= v <= USD_MAX", "v <= USD_MAX", "интерес и оборот не отрицательные"),
    ('    return s if SYM.fullmatch(s) else ""', "    return s", "сервер: тикер — латиница и цифры"),
    ('s = "BTC" if s == "XBT" else s', "s = s", "XBT — это BTC"),
    ('(mul != "K" or raw.startswith("k"))', "True", "K в начале — только у kPEPE"),
    ("    return (now // HOUR + 1) * HOUR", "    return (now // HOUR) * HOUR", "следующая выплата — начало следующего часа"),
    # Строка доски.
    ("0 < abs(rate) <= MAX_RATE", "abs(rate) <= MAX_RATE", "нулевая ставка — не перекос"),
    ("0 < abs(rate) <= MAX_RATE", "0 < abs(rate)", "ставка больше MAX_RATE — сбой"),
    ("1 <= per <= 24", "0 < per", "сервер: выплат в сутки — от 1 до 24"),
    # Правило владельца 20.12.2026: монеты с малым оборотом — тоже на доске.
    ("    oi, vol = _usd(oi), _usd(vol)\n", "    oi, vol = _usd(oi), _usd(vol)\n    if vol < 1e6 and oi < 250e3:\n        return None\n",
     "малый оборот — не отсеиваем"),
    # Hyperliquid — своим запросом.
    ('meta.get("isDelisted") is True', "False", "Hyperliquid: снятые с торгов — мимо"),
    ('_num(ctx.get("openInterest")) * _num(ctx.get("markPx"))', '_num(ctx.get("openInterest"))', "Hyperliquid: интерес — монеты × марк"),
    ("HL_BODY = b'{\"type\":\"metaAndAssetCtxs\"}'", "HL_BODY = b'{\"type\":\"meta\"}'", "Hyperliquid: спрашиваем ставки и состояние рынков"),
    ('{**_HEADERS, "Content-Type": "application/json"}', "_HEADERS", "POST — с типом JSON"),
    ('"day": float(f"{pct * per:.12g}")', '"day": float(f"{pct * 24:.12g}")', "суточная — по шагу биржи"),
    # Биржи.
    ('m.get("status") != "ACTIVE"', 'm.get("status") is None', "dYdX: только действующие рынки"),
    ('_num(m.get("openInterest")) * px,', '_num(m.get("openInterest")),', "dYdX: интерес — монеты × цена"),
    ("        if len(out) >= ROWS_MAX:\n            break\n        if not isinstance(m, dict)", "        if not isinstance(m, dict)",
     "строк биржи — не больше ROWS_MAX"),
    ("        if len(out) >= ROWS_MAX:\n            break\n        if not isinstance(r, dict)", "        if not isinstance(r, dict)",
     "Lighter: строк — не больше ROWS_MAX"),
    ("got[1][:ROWS_MAX]", "got[1]", "Hyperliquid: строк — не больше ROWS_MAX"),
    ('r.get("exchange") != "lighter"', 'r.get("exchange") is None', "Lighter: чужие биржи их списка — мимо"),
    ('_num(r.get("rate")) / 8', '_num(r.get("rate"))', "Lighter: ставка списка — за восемь часов"),
    ('m.get("market_type") == "perp" and ', "", "Lighter: только бессрочные"),
    ('        if not (math.isfinite(px) and px > 0):\n            px = _num(m.get("last_trade_price"))',
     "        if False:\n            px = 0.0", "Lighter: нет марка — цена последней сделки"),
    ("    if not isinstance(rates, dict):\n        return []\n", "", "Lighter: нет ставок — рынки не спрашиваем"),
    # Опрос, доски, страницы.
    ('("прошлая доска остаётся (до часа)" if had else "доски нет"))\n        return False',
     '("прошлая доска остаётся (до часа)" if had else "доски нет"))', "пустой ответ прошлый не затирает"),
    ("    finally:\n        _dl.at = 0.0\n", "", "бюджет биржи снимается после неё"),
    ("j.join(max(0.0, end - time.monotonic()))", "j.join()", "зависшая биржа — не дольше бюджета"),
    ('key=lambda r: (-abs(r["day"]), r["sym"])', 'key=lambda r: (-r["day"], r["sym"])', "доска — от крайней ставки по модулю"),
    ("return {ex: rows[:PAGE] for", "return {ex: rows for", "в выгрузке — одна страница"),
    ("        if rows:\n            full[ex]", "        if True:\n            full[ex]", "пустая доска не появляется"),
    ("if not isinstance(ex, str) or ex not in VENUES:", "if not isinstance(ex, str):", "чужая биржа — 400"),
    ("lim = max(1, min(LIMIT_MAX, _int(limit, PAGE)))", "lim = max(1, _int(limit, PAGE))", "страница — не больше LIMIT_MAX"),
    ("part = rows[max(0, off):max(0, off) + lim]", "part = rows[off:off + lim]", "смещение не отрицательное"),
    ('re.fullmatch(r"-?[0-9]{1,9}", v)', 're.fullmatch(r"-?[0-9]+", v)', "число запроса — не длиннее 9 знаков"),
    ("        return len(_st.got)", "        return len(_st.got) + 1", "сколько бирж ответило"),
    ('            if r["sym"] not in seen:\n', '            if True:\n', "одна монета — одна строка"),
    # Поиск монеты (просьба владельца 20.12.2026).
    ('if r["sym"].startswith(want)]', 'if want in r["sym"]]', "поиск: тикеры, начинающиеся с запроса"),
    ('return 200, {"ok": True, "q": want, "rows": rows[:LIMIT_MAX]}',
     'return 200, {"ok": True, "q": want, "rows": rows}', "поиск: строк — не больше LIMIT_MAX"),
    ('QUERY = re.compile(r"[A-Z0-9_-]{1,24}")', 'QUERY = re.compile(r".{1,240}")', "поиск: запрос — латиница, цифры, «-» и «_»"),
    ("    raw = q.strip().upper() if isinstance(q, str) else \"\"", "    raw = q.strip() if isinstance(q, str) else \"\"",
     "поиск: заглавными до sym"),
    ('rows.sort(key=lambda r: r["sym"])', "pass", "поиск: по тикеру, внутри — по биржам"),
    # Ревизия 20.12.2026.
    ("        j.join(max(0.0, end - time.monotonic()))\n    boards()\n", "        j.join(max(0.0, end - time.monotonic()))\n",
     "круг опроса сам пересобирает доски"),
    (' and m.get("status") == "active"', "", "Lighter: только действующие рынки"),
    ("        if old is not None and old.is_alive():", "        if False:", "зависшей бирже — не больше одного потока"),
    # Числа без хвостов (ревизия 26.12.2026).
    ('    pct = float(f"{rate * 100:.6g}")', "    pct = rate * 100", "ставка — 6 значащих цифр"),
    ('"day": float(f"{pct * per:.12g}")', '"day": rate * per * 100', "суточная — из той же округлённой ставки"),
    ('"oi": float(round(oi)), "vol": float(round(vol))', '"oi": oi, "vol": vol', "деньги — до доллара"),
    # Часовая сводка в журнал (проверка на сервере 20.12.2026).
    ("        _st.ok[ex] = _st.ok.get(ex, 0) + 1\n", "", "сводка: сколько раз ответила биржа"),
    ("        _st.rounds += 1\n", "", "сводка: сколько кругов"),
    ('("прошлая доска остаётся (до часа)" if had else "доски нет")', '"прошлая доска остаётся (до часа)"', "журнал: прошлой доски нет — так и сказано"),
    ("        if now - _st.since < REPORT:\n            return None\n", "", "сводка — не чаще раза в час"),
    ("        _st.since, _st.rounds, _st.ok = now, 0, {}\n", "", "сводка: счёт заново"),
    # Сеть — как у халвинга (ревизия 20.12.2026).
    ("    if not box:\n", "    if False:\n", "DNS — со сроком"),
    ("        _watch(sock, end)\n        return sock", "        return sock", "сторож срока на всё соединение"),
    ("        try:\n            sock = socket.socket(family, kind, proto)\n        except OSError as e:\n            err = e\n            continue\n",
     "        sock = socket.socket(family, kind, proto)\n", "сбой socket() — следующий адрес"),
    ("            timer.cancel()\n            watch.close()\n", "            timer.cancel()\n", "копия сокета сторожа закрывается"),
    ('            _log(f"{ex}: поток не запустился: {e}")\n            continue\n', "            raise\n", "поток не запустился — круг не падает"),
    ("rows = [r for ex in VENUES for r in", "rows = [r for ex in reversed(VENUES) for r in", "поиск: одна монета — биржи по порядку"),
    # Правило владельца (CLAUDE.md): не показывать того, чего не знаешь —
    # биржа молчит дольше STALE, её доски нет.
    ("for ex, (t, rows) in _st.got.items() if t >= cut}", "for ex, (t, rows) in _st.got.items()}", "старая доска пропадает"),
    ("STALE = 3600.0", "STALE = 86400.0", "срок годности доски — час"),
    ("return {ex: list(rows) for ex, rows in _st.full.items()}", "return dict(_st.full)", "доски наружу — копией"),
]

API = [
    ('funding = take("funding", load_funding, {}, True)',
     'funding = take("funding", load_funding, was.get("fund") or funding)',
     "выгрузка: при сбое — не прошлая сборка"),
    ('            sys.stderr.write(f"[api] фандинг {line}\\n")\n', "", "сводка фандинга — в журнал API"),
    # Правило владельца 20.12.2026 («Да хочу»): малый оборот — и в посте канала.
    ('for ex, rows in boards.items() for r in rows]', 'for ex, rows in boards.items() for r in rows if r["oi"] >= 1e6 or r["vol"] >= 5e6]',
     "дайджест: малый оборот — не отсеиваем"),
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


if __name__ == "__main__":
    a1 = run(f"{ROOT}/src/lib/fund.ts", ["node", "--test", "tests/fund.test.ts", "tests/fund.props.test.ts"], TS)
    # Сервер — тесты модуля без фаззинга: он на каждую мутацию не уложился
    # бы в срок проверки CI; фаззинг идёт в обычных тестах.
    a2 = run(f"{ROOT}/wt_fund.py", [sys.executable, "-m", "unittest", "tests.test_fund_api", "tests.test_fund_security",
                                    "tests.test_fund_policy"], PY)
    # Подключение в whale_api: Hyperliquid из базы бота — со сроком годности.
    a3 = run(f"{ROOT}/whale_api.py", [sys.executable, "-m", "unittest", "tests.test_fund_api.ServerWiringTest",
             "tests.test_fund_policy"], API)
    alive = a1 + a2 + a3
    total = len(TS) + len(PY) + len(API) - len(EQUIV)
    print(f"ИТОГ: убито {total - len(alive)} из {total}; выжили: {alive}")
    sys.exit(1 if alive else 0)
