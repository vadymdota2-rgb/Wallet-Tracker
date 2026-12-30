"""Атаки на макро-глобус (wt_macro.py): npm test.

Модель угрозы — как у календаря: ответ ОЭСР подменён. Он не должен: увести
сервер на чужой или внутренний адрес (SSRF), уронить сборку, держать поток
часами, подделать журнал, протащить свой текст или чужую страну в ответ, а
копия рядов на диске — подсунуть мусор. Сетевые проверки — на настоящем HTTP-сервере на 127.0.0.1, через ту
же «открывалку», что в бою (адрес пропускается подменой _allowed).
"""
import contextlib
import gzip
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import ClassVar
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))
import macro_fake as fake  # noqa: E402

import whale_api as api  # noqa: E402 — маршрут /api/macro через настоящий обработчик
import wt_macro as cal  # noqa: E402 — модуль лежит в корне репозитория


class Evil(BaseHTTPRequestHandler):
    """Злой источник: перенаправляет, цедит по байту, шлёт мегабайты, падает."""

    hits: ClassVar[list[str]] = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        Evil.hits.append(self.path)
        if self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "/secret")
            self.end_headers()
        elif self.path == "/drip":
            self.send_response(200)
            self.send_header("Content-Length", "1000")
            self.end_headers()
            with contextlib.suppress(OSError):
                for _ in range(1000):
                    self.wfile.write(b"1")
                    self.wfile.flush()
                    time.sleep(0.05)
        elif self.path == "/huge":
            self.send_response(200)
            self.end_headers()
            with contextlib.suppress(OSError):
                self.wfile.write(b"9" * (3 << 20))
        elif self.path == "/boom":
            self.send_response(500)
            self.end_headers()
        else:
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")


class NetTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), Evil)
        cls.srv.daemon_threads = True
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        self.err = io.StringIO()
        for p in (mock.patch("sys.stderr", self.err), mock.patch.object(cal, "_allowed", lambda u: u.startswith(self.base))):
            p.start()
            self.addCleanup(p.stop)
        Evil.hits.clear()

    def test_plain_answer(self):
        self.assertEqual(cal._fetch(self.base + "/ok", 100), b"ok")
        # Ровно в предел — ещё ответ.
        self.assertEqual(cal._fetch(self.base + "/ok", 2), b"ok")
        self.assertIsNone(cal._fetch(self.base + "/ok", 1))

    def test_redirect_is_not_followed(self):
        self.assertIsNone(cal._fetch(self.base + "/redirect", 100))
        self.assertEqual(Evil.hits, ["/redirect"])
        self.assertIn("HTTP 302", self.err.getvalue())

    def test_drip_is_cut_by_the_deadline(self):
        with mock.patch.object(cal, "HOP", 0.5):
            t0 = time.monotonic()
            self.assertIsNone(cal._fetch(self.base + "/drip", 10_000))
            self.assertLess(time.monotonic() - t0, 3)
        self.assertIn("не уложился в 0 с", self.err.getvalue())

    def test_huge_answer_is_cut(self):
        self.assertIsNone(cal._fetch(self.base + "/huge", 1 << 20))
        self.assertIn(f"ответ больше {1 << 20} байт", self.err.getvalue())

    def test_server_error_and_silence(self):
        self.assertIsNone(cal._fetch(self.base + "/boom", 100))
        self.assertIn("HTTP 500", self.err.getvalue())
        with mock.patch.object(cal, "_allowed", lambda u: True):
            self.assertIsNone(cal._fetch("http://127.0.0.1:1/x", 100))
        self.assertIn("127.0.0.1: URLError", self.err.getvalue())
        # Только тип ошибки: в её тексте мог бы оказаться заголовок запроса.
        self.assertNotIn("refused", self.err.getvalue())
        self.assertNotIn("Errno", self.err.getvalue())

    def test_no_time_left_no_request(self):
        cal._dl.at = time.monotonic() - 1
        try:
            self.assertIsNone(cal._fetch(self.base + "/ok", 100))
        finally:
            cal._dl.at = 0.0
        self.assertEqual(Evil.hits, [])

    def test_proxy_from_the_environment_is_ignored(self):
        with mock.patch.dict(os.environ, {"http_proxy": "http://127.0.0.1:1", "HTTP_PROXY": "http://127.0.0.1:1"}):
            self.assertEqual(cal._fetch(self.base + "/ok", 100), b"ok")


class AddressTest(unittest.TestCase):
    def test_only_https_to_known_hosts(self):
        for name, (url, _) in cal.SOURCES.items():
            self.assertTrue(cal._allowed(url(fake.NOW)), name)
        for bad in ("http://sdmx.oecd.org/x", "https://sdmx.oecd.org.evil.com/x", "https://evil.com/sdmx.oecd.org",
                    "https://user:pw@sdmx.oecd.org/x", "https://sdmx.oecd.org:8443/x", "https://sdmx.oecd.org:abc/x",
                    "ftp://sdmx.oecd.org/x", "file:///etc/passwd", "https://127.0.0.1/", "https://[::1]/", "//sdmx.oecd.org/x",
                    "https://sdmx.oecd.org\n.evil/x", "https://[bad/x", "https://www.oecd.org/x",
                    "http://api.worldbank.org/v2", "https://ec.europa.eu.evil.com/x", "https://worldbank.org/x",
                    "https://api.worldbank.org@evil.com/x", "http://rplumber.ilo.org/data", "https://ilo.org/x",
                    "https://rplumber.ilo.org.evil.com/x", "https://www.ilo.org/x"):
            self.assertFalse(cal._allowed(bad), bad)
        self.assertIsNone(cal._fetch("https://evil.com/", 10))


class TextTest(unittest.TestCase):
    def test_log_is_one_clean_line(self):
        err = io.StringIO()
        with mock.patch("sys.stderr", err):
            cal._log("a\nb\x1b[31mc" + "x" * 1000)
        line = err.getvalue()
        self.assertEqual(line.count("\n"), 1)
        self.assertNotIn("\x1b", line)
        self.assertTrue(line.startswith("macro: "))
        self.assertLessEqual(len(line), len("macro: ") + cal.LOG_MAX + 1)
        closed = io.StringIO()
        closed.close()
        with mock.patch("sys.stderr", closed):
            cal._log("журнал закрыт")  # не падает

    def test_reply_has_only_our_codes_and_numbers(self):
        # Подменённый CSV: чужие коды, текст и разметка в полях — в ответ не попадает ничего, кроме наших кодов и чисел.
        evil = fake.csv_bytes([("<script>", "M", "LI", "2026-11", "100"), ("USA", "M", "LI", "2026-11<b>", "100"),
                               ("USA", "M", "LI<b>", "2026-11", "100"), ("USA\u202e", "M", "LI", "2026-11", "100"),
                               ("USA", "M", "LI", "2026-11", "100 OR 1=1"),
                               ("USA", "M", "LI", "\u0662\u0660\u0662\u0666-11", "100")], measure=True)
        self.assertEqual(cal.parse_oecd(evil, "cli"), {})
        # То же у Евростата и Всемирного банка: разметка и чужие коды — мимо.
        evil_e = fake.jsonstat([("<b>", "2026-11", 1.0), ("FR\u202e", "2026-11", 1.0), ("FR", "2026-11<b>", 1.0),
                                ("FR", "2026-11", "1<b>")])
        self.assertEqual(cal.parse_estat(evil_e, "cpi"), {})
        evil_w = fake.wb_json([("<script>", "2026M07", 1.0), ("USA", "2026M07<b>", 1.0), ("USA", "2026M07", "1 OR 1"),
                              ("USA", "\u0662\u0660\u0662\u0666M07", 1.0)])
        self.assertEqual(cal.parse_wb(evil_w, "cpi"), {})
        evil_i = fake.ilo_csv([("<script>", "2026M07", "1", ""), ("USA", "2026M07<b>", "1", ""), ("USA", "2026M07", "1 OR 1", ""),
                               ("USA\u202e", "2026M07", "1", ""), ("USA", "\u0662\u0660\u0662\u0666M07", "1", "")])
        self.assertEqual(cal.parse_ilo(evil_i, "une"), {})
        with mock.patch.object(cal, "_now", lambda: fake.NOW), mock.patch.object(cal, "_fetch", fake.Net().fetch), \
                mock.patch("sys.stderr", io.StringIO()):
            cal._st = cal._State()
            r = cal.build()
        for code, c in r["countries"].items():
            self.assertIn(code, cal.COUNTRIES)
            self.assertIn(c["c"], ("g", "y", "r", "n"))
            for key in ("x", "xl", "xm"):
                self.assertTrue(key not in c or type(c[key]) is int, c)
            for k, ind in c["i"].items():
                self.assertIn(k, cal.IND)
                self.assertIn(ind["s"], cal.SRC_ORDER)
                self.assertTrue(all(type(ind[x]) is float for x in ("v", "p", "m", *(("l", "n") if "l" in ind else ()))), ind)
                self.assertRegex(ind["at"], r"^\d{4}-(\d{2}|Q[1-4])$")
        json.dumps(r, allow_nan=False)

    def test_huge_answers_do_not_hang(self):
        rows = [("USA", "M", "LI", "2026-11", "100")] * 200_000
        t0 = time.monotonic()
        cal.parse_oecd(fake.csv_bytes(rows, measure=True), "cli")
        cal.parse_wb(fake.wb_json([("USA", "2026M07", 1.0)] * 100_000), "cpi")
        cal.parse_estat(fake.jsonstat([("FR", f"{2000 + k // 12}-{k % 12 + 1:02d}", 1.0) for k in range(300)] * 200), "cpi")
        self.assertLess(time.monotonic() - t0, 10)
        # Набор Евростата с огромным заявленным размером — без огромных списков в памяти.
        big = json.dumps({"id": ["geo", "time"], "size": [10**9, 10**9], "value": {"5": 1.0},
                          "dimension": {"geo": {"category": {"index": {"FR": 0}}},
                                        "time": {"category": {"index": {"2026-11": 5}}}}}).encode()
        self.assertEqual(cal.parse_estat(big, "cpi"), {("FRA", "cpi", "M", "estat"): {2026 * 12 + 10: 1.0}})

    def test_series_take_bounded_numbers_only(self):
        # Число вне пределов показателя (1e9 % безработицы) — мимо, у всех источников.
        self.assertEqual(cal.parse_wb(fake.wb_json([("USA", "2026M07", 1e9)]), "une"), {})
        self.assertEqual(cal.parse_estat(fake.jsonstat([("FR", "2026-11", -1.0)]), "une"), {})
        self.assertEqual(cal.yoy({("USA", "ip", "M", "wb"): {0: 1.0, 12: 1e12}}, "ip"), {})


class HostileJsonTest(unittest.TestCase):
    def test_hostile_json_is_rejected_fast_without_raising(self):
        t0 = time.monotonic()
        for raw in (b"[" * 200_000, b'{"a":' * 100_000, b"1" * 10_000, b"[" + b"1e999," * 1000 + b"1]",
                    b'{"id": ["geo", "time"], "size": [2, 2], "value": {"0": 1e999}, "dimension": 1}',
                    b"\xef\xbb\xbf[{}, []]", b'"' + b"\\u0000" * 100_000 + b'"'):
            self.assertEqual(cal.parse_estat(raw, "cpi"), {}, raw[:30])
            self.assertEqual(cal.parse_wb(raw, "cpi"), {}, raw[:30])
            self.assertEqual(cal.parse_oecd(raw, "cpi"), {}, raw[:30])
        self.assertLess(time.monotonic() - t0, 10)


class RouteTest(unittest.TestCase):
    """/api/macro через настоящий обработчик whale_api — как у ETF, страха и
    жадности и доминации (_json_public): бесплатно, без параметров, готовые
    байты, сжатие один раз, ETag и «304», удачный ответ — без строки в журнал."""

    def setUp(self):
        api._PUBLIC.pop("macro", None)
        self.addCleanup(api._PUBLIC.pop, "macro", None)

    def get(self, reply: dict, path: str = "/api/macro", head: str = "") -> tuple[int, dict, bytes, str]:
        h = api.Handler.__new__(api.Handler)
        h.rfile = io.BytesIO(f"GET {path} HTTP/1.1\r\nHost: x\r\nX-Api-Key: k\r\n{head}\r\n".encode())
        h.wfile = io.BytesIO()
        h.client_address, h.request, h.close_connection = ("127.0.0.1", 1), None, True
        h.server = mock.Mock()
        with mock.patch.object(api, "macro_data", lambda: reply), mock.patch.object(api, "API_KEY", "k"), \
                mock.patch.object(api.sys, "stderr", io.StringIO()) as err, mock.patch("sys.stdout", io.StringIO()):
            h.handle_one_request()
        top, _, raw = h.wfile.getvalue().partition(b"\r\n\r\n")
        lines = top.decode().split("\r\n")
        hdr = dict(x.split(": ", 1) for x in lines[1:])
        return int(lines[0].split()[1]), hdr, raw, err.getvalue()

    def test_route_is_free_and_takes_nothing_from_outside(self):
        reply = {"ok": True, "at": 1_800_000_000, "countries": {}}
        for path, head in (("/api/macro", ""), ("/api/macro?country=<b>&x=1", ""), ("/macro", "X-Telegram-Init-Data: junk\r\n")):
            code, _, raw, _ = self.get(reply, path, head)
            self.assertEqual((code, json.loads(raw)), (200, reply), path)
        self.assertNotIn("/api/macro", api.PAID_PATHS)

    def test_ready_bytes_etag_304_gzip_and_quiet_log(self):
        with mock.patch.object(cal, "_now", lambda: fake.NOW), mock.patch.object(cal, "_fetch", fake.Net().fetch), \
                mock.patch("sys.stderr", io.StringIO()):
            cal._st = cal._State()
            reply = cal.build()
        self.addCleanup(setattr, cal, "_st", cal._State())
        code, hdr, raw, log = self.get(reply)
        self.assertEqual((code, json.loads(raw)), (200, reply))
        self.assertEqual(hdr["Cache-Control"], "private, no-cache")
        self.assertEqual(hdr["Vary"], "Accept-Encoding")
        self.assertNotIn("/api/macro", log)                      # удачный ответ пишет nginx, не API
        tag = hdr["ETag"]
        code, hdr2, raw2, _ = self.get(reply, head=f"If-None-Match: {tag}\r\n")
        self.assertEqual((code, raw2, hdr2["ETag"]), (304, b"", tag))    # та же копия — без тела
        code, hdr3, gz, _ = self.get(reply, head="Accept-Encoding: gzip\r\n")
        self.assertEqual((code, hdr3["Content-Encoding"]), (200, "gzip"))
        self.assertEqual(json.loads(gzip.decompress(gz)), reply)
        self.assertLess(len(gz), len(raw) // 4)                     # сжатый — вчетверо меньше
        # «Нет данных» — тот же путь; причину сбоя пишет сам модуль («macro: …»).
        code, _, raw, _ = self.get({"ok": False, "error": "no_data"})
        self.assertEqual((code, json.loads(raw)), (200, {"ok": False, "error": "no_data"}))

    def test_hundred_thousand_requests_encode_once(self):
        # Нагрузка: тот же объект ответа из кэша модуля — JSON и сжатие один
        # раз на сборку, а не на каждого человека.
        reply = {"ok": True, "at": 1_800_000_000, "countries": {"USA": {"c": "n", "i": {}}}}
        with mock.patch.object(api.json, "dumps", wraps=json.dumps) as dumps, \
                mock.patch.object(api.gzip, "compress", wraps=gzip.compress) as comp:
            t0 = time.monotonic()
            for n in range(100_000):
                h = api.Handler.__new__(api.Handler)
                h.headers = {"Accept-Encoding": "gzip"} if n % 2 else {}
                h.wfile = io.BytesIO()
                h.send_response = h.send_header = lambda *a, **k: None  # type: ignore[method-assign]
                h.end_headers = h._cors = lambda: None  # type: ignore[method-assign]
                h._json_public("macro", reply)
            took = time.monotonic() - t0
        self.assertEqual((dumps.call_count, comp.call_count), (1, 1))
        self.assertLess(took, 30)


class CopyTest(unittest.TestCase):
    def test_copy_has_only_series_no_secrets(self):
        d = tempfile.mkdtemp()
        try:
            cal._st = cal._State(dir=d, loaded=True)
            cal._st.src["oecd_cli"] = (0.0, {("USA", "cli", "M", "oecd"): {24322: 100.5}}, 1799582400)
            cal._save()
            with open(os.path.join(d, cal.SAVED), encoding="utf-8") as f:
                body = json.load(f)
            # Ряды и когда скачаны — больше ничего.
            self.assertEqual(body, {"oecd_cli": {"USA|cli|M|oecd": {"24322": 100.5}}, "_at": {"oecd_cli": 1799582400}})
            self.assertEqual(os.listdir(d), [cal.SAVED])  # временный файл не остался
        finally:
            shutil.rmtree(d, True)
            cal._st = cal._State()

    def test_now_is_the_real_clock(self):
        self.assertLessEqual(abs(cal._now() - time.time()), 2)


if __name__ == "__main__":
    unittest.main()
