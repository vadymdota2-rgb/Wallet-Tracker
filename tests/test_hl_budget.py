# © 2026 Wallet Tracker. Все права защищены — см. LICENSE.
"""Общий бюджет Hyperliquid сервера (wt_hl_budget): правило — по общим
случаям с WhaleScanner (hl_budget.h, autotrade_live.hl_decide), файл учёта,
и что все запросы API к Hyperliquid идут через него: hl_post,
validatorSummaries и история цен доминации (wt_dom)."""
import io
import json
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import whale_api as api
import wt_dom
import wt_hl_budget as hb

FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "hl_budget_cases.json")


class RuleTest(unittest.TestCase):
    def test_shared_cases_with_whalescanner(self):
        with open(FIX, encoding="utf-8") as f:
            cases = json.load(f)["cases"]
        self.assertGreaterEqual(len(cases), 15)
        for c in cases:
            out, ok, left = hb.decide(c["led"], c["weight"], c["autotrade"], c["now_ms"])
            self.assertEqual((ok, left, out), (c["ok"], c["left"], c["after"]), c["name"])

    def test_weights(self):
        self.assertEqual(hb.weight({"type": "allMids"}), 2)
        self.assertEqual(hb.weight({"type": "metaAndAssetCtxs"}), 20)
        # Свечи: 20 и по 1 за каждые 60 свечей окна; неизвестно — как за 5000.
        req = {"coin": "BTC", "interval": "1h", "startTime": 0, "endTime": 999 * 3_600_000}
        self.assertEqual(hb.weight({"type": "candleSnapshot", "req": req}), 20 + 17)
        self.assertEqual(hb.weight({"type": "candleSnapshot", "req": {**req, "endTime": 10**15}}), 20 + 84, "не больше 5000 свечей")
        for bad in ({"type": "candleSnapshot"}, {"type": "candleSnapshot", "req": {**req, "interval": "7m"}},
                    {"type": "candleSnapshot", "req": {**req, "endTime": 0}}, {"type": "candleSnapshot", "req": 5}):
            self.assertEqual(hb.weight(bad), 20 + 84, bad)


class LedgerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "hl_budget.json")

    def write(self, led) -> None:
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(led if isinstance(led, str) else json.dumps(led))

    def test_file_reserve_and_failures(self):
        now = 1_800_000_000_000
        # Служба автоторговли жива и потратила 100 — резерв 200: этому API — до 950.
        self.write({"auto_at": now - 1000, "sec": {str(now // 1000 - 1): [100, 100]}})
        self.assertTrue(hb.take_ledger(self.path, 900, now))
        self.assertTrue(hb.take_ledger(self.path, 50, now))
        self.assertFalse(hb.take_ledger(self.path, 1, now), "дальше — резерв автоторговли")
        with open(self.path, encoding="utf-8") as f:
            led = json.load(f)
        self.assertEqual(led, {"auto_at": now - 1000, "sec": {str(now // 1000 - 1): [100, 100], str(now // 1000): [950, 0]}})
        self.write("{мусор")
        self.assertTrue(hb.take_ledger(self.path, 20, now), "порча — учёт с нуля")
        self.write("x" * ((1 << 20) + 70000))
        self.assertTrue(hb.take_ledger(self.path, 20, now), "огромный файл — не дальше 1 МБ, с нуля")
        self.assertIsNone(hb.take_ledger(os.path.join(self.tmp.name, "нет", "x.json"), 2, now), "нет каталога")
        with mock.patch.object(hb.os, "pwrite", side_effect=OSError(28, "нет места")):
            self.assertIsNone(hb.take_ledger(self.path, 2, now), "не записать — как нет учёта")

    def test_unusable_ledger_is_logged_once(self):
        """Каталог модуля есть, а файл учёта не открыть — одна строка в журнал."""
        with mock.patch.object(hb, "take_ledger", return_value=None), mock.patch.object(hb, "_warned", []), \
                mock.patch("sys.stdout", io.StringIO()) as out:
            self.assertTrue(hb.take({"type": "meta"}, self.path))
            self.assertTrue(hb.take({"type": "meta"}, self.path))
        self.assertEqual(out.getvalue().count("общий учёт бюджета Hyperliquid недоступен"), 1)

    def test_take_without_ledger_is_old_behaviour(self):
        """Модуля автоторговли нет (каталога нет) — как до общего бюджета: можно."""
        self.assertTrue(hb.take({"type": "meta"}, os.path.join(self.tmp.name, "нет", "x.json")))
        self.write({"auto_at": 0, "sec": {}})
        with mock.patch.object(hb.time, "time", return_value=1_800_000_000.0):
            self.write({"auto_at": 1_800_000_000_000 - 1000, "sec": {"1799999999": [1150, 1150]}})
            self.assertFalse(hb.take({"type": "meta"}, self.path), "служба выбрала всё — этому API нельзя")


def post(path: str, payload: bytes) -> tuple[int, object]:
    """POST целиком через Handler, без сокета и без подписи Telegram (как nginx /klines-hl)."""
    h = api.Handler.__new__(api.Handler)
    req = (f"POST {path} HTTP/1.1\r\nHost: x\r\nX-Api-Key: k\r\nContent-Length: {len(payload)}\r\n\r\n").encode() + payload
    h.rfile, h.wfile = io.BytesIO(req), io.BytesIO()
    h.client_address, h.request, h.close_connection = ("127.0.0.1", 1), None, True
    h.server = mock.Mock()
    with mock.patch.object(api, "API_KEY", "k"), mock.patch.object(api.sys, "stderr", io.StringIO()):
        h.handle_one_request()
    head, _, raw = h.wfile.getvalue().partition(b"\r\n\r\n")
    return int(head.split()[1]), json.loads(raw)


class KlinesTest(unittest.TestCase):
    """Свечи графика (/klines-hl → /api/klines-hl): раньше nginx ходил в
    Hyperliquid сам, мимо общего бюджета; теперь — только запрос свечей, по
    образцу, и через бюджет."""

    def good(self) -> dict:
        now = int(time.time() * 1000)
        return {"type": "candleSnapshot", "req": {"coin": "xyz:NVDA", "interval": "1h", "startTime": now - 3_600_000, "endTime": now}}

    def test_body_only_known_fields(self):
        g = self.good()
        self.assertEqual(api.klines_hl_body(g), g)
        self.assertEqual(api.klines_hl_body({**g, "req": {**g["req"], "coin": "kPEPE"}})["req"]["coin"], "kPEPE")
        now = int(time.time() * 1000)
        for bad in ({**g, "type": "clearinghouseState"}, {**g, "user": "0x1"}, {"type": "candleSnapshot"},
                    {**g, "req": {**g["req"], "extra": 1}}, {**g, "req": {**g["req"], "coin": "../x"}},
                    {**g, "req": {**g["req"], "coin": "A" * 25}}, {**g, "req": {**g["req"], "interval": "7m"}},
                    {**g, "req": {**g["req"], "startTime": "1"}}, {**g, "req": {**g["req"], "startTime": True}},
                    {**g, "req": {**g["req"], "startTime": now, "endTime": now}},
                    {**g, "req": {**g["req"], "endTime": now + 2 * 86_400_000}}, {**g, "req": 5}, {}):
            self.assertIsNone(api.klines_hl_body(bad), bad)

    def test_route_open_to_all_and_through_budget(self):
        g = self.good()
        rows = [{"t": 1, "o": "1", "h": "1", "l": "1", "c": "1", "v": "1"}]
        with mock.patch.object(api, "hl_post", return_value=rows) as hp:
            code, body = post("/api/klines-hl", json.dumps(g).encode())
        self.assertEqual((code, body), (200, rows), "без подписи Telegram — как сам график")
        self.assertEqual(hp.call_args.args[0], g)
        self.assertEqual(hp.call_args.kwargs["max_bytes"], api.HL_KLINES_MAX_BYTES)
        with mock.patch.object(api, "hl_post", return_value=None):
            self.assertEqual(post("/api/klines-hl", json.dumps(g).encode()), (503, {"ok": False, "error": "busy"}))
        with mock.patch.object(api, "hl_post") as hp:
            self.assertEqual(post("/api/klines-hl", b'{"type": "userFills", "user": "0x1"}')[0], 400)
        hp.assert_not_called()
        with mock.patch.object(api.wt_hl_budget, "take", return_value=False), \
                mock.patch.object(api.urllib.request, "urlopen") as op:
            self.assertEqual(post("/api/klines-hl", json.dumps(g).encode())[0], 503, "бюджет занят — 503, не в кэш")
        op.assert_not_called()

    def test_nginx_goes_through_api(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "nginx.conf"), encoding="utf-8") as f:
            conf = f.read()
        block = conf[conf.index("location = /klines-hl {"):]
        block = block[:block.index("\n    }\n")]
        self.assertIn("proxy_pass http://whale_api/api/klines-hl;", block)
        self.assertIn('proxy_set_header X-Api-Key "__API_KEY__";', block)
        self.assertIn("proxy_cache_valid 200 4s;", block, "503 (бюджет занят) — не в кэш")
        self.assertNotIn("api.hyperliquid.xyz", conf, "в Hyperliquid nginx сам не ходит")


class CallersTest(unittest.TestCase):
    """Каждый запрос API к Hyperliquid — через общий бюджет."""

    def test_hl_post_without_budget_does_not_ask(self):
        with mock.patch.object(api.wt_hl_budget, "take", return_value=False) as take, \
                mock.patch.object(api.urllib.request, "urlopen") as op:
            self.assertIsNone(api.hl_post({"type": "allMids"}))
        take.assert_called_once_with({"type": "allMids"})
        op.assert_not_called()

    def test_dom_history_waits_like_429(self):
        with mock.patch.object(wt_dom, "HL_TAKE", lambda _b: False), mock.patch.object(wt_dom, "_opener") as op, \
                self.assertRaises(wt_dom._Limited):
            wt_dom._fetch(wt_dom.INFO, {"type": "candleSnapshot"}, 5.0)
        op.open.assert_not_called()


if __name__ == "__main__":
    unittest.main()
