"""Правила кода макро-глобуса — «что модулю можно» (npm test).

Если кто-то — человек или ИИ-агент — впишет в модуль опасное (eval,
процессы, новый адрес в сети, вставку HTML), спрячет глобус за Премиум
(решение владельца 29.12.2026: он бесплатный), заберёт в приложение чужую
библиотеку карт или контуры не из Natural Earth, тест упадёт. Сервер
проверяется по дереву разбора Python (AST), а не поиском текста.
"""
import ast
import importlib
import inspect
import json
import os
import re
import sys
import unittest
import unittest.mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import wt_macro as mac  # noqa: E402 — модуль лежит в корне репозитория

SERVER = os.path.join(ROOT, "wt_macro.py")
IMPORTS = {"__future__", "contextlib", "csv", "fractions", "http.client", "io", "json", "os", "re", "ssl", "sys", "threading",
           "time", "urllib.error", "urllib.parse", "urllib.request", "dataclasses", "typing", "collections.abc"}
BANNED_CALLS = {"eval", "exec", "compile", "__import__", "input", "breakpoint", "globals", "locals", "vars",
                "setattr", "delattr"}
FILE_FUNCS = {"_load", "_save"}
OS_CALLS = {"path.join", "replace", "remove", "getpid"}
CLIENT = ["src/lib/macro.ts", "src/screens/MacroScreen.tsx"]
CLIENT_BANNED = [r"innerHTML", r"outerHTML", r"dangerouslySetInnerHTML", r"insertAdjacentHTML", r"document\.write",
                 r"\beval\s*\(", r"new\s+Function\b", r"\bfetch\s*\(", r"XMLHttpRequest", r"WebSocket",
                 r"window\.open", r"\blocation\b", r"postMessage", r"sessionStorage", r"localStorage",
                 r"setTimeout\(\s*['\"`]", r"setInterval\(\s*['\"`]", r"openExternal", r"https?://"]


def server_tree() -> ast.Module:
    with open(SERVER, encoding="utf-8") as f:
        return ast.parse(f.read())


def strip_comments(src: str) -> str:
    src = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
    return re.sub(r"(^|[^:])//[^\n]*", r"\1", src)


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

    def test_files_only_for_the_disk_copy_and_no_environment(self):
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
            self.assertIn(name, FILE_FUNCS, call)
            self.assertIn(call, OS_CALLS | {"path"}, call)
        # Ключей у ОЭСР нет — окружение модулю не нужно вовсе.
        self.assertNotIn("environ", read("wt_macro.py"))

    def test_network_goes_through_one_door(self):
        calls = []
        for fn in ast.walk(server_tree()):
            if isinstance(fn, ast.FunctionDef):
                for n in ast.walk(fn):
                    if isinstance(n, ast.Attribute) and n.attr in ("open", "urlopen", "urlretrieve", "create_connection",
                                                                   "socket", "getaddrinfo"):
                        calls.append((fn.name, n.attr))
        self.assertEqual(set(calls), {("_fetch", "open")})
        body = inspect.getsource(mac._fetch)
        self.assertLess(body.index("if not _allowed(url):"), body.index("_opener.open("))
        # Адрес собирается только из своих констант и даты (без ввода снаружи).
        src = inspect.getsource(mac._sources)
        self.assertIn('_fetch(f"{url}?startPeriod={_since(now)}&format=csv", PAGE_MAX)', src)

    def test_every_address_is_https_to_the_oecd(self):
        tree = server_tree()
        urls = [n.value for n in ast.walk(tree)
                if isinstance(n, ast.Constant) and isinstance(n.value, str) and re.match(r"(?i)[a-z][a-z0-9+.-]*://", n.value)]
        self.assertEqual(urls, [mac.BASE])
        self.assertEqual(set(mac.HOSTS), {"sdmx.oecd.org"})
        for u in (mac.STES_URL, mac.CPI_URL, mac.UNE_URL, mac.GDP_URL):
            self.assertTrue(u.startswith(mac.BASE) and mac._allowed(u), u)
            self.assertNotRegex(u, r"[?#\s]")
        self.assertEqual(set(mac.SOURCES), {"stes", "cpi", "une", "gdp"})

    def test_endpoint_takes_nothing_from_outside(self):
        self.assertEqual(list(inspect.signature(mac.data).parameters), ["wait"])
        api = read("whale_api.py")
        route = api[api.index('if path in ("/macro", "/api/macro"):'):][:120]
        self.assertIn("self._json(200, macro_data())", route)
        self.assertIn("macro_data = wt_macro.data", api)
        self.assertIn("wt_macro.set_cache_dir(CACHE_DIR)", api)

    def test_globe_is_free(self):
        # Решение владельца 29.12.2026: Премиум на глобус не распространяется —
        # ни на сервере, ни в приложении (экран открыт, в меню без замка).
        api = read("whale_api.py")
        paid = api[api.index("PAID_PATHS = frozenset("):][:900]
        paid = paid[:paid.index(") for p in")]
        self.assertNotIn('"macro"', paid)
        upsell = read("src/lib/upsell.ts")
        line = next(x for x in upsell.splitlines() if x.startswith("export const LOCK_OPEN_SCREENS"))
        self.assertIn('"macro"', line)

    def test_opener_is_direct_and_strict(self):
        evil = {"HTTPS_PROXY": "http://evil.example:1", "https_proxy": "http://evil.example:1", "NO_PROXY": "", "no_proxy": ""}
        with unittest.mock.patch.dict(os.environ, evil):
            try:
                importlib.reload(mac)
                poisoned = list(mac._opener.handlers)
            finally:
                importlib.reload(mac)
        self.assertFalse(any(getattr(h, "proxies", None) for h in poisoned))
        https = [h for h in mac._opener.handlers if isinstance(h, mac.urllib.request.HTTPSHandler)]
        self.assertEqual(len(https), 1)
        ctx = https[0]._context
        self.assertGreaterEqual(ctx.minimum_version, mac.ssl.TLSVersion.TLSv1_2)
        self.assertEqual(ctx.verify_mode, mac.ssl.CERT_REQUIRED)
        self.assertTrue(ctx.check_hostname)
        self.assertTrue(any(isinstance(h, mac._NoRedirect) for h in mac._opener.handlers))
        self.assertIsNone(mac._NoRedirect().redirect_request())

    def test_tls_minimum_does_not_depend_on_the_system(self):
        def loose():
            ctx = mac.ssl.SSLContext(mac.ssl.PROTOCOL_TLS_CLIENT)
            ctx.minimum_version = mac.ssl.TLSVersion.MINIMUM_SUPPORTED
            return ctx
        with unittest.mock.patch.object(mac.ssl, "create_default_context", loose):
            ctx = mac._tls()
        self.assertEqual(ctx.minimum_version, mac.ssl.TLSVersion.TLSv1_2)

    def test_reply_strings_are_ours(self):
        lits = set()
        for n in ast.walk(server_tree()):
            if isinstance(n, ast.Dict):
                for k, v in zip(n.keys, n.values, strict=True):
                    if isinstance(k, ast.Constant) and k.value == "error" and isinstance(v, ast.Constant):
                        lits.add(v.value)
        self.assertEqual(lits, {"no_data"})


class ClientPolicyTest(unittest.TestCase):
    def test_no_html_injection_eval_storage_or_side_network(self):
        for path in CLIENT:
            code = strip_comments(read(path))
            for pat in CLIENT_BANNED:
                self.assertIsNone(re.search(pat, code), f"{path}: {pat}")

    def test_only_own_dynamic_import_and_no_map_library(self):
        code = strip_comments(read("src/screens/MacroScreen.tsx"))
        self.assertEqual(re.findall(r"\bimport\s*\(([^)]*)\)", code), ['"../assets/globe.json"'])
        pkg = json.loads(read("package.json"))
        deps = set(pkg.get("dependencies", {})) | set(pkg.get("devDependencies", {}))
        self.assertFalse({d for d in deps if re.search(r"d3|topojson|leaflet|mapbox|maplibre|globe|three", d)}, deps)

    def test_calculation_is_pure(self):
        code = strip_comments(read("src/lib/macro.ts"))
        imports = re.findall(r"^\s*import\b[^\n]*", code, re.M)
        self.assertTrue(all(re.match(r"\s*import type\b", i) for i in imports), imports)

    def test_globe_outlines_are_natural_earth(self):
        globe = json.loads(read("src/assets/globe.json"))
        self.assertEqual(globe["v"], 1)
        ids = {c["id"] for c in globe["c"]} - {""}
        self.assertEqual(ids, set(mac.COUNTRIES))
        tool = read("tools/build-globe.py")
        self.assertIn("Natural Earth", tool)
        self.assertIn("world-atlas 2.0.2", tool)
        self.assertEqual(set(re.findall(r'"([A-Z]{3})"', tool.split("ISO_N3 = {")[1].split("}")[0])), set(mac.COUNTRIES))
        lic = read("LICENSE")
        self.assertIn("Natural Earth", lic)
        self.assertIn("OECD", lic)
        macro = read("src/lib/macro.ts")
        self.assertEqual(set(re.findall(r"\b([A-Z]{3}): \"", macro.split("export const ISO2")[1].split("};")[0])), set(mac.COUNTRIES))

    def test_device_copy_is_checked(self):
        api = read("src/lib/api.ts")
        body = api[api.index("export function savedMacro()"):][:300]
        self.assertIn("validMacro(hit.v)", body)
        self.assertIn("dropSaved(MACRO_SAVED)", body)
        self.assertIn('const MACRO_SAVED = "wt-macro-v1";', api)


if __name__ == "__main__":
    unittest.main()
