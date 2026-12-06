# © 2026 Wallet Tracker. Все права защищены — см. LICENSE.
"""Правила кода автоторговли — «что модулю можно» (как у карточки халвинга).

Сторона Wallet-Tracker: сервер модуля (wt_autotrade.py) только читает и
пишет файлы службы — ни сети, ни процессов; ключ друга — только во входящий
файл службы (600), ни в ответ, ни в журнал; все маршруты — только владельцу;
вкладка — без вставки HTML, eval и сети в обход api.ts, каждый ответ —
через проверку до показа. Код сервера проверяется по дереву разбора Python
(AST), вкладка — по тексту без комментариев. Расширить список — осознанная
правка этого файла, видная в ревью.
"""
import ast
import functools
import inspect
import json
import os
import re
import stat
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import wt_autotrade as at  # noqa: E402

SERVER = {"wt_autotrade.py": {"__future__", "collections.abc", "contextlib", "fcntl", "json", "math", "os", "re", "secrets",
                              "shutil", "time", "typing"},
          "wt_hl_budget.py": {"__future__", "collections.abc", "fcntl", "json", "math", "os", "time", "typing"},
          "wt_okx_budget.py": {"__future__", "os", "re", "time", "typing", "wt_hl_budget"}}
BANNED_CALLS = {"eval", "exec", "compile", "__import__", "input", "breakpoint", "globals", "locals", "vars", "setattr",
                "delattr"}
# Функции с ключом друга в руках: ключ — только во входящий файл, не в ответ и не в журнал.
KEY_FUNCS = {"_key_of", "_write_inbox", "account_add", "account_key"}
KEY_NAMES = {"key", "body", "got"}
CLIENT = ["src/lib/autotrade.ts", "src/screens/AutotradeScreen.tsx", "src/screens/autotradeUi.tsx", "src/screens/BacktestScreen.tsx"]
CLIENT_BANNED = [r"innerHTML", r"outerHTML", r"dangerouslySetInnerHTML", r"insertAdjacentHTML", r"document\.write",
                 r"\beval\s*\(", r"new\s+Function\b", r"\bfetch\s*\(", r"XMLHttpRequest", r"WebSocket", r"\bimport\s*\(",
                 r"window\.open", r"\blocation\b", r"postMessage", r"\bhref\b", r"\bsrc=", r"localStorage", r"sessionStorage",
                 r"setTimeout\(\s*['\"`]", r"setInterval\(\s*['\"`]", r"console\.(log|info|debug)"]


@functools.cache
def tree(name: str) -> ast.Module:
    with open(os.path.join(ROOT, name), encoding="utf-8") as f:
        return ast.parse(f.read())


def strip_comments(src: str) -> str:
    """Код без комментариев — правила про код, а не про пояснения к нему."""
    src = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
    return re.sub(r"(^|[^:])//[^\n]*", r"\1", src)


def read(path: str) -> str:
    with open(os.path.join(ROOT, path), encoding="utf-8") as f:
        return f.read()


class ServerPolicyTest(unittest.TestCase):
    def test_imports_are_on_the_list_and_no_network(self):
        for name, allowed in SERVER.items():
            found = set()
            for n in ast.walk(tree(name)):
                if isinstance(n, ast.Import):
                    found |= {a.name for a in n.names}
                elif isinstance(n, ast.ImportFrom):
                    found.add(n.module or "")
            self.assertLessEqual(found, allowed, f"{name}: новый импорт {found - allowed}")
            net = {m for m in found if m.split(".")[0] in ("urllib", "http", "socket", "ssl", "subprocess", "pickle", "marshal")}
            self.assertEqual(net, set(), f"{name}: ни сети, ни процессов, ни pickle")

    def test_no_dangerous_builtins(self):
        for name in SERVER:
            bad = [(n.lineno, n.func.id) for n in ast.walk(tree(name))
                   if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in BANNED_CALLS]
            bad += [(n.lineno, n.attr) for n in ast.walk(tree(name)) if isinstance(n, ast.Attribute)
                    and isinstance(n.value, ast.Name) and n.value.id == "os" and n.attr in ("system", "popen", "fork", "kill")]
            self.assertEqual(bad, [], name)

    def test_friend_key_goes_only_to_the_inbox(self):
        t = tree("wt_autotrade.py")
        funcs = {f.name: f for f in ast.walk(t) if isinstance(f, ast.FunctionDef) and f.name in KEY_FUNCS}
        self.assertEqual(set(funcs), KEY_FUNCS)
        for name, f in funcs.items():
            for n in ast.walk(f):
                # Ни в журнал…
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "print":
                    used = {m.id for a in n.args for m in ast.walk(a) if isinstance(m, ast.Name)}
                    self.assertEqual(used & KEY_NAMES, set(), f"{name}: ключ в журнал")
                # …ни в ответ.
                if isinstance(n, ast.Return) and n.value is not None and name != "_key_of":
                    used = {m.id for m in ast.walk(n.value) if isinstance(m, ast.Name)}
                    self.assertEqual(used & KEY_NAMES, set(), f"{name}: ключ в ответе")
        # Пишет ключ — только _write_inbox, файлом 600 через O_EXCL.
        src = inspect.getsource(at._write_inbox)
        self.assertIn("os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600", src)
        writers = {f.name for f in ast.walk(t) if isinstance(f, ast.FunctionDef)
                   and any(isinstance(n, ast.Constant) and n.value == "key.inbox" for n in ast.walk(f))}
        self.assertEqual(writers, {"_write_inbox"})

    def test_friend_key_never_leaves_in_reply_or_log(self):
        # Живая проверка поверх дерева: ключ друга добавлен — в ответе и выводе его нет, файл — 600.
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "beat.json"), "w", encoding="utf-8") as f:
                json.dump({"at": 1}, f)
            key = {"key": "K-not-shown-1", "secret": "S-not-shown-2", "passphrase": "P-not-shown-3"}
            with mock.patch.object(at, "_service", return_value=""), mock.patch("sys.stdout") as out:
                reply = at.account_add({"name": "Саша", **key}, d)
                acc = next(r["id"] for r in at._registry(d))
                reply2 = at.account_key({"id": acc, **key}, d)
            text = json.dumps([reply, reply2], ensure_ascii=False) + "".join(str(c) for c in out.mock_calls)
            for v in key.values():
                self.assertNotIn(v, text)
            inbox = os.path.join(at._home(d, acc), "key.inbox")
            self.assertEqual(stat.S_IMODE(os.stat(inbox).st_mode), 0o600)

    def test_reply_strings_are_ours(self):
        # Ошибки в ответе — только свои коды (пусто — ошибки нет), ни строки из запроса или файлов.
        codes = set()
        for n in ast.walk(tree("wt_autotrade.py")):
            if isinstance(n, ast.Dict):
                for k, v in zip(n.keys, n.values, strict=True):
                    if isinstance(k, ast.Constant) and k.value == "error" and isinstance(v, ast.Constant):
                        codes.add(v.value)
        self.assertTrue(codes)
        self.assertTrue(all(isinstance(c, str) and re.fullmatch(r"[a-z_]*", c) for c in codes), codes)


class RoutesPolicyTest(unittest.TestCase):
    def test_every_route_is_owner_only(self):
        api = read("whale_api.py")
        paths = set(re.findall(r'"(/api/owner/autotrade[a-z_/]*)"', api))
        self.assertGreaterEqual(len(paths), 11)
        lines = api.splitlines()
        for i, line in enumerate(lines):
            if '"/api/owner/autotrade' in line:
                block = "\n".join(lines[i:i + 12])
                self.assertIn("_owner_or_404(", block, f"строка {i + 1}: маршрут без проверки владельца")
        gate = inspect.getsource(sys.modules.get("whale_api") or __import__("whale_api"))
        part = gate[gate.index("def _owner_or_404"):]
        part = part[:part.index("\n_")]
        self.assertLess(part.index("if is_owner(chat):"), part.index('handler._json(404'))
        self.assertNotIn("403", part, "чужим — 404, о модуле не узнать")


class ClientPolicyTest(unittest.TestCase):
    def test_no_html_injection_eval_or_side_network(self):
        for path in CLIENT:
            code = strip_comments(read(path))
            for pat in CLIENT_BANNED:
                self.assertIsNone(re.search(pat, code), f"{path}: {pat}")

    def test_checks_are_pure(self):
        # Проверка ответа — без сети, хранилища и React: только типы.
        imports = re.findall(r"^\s*import\b[^\n]*", strip_comments(read("src/lib/autotrade.ts")), re.M)
        self.assertTrue(imports)
        self.assertTrue(all(i.strip().startswith("import type ") for i in imports), imports)

    def test_every_reply_is_checked_before_use(self):
        api = read("src/lib/api.ts")
        calls = re.findall(r'call<[^>]*>\(\s*[`"](/api/owner/autotrade[^`"]*)[`"][^;]*;', api, re.S)
        self.assertGreaterEqual(len(calls), 7)
        for m in re.finditer(r'call<[^>]*>\(\s*[`"](/api/owner/autotrade[^`"]*)[`"][^;]*;', api, re.S):
            self.assertRegex(m.group(0), r"\.then\(check(Autotrade|AccountDetail|TraderDetail|Run)\);$", m.group(1))
        # Экранам — только через api.ts: своих запросов у вкладки нет.
        for path in CLIENT[1:]:
            self.assertNotRegex(strip_comments(read(path)), r"\bcall<", path)


if __name__ == "__main__":
    unittest.main()
