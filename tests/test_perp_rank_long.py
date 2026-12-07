"""Доски Hyperliquid за 90, 180 и 365 дней — не пустые навсегда: npm test.

Жалоба 07.12.2026: «Топ трейдеров → Hyperliquid → 90 дней: не показывает
больше 30 дней» — API считал доску Hyperliquid только за 30 дней, на долгих
периодах вкладка вечно писала «рейтинг формируется». Теперь долгие доски
считаются, но дорогой обход сделок за год — не чаще раза в PERP_LONG_SEC и
не больше одной доски за сборку кэша.
"""
import unittest
from unittest import mock

import whale_api as api


def board(days):
    return {"pnl": [{"a": f"0x{days}"}], "roi": [], "win": [], "act": []}


class PerpRankLongTest(unittest.TestCase):
    def setUp(self):
        api._perp_long.clear()
        self.addCleanup(api._perp_long.clear)
        self.asked = []
        lp = mock.patch.object(api, "load_perp_rank", side_effect=lambda hl, days=30: self.asked.append(days) or board(days))
        lp.start()
        self.addCleanup(lp.stop)
        self.t = [1000.0]
        mt = mock.patch.object(api.time, "monotonic", side_effect=lambda: self.t[0])
        mt.start()
        self.addCleanup(mt.stop)

    def perp(self, rank, days):
        return rank["wins"][str(days)]["perp"]["pnl"]

    def test_long_boards_one_per_build_then_cached(self):
        cur = mock.MagicMock()
        with mock.patch.object(api, "rank_presence", return_value={"spot": {}, "perp": {}}), \
                mock.patch.object(api, "table_exists", return_value=False):
            r1 = api.load_rank(cur, object())
            self.assertEqual(self.asked, [30, 90], "сборка — 30 дней и одна долгая доска")
            self.assertEqual((self.perp(r1, 90), self.perp(r1, 180), self.perp(r1, 365)), ([{"a": "0x90", "top": None}], [], []))
            r2 = api.load_rank(cur, object())
            r3 = api.load_rank(cur, object())
            self.assertEqual(self.asked, [30, 90, 30, 180, 30, 365], "следующие сборки — следующие долгие доски")
            self.assertEqual([self.perp(r3, d)[0]["a"] for d in (90, 180, 365)], ["0x90", "0x180", "0x365"])
            self.assertEqual(self.perp(r2, 365), [], "ещё не посчитана — пустая («формируется»)")
            api.load_rank(cur, object())
            self.assertEqual(self.asked[-1], 30, "все свежие — долгие не пересчитываются")
            self.t[0] += api.PERP_LONG_SEC
            api.load_rank(cur, object())
            self.assertEqual(self.asked[-2:], [30, 90], "устарела — пересчёт, снова по одной")


if __name__ == "__main__":
    unittest.main()
