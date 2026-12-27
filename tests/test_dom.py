"""Альтсезон и сила биткоина (wt_dom): расчёт, сборка, защита — npm test.

Сеть подменена: Hyperliquid отвечает из словарей теста. Цены и обороты —
простые ряды, по которым ответ можно посчитать в уме.
"""
import io
import json
import math
import os
import ssl
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import wt_dom as dom  # noqa: E402 — модуль лежит в корне репозитория

DAY = 86_400
T0 = 1_700_006_400  # 15 ноября 2023 г., начало суток UTC
# Идёт 200-й день: закрыты дни 0…198.
NOW = T0 + 199 * DAY + 3600
LAST = T0 + 198 * DAY


def flat(n: int, px: float, grow: float = 1.0, vol: float = 1e6, start: int = T0) -> dict:
    """n дней с start: цена растёт в grow раз за день, оборот vol $ в день."""
    return {start + i * DAY: (px * grow ** i, vol) for i in range(n)}


def coins(n: int, grow: float = 1.001, vol: float = 1e6, days: int = 199, prefix: str = "A") -> dict:
    return {f"{prefix}{i}": flat(days, 1, grow, vol) for i in range(n)}


def day(rows: list, t: int) -> list:
    return next(r for r in rows if r[0] == t)


def strong(rows: list) -> list:
    """Дни с силой альтов (с корзиной не меньше MIN_BASKET монет)."""
    return [r for r in rows if r[2] is not None]


class Net:
    """Hyperliquid из теста: список монет (снята ли с торгов) и дневные свечи."""

    def __init__(self, uni: dict, px: dict):
        self.uni, self.px, self.calls = uni, px, []

    def __call__(self, url, body, timeout):
        self.calls.append(body)
        if body["type"] == "meta":
            return json.dumps({"universe": [{"name": n, **({"isDelisted": True} if g else {})}
                                            for n, g in self.uni.items()]}).encode()
        req = body["req"]
        lo, hi = req["startTime"] // 1000, req["endTime"] // 1000
        rows = [{"t": t * 1000, "c": str(c), "v": str(v / c)}
                for t, (c, v) in sorted(self.px.get(req["coin"], {}).items()) if lo <= t <= hi]
        return json.dumps(rows).encode()

    def asked(self) -> list:
        return [c["req"]["coin"] for c in self.calls if c["type"] == "candleSnapshot"]


class Resp(io.BytesIO):
    """Ответ сети: тело кусками по step байт (read1), как у http.client."""

    def __init__(self, body: bytes, step: int = 1 << 16):
        super().__init__(body)
        self.step = step

    def read1(self, n=-1):
        return super().read1(min(self.step, n if n > 0 else self.step))


class Base(unittest.TestCase):
    def setUp(self):
        dom._st = dom._State()
        dom._busy.clear()
        self.tmp = tempfile.mkdtemp()
        self.now = NOW
        dom.set_cache_dir(self.tmp)
        for name, val in (("_now", lambda: self.now), ("_log", lambda m: None)):
            p = mock.patch.object(dom, name, val)
            p.start()
            self.addCleanup(p.stop)

    def run_build(self, net: Net) -> dict:
        with mock.patch.object(dom, "_fetch", net):
            return dom.build(sleep=lambda s: None)


# ── Расчёт ──────────────────────────────────────────────────────────────────

class ComputeTest(unittest.TestCase):
    def test_index_counts_coins_that_beat_bitcoin_over_90_days(self):
        px = {"BTC": flat(199, 100, 1.01), "ETH": flat(199, 5, 1.02),
              **coins(30, 1.02, prefix="F"), **coins(10, 1.001, prefix="S")}
        got = dom.compute(px)
        last = got["rows"][-1]
        self.assertEqual(last[0], LAST)
        # ETH тоже быстрее: 31 из 41 → 76; в корзине — 41 монета.
        self.assertEqual(last[1], round(100 * 31 / 41))
        self.assertEqual(last[5], 41)
        # Дни — с первого дня цен: ETH/BTC и цена BTC есть с него. Первый день —
        # без оборота за прошлые дни, корзины нет; со второго — сила альтов.
        # Индекс — с 90-го дня: раньше не с чем сравнивать.
        self.assertEqual(got["rows"][0][0], T0)
        self.assertIsNone(got["rows"][0][2])
        self.assertIsNotNone(got["rows"][0][3])
        self.assertEqual(strong(got["rows"])[0][0], T0 + DAY)
        self.assertIsNone(got["rows"][89][1])
        self.assertIsNone(got["rows"][89][5])
        self.assertEqual(got["rows"][90][0], T0 + 90 * DAY)
        self.assertIsNotNone(got["rows"][90][1])
        # ETH/BTC — ровно отношение цен, цена BTC — закрытие.
        self.assertAlmostEqual(last[3], px["ETH"][LAST][0] / px["BTC"][LAST][0], places=6)
        self.assertEqual(last[4], round(px["BTC"][LAST][0], 2))
        # Монеты — по убыванию роста за 90 дней; биткоин — отдельно.
        self.assertEqual(got["coins"][0][0], "ETH")
        self.assertEqual(len(got["coins"]), 41)
        self.assertAlmostEqual(got["coins"][-1][1], (1.001 ** 90 - 1) * 100, places=1)
        self.assertAlmostEqual(got["btc90"], (1.01 ** 90 - 1) * 100, places=1)

    def test_basket_is_the_most_traded_before_the_day(self):
        # TOP крупных медленных монет и 10 мелких быстрых: в корзине — крупные.
        px = {"BTC": flat(199, 100, 1.01), **coins(dom.TOP, 1.001, 1e6, prefix="B"), **coins(10, 1.02, 1e3, prefix="M")}
        self.assertEqual(dom.compute(px)["rows"][-1][1], 0)
        # Оборот самого дня не известен, когда выбирают корзину: всплеск в
        # последний день корзину этого дня не меняет.
        px["M0"] = {**px["M0"], LAST: (px["M0"][LAST][0], 1e10)}
        self.assertEqual(dom.compute(px)["rows"][-1][1], 0)
        # Всплеск накануне — меняет: M0 входит в корзину, слабейшая крупная выходит.
        px["M0"] = {**px["M0"], LAST - DAY: (px["M0"][LAST - DAY][0], 1e10)}
        got = dom.compute(px)
        self.assertEqual(got["rows"][-1][1], round(100 / dom.TOP))
        self.assertEqual(got["rows"][-1][5], dom.TOP)
        self.assertIn("M0", [c[0] for c in got["coins"]])
        # Вчера корзина была старой.
        self.assertEqual(got["rows"][-2][1], 0)

    def test_old_volume_does_not_count(self):
        # O была самой торгуемой в первые 100 дней, потом торги почти встали:
        # корзину решает оборот за последние VOLW дней, а не за всю историю.
        px = {"BTC": flat(199, 100, 1.01), **coins(dom.TOP, 1.001, 1e6, prefix="B"),
              "O": {t: (c, 1e10 if t < T0 + 100 * DAY else 1.0) for t, (c, _) in flat(199, 1, 1.02).items()}}
        rows = dom.compute(px)["rows"]
        self.assertEqual(day(rows, T0 + 100 * DAY)[1], round(100 / dom.TOP))
        self.assertEqual(rows[-1][1], 0)

    def test_delisted_coins_count_while_they_traded(self):
        # D росла быстрее биткоина и торговалась до 150-го дня, потом её сняли:
        # в те дни она в корзине — прошлое не подгоняется под выживших.
        px = {"BTC": flat(199, 100, 1.01), **coins(49, 1.001), "D": flat(151, 1, 1.02, 1e7)}
        rows = dom.compute(px)["rows"]
        self.assertEqual(day(rows, T0 + 150 * DAY)[1], 2)
        self.assertEqual(day(rows, T0 + 150 * DAY)[5], 50)
        self.assertEqual(day(rows, T0 + 151 * DAY)[1], 0)
        self.assertEqual(day(rows, T0 + 151 * DAY)[5], 49)

    def test_no_trading_no_basket(self):
        # Цены до начала торгов (оборот 0) — добавлены задним числом: дней по ним нет.
        px = {"BTC": flat(199, 100, 1.01)}
        for i in range(40):
            px[f"A{i}"] = {t: (c, 0.0 if t < T0 + 50 * DAY else v) for t, (c, v) in flat(199, 1, 1.001).items()}
        rows = dom.compute(px)["rows"]
        self.assertEqual(strong(rows)[0][0], T0 + 51 * DAY)
        # Дни до торгов — только с ETH/BTC и ценой BTC, без силы и индекса.
        self.assertTrue(all(r[1] is None and r[2] is None for r in rows if r[0] <= T0 + 50 * DAY))

    def test_small_basket_is_no_day(self):
        px = {"BTC": flat(199, 100), **coins(dom.MIN_BASKET - 1)}
        self.assertIsNone(dom.compute(px))
        px = {"BTC": flat(199, 100), **coins(dom.MIN_BASKET)}
        self.assertTrue(dom.compute(px)["rows"])
        # С историей за 90 дней — меньше MIN_BASKET монет: сила есть, индекса нет.
        px = {"BTC": flat(199, 100), **coins(dom.MIN_BASKET - 5),
              **{f"N{i}": flat(60, 1, 1.001, start=T0 + 139 * DAY) for i in range(5)}}
        last = dom.compute(px)["rows"][-1]
        self.assertIsNone(last[1])
        self.assertIsNone(last[5])
        self.assertIsNotNone(last[2])

    def test_tiers_show_how_wide_the_market_goes(self):
        px = {"BTC": flat(199, 100, 1.01)}
        # 120 монет, оборот по убыванию: 25 самых торгуемых — быстрее биткоина.
        for i in range(120):
            px[f"A{i}"] = flat(199, 1, 1.02 if i < 25 else 1.001, 1e8 - i * 1e5)
        got = dom.compute(px)
        self.assertEqual(got["tiers"], [[25, 100, 25], [50, 50, 50], [100, 25, 100]])
        # Основная корзина — TOP = 100 монет, как у CoinMarketCap.
        self.assertEqual(got["rows"][-1][1], 25)

    def test_strength_is_the_equal_weight_basket_against_bitcoin(self):
        px = {"BTC": flat(100, 100, 1.01),
              **{f"A{i}": flat(100, 1, 1.01 * 1.02 if i < 20 else 1.01 / 1.02) for i in range(40)}}
        rows = strong(dom.compute(px)["rows"])
        # Половина на 2% в день сильнее биткоина, половина на 2% слабее — корзина стоит.
        self.assertTrue(all(abs(r[2] - 100) < 0.01 for r in rows))
        for i in range(20, 40):
            px[f"A{i}"] = flat(100, 1, 1.01)
        rows = dom.compute(px)["rows"]
        # Теперь в среднем +1% в день к биткоину (логарифм): за 99 дней — e^(99·ln1.02/2).
        self.assertAlmostEqual(rows[-1][2], 100 * math.exp(99 * math.log(1.02) / 2), delta=0.5)

    def test_gap_in_bitcoin_days_is_no_strength_that_day(self):
        btc = flat(150, 100, 1.01)
        del btc[T0 + 100 * DAY]
        rows = dom.compute({"BTC": btc, **coins(40, 1.02, days=150)})["rows"]
        # Дня без цены BTC нет; следующий — без силы (рост не за сутки, а за двое),
        # но с ETH/BTC-днём в ряду и с индексом.
        self.assertNotIn(T0 + 100 * DAY, {r[0] for r in rows})
        after = day(rows, T0 + 101 * DAY)
        self.assertIsNone(after[2])
        self.assertIsNotNone(after[1])
        self.assertIsNotNone(day(rows, T0 + 102 * DAY)[2])

    def test_one_crazy_day_is_clipped(self):
        px = {"BTC": flat(100, 100, 1.001), **{f"A{i}": flat(100, 1, 1.001) for i in range(40)}}
        px["A0"] = {**px["A0"], T0 + 10 * DAY: (1e6, 1e6)}  # сбой цены: в миллион раз за день
        rows = dom.compute(px)["rows"]
        # Рост к биткоину урезан до CLIP: корзина сдвинулась не больше чем на e^(CLIP/40).
        self.assertLess(max(r[2] for r in strong(rows)), 100 * math.exp(dom.CLIP / 40) + 0.01)

    def test_limits_keep_the_answer_inside_what_the_app_accepts(self):
        # Каждая монета каждый день в e раз сильнее биткоина (сбой цен): сила
        # не уходит дальше e^STR_LOG от 100 — иначе приложение отвергло бы ответ.
        px = {"BTC": flat(150, 100), **{f"A{i}": flat(150, 1e-30, math.e * 1.01) for i in range(40)}}
        got = dom.compute(px)
        self.assertLessEqual(max(r[2] for r in strong(got["rows"])), 100 * math.exp(dom.STR_LOG) * 1.001)
        # Рост монеты больше GROW_MAX — сбой цены, монеты нет в списке.
        self.assertEqual(got["coins"], [])
        # Биткоин дешевле BTC_MIN в какие-то дни — этих дней нет вовсе.
        btc = flat(150, 100)
        for d in range(100, 110):
            btc[T0 + d * DAY] = (0.5, 1e6)
        px = {"BTC": btc, "ETH": flat(150, 5), **coins(40, days=150)}
        rows = dom.compute(px)["rows"]
        self.assertNotIn(T0 + 105 * DAY, {r[0] for r in rows})
        self.assertTrue(all(r[4] >= dom.BTC_MIN for r in rows))
        # ETH/BTC вне пределов — этого дня ETH/BTC нет, а сам день есть.
        px["ETH"] = {**px["ETH"], T0 + 120 * DAY: (2_000.0, 1e6)}
        self.assertIsNone(day(dom.compute(px)["rows"], T0 + 120 * DAY)[3])

    def test_not_alts(self):
        # Ни биткоина, ни золота, ни привязанных к доллару в корзине нет.
        # USTC — бывший стейблкоин: цена ходит, по ценам его не узнать; NFTI — индекс.
        px = {"BTC": flat(199, 100, 1.01), "PAXG": flat(199, 2000, 1.02, 1e10),
              "USDE": flat(199, 1.0, 1.00001, 1e10), "USTC": flat(199, 0.02, 1.02, 1e10),
              "NFTI": flat(199, 10, 1.02, 1e10), **coins(40)}
        names = [c[0] for c in dom.compute(px)["coins"]]
        self.assertEqual(len(names), 40)
        self.assertFalse({"BTC", "PAXG", "USDE", "USTC", "NFTI"} & set(names))

    def test_no_bitcoin_is_nothing(self):
        self.assertIsNone(dom.compute({"ETH": flat(199, 1), **coins(40)}))
        self.assertIsNone(dom.compute({"BTC": flat(50, 1), **coins(40)}))

    def test_pegged_coin(self):
        self.assertTrue(dom._pegged(flat(100, 1.0, 1.0001)))
        self.assertFalse(dom._pegged(flat(100, 1.0, 1.01)))
        self.assertFalse(dom._pegged(flat(9, 1.0)))


# ── Сборка ──────────────────────────────────────────────────────────────────

def market(n_alts: int = 40, days: int = 200) -> Net:
    """Рынок теста; день 199 — идущий, он не считается."""
    uni = {"BTC": False, "ETH": False, "PAXG": False, "USDE": False, "OLD": True}
    px = {"BTC": flat(days, 100, 1.01, 1e10), "ETH": flat(days, 5, 1.02, 5e9), "PAXG": flat(days, 2000, 1.005, 4e9),
          "USDE": flat(days, 1.0, 1.00001, 3e9), "OLD": flat(120, 1, 1.03, 2e9)}
    for i in range(n_alts):
        uni[f"A{i}"] = False
        # Половина быстрее биткоина, половина медленнее (но не стоит на месте — не «привязана»).
        px[f"A{i}"] = flat(days, 1, 1.02 if i % 2 else 1.001, 1e9 - i)
    return Net(uni, px)


class BuildTest(Base):
    def test_build_counts_closed_days_and_drops_gold_and_dollars(self):
        net = market()
        res = self.run_build(net)
        self.assertTrue(res["ok"])
        self.assertEqual(res["rows"][-1][0], LAST)
        names = [c[0] for c in res["coins"]]
        self.assertFalse({"PAXG", "USDE", "BTC"} & set(names))
        self.assertIn("ETH", names)
        self.assertEqual(res["n"], dom.TOP)
        self.assertEqual(res["by"], "Hyperliquid")
        self.assertEqual([t[0] for t in res["tiers"]], list(dom.TIERS))
        # Снятая с торгов OLD в прошлых днях — в корзине.
        self.assertEqual(day(res["rows"], T0 + 100 * DAY)[5], 42)
        self.assertEqual(res["rows"][-1][5], 41)
        # Ответ — на диске: перезапуск отдаст его сразу.
        with open(os.path.join(self.tmp, "dom.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["v"]["rows"], res["rows"])

    def test_answer_by_old_rules_is_recounted_from_disk_without_network(self):
        net = market()
        first = self.run_build(net)
        # Сервер перезапущен с новыми правилами: копия посчитана по старому TOP.
        dom._st = dom._State()
        dom.set_cache_dir(self.tmp)
        dom._st.hit = (time.monotonic(), {**first, "n": 50})
        net.calls.clear()
        res = self.run_build(net)
        self.assertEqual(net.calls, [])
        self.assertEqual(res["n"], dom.TOP)
        self.assertEqual(res["rows"], first["rows"])

    def test_same_day_needs_no_network(self):
        net = market()
        first = self.run_build(net)
        net.calls.clear()
        self.assertIs(self.run_build(net), first)
        self.assertEqual(net.calls, [])

    def test_next_day_asks_only_the_tail_and_not_the_delisted(self):
        net = market(days=201)
        self.run_build(net)
        self.assertIn("OLD", net.asked())
        net.calls.clear()
        self.now += DAY
        res = self.run_build(net)
        self.assertEqual(res["rows"][-1][0], LAST + DAY)
        self.assertNotIn("OLD", net.asked())
        starts = {c["req"]["startTime"] // 1000 for c in net.calls if c["type"] == "candleSnapshot"}
        self.assertEqual(starts, {LAST - dom.TAIL_DAYS * DAY})

    def test_long_pause_asks_from_the_last_known_day(self):
        net = market(days=230)
        self.run_build(net)
        net.calls.clear()
        self.now += 20 * DAY
        res = self.run_build(net)
        starts = {c["req"]["startTime"] // 1000 for c in net.calls if c["type"] == "candleSnapshot"}
        self.assertEqual(starts, {LAST - dom.TAIL_DAYS * DAY})
        # Пропущенные дни — все на месте, без дыр.
        days = [r[0] for r in res["rows"]]
        self.assertEqual(days[-1], LAST + 20 * DAY)
        self.assertEqual(days[-21:], [LAST + i * DAY for i in range(21)])

    def test_prices_survive_restart(self):
        self.run_build(market(days=201))
        dom._st = dom._State()
        dom.set_cache_dir(self.tmp)
        self.now += DAY
        net = market(days=201)
        self.run_build(net)
        starts = {c["req"]["startTime"] for c in net.calls if c["type"] == "candleSnapshot"}
        self.assertNotIn(0, starts)
        self.assertNotIn("OLD", net.asked())

    def test_coin_gone_from_the_list_keeps_its_past(self):
        # Снятую OLD Hyperliquid убрал из списка совсем: её прошлые дни
        # остаются в корзинах — индекс за прошлое не пересчитывается по
        # нынешним выжившим.
        net = market(days=201)
        first = self.run_build(net)
        del net.uni["OLD"]
        self.now += DAY
        res = self.run_build(net)
        self.assertIn("OLD", dom._st.px)
        self.assertEqual(day(res["rows"], T0 + 100 * DAY), day(first["rows"], T0 + 100 * DAY))

    def test_coin_delisted_between_passes_keeps_its_last_days(self):
        # A1 торговалась при прошлом обходе, а к следующему её сняли: её
        # последние дни (уже после прошлого обхода) не теряются — хвост
        # спрашивается ещё GONE_DAYS суток после последней свечи, потом — нет.
        net = market(days=201)
        self.run_build(net)
        net.uni["A1"] = True
        net.px["A1"] = flat(202, 1, 1.02, 1e9)
        net.calls.clear()
        self.now += DAY
        self.run_build(net)
        self.assertIn("A1", net.asked())
        self.assertIn(LAST + DAY, dom._st.px["A1"])
        # Новых свечей у снятой нет, и через GONE_DAYS суток её больше не спрашивают.
        net.calls.clear()
        self.now += (dom.GONE_DAYS + 1) * DAY
        self.run_build(net)
        self.assertNotIn("A1", net.asked())
        self.assertIn(LAST + DAY, dom._st.px["A1"])

    def test_pass_cut_by_429_is_finished_the_same_day(self):
        # Лимит прервал обход нового дня после BTC и пары монет: у биткоина
        # день есть, у остальных — нет. Следующая сборка в тот же день идёт
        # в сеть и дописывает их, а не держит корзину без них до завтра.
        net = market(days=201)
        first = self.run_build(net)
        self.now += DAY
        asked = []

        def limited(url, body, timeout):
            if body["type"] == "candleSnapshot":
                asked.append(body["req"]["coin"])
                if len(asked) > 3:
                    raise dom._Limited
            return net(url, body, timeout)
        with mock.patch.object(dom, "_fetch", limited):
            self.assertEqual(dom.build(sleep=lambda s: None), {"ok": False, "error": "no_data"})
        self.assertIn(LAST + DAY, dom._st.px["BTC"])
        self.assertFalse(dom._fresh(dom._st.px, LAST + DAY))
        net.calls.clear()
        res = self.run_build(net)
        self.assertIn("A30", net.asked())
        self.assertEqual(res["rows"][-1][0], LAST + DAY)
        self.assertEqual(len(res["coins"]), len(first["coins"]))
        self.assertTrue(dom._fresh(dom._st.px, LAST + DAY))

    def test_day_is_fresh_when_almost_every_coin_has_it(self):
        day0, day1 = T0 + 10 * DAY, T0 + 11 * DAY
        both = {day0: (1.0, 1.0), day1: (1.0, 1.0)}
        px = {f"C{i}": dict(both) for i in range(40)}
        # Снятая давно (нет и вчерашнего дня) в счёт не идёт.
        px["GONE"] = {T0: (1.0, 1.0)}
        self.assertTrue(dom._fresh(px, day1))
        # Без нового дня 2 из 40 (5 %) — ещё свежо, 3 из 40 — уже нет.
        for i in range(2):
            del px[f"C{i}"][day1]
        self.assertTrue(dom._fresh(px, day1))
        del px["C2"][day1]
        self.assertFalse(dom._fresh(px, day1))
        self.assertFalse(dom._fresh({}, day1))

    def test_coin_without_answer_keeps_old_prices(self):
        net = market(days=201)
        first = self.run_build(net)

        def broken(url, body, timeout):
            if body["type"] == "candleSnapshot" and body["req"]["coin"] == "A1":
                return None
            return net(url, body, timeout)
        self.now += DAY
        with mock.patch.object(dom, "_fetch", broken):
            again = dom.build(sleep=lambda s: None)
        self.assertEqual(again["rows"][-1][0], LAST + DAY)
        # A1 без нового дня — в корзину этого дня не попала, но не пропала из цен.
        self.assertEqual(len(again["coins"]), len(first["coins"]) - 1)
        self.assertIn(LAST, dom._st.px["A1"])

    def test_long_first_build_is_saved_on_the_way(self):
        saved = []
        real = dom._file_save
        with mock.patch.object(dom, "_file_save", lambda name, v: (saved.append((name, len(v))), real(name, v))):
            self.run_build(market())
        px = [n for name, n in saved if name == "dom_px.json"]
        # 44 монеты спрошено (PAXG из EXCLUDE — нет): запись после 25-й и в конце.
        self.assertEqual(px, [dom.SAVE_EVERY, 44])
        # Следующий день: промежуточная запись держит и ещё не спрошенные
        # монеты — остановка сервера посреди обновления их не теряет.
        saved.clear()
        self.now += DAY
        with mock.patch.object(dom, "_file_save", lambda name, v: (saved.append((name, len(v))), real(name, v))):
            self.run_build(market(days=201))
        self.assertEqual([n for name, n in saved if name == "dom_px.json"], [44, 44])

    def test_excluded_coins_are_neither_asked_nor_kept(self):
        # Золото, бывшие стейблкоины и индексы в расчёт не входят: ни запроса
        # (пауза PACE на каждый), ни свечей на диске — и из прежней копии тоже.
        asked = []
        net = market()

        def spy(url, body, timeout):
            if body.get("type") == "candleSnapshot":
                asked.append(body["req"]["coin"])
            return net(url, body, timeout)
        with open(os.path.join(self.tmp, "dom_px.json"), "w", encoding="utf-8") as f:
            json.dump({"at": NOW, "v": {"PAXG": {str(T0): [2000.0, 1e9]}, "USTC": {str(T0): [0.02, 1e9]}}}, f)
        self.assertNotIn("PAXG", dom._px_load())
        with mock.patch.object(dom, "_fetch", spy):
            dom.build(sleep=lambda s: None)
        self.assertNotIn("PAXG", asked)
        self.assertTrue(asked)
        self.assertFalse(dom.EXCLUDE & set(dom._st.px))
        self.assertFalse(dom.EXCLUDE & set(dom._px_load()))

    def test_pace_between_requests(self):
        slept = []
        with mock.patch.object(dom, "_fetch", market()):
            dom.build(sleep=slept.append)
        # 40 альтов и 4 своих (BTC, ETH, USDE, OLD без свечей); PAXG не спрашиваем.
        self.assertEqual(len(slept), 40 + 4 - 1)
        self.assertTrue(all(s == dom.PACE for s in slept))

    def test_429_once_waits_and_asks_again(self):
        # Лимит адреса общий с ботом: на 429 — пауза LIMIT_WAIT и повтор той же
        # монеты, а не следующая монета в лоб.
        net = market()
        hits = {"n": 0}

        def flaky(url, body, timeout):
            if body["type"] == "candleSnapshot" and body["req"]["coin"] == "A3" and hits["n"] < 2:
                hits["n"] += 1
                raise dom._Limited
            return net(url, body, timeout)
        slept = []
        with mock.patch.object(dom, "_fetch", flaky):
            got = dom.build(sleep=slept.append)
        self.assertTrue(got["ok"])
        self.assertEqual(slept.count(dom.LIMIT_WAIT), 2)
        self.assertEqual(net.asked().count("A3"), 1)
        self.assertEqual(dom._st.rest, 0.0)

    def test_429_that_never_ends_stops_the_pass_keeps_progress_and_rests(self):
        net = market()
        asked = []

        def limited(url, body, timeout):
            if body["type"] == "candleSnapshot":
                asked.append(body["req"]["coin"])
                if len(asked) > 10:
                    raise dom._Limited
            return net(url, body, timeout)
        with mock.patch.object(dom, "_fetch", limited):
            self.assertEqual(dom.build(sleep=lambda s: None), {"ok": False, "error": "no_data"})
        # Лимит не отпустил: монета спрошена 1 + LIMIT_TRIES раз, дальше обход не идёт.
        self.assertEqual(len(asked), 10 + 1 + dom.LIMIT_TRIES)
        # Полученное не потеряно — и в памяти, и на диске.
        self.assertEqual(len(dom._st.px), 10)
        self.assertEqual(len(dom._px_load()), 10)
        # Отдых — LIMIT_REST: новых сборок (и запросов) до конца паузы нет.
        with dom._lock:
            self.assertTrue(dom._resting())
        self.assertGreater(dom._st.rest - dom.time.monotonic(), dom.LIMIT_REST - 60)
        with mock.patch.object(dom.threading, "Thread") as th:
            dom.dom_data()
        th.assert_not_called()
        # Обычная пауза после сбоя (FAIL_WAIT) прошла, а отдых после 429 — ещё нет.
        later = dom.time.monotonic() + dom.FAIL_WAIT + 1
        with mock.patch.object(dom.time, "monotonic", lambda: later), dom._lock:
            self.assertTrue(dom._resting())
        with mock.patch.object(dom.time, "monotonic", lambda: later + dom.LIMIT_REST), dom._lock:
            self.assertFalse(dom._resting())

    def test_429_on_the_coin_list_is_a_rest_too(self):
        def limited(url, body, timeout):
            raise dom._Limited
        with mock.patch.object(dom, "_fetch", limited):
            self.assertEqual(dom.build(sleep=lambda s: None), {"ok": False, "error": "no_data"})
        self.assertGreater(dom._st.rest, dom.time.monotonic())

    def test_fetch_turns_429_into_limited_and_other_errors_into_none(self):
        for code in (429, 500, 403):
            err = dom.urllib.error.HTTPError(dom.INFO, code, "x", {}, None)  # type: ignore[arg-type]
            with mock.patch.object(dom._opener, "open", side_effect=err):
                if code == 429:
                    with self.assertRaises(dom._Limited):
                        dom._fetch(dom.INFO, {}, 5)
                else:
                    self.assertIsNone(dom._fetch(dom.INFO, {}, 5))

    def test_no_list_is_no_data_and_a_pause(self):
        with mock.patch.object(dom, "_fetch", lambda u, b, t: None):
            self.assertEqual(dom.build(sleep=lambda s: None), {"ok": False, "error": "no_data"})
        self.assertIsNotNone(dom._st.fail)


class DataTest(Base):
    def test_cold_start_says_building_and_builds_once_in_background(self):
        started = []
        with mock.patch.object(dom.threading, "Thread") as th:
            th.return_value.start.side_effect = lambda: started.append(1)
            self.assertEqual(dom.dom_data(), {"ok": False, "error": "building"})
            self.assertEqual(dom.dom_data(), {"ok": False, "error": "building"})
        self.assertEqual(len(started), 1)

    def test_cold_start_waits_for_a_quick_build(self):
        # Свечи на диске — пересчёт за секунды: человек сразу видит индекс, а не «собираем».
        res = {"ok": True, "rows": [], "tiers": [], "n": dom.TOP}
        calls = []

        def build(sleep=None):
            calls.append(1)
            time.sleep(0.05)
            with dom._lock:
                dom._st.hit = (time.monotonic(), res)
            return res
        with mock.patch.object(dom, "build", build):
            got = []
            ths = [threading.Thread(target=lambda: got.append(dom.dom_data())) for _ in range(4)]
            for t in ths:
                t.start()
            for t in ths:
                t.join()
        self.assertEqual(got, [res] * 4)
        # Все ждали одну и ту же сборку.
        self.assertEqual(calls, [1])

    def test_cold_start_waits_no_longer_than_wait(self):
        res = {"ok": True, "rows": [], "tiers": [], "n": dom.TOP}
        gate = threading.Event()

        def build(sleep=None):
            gate.wait(5)
            with dom._lock:
                dom._st.hit = (time.monotonic(), res)
            return res
        with mock.patch.object(dom, "build", build):
            t = time.monotonic()
            self.assertEqual(dom.dom_data(wait=0.05), {"ok": False, "error": "building"})
            self.assertLess(time.monotonic() - t, 1.0)
            gate.set()
            dom._st.job.join(5)
            self.assertIs(dom.dom_data(), res)
        self.assertFalse(dom._busy.is_set())

    def test_digest_waits_longer_than_a_person(self):
        with open(os.path.join(ROOT, "whale_api.py"), encoding="utf-8") as f:
            api = f.read()
        self.assertIn("dom_data(wait=DG_COLD_WAIT)", api)
        self.assertIn("mcap_data(wait=DG_COLD_WAIT)", api)

    def test_fresh_answer_from_cache_and_disk_copy_after_restart(self):
        res = self.run_build(market())
        self.assertIs(dom.dom_data(), res)
        dom._st = dom._State()
        dom.set_cache_dir(self.tmp)
        with mock.patch.object(dom.threading, "Thread"):
            got = dom.dom_data()
        self.assertEqual(got["rows"], res["rows"])

    def test_old_disk_copy_is_still_served_while_a_fresh_one_builds(self):
        res = self.run_build(market())
        dom._st = dom._State()
        dom.set_cache_dir(self.tmp)
        # Сервер простоял месяц: копия старая, но люди видят её, а не «собираем».
        self.now += 30 * DAY
        with mock.patch.object(dom.threading, "Thread") as th:
            got = dom.dom_data()
        self.assertEqual(got["rows"], res["rows"])
        th.return_value.start.assert_called_once()
        # И свечи с диска тоже берутся: дописываются с последнего дня, а не заново.
        self.assertIn("BTC", dom._px_load())

    def test_copy_of_the_old_method_is_not_served(self):
        with open(os.path.join(self.tmp, "dom.json"), "w", encoding="utf-8") as f:
            json.dump({"at": NOW, "v": {"ok": True, "rows": [[T0, 50, 100, 0.03, 30_000]], "coins": [], "n": 50}}, f)
        with mock.patch.object(dom.threading, "Thread"):
            self.assertEqual(dom.dom_data(), {"ok": False, "error": "building"})

    def test_failed_build_rests(self):
        dom._st.fail = time.monotonic()
        with mock.patch.object(dom.threading, "Thread") as th:
            self.assertEqual(dom.dom_data(), {"ok": False, "error": "no_data"})
        th.assert_not_called()


# ── Защита ──────────────────────────────────────────────────────────────────

class SecurityTest(Base):
    def test_only_hyperliquid_over_https(self):
        # Заглушка сети — с настоящим ответом (пустая MagicMock крутила бы
        # чтение по кускам до срока и копила вызовы в памяти).
        with mock.patch.object(dom._opener, "open", return_value=Resp(b"[1]")) as op:
            for url in ("https://api.hyperliquid.xyz.evil.com/info", "http://api.hyperliquid.xyz/info",
                        "https://user:pw@api.hyperliquid.xyz/info", "file:///etc/passwd", "https://169.254.169.254/"):
                self.assertIsNone(dom._fetch(url, {}, 5), url)
            op.assert_not_called()

    def test_body_limit_and_network_errors(self):
        with mock.patch.object(dom._opener, "open", return_value=Resp(b"x" * (dom.BODY_MAX + 1))):
            self.assertIsNone(dom._fetch(dom.INFO, {}, 5))
        with mock.patch.object(dom._opener, "open", return_value=Resp(b"x" * dom.BODY_MAX)):
            self.assertEqual(len(dom._fetch(dom.INFO, {}, 5) or b""), dom.BODY_MAX)
        with mock.patch.object(dom._opener, "open", side_effect=OSError("down")):
            self.assertIsNone(dom._fetch(dom.INFO, {}, 5))

    def test_disk_copy_is_read_once_not_on_every_request(self):
        # Первая сборка идёт минуты; без годной копии каждый запрос читал бы
        # и разбирал файл заново — лёгкий способ нагрузить сервер.
        with open(os.path.join(self.tmp, "dom.json"), "w", encoding="utf-8") as f:
            f.write('{"at": 1, "v": {"ok": true, "rows": []}}')  # прежний формат, без tiers
        with mock.patch.object(dom, "_file_load", wraps=dom._file_load) as load, \
                mock.patch.object(dom.threading, "Thread"):
            for _ in range(5):
                self.assertFalse(dom.dom_data()["ok"])
        self.assertEqual(load.call_count, 1)

    def test_slow_drip_is_cut_by_the_deadline(self):
        # Таймаут сокета — на каждый кусок: источник, цедящий по байту, держал
        # бы сборку часами. Весь ответ — не дольше timeout.
        clock = iter(range(0, 10_000, 2))
        with mock.patch.object(dom._opener, "open", return_value=Resp(b"[1]" * 100, step=1)), \
                mock.patch.object(dom.time, "monotonic", lambda: next(clock)):
            self.assertIsNone(dom._fetch(dom.INFO, {}, 5))
        with mock.patch.object(dom._opener, "open", return_value=Resp(b"[1]", step=1)):
            self.assertEqual(dom._fetch(dom.INFO, {}, 5), b"[1]")

    def test_hostile_json(self):
        for raw in (b"[" * 100_000, b'{"v": NaN}', b"[1e999]", b"[1" + b"0" * 400 + b"]", b"\xff\xfe", b""):
            self.assertIsNone(dom._parse(raw), raw[:20])

    def test_hostile_answers_are_no_data_not_a_crash(self):
        for meta in ([], {}, [1, 2], {"universe": "x"}, {"universe": [{"name": "<b>"}, 5]},
                     {"universe": [{"name": "A" * 50}]}, {"universe": [{"name": "BTC"}] * (dom.COINS_MAX + 1)}):
            with mock.patch.object(dom, "_fetch", lambda u, b, t, m=meta: json.dumps(m).encode()):
                self.assertFalse(dom.build(sleep=lambda s: None)["ok"], str(meta)[:60])

    def test_bad_candles_are_skipped(self):
        today = NOW // DAY * DAY
        rows = [{"t": T0 * 1000, "c": "100", "v": "2"}, {"t": T0 * 1000 + 5, "c": "100", "v": "1"},
                {"t": (T0 + DAY) * 1000, "c": "-1", "v": "1"}, {"t": (T0 + 2 * DAY) * 1000, "c": "1e300", "v": "1"},
                {"t": (T0 + 3 * DAY) * 1000, "c": "abc", "v": "1"}, "x", None,
                {"t": (T0 + 4 * DAY) * 1000, "c": "100", "v": "-1"}, {"t": (T0 + 5 * DAY) * 1000, "c": "100", "v": "1e20"},
                {"t": (T0 + 6 * DAY) * 1000, "c": "100"},
                {"t": 1_000_000 * 1000, "c": "5", "v": "1"}, {"t": today * 1000, "c": "5", "v": "1"},
                {"t": (today + 30 * DAY) * 1000, "c": "5", "v": "1"}]
        with mock.patch.object(dom, "_fetch", lambda u, b, t: json.dumps(rows).encode()):
            # Нет оборота — ноль (так Hyperliquid отдаёт дни до торгов); идущий день — мимо.
            self.assertEqual(dom._candles("BTC", 0), {T0: (100.0, 200.0), T0 + 6 * DAY: (100.0, 0.0)})

    def test_poisoned_price_copy_is_filtered(self):
        def put(v):
            with open(os.path.join(self.tmp, "dom_px.json"), "w", encoding="utf-8") as f:
                json.dump({"at": NOW, "v": v}, f)
        put({"BTC": {str(T0): [100, 5], "x": [5, 1], str(T0 + 5): [1, 1], str(T0 + DAY): [-3, 1],
                     str(T0 + 2 * DAY): [3, -1], str(T0 + 3 * DAY): 7, str(T0 + 4 * DAY): [1, 2, 3]},
             "<script>": {str(T0): [1, 1]}, "ETH": "nope"})
        self.assertEqual(dom._px_load(), {"BTC": {T0: (100.0, 5.0)}})
        # Дни до цен Hyperliquid, идущий и из будущего — мимо.
        put({"BTC": {"0": [5, 1], str(T0): [100, 5], str(NOW // DAY * DAY): [7, 1], str(NOW // DAY * DAY + 10 * DAY): [7, 1]}})
        self.assertEqual(dom._px_load(), {"BTC": {T0: (100.0, 5.0)}})
        for body in ("[1, 2]", '{"at": "x", "v": {}}', '{"at": 1, "v": {"BTC": {}}}', "garbage"):
            with open(os.path.join(self.tmp, "dom_px.json"), "w", encoding="utf-8") as f:
                f.write(body)
            self.assertEqual(dom._px_load(), {}, body)

    def test_coin_names_reach_the_answer_only_if_plain(self):
        net = market()
        net.uni["<img src=x>"] = False
        net.px["<img src=x>"] = flat(200, 1, 1.05, 1e12)
        res = self.run_build(net)
        self.assertFalse([c for c in res["coins"] if not dom.COIN.fullmatch(c[0])])
        self.assertNotIn("<img src=x>", net.asked())


class LogTest(unittest.TestCase):
    def test_log_is_printable_and_short(self):
        buf = io.StringIO()
        with mock.patch("sys.stderr", buf):
            dom._log("a\x1b[31mb\nc" + "x" * 1000)
        out = buf.getvalue()
        self.assertNotIn("\x1b", out)
        self.assertNotIn("b\nc", out)
        self.assertLess(len(out), 320)


class TlsTest(unittest.TestCase):
    """Hyperliquid: TLS не старше 1.2 при любых настройках системы (как wt_halving)."""

    def test_tls_minimum_does_not_depend_on_the_system(self):
        # На Debian 13 системный минимум — MINIMUM_SUPPORTED.
        def loose():
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            ctx.minimum_version = ssl.TLSVersion.MINIMUM_SUPPORTED
            return ctx
        with mock.patch.object(dom.ssl, "create_default_context", loose):
            self.assertEqual(dom._tls().minimum_version, ssl.TLSVersion.TLSv1_2)
        https = [h for h in dom._opener.handlers if isinstance(h, dom.urllib.request.HTTPSHandler)]
        self.assertEqual(len(https), 1)
        self.assertGreaterEqual(https[0]._context.minimum_version, ssl.TLSVersion.TLSv1_2)
        self.assertEqual(https[0]._context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(https[0]._context.check_hostname)



# ── Ревизия 27.12.2026: причина сбоя — в журнал, все пути — под тестом ─────

class ReviewTest(Base):
    def setUp(self):
        super().setUp()
        self.logs: list[str] = []
        p = mock.patch.object(dom, "_log", self.logs.append)
        p.start()
        self.addCleanup(p.stop)

    def test_failed_request_says_why_in_the_log(self):
        # Раньше — молча: по «нет данных» было не понять, что чинить.
        err = dom.urllib.error.HTTPError(dom.INFO, 500, "x", {}, None)  # type: ignore[arg-type]
        with mock.patch.object(dom._opener, "open", side_effect=err):
            self.assertIsNone(dom._fetch(dom.INFO, {}, 5))
        self.assertEqual(self.logs[-1], "Hyperliquid: HTTP 500")
        with mock.patch.object(dom._opener, "open", side_effect=OSError("сеть упала")):
            self.assertIsNone(dom._fetch(dom.INFO, {}, 5))
        self.assertEqual(self.logs[-1], "Hyperliquid: OSError: сеть упала")
        with mock.patch.object(dom._opener, "open", return_value=Resp(b"x" * (dom.BODY_MAX + 1))):
            self.assertIsNone(dom._fetch(dom.INFO, {}, 5))
        self.assertEqual(self.logs[-1], f"Hyperliquid: ответ больше {dom.BODY_MAX} байт")
        clock = iter(range(0, 10_000, 2))
        with mock.patch.object(dom._opener, "open", return_value=Resp(b"[1]" * 100, step=1)), \
                mock.patch.object(dom.time, "monotonic", lambda: next(clock)):
            self.assertIsNone(dom._fetch(dom.INFO, {}, 5))
        self.assertEqual(self.logs[-1], "Hyperliquid: не уложился в 5 с")

    def test_build_without_coin_list_or_bitcoin_says_why(self):
        with mock.patch.object(dom, "_fetch", lambda u, b, t: None):
            self.assertFalse(dom.build(sleep=lambda s: None)["ok"])
        self.assertIn("Hyperliquid: нет списка монет (или в нём нет BTC)", self.logs)
        self.logs.clear()
        dom._st = dom._State()
        dom.set_cache_dir(self.tmp)
        # Список есть, а цен биткоина за WINDOW дней нет — считать нечего.
        net = Net({"BTC": False, "A0": False}, {"BTC": flat(10, 30_000), "A0": flat(10, 1)})
        self.assertFalse(self.run_build(net)["ok"])
        self.assertTrue(any(m.startswith("расчёт: нет цен биткоина") for m in self.logs), self.logs)

    def test_shared_budget_says_no_like_a_429(self):
        # Общий бюджет Hyperliquid сервера (автоторговля — первой): «нельзя» —
        # как 429, в сеть запрос не уходит.
        with mock.patch.object(dom, "HL_TAKE", lambda body: False), \
                mock.patch.object(dom._opener, "open", side_effect=AssertionError("в сеть")), \
                self.assertRaises(dom._Limited):
            dom._fetch(dom.INFO, {"type": "meta"}, 5)
        with mock.patch.object(dom, "HL_TAKE", lambda body: True), \
                mock.patch.object(dom._opener, "open", return_value=Resp(b"[1]")):
            self.assertEqual(dom._fetch(dom.INFO, {"type": "meta"}, 5), b"[1]")

    def test_redirect_and_broken_url_go_nowhere(self):
        self.assertIsNone(dom._NoRedirect().redirect_request(None, None, 302, "x", {}, "https://evil.example/"))
        self.assertFalse(dom._allowed("https://[api.hyperliquid.xyz/info"))

    def test_failed_disk_write_is_logged_and_leaves_no_temp_file(self):
        blocker = os.path.join(self.tmp, "file")
        with open(blocker, "w", encoding="utf-8") as f:
            f.write("x")
        dom.set_cache_dir(os.path.join(blocker, "sub"))
        dom._file_save("dom.json", {"ok": True})
        self.assertTrue(self.logs and self.logs[-1].startswith("копия на диске:"), self.logs)
        dom.set_cache_dir(self.tmp)
        dom._file_save("dom.json", {"bad": {1}})
        self.assertIn("TypeError", self.logs[-1])
        self.assertEqual(sorted(os.listdir(self.tmp)), ["file"])

    def test_btc_closes_from_memory_and_from_disk(self):
        # Запасная цена «Страха и жадности»: без сети, из памяти или с диска.
        dom._st.px = {"BTC": {T0: (30_000.0, 1e9), T0 + DAY: (31_000.0, 1e9)}, "ETH": {T0: (2000.0, 1.0)}}
        self.assertEqual(dom.btc_closes(), {T0: 30_000.0, T0 + DAY: 31_000.0})
        dom._px_save(dom._st.px)
        dom._st = dom._State()
        dom.set_cache_dir(self.tmp)
        self.assertEqual(dom.btc_closes(), {T0: 30_000.0, T0 + DAY: 31_000.0})
        self.assertIn("BTC", dom._st.px)  # с диска — один раз, дальше из памяти
        dom._st = dom._State()
        dom.set_cache_dir(None)
        self.assertEqual(dom.btc_closes(), {})
        # Пока копия читалась с диска, сборка уже положила свежие свечи —
        # они не затираются старой копией.
        fresh = {"BTC": {T0: (40_000.0, 1e9)}}

        def race():
            dom._st.px = fresh
            return {"BTC": {T0: (1.0, 1.0)}}
        with mock.patch.object(dom, "_px_load", race):
            dom.btc_closes()
        self.assertIs(dom._st.px, fresh)

    def test_crash_in_background_build_is_logged_and_rests(self):
        dom._busy.set()
        with mock.patch.object(dom, "build", side_effect=ZeroDivisionError("x")):
            dom._bg()
        self.assertEqual(self.logs[-1], "сборка: ZeroDivisionError: x")
        self.assertIsNotNone(dom._st.fail)
        self.assertFalse(dom._busy.is_set())

    def test_thread_start_failure_does_not_stick(self):
        with mock.patch.object(dom.threading.Thread, "start", side_effect=RuntimeError("no threads")):
            self.assertEqual(dom.dom_data(wait=0), {"ok": False, "error": "no_data"})
        self.assertFalse(dom._busy.is_set())
        self.assertEqual(self.logs[-1], "фон не запущен: no threads")

if __name__ == "__main__":
    unittest.main()
