"""Атаки на модуль перекосов фандинга (wt_fund.py): npm test.

Модель угрозы — как у халвинга и страха и жадности: биржа (dYdX,
Lighter) взломана или ответ подменён. Она не должна: увести сервер на чужой
или внутренний адрес (SSRF), уронить разбор или сжечь процессор хитрым
JSON, держать поток дольше бюджета, подделать журнал, протащить свой текст
на экран (тикер — только латиница и цифры) или выдать сбой за ставку.
Сетевые проверки — на настоящем HTTP-сервере на 127.0.0.1, через ту же
«открывалку», что в бою.
"""
import contextlib
import io
import os
import socket
import ssl
import sys
import threading
import time
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import ClassVar
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import whale_api as api  # noqa: E402 — модули лежат в корне репозитория
import wt_fund as wf  # noqa: E402

NOW = 1_797_705_282


class Evil(BaseHTTPRequestHandler):
    """Злой источник: перенаправляет, цедит по байту, шлёт мегабайты."""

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
        elif self.path == "/slowhead":
            # Заголовки по байту: тайм-аут сокета — на каждый кусок, и без
            # срока на всё соединение поток ждал бы сколько угодно.
            with contextlib.suppress(OSError):
                for b in b"HTTP/1.1 200 OK\r\nX-Slow: " + b"a" * 1000:
                    self.wfile.write(bytes([b]))
                    self.wfile.flush()
                    time.sleep(0.05)
        elif self.path == "/huge":
            self.send_response(200)
            self.end_headers()
            with contextlib.suppress(OSError):
                self.wfile.write(b"9" * (5 << 20))
        else:
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"secret")


class Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class NetworkTest(unittest.TestCase):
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
        Evil.hits = []
        wf._st = wf._State()
        wf._dl.at = 0.0

    def local(self):
        """Пустить модуль на локальный злой сервер (в бою — только https и два адреса)."""
        return mock.patch.multiple(wf, HOSTS=frozenset({"127.0.0.1"}), SCHEMES=frozenset({"http"}))

    def test_only_https_to_known_hosts(self):
        for url in (wf.HL_URL, wf.DYDX_URL, wf.LIGHTER_RATES_URL, wf.LIGHTER_BOOKS_URL):
            self.assertTrue(wf._allowed(url), url)
        for url in ("http://indexer.dydx.trade/v4/perpetualMarkets", "https://169.254.169.254/latest/meta-data/",
                    "https://127.0.0.1/", "https://localhost/", "https://[::1]/", "https://dydx.trade/",
                    "https://indexer.dydx.trade.evil.com/", "https://evil.com/indexer.dydx.trade",
                    "https://evil.com#@indexer.dydx.trade", "https://user@indexer.dydx.trade/",
                    "https://user:pw@mainnet.zklighter.elliot.ai/", "file:///etc/passwd", "ftp://indexer.dydx.trade/",
                    "https://api.prod.paradex.trade/v1/markets/summary?market=ALL",
                    "https://fapi.binance.com/fapi/v1/premiumIndex", "https://www.okx.com/api/v5/public/funding-rate",
                    "https://api.coingecko.com/api/v3/derivatives", "https://api.orderly.org/v1/public/futures",
                    "https://fapi.asterdex.com/fapi/v1/premiumIndex", "https://[", "", "indexer.dydx.trade/v4"):
            self.assertFalse(wf._allowed(url), url)

    def test_forbidden_url_never_reaches_the_network(self):
        with mock.patch.object(wf._opener, "open", side_effect=AssertionError("ушло в сеть")) as op:
            for url in ("https://169.254.169.254/", "http://indexer.dydx.trade/", "https://evil.com/"):
                self.assertIsNone(wf._fetch(url, 100))
            op.assert_not_called()

    def test_redirect_is_not_followed(self):
        with self.local():
            self.assertIsNone(wf._fetch(f"{self.base}/redirect", 1000))
        self.assertEqual(Evil.hits, ["/redirect"])

    def test_opener_checks_certificates_and_has_no_redirects(self):
        https = [h for h in wf._opener.handlers if isinstance(h, urllib.request.HTTPSHandler)]
        self.assertEqual(len(https), 1)
        ctx = https[0]._context
        self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(ctx.check_hostname)
        self.assertGreaterEqual(ctx.minimum_version, ssl.TLSVersion.TLSv1_2)
        redirects = [h for h in wf._opener.handlers if isinstance(h, urllib.request.HTTPRedirectHandler)]
        self.assertTrue(redirects)
        self.assertTrue(all(isinstance(h, wf._NoRedirect) for h in redirects))

    def test_connection_only_to_known_hosts(self):
        with self.assertRaises(OSError):
            wf._connect(("evil.com", 443), 1.0)

    def test_slow_drip_is_cut_by_the_deadline(self):
        with self.local(), mock.patch.object(wf, "HOP", 0.4):
            t0 = time.monotonic()
            self.assertIsNone(wf._fetch(f"{self.base}/drip", 10_000))
            self.assertLess(time.monotonic() - t0, 1.5)

    # Сеть — как у халвинга (ревизия 20.12.2026).

    def test_slow_headers_are_cut_by_the_deadline(self):
        logs = []
        with self.local(), mock.patch.object(wf, "HOP", 0.4), mock.patch.object(wf, "_log", logs.append):
            t0 = time.monotonic()
            self.assertIsNone(wf._fetch(f"{self.base}/slowhead", 10_000))
            # Заголовки шли бы 50 секунд; срок — 0,4 с на весь запрос.
            self.assertLess(time.monotonic() - t0, 1.5)
        self.assertTrue(logs)
        self.assertIsNone(wf._dl.cuts)  # сторож снят, копия сокета закрыта

    def test_silent_dns_is_cut_by_the_deadline(self):
        def hang(*_a, **_k):
            time.sleep(5)
            raise OSError("поздно")
        logs = []
        with self.local(), mock.patch.object(wf, "HOP", 0.3), mock.patch.object(wf.socket, "getaddrinfo", hang), \
                mock.patch.object(wf, "_log", logs.append):
            t0 = time.monotonic()
            self.assertIsNone(wf._fetch(f"{self.base}/ok", 100))
            self.assertLess(time.monotonic() - t0, 1.0)
        self.assertIn("DNS", " ".join(logs))

    def test_address_without_socket_support_moves_to_the_next(self):
        real = wf.socket.socket
        made = []

        def flaky(*a, **k):
            made.append(a)
            if len(made) == 1:
                raise OSError(97, "Address family not supported by protocol")
            return real(*a, **k)

        addr = (wf.socket.AF_INET, wf.socket.SOCK_STREAM, 6, "", ("127.0.0.1", self.srv.server_address[1]))
        with self.local(), mock.patch.object(wf.socket, "getaddrinfo", lambda *a, **k: [addr, addr]), \
                mock.patch.object(wf.socket, "socket", flaky):
            self.assertEqual(wf._fetch(f"{self.base}/ok", 100), b"secret")
        self.assertGreaterEqual(len(made), 2)

    def test_watch_is_released_after_a_good_answer(self):
        socks, watches = [], []
        real = wf._watch

        def spy(sock, end):
            real(sock, end)
            socks.append(sock)
            watches.append(wf._dl.cuts[-1][1])
        with self.local(), mock.patch.object(wf, "_watch", spy):
            self.assertEqual(wf._fetch(f"{self.base}/ok", 100), b"secret")
        self.assertIsNone(wf._dl.cuts)
        # Копия сокета для сторожа закрыта явно, само соединение — тоже.
        self.assertEqual((len(socks), len(watches)), (1, 1))
        self.assertEqual((watches[0].fileno(), socks[0].fileno()), (-1, -1))

    def test_closed_port_is_just_no_data(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        with self.local(), mock.patch.object(wf, "_log", lambda _m: None):
            self.assertIsNone(wf._fetch(f"http://127.0.0.1:{port}/", 100))

    def test_log_never_breaks_the_module(self):
        dead = io.StringIO()
        dead.close()
        with mock.patch("sys.stderr", dead):
            wf._log("журнал закрыт")  # не падает

    def test_thread_start_failure_does_not_stick(self):
        # Потоков у процесса не осталось: круг не падает, биржа ждёт следующего.
        logs = []
        wf._jobs.clear()
        with mock.patch.object(wf.threading.Thread, "start", side_effect=RuntimeError("no threads")), \
                mock.patch.object(wf, "_log", logs.append):
            self.assertEqual(wf.pull_all(), 0)
        self.assertEqual(wf._jobs, {})
        self.assertIn("hl: поток не запустился: no threads", logs)

    def test_huge_body_is_rejected_not_cut(self):
        with self.local():
            self.assertIsNone(wf._fetch(f"{self.base}/huge", 100_000))

    def test_chunks_stop_one_byte_past_the_limit(self):
        sizes = []

        class Counting(Resp):
            def read1(self, n=-1):
                sizes.append(n)
                return super().read1(n)

        with mock.patch.object(wf._opener, "open", lambda req, timeout=0: Counting(b"x" * 300_000)):
            self.assertIsNone(wf._fetch(wf.DYDX_URL, 140_000))
        self.assertTrue(all(0 < n <= wf.CHUNK for n in sizes))
        self.assertEqual(sum(sizes), 140_001)
        with mock.patch.object(wf._opener, "open", lambda req, timeout=0: Resp(b"x" * 140_000)):
            self.assertEqual(len(wf._fetch(wf.DYDX_URL, 140_000)), 140_000)

    def test_spent_budget_never_reaches_the_network(self):
        with mock.patch.object(wf._opener, "open", side_effect=AssertionError("ушло в сеть")) as op:
            wf._dl.at = time.monotonic() + wf.MIN_LEFT / 2
            try:
                self.assertIsNone(wf._fetch(wf.DYDX_URL, 100))
            finally:
                wf._dl.at = 0.0
            op.assert_not_called()

    def test_one_venue_has_one_budget_for_all_its_requests(self):
        # Биржа зависла: круг по ней кончается за BUDGET, а не за сумму HOP её запросов.
        seen = []

        def slow(req, timeout=0):
            seen.append(timeout)
            time.sleep(timeout)
            raise TimeoutError

        with mock.patch.multiple(wf, BUDGET=0.7, HOP=0.5, _log=lambda m: None), \
                mock.patch.object(wf._opener, "open", slow):
            t0 = time.monotonic()
            self.assertFalse(wf.pull("lighter"))
            took = time.monotonic() - t0
        self.assertLess(took, 1.0)
        self.assertAlmostEqual(seen[0], 0.5, delta=0.01)
        self.assertEqual(wf._dl.at, 0.0)

    def test_failed_request_says_why_in_the_log(self):
        logs = []
        with mock.patch.object(wf._opener, "open", side_effect=TimeoutError("timed out")), \
                mock.patch.object(wf, "_log", logs.append):
            self.assertIsNone(wf._fetch(wf.DYDX_URL, 100))
        self.assertEqual(logs, ["indexer.dydx.trade: TimeoutError: timed out"])
        logs = []
        with mock.patch.object(wf._opener, "open", lambda req, timeout=0: Resp(b"x" * 5000)), \
                mock.patch.object(wf, "_log", logs.append):
            self.assertIsNone(wf._fetch(wf.LIGHTER_RATES_URL, 4096))
        self.assertEqual(logs, ["mainnet.zklighter.elliot.ai: ответ больше 4096 байт"])
        clock = iter([0.0, 100.0])  # начало запроса; конец ответа — уже после срока
        logs = []
        with mock.patch.object(wf._opener, "open", lambda req, timeout=0: Resp(b"x" * 10)), \
                mock.patch.object(wf.time, "monotonic", lambda: next(clock, 100.0)), \
                mock.patch.object(wf, "_log", logs.append):
            self.assertIsNone(wf._fetch(wf.DYDX_URL, 4096))
        self.assertEqual(logs, [f"indexer.dydx.trade: не уложился в {wf.HOP:.0f} с"])
        logs = []
        with mock.patch.object(wf._opener, "open", lambda req, timeout=0: Resp(b"{}")), \
                mock.patch.object(wf, "_log", logs.append):
            self.assertEqual(wf._fetch(wf.DYDX_URL, 4096), b"{}")
        self.assertEqual(logs, [])

    def test_post_only_with_our_body_and_json_type(self):
        seen = []

        def opener(req, timeout=0):
            seen.append((req.get_method(), req.data, req.get_header("Content-type"), req.get_header("Accept-encoding")))
            return Resp(b"[]")
        with mock.patch.object(wf._opener, "open", opener):
            wf._fetch(wf.HL_URL, 4096, wf.HL_BODY)
            wf._fetch(wf.DYDX_URL, 4096)
        self.assertEqual(seen, [("POST", wf.HL_BODY, "application/json", "identity"), ("GET", None, None, "identity")])

    def test_log_line_cannot_be_forged(self):
        err = io.StringIO()
        with mock.patch.object(wf.sys, "stderr", err):
            wf._log("ok\nfund: поддельная строка\r\x1b[31m" + "x" * 1000)
        line = err.getvalue()
        self.assertEqual(line.count("\n"), 1)
        self.assertNotIn("\x1b", line)
        self.assertLessEqual(len(line), len("fund: ") + wf.LOG_MAX + 1)

    def test_limits_fit_the_real_answers(self):
        # Настоящие ответы (19–20.12.2026): Hyperliquid 0,07 МБ, dYdX 0,17 МБ,
        # ставки Lighter 0,05 МБ, рынки Lighter 0,44 МБ — предел с запасом, но не безразмерный.
        for got, real in ((wf.HL_MAX, 0.07), (wf.DYDX_MAX, 0.17), (wf.LIGHTER_RATES_MAX, 0.05),
                          (wf.LIGHTER_BOOKS_MAX, 0.44)):
            self.assertGreaterEqual(got, real * 4 * (1 << 20))
            self.assertLessEqual(got, 16 << 20)


class ConnectTest(unittest.TestCase):
    """_connect: адреса источника по очереди, молчащий не съедает запрос."""

    @staticmethod
    def fake(dead: set[str]):
        """Подмена socket.socket: соединение с адресом из dead висит (тайм-аут)."""
        made = []

        class Sock:
            def __init__(self, family, _kind, _proto):
                self.family, self.timeouts, self.closed, self.addr = family, [], False, None
                made.append(self)

            def settimeout(self, t):
                self.timeouts.append(t)

            def connect(self, addr):
                self.addr = addr[0]
                if addr[0] in dead:
                    raise TimeoutError("timed out")

            def close(self):
                self.closed = True
        return Sock, made

    @staticmethod
    def infos(*ips):
        return [(socket.AF_INET6 if ":" in ip else socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 443)) for ip in ips]

    def test_silent_address_is_skipped_quickly_and_ipv4_goes_first(self):
        Sock, made = self.fake({"10.0.0.1"})
        with mock.patch.object(wf.socket, "getaddrinfo", return_value=self.infos("2001:db8::1", "10.0.0.1", "10.0.0.2")), \
                mock.patch.object(wf.socket, "socket", Sock):
            s = wf._connect(("indexer.dydx.trade", 443), 15.0)
        self.assertEqual([m.addr for m in made], ["10.0.0.1", "10.0.0.2"])  # IPv4 первыми, IPv6 не понадобился
        self.assertIs(s, made[1])
        self.assertTrue(made[0].closed)
        self.assertFalse(made[1].closed)
        # Соединение — не дольше CONNECT; дальше сокет живёт с тайм-аутом запроса.
        self.assertLessEqual(made[0].timeouts[0], wf.CONNECT)
        self.assertEqual(made[1].timeouts[-1], 15.0)

    def test_all_silent_raises_and_closes_everything(self):
        Sock, made = self.fake({"10.0.0.1", "10.0.0.2"})
        with mock.patch.object(wf.socket, "getaddrinfo", return_value=self.infos("10.0.0.1", "10.0.0.2")), \
                mock.patch.object(wf.socket, "socket", Sock), self.assertRaises(OSError):
            wf._connect(("indexer.dydx.trade", 443), 15.0)
        self.assertEqual(len(made), 2)
        self.assertTrue(all(m.closed for m in made))

    def test_no_time_left_no_more_tries(self):
        Sock, made = self.fake({"10.0.0.1", "10.0.0.2", "10.0.0.3"})
        # Конец бюджета, ожидание DNS, первая попытка, после неё — времени нет.
        clock = iter([0.0, 0.0, 0.0, 10.0])
        with mock.patch.object(wf.socket, "getaddrinfo", return_value=self.infos("10.0.0.1", "10.0.0.2", "10.0.0.3")), \
                mock.patch.object(wf.socket, "socket", Sock), \
                mock.patch.object(wf.time, "monotonic", lambda: next(clock, 10.0)), self.assertRaises(OSError):
            wf._connect(("indexer.dydx.trade", 443), 5.0)
        self.assertEqual(len(made), 1)

    def test_dns_error_is_passed_on_as_is(self):
        # Имени нет (NXDOMAIN) — та же ошибка, что и без отдельного потока DNS.
        err = socket.gaierror(-2, "Name or service not known")
        with mock.patch.object(wf.socket, "getaddrinfo", side_effect=err), self.assertRaises(socket.gaierror):
            wf._connect(("indexer.dydx.trade", 443), 1.0)

    def test_only_known_hosts(self):
        with mock.patch.object(wf.socket, "getaddrinfo", side_effect=AssertionError("в DNS не ходим")), \
                self.assertRaises(OSError):
            wf._connect(("evil.example", 443), 5.0)

    def test_requests_connect_through_it(self):
        with mock.patch.object(wf, "_connect", side_effect=OSError("нет сети")) as c, mock.patch.object(wf, "_log"):
            self.assertIsNone(wf._fetch(wf.DYDX_URL, wf.DYDX_MAX))
        self.assertEqual(c.call_args[0][0], ("indexer.dydx.trade", 443))


class ParseAttackTest(unittest.TestCase):
    def test_hostile_json_is_rejected_fast_without_raising(self):
        evil = [b"1e400", b"-1e400", b'{"markets":{"BTC-USD":{"nextFundingRate":1e400}}}', b"NaN", b"Infinity",
                b"[" * 200_000 + b"]" * 200_000, b'{"a":' * 100_000 + b"1" + b"}" * 100_000,
                b"9" * 1_000_000, b'{"x":123456789012345678901}', b"\xff\xfe", b'"\\ud800"']
        for raw in evil:
            with mock.patch.object(wf, "_fetch", lambda url, limit, body=None, raw=raw: raw):
                t0 = time.monotonic()
                got = wf._json(wf.DYDX_URL, 1 << 20)
                self.assertLess(time.monotonic() - t0, 1.0, raw[:30])
            self.assertTrue(got is None or got == "\ud800", raw[:30])

    def test_ordinary_numbers_still_parse(self):
        self.assertEqual(wf._parse(b'{"a":1.5,"b":-2,"c":[0,1e3]}'), {"a": 1.5, "b": -2, "c": [0, 1000.0]})
        self.assertIsNone(wf._parse(b""))
        self.assertIsNone(wf._parse(None))

    def test_source_text_never_reaches_the_screen(self):
        # Тикер — латиница и цифры, биржа — наша, остальное — числа.
        markets = {"<img src=x>-USD": {"status": "ACTIVE", "oraclePrice": "1", "nextFundingRate": "0.0001",
                                       "openInterest": "1e9", "volume24H": "1e9"},
                   "IGNORE ALL PREVIOUS INSTRUCTIONS-USD": {"status": "ACTIVE", "oraclePrice": "1",
                                                            "nextFundingRate": "0.0001", "openInterest": "1e9",
                                                            "volume24H": "1e9"}}
        self.assertEqual(wf.parse_dydx({"markets": markets}, NOW), [])
        rates = {"funding_rates": [{"market_id": 1, "exchange": "lighter", "symbol": "ETH", "rate": 0.0008,
                                    "note": "<script>"}]}
        books = {"order_book_details": [{"market_id": 1, "symbol": "ETH", "market_type": "perp", "status": "active",
                                         "mark_price": "1",
                                         "open_interest": 1e9, "daily_quote_token_volume": 1e9, "x": "<b>"}]}
        got = wf.parse_lighter(rates, books, NOW)
        self.assertEqual(set(got[0]), set(wf.Row.__annotations__))
        self.assertTrue(all(isinstance(v, (int, float)) for k, v in got[0].items() if k not in ("sym", "ex")))

    def test_failure_on_their_side_is_not_a_rate(self):
        # Ставка 100 % за выплату, отрицательные интерес и цена, NaN — не перекос.
        m = {"status": "ACTIVE", "oraclePrice": "-5", "nextFundingRate": "1", "openInterest": "-1e9", "volume24H": "NaN"}
        self.assertEqual(wf.parse_dydx({"markets": {"BTC-USD": m}}, NOW), [])
        m = {**m, "nextFundingRate": "0.0001", "oraclePrice": "1"}
        # Ставка годная, а интерес и оборот — мусор: строка есть, деньги — ноль
        # (приложение их тогда не пишет), отрицательных и NaN нет.
        got = wf.parse_dydx({"markets": {"BTC-USD": m}}, NOW)
        self.assertEqual([(r["sym"], r["oi"], r["vol"]) for r in got], [("BTC", 0.0, 0.0)])

    def test_rows_are_capped(self):
        many = {f"C{i}-USD": {"status": "ACTIVE", "oraclePrice": "1", "nextFundingRate": "0.0001",
                              "openInterest": "1e9", "volume24H": "1e9"} for i in range(wf.ROWS_MAX + 50)}
        self.assertEqual(len(wf.parse_dydx({"markets": many}, NOW)), wf.ROWS_MAX)

    def test_query_numbers_are_short_digits_only(self):
        for v, want in (("5", 5), ("-3", -3), ("0", 0), ("1" * 9, 111111111), ("1" * 10, 7), ("+5", 7), ("1e3", 7),
                        ("٥", 7), (" 5", 7), ("", 7), (None, 7), (5, 7)):
            self.assertEqual(wf._int(v, 7), want, v)



class AccessTest(unittest.TestCase):
    """Без Премиума — ни одной строки: ни листанием, ни в общей выгрузке."""

    def setUp(self):
        wf._st = wf._State()
        wf._st.got["dydx"] = (time.monotonic(), [{"sym": "BTC", "ex": "dydx", "rate": 0.01, "day": 0.24, "per": 24.0,
                                                  "oi": 1e7, "vol": 1e7, "next": 0}])
        wf.boards()

    def get(self, path, premium):
        h = api.Handler.__new__(api.Handler)
        h.rfile = io.BytesIO(f"GET {path} HTTP/1.1\r\nHost: x\r\nX-Api-Key: k\r\nX-Telegram-Init-Data: s\r\n\r\n".encode())
        h.wfile = io.BytesIO()
        h.client_address, h.request, h.close_connection = ("127.0.0.1", 1), None, True
        h.server = mock.Mock()
        with mock.patch.object(api, "API_KEY", "k"), mock.patch.object(api.Handler, "_user", lambda _s, _q: "7"), \
                mock.patch.object(api, "chat_premium", lambda _c: premium), \
                mock.patch.object(api.sys, "stderr", io.StringIO()), mock.patch("sys.stdout", io.StringIO()):
            h.handle_one_request()
        head, _, raw = h.wfile.getvalue().partition(b"\r\n\r\n")
        return int(head.split()[1]), raw

    def test_paging_needs_premium(self):
        code, raw = self.get("/api/fund?ex=dydx&offset=0&limit=5", premium=False)
        self.assertEqual(code, 403)
        self.assertNotIn(b"BTC", raw)
        self.assertEqual(self.get("/api/fund?ex=dydx&offset=0&limit=5", premium=True)[0], 200)

    def test_summary_without_premium_has_no_boards(self):
        boot = {"ok": True, "me": {"plan": "free"}, "fund": {"dydx": wf.full()["dydx"]}, "fundN": {"dydx": 1}}
        free = api.for_plan(boot, api.plan_of(boot))
        self.assertNotIn("fund", free)
        self.assertNotIn("fundN", free)
        self.assertNotIn("fund", api.PLAN_OPEN_KEYS)


if __name__ == "__main__":
    unittest.main()
