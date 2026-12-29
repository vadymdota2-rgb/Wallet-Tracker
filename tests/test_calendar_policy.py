"""Правила кода календаря — «что модулю можно» (npm test).

Если кто-то — человек или ИИ-агент — впишет в модуль опасное (eval,
процессы, новый адрес в сети, вставку HTML) или вернёт источник, который
владелец убрал (ForexFactory, Nasdaq, Binance, листинги OKX и Bybit, Банк
Англии, экспирации опционов, разлоки; решение 29.12.2026: разрешения на их
показ нет), спрячет календарь за Премиум или обход блокировки по стране,
тест упадёт.
Сервер проверяется по дереву разбора Python (AST), а не поиском текста.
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
import wt_calendar as cal  # noqa: E402 — модуль лежит в корне репозитория

SERVER = os.path.join(ROOT, "wt_calendar.py")
IMPORTS = {"__future__", "calendar", "collections.abc", "contextlib", "html", "http.client", "json", "os",
           "re", "ssl", "sys", "threading", "time", "urllib.error", "urllib.parse", "urllib.request", "dataclasses",
           "datetime", "typing", "zoneinfo"}
BANNED_CALLS = {"eval", "exec", "compile", "__import__", "input", "breakpoint", "globals", "locals", "vars",
                "setattr", "delattr"}
# Файлы — только у копии расписаний; окружение — только контакт для BLS.
FILE_FUNCS = {"_load", "_save"}
OS_CALLS = {"path.join", "replace", "remove", "getpid"}
# Убранные источники, их адреса и обход блокировок — ни в коде, ни в приложении.
BANNED_SOURCES = re.compile(r"(?i)binance|forexfactory|faireconomy|nasdaq|coinbase|kraken|coingecko|/xr/|relay|ретранслят"
                            r"|bankofengland|okx|bybit|deribit|tokenomist|defillama|cryptorank|tokenomics")
CLIENT = ["src/lib/calendar.ts", "src/screens/CalendarScreen.tsx"]
CLIENT_BANNED = [r"innerHTML", r"outerHTML", r"dangerouslySetInnerHTML", r"insertAdjacentHTML", r"document\.write",
                 r"\beval\s*\(", r"new\s+Function\b", r"\bfetch\s*\(", r"XMLHttpRequest", r"WebSocket", r"\bimport\s*\(",
                 r"window\.open", r"\blocation\b", r"postMessage", r"sessionStorage",
                 r"setTimeout\(\s*['\"`]", r"setInterval\(\s*['\"`]"]


def server_tree() -> ast.Module:
    with open(SERVER, encoding="utf-8") as f:
        return ast.parse(f.read())


def strip_comments(src: str) -> str:
    src = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
    return re.sub(r"(^|[^:])//[^\n]*", r"\1", src)


def docstrings(tree: ast.Module) -> set[int]:
    out = set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.Module, ast.FunctionDef, ast.ClassDef)) and n.body:
            first = n.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                out.add(id(first.value))
    return out


def read(path: str) -> str:
    with open(os.path.join(ROOT, path), encoding="utf-8") as f:
        return f.read()


class ServerPolicyTest(unittest.TestCase):
    def test_imports_are_on_the_list(self):
        found = set()
        for n in ast.walk(server_tree()):
            if isinstance(n, ast.Import):
                found |= {a.name for a in n.names}
            elif isinstance(n, ast.ImportFrom):
                found.add(n.module or "")
        self.assertLessEqual(found, IMPORTS, f"новый импорт: {found - IMPORTS}")

    def test_no_dangerous_builtins(self):
        bad = [(n.lineno, n.func.id) for n in ast.walk(server_tree())
               if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in BANNED_CALLS]
        self.assertEqual(bad, [])

    def test_files_only_for_the_disk_copy_and_env_only_for_the_contact(self):
        opens, oss = [], []
        for fn in ast.walk(server_tree()):
            if not isinstance(fn, ast.FunctionDef):
                continue
            for n in ast.walk(fn):
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "open":
                    opens.append(fn.name)
                if isinstance(n, ast.Attribute) and isinstance(n.value, (ast.Name, ast.Attribute)):
                    full = ast.unparse(n)
                    if full.startswith("os."):
                        oss.append((fn.name, full[3:]))
        self.assertEqual(set(opens), FILE_FUNCS)
        for name, call in oss:
            if call.startswith("environ"):
                self.assertIn((name, call), {("_fetch", "environ.get"), ("_fetch", "environ")})
                continue
            self.assertIn(name, FILE_FUNCS, call)
            self.assertIn(call, OS_CALLS | {"path"}, call)
        self.assertEqual(cal.UA_ENV, "WT_SEC_UA")
        self.assertEqual(set(cal.UA_HOSTS), {"www.bls.gov"})

    def test_network_goes_through_one_door(self):
        calls = []
        for fn in ast.walk(server_tree()):
            if isinstance(fn, ast.FunctionDef):
                for n in ast.walk(fn):
                    if isinstance(n, ast.Attribute) and n.attr in ("open", "urlopen", "urlretrieve", "create_connection",
                                                                   "socket", "getaddrinfo"):
                        calls.append((fn.name, n.attr))
        self.assertEqual(set(calls), {("_fetch", "open")})
        body = inspect.getsource(cal._fetch)
        self.assertLess(body.index("if not _allowed(url):"), body.index("_opener.open("))

    def test_every_address_is_https_to_a_known_host(self):
        tree = server_tree()
        urls = [n.value for n in ast.walk(tree)
                if isinstance(n, ast.Constant) and isinstance(n.value, str) and re.match(r"(?i)[a-z][a-z0-9+.-]*://", n.value)]
        self.assertFalse([n for n in ast.walk(tree) if isinstance(n, ast.JoinedStr)
                          and any("://" in str(getattr(v, "value", "")) for v in n.values)], "адрес с подстановкой")
        self.assertEqual(sorted(urls), sorted([cal.FED_URL, cal.BLS_URL, cal.BEA_URL, cal.CENSUS_URL, cal.ECB_URL,
                                               cal.BOJ_URL, cal.BOC_URL, cal.RBA_URL, cal.SNB_URL]))
        for u in urls:
            self.assertTrue(cal._allowed(u + "x"), u)
            self.assertRegex(u, r"^https://[a-z.]+/")
        self.assertEqual(set(cal.HOSTS), {urlhost(u) for u in urls})
        self.assertEqual(set(cal.HOSTS), {"www.federalreserve.gov", "www.bls.gov", "apps.bea.gov", "www.census.gov",
                                          "www.ecb.europa.eu", "www.boj.or.jp", "www.bankofcanada.ca", "www.rba.gov.au",
                                          "www.snb.ch"})

    def test_only_permitted_kinds_and_no_outside_modules(self):
        # Только макро: ни опционов, ни разлоков, ни экспираций CME, ни ссылок
        # наружу — данные ведомств и решения центробанков.
        for gone in ("set_options", "set_unlocks", "LINK_HOSTS", "parse_boe", "parse_okx", "parse_bybit", "_listings",
                     "_options", "_unlocks", "BOE_URL", "OKX_URL", "BYBIT_URL", "cme", "good_friday"):
            self.assertFalse(hasattr(cal, gone), gone)
        self.assertEqual(set(cal.SRC), {"FED", "BLS", "BEA", "CENSUS", "DOL", "ECB", "BOJ", "BOC", "RBA", "SNB"})
        self.assertEqual(set(cal.CCS), {"USD", "EUR", "JPY", "CAD", "AUD", "CHF"})
        kinds = {v.value for d in ast.walk(server_tree()) if isinstance(d, ast.Dict)
                 for k, v in zip(d.keys, d.values, strict=True)
                 if isinstance(k, ast.Constant) and k.value == "k" and isinstance(v, ast.Constant)}
        self.assertEqual(kinds, {"macro", "fomc"})

    def test_no_removed_sources_or_relays_in_code(self):
        # Имена убранных источников — только в пояснениях (почему их нет), не в коде.
        tree = server_tree()
        skip = docstrings(tree)
        bad = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)
               and id(n) not in skip and BANNED_SOURCES.search(n.value)]
        self.assertEqual(bad, [])
        for path in CLIENT:
            self.assertIsNone(BANNED_SOURCES.search(strip_comments(read(path))), path)

    def test_whale_api_does_not_bring_them_back(self):
        api = read("whale_api.py")
        for gone in ("nfs.faireconomy.media", "api.nasdaq.com/api/calendar", "bapi/composite/v1/public/cms",
                     "/xr/binance-www/", "cal_ev2 VALUES", "def _cal_earnings(", "def _cal_options(",
                     "wt_calendar.set_options", "wt_calendar.set_unlocks"):
            self.assertNotIn(gone, api)
        self.assertNotIn("location /xr/binance-www/", read("nginx.conf"))
        self.assertIn('self._json(200, calendar_data())', api)
        self.assertIn("calendar_data = wt_calendar.data", api)

    def test_calendar_is_free(self):
        # Решение владельца 29.12.2026: Премиум на календарь не распространяется —
        # ни на сервере, ни в приложении (экран открыт, в меню без замка).
        api = read("whale_api.py")
        paid = api[api.index("PAID_PATHS = frozenset("):][:900]
        paid = paid[:paid.index(") for p in")]
        self.assertIn('"options"', paid)
        self.assertNotIn('"calendar"', paid)
        upsell = read("src/lib/upsell.ts")
        line = next(x for x in upsell.splitlines() if x.startswith("export const LOCK_OPEN_SCREENS"))
        self.assertIn('"calendar"', line)
        app = read("src/App.tsx")
        self.assertIn("{locked && !(LOCK_OPEN_SCREENS as readonly string[]).includes(m.name)", app)

    def test_endpoint_takes_nothing_from_outside(self):
        params = inspect.signature(cal.data).parameters
        self.assertEqual(list(params), ["wait"])
        api = read("whale_api.py")
        route = api[api.index('if path in ("/calendar", "/api/calendar"):'):][:120]
        self.assertIn("calendar_data()", route)

    def test_opener_is_direct_and_strict(self):
        evil = {"HTTPS_PROXY": "http://evil.example:1", "https_proxy": "http://evil.example:1", "NO_PROXY": "", "no_proxy": ""}
        with unittest.mock.patch.dict(os.environ, evil):
            default = cal.urllib.request.build_opener()
            try:
                importlib.reload(cal)
                poisoned = list(cal._opener.handlers)
            finally:
                importlib.reload(cal)
        self.assertTrue(any(getattr(h, "proxies", None) for h in default.handlers))
        self.assertFalse(any(getattr(h, "proxies", None) for h in poisoned))
        https = [h for h in cal._opener.handlers if isinstance(h, cal.urllib.request.HTTPSHandler)]
        self.assertEqual(len(https), 1)
        ctx = https[0]._context
        self.assertGreaterEqual(ctx.minimum_version, cal.ssl.TLSVersion.TLSv1_2)
        self.assertEqual(ctx.verify_mode, cal.ssl.CERT_REQUIRED)
        self.assertTrue(ctx.check_hostname)
        self.assertEqual(set(cal.SCHEMES), {"https"})
        self.assertTrue(any(isinstance(h, cal._NoRedirect) for h in cal._opener.handlers))
        self.assertIsNone(cal._NoRedirect().redirect_request())

    def test_tls_minimum_does_not_depend_on_the_system(self):
        def loose():
            ctx = cal.ssl.SSLContext(cal.ssl.PROTOCOL_TLS_CLIENT)
            ctx.minimum_version = cal.ssl.TLSVersion.MINIMUM_SUPPORTED
            return ctx
        with unittest.mock.patch.object(cal.ssl, "create_default_context", loose):
            ctx = cal._tls()
        self.assertEqual(ctx.minimum_version, cal.ssl.TLSVersion.TLSv1_2)

    def test_reply_strings_are_ours(self):
        lits = set()
        for n in ast.walk(server_tree()):
            if isinstance(n, ast.Dict):
                for k, v in zip(n.keys, n.values, strict=True):
                    if isinstance(k, ast.Constant) and k.value == "error" and isinstance(v, ast.Constant):
                        lits.add(v.value)
        self.assertEqual(lits, {"no_data"})


def urlhost(u: str) -> str:
    return re.match(r"https://([^/]+)/", u).group(1)


class ClientPolicyTest(unittest.TestCase):
    def test_no_html_injection_eval_or_side_network(self):
        for path in CLIENT:
            code = strip_comments(read(path))
            for pat in CLIENT_BANNED:
                self.assertIsNone(re.search(pat, code), f"{path}: {pat}")

    def test_calculation_is_pure(self):
        code = strip_comments(read("src/lib/calendar.ts"))
        imports = re.findall(r"^\s*import\b[^\n]*", code, re.M)
        self.assertTrue(imports)
        self.assertTrue(all(re.match(r"\s*import type\b", i) for i in imports), imports)
        self.assertIsNone(re.search(r"\brequire\s*\(", code))

    def test_no_outside_links(self):
        for path in CLIENT:
            code = strip_comments(read(path))
            self.assertEqual(re.findall(r"https?://[^\"'`\s]+", code), [], path)
            self.assertNotIn("openExternal", code, path)
            self.assertNotIn("CoinIcon", code, path)

    def test_device_copy_is_checked(self):
        api = read("src/lib/api.ts")
        body = api[api.index("export function savedCalendar()"):][:300]
        self.assertIn("validCal(hit.v)", body)
        self.assertIn("dropSaved(CAL_SAVED)", body)
        self.assertIn('const CAL_SAVED = "wt-calendar-v2";', api)


if __name__ == "__main__":
    unittest.main()
