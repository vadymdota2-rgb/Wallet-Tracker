"""Календарь событий (wt_calendar.py): npm test.

Сеть подменена (_fetch): каждый источник отвечает тем, что задал тест, —
поэтому проверяются и сборка, и сбои каждого источника по отдельности.
Часы — тоже подменены: «сейчас» — calendar_fake.NOW (10.01.2027, 12:00 UTC).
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
import calendar_fake as fake  # noqa: E402

import wt_calendar as cal  # noqa: E402 — модуль лежит в корне репозитория

ts = fake.ts
DAY = fake.DAY


def at(items, k, **kw):
    return [e for e in items if e["k"] == k and all(e.get(a) == b for a, b in kw.items())]


class Base(unittest.TestCase):
    def setUp(self):
        cal._st = cal._State()
        cal._busy.clear()
        self.err = io.StringIO()
        for p in (mock.patch.object(cal, "_now", lambda: fake.NOW), mock.patch("sys.stderr", self.err),
                  mock.patch.dict(os.environ, {cal.UA_ENV: "wallet-tracker-test contact@example.com"})):
            p.start()
            self.addCleanup(p.stop)

    def build(self, net=None):
        net = net or fake.Net()
        with mock.patch.object(cal, "_fetch", net.fetch):
            return cal.build()


class ParseTest(Base):
    """Разбор расписаний: время — UTC с учётом летнего времени города."""

    def test_bls_picks_four_releases_in_new_york_time(self):
        evs = cal.parse_bls(fake.BLS.decode())
        got = [(e["m"], e["t"], e["imp"], e["src"], e["cc"]) for e in evs]
        self.assertIn(("nfp", ts(2027, 1, 8, 13, 30), "high", "BLS", "USD"), got)     # 8:30 зимой = 13:30 UTC
        self.assertIn(("jolts", ts(2027, 1, 5, 15), "high", "BLS", "USD"), got)       # 10:00 = 15:00 UTC
        self.assertEqual(sorted({e["m"] for e in evs}), ["cpi", "jolts", "nfp", "ppi"])
        self.assertEqual(len(evs), 6)  # «Real Earnings» — не берём
        # Летом сдвиг — 4 часа.
        summer = cal.parse_bls(fake.bls_ics([("Consumer Price Index", "20270714T083000")]).decode())
        self.assertEqual(summer[0]["t"], ts(2027, 7, 14, 12, 30))

    def test_bls_skips_broken_rows(self):
        bad = fake.bls_ics([("Consumer Price Index", "2027-07-14"), ("Consumer Price Index", "20270231T083000")])
        self.assertEqual(cal.parse_bls(bad.decode()), [])
        self.assertEqual(cal.parse_bls(""), [])

    def test_bea_takes_utc_and_only_known_releases(self):
        evs = cal.parse_bea(json.loads(fake.BEA))
        self.assertEqual(sorted({e["m"] for e in evs}), ["gdp", "pce", "trade"])
        self.assertIn(ts(2027, 1, 28, 13, 30), [e["t"] for e in evs if e["m"] == "gdp"])
        self.assertEqual(next(e["imp"] for e in evs if e["m"] == "trade"), "mid")
        for junk in (None, [], "x", {"Gross Domestic Product": "x"}, {"Gross Domestic Product": {"release_dates": "x"}},
                     {"Gross Domestic Product": {"release_dates": [5, "2027-01-28", "2027-01-28T13:30:00-05:00",
                                                                   "2027-02-30T13:30:00+00:00"]}}):
            self.assertEqual(cal.parse_bea(junk), [], junk)

    def test_census_reads_the_hidden_cell(self):
        evs = cal.parse_census(fake.CENSUS.decode())
        got = {(e["m"], e["t"]) for e in evs}
        self.assertEqual(got, {("retail", ts(2027, 1, 15, 13, 30)), ("durable", ts(2027, 1, 27, 15)),
                               ("housing", ts(2027, 1, 20, 13, 30)), ("housing", ts(2027, 1, 26, 15))})
        self.assertEqual({e["imp"] for e in evs if e["m"] == "retail"}, {"high"})
        self.assertEqual(cal.parse_census(fake.census_html([("Advance Monthly Sales for Retail and Food Services", "202702301000")]).decode()), [])

    def test_ecb_decision_on_day_two_at_1415_frankfurt(self):
        evs = cal.parse_ecb(fake.ECB.decode())
        self.assertEqual([e["t"] for e in evs], [ts(2027, 2, 4, 13, 15), ts(2027, 3, 18, 13, 15)])
        self.assertEqual({(e["cc"], e["m"], e["src"], e["imp"]) for e in evs}, {("EUR", "rate", "ECB", "high")})
        odd = fake.ecb_html([("25/02/2027", "Governing Council: non-monetary policy meeting (Day 2), followed by press conference")])
        self.assertEqual(cal.parse_ecb(odd.decode()), [])
        summer = cal.parse_ecb(fake.ecb_html([("29/04/2027", "monetary policy meeting (Day 2), followed by press conference")]).decode())
        self.assertEqual(summer[0]["t"], ts(2027, 4, 29, 12, 15))
        self.assertEqual(cal.parse_ecb(fake.ecb_html([("31/02/2027", "monetary policy meeting (Day 2)")]).decode()), [])

    def test_boj_last_day_as_a_day_event(self):
        evs = cal.parse_boj(fake.BOJ.decode())
        self.assertEqual([e["t"] for e in evs], [ts(2027, 1, 22, 3), ts(2027, 3, 18, 3), ts(2027, 5, 1, 3)])
        self.assertTrue(all(e["day"] is True and e["cc"] == "JPY" for e in evs))
        self.assertEqual(cal.parse_boj(fake.boj_html([(2027, ["To be announced", "Feb. 30 (Mon.)"])]).decode()), [])

    def test_boc_announcements_in_toronto_time(self):
        evs = cal.parse_boc(fake.BOC.decode())
        self.assertEqual([e["t"] for e in evs], [ts(2027, 1, 27, 14, 45), ts(2027, 3, 3, 14, 45), ts(2027, 4, 28, 13, 45)])
        self.assertEqual({(e["cc"], e["m"], e["src"], e["imp"]) for e in evs}, {("CAD", "rate", "BOC", "mid")})
        bad = fake.boc_html([("Smarch 3, 2027", "Interest Rate Announcement", "09:45"),
                             ("March 3, 2027", "Interest Rate Announcement", "29:45"),
                             ("February 30, 2027", "Interest Rate Announcement", "09:45")])
        self.assertEqual(cal.parse_boc(bad.decode()), [])
        self.assertEqual(cal.parse_boc("<article><span class='media-date'>March 3, 2027</span>"), [])

    def test_rba_second_day_at_1430_sydney(self):
        evs = cal.parse_rba(fake.RBA.decode())
        # Лето в Сиднее (UTC+11) и осень (UTC+10); заседание через границу месяцев — последний день.
        self.assertEqual([e["t"] for e in evs], [ts(2027, 2, 9, 3, 30), ts(2027, 3, 23, 3, 30), ts(2027, 5, 1, 4, 30),
                                                 ts(2028, 2, 8, 3, 30), ts(2028, 3, 28, 3, 30)])
        self.assertEqual({(e["cc"], e["m"], e["src"], e["imp"]) for e in evs}, {("AUD", "rate", "RBA", "mid")})
        self.assertEqual(cal.parse_rba(fake.rba_html([(2027, [("Feb", "31 February"), ("Mar", "9 Smarch")])]).decode()), [])

    def test_snb_press_release_in_zurich_time(self):
        evs = cal.parse_snb(fake.SNB.decode())
        self.assertEqual([e["t"] for e in evs], [ts(2027, 2, 11, 8, 30), ts(2027, 3, 18, 8, 30)])
        self.assertEqual({(e["cc"], e["m"], e["src"], e["imp"]) for e in evs}, {("CHF", "rate", "SNB", "mid")})
        summer = cal.parse_snb(fake.snb_html([("24.06.2027", "09:30", "Monetary policy assessment of 24 June 2027 (press release)")]).decode())
        self.assertEqual(summer[0]["t"], ts(2027, 6, 24, 7, 30))
        bad = fake.snb_html([("31.02.2027", "09:30", "Monetary policy assessment of 31 February 2027 (press release)"),
                             ("18.03.2027", "09:30", "Monetary policy assessment of 18 March 2027 (introductory remarks)")])
        self.assertEqual(cal.parse_snb(bad.decode()), [])

    def test_fed_decisions_skip_notation_votes_and_cross_months(self):
        got = cal.fed_decisions(fake.FED.decode())
        self.assertEqual(got, [ts(2026, 12, 9, 19), ts(2027, 1, 27, 19), ts(2027, 3, 17, 18), ts(2027, 5, 1, 18),
                               ts(2027, 6, 9, 18)])
        self.assertEqual(cal.fed_decisions(fake.fed_html([(2027, [("Smarch", "1-2"), ("January", "31-32")])]).decode()), [])
        self.assertEqual(cal.fed_decisions("<h4><a id=\"1\">soon"), [])

    def test_fed_fallback_matches_the_fed_site(self):
        self.assertEqual(cal.fed_fallback()[0], ts(2027, 1, 27, 19))
        self.assertEqual(cal.fed_fallback()[-1], ts(2027, 11, 17, 19))
        self.assertEqual(len(cal.fed_fallback()), 8)

    def test_minutes_three_weeks_after_the_decision(self):
        m = cal.minutes([ts(2027, 1, 27, 19), ts(2027, 3, 17, 18)])
        self.assertEqual([e["t"] for e in m], [ts(2027, 2, 17, 19), ts(2027, 4, 7, 18)])
        self.assertEqual({(e["m"], e["src"], e["imp"]) for e in m}, {("minutes", "FED", "high")})
        # Решение зимой, протокол — уже летом: час по Нью-Йорку тот же, UTC — другой.
        self.assertEqual(cal.minutes([ts(2027, 3, 3, 19)])[0]["t"], ts(2027, 3, 24, 18))

    def test_claims_on_thursday_and_wednesday_before_a_holiday(self):
        def days(y, mo, d, n):
            lo = ts(y, mo, d)
            return [time.strftime("%Y-%m-%d %H:%M", time.gmtime(e["t"])) for e in cal.claims(lo, lo + n * DAY)]
        self.assertEqual(days(2027, 1, 3, 14), ["2027-01-07 13:30", "2027-01-14 13:30"])
        self.assertEqual(days(2027, 11, 21, 7), ["2027-11-24 13:30"])          # День благодарения
        self.assertEqual(days(2025, 12, 21, 7), ["2025-12-24 13:30"])          # Рождество в четверг
        self.assertEqual(days(2024, 6, 30, 7), ["2024-07-03 12:30"])           # 4 июля в четверг
        self.assertEqual(days(2026, 12, 20, 7), ["2026-12-24 13:30"])          # Рождество в пятницу — четверг
        self.assertEqual(days(2026, 1, 1, 0), [])                              # 1 января 2026 — четверг, а окно — ни дня
        self.assertEqual(cal._holidays(2026), {(1, 1), (6, 19), (7, 4), (11, 11), (12, 25), (11, 26)})
        self.assertEqual({(e["m"], e["src"], e["imp"]) for e in cal.claims(fake.NOW, fake.NOW + 30 * DAY)},
                         {("claims", "DOL", "mid")})

    def test_local_time_of_a_date_that_does_not_exist(self):
        self.assertIsNone(cal._local(2027, 2, 30, 12, 0, cal.NY))
        self.assertIsNone(cal._local(99999, 1, 1, 0, 0, cal.NY))


class BuildTest(Base):
    def test_one_feed_in_order(self):
        r = self.build()
        self.assertEqual((r["ok"], r["at"]), (True, fake.NOW))
        items = r["items"]
        self.assertEqual([e["t"] for e in items], sorted(e["t"] for e in items))
        lo, hi = fake.NOW // DAY * DAY - 7 * DAY, fake.NOW + 45 * DAY
        self.assertTrue(all(lo <= e["t"] <= hi for e in items))
        # Только макро и только то, на что есть разрешение (решения владельца
        # 29.12.2026): данные ведомств и решения центробанков.
        self.assertEqual({e["k"] for e in items}, {"macro", "fomc"})
        self.assertEqual({e["src"] for e in at(items, "macro")},
                         {"FED", "BLS", "BEA", "CENSUS", "DOL", "ECB", "BOJ", "BOC", "RBA", "SNB"})
        self.assertEqual({e["cc"] for e in at(items, "macro")}, {"USD", "EUR", "JPY", "CAD", "AUD", "CHF"})
        self.assertEqual(sorted({e["m"] for e in at(items, "macro")}),
                         ["claims", "cpi", "durable", "gdp", "housing", "jolts", "minutes", "nfp", "pce", "ppi", "rate", "retail", "trade"])
        # Дубль торгового баланса у BEA — одно событие.
        self.assertEqual(len(at(items, "macro", m="trade", t=ts(2027, 1, 7, 13, 30))), 1)
        # Решения центробанков: ФРС, ЕЦБ, Банк Японии, Канады, Австралии, Швейцарии.
        self.assertEqual(len(at(items, "fomc")), 1)
        self.assertEqual({e["src"] for e in at(items, "macro", m="rate")}, {"ECB", "BOJ", "BOC", "RBA", "SNB"})
        # Названия — наши, ни слова источника.
        for e in at(items, "macro"):
            self.assertEqual(e["title"], cal.MACRO_NAMES[e["m"]])
        # Ни одного поля сверх договора с приложением.
        for e in items:
            self.assertTrue(cal._ev_ok(e), e)

    def test_sources_asked_once_per_schedule_ttl(self):
        net = fake.Net()
        self.build(net)
        first = len(net.urls)
        self.build(net)
        # Второй раз — никого: расписания живут SCHED_TTL.
        self.assertEqual(len(net.urls), first)
        self.assertEqual(first, len(cal.SOURCES))
        self.assertEqual(sorted(cal.SOURCES), ["bea", "bls", "boc", "boj", "census", "ecb", "fed", "rba", "snb"])

    def test_silent_agency_keeps_its_last_schedule(self):
        self.build()
        real = time.monotonic
        with mock.patch.object(cal.time, "monotonic", lambda: real() + cal.SCHED_TTL + 1):
            r = self.build(fake.Net({"www.bls.gov": None, "apps.bea.gov": b"{}"}))
        self.assertTrue(at(r["items"], "macro", src="BLS"))
        self.assertTrue(at(r["items"], "macro", src="BEA"))
        self.assertIn("bls: расписания нет (0 событий) — прошлое, снова через 15 мин", self.err.getvalue())
        due = cal._st.sched["bls"][0]
        self.assertLess(due - real(), cal.SCHED_TTL + 1 + cal.RETRY + 1)
        self.assertGreater(due - real(), cal.SCHED_TTL + cal.RETRY - 5)

    def test_too_few_events_is_a_failure(self):
        r = self.build(fake.Net({"www.ecb.europa.eu": fake.ecb_html([("04/02/2027", "monetary policy meeting (Day 2)")])}))
        self.assertFalse(at(r["items"], "macro", src="ECB"))
        self.assertIn("ecb: расписания нет (1 событий)", self.err.getvalue())
        # РБА: одна строка таблицы — не та страница (их восемь в году).
        cal._st = cal._State()
        r = self.build(fake.Net({"www.rba.gov.au": fake.rba_html([(2027, [("February", "8&ndash;9 February")])])}))
        self.assertFalse(at(r["items"], "macro", src="RBA"))
        self.assertIn("rba: расписания нет (1 событий)", self.err.getvalue())

    def test_fed_fallback_when_the_fed_is_silent(self):
        r = self.build(fake.Net({"www.federalreserve.gov": None}))
        self.assertEqual([e["t"] for e in at(r["items"], "fomc")], [ts(2027, 1, 27, 19)])
        self.assertEqual([e["t"] for e in at(r["items"], "macro", m="minutes")], [ts(2027, 2, 17, 19)])

    def test_nothing_from_anyone_still_a_calendar(self):
        r = self.build(fake.Net({k: None for k in fake.PAGES}))
        self.assertTrue(r["ok"])
        self.assertEqual({e["k"] for e in r["items"]}, {"fomc", "macro"})
        self.assertEqual({e["m"] for e in at(r["items"], "macro")}, {"claims", "minutes"})


class CacheTest(Base):
    def setUp(self):
        super().setUp()
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        cal.set_cache_dir(self.dir)
        self.addCleanup(cal.set_cache_dir, None)

    def test_schedules_survive_a_restart(self):
        self.build()
        path = os.path.join(self.dir, cal.SAVED)
        with open(path, encoding="utf-8") as f:
            saved = json.load(f)
        self.assertEqual(set(saved), set(cal.SOURCES))
        cal._st = cal._State(dir=self.dir)
        r = self.build(fake.Net({k: None for k in fake.PAGES}))
        self.assertTrue(at(r["items"], "macro", src="BLS"))
        self.assertTrue(at(r["items"], "macro", src="ECB"))
        self.assertEqual([e["t"] for e in at(r["items"], "fomc")], [ts(2027, 1, 27, 19)])

    def test_spoiled_copy_is_ignored(self):
        path = os.path.join(self.dir, cal.SAVED)
        good = {"k": "macro", "t": ts(2027, 1, 13, 13, 30), "cc": "USD", "m": "cpi", "title": cal.MACRO_NAMES["cpi"],
                "imp": "high", "src": "BLS"}
        spoiled = {
            "bls": [good, dict(good, title="<b>evil</b>")], "bea": [dict(good, src="X")], "census": [dict(good, t="1")],
            "ecb": [dict(good, extra=1)], "boj": [dict(good, cc="RUB")], "boe": [dict(good, cc="GBP", src="BOE")],
            "fed": [{"k": "fomc", "t": ts(2027, 1, 27, 19), "imp": "mid"}],
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(spoiled, f)
        cal._st = cal._State(dir=self.dir)
        cal._load()
        self.assertEqual(cal._st.sched, {})
        for body in ("[]", "{bad", "NaN"):
            with open(path, "w", encoding="utf-8") as f:
                f.write(body)
            cal._st = cal._State(dir=self.dir)
            cal._load()
            self.assertEqual(cal._st.sched, {})
        os.remove(path)
        cal._st = cal._State(dir=self.dir)
        cal._load()
        self.assertTrue(cal._st.loaded)

    def test_good_copy_is_taken_but_asked_again(self):
        path = os.path.join(self.dir, cal.SAVED)
        good = {"k": "macro", "t": ts(2027, 1, 22, 3), "cc": "JPY", "m": "rate", "title": cal.MACRO_NAMES["rate"],
                "imp": "high", "src": "BOJ", "day": True}
        with open(path, "w", encoding="utf-8") as f:
            # Копия прежней версии: Банк Англии в ней был — теперь не берётся.
            boe = dict(good, cc="GBP", src="BOE", t=ts(2027, 2, 4, 12))
            boe.pop("day")
            json.dump({"boj": [good], "boe": [boe], "fed": [{"k": "fomc", "t": ts(2027, 1, 27, 19), "imp": "high"}]}, f)
        cal._st = cal._State(dir=self.dir)
        cal._load()
        self.assertEqual(cal._st.sched["boj"][1], [good])
        self.assertEqual(sorted(cal._st.sched), ["boj", "fed"])
        self.assertEqual(cal._st.sched["boj"][0], float("-inf"))

    def test_unwritable_copy_is_logged_not_fatal(self):
        cal._st = cal._State(dir=os.path.join(self.dir, "nope", "deeper"), loaded=True)
        self.build()
        self.assertIn("копия расписаний: FileNotFoundError", self.err.getvalue())
        self.assertFalse(os.listdir(self.dir))

    def test_no_dir_no_copy(self):
        cal._st = cal._State()
        self.build()
        self.assertTrue(cal._st.loaded)
        cal._save()


class DataTest(Base):
    def test_cold_start_waits_then_serves_from_memory(self):
        net = fake.Net()
        with mock.patch.object(cal, "_fetch", net.fetch):
            r = cal.data()
            self.assertTrue(r["ok"])
            n = len(net.urls)
            self.assertIs(cal.data(), r)
            # Свежий ответ — без новой сборки: ни потока, ни запросов.
            self.assertIsNone(cal._st.job)
            self.assertEqual(len(net.urls), n)

    def test_stale_reply_now_fresh_one_in_the_background(self):
        old = {"ok": True, "at": 1, "items": []}
        cal._st.hit = (time.monotonic() - cal.TTL - 1, old)
        gate = threading.Event()

        calls = []

        def slow():
            calls.append(1)
            gate.wait(5)
            return {"ok": True, "at": 2, "items": []}
        with mock.patch.object(cal, "build", slow):
            self.assertIs(cal.data(), old)
            job = cal._st.job
            self.assertIs(cal.data(), old)  # второй поток не запускается
            self.assertIs(cal._st.job, job)
            gate.set()
            job.join(5)
        self.assertEqual(cal.data()["at"], 2)
        self.assertEqual(len(calls), 1)

    def test_failed_build_keeps_the_old_reply(self):
        old = {"ok": True, "at": 1, "items": []}
        cal._st.hit = (time.monotonic() - cal.TTL - 1, old)

        def boom():
            raise RuntimeError("сломалось")
        with mock.patch.object(cal, "build", boom):
            cal.data()
            cal._st.job and cal._st.job.join(5)
        self.assertIs(cal._st.hit[1], old)
        self.assertIn("сборка: RuntimeError: сломалось", self.err.getvalue())
        self.assertFalse(cal._busy.is_set())

    def test_nothing_yet_is_no_data(self):
        def boom():
            raise RuntimeError("x")
        with mock.patch.object(cal, "build", boom):
            self.assertEqual(cal.data(), {"ok": False, "error": "no_data"})

    def test_cold_start_does_not_wait_forever(self):
        gate = threading.Event()
        with mock.patch.object(cal, "build", lambda: gate.wait(5) and {"ok": True, "at": 3, "items": []}):
            self.assertEqual(cal.data(wait=0.05), {"ok": False, "error": "no_data"})
            gate.set()
            cal._st.job and cal._st.job.join(5)


class UaTest(Base):
    def test_bls_needs_a_contact_and_it_never_reaches_the_log(self):
        seen = []

        class Resp:
            def __init__(self):
                self.left = [b"BEGIN:VCALENDAR", b""]

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read1(self, n):
                return self.left.pop(0)

        def opener(req, timeout):
            seen.append((req.full_url, req.get_header("User-agent")))
            return Resp()
        with mock.patch.object(cal._opener, "open", opener):
            self.assertEqual(cal._fetch(cal.BLS_URL, 1000), b"BEGIN:VCALENDAR")
            self.assertEqual(seen[-1][1], "wallet-tracker-test contact@example.com")
            cal._fetch(cal.ECB_URL, 1000)
            self.assertEqual(seen[-1][1], cal.UA)
            with mock.patch.dict(os.environ, {cal.UA_ENV: ""}):
                self.assertIsNone(cal._fetch(cal.BLS_URL, 1000))
            with mock.patch.dict(os.environ, {cal.UA_ENV: "bad\nheader"}):
                self.assertIsNone(cal._fetch(cal.BLS_URL, 1000))
        self.assertEqual(len(seen), 2)
        self.assertIn("www.bls.gov: нет WT_SEC_UA", self.err.getvalue())
        self.assertNotIn("contact@example.com", self.err.getvalue())


class FixtureTest(Base):
    def test_fixture_is_what_the_server_builds(self):
        # Образец для тестов приложения (tests/fixtures/calendar.json) — ответ
        # самого сервера на выдуманных источниках; разошёлся — пересобрать.
        with open(os.path.join(ROOT, "tests", "fixtures", "calendar.json"), encoding="utf-8") as f:
            saved = json.load(f)
        self.assertEqual(saved.pop("now"), fake.NOW)
        self.assertEqual(self.build(), saved)


if __name__ == "__main__":
    unittest.main()
