# © 2026 Wallet Tracker. Все права защищены — см. LICENSE.
"""Общий бюджет Hyperliquid сервера (wt_hl_budget): правило — по общим
случаям с WhaleScanner (hl_budget.h, autotrade_live.hl_decide), файл учёта,
и что все запросы API к Hyperliquid идут через него: hl_post,
validatorSummaries и история цен доминации (wt_dom)."""
import json
import os
import sys
import tempfile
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

    def test_take_without_ledger_is_old_behaviour(self):
        """Модуля автоторговли нет (каталога нет) — как до общего бюджета: можно."""
        self.assertTrue(hb.take({"type": "meta"}, os.path.join(self.tmp.name, "нет", "x.json")))
        self.write({"auto_at": 0, "sec": {}})
        with mock.patch.object(hb.time, "time", return_value=1_800_000_000.0):
            self.write({"auto_at": 1_800_000_000_000 - 1000, "sec": {"1799999999": [1150, 1150]}})
            self.assertFalse(hb.take({"type": "meta"}, self.path), "служба выбрала всё — этому API нельзя")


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
