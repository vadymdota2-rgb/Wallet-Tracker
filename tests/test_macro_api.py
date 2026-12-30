"""Макро-глобус (wt_macro.py): npm test.

Сеть подменена (_fetch): каждый набор ОЭСР отвечает тем, что задал тест, —
поэтому проверяются и сборка, и сбои каждого набора по отдельности. Часы —
тоже подменены: «сейчас» — macro_fake.NOW (10.01.2027).
"""
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))
import macro_fake as fake  # noqa: E402

import wt_macro as mac  # noqa: E402 — модуль лежит в корне репозитория

JAN_2027 = 2027 * 12


class Base(unittest.TestCase):
    def setUp(self):
        mac._st = mac._State()
        mac._busy.clear()
        self.err = io.StringIO()
        for p in (mock.patch.object(mac, "_now", lambda: fake.NOW), mock.patch("sys.stderr", self.err)):
            p.start()
            self.addCleanup(p.stop)

    def build(self, net=None):
        net = net or fake.Net()
        with mock.patch.object(mac, "_fetch", net.fetch):
            return mac.build()


class RuleTest(Base):
    """Правило владельца 29.12.2026: доля хорошего (без изменений — половина)
    ≥ 2/3 — зелёный, ≤ 1/3 — красный, между — жёлтый, меньше трёх — серый."""

    def test_color_thresholds(self):
        every = {k: 1 for k in mac.IND}
        self.assertEqual(mac.color(every), "g")
        self.assertEqual(mac.color({k: -1 for k in mac.IND}), "r")
        self.assertEqual(mac.color({k: 0 for k in mac.IND}), "y")      # всё стоит на месте — не красный
        # Правило 30.12.2026: голосуют блоки, а не показатели. Настроения
        # (два опроса) — один голос: два «плохо» в настроениях не перевешивают.
        self.assertEqual(mac.color({"gdp": 1, "cli": 1, "une": 1, "bci": -1, "cci": -1}), "g")   # (1 + 1 + 0) / 3
        self.assertEqual(mac.color({"gdp": -1, "cli": -1, "une": -1, "bci": 1, "cci": 1}), "r")
        # Внутри блока — поровну: рост (+1 и -1) — половина.
        self.assertEqual(mac.color({"gdp": 1, "cli": -1, "une": 1, "cpi": 1}), "g")             # (½ + 1 + 1) / 3 = 5/6
        self.assertEqual(mac.color({"gdp": 1, "cli": -1, "une": -1, "cpi": 1}), "y")            # (½ + 0 + 1) / 3 = ½
        # Ровно 2/3 и ровно 1/3 — уже зелёный и красный.
        self.assertEqual(mac.color({"gdp": 1, "une": 1, "cpi": -1}), "g")
        self.assertEqual(mac.color({"gdp": 1, "une": -1, "cpi": -1}), "r")
        self.assertEqual(mac.color({"gdp": 1, "une": 1, "cpi": -1, "bci": -1}), "y")              # 2/4
        self.assertEqual(mac.color({"gdp": 1, "une": 1, "cpi": 0, "bci": -1}), "y")               # 2.5/4
        self.assertEqual(mac.color({"gdp": 1, "une": 1, "cpi": 1, "bci": -1}), "g")               # 3/4
        self.assertEqual(mac.color({"gdp": 0, "une": -1, "cpi": -1, "bci": 1, "cci": 0}), "r")   # (½ + 0 + 0 + ¾) / 4 = 5/16
        # Блоков меньше трёх — серый, сколько бы ни было показателей.
        self.assertEqual(mac.color({"gdp": 1, "cli": 1, "bci": 1, "cci": 1}), "n")
        self.assertEqual(mac.color({"cpi": 1, "gdp": 1}), "n")
        self.assertEqual(mac.color({}), "n")
        self.assertEqual(set(mac.PILLARS), {"growth", "labor", "prices", "mood"})
        self.assertEqual(sorted(i for m in mac.PILLARS.values() for i in m), sorted(mac.IND))

    def test_phase_by_the_oecd_clock(self):
        ind = {"v": 101.0, "p": 100.5}
        self.assertEqual(mac.phase(ind), "up")
        self.assertEqual(mac.phase({"v": 100.5, "p": 101.0}), "slow")
        self.assertEqual(mac.phase({"v": 99.0, "p": 99.5}), "down")
        self.assertEqual(mac.phase({"v": 99.5, "p": 99.0}), "rec")
        self.assertEqual(mac.phase({"v": 100.0, "p": 99.9}), "up")       # ровно норма — уже выше
        self.assertEqual(mac.phase({"v": 100.0, "p": 100.1}), "slow")
        self.assertIsNone(mac.phase({"v": 101.0, "p": 101.0}))           # не сдвинулся — фазы нет
        self.assertIsNone(mac.phase({"v": 100.1, "p": 100.10000000001}))
        self.assertIsNone(mac.phase(None))

    def test_direction_by_indicator(self):
        self.assertEqual(mac.direction("cpi", 2.5, 3.0), 1)       # инфляция ниже — хорошо
        self.assertEqual(mac.direction("une", 5.0, 4.5), -1)      # безработица выше — плохо
        self.assertEqual(mac.direction("gdp", 2.0, 1.5), 1)
        self.assertEqual(mac.direction("cli", 99.0, 100.0), -1)
        self.assertEqual(mac.direction("bci", 100.09, 100.0), 0)  # меньше EPS — без изменений
        self.assertEqual(mac.direction("cci", 100.1, 100.0), 1)   # EPS — уже тренд
        self.assertEqual(mac.direction("cpi", 3.1, 3.0), -1)

    def test_periods(self):
        self.assertEqual(mac.month_of("2026-11"), (2026 * 12 + 10, "M"))
        self.assertEqual(mac.month_of("2026-Q3"), (2026 * 12 + 8, "Q"))
        self.assertEqual(mac.month_of("2026-Q1"), (2026 * 12 + 2, "Q"))
        for bad in ("2026-13", "2026-00", "2026-Q5", "2026-Q0", "26-11", "2026-11-01", "", "2026-1"):
            self.assertIsNone(mac.month_of(bad), bad)
        self.assertEqual(mac.period_of(2026 * 12 + 10, "M"), "2026-11")
        self.assertEqual(mac.period_of(2026 * 12 + 8, "Q"), "2026-Q3")
        self.assertEqual(mac.period_of(2026 * 12 + 0, "M"), "2026-01")
        self.assertEqual(mac._since(fake.NOW), "2025-10")

    def test_trend_freshness_and_lag(self):
        nov = 2026 * 12 + 10
        ser = {nov: 3.0, nov - 3: 3.5, nov - 1: 9.9}
        self.assertEqual(mac.trend(ser, "M", JAN_2027), {"v": 3.0, "p": 3.5, "at": "2026-11", "pat": "2026-08"})
        # Пропуск: трёх месяцев назад нет — берём ближайшее раньше (не дальше LAG_MAX).
        self.assertEqual(mac.trend({nov: 3.0, nov - 5: 4.0}, "M", JAN_2027)["pat"], "2026-06")
        self.assertIsNone(mac.trend({nov: 3.0, nov - 7: 4.0}, "M", JAN_2027))
        self.assertIsNone(mac.trend({nov: 3.0, nov - 2: 4.0}, "M", JAN_2027))
        # Свежесть: месячный — не старше FRESH_M, квартальный — FRESH_Q.
        aug = 2026 * 12 + 7
        self.assertIsNotNone(mac.trend({aug: 1.0, aug - 3: 2.0}, "M", JAN_2027))
        self.assertIsNone(mac.trend({aug - 1: 1.0, aug - 4: 2.0}, "M", JAN_2027))
        q2 = 2026 * 12 + 5  # июнь — конец второго квартала
        self.assertEqual(mac.trend({q2: 1.0, q2 - 3: 2.0}, "Q", JAN_2027)["at"], "2026-Q2")
        self.assertIsNone(mac.trend({q2 - 3: 1.0, q2 - 6: 2.0}, "Q", JAN_2027))
        self.assertIsNone(mac.trend({}, "M", JAN_2027))
        self.assertEqual(mac.trend({nov: 3.14159, nov - 3: 2.71828}, "M", JAN_2027)["v"], 3.14)


class ParseTest(Base):
    def test_csv_takes_only_known_rows(self):
        got = mac.parse_csv(fake.PAGES["DF_CLI"], mac.SOURCES["stes"][1])
        self.assertIn(("USA", "cli", "M"), got)
        self.assertNotIn(("OECD", "cli", "M"), got)
        self.assertFalse([k for k in got if k[0] == "XXX"])
        # Мусорные строки USA (период 2026-13, NaN, пусто, 1e9, чужой показатель) — мимо.
        self.assertEqual(len(got[("USA", "cli", "M")]), len(fake.MONTHS))
        self.assertAlmostEqual(got[("USA", "cli", "M")][2026 * 12 + 10], 100.0 + 0.1 * (len(fake.MONTHS) - 1))
        cpi = mac.parse_csv(fake.PAGES["DF_PRICES_ALL"], mac.SOURCES["cpi"][1])
        self.assertIn(("AUS", "cpi", "Q"), cpi)
        self.assertNotIn(2026 * 12 + 10 + 99, cpi[("USA", "cpi", "M")])
        self.assertEqual(len(cpi[("USA", "cpi", "M")]), len(fake.MONTHS))  # inf — мимо
        une = mac.parse_csv(fake.PAGES["DF_IALFS_UNE_M"], mac.SOURCES["une"][1])
        self.assertEqual(len(une[("USA", "une", "M")]), len(fake.MONTHS))  # -5 % — мимо

    def test_csv_junk_is_empty(self):
        for raw in (None, b"", b"\xff\xfe", b"a,b\n1,2\n", b'REF_AREA,TIME_PERIOD,OBS_VALUE\n"USA,2026-11,1\n'):
            self.assertEqual(mac.parse_csv(raw, lambda r: "cli"), {}, raw)
        self.assertEqual(mac.parse_csv(fake.PAGES["DF_CLI"], lambda r: None), {})

    def test_stes_measures(self):
        pick = mac.SOURCES["stes"][1]
        self.assertEqual([pick({"MEASURE": m}) for m in ("LI", "BCICP", "CCICP", "XX", "")], ["cli", "bci", "cci", None, None])
        self.assertIsNone(pick({}))


class BuildTest(Base):
    def test_colors_by_the_owner_rule(self):
        r = self.build()
        self.assertEqual((r["ok"], r["at"]), (True, fake.NOW))
        c = r["countries"]
        self.assertEqual({k: c[k]["c"] for k in ("USA", "DEU", "JPN", "AUS", "FRA", "ARG")},
                         {"USA": "g", "DEU": "r", "JPN": "y", "AUS": "g", "FRA": "g", "ARG": "n"})
        # Фаза цикла — только у стран, где опережающий индикатор сдвинулся.
        self.assertEqual({k: c[k].get("ph") for k in ("USA", "DEU", "GBR", "ITA", "AUS", "ARG")},
                         {"USA": "up", "DEU": "down", "GBR": "slow", "ITA": "rec", "AUS": None, "ARG": None})
        # Всё без изменений — жёлтый, а не красный.
        self.assertEqual(c["CAN"]["c"], "y")
        self.assertNotIn("ph", c["CAN"])
        # Нет у ОЭСР — нет и страны (приложение покажет «нет данных»).
        self.assertNotIn("NZL", c)
        self.assertEqual(set(c), set(fake.PROFILE) | set(fake.FILLER))

    def test_indicators_and_fallbacks(self):
        c = self.build()["countries"]
        usa = c["USA"]["i"]
        self.assertEqual(set(usa), {"cpi", "une", "gdp", "cli", "bci", "cci"})
        self.assertEqual((usa["cpi"]["at"], usa["cpi"]["pat"], usa["cpi"]["d"]), ("2026-11", "2026-08", 1))
        self.assertEqual((usa["gdp"]["at"], usa["gdp"]["pat"]), ("2026-Q3", "2026-Q2"))
        self.assertEqual(usa["cci"]["d"], 0)
        # Нет месячной инфляции — квартальная; старая — не считается.
        self.assertEqual(c["AUS"]["i"]["cpi"]["at"], "2026-Q3")
        self.assertNotIn("cpi", c["FRA"]["i"])
        self.assertNotIn("cpi", c["JPN"]["i"])
        for country in c.values():
            for ind in country["i"].values():
                self.assertEqual(set(ind), {"v", "p", "at", "pat", "d"})

    def test_monthly_cpi_wins_over_quarterly(self):
        rows = fake.line("USA", "Q", "", fake.QUARTERS, 9.0, 1.0)
        page = fake.PAGES["DF_PRICES_ALL"] + b"".join(fake.csv_bytes(rows).split(b"\n", 1)[1:])
        c = self.build(fake.Net({"DF_PRICES_ALL": page}))["countries"]
        self.assertEqual(c["USA"]["i"]["cpi"]["at"], "2026-11")

    def test_sources_asked_once_per_ttl(self):
        net = fake.Net()
        self.build(net)
        self.assertEqual(len(net.urls), len(mac.SOURCES))
        for u in net.urls:
            self.assertTrue(u.startswith(mac.BASE) and u.endswith("?startPeriod=2025-10&format=csv"), u)
        self.build(net)
        self.assertEqual(len(net.urls), len(mac.SOURCES))

    def test_silent_source_keeps_its_last_series(self):
        self.build()
        real = time.monotonic
        with mock.patch.object(mac.time, "monotonic", lambda: real() + mac.SRC_TTL + 1):
            r = self.build(fake.Net({"DF_CLI": None, "DF_QNA": b"junk"}))
        self.assertIn("cli", r["countries"]["USA"]["i"])
        self.assertIn("gdp", r["countries"]["USA"]["i"])
        self.assertIn("stes: рядов нет (0) — прошлые, снова через 30 мин", self.err.getvalue())
        due = mac._st.src["stes"][0]
        self.assertLess(due - real(), mac.SRC_TTL + 1 + mac.RETRY + 1)
        self.assertGreater(due - real(), mac.SRC_TTL + mac.RETRY - 5)

    def test_too_few_series_is_a_failure(self):
        few = fake.csv_bytes(fake.line("USA", "M", "", fake.MONTHS, 5.0, 0.1))
        r = self.build(fake.Net({"DF_IALFS_UNE_M": few}))
        self.assertNotIn("une", r["countries"]["USA"]["i"])
        self.assertIn("une: рядов нет (1)", self.err.getvalue())

    def test_nothing_from_anyone_is_no_country(self):
        r = self.build(fake.Net({k: None for k in fake.PAGES}))
        self.assertEqual(r, {"ok": True, "at": fake.NOW, "countries": {}})


class CacheTest(Base):
    def setUp(self):
        super().setUp()
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        mac.set_cache_dir(self.dir)
        self.addCleanup(mac.set_cache_dir, None)

    def test_series_survive_a_restart(self):
        self.build()
        with open(os.path.join(self.dir, mac.SAVED), encoding="utf-8") as f:
            saved = json.load(f)
        self.assertEqual(set(saved), set(mac.SOURCES))
        mac._st = mac._State(dir=self.dir)
        r = self.build(fake.Net({k: None for k in fake.PAGES}))
        self.assertEqual(r["countries"]["USA"]["c"], "g")
        # Копия взята, но ОЭСР спросили сразу (копия могла устареть).
        self.assertTrue(all(v[0] > 0 for v in mac._st.src.values()))

    def test_spoiled_copy_is_ignored(self):
        path = os.path.join(self.dir, mac.SAVED)
        good = {"USA|cli|M": {"24322": 100.0}}
        for spoiled in ({"stes": {"USA|cli|M": {"24322": 1e9}}}, {"stes": {"XXX|cli|M": {"24322": 100.0}}},
                        {"stes": {"USA|zzz|M": {"24322": 100.0}}}, {"stes": {"USA|cli|W": {"24322": 100.0}}},
                        {"stes": {"USA|cli": {"24322": 100.0}}}, {"stes": {"USA|cli|M": {"x": 100.0}}},
                        {"stes": {"USA|cli|M": {"24322": "100"}}}, {"stes": {"USA|cli|M": {"24322": True}}},
                        {"stes": {"USA|cli|M": {}}}, {"stes": {"USA|cli|M": [1]}}, {"stes": {}}, {"stes": [good]},
                        {"stes": {"USA|cli|M": {"1234567": 100.0}}}, [good]):
            with open(path, "w", encoding="utf-8") as f:
                json.dump(spoiled, f)
            mac._st = mac._State(dir=self.dir)
            mac._load()
            self.assertEqual(mac._st.src, {}, spoiled)
        for body in ("{bad", "NaN", '{"stes": {"USA|cli|M": {"24322": NaN}}}'):
            with open(path, "w", encoding="utf-8") as f:
                f.write(body)
            mac._st = mac._State(dir=self.dir)
            mac._load()
            self.assertEqual(mac._st.src, {}, body)
        os.remove(path)
        mac._st = mac._State(dir=self.dir)
        mac._load()
        self.assertTrue(mac._st.loaded)

    def test_good_copy_is_taken_but_asked_again(self):
        with open(os.path.join(self.dir, mac.SAVED), "w", encoding="utf-8") as f:
            json.dump({"stes": {"USA|cli|M": {"24322": 100.0, "24319": 99}}, "zzz": {"USA|cli|M": {"1": 1}}}, f)
        mac._st = mac._State(dir=self.dir)
        mac._load()
        self.assertEqual(mac._st.src, {"stes": (float("-inf"), {("USA", "cli", "M"): {24322: 100.0, 24319: 99.0}})})
        mac._load()  # второй раз не читает
        self.assertEqual(len(mac._st.src), 1)

    def test_fresh_source_beats_the_copy(self):
        mac._st = mac._State(dir=self.dir)
        mac._st.src["stes"] = (time.monotonic() + 100, {("USA", "cli", "M"): {1: 100.0}})
        with open(os.path.join(self.dir, mac.SAVED), "w", encoding="utf-8") as f:
            json.dump({"stes": {"USA|cli|M": {"24322": 101.0}}}, f)
        mac._load()
        self.assertEqual(mac._st.src["stes"][1], {("USA", "cli", "M"): {1: 100.0}})

    def test_unwritable_copy_is_logged_not_fatal(self):
        mac._st = mac._State(dir=os.path.join(self.dir, "nope", "deeper"), loaded=True)
        self.build()
        self.assertIn("копия рядов: FileNotFoundError", self.err.getvalue())
        self.assertFalse(os.listdir(self.dir))

    def test_no_dir_no_copy(self):
        mac._st = mac._State()
        self.build()
        self.assertTrue(mac._st.loaded)
        mac._save()


class DataTest(Base):
    def test_cold_start_waits_then_serves_from_memory(self):
        net = fake.Net()
        with mock.patch.object(mac, "_fetch", net.fetch):
            r = mac.data()
            self.assertTrue(r["ok"])
            n = len(net.urls)
            self.assertIs(mac.data(), r)
            self.assertIsNone(mac._st.job)
            self.assertEqual(len(net.urls), n)

    def test_stale_reply_now_fresh_one_in_the_background(self):
        old = {"ok": True, "at": 1, "countries": {"USA": {}}}
        mac._st.hit = (time.monotonic() - mac.TTL - 1, old)
        gate = threading.Event()
        calls = []

        def slow():
            calls.append(1)
            gate.wait(5)
            return {"ok": True, "at": 2, "countries": {"USA": {}}}
        with mock.patch.object(mac, "build", slow):
            self.assertIs(mac.data(), old)
            job = mac._st.job
            self.assertIs(mac.data(), old)
            self.assertIs(mac._st.job, job)
            gate.set()
            job.join(5)
        self.assertEqual(mac.data()["at"], 2)
        self.assertEqual(len(calls), 1)

    def test_empty_build_keeps_the_old_reply(self):
        old = {"ok": True, "at": 1, "countries": {"USA": {}}}
        mac._st.hit = (time.monotonic() - mac.TTL - 1, old)
        with mock.patch.object(mac, "build", lambda: {"ok": True, "at": 2, "countries": {}}):
            mac.data()
            mac._st.job and mac._st.job.join(5)
        self.assertIs(mac._st.hit[1], old)
        self.assertIn("сборка: ни одной страны — прошлый ответ", self.err.getvalue())

    def test_failed_build_keeps_the_old_reply(self):
        old = {"ok": True, "at": 1, "countries": {"USA": {}}}
        mac._st.hit = (time.monotonic() - mac.TTL - 1, old)

        def boom():
            raise RuntimeError("сломалось")
        with mock.patch.object(mac, "build", boom):
            mac.data()
            mac._st.job and mac._st.job.join(5)
        self.assertIs(mac._st.hit[1], old)
        self.assertIn("сборка: RuntimeError: сломалось", self.err.getvalue())
        self.assertFalse(mac._busy.is_set())

    def test_nothing_yet_is_no_data(self):
        with mock.patch.object(mac, "build", lambda: {"ok": True, "at": 2, "countries": {}}):
            self.assertEqual(mac.data(), {"ok": False, "error": "no_data"})

    def test_cold_start_does_not_wait_forever(self):
        gate = threading.Event()
        with mock.patch.object(mac, "build", lambda: gate.wait(5) and {"ok": True, "at": 3, "countries": {"USA": {}}}):
            self.assertEqual(mac.data(wait=0.05), {"ok": False, "error": "no_data"})
            gate.set()
            mac._st.job and mac._st.job.join(5)


class FixtureTest(Base):
    def test_fixture_is_what_the_server_builds(self):
        # Образец для тестов приложения (tests/fixtures/macro.json) — ответ
        # самого сервера на выдуманных наборах; разошёлся — пересобрать.
        with open(os.path.join(ROOT, "tests", "fixtures", "macro.json"), encoding="utf-8") as f:
            saved = json.load(f)
        self.assertEqual(saved.pop("now"), fake.NOW)
        self.assertEqual(self.build(), saved)


if __name__ == "__main__":
    unittest.main()
