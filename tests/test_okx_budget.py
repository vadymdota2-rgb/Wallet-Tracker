# © 2026 Wallet Tracker. Все права защищены — см. LICENSE.
"""Публичные запросы OKX с адреса сервера (wt_okx_budget): правило — по
общим случаям с WhaleScanner (autotrade_core.okx_decide), файл учёта,
ожидание места и что все запросы API к публичному OKX идут через него
(get_json)."""
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import whale_api as api
import wt_okx_budget as ob

FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "okx_budget_cases.json")
TICKER = "/api/v5/market/ticker"


class RuleTest(unittest.TestCase):
    def test_shared_cases_with_whalescanner(self):
        with open(FIX, encoding="utf-8") as f:
            cases = json.load(f)["cases"]
        self.assertGreaterEqual(len(cases), 20)
        for c in cases:
            out, ok, left = ob.decide(c["led"], c["ep"], c["trade"], c["now_ms"])
            self.assertEqual((ok, left, out), (c["ok"], c["left"], c["after"]), c["name"])

    def test_endpoint(self):
        self.assertEqual(ob.endpoint("https://www.okx.com/api/v5/market/ticker?instId=BTC-USDT"), TICKER)
        self.assertEqual(ob.endpoint("https://www.okx.com/api/v5/public/instruments#x"), "/api/v5/public/instruments")
        for url in ("https://my.okx.com/join/x", "https://api.bybit.com/v5/market/tickers", "https://www.okx.com.evil/api/v5/x",
                    "http://www.okx.com/api/v5/market/ticker", "wss://ws.okx.com/ws/v5/public"):
            self.assertIsNone(ob.endpoint(url), url)


class LedgerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "okx_budget.json")

    def write(self, led) -> None:
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(led if isinstance(led, str) else json.dumps(led))

    def read(self):
        with open(self.path, encoding="utf-8") as f:
            return json.load(f)

    def test_file_half_for_trading(self):
        now = 1_800_000_000_000
        self.write({"auto_at": now - 1000, "ep": {TICKER: {str(now // 1000): [3, 3]}}})
        for i in range(7):
            self.assertTrue(ob.take_ledger(self.path, TICKER, now), i)
        self.assertFalse(ob.take_ledger(self.path, TICKER, now), "половина пути — торговле")
        self.assertTrue(ob.take_ledger(self.path, "/api/v5/market/books", now), "пути — отдельно")
        self.assertEqual(self.read(), {"auto_at": now - 1000, "ep": {TICKER: {str(now // 1000): [10, 3]},
                                                                      "/api/v5/market/books": {str(now // 1000): [1, 0]}}})
        self.write("{мусор")
        self.assertTrue(ob.take_ledger(self.path, TICKER, now), "порча — учёт с нуля")
        self.assertIsNone(ob.take_ledger(os.path.join(self.tmp.name, "нет", "x.json"), TICKER, now), "нет каталога")
        with mock.patch.object(ob.wt_hl_budget.os, "pwrite", side_effect=OSError(28, "нет места")):
            self.assertIsNone(ob.take_ledger(self.path, TICKER, now), "не записать — как нет учёта")

    def test_take_waits_for_room_then_gives_up(self):
        """Места нет — ждём (окно — 2 с); освободилось — можно; не
        освободилось за WAIT_S — нельзя."""
        clock = iter([0.0, 0.0, 0.5])
        with mock.patch.object(ob, "take_ledger", side_effect=[False, True]) as tl, \
                mock.patch.object(ob.time, "monotonic", lambda: next(clock)), mock.patch.object(ob.time, "sleep") as sl:
            self.assertTrue(ob.take(TICKER, self.path))
        self.assertEqual([c.args[:2] for c in tl.call_args_list], [(self.path, TICKER)] * 2)
        sl.assert_called_once_with(ob.STEP_S)
        clock = iter([0.0, 0.0, 1.0, 2.0])
        with mock.patch.object(ob, "take_ledger", return_value=False) as tl, \
                mock.patch.object(ob.time, "monotonic", lambda: next(clock)), mock.patch.object(ob.time, "sleep") as sl:
            self.assertFalse(ob.take(TICKER, self.path))
        self.assertEqual((tl.call_count, sl.call_count), (3, 2), "ждёт не дольше WAIT_S")

    def test_without_ledger_is_old_behaviour_logged_once(self):
        self.assertTrue(ob.take(TICKER, os.path.join(self.tmp.name, "нет", "x.json")), "модуля нет — как раньше")
        with mock.patch.object(ob, "take_ledger", return_value=None), mock.patch.object(ob, "_warned", []), \
                mock.patch("sys.stdout", io.StringIO()) as out:
            self.assertTrue(ob.take(TICKER, self.path))
            self.assertTrue(ob.take(TICKER, self.path))
        self.assertEqual(out.getvalue().count("общий учёт запросов OKX недоступен"), 1)
        with mock.patch.object(ob, "PATH", self.path):
            self.assertTrue(ob.take(TICKER))
        self.assertEqual(self.read()["ep"][TICKER][next(iter(self.read()["ep"][TICKER]))], [1, 0], "по умолчанию — PATH")


class GetJsonTest(unittest.TestCase):
    """Все запросы API к публичному OKX — через учёт (get_json); места нет —
    None без запроса (как сбой сети: прошлый ответ)."""

    def test_okx_through_budget(self):
        with mock.patch.object(api.wt_okx_budget, "take", return_value=False) as take, \
                mock.patch.object(api, "_get_json_raw") as raw:
            self.assertIsNone(api.get_json("https://www.okx.com/api/v5/market/ticker?instId=BTC-USDT", timeout=5.0))
        take.assert_called_once_with(TICKER)
        raw.assert_not_called()
        with mock.patch.object(api.wt_okx_budget, "take", return_value=True), \
                mock.patch.object(api, "_get_json_raw", return_value={"code": "0"}) as raw:
            self.assertEqual(api.get_json("https://www.okx.com/api/v5/public/instruments?instType=SWAP", 20), {"code": "0"})
        raw.assert_called_once()
        with mock.patch.object(api.wt_okx_budget, "take") as take, \
                mock.patch.object(api, "_get_json_raw", return_value={"x": 1}):
            self.assertEqual(api.get_json("https://api.bybit.com/v5/market/tickers?category=spot"), {"x": 1})
        take.assert_not_called()

    def test_service_alive_and_ticker_half_taken(self):
        """Служба жива, половина предела цены выбрана — этому API нельзя."""
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "okx_budget.json")
            now = int(api.time.time() * 1000)
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"auto_at": now, "ep": {TICKER: {str(now // 1000 + s): [10, 0] for s in range(-1, 4)}}}, f)
            with mock.patch.object(api.wt_okx_budget, "PATH", path), mock.patch.object(api.wt_okx_budget, "WAIT_S", 0.0), \
                    mock.patch.object(api, "_get_json_raw") as raw:
                self.assertIsNone(api.get_json("https://www.okx.com/api/v5/market/ticker?instId=BTC-USDT"))
            raw.assert_not_called()


if __name__ == "__main__":
    unittest.main()
