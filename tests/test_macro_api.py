"""Макро-глобус (wt_macro.py): npm test.

Сеть подменена (_fetch): каждый набор ОЭСР отвечает тем, что задал тест, —
поэтому проверяются и сборка, и сбои каждого набора по отдельности. Часы —
тоже подменены: «сейчас» — macro_fake.NOW (10.01.2027).
"""
import gc
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import tracemalloc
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
    """Правило владельца 30.12.2026 «своя модель»: у показателя — уровень
    относительно нормы страны и движение против её обычных колебаний; блоки
    поровну; индекс 0–100; от 60 — зелёный, до 40 — красный."""

    def test_spread_is_robust(self):
        self.assertAlmostEqual(mac.spread([1.0, 2.0, 3.0, 4.0, 100.0]), 1.4826)   # выброс 100 не раздувает
        self.assertEqual(mac.spread([5.0, 5.0, 5.0]), 0.0)
        self.assertAlmostEqual(mac.spread([4.0, 5.0, 6.0] * 10), 1.4826)

    def test_gain_is_toward_better(self):
        self.assertEqual(mac.gain("cpi", 2.5, 3.0), 0.5)     # инфляция к цели — лучше
        self.assertEqual(mac.gain("cpi", 1.5, 2.0), -0.5)    # ниже цели и падает — хуже
        self.assertEqual(mac.gain("cpi", 1.0, 3.5), 0.5)     # 1.5 от цели → 1.0 от цели
        self.assertEqual(mac.gain("une", 4.0, 4.5), 0.5)
        self.assertEqual(mac.gain("une", 4.5, 4.0), -0.5)
        self.assertEqual(mac.gain("gdp", 2.0, 1.5), 0.5)
        self.assertEqual(mac.gain("ip", -1.0, 1.0), -2.0)
        self.assertEqual(mac.gain("cli", 100.5, 100.0), 0.5)

    def test_level_against_the_norm(self):
        # Инфляция — от цели 2 %: на цели +1, на 1.5 п. п. в любую сторону — 0, на 3 и дальше — -1.
        self.assertEqual(mac.level("cpi", 2.0, []), (1.0, 2.0))
        self.assertEqual(mac.level("cpi", 3.5, []), (0.0, 2.0))
        self.assertEqual(mac.level("cpi", 0.5, []), (0.0, 2.0))
        self.assertEqual(mac.level("cpi", 5.0, []), (-1.0, 2.0))
        self.assertEqual(mac.level("cpi", 40.0, []), (-1.0, 2.0))
        # Ревизия методики 31.12.2026: цель — своя у центрального банка страны.
        self.assertEqual(mac.level("cpi", 4.0, [], 4.0), (1.0, 4.0))          # Индия на своей цели — норма
        self.assertAlmostEqual(mac.level("cpi", 6.1, [], 4.0)[0], 1 - 2 * 2.1 / 3)
        self.assertEqual(mac.gain("cpi", 4.5, 5.0, 4.0), 0.5)
        self.assertEqual(mac.gain("cpi", 3.5, 4.0, 4.0), -0.5)                 # ниже своей цели — не лучше
        self.assertLessEqual(set(mac.CPI_TARGETS), mac.COUNTRIES)
        self.assertTrue(all(0 < t <= 10 for t in mac.CPI_TARGETS.values()))
        self.assertEqual((mac.CPI_TARGETS["IND"], mac.CPI_TARGETS["BRA"], mac.CPI_TARGETS["TUR"]), (4.0, 3.0, 5.0))
        self.assertNotIn("USA", mac.CPI_TARGETS)                                # 2 % — общая цель
        # Опережающий индикатор — от 100, ±2 пункта — ±1.
        self.assertEqual(mac.level("cli", 101.0, []), (0.5, 100.0))
        self.assertEqual(mac.level("cli", 97.0, []), (-1.0, 100.0))
        self.assertEqual(mac.level("cli", 104.0, []), (1.0, 100.0))
        # Остальные — от медианы своей истории в двух обычных разбросах.
        hist = [4.0, 5.0, 6.0] * 10
        lv, norm = mac.level("une", 4.0, hist)
        self.assertEqual(norm, 5.0)
        self.assertAlmostEqual(lv, 1 / (2 * 1.4826))                      # безработица ниже нормы — хорошо
        self.assertAlmostEqual(mac.level("gdp", 4.0, hist)[0], -1 / (2 * 1.4826))
        self.assertEqual(mac.level("une", 1.0, hist)[0], 1.0)             # дальше двух разбросов — не растёт
        # Разброс не меньше SCALE_FLOOR: ровная история — не деление на ноль.
        self.assertAlmostEqual(mac.level("une", 5.3, [5.0] * 30)[0], -0.5)
        self.assertAlmostEqual(mac.level("ip", 2.0, [1.0] * 30)[0], 0.5)
        # Истории меньше NORM_MIN — нормы не знаем.
        self.assertIsNone(mac.level("une", 4.0, [5.0] * (mac.NORM_MIN - 1)))
        self.assertIsNotNone(mac.level("une", 4.0, [5.0] * mac.NORM_MIN))

    def test_level_of_a_series_without_seasonal_adjustment(self):
        # Ревизия 31.12.2026: у ряда МОТ без сезонной поправки норма — своя у
        # квартала. I квартал каждый год на 1 п. п. выше остальных: 6 % в I
        # квартале — норма, а не «хуже нормы».
        q1 = {y * 12 + q * 3 + 2: (6.0 if q == 0 else 5.0) for y in range(2017, 2027) for q in range(4)}
        last = 2026 * 12 + 2
        self.assertEqual(mac.seasonal_level("une", q1, last), (0.0, 6.0))
        # Без учёта сезона тот же квартал выглядел бы хуже нормы.
        self.assertLess(mac.level("une", 6.0, list(q1.values()))[0], -0.5)
        # Лучше своей сезонной нормы на 0.5 при разбросе (минимум 0.3) — +0.83.
        better = {**q1, last: 5.5}
        lv = mac.seasonal_level("une", better, last)
        self.assertAlmostEqual(lv[0], 0.5 / (2 * mac.SCALE_FLOOR["une"]))
        self.assertEqual(lv[1], 6.0)
        # Этого квартала в истории меньше SEASON_MIN лет — нормы нет.
        short = {m: v for m, v in q1.items() if m % 12 != 2 or m >= 2024 * 12}
        self.assertIsNone(mac.seasonal_level("une", short, last))
        self.assertEqual(mac.SEASON_MIN, 4)
        four = {m: v for m, v in q1.items() if m % 12 != 2 or m >= 2023 * 12}
        self.assertEqual(mac.seasonal_level("une", four, last), (0.0, 6.0))
        # Месяцы с короткой историей не мешают остальным (их просто нет в норме).
        odd = {**q1, 2026 * 12 + 3: 9.0}
        self.assertEqual(mac.seasonal_level("une", odd, last), (0.0, 6.0))
        # Всего точек меньше NORM_MIN — нормы нет (как у обычных рядов).
        self.assertIsNone(mac.seasonal_level("une", {m: v for m, v in q1.items() if m >= 2022 * 12}, last))

    def test_move_against_usual_swings(self):
        ser = {m: 5.0 for m in range(30)}
        ser[29] = 4.9
        # Обычные колебания — ноль, значит не меньше MOVE_FLOOR (0.1 у безработицы).
        self.assertAlmostEqual(mac.move("une", ser, 29, 26), 0.5)
        self.assertAlmostEqual(mac.move("une", ser, 26, 29), -0.5)
        # Ряд раз в три месяца: обычные изменения — ±0.2 (и одно +0.6 — последнее).
        diffs = [0.2, -0.2] * 15 + [0.6]
        saw = {0: 1.0}
        for k, d in enumerate(diffs, 1):
            saw[3 * k] = saw[3 * k - 3] + d
        # Медиана изменений 0.2, отклонения от неё: 16 × 0.4 и 15 × 0 → обычное — 0.4 × 1.4826.
        self.assertAlmostEqual(mac.move("gdp", saw, 93, 90), 0.6 / (2 * 0.4 * 1.4826))
        # Короткая история — только MOVE_FLOOR.
        short = {0: 1.0, 3: 1.3}
        self.assertAlmostEqual(mac.move("gdp", short, 3, 0), 0.5)
        self.assertEqual(mac.move("gdp", {0: 1.0, 3: 9.0}, 3, 0), 1.0)
        # Изменений меньше NORM_MIN — их разброс (здесь 2 × 1.4826) не берём, только MOVE_FLOOR.
        few = {0: 1.0, 3: 3.0, 6: 1.0, 9: 3.0, 12: 1.0}
        self.assertEqual(mac.move("gdp", few, 9, 6), 1.0)
        # Шаг lag (у МОТ — год): обычные изменения — тоже за год. Сезонная
        # «горка» за три месяца велика, за год — ноль: улучшение на 0.05 за год —
        # заметно (0.25), а за три месяца сезонный спад выглядел бы ростом.
        hill = [0, 1, 2, 3, 4, 5, 6, 5, 4, 3, 2, 1]
        season = {m: 5.0 + 0.5 * hill[m % 12] for m in range(48)}
        season[47] -= 0.05
        self.assertAlmostEqual(mac.move("une", season, 47, 35, lag=12), 0.25)
        self.assertAlmostEqual(mac.move("une", season, 47, 35, lag=3), 0.0169, places=4)
        self.assertAlmostEqual(mac.move("une", season, 47, 44, lag=3), 0.5227, places=4)
        self.assertEqual(mac.YOY_LAG, 12)
        self.assertEqual(mac.YOY_SOURCES, {"ilo"})

    def test_direction_needs_more_than_noise(self):
        self.assertEqual(mac.direction(mac.MOVE_SIGN), 1)
        self.assertEqual(mac.direction(0.24), 0)
        self.assertEqual(mac.direction(-mac.MOVE_SIGN), -1)
        self.assertEqual(mac.direction(-0.24), 0)
        self.assertEqual(mac.direction(1.0), 1)

    def test_index_by_pillars(self):
        inds = {"gdp": {"l": 1.0, "m": 1.0}, "cli": {"l": -1.0, "m": 0.0}, "une": {"l": 0.5, "m": 0.5}}
        # Рост: (1 + -0.5) / 2 = 0.25; занятость 0.5; цен нет → (0.25 + 0.5) / 2 = 0.375.
        self.assertEqual(mac._index(inds, ("l", "m")), 69)         # 68.75
        self.assertEqual(mac._index(inds, ("l",)), 63)             # (0 + 0.5) / 2 → 62.5 — половина вверх
        self.assertEqual(mac._index({"une": {"l": -0.25}, "cpi": {"l": 0.0}}, ("l",)), 44)   # 43.75
        self.assertEqual(mac._index(inds, ("m",)), 75)             # (0.5 + 0.5) / 2
        # Нет уровня — только движение.
        self.assertEqual(mac._index({"une": {"m": -1.0}, "cpi": {"m": -1.0, "l": -1.0}}, ("l", "m")), 0)
        self.assertEqual(mac._index({"une": {"m": 1.0}, "cpi": {"m": 1.0, "l": 1.0}}, ("l", "m")), 100)
        # Уровней меньше чем у двух блоков — «сейчас» нет.
        self.assertIsNone(mac._index({"une": {"m": 1.0}, "cpi": {"m": 1.0, "l": 1.0}}, ("l",)))
        # Один блок, сколько бы ни было показателей, — индекса нет.
        self.assertIsNone(mac._index({"gdp": {"l": 1, "m": 1}, "ip": {"l": 1, "m": 1}, "cli": {"l": 1, "m": 1}}, ("l", "m")))
        self.assertIsNone(mac._index({}, ("l", "m")))
        self.assertEqual(set(mac.PILLARS), {"growth", "labor", "prices"})
        self.assertEqual(sorted(i for m in mac.PILLARS.values() for i in m), sorted(mac.IND))

    def test_color_by_index(self):
        self.assertEqual([mac.color(x) for x in (100, 60, 59, 41, 40, 0)], ["g", "g", "y", "y", "r", "r"])
        self.assertEqual(mac.color(None), "n")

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

    def test_periods(self):
        self.assertEqual(mac.month_of("2026-11"), (2026 * 12 + 10, "M"))
        self.assertEqual(mac.month_of("2026-Q3"), (2026 * 12 + 8, "Q"))
        self.assertEqual(mac.month_of("2026-Q1"), (2026 * 12 + 2, "Q"))
        for bad in ("2026-13", "2026-00", "2026-Q5", "2026-Q0", "26-11", "2026-11-01", "", "2026-1", "2026M11"):
            self.assertIsNone(mac.month_of(bad), bad)
        self.assertEqual(mac.period_of(2026 * 12 + 10, "M"), "2026-11")
        self.assertEqual(mac.period_of(2026 * 12 + 8, "Q"), "2026-Q3")
        self.assertEqual(mac.period_of(2026 * 12 + 0, "M"), "2026-01")
        self.assertEqual(mac._since(fake.NOW, 3), "2026-10")
        self.assertEqual(mac._since(fake.NOW, mac.HISTORY_M), "2017-01")
        self.assertEqual(mac._since(fake.NOW, 0, "M"), "2027M01")
        self.assertEqual(mac._quarter(fake.NOW, mac.HISTORY_M), "2017-Q1")
        self.assertEqual(mac._quarter(fake.NOW, 4), "2026-Q3")
        self.assertEqual(mac._wb_dates(fake.NOW, mac.HISTORY_IP), "&date=2016M01:2027M01")
        self.assertEqual(mac._wb_quarters(fake.NOW, mac.HISTORY_IP), "&date=2016Q1:2027Q1")

    def test_pair_freshness_and_lag(self):
        nov = 2026 * 12 + 10
        self.assertEqual(mac.pair({nov: 3.0, nov - 3: 3.5, nov - 1: 9.9}, "M", JAN_2027), (nov, nov - 3))
        # Пропуск: трёх месяцев назад нет — берём ближайшее раньше (не дальше LAG_MAX).
        self.assertEqual(mac.pair({nov: 3.0, nov - 5: 4.0, nov - 6: 4.0}, "M", JAN_2027), (nov, nov - 5))
        self.assertIsNone(mac.pair({nov: 3.0, nov - 7: 4.0}, "M", JAN_2027))
        self.assertIsNone(mac.pair({nov: 3.0, nov - 2: 4.0}, "M", JAN_2027))
        # Свежесть: месячный — не старше FRESH_M (6: Всемирный банк публикует с
        # задержкой 5–6 месяцев), квартальный — FRESH_Q.
        jul = 2026 * 12 + 6
        self.assertIsNotNone(mac.pair({jul: 1.0, jul - 3: 2.0}, "M", JAN_2027))
        self.assertIsNone(mac.pair({jul - 1: 1.0, jul - 4: 2.0}, "M", JAN_2027))
        q2 = 2026 * 12 + 5  # июнь — конец второго квартала
        self.assertEqual(mac.pair({q2: 1.0, q2 - 3: 2.0}, "Q", JAN_2027), (q2, q2 - 3))
        self.assertIsNone(mac.pair({q2 - 3: 1.0, q2 - 6: 2.0}, "Q", JAN_2027))
        self.assertIsNone(mac.pair({}, "M", JAN_2027))
        # Год назад (lag 12): пара — ровно тот же месяц; без него — нет пары.
        yr = {nov: 3.0, nov - 3: 3.5, nov - 12: 4.0, nov - 13: 4.5}
        self.assertEqual(mac.pair(yr, "M", JAN_2027, 12, 12), (nov, nov - 12))
        self.assertIsNone(mac.pair({nov: 3.0, nov - 3: 3.5, nov - 13: 4.5}, "M", JAN_2027, 12, 12))

    def test_yoy_from_levels(self):
        k = ("KEN", "ip", "M", "wb")
        got = mac.yoy({k: {0: 100.0, 1: 50.0, 12: 105.0, 13: 40.0, 14: 7.0}}, "ip")
        self.assertAlmostEqual(got[k][12], 5.0)
        self.assertNotIn(14, got[k])     # года назад нет
        self.assertEqual(mac.yoy({k: {0: 100.0, 12: 300.0}}, "ip"), {})        # +200 % — неправдоподобно
        self.assertEqual(mac.yoy({k: {0: 0.0, 12: 1.0}}, "ip"), {})            # база не положительная
        self.assertAlmostEqual(mac.yoy({k: {1: 50.0, 13: 40.0}}, "ip")[k][13], -20.0)
        # У ВВП — свои пределы (±50 %): −55 % — неправдоподобно, у промышленности (±60 %) — ещё нет.
        self.assertEqual(mac.yoy({k: {0: 100.0, 12: 45.0}}, "gdp"), {})
        self.assertIn(12, mac.yoy({k: {0: 100.0, 12: 45.0}}, "ip")[k])


class ParseTest(Base):
    def test_oecd_takes_only_known_rows(self):
        got = mac.parse_oecd(fake.PAGES["DF_CLI"], "cli")
        self.assertIn(("USA", "cli", "M", "oecd"), got)
        self.assertFalse([k for k in got if k[0] in ("OECD", "XXX")])
        # Мусорные строки USA (период 2026-13, NaN, пусто, 1e9, чужой показатель) — мимо.
        self.assertEqual(len(got[("USA", "cli", "M", "oecd")]), len(fake.MONTHS))
        self.assertAlmostEqual(got[("USA", "cli", "M", "oecd")][2026 * 12 + 10], 102.0)
        cpi = mac.parse_oecd(fake.PAGES["DF_PRICES_ALL"], "cpi")
        self.assertIn(("AUS", "cpi", "Q", "oecd"), cpi)
        self.assertEqual(len(cpi[("USA", "cpi", "M", "oecd")]), len(fake.MONTHS))  # inf — мимо
        une = mac.parse_oecd(fake.PAGES["DF_IALFS_UNE_M"], "une")
        self.assertEqual(len(une[("USA", "une", "M", "oecd")]), len(fake.MONTHS))  # -5 % — мимо
        # MEASURE смотрится только у опережающего индикатора.
        self.assertIn(("USA", "gdp", "Q", "oecd"), mac.parse_oecd(fake.PAGES["DF_QNA"], "gdp"))

    def test_oecd_junk_is_empty(self):
        for raw in (None, b"", b"\xff\xfe", b"a,b\n1,2\n", b'REF_AREA,TIME_PERIOD,OBS_VALUE\n"USA,2026-11,1\n'):
            self.assertEqual(mac.parse_oecd(raw, "cli"), {}, raw)

    def test_estat_jsonstat(self):
        got = mac.parse_estat(fake.PAGES["prc_hicp_minr"], "cpi")
        self.assertEqual(len(got[("FRA", "cpi", "M", "estat")]), len(fake.MONTHS))
        # Греция у Евростата — EL; агрегат EA20, чужое XX и период 2026M11 — мимо.
        self.assertIn(("GRC", "cpi", "M", "estat"), got)
        self.assertIn(("SRB", "cpi", "M", "estat"), got)
        self.assertEqual({k[0] for k in got}, {"FRA", "BGR", "GRC", "SRB", *fake.FILL_E})

    def test_break_cuts_the_series_and_unreliable_is_skipped(self):
        # Ревизия 31.12.2026: ряд после разрыва (новая методика обследования) с
        # прошлым не сравним — только с разрыва; «ненадёжно» (U) — мимо.
        oecd = (b"REF_AREA,FREQ,MEASURE,TIME_PERIOD,OBS_VALUE,OBS_STATUS\n"
                b"ISR,M,,2024-10,3.0,A\nISR,M,,2024-11,3.1,\nISR,M,,2024-12,2.8,B\nISR,M,,2025-01,2.9,A\n"
                b"ISR,M,,2023-06,3.3,B\nHRV,M,,2020-04,9.9,U\nHRV,M,,2020-05,4.1,A\n")
        got = mac.parse_oecd(oecd, "une")
        self.assertEqual(got[("ISR", "une", "M", "oecd")], {2024 * 12 + 11: 2.8, 2025 * 12: 2.9})
        self.assertEqual(got[("HRV", "une", "M", "oecd")], {2020 * 12 + 4: 4.1})
        # Разрыв у отброшенного значения (не число) — не разрыв.
        self.assertEqual(len(mac.parse_oecd(b"REF_AREA,TIME_PERIOD,OBS_VALUE,OBS_STATUS\nISR,2024-10,3,A\nISR,2024-12,x,B\n", "une")
                             [("ISR", "une", "M", "oecd")]), 1)
        ilo = fake.ilo_csv([("PRY", "2016Q1", "5.0", ""), ("PRY", "2017Q1", "6.0", "B"), ("PRY", "2017Q2", "6.1", ""),
                            ("PRY", "2020Q2", "7.0", "B"), ("PRY", "2020Q3", "6.9", ""), ("BOL", "2020Q3", "4.0", "")])
        got = mac.parse_ilo(ilo, "une")
        self.assertEqual(got[("PRY", "une", "Q", "ilo")], {2020 * 12 + 5: 7.0, 2020 * 12 + 8: 6.9})
        self.assertEqual(got[("BOL", "une", "Q", "ilo")], {2020 * 12 + 8: 4.0})
        # Евростат: пометки — в «status» с теми же номерами, что у значений.
        page = json.loads(fake.jsonstat([("MT", "2024-12", 3.1), ("MT", "2025-01", 3.0), ("MT", "2025-02", 2.9), ("DK", "2025-01", 5.0)]))
        page["status"] = {"4": "b", "1": "d", "5": "e"}  # номер = гео × 3 + время
        got = mac.parse_estat(json.dumps(page).encode(), "une")
        self.assertEqual(got[("MLT", "une", "M", "estat")], {2025 * 12: 3.0, 2025 * 12 + 1: 2.9})
        self.assertEqual(len(got[("DNK", "une", "M", "estat")]), 1)
        page["status"] = ["b"]
        self.assertEqual(len(mac.parse_estat(json.dumps(page).encode(), "une")[("MLT", "une", "M", "estat")]), 3)
        # Пометка не строкой (подменённый ответ) — не разрыв и не падение разбора.
        page["status"] = {"4": {"b": 1}, "5": ["b"], "1": None}
        self.assertEqual(len(mac.parse_estat(json.dumps(page).encode(), "une")[("MLT", "une", "M", "estat")]), 3)

    def test_estat_only_eu_efta_and_candidates(self):
        # Условия Евростата (31.12.2026): данные по другим странам — только
        # некоммерческие. Косово, США, Япония, Великобритания в ответе есть —
        # в ряды не попадают.
        got = mac.parse_estat(fake.PAGES["prc_hicp_minr"], "cpi")
        self.assertFalse({"XKX", "USA", "JPN", "GBR"} & {k[0] for k in got})
        self.assertEqual(len(mac.ESTAT_OK), 27 + 4 + 9)
        self.assertLessEqual(mac.ESTAT_OK, mac.COUNTRIES)
        self.assertFalse({"XKX", "GBR", "USA", "JPN", "RUS", "BLR", "ARM"} & mac.ESTAT_OK)
        self.assertLessEqual({"DEU", "FRA", "GRC", "CHE", "NOR", "ISL", "LIE", "TUR", "UKR", "MDA", "GEO", "BIH"}, mac.ESTAT_OK)
        self.assertEqual(got[("BGR", "cpi", "M", "estat")][2026 * 12 + 10], 2.0)
        gdp = mac.parse_estat(fake.PAGES["namq_10_gdp"], "gdp")
        self.assertEqual(len(gdp[("BGR", "gdp", "Q", "estat")]), len(fake.QUARTERS))

    def test_estat_stride_follows_the_dimensions(self):
        # Измерения в другом порядке (time перед geo) — номер значения считается по size.
        raw = json.dumps({"id": ["time", "geo"], "size": [2, 2], "value": {"0": 1.0, "1": 2.0, "2": 3.0, "3": 4.0},
                          "dimension": {"geo": {"category": {"index": {"FR": 0, "DE": 1}}},
                                        "time": {"category": {"index": {"2026-10": 0, "2026-11": 1}}}}}).encode()
        got = mac.parse_estat(raw, "une")
        oct_, nov = 2026 * 12 + 9, 2026 * 12 + 10
        self.assertEqual(got, {("FRA", "une", "M", "estat"): {oct_: 1.0, nov: 3.0},
                               ("DEU", "une", "M", "estat"): {oct_: 2.0, nov: 4.0}})

    def test_estat_junk_is_empty(self):
        ok = json.loads(fake.PAGES["une_rt_m"])
        for bad in (None, b"", b"[]", b"{}", b"NaN", json.dumps({**ok, "id": ["freq"]}).encode(),
                    json.dumps({**ok, "value": [1, 2]}).encode(), json.dumps({**ok, "size": "x"}).encode(),
                    json.dumps({**ok, "dimension": {"geo": {}}}).encode()):
            self.assertEqual(mac.parse_estat(bad, "une"), {}, bad)
        # Ключ значения не число, значение не число, номер вне измерений — мимо.
        odd = {**ok, "value": {"x": 1.0, "0": "abc", "999999": 1.0, "1": None}}
        self.assertEqual(mac.parse_estat(json.dumps(odd).encode(), "une"), {})

    def test_world_bank(self):
        got = mac.parse_wb(fake.PAGES["CPTOTSAXNZGY"], "cpi")
        self.assertEqual({k[0] for k in got}, {"KEN", "BOL", *fake.FILL_W})       # AME, пустой код, null, 2026Q5, 2026M13 — мимо
        self.assertEqual(len(got[("KEN", "cpi", "M", "wb")]), len(fake.WB_MONTHS))
        self.assertEqual(got[("KEN", "cpi", "M", "wb")][2026 * 12 + 6], 5.0)
        # Промышленность — уровни; рост г/г считаем сами.
        ip = mac.SOURCES["wb_ip"][1](fake.PAGES["IPTOTSAKD"])
        self.assertAlmostEqual(ip[("USA", "ip", "M", "wb")][2026 * 12 + 6], 3.0)
        self.assertEqual(len(ip[("USA", "ip", "M", "wb")]), len(fake.WB_MONTHS) - 12)
        self.assertEqual(mac.parse_wb(fake.PAGES["IPTOTSAKD"], "ip"), {})          # уровни — вне пределов роста
        # ВВП — квартальные уровни («2026Q3»), рост г/г — к тому же кварталу год назад.
        gdp = mac.SOURCES["wb_gdp"][1](fake.PAGES["NYGDPMKTPSAKD"])
        self.assertEqual(len(gdp[("KEN", "gdp", "Q", "wb")]), len(fake.QUARTERS) - 4)
        self.assertAlmostEqual(gdp[("KEN", "gdp", "Q", "wb")][2026 * 12 + 8], -0.5)
        self.assertNotIn(("KEN", "gdp", "M", "wb"), gdp)
        for bad in (None, b"", b"{}", b"[1]", b"[1, 2]", b'[{}, [1, "x", {"value": 1}]]', b'[{}, {"a": 1}, 3]'):
            self.assertEqual(mac.parse_wb(bad, "cpi"), {}, bad)
        self.assertEqual(self.err.getvalue(), "")

    def test_ilo(self):
        m = mac.SOURCES["ilo_une_m"][1](fake.PAGES["UNE_DEAP_SEX_AGE_RT_M"])
        q = mac.SOURCES["ilo_une_q"][1](fake.PAGES["UNE_DEAP_SEX_AGE_RT_Q"])
        # «U» (ненадёжное), агрегат X01, плохие период и число — мимо.
        self.assertEqual({k[0] for k in m}, {"KEN", "DOM", *fake.FILL_I})
        self.assertEqual({k[0] for k in q}, {"BOL", *fake.FILL_IQ})
        self.assertEqual(max(m[("DOM", "une", "M", "ilo")]), 2026 * 12 + 10)          # 2026M12 с «U» — мимо
        self.assertEqual(len(m[("DOM", "une", "M", "ilo")]), len(fake.MONTHS))
        self.assertEqual(q[("BOL", "une", "Q", "ilo")][2026 * 12 + 8], 3.0)          # 2026Q3 → сентябрь
        self.assertEqual(set(q), {(a, "une", "Q", "ilo") for a in ("BOL", *fake.FILL_IQ)})
        for bad in (None, b"", b"\xff\xfe", b"ref_area,time,obs_value\nUSA,2026M01,", b"x\0y"):
            self.assertEqual(mac.parse_ilo(bad, "une"), {}, bad)
        row = b"ref_area,time,obs_value,obs_status\nUSA,2026M01,4.0,\nUSA,2026Q1,4.5,B\nUSA,2026M02,4.1,U\n"
        self.assertEqual(mac.parse_ilo(row, "une"), {("USA", "une", "M", "ilo"): {2026 * 12: 4.0},
                                                     ("USA", "une", "Q", "ilo"): {2026 * 12 + 2: 4.5}})

    def test_world_bank_second_page_is_not_silent(self):
        # Банк отдаёт не больше 32 000 строк; страниц больше одной — часть стран
        # не пришла: то, что пришло, берём, а в журнал — строка.
        page = json.loads(fake.PAGES["UNEMPSA_"])
        page[0]["pages"] = 2
        got = mac.parse_wb(json.dumps(page).encode(), "une")
        self.assertIn(("KEN", "une", "M", "wb"), got)
        self.assertIn("Всемирный банк, une: страниц 2 — пришла только первая", self.err.getvalue())
        page[0]["pages"] = "1"
        mac.parse_wb(json.dumps(page).encode(), "une")
        self.assertEqual(self.err.getvalue().count("страниц"), 1)
        row = {"country": "USA", "date": "2026M07", "value": 1.0}
        self.assertEqual(mac.parse_wb(json.dumps([{}, [row]]).encode(), "cpi"), {})


class BuildTest(Base):
    def test_colors_index_and_phases(self):
        r = self.build()
        self.assertEqual((r["ok"], r["at"]), (True, fake.NOW))
        c = r["countries"]
        self.assertEqual({k: c[k]["c"] for k in ("USA", "DEU", "JPN", "AUS", "FRA", "ARG", "CAN", "BGR", "GRC", "KEN")},
                         {"USA": "g", "DEU": "r", "JPN": "y", "AUS": "g", "FRA": "g", "ARG": "n", "CAN": "y",
                          "BGR": "g", "GRC": "r", "KEN": "r"})
        # Всё как обычно — ровно 50: середина, жёлтый, а не красный.
        self.assertEqual((c["CAN"]["x"], c["CAN"]["xl"], c["CAN"]["xm"]), (50, 50, 50))
        self.assertGreaterEqual(c["USA"]["x"], 90)
        self.assertLessEqual(c["DEU"]["x"], 10)
        # Фаза цикла — только у стран, где опережающий индикатор сдвинулся.
        self.assertEqual({k: c[k].get("ph") for k in ("USA", "DEU", "GBR", "ITA", "AUS", "ARG", "CAN")},
                         {"USA": "up", "DEU": "down", "GBR": "slow", "ITA": "rec", "AUS": None, "ARG": None, "CAN": None})
        # Нет нигде — нет и страны (приложение покажет «нет данных»).
        self.assertNotIn("NZL", c)
        self.assertEqual(set(c), set(fake.PROFILE))
        self.assertNotIn("-0.0", json.dumps(r))      # «минус ноль» — просто ноль
        for country in c.values():
            self.assertEqual("x" in country, country["c"] != "n")
            self.assertLessEqual(set(country), {"c", "x", "xl", "xm", "ph", "i"})

    def test_sources_and_fallbacks(self):
        c = self.build()["countries"]
        usa = c["USA"]["i"]
        self.assertEqual(set(usa), {"cpi", "une", "gdp", "ip", "cli"})
        self.assertEqual((usa["cpi"]["at"], usa["cpi"]["pat"], usa["cpi"]["d"], usa["cpi"]["s"]), ("2026-11", "2026-08", 1, "oecd"))
        self.assertEqual((usa["gdp"]["at"], usa["gdp"]["pat"]), ("2026-Q3", "2026-Q2"))
        self.assertEqual((usa["ip"]["at"], usa["ip"]["s"]), ("2026-07", "wb"))
        self.assertEqual((usa["cpi"]["l"], usa["cpi"]["n"], usa["cli"]["n"]), (1.0, 2.0, 100.0))
        # Бразилия: цель 3 %, инфляция «как обычно» 3.5 — на 0.5 выше своей цели.
        self.assertEqual((c["BRA"]["i"]["cpi"]["n"], c["BRA"]["i"]["cpi"]["l"]), (3.0, round(1 - 2 * 0.5 / 3, 2)))
        # Нет месячной инфляции — квартальная.
        self.assertEqual(c["AUS"]["i"]["cpi"]["at"], "2026-Q3")
        # Инфляция ОЭСР старая — берётся Евростат; безработица есть у ОЭСР — она первая.
        self.assertEqual((c["FRA"]["i"]["cpi"]["s"], c["FRA"]["i"]["une"]["s"]), ("estat", "oecd"))
        self.assertEqual({i["s"] for i in c["BGR"]["i"].values()}, {"estat"})
        self.assertEqual({i["s"] for i in c["KEN"]["i"].values()}, {"wb"})     # МОТ — последний: только пробелы
        # МОТ: квартал к тому же кварталу год назад; у Боливии с инфляцией ВБ — индекс.
        bol = c["BOL"]
        self.assertEqual((bol["i"]["une"]["s"], bol["i"]["une"]["at"], bol["i"]["une"]["pat"]), ("ilo", "2026-Q3", "2025-Q3"))
        self.assertEqual((bol["i"]["une"]["d"], bol["c"]), (1, "g"))
        dom = c["DOM"]
        self.assertEqual((dom["i"]["une"]["at"], dom["i"]["une"]["pat"], dom["i"]["une"]["d"]), ("2026-11", "2025-11", -1))
        self.assertEqual((dom["c"], set(dom["i"])), ("n", {"une"}))
        self.assertEqual(mac.SRC_ORDER[-1], "ilo")
        self.assertEqual((c["KEN"]["i"]["gdp"]["at"], c["KEN"]["i"]["gdp"]["d"]), ("2026-Q3", -1))
        self.assertIn("SRB", c)
        self.assertNotIn("XKX", c)       # Косово — только у Евростата, а его там брать нельзя
        # Короткая история — нормы нет, движение есть; «сейчас» без двух блоков уровней — нет.
        chl = c["CHL"]
        self.assertEqual(set(chl["i"]["une"]), {"v", "p", "at", "pat", "m", "d", "s"})
        self.assertNotIn("xl", chl)
        self.assertIn("xm", chl)
        # Чили: цель 3 % — инфляция, ушедшая с 2.25 к 2.0, удаляется от цели: это не улучшение.
        self.assertEqual((chl["i"]["cpi"]["n"], chl["i"]["cpi"]["d"]), (3.0, -1))
        self.assertNotIn("cpi", c["JPN"]["i"])
        for country in c.values():
            for ind in country["i"].values():
                self.assertIn(set(ind), ({"v", "p", "at", "pat", "m", "d", "s"}, {"v", "p", "at", "pat", "m", "d", "s", "l", "n"}))
                self.assertEqual(ind["d"], mac.direction(ind["m"]))

    def test_oecd_silent_next_source(self):
        c = self.build(fake.Net({"DF_IALFS_UNE_M": None}))["countries"]
        self.assertEqual((c["FRA"]["i"]["une"]["s"], c["FRA"]["i"]["une"]["d"]), ("estat", -1))

    def test_monthly_cpi_wins_over_quarterly(self):
        rows = [("USA", "Q", "", q, "9.0") for q in fake.QUARTERS]
        page = fake.PAGES["DF_PRICES_ALL"] + b"".join(fake.csv_bytes(rows).split(b"\n", 1)[1:])
        c = self.build(fake.Net({"DF_PRICES_ALL": page}))["countries"]
        self.assertEqual(c["USA"]["i"]["cpi"]["at"], "2026-11")

    def test_sources_asked_once_per_ttl(self):
        net = fake.Net()
        self.build(net)
        self.assertEqual(len(net.urls), len(mac.SOURCES))
        got = dict(zip(mac.SOURCES, net.urls, strict=True))
        for name, u in got.items():
            self.assertIn(fake.PART[name], u)
            self.assertTrue(mac._allowed(u), u)
        for name in ("oecd_cli", "oecd_cpi", "oecd_une", "oecd_gdp"):
            self.assertTrue(got[name].endswith("?startPeriod=2017-01&format=csv"), got[name])
        self.assertTrue(got["estat_cpi"].endswith("&sinceTimePeriod=2017-01"))
        self.assertTrue(got["estat_gdp"].endswith("&sinceTimePeriod=2017-Q1"))
        self.assertTrue(got["wb_cpi"].endswith("per_page=32000&date=2017M01:2027M01"))
        self.assertTrue(got["wb_ip"].endswith("&date=2016M01:2027M01"))
        self.assertTrue(got["wb_gdp"].endswith("per_page=32000&date=2016Q1:2027Q1"))
        self.build(net)
        self.assertEqual(len(net.urls), len(mac.SOURCES))

    def test_silent_source_keeps_its_last_series(self):
        self.build()
        real = time.monotonic
        with mock.patch.object(mac.time, "monotonic", lambda: real() + mac.SRC_TTL + 1):
            r = self.build(fake.Net({"DF_CLI": None, "DF_QNA": b"junk"}))
        self.assertIn("cli", r["countries"]["USA"]["i"])
        self.assertIn("gdp", r["countries"]["USA"]["i"])
        self.assertIn("oecd_cli: рядов нет (0) — прошлые, снова через 30 мин", self.err.getvalue())
        due = mac._st.src["oecd_cli"][0]
        self.assertLess(due - real(), mac.SRC_TTL + 1 + mac.RETRY + 1)
        self.assertGreater(due - real(), mac.SRC_TTL + mac.RETRY - 5)

    def test_too_few_series_is_a_failure(self):
        few = fake.csv_bytes([("USA", "M", "", p, "5.0") for p in fake.MONTHS] +
                             [(a, "M", "", "2026-11", "5.0") for a in fake.FILL_O[:mac.SOURCE_MIN - 2]])
        r = self.build(fake.Net({"DF_IALFS_UNE_M": few}))
        self.assertNotIn("une", r["countries"]["USA"]["i"])
        self.assertIn(f"oecd_une: рядов нет ({mac.SOURCE_MIN - 1})", self.err.getvalue())
        enough = fake.csv_bytes([("USA", "M", "", p, "5.0") for p in fake.MONTHS] +
                                [(a, "M", "", "2026-11", "5.0") for a in fake.FILL_O[:mac.SOURCE_MIN - 1]])
        mac._st = mac._State()
        r = self.build(fake.Net({"DF_IALFS_UNE_M": enough}))
        self.assertIn("une", r["countries"]["USA"]["i"])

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
        self.assertEqual(set(saved), {*mac.SOURCES, "_at"})
        self.assertEqual(saved["_at"], dict.fromkeys(mac.SOURCES, fake.NOW))
        mac._st = mac._State(dir=self.dir)
        # Через три дня все молчат: ответ — из копии, а дата получения — та,
        # когда наборы скачаны, а не сегодняшняя (Евростат просит дату получения).
        with mock.patch.object(mac, "_now", lambda: fake.NOW + 3 * 86400):
            r = self.build(fake.Net({k: None for k in fake.PAGES}))
        self.assertEqual(r["countries"]["USA"]["c"], "g")
        self.assertEqual(r["at"], fake.NOW)
        # Копия взята, но ОЭСР спросили сразу (копия могла устареть).
        self.assertTrue(all(v[0] > 0 for v in mac._st.src.values()))

    def test_date_is_of_the_oldest_set_that_gave_data(self):
        self.build()
        # Через день ОЭСР (CLI) молчит, остальные ответили: дата — вчерашняя.
        for name in mac.SOURCES:
            _, ser, at = mac._st.src[name]
            mac._st.src[name] = (0.0, ser, at)
        mac._st.hit = None
        with mock.patch.object(mac, "_now", lambda: fake.NOW + 86400):
            r = self.build(fake.Net({"DF_CLI": None}))
        self.assertEqual(r["at"], fake.NOW)
        self.assertEqual(mac._st.src["oecd_cli"][2], fake.NOW)
        self.assertEqual(mac._st.src["oecd_cpi"][2], fake.NOW + 86400)
        # Набор, ни одного показателя не давший (у всех стран есть раньше по
        # порядку), дату не старит: только ряды, попавшие в ответ.
        mac._st.src["oecd_cli"] = (time.monotonic() + 100, {("ZZZ", "cli", "M", "oecd"): {1: 100.0}}, 1)
        got = mac.countries(mac._stored(), fake.NOW + 86400)
        self.assertNotIn("cli", got["USA"]["i"])
        self.assertEqual(mac._fetched(got, fake.NOW + 86400), fake.NOW + 86400)
        self.assertEqual(mac._fetched({}, 5), 5)

    def test_spoiled_copy_is_ignored(self):
        path = os.path.join(self.dir, mac.SAVED)
        good = {"USA|cli|M|oecd": {"24322": 100.0}}
        for spoiled in ({"oecd_cli": {"USA|cli|M|oecd": {"24322": 1e9}}}, {"oecd_cli": {"XXX|cli|M|oecd": {"24322": 100.0}}},
                        {"oecd_cli": {"USA|zzz|M|oecd": {"24322": 100.0}}}, {"oecd_cli": {"USA|cli|W|oecd": {"24322": 100.0}}},
                        {"oecd_cli": {"USA|cli|M|imf": {"24322": 100.0}}},
                        {"oecd_cli": {"USA|cli|M|oecd": {"2432²": 100.0}}},
                        {"estat_cpi": {"USA|cpi|M|estat": {"24322": 2.0}}},
                        {"oecd_cli": {"USA|cli": {"24322": 100.0}}}, {"oecd_cli": {"USA|cli|M|oecd": {"x": 100.0}}},
                        {"oecd_cli": {"USA|cli|M|oecd": {"24322": "100"}}}, {"oecd_cli": {"USA|cli|M|oecd": {"24322": True}}},
                        {"oecd_cli": {"USA|cli|M|oecd": {}}}, {"oecd_cli": {"USA|cli|M|oecd": [1]}}, {"oecd_cli": {}}, {"oecd_cli": [good]},
                        {"oecd_cli": {"USA|cli|M|oecd": {"1234567": 100.0}}}, [good]):
            with open(path, "w", encoding="utf-8") as f:
                json.dump(spoiled, f)
            mac._st = mac._State(dir=self.dir)
            mac._load()
            self.assertEqual(mac._st.src, {}, spoiled)
        for body in ("{bad", "NaN", '{"oecd_cli": {"USA|cli|M|oecd": {"24322": NaN}}}'):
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
            json.dump({"oecd_cli": {"USA|cli|M|oecd": {"24322": 100.0, "24319": 99}}, "zzz": {"USA|cli|M|oecd": {"1": 1}}}, f)
        mac._st = mac._State(dir=self.dir)
        mac._load()
        written = int(os.path.getmtime(os.path.join(self.dir, mac.SAVED)))
        # Копия старого вида (без «_at»): скачано не позже записи файла.
        self.assertEqual(mac._st.src, {"oecd_cli": (float("-inf"), {("USA", "cli", "M", "oecd"): {24322: 100.0, 24319: 99.0}}, written)})
        mac._load()  # второй раз не читает
        self.assertEqual(len(mac._st.src), 1)
        # Копия нового вида: дата — своя у набора; дата не числом, из будущего
        # или не того типа — время записи файла.
        ok = {"USA|cli|M|oecd": {"24322": 100.0}}
        with open(os.path.join(self.dir, mac.SAVED), "w", encoding="utf-8") as f:
            json.dump({"oecd_cli": ok, "oecd_cpi": {"USA|cpi|M|oecd": {"24322": 2.0}}, "oecd_une": {"USA|une|M|oecd": {"24322": 4.0}},
                       "oecd_gdp": {"USA|gdp|Q|oecd": {"24322": 1.0}}, "estat_cpi": {"FRA|cpi|M|estat": {"24322": 2.0}},
                       "_at": {"oecd_cli": 1700000000, "oecd_cpi": fake.NOW + 1, "oecd_une": "1700000000", "oecd_gdp": True}}, f)
        written = int(os.path.getmtime(os.path.join(self.dir, mac.SAVED)))
        mac._st = mac._State(dir=self.dir)
        mac._load()
        self.assertEqual({k: v[2] for k, v in mac._st.src.items()},
                         {"oecd_cli": 1700000000, "oecd_cpi": written, "oecd_une": written, "oecd_gdp": written, "estat_cpi": written})
        with open(os.path.join(self.dir, mac.SAVED), "w", encoding="utf-8") as f:
            json.dump({"oecd_cli": ok, "_at": [1]}, f)
        mac._st = mac._State(dir=self.dir)
        mac._load()
        self.assertEqual(mac._st.src["oecd_cli"][2], int(os.path.getmtime(os.path.join(self.dir, mac.SAVED))))

    def test_fresh_source_beats_the_copy(self):
        mac._st = mac._State(dir=self.dir)
        mac._st.src["oecd_cli"] = (time.monotonic() + 100, {("USA", "cli", "M", "oecd"): {1: 100.0}}, 1)
        with open(os.path.join(self.dir, mac.SAVED), "w", encoding="utf-8") as f:
            json.dump({"oecd_cli": {"USA|cli|M|oecd": {"24322": 101.0}}}, f)
        mac._load()
        self.assertEqual(mac._st.src["oecd_cli"][1], {("USA", "cli", "M", "oecd"): {1: 100.0}})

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


class RestartTest(Base):
    """Ревизия 31.12.2026: выпуск — это перезапуск службы. Раньше глобус после
    него до 2,5 минут был «нет данных» (первая сборка ходила во все источники),
    а запрос ждал 50 с при таймауте nginx в 30 с."""

    def setUp(self):
        super().setUp()
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_copy_answers_at_once_network_follows(self):
        mac.set_cache_dir(self.dir)
        self.addCleanup(mac.set_cache_dir, None)
        good = self.build()
        # Перезапуск через час: память пуста, копия на диске, сеть отвечает медленно.
        mac._st = mac._State(dir=self.dir)
        gate = threading.Event()
        net = fake.Net()

        def slow(url, limit):
            gate.wait(10)
            return net.fetch(url, limit)
        with mock.patch.object(mac, "_fetch", slow), mock.patch.object(mac, "_now", lambda: fake.NOW + 3600):
            t0 = time.monotonic()
            first = mac.data()
            self.assertLess(time.monotonic() - t0, 2)          # не ждал сеть
            self.assertEqual(first["countries"], good["countries"])
            # Ответ из копии — с датой, когда данные скачаны, а не «сейчас».
            self.assertEqual(first["at"], fake.NOW)
            # Ответ из копии — устаревший: свежий уже собирается, второго потока нет.
            job = mac._st.job
            self.assertIsNotNone(job)
            self.assertIs(mac.data(), first)
            self.assertIs(mac._st.job, job)
            gate.set()
            job.join(10)
        self.assertIsNot(mac.data(), first)
        self.assertEqual(mac.data()["countries"], good["countries"])

    def test_no_copy_waits_at_most_cold_wait(self):
        self.assertEqual(mac.COLD_WAIT, 8.0)
        with open(os.path.join(ROOT, "nginx.conf"), encoding="utf-8") as f:
            nginx = f.read()
        api = nginx[nginx.index("location /api/ {"):]
        limit = float(api[api.index("proxy_read_timeout") + len("proxy_read_timeout"):].split("s;")[0])
        self.assertLess(mac.COLD_WAIT, limit)                  # ответ раньше, чем nginx сдастся
        gate = threading.Event()
        with mock.patch.object(mac, "build", lambda: gate.wait(5) and {"ok": True, "at": 3, "countries": {"USA": {}}}):
            t0 = time.monotonic()
            self.assertEqual(mac.data(wait=0.2), {"ok": False, "error": "no_data"})
            self.assertLess(time.monotonic() - t0, 1)
            gate.set()
            mac._st.job and mac._st.job.join(5)

    def test_failed_build_wakes_waiters_at_once(self):
        with mock.patch.object(mac, "_fetch", fake.Net({k: None for k in fake.PAGES}).fetch):
            t0 = time.monotonic()
            self.assertEqual(mac.data(wait=5), {"ok": False, "error": "no_data"})
            self.assertLess(time.monotonic() - t0, 2)          # сборка кончилась — ждать нечего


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


class ThreadLoadTest(Base):
    def test_thread_start_failure_does_not_stick(self):
        # Поток не запустился (предел потоков) — следующий запрос пробует снова.
        real = threading.Thread.start
        with mock.patch.object(threading.Thread, "start", side_effect=RuntimeError("can't start new thread")):
            self.assertEqual(mac.data(wait=0.05), {"ok": False, "error": "no_data"})
        self.assertIsNone(mac._st.job)
        self.assertFalse(mac._busy.is_set())
        self.assertIn("сборка: поток не запустился (RuntimeError)", self.err.getvalue())
        with mock.patch.object(threading.Thread, "start", real), mock.patch.object(mac, "_fetch", fake.Net().fetch):
            self.assertTrue(mac.data()["ok"])

    # Под замером покрытия память копит сам трассировщик, а не модуль; в
    # прогоне мутаций (tools/mutate-macro.py) миллион обращений на каждого
    # мутанта — полчаса лишнего: кэш и «одна сборка» там ловят DataTest.
    @unittest.skipIf(sys.gettrace() is not None, "под трассировкой память копит трассировщик")
    @unittest.skipIf(os.environ.get("WT_MUTATION") == "1", "мутации: нагрузка — в обычном прогоне")
    def test_load_memory_and_threads_do_not_grow(self):
        net = fake.Net()
        with mock.patch.object(mac, "_fetch", net.fetch):
            first = mac.data()
            threads = threading.active_count()
            # Миллион обращений из 20 потоков сразу: ответ из кэша, ни одной
            # новой сборки и ни одного нового потока.
            got = []

            def hammer():
                for _ in range(50_000):
                    got.append(mac.data() is first)
            pool = [threading.Thread(target=hammer) for _ in range(20)]
            t0 = time.monotonic()
            for t in pool:
                t.start()
            for t in pool:
                t.join(120)
            self.assertLess(time.monotonic() - t0, 60)
            self.assertEqual(len(got), 1_000_000)
            self.assertTrue(all(got))
            self.assertEqual(len(net.urls), len(mac.SOURCES))
            self.assertEqual(threading.active_count(), threads)
            net.urls.clear()
            # Пересборки раз за разом (истёк TTL, источники молчат или отвечают) —
            # память не растёт: ряды и ответ заменяются, а не копятся.
            real = time.monotonic

            def rebuild(i: int) -> None:
                with mock.patch.object(mac.time, "monotonic", lambda: real() + (i + 1) * (mac.SRC_TTL + 1)):
                    mac.build()
                net.urls.clear()  # подставная сеть помнит адреса — это не память модуля
            tracemalloc.start()
            for i in range(5):  # разогрев: первая замена рядов и кэши самого Python
                rebuild(i)
            gc.collect()
            before = tracemalloc.get_traced_memory()[0]
            for i in range(5, 35):
                rebuild(i)
            gc.collect()
            grown = tracemalloc.get_traced_memory()[0] - before
            tracemalloc.stop()
        self.assertLess(grown, 64 * 1024, f"память выросла на {grown} байт")
        self.assertEqual(set(mac._st.src), set(mac.SOURCES))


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
