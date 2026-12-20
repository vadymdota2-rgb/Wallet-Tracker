"""Перекосы фандинга на случайных и испорченных ответах бирж (npm test).

Как у халвинга и страха и жадности: не «пример → ответ», а правила, которые
обязаны выполняться на любом входе. Генератор детерминированный (зерно
SEED) — нарушение воспроизводится по номеру случая.

Биржи отвечают то годным, то мусором: строками вместо чисел, NaN, огромными
и отрицательными ставками и интересом, чужими тикерами, пустотой, чужими
типами. Разбор не падает никогда, каждая строка соблюдает правила доски, а
каждую строку сервера принимает приложение (validRows в lib/fund.ts) —
сервер и приложение понимают доску одинаково.
"""
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from typing import ClassVar

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import wt_fund as wf  # noqa: E402 — модуль лежит в корне репозитория

SEED = 0xF_0_4D
CASES = 400
NOW = 1_797_705_282
JUNK = [None, "", "x", "1e999", "NaN", "nan", "inf", True, False, [], {}, {"a": 1}, -1, 0, 1e300, -1e300,
        "<script>", "+5", "1_0", "٥", " 5", 10**30, "0x10", 0.1, "-0.0001", "0.06", "-0.06"]
COINS = ["BTC", "ETH", "SOL", "HYPE", "kPEPE", "1000BONK", "XBT", "<b>", "ПРИВЕТ", "A" * 30, "", "DOGE"]


def junk(r: random.Random) -> object:
    return r.choice(JUNK)


def num(r: random.Random, base: float) -> object:
    roll = r.random()
    if roll < 0.06:
        return junk(r)
    v = base * r.choice([1, 1, 1, 0.5, 2, -1, 0, 1e-6, 1e6])
    return str(v) if roll < 0.6 else v


def rate(r: random.Random) -> object:
    return num(r, r.choice([0.0001, -0.0002, 0.003, 0.00001, 0.06, -0.049]))


def dydx(r: random.Random) -> object:
    if r.random() < 0.05:
        return junk(r)
    mk: dict = {}
    for _ in range(r.randrange(0, 30)):
        m = {"status": r.choice(["ACTIVE", "ACTIVE", "ACTIVE", "FINAL_SETTLEMENT", None]), "oraclePrice": num(r, 50.0),
             "nextFundingRate": rate(r), "openInterest": num(r, 1e5), "volume24H": num(r, 3e6)}
        mk[f"{r.choice(COINS)}-USD" if r.random() > 0.05 else r.choice(COINS)] = m if r.random() > 0.03 else junk(r)
    return {"markets": mk if r.random() > 0.03 else junk(r)}


def lighter(r: random.Random) -> tuple[object, object]:
    ids = list(range(1, 25))
    rates = [{"market_id": r.choice(ids) if r.random() > 0.05 else junk(r),
              "exchange": r.choice(["lighter", "lighter", "binance", "bybit", junk(r)]),
              "symbol": r.choice(COINS), "rate": rate(r)} if r.random() > 0.03 else junk(r) for _ in range(r.randrange(0, 40))]
    books = [{"market_id": i, "market_type": r.choice(["perp", "perp", "spot", junk(r)]),
              "status": r.choice(["active", "active", "active", "inactive", junk(r)]), "mark_price": num(r, 30.0),
              "last_trade_price": num(r, 30.0), "open_interest": num(r, 1e5), "daily_quote_token_volume": num(r, 2e6)}
             if r.random() > 0.03 else junk(r) for i in ids]
    return ({"funding_rates": rates if r.random() > 0.03 else junk(r)} if r.random() > 0.05 else junk(r),
            {"order_book_details": books if r.random() > 0.03 else junk(r)} if r.random() > 0.05 else junk(r))


def hl(r: random.Random) -> object:
    """Ответ Hyperliquid metaAndAssetCtxs: [описание рынков, их состояние]."""
    if r.random() < 0.05:
        return junk(r)
    n = r.randrange(0, 30)
    uni = [{"name": r.choice([*COINS, "xyz:NVDA", "kPEPE"]), "isDelisted": r.random() < 0.05} if r.random() > 0.03
           else junk(r) for _ in range(n)]
    ctx = [{"funding": rate(r), "openInterest": num(r, 1e5), "markPx": num(r, 50.0), "dayNtlVlm": num(r, 3e6)}
           if r.random() > 0.03 else junk(r) for _ in range(n + r.choice([0, 0, 0, -1, 2]))]
    return [{"universe": uni} if r.random() > 0.03 else junk(r), ctx if r.random() > 0.03 else junk(r)]


SYM = re.compile(r"[A-Z0-9]{1,20}")


class FuzzTest(unittest.TestCase):
    rows: ClassVar[list] = []

    def check(self, row: dict, case: int) -> None:
        msg = f"случай {case}: {row}"
        self.assertEqual(set(row), set(wf.Row.__annotations__), msg)
        self.assertRegex(row["sym"], SYM, msg)
        self.assertIn(row["ex"], wf.VENUES, msg)
        for k in ("rate", "day", "per", "oi", "vol"):
            self.assertIsInstance(row[k], float, msg)
            self.assertTrue(math.isfinite(row[k]), msg)
        self.assertTrue(0 < abs(row["rate"]) <= wf.MAX_RATE * 100, msg)
        self.assertTrue(1 <= row["per"] <= 24, msg)
        self.assertAlmostEqual(row["day"], row["rate"] * row["per"], places=9, msg=msg)
        self.assertTrue(0 <= row["oi"] <= wf.USD_MAX and 0 <= row["vol"] <= wf.USD_MAX, msg)
        self.assertIsInstance(row["next"], int, msg)
        self.assertTrue(row["next"] == 0 or NOW - 60 <= row["next"] <= NOW + 2 * 86400, msg)

    def test_parsers_never_raise_and_keep_the_rules(self):
        r = random.Random(SEED)  # noqa: S311 — нужна повторяемость, а не криптостойкость
        got: list = []
        for case in range(CASES):
            rows = (wf.parse_dydx(dydx(r), NOW) + wf.parse_lighter(*lighter(r), now=NOW)
                    + wf.parse_hl(hl(r), NOW))
            for row in rows:
                self.check(row, case)
            got += rows
        self.assertGreater(len(got), CASES)  # генератор даёт и годные строки
        self.assertEqual({row["ex"] for row in got}, set(wf.VENUES))
        self.__class__.rows = got

    def test_boards_on_random_answers(self):
        r = random.Random(SEED + 1)  # noqa: S311 — нужна повторяемость, а не криптостойкость
        for _case in range(60):
            wf._st = wf._State()
            for ex, rows in (("hl", wf.parse_hl(hl(r), NOW)), ("dydx", wf.parse_dydx(dydx(r), NOW)),
                             ("lighter", wf.parse_lighter(*lighter(r), now=NOW))):
                if rows:
                    wf._st.got[ex] = (time.monotonic(), rows)
            first, n = wf.boards()
            for ex, rows in first.items():
                self.assertLessEqual(len(rows), wf.PAGE)
                self.assertEqual(n[ex], len(wf.full()[ex]))
                days = [abs(x["day"]) for x in wf.full()[ex]]
                self.assertEqual(days, sorted(days, reverse=True))
            q = r.choice(["", "B", "btc", "ETH-USD", "1000PEPE", "<b>", "Б", "x" * 30, "\x00", None, *COINS])
            code, body = wf.find(q)
            self.assertIn(code, (200, 400))
            if code == 200:
                self.assertLessEqual(len(body["rows"]), wf.LIMIT_MAX)
                self.assertRegex(body["q"], SYM)
                self.assertTrue(all(x["sym"].startswith(body["q"]) for x in body["rows"]))
            off = r.choice(["0", "5", "-1", "x", "999999"])
            code, body = wf.page(r.choice([*wf.VENUES, "okx", None]), off, r.choice(["1", "50", "0", "", "1000"]))
            self.assertIn(code, (200, 400))
            if code == 200:
                self.assertLessEqual(len(body["rows"]), wf.LIMIT_MAX)

    @unittest.skipUnless(shutil.which("node"), "нужен Node 22.18+")
    def test_every_server_row_is_accepted_by_the_app(self):
        if not self.__class__.rows:
            self.test_parsers_never_raise_and_keep_the_rules()
        rows = self.__class__.rows
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
            json.dump(rows, f)
        try:
            script = (
                "import { readFileSync } from 'node:fs';"
                f"import {{ validRows }} from {json.dumps(os.path.join(ROOT, 'src/lib/fund.ts'))};"
                "const all = JSON.parse(readFileSync(process.argv[1], 'utf8'));"
                "const ok = validRows(all);"
                "console.log(JSON.stringify({ n: all.length, ok: ok.length, same: JSON.stringify(ok) === JSON.stringify(all) }));"
            )
            out = subprocess.run(["node", "--input-type=module", "-e", script, f.name],
                                 capture_output=True, text=True, timeout=120, check=True)
            got = json.loads(out.stdout)
            self.assertEqual((got["n"], got["ok"], got["same"]), (len(rows), len(rows), True),
                             "приложение отвергло строку сервера")
        finally:
            os.unlink(f.name)


if __name__ == "__main__":
    unittest.main()
