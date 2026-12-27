"""Дайджест: подпись источника данных рядом с цифрами (npm test).

Потоки ETF — открытый набор TFTC под лицензией CC BY 4.0: где дайджест
показывает их цифры (картинки альбома для канала и подпись к посту), там же
стоит подпись источника со ссылкой и лицензией. Снятые сигналы (премия
Coinbase — её условия запрещают показывать их данные) у старых выпусков не
показываются.
"""
import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import whale_api as api  # noqa: E402 — модули лежат в корне репозитория
import wt_digest_img as dgi  # noqa: E402
import wt_etf as etf  # noqa: E402

DAY = 1_792_108_800
ETF = {"etf": [{"c": "btc", "day": DAY, "v": 5_060_000, "n": 61.6}],
       "top": [{"t": "IBIT", "v": 4_000_000}], "bot": []}


def item(**over):
    it = {"v": 2, "to": DAY + 86_400, "sig": [{"k": "etf", "d": 1, "v": 5_060_000}], "inst": ETF}
    it.update(over)
    return it


class DigestSourcesTest(unittest.TestCase):
    def test_caption_names_tftc_with_link_and_license(self):
        for lang in ("ru", "en", "ar"):
            cap = dgi.caption(item(), lang)
            self.assertIn(dgi.TFTC_BY_POST, cap, lang)
            self.assertIn("https://www.tftc.io/bitcoin-etf-flows", cap)
            # CC BY 4.0, п. 3(a)(1)(C): название лицензии и её адрес.
            self.assertIn("CC BY 4.0", cap)
            self.assertIn("https://creativecommons.org/licenses/by/4.0/", cap)
            self.assertLessEqual(len(cap), 1024)
        # Нет потоков ETF в выпуске — нет и подписи TFTC.
        self.assertNotIn("TFTC", dgi.caption(item(inst={}, sig=[]), "ru"))

    def test_long_caption_keeps_the_source(self):
        # Подпись к фото — до 1024 знаков: режутся выводы, а не подпись источника.
        many = [(f"вывод номер {i} " + "х" * 60, None) for i in range(40)]
        with mock.patch.object(dgi, "lines", lambda it, lang: many):
            cap = dgi.caption(item(), "ru")
        self.assertLessEqual(len(cap), 1024)
        self.assertIn(dgi.TFTC_BY_POST, cap)
        self.assertTrue(cap.endswith(dgi.BOT_AT))

    def test_flows_page_shows_the_source_under_etf_rows(self):
        # Страница рисуется через _Page; здесь — запись её вызовов (рисовать
        # Pillow в CI нечем): под строками ETF — строка источника.
        calls = []
        subs = {}

        class Page:
            y = 0

            def __init__(self, *a):
                pass

            def section(self, title):
                calls.append(("section", title))
                return True

            def row(self, label, value="", color=None, sub="", arrow=None):
                calls.append(("row", label))
                subs[label] = sub
                return True

            def note(self, s):
                calls.append(("note", s))
                return True

            def png(self):
                return b"png"

        with mock.patch.object(dgi, "_Page", Page):
            self.assertEqual(dgi._page_flows(item(), "ru", 3, 4), b"png")
        note = ("note", f"{dgi.tr('ru', 'dg_etf_by')} {dgi.TFTC_BY}")
        self.assertIn(note, calls)
        self.assertEqual(calls[calls.index(note) - 1], ("row", dgi.tr("ru", "dg_etf_coin", c="BTC")))
        # Отчётный день подписан под строкой ETF: в выходные выпуски повторяют
        # пятничный поток, и без даты он читался бы как вчерашний.
        self.assertEqual(subs[dgi.tr("ru", "dg_etf_coin", c="BTC")], dgi.tr("ru", "dg_etf_day", d=dgi.date_word("ru", DAY)))
        self.assertIn("2026", subs[dgi.tr("ru", "dg_etf_coin", c="BTC")])

    @unittest.skipUnless(dgi.Image is not None, "нужен Pillow")
    def test_note_is_drawn(self):
        png = dgi._page_flows(item(), "ru", 3, 4)
        self.assertTrue(png and png.startswith(b"\x89PNG"))

    def test_dropped_signals_of_old_issues_are_hidden(self):
        old = item(sig=[{"k": "cbp", "d": 1, "v": 0.1}, {"k": "etf", "d": 1, "v": 5e6}, {"k": "x", "d": -1, "v": 1}, "мусор"])
        self.assertEqual([s["k"] for s in dgi.sigs(old)], ["etf"])
        self.assertNotIn("cbp", dgi.SIG_KEY)
        self.assertEqual(dgi.verdict(old, "ru")[0], "up")


class DigestEtfDayTest(unittest.TestCase):
    """Дайджест берёт поток ETF только свежего дня: набор TFTC не обновлялся
    дольше STALE_DAYS суток — раздела ETF в выпуске нет, а не старый день."""

    def inst(self, age_days):
        last = DAY - DAY % 86_400
        rep = {"ok": True, "coins": {"btc": {"funds": [{"t": "IBIT"}, {"t": "FBTC"}],
                                             "days": [[last, 5060, 61.6, 82_000, [4000, -1000]]]}}}
        with mock.patch.object(api, "etf_data", lambda: rep), mock.patch.object(api, "now", lambda: last + age_days * 86_400 + 3600):
            return api._dg_inst(), etf.STALE_DAYS

    def test_fresh_day_is_taken(self):
        got, _ = self.inst(1)
        self.assertEqual(got["etf"], [{"c": "btc", "day": DAY - DAY % 86_400, "v": 5_060_000, "n": 61.6}])
        self.assertEqual(got["top"], [{"t": "IBIT", "v": 4_000_000}])
        self.assertEqual(got["bot"], [{"t": "FBTC", "v": -1_000_000}])

    def test_long_weekend_is_still_fresh_but_a_stale_dataset_is_dropped(self):
        _, stale = self.inst(0)
        self.assertTrue(self.inst(stale)[0]["etf"])
        self.assertEqual(self.inst(stale + 1)[0], {"etf": []})

    def test_cold_server_builds_the_section_itself(self):
        # Сразу после перезапуска без копии на диске etf_data через COLD_WAIT
        # отвечает «нет данных»: выпуск собирает сам, а не теряет раздел.
        last = DAY - DAY % 86_400
        rep = {"ok": True, "coins": {"btc": {"funds": [{"t": "IBIT"}], "days": [[last, 5060, 61.6, 82_000, [5060]]]}}}
        built = []
        with mock.patch.object(api, "etf_data", lambda: {"ok": False, "error": "no_data"}), \
                mock.patch.object(etf, "build", lambda: (built.append(1), rep)[1]), \
                mock.patch.object(api, "now", lambda: last + 86_400):
            self.assertEqual(api._dg_inst()["etf"][0]["v"], 5_060_000)
        self.assertEqual(built, [1])

    def test_warm_answer_does_not_rebuild_and_no_data_gives_no_section(self):
        last = DAY - DAY % 86_400
        rep = {"ok": True, "coins": {"btc": {"funds": [{"t": "IBIT"}], "days": [[last, 1, 0, 1, [1]]]}}}
        with mock.patch.object(api, "etf_data", lambda: rep), \
                mock.patch.object(etf, "build", side_effect=AssertionError("лишняя сборка")), \
                mock.patch.object(api, "now", lambda: last + 86_400):
            self.assertTrue(api._dg_inst()["etf"])
        nothing = {"ok": False, "error": "no_data"}
        with mock.patch.object(api, "etf_data", lambda: nothing), mock.patch.object(etf, "build", lambda: nothing):
            self.assertEqual(api._dg_inst(), {"etf": []})


class DigestEtfDayTagTest(unittest.TestCase):
    """Выпуск выходит каждый день, а фонды торгуются по будням: в субботу
    строка «фонды продали биткоин на 643 млн $» без даты читалась как
    сегодняшние оттоки, хотя это итог пятницы. Теперь у строки вывода и у
    сигнала на табло — день торгов (картинка и пост в канал)."""

    FRI = 1_793_318_400  # пятница, 30 октября 2026 г., начало суток UTC

    def issue(self, v, day=FRI):
        e = {"c": "btc", "v": v, "n": 0}
        if day is not None:
            e["day"] = day
        return {"v": 3, "to": self.FRI + 86_400 + 9 * 3600, "inst": {"etf": [e]},
                "sig": [{"k": "etf", "d": -1 if v < 0 else 1, "v": v}]}

    def etf_line(self, it, lang):
        # В выпуске — только ETF: строка вывода одна.
        (text, _), = dgi.lines(it, lang)
        return text

    def test_line_names_the_trading_day(self):
        self.assertTrue(self.etf_line(self.issue(-643_000_000), "ru").endswith(" (30 октября)"))
        self.assertTrue(self.etf_line(self.issue(17_100_000), "en").endswith(" (October 30)"))
        self.assertTrue(self.etf_line(self.issue(500_000), "ru").endswith(" (30 октября)"))  # почти без движения
        self.assertTrue(self.etf_line(self.issue(-643_000_000), "zh").endswith("（10月30日）"))

    def test_old_issue_without_day_has_no_tag(self):
        for day in (None, 0, "30", True):
            self.assertNotIn("(", self.etf_line(self.issue(-643_000_000, day), "ru"), day)

    def test_signal_label_names_the_trading_day(self):
        self.assertEqual(dgi.etf_sig_by(self.issue(-643_000_000), "ru"), " · 30 октября · TFTC · SoSoValue")
        self.assertEqual(dgi.etf_sig_by(self.issue(-643_000_000, None), "ru"), " · TFTC · SoSoValue")


# Ответ wt_mcap.mcap_data: сейчас и вчера.
MC = {"ok": True, "btc": [58.1, 57.9], "eth": [11.0, 11.1], "alt": [41.9, 42.1], "alt_ns": 35.0,
      "cap": [2_900_000_000_000, 2_877_000_000_000], "usdt": 5.6, "hist": [], "by": "CoinMarketCap", "at": 0}


class DigestMarketTest(unittest.TestCase):
    """Капитализация и доминация в разделе «Рынок» — из кэша вкладки
    (wt_mcap.mcap_data): выпуск сам в CoinMarketCap не ходит."""

    def market(self, mc, waits=None, rows=None, fdays=None):
        def fg(wait=None):
            (waits if waits is not None else []).append(("fng", wait))
            return {"ok": True, "days": fdays} if fdays else {}

        def dom(wait=None):
            (waits if waits is not None else []).append(("dom", wait))
            return {"ok": True, "rows": rows} if rows else {}

        def mcap(wait=None):
            (waits if waits is not None else []).append(("mcap", wait))
            return mc
        with mock.patch.object(api, "fng_data", fg), mock.patch.object(api, "_dg_px", lambda p: None), \
                mock.patch.object(api, "dom_data", dom), mock.patch.object(api, "mcap_data", mcap), \
                mock.patch.object(api.wt_mcap, "_fetch", side_effect=AssertionError("сеть")):
            return api._dg_market()

    def test_issue_waits_for_a_cold_build_longer_than_a_person(self):
        # Сразу после перезапуска ответа нет: человеку модули ждут секунды
        # (COLD_WAIT), выпуск — дольше, иначе раздел пропал бы на весь день.
        waits: list = []
        self.market(MC, waits)
        self.assertEqual(waits, [("fng", api.DG_COLD_WAIT), ("dom", api.DG_COLD_WAIT), ("mcap", api.DG_COLD_WAIT)])
        self.assertGreater(api.DG_COLD_WAIT, max(api.wt_dom.COLD_WAIT, api.wt_mcap.COLD_WAIT, api.wt_fng.COLD_WAIT))

    def test_fear_and_greed_only_while_its_last_day_is_recent(self):
        # alternative.me замолчал — выпуск за выпуском не повторяет старый
        # индекс как сегодняшний. Последний день индекса — сегодняшний.
        today = api.now() // 86400 * 86400
        for age, shown in ((0, True), (api.DG_FNG_DAYS, True), (api.DG_FNG_DAYS + 1, False)):
            last = today - age * 86400
            fdays = [[last - (9 - i) * 86400, 40 + i, 0, 0] for i in range(10)]
            got = self.market({"ok": False}, fdays=fdays)
            if shown:
                self.assertEqual(got["fng"], {"v": 49, "d1": 1, "d7": 7}, age)
            else:
                self.assertNotIn("fng", got, age)

    def test_altseason_index_only_while_its_last_day_is_recent(self):
        today = api.now() // 86400 * 86400
        for age, shown in ((1, True), (api.DG_ALT_DAYS, True), (api.DG_ALT_DAYS + 1, False)):
            last = today - age * 86400
            rows = [[last - 86400, 40, 1.0, 0.03, 80_000, 100], [last, 47, 1.0, 0.03, 80_000, 100]]
            got = self.market({"ok": False}, rows=rows)
            if shown:
                self.assertEqual(got["alt"], {"v": 47, "d1": 7}, age)
            else:
                self.assertNotIn("alt", got, age)

    def test_cap_and_dominance_come_from_the_tab_cache(self):
        got = self.market(MC)
        self.assertEqual(got["cap"], {"v": 2_900_000_000_000, "ch": 0.8})
        self.assertEqual(got["dom"], {"btc": 58.1, "d1": 0.2, "eth": 11.0})

    def test_no_data_or_no_yesterday_leaves_the_cell_out(self):
        self.assertEqual(self.market({"ok": False, "error": "no_key"}), {})
        part = self.market({**MC, "cap": [2_900_000_000_000, None], "btc": [58.1, None]})
        self.assertNotIn("cap", part)
        self.assertNotIn("dom", part)

    def test_channel_does_not_carry_coinmarketcap_numbers(self):
        # Данные CoinMarketCap — только внутри приложения (лицензия: в своём
        # продукте, не отдельной рассылкой): пост и картинки канала их не берут.
        it = {"v": 2, "to": DAY + 86_400, "sig": [], "mkt": {"btc": {"px": 82_016, "ch": 1.2}}}
        with_cmc = {**it, "mkt": {**it["mkt"], "cap": {"v": 2.9e12, "ch": 0.8}, "dom": {"btc": 58.1, "d1": 0.2, "eth": 11.0}}}
        for lang in ("en", "ru"):
            self.assertEqual(dgi.caption(with_cmc, lang), dgi.caption(it, lang))
        with open(os.path.join(ROOT, "wt_digest_img.py"), encoding="utf-8") as f:
            src = f.read()
        for k in ('"cap"', '"dom"', "'cap'", "'dom'"):
            self.assertNotIn(k, src)

    def test_app_names_coinmarketcap_next_to_the_cells(self):
        with open(os.path.join(ROOT, "src/screens/DigestMore.tsx"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn("m.cap || m.dom ? <> <CmcBy lang={lang} /></> : null", src)


if __name__ == "__main__":
    unittest.main()
