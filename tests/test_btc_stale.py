"""BTC: потоки бирж и крупные ордера отдают время последнего записанного
блока (at) — видно, когда сканер стоит (npm test).

23–24 октября сканер бота полтора дня не записывал блоки (застрявшая
транзакция btc.db, исправлено в WhaleScanner).
"""
import os
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import whale_api as api  # noqa: E402 — модуль лежит в корне репозитория
import wt_btc as btc  # noqa: E402 — биткоин-часть сервера

# Схема — как у бота (WhaleScanner/btc_chain.cpp, openDb).
SCHEMA = """
CREATE TABLE btc_labels (address TEXT PRIMARY KEY, ex TEXT NOT NULL, how TEXT NOT NULL, at INTEGER NOT NULL DEFAULT 0);
CREATE TABLE btc_moves (id INTEGER PRIMARY KEY AUTOINCREMENT, txid TEXT NOT NULL, height INTEGER NOT NULL,
  ts INTEGER NOT NULL, kind INTEGER NOT NULL, wallet TEXT NOT NULL, ex TEXT NOT NULL DEFAULT '',
  sats INTEGER NOT NULL, usd_nanos INTEGER NOT NULL DEFAULT 0, price_nanos INTEGER NOT NULL DEFAULT 0,
  UNIQUE(txid, wallet, kind));
CREATE TABLE btc_flow (ts INTEGER NOT NULL, ex TEXT NOT NULL, in_sats INTEGER NOT NULL DEFAULT 0,
  out_sats INTEGER NOT NULL DEFAULT 0, in_n INTEGER NOT NULL DEFAULT 0, out_n INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (ts, ex));
CREATE TABLE btc_watch (address TEXT PRIMARY KEY, src TEXT NOT NULL DEFAULT 'import', at INTEGER NOT NULL DEFAULT 0);
CREATE TABLE btc_addr (address TEXT PRIMARY KEY, txs INTEGER NOT NULL DEFAULT 0, bal_sats INTEGER NOT NULL DEFAULT 0,
  at INTEGER NOT NULL DEFAULT 0);
CREATE TABLE btc_blocks (height INTEGER PRIMARY KEY, hash TEXT NOT NULL, ts INTEGER NOT NULL,
  txs INTEGER NOT NULL DEFAULT 0, moves INTEGER NOT NULL DEFAULT 0, learned INTEGER NOT NULL DEFAULT 0,
  price_nanos INTEGER NOT NULL DEFAULT 0, at INTEGER NOT NULL DEFAULT 0, flow TEXT);
"""
NOW = 1_792_800_000


class BtcStaleTest(unittest.TestCase):
    def setUp(self):
        fd, self.db = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        con = sqlite3.connect(self.db)
        con.executescript(SCHEMA)
        # Последний записанный блок — 36 часов назад, движений за сутки нет.
        last = NOW - 36 * 3600
        con.executemany("INSERT INTO btc_blocks(height, hash, ts, price_nanos, at) VALUES(?,?,?,?,?)",
                        [(972710, "a", last - 600, 81_000 * 10**9, last), (972711, "b", last, 81_000 * 10**9, last)])
        con.execute("INSERT INTO btc_flow VALUES(?, 'Binance', 100000000, 0, 1, 0)", (last,))
        con.commit()
        con.close()
        # Время — и модулю, и дайджесту whale_api (_dg_btc).
        for p in (mock.patch.object(btc, "BTC_DB", self.db), mock.patch.object(btc, "now", lambda: NOW),
                  mock.patch.object(api, "now", lambda: NOW)):
            p.start()
            self.addCleanup(p.stop)
        # Кэш модуля (цена Coinbase, имена бирж) — свой у каждого теста.
        btc._BTC.clear()
        self.addCleanup(btc._BTC.clear)

    def tearDown(self):
        os.unlink(self.db)

    def test_big_orders_and_flows_tell_when_the_last_block_was(self):
        big = btc._btc_big_build("24h", "sell", 0.2)
        self.assertTrue(big["ok"])
        self.assertEqual(big["rows"], [])
        self.assertEqual(big["at"], NOW - 36 * 3600)
        flow = btc._btc_flow_build()
        self.assertEqual(flow["at"], NOW - 36 * 3600)
        self.assertEqual(flow["wins"]["24"]["in"], 0)

    def test_empty_base_is_zero_not_a_crash(self):
        con = sqlite3.connect(self.db)
        con.execute("DELETE FROM btc_blocks")
        con.commit()
        con.close()
        self.assertEqual(btc._btc_big_build("24h", "buy", 0.2)["at"], 0)

    def test_price_age_is_the_block_time_not_the_write_time(self):
        # Догоняя простой, сканер пишет вчерашний блок сейчас (at = NOW) —
        # его цена вчерашняя, нынешняя стоимость запасов по ней неверна.
        con = sqlite3.connect(self.db)
        con.execute("UPDATE btc_blocks SET at = ?", (NOW,))
        con.commit()
        con.close()
        with mock.patch.object(btc, "get_json", return_value={"data": {"amount": "95000.5"}}) as g:
            c = btc._btc_open()
            try:
                self.assertEqual(btc._btc_price(c), 95000.5)
            finally:
                c.close()
        g.assert_called_once()
        # Свежий блок — его цена, без запроса наружу.
        con = sqlite3.connect(self.db)
        con.execute("UPDATE btc_blocks SET ts = ? WHERE height = 972711", (NOW - 600,))
        con.commit()
        con.close()
        with mock.patch.object(btc, "get_json") as g:
            c = btc._btc_open()
            try:
                self.assertEqual(btc._btc_price(c), 81_000.0)
            finally:
                c.close()
        g.assert_not_called()

    def test_exchange_filter_takes_only_names_from_the_scanner_labels(self):
        con = sqlite3.connect(self.db)
        con.execute("INSERT INTO btc_labels VALUES('34xp4vRoCGJym3xR7yCVPFHoCNxv4Twseo', 'Binance', 'seed', 0)")
        con.commit()
        con.close()
        btc._BTC.clear()
        self.addCleanup(btc._BTC.clear)
        seen = []
        with mock.patch.object(btc, "cached_bg", lambda store, key, ttl, build: seen.append(key) or {"ok": True}):
            btc.btc_big("24h", "buy", 1, "Binance")
            btc.btc_big("24h", "buy", 1, "x' OR 1=1 --")
            btc.btc_big("24h", "buy", 1, "Нет такой")
        self.assertEqual([k[-1] for k in seen], ["Binance", "", ""])

    def test_digest_has_no_bitcoin_section_while_the_scanner_stands(self):
        # Последний блок — 36 часов назад: «0 BTC за сутки» в канал не идёт.
        stale = btc._btc_flow_build()
        with mock.patch.object(api, "btc_flow", return_value=stale), \
                mock.patch.object(api, "btc_big", side_effect=AssertionError("не нужен")):
            self.assertEqual(api._dg_btc(), {})
        # Сканер живой — раздел есть, с суточным итогом.
        con = sqlite3.connect(self.db)
        con.execute("UPDATE btc_blocks SET ts = ? WHERE height = 972711", (NOW - 600,))
        con.execute("INSERT INTO btc_flow VALUES(?, 'OKX', 0, 300000000, 0, 2)", (NOW - 600,))
        con.commit()
        con.close()
        live = btc._btc_flow_build()
        with mock.patch.object(api, "btc_flow", return_value=live), \
                mock.patch.object(api, "btc_big", return_value={"rows": []}):
            got = api._dg_btc()
        self.assertEqual(got["out"], 3.0)
        self.assertEqual(got["buy"], [])

    def test_spot_price_answer_is_checked_and_asked_once_a_minute(self):
        bad = [None, [], {"data": []}, {"data": {"amount": "NaN"}}, {"data": {"amount": "inf"}},
               {"data": {"amount": "5"}}, {"data": {"amount": "abc"}}]
        for j in bad:
            btc._BTC.clear()
            with mock.patch.object(btc, "get_json", return_value=j):
                self.assertEqual(btc._spot(), 0.0, j)
        btc._BTC.clear()
        with mock.patch.object(btc, "get_json", return_value={"data": {"amount": "95000.5"}}) as g:
            self.assertEqual(btc._spot(), 95000.5)
            self.assertEqual(btc._spot(), 95000.5)
        g.assert_called_once()

    def test_big_order_price_counts_only_moves_that_have_a_price(self):
        # Два вывода одного кошелька с одной биржи: 1 BTC по $80 000 и 1 BTC
        # без цены (свечи не ответили). Средняя — $80 000, а не $40 000.
        con = sqlite3.connect(self.db)
        con.executemany(
            "INSERT INTO btc_moves(txid, height, ts, kind, wallet, ex, sats, usd_nanos, price_nanos) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            [("a" * 64, 1, NOW - 600, 1, "bc1qwhale", "Binance", 10**8, 80_000 * 10**9, 80_000 * 10**9),
             ("b" * 64, 2, NOW - 300, 1, "bc1qwhale", "Binance", 10**8, 0, 0)])
        con.commit()
        con.close()
        big = btc._btc_big_build("24h", "buy", 0.2)
        (row,) = big["rows"]
        self.assertEqual((row["btc"], row["n"], row["px"]), (2.0, 2, 80_000.0))


class OnBlockTest(unittest.TestCase):
    """Правило владельца 19.12.2026: «пересобирать доски BTC только при новом
    блоке (и не реже раза в 10 минут)»."""

    def setUp(self):
        fd, self.db = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        con = sqlite3.connect(self.db)
        con.executescript(SCHEMA)
        con.execute("INSERT INTO btc_blocks(height, hash, ts) VALUES(100, 'a', ?)", (NOW,))
        con.commit()
        con.close()
        self.t = 1000.0
        for p in (mock.patch.object(btc, "BTC_DB", self.db), mock.patch.object(btc, "mono", lambda: self.t)):
            p.start()
            self.addCleanup(p.stop)
        for d in (btc._BTC, btc._built):
            d.clear()
            self.addCleanup(d.clear)
        self.calls = 0

    def tearDown(self):
        os.unlink(self.db)

    def build(self):
        self.calls += 1
        return {"ok": True, "n": self.calls}

    def ask(self, key="flow"):
        """Как cached_bg: собранное кладётся в _BTC под тем же ключом."""
        got = btc._on_block(key, self.build)()
        btc._BTC[key] = (self.t, got)
        return got

    def block(self, h):
        con = sqlite3.connect(self.db)
        con.execute("INSERT INTO btc_blocks(height, hash, ts) VALUES(?, 'b', ?)", (h, NOW))
        con.commit()
        con.close()

    def test_same_block_is_not_rebuilt(self):
        self.assertEqual(self.ask()["n"], 1)
        self.t += 60
        self.assertEqual(self.ask()["n"], 1)
        self.t += 500
        self.assertEqual((self.ask()["n"], self.calls), (1, 1))

    def test_new_block_rebuilds(self):
        self.ask()
        self.block(101)
        self.t += 30
        self.assertEqual(self.ask()["n"], 2)

    def test_ten_minutes_rebuild_without_a_block(self):
        self.ask()
        self.t += btc.BTC_REBUILD_MAX - 1
        self.assertEqual(self.ask()["n"], 1)
        self.t += 1
        self.assertEqual(self.ask()["n"], 2)

    def test_keys_are_separate(self):
        self.ask("flow")
        self.assertEqual(self.ask(("rank", 30))["n"], 2)

    def test_failed_build_is_not_remembered(self):
        bad = btc._on_block("flow", lambda: {"ok": False, "error": "db"})
        self.assertEqual(bad(), {"ok": False, "error": "db"})
        self.assertNotIn("flow", btc._built)
        self.assertEqual(self.ask()["n"], 1)

    def test_answer_from_cache_must_be_good(self):
        self.ask()
        btc._BTC["flow"] = (self.t, {"ok": False})
        self.assertEqual(self.ask()["n"], 2)

    def test_no_base_builds_every_time(self):
        os.unlink(self.db)
        open(self.db, "w").close()
        self.ask()
        self.ask()
        self.assertEqual(self.calls, 2)

    def test_warm_jobs_and_requests_go_through_it(self):
        n = 0

        def counted(*_a, **_k):
            nonlocal n
            n += 1
            return {"ok": True}

        with mock.patch.object(btc, "_btc_flow_build", counted), mock.patch.object(btc, "_btc_big_build", counted), \
                mock.patch.object(btc, "_btc_rank_build", counted):
            jobs = btc.warm_jobs()
            for _store, key, _ttl, build in jobs:
                btc._BTC[key] = (self.t, build())
            first = n
            for _store, key, _ttl, build in jobs:
                btc._BTC[key] = (self.t, build())
            self.assertEqual((first, n), (len(jobs), len(jobs)))
            # Запрос из приложения — тот же порядок: кэш протух, блок тот же — без сборки.
            with mock.patch.object(btc, "cached_bg", lambda _s, _k, _t, b: b()):
                btc.btc_flow()
                btc.btc_big("24h", "buy", 0.2)
                btc.btc_rank(30)
            self.assertEqual(n, len(jobs))



class WarmersTest(unittest.TestCase):
    """Прогрев: доски BTC — поток exflow, потоки бирж BSC — свой поток
    exflow-bsc (журнал нагрузки показывает их отдельно)."""

    def warm(self, fn):
        got = []

        def stop(_sec):
            raise StopIteration

        def fake(store, key, ttl, build, wait=False):
            got.append(key)
            if key == ("rank", 30):
                raise RuntimeError("сбой одной сборки — прогрев идёт дальше")

        with mock.patch.object(api, "cached_bg", fake), mock.patch.object(api.time, "sleep", stop), \
                mock.patch.object(api.sys, "stderr", mock.Mock()):
            with self.assertRaises(StopIteration):
                fn()
        return got

    def test_btc_and_bsc_are_separate(self):
        btc_keys = self.warm(api.exflow_warmer)
        self.assertEqual(btc_keys, [k for _s, k, _t, _b in btc.warm_jobs()])
        self.assertEqual(self.warm(api.bscx_warmer), ["flow"])

    def test_threads_are_named(self):
        with open(os.path.join(ROOT, "whale_api.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn('threading.Thread(target=exflow_warmer, daemon=True, name="exflow").start()', src)
        self.assertIn('threading.Thread(target=bscx_warmer, daemon=True, name="exflow-bsc").start()', src)


if __name__ == "__main__":
    unittest.main()
