"""Копирование спота на BSC, сторона API (wt_bsccopy.py): только владелец, только
свои команды, ключа кошелька нет нигде. Служба подменена сокетом во временном каталоге."""
from __future__ import annotations

import ast
import contextlib
import io
import json
import os
import re
import socket
import sys
import tempfile
import threading
import unittest
from collections.abc import Iterator
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import whale_api as api  # noqa: E402
import wt_bsccopy as bc  # noqa: E402

OWNER = "546348566"
W = "0xd0a5eff0d988997bbef7aa3f58f5c2d46513b8a6"
CLIENT = ("src/lib/bsccopy.ts", "src/screens/BscCopyScreen.tsx")


def read(path: str) -> str:
    with open(os.path.join(ROOT, path), encoding="utf-8") as f:
        return f.read()


@contextlib.contextmanager
def service(reply: bytes, n: int = 1) -> Iterator[list[bytes]]:
    """Служба: запоминает команды, отвечает одним и тем же."""
    got: list[bytes] = []
    with tempfile.TemporaryDirectory() as d, socket.socket(socket.AF_UNIX) as srv:
        first = os.path.join(d, "s", "p.sock")
        path = first if n == 1 else os.path.join(d, f"s-{n}", "p.sock")
        os.mkdir(os.path.dirname(path))
        srv.bind(path)
        srv.listen(4)

        def run() -> None:
            with contextlib.suppress(OSError):
                while True:
                    c, _ = srv.accept()
                    with c, contextlib.suppress(OSError):
                        got.append(c.recv(4096))
                        c.sendall(reply)

        threading.Thread(target=run, daemon=True).start()
        with mock.patch.object(bc, "SOCK", first):
            yield got
        with contextlib.suppress(OSError):
            srv.shutdown(socket.SHUT_RDWR)


def request(method: str, path: str, chat: str, body: object = None) -> tuple[int, dict[str, object]]:
    data = json.dumps(body or {}).encode()
    raw = f"{method} {path} HTTP/1.1\r\nHost: x\r\nX-Api-Key: k\r\nContent-Length: {len(data)}\r\n\r\n".encode() + data
    h = api.Handler.__new__(api.Handler)
    h.rfile, h.wfile = io.BytesIO(raw), io.BytesIO()
    h.client_address, h.request, h.close_connection = ("127.0.0.1", 1), None, True
    h.server = mock.Mock()
    with mock.patch.object(api, "API_KEY", "k"), mock.patch.object(api, "OWNER_CHAT_ID", OWNER), \
            mock.patch.object(api.Handler, "_user", return_value=chat), mock.patch.object(api._limiter, "allow", return_value=True), \
            mock.patch("sys.stdout", io.StringIO()), mock.patch.object(api.sys, "stderr", io.StringIO()):
        h.handle_one_request()
    head, _, out = h.wfile.getvalue().partition(b"\r\n\r\n")
    return int(head.split()[1]), json.loads(out)


class RoutesTest(unittest.TestCase):
    CALLS = (("GET", "", None, ["status"]), ("POST", "/start", None, ["start"]), ("POST", "/stop", None, ["stop"]),
             ("POST", "/add", {"wallet": f" {W.upper().replace('0X', '0x')} "}, ["add", W]), ("POST", "/remove", {"wallet": W}, ["remove", W]),
             ("POST", "/set", {"name": "amount_usd", "value": 7.5}, ["set", "amount_usd", "7.5"]))

    def test_owner_reaches_the_service(self) -> None:
        with service(b'{"ok": true, "x": 1}\n') as got:
            for method, path, body, cmd in self.CALLS:
                self.assertEqual(request(method, "/api/owner/bsccopy" + path, OWNER, body), (200, {"ok": True, "x": 1, "wallets": [1]}), path)
                self.assertEqual(json.loads(got[-1]), {"cmd": cmd})

    def test_strangers_see_nothing_and_change_nothing(self) -> None:
        with service(b'{"ok": true}\n') as got:
            for method, path, body, _ in self.CALLS:
                for chat in ("123", OWNER + "0", " " + OWNER):
                    self.assertEqual(request(method, "/api/owner/bsccopy" + path, chat, body), (404, {"ok": False, "error": "not_found"}), path)
                self.assertIn(request(method, "/api/owner/bsccopy" + path, "", body)[0], (401, 404))
            self.assertEqual(got, [])

    def test_every_route_asks_for_the_owner(self) -> None:
        lines = read("whale_api.py").splitlines()
        found = [i for i, x in enumerate(lines) if '"/api/owner/bsccopy' in x]
        self.assertEqual(len(found), 6)
        for i in found:
            self.assertIn("_owner_or_404(", "\n".join(lines[i:i + 8]))


class ServiceTest(unittest.TestCase):
    def test_bad_input_never_reaches_the_service(self) -> None:
        with service(b'{"ok": true}\n') as got:
            for body in (None, [], {}, {"wallet": 5}, {"wallet": W[:-1]}, {"wallet": W + "0"}, {"wallet": "0x" + "g" * 40}, {"wallet": W + "\nx"}):
                self.assertEqual(bc.wallet("add", body), {"ok": False, "error": "bad_wallet", "wallets": [1]}, body)
            for body in (None, {}, {"name": "amount_usd"}, {"name": "amount_usd", "value": "7"}, {"name": "amount_usd", "value": True},
                         {"name": "enabled", "value": 1}, {"name": "reserve_bnb", "value": 1}, {"name": ["amount_usd"], "value": 1}):
                self.assertEqual(bc.setting(body), {"ok": False, "error": "bad", "wallets": [1]}, body)
            self.assertEqual(got, [])

    def test_service_is_down_or_talks_junk(self) -> None:
        with mock.patch.object(bc, "SOCK", "/nonexistent/p.sock"):
            self.assertEqual(bc.status(), {"ok": False, "error": "no_service", "wallets": [1]})
        for junk in (b"", b"{", b"\xff\n", b"[]\n", b"null\n", b"[" * 200_000 + b"\n"):
            with service(junk):
                self.assertEqual(bc.status(), {"ok": False, "error": "no_service", "wallets": [1]}, junk)
        with mock.patch.object(bc, "MAX", 100), service(b'{"ok": true, "x": "' + b"y" * 200 + b'"}\n'):
            self.assertEqual(bc.status(), {"ok": False, "error": "no_service", "wallets": [1]})
        with service(b'{"ok": false, "error": "<b>x</b>"}\n'):
            self.assertEqual(bc.switch(True, {}), {"ok": False, "error": "bad", "wallets": [1]})      # чужих строк в ответе нет
        with service(b""), mock.patch.object(bc, "TIMEOUT", 0.05), mock.patch.object(bc.socket.socket, "settimeout") as wait:
            bc.status()
            wait.assert_called_once_with(0.05)                                    # зависшая служба не держит поток API
        with service(b""), mock.patch.object(bc, "TIMEOUT", 0.05), mock.patch.object(bc.socket.socket, "recv", side_effect=TimeoutError):
            self.assertEqual(bc.status(), {"ok": False, "error": "no_service", "wallets": [1]})


class WalletsTest(unittest.TestCase):
    """Просьба владельца 28.12.2026: «чтобы 2–3 кошелька торговали одновременно»."""

    def test_command_goes_to_the_named_wallet_only(self) -> None:
        with service(b'{"ok": true}\n', 2) as got:                         # отвечает только второй
            self.assertEqual(request("GET", "/api/owner/bsccopy?n=2", OWNER)[1], {"ok": True, "wallets": [1, 2]})
            self.assertEqual(request("GET", "/api/owner/bsccopy?n=1", OWNER)[1], {"ok": False, "error": "no_service", "wallets": [1, 2]})
            self.assertEqual(request("GET", "/api/owner/bsccopy", OWNER)[1]["error"], "no_service")
            self.assertEqual(len(got), 1)
            for op, body in (("start", {}), ("stop", {}), ("add", {"wallet": W}), ("remove", {"wallet": W}), ("set", {"name": "amount_usd", "value": 7})):
                for n, ok in ((2, True), ("2", True), (1, False), (3, False), (0, False), ("../x", False), ([2], False), (True, False), (2.0, False)):
                    was = len(got)
                    r = request("POST", f"/api/owner/bsccopy/{op}", OWNER, {**body, "n": n})[1]
                    self.assertEqual((r["ok"], len(got) - was), (ok, int(ok)), (op, n))

    def test_stopped_wallet_stays_on_the_list(self) -> None:
        with tempfile.TemporaryDirectory() as d, mock.patch.object(bc, "SOCK", os.path.join(d, "s", "p.sock")):
            self.assertEqual(bc.wallets(), [1])
            os.mkdir(os.path.join(d, "s-3"))
            self.assertEqual(bc.status(3), {"ok": False, "error": "no_service", "wallets": [1, 3]})
            self.assertEqual(bc.status(2), {"ok": False, "error": "bad", "wallets": [1, 3]})
            for n in (10, 11):                                              # «до 10 кошельков»
                os.mkdir(os.path.join(d, f"s-{n}"))
            self.assertEqual(bc.wallets(), [1, 3, 10])
        self.assertEqual(bc.sock(2).replace("-2", ""), bc.SOCK)


class PolicyTest(unittest.TestCase):
    def test_server_only_talks_to_the_local_socket(self) -> None:
        tree = ast.parse(read("wt_bsccopy.py"))
        found = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        found |= {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        self.assertEqual(found, {"__future__", "json", "os", "re", "socket", "typing"})
        self.assertEqual(set(re.findall(r"AF_\w+", read("wt_bsccopy.py"))), {"AF_UNIX"})
        calls = {n.func.id for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
        self.assertFalse(calls & {"open", "eval", "exec", "compile", "__import__", "print"}, calls)

    def test_client(self) -> None:
        for path in CLIENT:
            code = re.sub(r"/\*.*?\*/", "", read(path), flags=re.S)
            for bad in (r"innerHTML", r"dangerouslySet", r"\beval\s*\(", r"\bfetch\s*\(", r"\bcall<", r"localStorage", r"sessionStorage",
                        r"window\.open", r"\bhref\b", r"\bsrc=", r"console\."):
                self.assertIsNone(re.search(bad, code), f"{path}: {bad}")
        self.assertNotRegex(read(CLIENT[0]), r"(?m)^\s*import\b")
        calls = [x for x in read("src/lib/api.ts").split(";") if "/api/owner/bsccopy" in x]
        self.assertEqual(len(calls), 2)
        for x in calls:
            self.assertIn(".then(checkBscCopy)", x)

    def test_no_place_for_a_secret(self) -> None:
        # Фраза и ключ вводятся только на сервере: во вкладке для них нет ни поля, ни команды.
        text = "".join(read(p) for p in ("wt_bsccopy.py", *CLIENT))
        self.assertNotRegex(text, r"(?i)mnemonic|private.?key|wallet_key|setkey|type=\"password\"")
        self.assertEqual(len(re.findall(r"<input", read(CLIENT[1]))), 2)       # адрес кошелька и число настройки


if __name__ == "__main__":
    unittest.main()
