"""Перекосы фандинга (wt_fund.py): разбор бирж, отбор, доски, страницы,
подключение к серверу (npm test).

Правило владельца 19.12.2026: только децентрализованные биржи — Hyperliquid,
dYdX, Lighter (Paradex убран 20.12.2026 — их условия запрещают); централизованных,
Orderly и обхода через CoinGecko
нет. Сеть подменена: _json / _fetch.
"""
import gc
import io
import json
import math
import os
import sys
import threading
import time
import tracemalloc
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import whale_api as api  # noqa: E402 — модули лежат в корне репозитория
import wt_fund as wf  # noqa: E402

NOW = 1_797_705_282
HOUR_NEXT = (NOW // 3600 + 1) * 3600


def fixture() -> dict:
    with open(os.path.join(ROOT, "tests", "fixtures", "fund.json"), encoding="utf-8") as f:
        return json.load(f)


def dydx(**kw) -> dict:
    m = {"status": "ACTIVE", "oraclePrice": "46671.9968", "nextFundingRate": "0.0000254375",
         "openInterest": "340.8659", "volume24H": "11407587.2912"}
    m.update(kw)
    return m




def hl_ctx(funding="0.0001", oi="1000000", px="2", vol="5000000") -> dict:
    return {"funding": funding, "openInterest": oi, "markPx": px, "dayNtlVlm": vol, "premium": "<script>"}


def lighter_books(*items) -> dict:
    return {"order_book_details": [{"market_id": i, "symbol": s, "market_type": t, "status": "active", "mark_price": px,
                                    "last_trade_price": 1.0, "open_interest": oi, "daily_quote_token_volume": vol}
                                   for i, s, t, px, oi, vol in items]}


class SymTest(unittest.TestCase):
    def test_tickers_to_coins(self):
        for raw, want in (("BTC-USD", "BTC"), ("ETH-USD-PERP", "ETH"), ("BTC_USDC", "BTC"), ("ETHUSD", "ETH"),
                          ("1000PEPE", "PEPE"), ("kPEPE", "PEPE"), ("KAITO", "KAITO"), ("XBT", "BTC"),
                          ("sol", "SOL"), (" HYPE ", "HYPE"), ("USD", "USD"), ("1M", "1M")):
            self.assertEqual(wf.sym(raw), want, raw)

    def test_text_from_the_source_never_becomes_a_ticker(self):
        for raw in ("<b>", "BT\nC", "БИТОК", "A" * 21, "", "  ", None, 5, ["BTC"], "BTC USD", "B.T.C", "BTC'"):
            self.assertEqual(wf.sym(raw), "", raw)


class RowTest(unittest.TestCase):
    def row(self, rate=0.0001, per=24.0, oi=1e6, vol=2e6, **kw):
        return wf.row("BTC", rate, per, oi, vol, ex=kw.pop("ex", "dydx"), **kw)

    def test_rate_per_payment_and_per_day_in_percent(self):
        r = self.row(rate=0.0001, per=3.0)
        self.assertAlmostEqual(r["rate"], 0.01)
        self.assertAlmostEqual(r["day"], 0.03)
        self.assertEqual((r["sym"], r["ex"], r["per"], r["oi"], r["vol"], r["next"]), ("BTC", "dydx", 3.0, 1e6, 2e6, 0))

    def test_small_markets_stay(self):
        # Правило владельца 20.12.2026: «Без монет с малым оборотом… С ними
        # тоже больше информации будет» — по обороту и интересу не отсеиваем.
        for oi, vol in ((1, 10), (0, 0), (249_999, 999_999), (0, 5), (7, 0)):
            r = self.row(oi=oi, vol=vol)
            self.assertIsNotNone(r, (oi, vol))
            self.assertEqual((r["oi"], r["vol"]), (float(oi), float(vol)))

    def test_impossible_rates_and_steps(self):
        for rate in (0, wf.MAX_RATE * 1.01, -wf.MAX_RATE * 1.01, math.nan, math.inf):
            self.assertIsNone(self.row(rate=rate), rate)
        self.assertIsNotNone(self.row(rate=-wf.MAX_RATE))
        for per in (0, 0.5, 25, math.nan):
            self.assertIsNone(self.row(per=per), per)
        self.assertIsNone(wf.row("", 0.0001, 24, 1e9, 1e9, ex="dydx"))

    def test_numbers_have_no_float_tails(self):
        # Ревизия 26.12.2026: без хвостов 0.30000000000000004 — доски легче,
        # а договор day = rate × per приложение проверяет точно.
        r = self.row(rate=-0.000125, oi=1250000000.4, vol=480000000.6)
        self.assertEqual((r["rate"], r["day"], r["oi"], r["vol"]), (-0.0125, -0.3, 1250000000.0, 480000001.0))
        self.assertEqual(json.dumps(r["day"]), "-0.3")
        r = self.row(rate=0.0000254375123, per=3.0)
        self.assertEqual(r["rate"], 0.00254375)          # 6 значащих цифр — экран пишет две
        self.assertEqual(r["day"], r["rate"] * 3)       # суточная — из той же ставки
        self.assertLessEqual(len(json.dumps(r)), 140)

    def test_money_out_of_range_is_zero(self):
        r = self.row(oi=-5, vol=2e6)
        self.assertEqual((r["oi"], r["vol"]), (0.0, 2e6))
        self.assertEqual(self.row(oi=wf.USD_MAX * 10, vol=2e6)["oi"], 0.0)
        self.assertEqual(self.row(oi=math.nan, vol=2e6)["oi"], 0.0)
        self.assertEqual(self.row(oi=-5, vol=wf.USD_MAX * 10)["vol"], 0.0)  # мусор — ноль, строка остаётся

    def test_next_payment_is_ours(self):
        # Время выплаты считаем сами: каждый час — начало следующего часа;
        # не знаем — 0, отсчёта нет.
        self.assertEqual(self.row()["next"], 0)
        self.assertEqual(self.row(nxt=HOUR_NEXT)["next"], HOUR_NEXT)
        self.assertEqual(wf._hour_next(NOW), HOUR_NEXT)
        self.assertEqual(wf._hour_next(HOUR_NEXT), HOUR_NEXT + 3600)  # ровно на часе — следующий


class ParseTest(unittest.TestCase):
    def test_dydx(self):
        got = wf.parse_dydx({"markets": {"BTC-USD": dydx(), "OLD-USD": dydx(status="FINAL_SETTLEMENT"),
                                         "THIN-USD": dydx(openInterest="1", volume24H="10"), "X": "junk"}}, NOW)
        self.assertEqual([r["sym"] for r in got], ["BTC", "THIN"])  # малый оборот — тоже на доске
        r = got[0]
        self.assertAlmostEqual(r["rate"], 0.00254375)
        self.assertEqual((r["per"], r["ex"], r["next"]), (24.0, "dydx", HOUR_NEXT))
        self.assertEqual(r["oi"], round(340.8659 * 46671.9968))  # монеты × цена оракула, до доллара
        self.assertEqual(r["vol"], 11407587.0)
        for bad in (None, [], {"markets": []}, {"markets": "x"}, "x"):
            self.assertEqual(wf.parse_dydx(bad, NOW), [], bad)

    def test_lighter_only_its_own_rates_hourly(self):
        rates = {"funding_rates": [
            {"market_id": 1, "exchange": "lighter", "symbol": "ETH", "rate": 0.0008},
            {"market_id": 1, "exchange": "binance", "symbol": "ETH", "rate": 0.004},   # чужая биржа в их списке
            {"market_id": 2, "exchange": "lighter", "symbol": "SPOTX", "rate": 0.001},  # рынок не бессрочный
            {"market_id": 9, "exchange": "lighter", "symbol": "NOPE", "rate": 0.001},   # рынка нет
            {"market_id": "1", "exchange": "lighter", "symbol": "ETH", "rate": 0.001},  # номер — строка
        ]}
        books = lighter_books((1, "ETH", "perp", "3500", 1000, 5e6), (2, "SPOTX", "spot", "1", 1e9, 1e9))
        got = wf.parse_lighter(rates, books, NOW)
        self.assertEqual(len(got), 1)
        r = got[0]
        self.assertAlmostEqual(r["rate"], 0.0008 / 8 * 100)  # список — за 8 ч, платит каждый час
        self.assertEqual((r["sym"], r["per"], r["next"]), ("ETH", 24.0, HOUR_NEXT))
        self.assertAlmostEqual(r["oi"], 1000 * 3500)
        # Нет марка — цена последней сделки.
        got = wf.parse_lighter(rates, lighter_books((1, "ETH", "perp", "x", 1e6, 5e6)), NOW)
        self.assertAlmostEqual(got[0]["oi"], 1e6 * 1.0)
        self.assertEqual(wf.parse_lighter(None, books, NOW), [])
        self.assertEqual(wf.parse_lighter(rates, None, NOW), [])

    def test_lighter_only_live_markets(self):
        # Снятый рынок «SNDK_DELISTED» (status inactive) после sym — тот же SNDK,
        # что и живой; его ставка на доску не попадает (сверено 20.12.2026).
        rates = {"funding_rates": [{"market_id": 139, "exchange": "lighter", "symbol": "SNDK_DELISTED", "rate": 0.004},
                                   {"market_id": 11649, "exchange": "lighter", "symbol": "SNDK", "rate": -0.000192}]}
        books = lighter_books((139, "SNDK_DELISTED", "perp", "775", 0, 0), (11649, "SNDK", "perp", "91", 7270, 4.2e6))
        books["order_book_details"][0]["status"] = "inactive"
        got = wf.parse_lighter(rates, books, NOW)
        self.assertEqual([(r["sym"], round(r["rate"], 6)) for r in got], [("SNDK", -0.0024)])
        del books["order_book_details"][1]["status"]  # статуса нет — не знаем, что рынок жив
        self.assertEqual(wf.parse_lighter(rates, books, NOW), [])

    def test_hyperliquid_from_its_api(self):
        uni = [{"name": "HYPE"}, {"name": "<b>"}, {"name": "THIN"}, {"name": "MATIC", "isDelisted": True},
               {"name": "xyz:NVDA"}, {"name": "kPEPE"}, "junk"]
        ctx = [hl_ctx("-0.000125", "25000000", "50", "480000000"), hl_ctx(), hl_ctx(oi="1", vol="1"), hl_ctx(),
               hl_ctx(), hl_ctx("0.0001"), hl_ctx()]
        got = wf.parse_hl([{"universe": uni}, ctx], NOW)
        self.assertEqual([(r["sym"], r["ex"], r["per"], r["next"]) for r in got],
                         [("HYPE", "hl", 24.0, HOUR_NEXT), ("THIN", "hl", 24.0, HOUR_NEXT),
                          ("PEPE", "hl", 24.0, HOUR_NEXT)])
        self.assertAlmostEqual(got[0]["day"], -0.3)
        self.assertAlmostEqual(got[0]["oi"], 25e6 * 50)  # монеты × марк
        self.assertAlmostEqual(got[0]["vol"], 4.8e8)
        for bad in (None, [], [{}], [{"universe": uni}], [{"universe": "x"}, ctx], [[], ctx], {"universe": uni}, "x"):
            self.assertEqual(wf.parse_hl(bad, NOW), [], bad)

    def test_long_boards_are_capped(self):
        n = wf.ROWS_MAX + 5
        self.assertEqual(len(wf.parse_hl([{"universe": [{"name": f"C{i}"} for i in range(n)]}, [hl_ctx()] * n], NOW)),
                         wf.ROWS_MAX)
        # Каждый рынок — дважды: строк из ответа больше, чем рынков.
        rates = {"funding_rates": [{"market_id": i % wf.ROWS_MAX, "exchange": "lighter", "symbol": f"C{i}", "rate": 0.001}
                                   for i in range(2 * wf.ROWS_MAX)]}
        books = {"order_book_details": [{"market_id": i, "symbol": f"C{i}", "market_type": "perp", "status": "active",
                                         "mark_price": "1",
                                         "open_interest": 1e9, "daily_quote_token_volume": 1e9}
                                        for i in range(wf.ROWS_MAX + 5)]}
        self.assertEqual(len(wf.parse_lighter(rates, books, NOW)), wf.ROWS_MAX)

    def test_clock_is_wall_time(self):
        self.assertLessEqual(abs(wf._now() - time.time()), 2)

    def test_numbers_as_exchanges_write_them(self):
        for v, ok in (("0.0000254", True), ("-5.5e-05", True), ("340", True), (3.5, True), (2, True),
                      ("+5", False), ("1_0", False), ("nan", False), ("inf", False), (" 5", False), ("٥", False),
                      (True, False), (None, False), ([], False), ("1e999", False), (math.inf, False)):
            self.assertEqual(math.isfinite(wf._num(v)), ok, v)


class BoardTest(unittest.TestCase):
    def setUp(self):
        wf._st = wf._State()
        wf._jobs.clear()  # поток зависшей биржи из прошлого теста — не помеха этому

    def put(self, ex, rows):
        wf._st.got[ex] = (time.monotonic(), rows)

    def mk(self, sym, day, ex="dydx"):
        return {"sym": sym, "ex": ex, "rate": day / 24, "day": day, "per": 24.0, "oi": 1e6, "vol": 1e6, "next": 0}

    def test_boards_sorted_from_the_extreme_and_paged(self):
        self.put("dydx", [self.mk(f"C{i}", (-1) ** i * i / 100) for i in range(45)])
        self.put("lighter", [self.mk("ETH", 0.5, "lighter")])
        self.put("hl", [self.mk("HYPE", -0.2, "hl")])
        first, n = wf.boards()
        self.assertEqual(list(first), ["hl", "dydx", "lighter"])  # порядок VENUES, пустых нет
        self.assertEqual(n, {"hl": 1, "dydx": 45, "lighter": 1})
        self.assertEqual(len(first["dydx"]), wf.PAGE)
        days = [abs(r["day"]) for r in wf.full()["dydx"]]
        self.assertEqual(days, sorted(days, reverse=True))
        self.assertEqual(wf.counts(), n)
        self.assertEqual(wf.fetched(), 3)

    def test_page_reads_only_ready_boards(self):
        self.put("dydx", [self.mk(f"C{i}", i / 100) for i in range(60)])
        wf.boards()
        code, body = wf.page("dydx", "20", "5")
        self.assertEqual((code, body["ok"], body["total"], [r["sym"] for r in body["rows"]]),
                         (200, True, 60, ["C39", "C38", "C37", "C36", "C35"]))
        self.assertEqual(len(wf.page("dydx", "0", "999")[1]["rows"]), wf.LIMIT_MAX)
        self.assertEqual(len(wf.page("dydx", "0", "0")[1]["rows"]), 1)
        self.assertEqual(len(wf.page("dydx", "x", "")[1]["rows"]), wf.PAGE)       # не число — по умолчанию
        self.assertEqual(wf.page("dydx", "-5", "5")[1]["rows"][0]["sym"], "C59")  # отрицательное — с начала
        self.assertEqual(wf.page("dydx", "9" * 30, "5")[1]["rows"][0]["sym"], "C59")  # огромное — по умолчанию
        self.assertEqual(wf.page("lighter", "0", "5"), (200, {"ok": True, "ex": "lighter", "total": 0, "rows": []}))
        for bad in ("okx", "binance", "orderly", "aster", "paradex", "", None, 5, "DYDX"):
            self.assertEqual(wf.page(bad, "0", "5"), (400, {"ok": False, "error": "bad_venue"}), bad)

    def test_round_drops_old_boards_by_itself(self):
        # Сборка общей выгрузки застряла — круг опроса сам убирает доску,
        # которой больше часа, из листания, поиска и дайджеста.
        wf._st.got["lighter"] = (time.monotonic(), [self.mk("ETH", 0.2, "lighter")])
        wf.boards()
        self.assertEqual(wf.find("ETH")[1]["rows"][0]["ex"], "lighter")
        wf._st.got["lighter"] = (time.monotonic() - wf.STALE - 5, wf._st.got["lighter"][1])
        with mock.patch.dict(wf._PULL, {ex: list for ex in wf.VENUES}), mock.patch.object(wf, "_log", lambda _m: None):
            self.assertEqual(wf.pull_all(), 0)
        self.assertEqual((wf.full(), wf.find("ETH")[1]["rows"]), ({}, []))
        self.assertEqual(wf.page("lighter", "0", "5")[1]["total"], 0)

    def test_board_older_than_stale_is_gone(self):
        """Правило владельца (CLAUDE.md): не показывать того, чего не знаешь.
        Биржа молчит дольше STALE — её доски нет ни в выгрузке, ни в листании,
        ни в дайджесте; ответила снова — доска вернулась."""
        t0 = time.monotonic()
        wf._st.got["dydx"] = (t0 - wf.STALE + 5, [self.mk("BTC", 0.1)])
        wf._st.got["lighter"] = (t0 - wf.STALE - 5, [self.mk("ETH", 0.2, "lighter")])
        first, n = wf.boards()
        self.assertEqual((list(first), n), (["dydx"], {"dydx": 1}))
        self.assertEqual(list(wf.full()), ["dydx"])
        self.assertEqual(wf.page("lighter", "0", "5")[1]["total"], 0)
        self.put("lighter", [self.mk("ETH", 0.2, "lighter")])
        self.assertEqual(list(wf.boards()[0]), ["dydx", "lighter"])

    def test_stale_limit_is_about_six_rounds(self):
        self.assertEqual(wf.STALE, 3600.0)
        self.assertGreaterEqual(wf.STALE / wf.TTL, 5)

    def test_one_coin_one_row(self):
        self.put("dydx", [self.mk("BTC", 0.1), self.mk("ETH", 0.3), self.mk("BTC", 0.5)])
        self.put("hl", [self.mk("HYPE", 0.1, "hl"), self.mk("HYPE", 0.2, "hl")])
        first, n = wf.boards()
        self.assertEqual([(r["sym"], r["day"]) for r in first["dydx"]], [("ETH", 0.3), ("BTC", 0.1)])  # первая из повторов
        self.assertEqual(n, {"hl": 1, "dydx": 2})

    def test_find_a_coin_on_every_venue(self):
        # Просьба владельца 20.12.2026: поиск монеты — её нынешний фандинг
        # на всех биржах сразу.
        self.put("hl", [self.mk("BTC", 0.1, "hl"), self.mk("BTCDOM", 0.2, "hl"), self.mk("ETH", 0.3, "hl")])
        self.put("lighter", [self.mk("BTC", 0.07, "lighter"), self.mk("BT", 0.5, "lighter")])
        self.put("dydx", [self.mk("PEPE", 0.4), self.mk("WBTC", 0.9), self.mk("BTC", -0.05)])
        wf.boards()
        code, body = wf.find("btc")
        self.assertEqual((code, body["ok"], body["q"]), (200, True, "BTC"))
        # Начинающиеся с запроса — по алфавиту (точное так первое), одна монета — по биржам
        # в порядке VENUES (и на доске dYdX она ниже, чем на Lighter); WBTC — не BTC.
        self.assertEqual([(r["sym"], r["ex"]) for r in body["rows"]],
                         [("BTC", "hl"), ("BTC", "dydx"), ("BTC", "lighter"), ("BTCDOM", "hl")])
        self.assertEqual([(r["sym"], r["ex"]) for r in wf.find("BT")[1]["rows"]],
                         [("BT", "lighter"), ("BTC", "hl"), ("BTC", "dydx"), ("BTC", "lighter"), ("BTCDOM", "hl")])
        for q in ("BTC-USD", " btc ", "BTCUSDT", "xbt", "btc_usdc"):
            self.assertEqual(wf.find(q)[1]["q"], "BTC", q)
        self.assertEqual(wf.find("1000PEPE")[1]["rows"][0]["sym"], "PEPE")
        self.assertEqual(wf.find("kaito")[1]["q"], "KAITO")  # «k» здесь — буква имени, не множитель
        self.assertEqual(wf.find("DOGE"), (200, {"ok": True, "q": "DOGE", "rows": []}))
        for bad in ("", " ", "-", "<b>", "BTC'--", "BTC-<b>", "BTC/USD", "B" * 25, "бтк", "٥", None, 5, ["BTC"]):
            self.assertEqual(wf.find(bad), (400, {"ok": False, "error": "bad_q"}), bad)

    def test_find_is_capped_and_skips_old_boards(self):
        self.put("dydx", [self.mk(f"C{i}", 0.1) for i in range(wf.LIMIT_MAX + 10)])
        wf._st.got["lighter"] = (time.monotonic() - wf.STALE - 5, [self.mk("C1", 0.2, "lighter")])
        wf.boards()
        rows = wf.find("C")[1]["rows"]
        self.assertEqual(len(rows), wf.LIMIT_MAX)
        self.assertNotIn("lighter", {r["ex"] for r in rows})  # старой доски нет и в поиске

    def test_full_is_a_copy(self):
        self.put("dydx", [self.mk("BTC", 0.1)])
        wf.boards()
        wf.full()["dydx"].clear()
        self.assertEqual(len(wf.full()["dydx"]), 1)


class PullTest(unittest.TestCase):
    def setUp(self):
        wf._st = wf._State()
        wf._jobs.clear()  # поток зависшей биржи из прошлого теста — не помеха этому

    def test_empty_or_broken_answer_keeps_the_last_one(self):
        rows = [{"sym": "BTC"}]
        with mock.patch.dict(wf._PULL, {"dydx": lambda: rows}):
            self.assertTrue(wf.pull("dydx"))
        logs = []
        with mock.patch.object(wf, "_log", logs.append):
            with mock.patch.dict(wf._PULL, {"dydx": list}):
                self.assertFalse(wf.pull("dydx"))
            with mock.patch.dict(wf._PULL, {"dydx": lambda: 1 / 0}):
                self.assertFalse(wf.pull("dydx"))
        self.assertEqual(wf._st.got["dydx"][1], rows)
        self.assertEqual(logs, ["dydx: нет свежих ставок; прошлая доска остаётся (до часа)", "dydx: ZeroDivisionError",
                                "dydx: нет свежих ставок; прошлая доска остаётся (до часа)"])
        logs.clear()
        with mock.patch.object(wf, "_log", logs.append), mock.patch.dict(wf._PULL, {"lighter": list}):
            self.assertFalse(wf.pull("lighter"))
        self.assertEqual(logs, ["lighter: нет свежих ставок; доски нет"])  # прошлой и не было
        self.assertFalse(wf.pull("okx"))
        self.assertEqual(wf._dl.at, 0.0)

    def test_round_asks_all_at_once_and_a_hung_one_waits_no_longer_than_the_budget(self):
        started = []

        def slow():
            started.append(time.monotonic())
            time.sleep(5)
            return [one("X", "lighter")]

        def one(sym, ex):
            return {"sym": sym, "ex": ex, "rate": 0.01, "day": 0.24, "per": 24.0, "oi": 1e6, "vol": 1e6, "next": 0}

        fast = {"hl": lambda: [one("H", "hl")], "dydx": lambda: [one("A", "dydx")], "lighter": slow}
        with mock.patch.dict(wf._PULL, fast), mock.patch.object(wf, "BUDGET", 0.3):
            t0 = time.monotonic()
            n = wf.pull_all()
            took = time.monotonic() - t0
        self.assertEqual(n, 2)
        self.assertLess(took, 2.0)
        self.assertEqual(set(wf._st.got), {"hl", "dydx"})
        # Доски пересобраны тем же кругом — не ждут сборки общей выгрузки.
        self.assertEqual(set(wf.full()), {"hl", "dydx"})

    def test_a_hung_venue_gets_no_second_thread(self):
        gate = threading.Event()

        def stuck():
            gate.wait(5)
            return []

        logs = []
        with mock.patch.dict(wf._PULL, {"hl": stuck, "dydx": list, "lighter": list}), \
                mock.patch.object(wf, "BUDGET", 0.2), mock.patch.object(wf, "_log", logs.append):
            wf.pull_all()
            first = wf._jobs["hl"]
            self.assertTrue(first.is_alive())
            wf.pull_all()
            self.assertIs(wf._jobs["hl"], first)  # второго потока для hl нет
            self.assertIn("hl: прошлый опрос ещё идёт, пропускаем круг", logs)
            gate.set()
            first.join(2)
        self.assertEqual(sum(t.name == "fund-hl" and t.is_alive() for t in threading.enumerate()), 0)

    def test_network_pullers_use_the_right_addresses_and_limits(self):
        asked = []

        def fake(url, limit, body=None):
            asked.append((url, limit, body))
            return [{"universe": [{"name": "HYPE"}]}, [hl_ctx()]] if "hyperliquid" in url \
                else {"markets": {"BTC-USD": dydx()}} if "dydx" in url \
                else {"funding_rates": [{"market_id": 1, "exchange": "lighter", "symbol": "ETH", "rate": 0.0008}]} \
                if "funding" in url else lighter_books((1, "ETH", "perp", "3500", 1000, 5e6))
        with mock.patch.object(wf, "_json", fake), mock.patch.object(wf, "_now", lambda: NOW):
            self.assertEqual([r["sym"] for r in wf._hl()], ["HYPE"])
            self.assertEqual([r["sym"] for r in wf._dydx()], ["BTC"])
            self.assertEqual([r["sym"] for r in wf._lighter()], ["ETH"])
        self.assertEqual(asked, [(wf.HL_URL, wf.HL_MAX, b'{"type":"metaAndAssetCtxs"}'), (wf.DYDX_URL, wf.DYDX_MAX, None),
                                 (wf.LIGHTER_RATES_URL, wf.LIGHTER_RATES_MAX, None),
                                 (wf.LIGHTER_BOOKS_URL, wf.LIGHTER_BOOKS_MAX, None)])
        # Ставок Lighter нет — рынки не спрашиваем.
        asked.clear()
        with mock.patch.object(wf, "_json", lambda url, limit, body=None: asked.append(url)):
            self.assertEqual(wf._lighter(), [])
        self.assertEqual(asked, [wf.LIGHTER_RATES_URL])

    def test_only_decentralized_venues(self):
        # Правило владельца 19.12.2026: централизованных бирж, Orderly и
        # CoinGecko нет. Решение владельца 20.12.2026: Paradex нет — их
        # условия запрещают. Все три — своим запросом (Hyperliquid тоже: база
        # бота отставала).
        self.assertEqual(wf.VENUES, ("hl", "dydx", "lighter"))
        self.assertEqual(list(wf._PULL), list(wf.VENUES))


class LitterTest(unittest.TestCase):
    """Не засоряет сервер: сотни кругов опроса и десятки тысяч страниц —
    память, потоки и кэш те же. Растёт — значит модуль копит, и за месяцы
    работы сервер бы «засорился»."""

    def setUp(self):
        wf._st = wf._State()
        wf._jobs.clear()  # поток зависшей биржи из прошлого теста — не помеха этому

    # Под замером покрытия копит сам замерщик (свои записи на каждый поток
    # круга), а не модуль; в обычных прогонах тест идёт на всех версиях.
    @unittest.skipIf(sys.gettrace() is not None, "под трассировкой память копит трассировщик")
    def test_memory_threads_and_cache_do_not_grow(self):
        books = lighter_books(*[(i, f"C{i}", "perp", "2", 1e6, 5e6) for i in range(150)])
        rates = {"funding_rates": [{"market_id": i, "exchange": "lighter", "symbol": f"C{i}", "rate": 0.001 * (i % 7 - 3) or 0.0005}
                                   for i in range(150)]}
        dydx_ans = {"markets": {f"C{i}-USD": dydx() for i in range(150)}}
        hl_ans = [{"universe": [{"name": f"H{i}"} for i in range(150)]}, [hl_ctx()] * 150]
        pullers = {"hl": lambda: wf.parse_hl(hl_ans, NOW), "dydx": lambda: wf.parse_dydx(dydx_ans, NOW),
                   "lighter": lambda: wf.parse_lighter(rates, books, NOW)}
        threads = threading.active_count()
        with mock.patch.dict(wf._PULL, pullers), mock.patch.object(wf, "_log", lambda _m: None):
            # Память считается с начала разогрева: доски каждого круга
            # заменяют прошлые, и замена нетрассированных выглядела бы ростом.
            tracemalloc.start()
            for _ in range(30):  # разогрев: кэши самого Python
                wf.pull_all()
                wf.boards()
            gc.collect()
            before = tracemalloc.get_traced_memory()[0]
            for i in range(20_000):
                wf.page(wf.VENUES[i % len(wf.VENUES)], str(i % 200), "20")
                if i % 50 == 0:
                    wf.pull_all()
                    wf.boards()
                    wf.full()
            gc.collect()
            grown = tracemalloc.get_traced_memory()[0] - before
            tracemalloc.stop()
        self.assertLess(grown, 64 * 1024, f"память выросла на {grown} байт")
        self.assertLessEqual(threading.active_count(), threads)  # потоки круга закончились
        self.assertEqual(set(wf._st.got), {"hl", "dydx", "lighter"})  # по одной доске на биржу
        self.assertEqual(wf.counts(), {"hl": 150, "dydx": 150, "lighter": 150})


class ServerWiringTest(unittest.TestCase):
    def setUp(self):
        wf._st = wf._State()
        wf._jobs.clear()  # поток зависшей биржи из прошлого теста — не помеха этому

    def test_load_funding_and_counts_come_from_the_module(self):
        wf._st.got["dydx"] = (time.monotonic(), [{"sym": "BTC", "ex": "dydx", "rate": 0.01, "day": 0.24, "per": 24.0,
                                                  "oi": 1e7, "vol": 1e7, "next": 0}])
        self.assertEqual(list(api.load_funding()), ["dydx"])
        self.assertEqual(api.fund_counts(), {"dydx": 1})

    def test_route(self):
        wf._st.got["dydx"] = (time.monotonic(), [{"sym": "BTC", "ex": "dydx", "rate": 0.01, "day": 0.24, "per": 24.0,
                                                  "oi": 1e7, "vol": 1e7, "next": 0}])
        wf.boards()

        def get(path):
            h = api.Handler.__new__(api.Handler)
            h.rfile = io.BytesIO(f"GET {path} HTTP/1.1\r\nHost: x\r\nX-Api-Key: k\r\nX-Telegram-Init-Data: s\r\n\r\n".encode())
            h.wfile = io.BytesIO()
            h.client_address, h.request, h.close_connection = ("127.0.0.1", 1), None, True
            h.server = mock.Mock()
            with mock.patch.object(api, "API_KEY", "k"), mock.patch.object(api.Handler, "_user", lambda _s, _q: "7"), \
                    mock.patch.object(api, "chat_premium", lambda _c: True), \
                    mock.patch.object(api.sys, "stderr", io.StringIO()), mock.patch("sys.stdout", io.StringIO()):
                h.handle_one_request()
            head, _, raw = h.wfile.getvalue().partition(b"\r\n\r\n")
            return int(head.split()[1]), json.loads(raw)
        self.assertEqual(get("/api/fund?ex=dydx&offset=0&limit=5"),
                         (200, {"ok": True, "ex": "dydx", "total": 1, "rows": wf.full()["dydx"]}))
        self.assertEqual(get("/api/fund?ex=binance"), (400, {"ok": False, "error": "bad_venue"}))
        self.assertEqual(get("/api/fund?q=btc"), (200, {"ok": True, "q": "BTC", "rows": wf.full()["dydx"]}))
        self.assertEqual(get("/api/fund?q=%3Cb%3E"), (400, {"ok": False, "error": "bad_q"}))
        self.assertIn("/api/fund", api.PAID_PATHS)

    def test_digest_reads_the_module_boards(self):
        with open(os.path.join(ROOT, "whale_api.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn('    body["fund"] = _dg_fund(wt_fund.full())\n', src)
        self.assertIn("    threading.Thread(target=fund_refresher", src.replace("daemon=True, ", "").replace(
            "threading.Thread(target=fund_refresher, name=", "threading.Thread(target=fund_refresher"))
        # Старого опроса бирж и обхода через CoinGecko больше нет.
        for gone in ("def fund_binance(", "def fund_cg(", "def fund_okx(", "def fund_bybit(", "def fund_orderly(",
                     "def fund_aster(", "FUND_FETCH", "_FUND_ALL", "api.coingecko.com/api/v3/derivatives"):
            self.assertNotIn(gone, src, gone)

    def test_digest_keeps_small_markets(self):
        # Правило владельца 20.12.2026 («Да хочу»): монеты с малым оборотом — и
        # в посте канала, как на доске.
        def mk(sym, ex, day, oi=0.0, vol=0.0):
            return {"sym": sym, "ex": ex, "rate": day / 24, "day": day, "per": 24.0, "oi": oi, "vol": vol, "next": 0}
        got = api._dg_fund({"hl": [mk("TINY", "hl", 2.5, oi=10, vol=50), mk("BTC", "hl", 0.05, 1e9, 1e9)],
                            "dydx": [mk("TINY", "dydx", 1.1), mk("ETH", "dydx", -0.7, 5e5, 1e5)]})
        self.assertEqual([(r["sym"], r["ex"], r["also"]) for r in got["hi"]], [("TINY", "hl", ["dydx"]), ("BTC", "hl", [])])
        self.assertEqual([(r["sym"], r["day"]) for r in got["lo"]], [("ETH", -0.7)])
        self.assertEqual(api._dg_fund({}), {"hi": [], "lo": []})

    def test_refresher_rebuilds_the_summary_after_the_first_round(self):
        calls = []
        with mock.patch.object(wf, "pull_all", lambda: calls.append("pull") or 3), \
                mock.patch.object(wf, "fetched", lambda: 3), \
                mock.patch.object(api, "_bg_refresh", lambda: calls.append("build")), \
                mock.patch.object(api, "_fund_ready", threading.Event()), \
                mock.patch.object(api.time, "sleep", side_effect=[None, StopIteration]):
            with self.assertRaises(StopIteration):
                api.fund_refresher()
            self.assertTrue(api._fund_ready.is_set())
        self.assertEqual(calls[:2], ["pull", "build"])

    def test_refresher_writes_the_hourly_line(self):
        err = io.StringIO()
        with mock.patch.object(wf, "pull_all", lambda: 3), mock.patch.object(wf, "hourly", lambda: "за 60 мин: кругов 6"), \
                mock.patch.object(api, "_fund_ready", threading.Event()), mock.patch.object(api.sys, "stderr", err), \
                mock.patch.object(api, "_bg_refresh", lambda: None), mock.patch.object(wf, "fetched", lambda: 0), \
                mock.patch.object(api.time, "sleep", side_effect=StopIteration), self.assertRaises(StopIteration):
            api.fund_refresher()
        self.assertIn("[api] фандинг за 60 мин: кругов 6\n", err.getvalue())


class HourlyTest(unittest.TestCase):
    """Раз в час — строка сводки в журнал: на сервере видно, что опрос жив
    (нашёл Claude на сервере 20.12.2026: имена потоков ОС там не видит)."""

    def setUp(self):
        wf._st = wf._State()
        wf._jobs.clear()

    def test_line_once_an_hour_then_counts_anew(self):
        self.assertIsNone(wf.hourly())  # час ещё не прошёл
        one = {"sym": "BTC", "ex": "hl", "rate": 0.01, "day": 0.24, "per": 24.0, "oi": 1e6, "vol": 1e6, "next": 0}
        pulls = {"hl": lambda: [one], "dydx": lambda: [{**one, "ex": "dydx"}], "lighter": list}
        with mock.patch.dict(wf._PULL, pulls), mock.patch.object(wf, "_log", lambda _m: None):
            for _ in range(6):
                wf.pull_all()
        wf._st.since -= wf.REPORT
        self.assertEqual(wf.hourly(), "за 60 мин: кругов 6; ответили: hl 6, dydx 6, lighter 0; "
                                      "строк в досках: hl 1, dydx 1, lighter 0")
        self.assertIsNone(wf.hourly())  # счёт заново
        self.assertEqual((wf._st.rounds, wf._st.ok), (0, {}))
        self.assertEqual(wf.REPORT, 3600.0)


class ContractTest(unittest.TestCase):
    def test_fixture_rows_are_what_the_server_makes(self):
        fx = fixture()
        for ex, rows in fx["fund"].items():
            self.assertIn(ex, wf.VENUES)
            for r in rows:
                self.assertEqual(set(r), set(wf.Row.__annotations__))
                again = wf.row(r["sym"], r["rate"] / 100, r["per"], r["oi"], r["vol"], ex=ex, nxt=r["next"])
                self.assertIsNotNone(again)
                for k, v in r.items():
                    if isinstance(v, float):
                        self.assertAlmostEqual(again[k], v, places=9, msg=k)
                    else:
                        self.assertEqual(again[k], v, k)


if __name__ == "__main__":
    unittest.main()
