"""Правила кода модуля перекосов фандинга — «что модулю можно» (npm test).

Как у халвинга и страха и жадности: если кто-то — человек или ИИ-агент —
впишет в модуль опасное (eval, процессы, файлы, новый адрес в сети, вставку
HTML) или биржу, которую владелец исключил (правило 19.12.2026: только
децентрализованные биржи; централизованных, Orderly, Aster и обхода через
CoinGecko нет), тест упадёт. Сервер проверяется по дереву разбора Python
(AST), а не поиском текста.
"""
import ast
import importlib
import inspect
import os
import re
import sys
import unittest
import unittest.mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import wt_fund as wf  # noqa: E402 — модуль лежит в корне репозитория

SERVER = os.path.join(ROOT, "wt_fund.py")
IMPORTS = {"__future__", "collections.abc", "contextlib", "http.client", "json", "math", "re", "socket", "ssl", "sys",
           "threading", "time", "urllib.parse", "urllib.request", "dataclasses", "typing"}
BANNED_CALLS = {"eval", "exec", "compile", "__import__", "input", "breakpoint", "globals", "locals", "vars",
                "setattr", "delattr", "open"}
# Биржи и сервисы, которых в разделе нет (условия запрещают показывать их
# данные или не проверены) — ни в коде сервера, ни в коде экрана.
BANNED_SOURCES = re.compile(r"(?i)\b(binance|bybit|okx|coinbase|coingecko|deribit|orderly|aster|asterdex|bitget|bingx|"
                            r"kucoin|mexc|gate|gateio|kraken|htx|hbdm|woo|woox|backpack|delta|bitmex|bitfinex|paradex)\b")
CLIENT = ["src/lib/fund.ts", "src/screens/FundingScreen.tsx"]
CLIENT_BANNED = [r"innerHTML", r"outerHTML", r"dangerouslySetInnerHTML", r"insertAdjacentHTML", r"document\.write",
                 r"\beval\s*\(", r"new\s+Function\b", r"\bfetch\s*\(", r"XMLHttpRequest", r"WebSocket", r"\bimport\s*\(",
                 r"window\.open", r"\blocation\b", r"postMessage", r"sessionStorage", r"https?://",
                 r"setTimeout\(\s*['\"`]", r"setInterval\(\s*['\"`]"]


def server_tree() -> ast.Module:
    with open(SERVER, encoding="utf-8") as f:
        return ast.parse(f.read())


def strip_comments(src: str) -> str:
    src = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
    return re.sub(r"(^|[^:])//[^\n]*", r"\1", src)


def docstrings(tree: ast.Module) -> set[int]:
    """id узлов-строк, которые — описания модуля и функций, а не код."""
    out = set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.Module, ast.FunctionDef, ast.ClassDef)) and n.body:
            first = n.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                out.add(id(first.value))
    return out


class ServerPolicyTest(unittest.TestCase):
    def test_imports_are_on_the_list(self):
        found = set()
        for n in ast.walk(server_tree()):
            if isinstance(n, ast.Import):
                found |= {a.name for a in n.names}
            elif isinstance(n, ast.ImportFrom):
                found.add(n.module or "")
        self.assertLessEqual(found, IMPORTS, f"новый импорт: {found - IMPORTS}")
        self.assertNotIn("os", found)          # ни файлов, ни окружения
        self.assertNotIn("subprocess", found)

    def test_no_dangerous_builtins(self):
        bad = [(n.lineno, n.func.id) for n in ast.walk(server_tree())
               if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in BANNED_CALLS]
        self.assertEqual(bad, [])

    def test_network_goes_through_one_door(self):
        calls = []
        for fn in ast.walk(server_tree()):
            if isinstance(fn, ast.FunctionDef):
                for n in ast.walk(fn):
                    if isinstance(n, ast.Attribute) and n.attr in ("open", "urlopen", "urlretrieve", "create_connection",
                                                                   "socket", "getaddrinfo"):
                        calls.append((fn.name, n.attr))
        self.assertEqual(set(calls), {("_connect", "getaddrinfo"), ("_connect", "socket"), ("_fetch", "open")})
        body = inspect.getsource(wf._fetch)
        self.assertLess(body.index("if not _allowed(url):"), body.index("_opener.open("))

    def test_every_address_is_https_to_a_known_host(self):
        urls = [n.value for n in ast.walk(server_tree())
                if isinstance(n, ast.Constant) and isinstance(n.value, str) and re.match(r"(?i)[a-z][a-z0-9+.-]*://", n.value)]
        self.assertFalse([n for n in ast.walk(server_tree()) if isinstance(n, ast.JoinedStr)
                          and any("://" in str(getattr(v, "value", "")) for v in n.values)], "адрес с подстановкой")
        self.assertEqual(sorted(urls), sorted([wf.HL_URL, wf.DYDX_URL, wf.LIGHTER_RATES_URL, wf.LIGHTER_BOOKS_URL]))
        for u in urls:
            self.assertTrue(wf._allowed(u), u)
            self.assertRegex(u, r"^https://[a-z.]+/")
        self.assertEqual(set(wf.HOSTS), {"api.hyperliquid.xyz", "indexer.dydx.trade", "mainnet.zklighter.elliot.ai"})
        # POST — только к Hyperliquid и только с нашим неизменным телом.
        self.assertEqual(wf.HL_BODY, b'{"type":"metaAndAssetCtxs"}')

    def test_only_decentralized_venues_in_code(self):
        # Правило владельца 19.12.2026 (и решение 20.12.2026: без Paradex).
        # Имена исключённых бирж — только в пояснениях (почему их нет), не в коде.
        tree = server_tree()
        skip = docstrings(tree)
        bad = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)
               and id(n) not in skip and BANNED_SOURCES.search(n.value)]
        self.assertEqual(bad, [])
        self.assertEqual(wf.VENUES, ("hl", "dydx", "lighter"))
        for path in CLIENT:
            with open(os.path.join(ROOT, path), encoding="utf-8") as f:
                self.assertIsNone(BANNED_SOURCES.search(strip_comments(f.read())), path)

    def test_route_takes_only_venue_page_and_query(self):
        self.assertEqual(list(inspect.signature(wf.page).parameters), ["ex", "offset", "limit"])
        self.assertEqual(list(inspect.signature(wf.find).parameters), ["q"])
        with open(os.path.join(ROOT, "whale_api.py"), encoding="utf-8") as f:
            src = f.read()
        route = src.split('if path in ("/fund", "/api/fund"):')[1].split("return\n")[0]
        self.assertIn("wt_fund.page(", route)
        self.assertIn('wt_fund.find(qs["q"][0])', route)
        for bad in ("get_json(", "pull", "boards("):
            self.assertNotIn(bad, route, bad)

    def test_opener_is_direct_and_strict(self):
        evil = {"HTTPS_PROXY": "http://evil.example:1", "https_proxy": "http://evil.example:1", "NO_PROXY": "", "no_proxy": ""}
        with unittest.mock.patch.dict(os.environ, evil):
            default = wf.urllib.request.build_opener()
            try:
                importlib.reload(wf)
                poisoned = list(wf._opener.handlers)
            finally:
                importlib.reload(wf)
        self.assertTrue(any(getattr(h, "proxies", None) for h in default.handlers))
        self.assertFalse(any(getattr(h, "proxies", None) for h in poisoned))
        https = [h for h in wf._opener.handlers if isinstance(h, wf.urllib.request.HTTPSHandler)]
        self.assertEqual(len(https), 1)
        self.assertEqual(wf._HEADERS.get("Accept-Encoding"), "identity")
        self.assertEqual(set(wf.SCHEMES), {"https"})

    def test_tls_minimum_does_not_depend_on_the_system(self):
        def loose():
            ctx = wf.ssl.SSLContext(wf.ssl.PROTOCOL_TLS_CLIENT)
            ctx.minimum_version = wf.ssl.TLSVersion.MINIMUM_SUPPORTED
            return ctx
        with unittest.mock.patch.object(wf.ssl, "create_default_context", loose):
            ctx = wf._tls()
        self.assertEqual(ctx.minimum_version, wf.ssl.TLSVersion.TLSv1_2)
        self.assertEqual(ctx.verify_mode, wf.ssl.CERT_REQUIRED)

    def test_reply_strings_are_ours(self):
        lits = set()
        for n in ast.walk(server_tree()):
            if isinstance(n, ast.Dict):
                for k, v in zip(n.keys, n.values, strict=True):
                    if isinstance(k, ast.Constant) and k.value == "error" and isinstance(v, ast.Constant):
                        lits.add(v.value)
        self.assertEqual(lits, {"bad_venue", "bad_q"})

    def test_rights_are_written_down(self):
        doc = ast.get_docstring(server_tree()) or ""
        for must in ("Права", "правило владельца 19.12.2026", "Orderly", "CoinGecko", "dYdX", "Lighter", "Paradex",
                     "решение владельца 20.12.2026", "значки бирж"):
            self.assertIn(must.lower(), doc.lower(), must)


class LimitsTest(unittest.TestCase):
    """Как у доминации и ETF (ревизия 20.12.2026): пределы сервера и приложения
    — одни и те же, темп опроса — разумный, модуль ни от чего не зависит."""

    def test_limits_are_the_same_on_both_sides(self):
        with open(os.path.join(ROOT, "src/lib/fund.ts"), encoding="utf-8") as f:
            lib = f.read()
        # Годный ответ сервера приложение принимает целиком, и не больше.
        self.assertIn(f"export const FUND_PAGE = {wf.PAGE};", lib)
        self.assertIn(f"const FIND_MAX = {wf.LIMIT_MAX};", lib)
        self.assertIn(f"const RATE_MAX = {wf.MAX_RATE * 100:g};", lib)
        self.assertIn(f"const USD_MAX = {wf.USD_MAX:.0e}".replace("e+", "e") + ";", lib)
        self.assertIn(f"const ROWS_MAX = {wf.ROWS_MAX};", lib)
        self.assertEqual(wf.SYM.pattern, "[A-Z0-9]{1,20}")
        self.assertIn("const SYM = /^[A-Z0-9]{1,20}$/;", lib)
        self.assertIn('.replace(/[^A-Z0-9]/g, "").slice(0, 20)', lib)  # запрос поиска — не длиннее тикера
        for v in wf.VENUES:
            self.assertIn(f'{{ id: "{v}", ', lib)
        with open(os.path.join(ROOT, "src/lib/api.ts"), encoding="utf-8") as f:
            api_ts = f.read()
        self.assertIn("/api/fund?q=", api_ts)
        self.assertIn("/api/fund?ex=", api_ts)

    def test_pace_and_limits_are_sane(self):
        # Круг — раз в 10 минут; бюджет круга меньше круга, запрос — меньше
        # бюджета; доска живёт не меньше пяти кругов (один пропуск не гасит
        # её) и не дольше часа (часовая ставка через час — уже прошлая).
        self.assertEqual(wf.TTL, 600.0)
        self.assertLess(wf.BUDGET, wf.TTL)
        self.assertLessEqual(wf.HOP, wf.BUDGET)
        self.assertLess(wf.CONNECT, wf.HOP)
        self.assertGreaterEqual(wf.STALE, 5 * wf.TTL)
        self.assertLessEqual(wf.STALE, 3600.0)
        self.assertLessEqual(wf.PAGE, wf.LIMIT_MAX)
        # Hyperliquid даёт адресу 1200 «весов» в минуту на всех; metaAndAssetCtxs
        # — 20 раз в 10 минут: 2 в минуту, бот и другие модули не теснятся.
        self.assertLess(20 * 60 / wf.TTL, 10)

    def test_independent_of_bot_database_and_api(self):
        with open(os.path.join(ROOT, "wt_fund.py"), encoding="utf-8") as f:
            code = f.read()
        for word in ("import sqlite3", "import whale_api", "from whale_api", "subprocess", "hl_funding_rate"):
            self.assertNotIn(word, code, word)
        self.assertIsNone(re.search(r"(?<![\w.])open\(", code))  # ни файлов, ни базы — только сеть через _opener


class ClientPolicyTest(unittest.TestCase):
    def test_no_html_injection_eval_or_side_network(self):
        for path in CLIENT:
            with open(os.path.join(ROOT, path), encoding="utf-8") as f:
                code = strip_comments(f.read())
            for pat in CLIENT_BANNED:
                self.assertIsNone(re.search(pat, code), f"{path}: {pat}")

    def test_calculation_is_pure(self):
        with open(os.path.join(ROOT, "src/lib/fund.ts"), encoding="utf-8") as f:
            self.assertIsNone(re.search(r"^\s*import\b|\brequire\s*\(", strip_comments(f.read()), re.M))

    def test_every_server_row_is_checked_before_use(self):
        with open(os.path.join(ROOT, "src/screens/FundingScreen.tsx"), encoding="utf-8") as f:
            code = strip_comments(f.read())
        # Доски из выгрузки — только через validRows (один раз на выгрузку).
        self.assertIn("useMemo(() => new Map(FUND_VENUES.map((v) => [v.id, validRows(fund[v.id])])), [fund])", code)
        self.assertIn("const first = boards.get(ex) ?? [];", code)
        self.assertEqual(code.count("fund[ex]"), 0)  # мимо проверки — ни одной строки
        self.assertIn("const got = validPage(r);", code)
        self.assertIn("if (!gone) setGot(validFind(r));", code)  # поиск — тоже только проверенные строки
        self.assertIn("fetchFundFind(q)", code)
        self.assertIn("const query = cleanQuery(q);", code)
        self.assertNotIn("r.rows", code)
        self.assertIn('t(lang, "fund_src")', code)  # источник — на экране

    def test_every_device(self):
        """Ревизия 26.12.2026: значки CoinGecko на ×2–×3 — «large»; стили модуля
        понимают и старые WebView (без inset-inline/inset-block); в высокой
        контрастности выбранное видно рамкой системного цвета."""
        with open(os.path.join(ROOT, "src/components/CoinIcon.tsx"), encoding="utf-8") as f:
            icon = f.read()
        self.assertIn("srcSet={sharp(src)}", icon)
        self.assertIn('`${src} 1x, ${src.replace("/small/", "/large/")} 2x`', icon)
        with open(os.path.join(ROOT, "src/styles/app.css"), encoding="utf-8") as f:
            css = f.read()
        start = css.index("/* Поиск монеты: одна строка над лентой бирж")
        block = re.sub(r"/\*.*?\*/", "", css[start:css.index("}", css.index(".fund-find-x {", start))], flags=re.S)
        for bad in ("inset-inline", "inset-block", "padding-inline"):
            self.assertNotIn(bad, block, bad)
        self.assertIn(".reel button.on, .calc .chip.on { outline: 2px solid Highlight;", css)
        self.assertIn(".fund-find input::placeholder { color: var(--dim);", css)  # подсказка поля — тоже 4,5:1

    def test_screen_body_is_behind_a_fuse(self):
        """Тело экрана — в предохранителе (Boundary): упадёт — исчезнет список,
        а не всё приложение."""
        with open(os.path.join(ROOT, "src/screens/FundingScreen.tsx"), encoding="utf-8") as f:
            code = strip_comments(f.read())
        self.assertRegex(code, r'<Boundary name="fund" fallback=\{<Empty text=\{t\(lang, "fund_fail"\)\} />\}>\s*'
                               r'<FundBody />\s*</Boundary>')
        self.assertEqual(code.count("<FundBody />"), 1)

    def test_old_rates_are_not_shown(self):
        """Не знаем — не показываем: доска бирж и Hyperliquid — со сроком
        годности, отсчёт по старой строке — нет."""
        with open(os.path.join(ROOT, "wt_fund.py"), encoding="utf-8") as f:
            srv = f.read()
        with open(os.path.join(ROOT, "src/lib/fund.ts"), encoding="utf-8") as f:
            app = f.read()
        self.assertIn("if t >= cut}", srv)
        self.assertIn("if (late >= PAY_OLD) return null;", app)
        # Общая выгрузка не подставляет прошлую сборку в обход срока годности.
        with open(os.path.join(ROOT, "whale_api.py"), encoding="utf-8") as f:
            api = f.read()
        self.assertIn('funding = take("funding", load_funding, {}, True)', api)
        # Hyperliquid — своим запросом, не из базы бота (она отставала).
        self.assertNotIn("hl_funding_rate", api.split("def load_funding(")[1].split("\ndef ")[0])
        self.assertNotIn("def fund_hl_rows(", api)
        self.assertNotIn('was.get("fund")', api)


if __name__ == "__main__":
    unittest.main()
