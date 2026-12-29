"""Атаки на календарь (wt_calendar.py): npm test.

Модель угрозы — как у «Страха и жадности»: источник (ведомство, биржа)
взломан или ответ подменён. Он не должен: увести сервер на чужой или
внутренний адрес (SSRF), уронить сборку или сжечь процессор хитрым JSON,
держать поток часами, подделать журнал, протащить ссылку на чужой сайт или
свой текст в название макро-события, а копия расписаний на диске — подсунуть
мусор. Сетевые проверки — на настоящем HTTP-сервере на 127.0.0.1, через ту
же «открывалку», что в бою (адрес пропускается подменой _allowed).
"""
import contextlib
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
import calendar_fake as fake  # noqa: E402

import wt_calendar as cal  # noqa: E402 — модуль лежит в корне репозитория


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
        for good in (cal.BLS_URL, cal.ECB_URL, cal.FED_URL, cal.OKX_URL + "x", cal.BYBIT_URL + "x"):
            self.assertTrue(cal._allowed(good), good)
        for bad in ("http://www.bls.gov/x", "https://www.bls.gov.evil.com/x", "https://evil.com/www.bls.gov",
                    "https://user:pw@www.bls.gov/x", "https://www.bls.gov:8443/x", "https://www.bls.gov:abc/x",
                    "ftp://www.bls.gov/x", "file:///etc/passwd", "https://127.0.0.1/", "https://[::1]/", "//www.bls.gov/x",
                    "https://www.bls.gov\n.evil/x", "https://[bad/x"):
            self.assertFalse(cal._allowed(bad), bad)
        self.assertIsNone(cal._fetch("https://evil.com/", 10))

    def test_links_only_to_the_exchange(self):
        for good in ("https://www.okx.com/en-us/help/x", "https://announcements.bybit.com/en/article/x"):
            self.assertEqual(cal._link(good), good)
        for bad in ("http://www.okx.com/x", "https://okx.com.evil/x", "javascript:alert(1)", "https://evil.com/okx.com",
                    "https://u@www.okx.com/x", "https://www.okx.com:81/x", "https://www.okx.com:abc/x",
                    "https://www.okx.com/\n", "https://[bad", "x" * 401, 5, None, ["https://www.okx.com/"]):
            self.assertEqual(cal._link(bad), "", bad)


class TextTest(unittest.TestCase):
    def test_titles_are_clean_text(self):
        self.assertEqual(cal._title("A\x00B\u202e\nC&amp;D   E"), "A B C&D E")
        self.assertEqual(len(cal._title("x" * 1000)), cal.TITLE_MAX)
        self.assertEqual(cal._title(5), "")
        self.assertEqual(cal._title(None), "")

    def test_log_is_one_clean_line(self):
        err = io.StringIO()
        with mock.patch("sys.stderr", err):
            cal._log("a\nb\x1b[31mc" + "x" * 1000)
        line = err.getvalue()
        self.assertEqual(line.count("\n"), 1)
        self.assertNotIn("\x1b", line)
        self.assertLessEqual(len(line), len("calendar: ") + cal.LOG_MAX + 1)
        closed = io.StringIO()
        closed.close()
        with mock.patch("sys.stderr", closed):
            cal._log("журнал закрыт")  # не падает

    def test_json_without_nan_or_deep_nesting(self):
        self.assertIsNone(cal._json(b'{"a": NaN}'))
        self.assertIsNone(cal._json(b'[Infinity]'))
        self.assertIsNone(cal._json(b"[" * 100_000 + b"]" * 100_000))
        self.assertIsNone(cal._json(b"\xff\xfe"))
        self.assertIsNone(cal._json(b""))
        self.assertIsNone(cal._json(None))
        self.assertEqual(cal._json(b'{"a": 1}'), {"a": 1})

    def test_times_must_be_plausible(self):
        self.assertEqual(cal._ms("1799000000000"), 1799000000)
        self.assertEqual(cal._ms(1799000000000), 1799000000)
        for bad in (True, 1.7e12, "1e12", "-1799000000000", 0, 10**20, "1799000000000x", None):
            self.assertEqual(cal._ms(bad), 0, bad)

    def test_macro_titles_are_never_the_sources_text(self):
        evil = fake.bls_ics([("Consumer Price Index", "20270113T083000"),
                             ("<img src=x onerror=alert(1)>", "20270113T083000")]).decode()
        evs = cal.parse_bls(evil.replace("UID:0@example", "UID:<script>"))
        self.assertEqual([e["title"] for e in evs], [cal.MACRO_NAMES["cpi"]])
        self.assertTrue(all(set(e) <= {"k", "t", "cc", "m", "title", "imp", "src", "tent", "day"} for e in evs))

    def test_numbers_from_the_server_modules_are_checked(self):
        for v in (float("nan"), float("inf"), -1, True, "5", None, 1e30):
            self.assertIsNone(cal._num(v, 1e13), v)
        self.assertEqual(cal._num(5, 10), 5.0)


class CopyTest(unittest.TestCase):
    def test_copy_must_look_like_ours(self):
        good = {"k": "macro", "t": fake.ts(2027, 1, 13, 13, 30), "cc": "USD", "m": "cpi",
                "title": cal.MACRO_NAMES["cpi"], "imp": "high", "src": "BLS"}
        self.assertTrue(cal._ev_ok(good))
        self.assertTrue(cal._ev_ok(dict(good, tent=True, day=True)))
        self.assertTrue(cal._ev_ok({"k": "fomc", "t": good["t"], "imp": "high"}))
        for bad in (dict(good, title="x"), dict(good, m="evil"), dict(good, t=True), dict(good, t=10),
                    dict(good, cc="RUB"), dict(good, imp="low"), dict(good, src="X"), dict(good, x=1),
                    dict(good, tent=False), dict(good, k="list"), {"k": "fomc", "t": good["t"], "imp": "high", "x": 1},
                    "x", None, []):
            self.assertFalse(cal._ev_ok(bad), bad)

    def test_copy_has_only_events_no_secrets(self):
        d = tempfile.mkdtemp()
        try:
            cal._st = cal._State(dir=d, loaded=True)
            cal._st.sched["boj"] = (0.0, [{"k": "macro", "t": fake.ts(2027, 1, 22, 3), "cc": "JPY", "m": "rate",
                                           "title": cal.MACRO_NAMES["rate"], "imp": "high", "src": "BOJ", "day": True}])
            with mock.patch.dict(os.environ, {cal.UA_ENV: "contact@example.com"}):
                cal._save()
            with open(os.path.join(d, cal.SAVED), encoding="utf-8") as f:
                body = f.read()
            self.assertNotIn("contact@example.com", body)
            self.assertEqual(list(json.loads(body)), ["boj"])
            self.assertEqual(os.listdir(d), [cal.SAVED])  # временный файл не остался
        finally:
            shutil.rmtree(d, True)
            cal._st = cal._State()

    def test_now_is_the_real_clock(self):
        self.assertLessEqual(abs(cal._now() - time.time()), 2)


if __name__ == "__main__":
    unittest.main()
