"""Перекосы фандинга (wt_fund.py): разбор бирж, отбор, доски, страницы,
подключение к серверу (npm test).

Правило владельца 19.12.2026: только децентрализованные биржи — Hyperliquid,
dYdX, Paradex, Lighter; централизованных, Orderly и обхода через CoinGecko
нет. Сеть подменена: _json / _fetch.
"""
import gc
import io
import json
import math
import os
import sqlite3
import sys
import tempfile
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


def paradex(**kw) -> dict:
    r = {"symbol": "ETH-USD-PERP", "mark_price": "3500.5", "funding_rate": "0.000049976154",
         "open_interest": "1583.2", "volume_24h": "3011281.4", "funding_interval_minutes": 480}
    r.update(kw)
    return r


def lighter_books(*items) -> dict:
    return {"order_book_details": [{"market_id": i, "symbol": s, "market_type": t, "mark_price": px,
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
        return wf.row("BTC", rate, per, oi, vol, ex=kw.pop("ex", "dydx"), now=NOW, **kw)

    def test_rate_per_payment_and_per_day_in_percent(self):
        r = self.row(rate=0.0001, per=3.0)
        self.assertAlmostEqual(r["rate"], 0.01)
        self.assertAlmostEqual(r["day"], 0.03)
        self.assertEqual((r["sym"], r["ex"], r["per"], r["oi"], r["vol"], r["next"]), ("BTC", "dydx", 3.0, 1e6, 2e6, 0))

    def test_dead_markets_are_dropped(self):
        # Нет ни оборота MIN_VOL, ни интереса MIN_OI — ставка случайна.
        self.assertIsNone(self.row(oi=wf.MIN_OI - 1, vol=wf.MIN_VOL - 1))
        self.assertIsNotNone(self.row(oi=wf.MIN_OI, vol=0))
        self.assertIsNotNone(self.row(oi=0, vol=wf.MIN_VOL))
        # Биржа ликвидность не знает вовсе — по ней не отсеиваем.
        self.assertIsNotNone(self.row(oi=0, vol=0, known=False))

    def test_impossible_rates_and_steps(self):
        for rate in (0, wf.MAX_RATE * 1.01, -wf.MAX_RATE * 1.01, math.nan, math.inf):
            self.assertIsNone(self.row(rate=rate), rate)
        self.assertIsNotNone(self.row(rate=-wf.MAX_RATE))
        for per in (0, 0.5, 25, math.nan):
            self.assertIsNone(self.row(per=per), per)
        self.assertIsNone(wf.row("", 0.0001, 24, 1e9, 1e9, ex="dydx", now=NOW))

    def test_money_out_of_range_is_zero(self):
        r = self.row(oi=-5, vol=wf.USD_MAX * 10, known=False)
        self.assertEqual((r["oi"], r["vol"]), (0.0, 0.0))
        self.assertEqual(self.row(oi=math.nan, vol=2e6)["oi"], 0.0)

    def test_next_payment_only_when_plausible(self):
        self.assertEqual(wf.next_at(NOW + 600, NOW), NOW + 600)
        self.assertEqual(wf.next_at(NOW - 60, NOW), NOW - 60)
        for bad in (0, NOW - 61, NOW + 2 * 86400 + 1, math.nan, math.inf):
            self.assertEqual(wf.next_at(bad, NOW), 0, bad)


class ParseTest(unittest.TestCase):
    def test_dydx(self):
        got = wf.parse_dydx({"markets": {"BTC-USD": dydx(), "OLD-USD": dydx(status="FINAL_SETTLEMENT"),
                                         "THIN-USD": dydx(openInterest="1", volume24H="10"), "X": "junk"}}, NOW)
        self.assertEqual([r["sym"] for r in got], ["BTC"])
        r = got[0]
        self.assertAlmostEqual(r["rate"], 0.00254375)
        self.assertEqual((r["per"], r["ex"], r["next"]), (24.0, "dydx", HOUR_NEXT))
        self.assertAlmostEqual(r["oi"], 340.8659 * 46671.9968)  # монеты × цена оракула
        self.assertAlmostEqual(r["vol"], 11407587.2912)
        for bad in (None, [], {"markets": []}, {"markets": "x"}, "x"):
            self.assertEqual(wf.parse_dydx(bad, NOW), [], bad)

    def test_paradex_step_from_the_answer(self):
        got = wf.parse_paradex({"results": [paradex(), paradex(symbol="BTC-USD-PERP", funding_interval_minutes=60),
                                            paradex(symbol="SOL-USD-PERP", funding_interval_minutes=None),
                                            paradex(symbol="AAPL-USD-15JAN27-288-C"), paradex(symbol=5), "x"]}, NOW)
        self.assertEqual([(r["sym"], r["per"]) for r in got], [("ETH", 3.0), ("BTC", 24.0), ("SOL", 3.0)])
        self.assertAlmostEqual(got[0]["oi"], 1583.2 * 3500.5)
        self.assertEqual(got[0]["next"], 0)  # время выплаты Paradex не отдаёт
        self.assertEqual(wf.parse_paradex({"results": "x"}, NOW), [])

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

    def test_hyperliquid_from_the_bot_base(self):
        got = wf.hl_board([("HYPE", -0.000125, 1.25e9, 4.8e8), ("<b>", 0.0001, 1e9, 1e9), ("THIN", 0.0001, 1, 1)], NOW)
        self.assertEqual([(r["sym"], r["ex"], r["per"]) for r in got], [("HYPE", "hl", 24.0)])
        self.assertAlmostEqual(got[0]["day"], -0.3)
        self.assertEqual(len(wf.hl_board([("THIN", 0.0001, 0, 0)], NOW, known=False)), 1)

    def test_long_boards_are_capped(self):
        many = [(f"C{i}", 0.0001, 1e9, 1e9) for i in range(wf.ROWS_MAX + 5)]
        self.assertEqual(len(wf.hl_board(many, NOW)), wf.ROWS_MAX)
        rates = {"funding_rates": [{"market_id": i, "exchange": "lighter", "symbol": f"C{i}", "rate": 0.001}
                                   for i in range(wf.ROWS_MAX + 5)]}
        books = {"order_book_details": [{"market_id": i, "symbol": f"C{i}", "market_type": "perp", "mark_price": "1",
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

    def put(self, ex, rows):
        wf._st.got[ex] = (time.monotonic(), rows)

    def mk(self, sym, day, ex="dydx"):
        return {"sym": sym, "ex": ex, "rate": day / 24, "day": day, "per": 24.0, "oi": 1e6, "vol": 1e6, "next": 0}

    def test_boards_sorted_from_the_extreme_and_paged(self):
        self.put("dydx", [self.mk(f"C{i}", (-1) ** i * i / 100) for i in range(45)])
        self.put("lighter", [self.mk("ETH", 0.5, "lighter")])
        first, n = wf.boards([self.mk("HYPE", -0.2, "hl")])
        self.assertEqual(list(first), ["hl", "dydx", "lighter"])  # порядок VENUES, пустых нет
        self.assertEqual(n, {"hl": 1, "dydx": 45, "lighter": 1})
        self.assertEqual(len(first["dydx"]), wf.PAGE)
        days = [abs(r["day"]) for r in wf.full()["dydx"]]
        self.assertEqual(days, sorted(days, reverse=True))
        self.assertEqual(wf.counts(), n)
        self.assertEqual(wf.fetched(), 2)

    def test_page_reads_only_ready_boards(self):
        self.put("dydx", [self.mk(f"C{i}", i / 100) for i in range(60)])
        wf.boards([])
        code, body = wf.page("dydx", "20", "5")
        self.assertEqual((code, body["ok"], body["total"], [r["sym"] for r in body["rows"]]),
                         (200, True, 60, ["C39", "C38", "C37", "C36", "C35"]))
        self.assertEqual(len(wf.page("dydx", "0", "999")[1]["rows"]), wf.LIMIT_MAX)
        self.assertEqual(len(wf.page("dydx", "0", "0")[1]["rows"]), 1)
        self.assertEqual(len(wf.page("dydx", "x", "")[1]["rows"]), wf.PAGE)       # не число — по умолчанию
        self.assertEqual(wf.page("dydx", "-5", "5")[1]["rows"][0]["sym"], "C59")  # отрицательное — с начала
        self.assertEqual(wf.page("dydx", "9" * 30, "5")[1]["rows"][0]["sym"], "C59")  # огромное — по умолчанию
        self.assertEqual(wf.page("paradex", "0", "5"), (200, {"ok": True, "ex": "paradex", "total": 0, "rows": []}))
        for bad in ("okx", "binance", "orderly", "aster", "", None, 5, "DYDX"):
            self.assertEqual(wf.page(bad, "0", "5"), (400, {"ok": False, "error": "bad_venue"}), bad)

    def test_board_older_than_stale_is_gone(self):
        """Правило владельца (CLAUDE.md): не показывать того, чего не знаешь.
        Биржа молчит дольше STALE — её доски нет ни в выгрузке, ни в листании,
        ни в дайджесте; ответила снова — доска вернулась."""
        t0 = time.monotonic()
        wf._st.got["dydx"] = (t0 - wf.STALE + 5, [self.mk("BTC", 0.1)])
        wf._st.got["lighter"] = (t0 - wf.STALE - 5, [self.mk("ETH", 0.2, "lighter")])
        first, n = wf.boards([])
        self.assertEqual((list(first), n), (["dydx"], {"dydx": 1}))
        self.assertEqual(list(wf.full()), ["dydx"])
        self.assertEqual(wf.page("lighter", "0", "5")[1]["total"], 0)
        self.put("lighter", [self.mk("ETH", 0.2, "lighter")])
        self.assertEqual(list(wf.boards([])[0]), ["dydx", "lighter"])

    def test_stale_limit_is_about_six_rounds(self):
        self.assertEqual(wf.STALE, 3600.0)
        self.assertGreaterEqual(wf.STALE / wf.TTL, 5)
        self.assertEqual(wf.HL_AGE, 2 * 3600)

    def test_full_is_a_copy(self):
        self.put("dydx", [self.mk("BTC", 0.1)])
        wf.boards([])
        wf.full()["dydx"].clear()
        self.assertEqual(len(wf.full()["dydx"]), 1)


class PullTest(unittest.TestCase):
    def setUp(self):
        wf._st = wf._State()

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
        self.assertEqual(logs, ["dydx: пусто, оставляем прошлый ответ", "dydx: ZeroDivisionError",
                                "dydx: пусто, оставляем прошлый ответ"])
        self.assertFalse(wf.pull("okx"))
        self.assertEqual(wf._dl.at, 0.0)

    def test_round_asks_all_at_once_and_a_hung_one_waits_no_longer_than_the_budget(self):
        started = []

        def slow():
            started.append(time.monotonic())
            time.sleep(5)
            return [{"sym": "X"}]

        fast = {"dydx": lambda: [{"sym": "A"}], "paradex": slow, "lighter": lambda: [{"sym": "B"}]}
        with mock.patch.dict(wf._PULL, fast), mock.patch.object(wf, "BUDGET", 0.3):
            t0 = time.monotonic()
            n = wf.pull_all()
            took = time.monotonic() - t0
        self.assertEqual(n, 2)
        self.assertLess(took, 2.0)
        self.assertEqual(set(wf._st.got), {"dydx", "lighter"})

    def test_network_pullers_use_the_right_addresses_and_limits(self):
        asked = []

        def fake(url, limit):
            asked.append((url, limit))
            return {"markets": {"BTC-USD": dydx()}} if "dydx" in url else {"results": [paradex()]} if "paradex" in url \
                else {"funding_rates": [{"market_id": 1, "exchange": "lighter", "symbol": "ETH", "rate": 0.0008}]} \
                if "funding" in url else lighter_books((1, "ETH", "perp", "3500", 1000, 5e6))
        with mock.patch.object(wf, "_json", fake), mock.patch.object(wf, "_now", lambda: NOW):
            self.assertEqual([r["sym"] for r in wf._dydx()], ["BTC"])
            self.assertEqual([r["sym"] for r in wf._paradex()], ["ETH"])
            self.assertEqual([r["sym"] for r in wf._lighter()], ["ETH"])
        self.assertEqual(asked, [(wf.DYDX_URL, wf.DYDX_MAX), (wf.PARADEX_URL, wf.PARADEX_MAX),
                                 (wf.LIGHTER_RATES_URL, wf.LIGHTER_RATES_MAX), (wf.LIGHTER_BOOKS_URL, wf.LIGHTER_BOOKS_MAX)])
        self.assertIn("asset_kind=PERP", wf.PARADEX_URL)  # без опционов: 0,04 МБ, а не 10
        # Ставок Lighter нет — рынки не спрашиваем.
        asked.clear()
        with mock.patch.object(wf, "_json", lambda url, limit: asked.append(url)):
            self.assertEqual(wf._lighter(), [])
        self.assertEqual(asked, [wf.LIGHTER_RATES_URL])

    def test_only_decentralized_venues(self):
        # Правило владельца 19.12.2026: централизованных бирж, Orderly и
        # CoinGecko нет; Hyperliquid — из базы бота.
        self.assertEqual(wf.VENUES, ("hl", "dydx", "paradex", "lighter"))
        self.assertEqual(set(wf._PULL), set(wf.NET))
        self.assertEqual(wf.NET, ("dydx", "paradex", "lighter"))


class LitterTest(unittest.TestCase):
    """Не засоряет сервер: сотни кругов опроса и десятки тысяч страниц —
    память, потоки и кэш те же. Растёт — значит модуль копит, и за месяцы
    работы сервер бы «засорился»."""

    def setUp(self):
        wf._st = wf._State()

    # Под замером покрытия копит сам замерщик (свои записи на каждый поток
    # круга), а не модуль; в обычных прогонах тест идёт на всех версиях.
    @unittest.skipIf(sys.gettrace() is not None, "под трассировкой память копит трассировщик")
    def test_memory_threads_and_cache_do_not_grow(self):
        books = lighter_books(*[(i, f"C{i}", "perp", "2", 1e6, 5e6) for i in range(150)])
        rates = {"funding_rates": [{"market_id": i, "exchange": "lighter", "symbol": f"C{i}", "rate": 0.001 * (i % 7 - 3) or 0.0005}
                                   for i in range(150)]}
        dydx_ans = {"markets": {f"C{i}-USD": dydx() for i in range(150)}}
        pullers = {"dydx": lambda: wf.parse_dydx(dydx_ans, NOW), "paradex": list,
                   "lighter": lambda: wf.parse_lighter(rates, books, NOW)}
        hl = wf.hl_board([(f"H{i}", 0.0001, 1e9, 1e9) for i in range(150)], NOW)
        threads = threading.active_count()
        with mock.patch.dict(wf._PULL, pullers), mock.patch.object(wf, "_log", lambda _m: None):
            # Память считается с начала разогрева: доски каждого круга
            # заменяют прошлые, и замена нетрассированных выглядела бы ростом.
            tracemalloc.start()
            for _ in range(30):  # разогрев: кэши самого Python
                wf.pull_all()
                wf.boards(hl)
            gc.collect()
            before = tracemalloc.get_traced_memory()[0]
            for i in range(20_000):
                wf.page(wf.VENUES[i % 4], str(i % 200), "20")
                if i % 50 == 0:
                    wf.pull_all()
                    wf.boards(hl)
                    wf.full()
            gc.collect()
            grown = tracemalloc.get_traced_memory()[0] - before
            tracemalloc.stop()
        self.assertLess(grown, 64 * 1024, f"память выросла на {grown} байт")
        self.assertLessEqual(threading.active_count(), threads)  # потоки круга закончились
        self.assertEqual(set(wf._st.got), {"dydx", "lighter"})  # по одной доске на биржу
        self.assertEqual(wf.counts(), {"hl": 150, "dydx": 150, "lighter": 150})


class ServerWiringTest(unittest.TestCase):
    def setUp(self):
        wf._st = wf._State()

    def test_hyperliquid_rows_from_the_base(self):
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        try:
            con = sqlite3.connect(path)
            con.execute("CREATE TABLE hl_funding_rate (coin TEXT, hour_ts INTEGER, rate_nanos INTEGER, oi_nanos INTEGER, day_vlm_nanos INTEGER)")
            hour = NOW // 3600 * 3600
            con.executemany("INSERT INTO hl_funding_rate VALUES (?,?,?,?,?)",
                            [("HYPE", hour, -125_000, 1_250_000_000 * 10**9, 480_000_000 * 10**9),
                             ("BTC", hour - 3600, 99_000, 10**18, 10**18)])  # прошлый час — мимо
            con.commit()
            con.row_factory = sqlite3.Row
            with mock.patch.object(api, "now", lambda: NOW):
                rows = api.fund_hl_rows(con)
            # Бот замолчал: последний записанный час старше HL_AGE — доски нет.
            with mock.patch.object(api, "now", lambda: hour + wf.HL_AGE):
                self.assertEqual(len(api.fund_hl_rows(con)), 1)  # ровно на краю — ещё годен
            with mock.patch.object(api, "now", lambda: hour + wf.HL_AGE + 1):
                self.assertEqual(api.fund_hl_rows(con), [])
            con.close()
        finally:
            os.unlink(path)
        self.assertEqual([(r["sym"], r["ex"]) for r in rows], [("HYPE", "hl")])
        self.assertAlmostEqual(rows[0]["rate"], -0.0125)
        self.assertEqual(api.fund_hl_rows(None), [])

    def test_load_funding_and_counts_come_from_the_module(self):
        wf._st.got["dydx"] = (time.monotonic(), [{"sym": "BTC", "ex": "dydx", "rate": 0.01, "day": 0.24, "per": 24.0,
                                                  "oi": 1e7, "vol": 1e7, "next": 0}])
        self.assertEqual(list(api.load_funding(None)), ["dydx"])
        self.assertEqual(api.fund_counts(), {"dydx": 1})

    def test_route(self):
        wf._st.got["dydx"] = (time.monotonic(), [{"sym": "BTC", "ex": "dydx", "rate": 0.01, "day": 0.24, "per": 24.0,
                                                  "oi": 1e7, "vol": 1e7, "next": 0}])
        wf.boards([])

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
        self.assertIn("/api/fund", api.PAID_PATHS)

    def test_digest_reads_the_module_boards(self):
        with open(os.path.join(ROOT, "whale_api.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn("    for ex, rows in wt_fund.full().items():\n", src)
        self.assertIn("    threading.Thread(target=fund_refresher", src.replace("daemon=True, ", "").replace(
            "threading.Thread(target=fund_refresher, name=", "threading.Thread(target=fund_refresher"))
        # Старого опроса бирж и обхода через CoinGecko больше нет.
        for gone in ("def fund_binance(", "def fund_cg(", "def fund_okx(", "def fund_bybit(", "def fund_orderly(",
                     "def fund_aster(", "FUND_FETCH", "_FUND_ALL", "api.coingecko.com/api/v3/derivatives"):
            self.assertNotIn(gone, src, gone)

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


class ContractTest(unittest.TestCase):
    def test_fixture_rows_are_what_the_server_makes(self):
        fx = fixture()
        for ex, rows in fx["fund"].items():
            self.assertIn(ex, wf.VENUES)
            for r in rows:
                self.assertEqual(set(r), set(wf.Row.__annotations__))
                again = wf.row(r["sym"], r["rate"] / 100, r["per"], r["oi"], r["vol"], ex=ex, now=fx["now"], nxt=r["next"])
                self.assertIsNotNone(again)
                for k, v in r.items():
                    if isinstance(v, float):
                        self.assertAlmostEqual(again[k], v, places=9, msg=k)
                    else:
                        self.assertEqual(again[k], v, k)


if __name__ == "__main__":
    unittest.main()
