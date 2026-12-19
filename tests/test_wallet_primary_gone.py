"""«Основного кошелька» больше нет.

Правило владельца 19.12.2026: «функция сделать основным давно не нужна»,
«убери и обработчик основного кошелька на сервере». В приложении кнопки нет,
а /api/wallets/primary — тот же 404, что у несуществующего адреса, и до
изменения базы (mutate) запрос не доходит. Удаление — как было.
"""
import io
import json
import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import whale_api as api  # noqa: E402 — после sys.path


def post(path: str, payload: dict) -> tuple[int, dict, int]:
    """POST целиком через Handler, без сокета: код, тело, сколько раз звали mutate."""
    h = api.Handler.__new__(api.Handler)
    body = json.dumps(payload).encode()
    req = (f"POST {path} HTTP/1.1\r\nHost: x\r\nX-Api-Key: k\r\nX-Telegram-Init-Data: sig\r\n"
           f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n").encode() + body
    h.rfile, h.wfile = io.BytesIO(req), io.BytesIO()
    h.client_address, h.request, h.close_connection = ("127.0.0.1", 1), None, True
    h.server = mock.Mock()
    with mock.patch.object(api, "API_KEY", "k"), \
            mock.patch.object(api.Handler, "_user", lambda _self, _qs: "77"), \
            mock.patch.object(api, "mutate", return_value={"ok": True}) as mut, \
            mock.patch.object(api, "bootstrap_cached", return_value={}), \
            mock.patch.object(api.sys, "stderr", io.StringIO()), mock.patch("sys.stdout", io.StringIO()):
        h.handle_one_request()
    head, _, raw = h.wfile.getvalue().partition(b"\r\n\r\n")
    return int(head.split()[1]), json.loads(raw), mut.call_count


class PrimaryGoneTest(unittest.TestCase):
    def test_primary_route_is_404_and_touches_nothing(self):
        self.assertEqual(post("/api/wallets/primary", {"addr": "0x" + "a" * 40}),
                         (404, {"ok": False, "error": "not_found"}, 0))

    def test_remove_still_works(self):
        code, body, calls = post("/api/wallets/remove", {"addr": "0x" + "a" * 40})
        self.assertEqual((code, body.get("ok"), calls), (200, True, 1))

    def test_no_primary_branch_in_mutate(self):
        # Ветка изменения базы убрана вместе с маршрутом, а не только спрятана.
        with open(os.path.join(ROOT, "whale_api.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertNotIn('kind == "primary"', src)
        self.assertNotIn("SET is_primary=1", src)


if __name__ == "__main__":
    unittest.main()
