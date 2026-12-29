"""Календарь на случайных и испорченных источниках (npm test).

Не «пример → ответ», а правила, которые обязаны выполняться на любом входе.
Генератор детерминированный (зерно SEED) — найденное нарушение
воспроизводится, номер случая есть в сообщении.

Источники отвечают то годным, то мусором: обрезанные страницы, вставленные
байты, перепутанные цифры, чужой JSON, NaN, огромные числа, управляющие
символы, сломанные модули опционов и разлоков. Сборка не падает никогда, а
каждый ответ сервера приложение принимает целиком (validCal в
src/lib/calendar.ts): сервер и приложение понимают ответ одинаково.
"""
import io
import json
import math
import os
import random
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))
import calendar_fake as fake  # noqa: E402

import wt_calendar as cal  # noqa: E402 — модуль лежит в корне репозитория

SEED = 0xCA1E
CASES = 160
JUNK = [None, "", "x", "1e999", "NaN", True, [], {}, {"a": 1}, -1, 0, 1e300, -1e300, "<script>", "\x00\x1b[31m", 10**30]


def _digits(r: random.Random, body: bytes) -> bytes:
    b = bytearray(body)
    for _ in range(r.randrange(1, 20)):
        i = r.randrange(len(b)) if b else 0
        if b and chr(b[i]).isdigit():
            b[i] = ord(str(r.randrange(10)))
    return bytes(b)


def _insert(r: random.Random, body: bytes) -> bytes:
    i = r.randrange(0, len(body) + 1)
    return body[:i] + bytes(r.randrange(256) for _ in range(r.randrange(1, 40))) + body[i:]


# Способы порчи страницы — по порогу случайного числа (последний — оставить как есть).
SPOILERS = (
    (0.08, lambda r, body: None),
    (0.16, lambda r, body: body[: r.randrange(0, len(body) + 1)]),
    (0.24, _insert),
    (0.32, _digits),
    (0.38, lambda r, body: json.dumps(r.choice(JUNK)).encode()),
    (0.42, lambda r, body: body.replace(b"Consumer Price Index", b"Consumer Price Index\x00<b>")),
)


def spoil(r: random.Random, body: bytes) -> bytes | None:
    """Испортить страницу источника одним из способов (или оставить)."""
    x = r.random()
    return next((fn(r, body) for edge, fn in SPOILERS if x < edge), body)


def junk_options(r: random.Random):
    if r.random() < 0.5:
        return lambda s: fake.opt_reply()
    rows = [{"ts": r.choice([fake.ts(2027, 1, 29, 8), r.choice(JUNK)]), "c": r.choice([9000.0, r.choice(JUNK)]),
             "p": r.choice([6000.0, r.choice(JUNK)]), "mp": r.choice([98000.0, r.choice(JUNK)])} for _ in range(3)]
    reply = r.choice([fake.opt_reply(px=r.choice([50_000.0, r.choice(JUNK)]), rows=rows), r.choice(JUNK)])

    def fn(_s):
        if r.random() < 0.1:
            raise ValueError("сломалось")
        return reply
    return fn


def junk_unlocks(r: random.Random):
    if r.random() < 0.5:
        return fake.unl_reply
    items = [{"ts": r.choice([fake.ts(2027, 1, 20), r.choice(JUNK)]), "sym": r.choice(["ARB", r.choice(JUNK)]),
              "usd": r.choice([6e7, r.choice(JUNK)]), "pct": r.choice([1.0, r.choice(JUNK)]),
              "name": r.choice(["Arb", r.choice(JUNK)]), "kind": r.choice(["team", r.choice(JUNK)])} for _ in range(4)]
    reply = r.choice([{"items": items}, r.choice(JUNK)])
    return lambda: reply


KEYS = {
    "macro": {"k", "t", "cc", "m", "title", "imp", "src", "tent", "day"},
    "fomc": {"k", "t", "imp"},
    "cme": {"k", "t", "imp"},
    "list": {"k", "t", "ex", "title", "de", "imp", "url"},
    "opt": {"k", "t", "sym", "n", "mp", "pcr", "px", "imp"},
    "unl": {"k", "t", "sym", "name", "usd", "pct", "kind", "imp"},
}


def finite(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


class FuzzTest(unittest.TestCase):
    def setUp(self):
        self.err = io.StringIO()
        for p in (mock.patch.object(cal, "_now", lambda: fake.NOW), mock.patch("sys.stderr", self.err),
                  mock.patch.dict(os.environ, {cal.UA_ENV: "wallet-tracker-test contact@example.com"})):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(cal.set_options, None)
        self.addCleanup(cal.set_unlocks, None)

    def check(self, n: int, reply: dict) -> None:
        self.assertEqual((reply["ok"], reply["at"]), (True, fake.NOW), n)
        items = reply["items"]
        self.assertEqual([e["t"] for e in items], sorted(e["t"] for e in items), n)
        for e in items:
            self.assertIn(e["k"], KEYS, n)
            self.assertLessEqual(set(e), KEYS[e["k"]], (n, e))
            self.assertIs(type(e["t"]), int, n)
            self.assertTrue(cal.T_MIN <= e["t"] <= cal.T_MAX, n)
            self.assertIn(e["imp"], ("high", "mid"), n)
            if e["k"] in ("macro", "fomc"):
                self.assertTrue(cal._ev_ok(e), (n, e))
            if e["k"] == "list":
                self.assertTrue(0 < len(e["title"]) <= cal.TITLE_MAX and e["title"].isprintable(), (n, e))
                self.assertEqual(cal._link(e.get("url", "")), e.get("url", ""), n)
            for k in ("n", "mp", "px", "usd"):
                if k in e:
                    self.assertTrue(finite(e[k]) and e[k] >= 0, (n, k, e))
            for k in ("pcr", "pct"):
                if e.get(k) is not None:
                    self.assertTrue(finite(e[k]) and e[k] >= 0, (n, k, e))
            if e["k"] == "unl":
                self.assertRegex(e["sym"], r"^[A-Z0-9]{1,15}$")
                self.assertTrue(e["name"].isprintable(), n)
        json.dumps(reply, allow_nan=False)

    def test_any_source_never_breaks_the_build(self):
        r = random.Random(SEED)  # noqa: S311 — нужна повторяемость, а не криптостойкость
        replies = []
        for n in range(CASES):
            cal._st = cal._State()
            pages = {k: spoil(r, v) for k, v in fake.PAGES.items()}
            cal.set_options(junk_options(r))
            cal.set_unlocks(junk_unlocks(r))
            with mock.patch.object(cal, "_fetch", fake.Net(pages).fetch):
                try:
                    reply = cal.build()
                except Exception as e:  # noqa: BLE001
                    self.fail(f"случай {n}: {type(e).__name__}: {e}")
            self.check(n, reply)
            if n % 8 == 0:
                replies.append(reply)
        # Приложение — тем же ответам (без Node — на сервере Debian — только
        # правила сервера выше; договор с приложением проверяет CI на Ubuntu).
        if shutil.which("node"):
            self.app_accepts_everything(replies)

    def app_accepts_everything(self, replies: list) -> None:
        """Каждый ответ сервера validCal принимает целиком — ни одно событие
        не выпадает (иначе сервер и приложение понимают договор по-разному)."""
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
            json.dump(replies, f)
            path = f.name
        self.addCleanup(os.remove, path)
        script = (
            "import { validCal } from './src/lib/calendar.ts';"
            "import { readFileSync } from 'node:fs';"
            f"const all = JSON.parse(readFileSync({json.dumps(path)}, 'utf8'));"
            "const bad = all.map((r, i) => [i, r.items.length, validCal(r)?.items.length ?? -1]).filter(([, a, b]) => a !== b);"
            "console.log(JSON.stringify(bad));"
        )
        out = subprocess.run(["node", "--import", "./tests/ts-resolve.mjs", "--input-type=module", "-e", script],
                             cwd=ROOT, capture_output=True, text=True, timeout=120, check=False)
        self.assertEqual(out.returncode, 0, out.stderr[-2000:])
        self.assertEqual(json.loads(out.stdout.strip().splitlines()[-1]), [])
        self.assertTrue(replies)

    def test_parsers_survive_random_bytes(self):
        r = random.Random(SEED + 1)  # noqa: S311 — нужна повторяемость, а не криптостойкость
        for n in range(300):
            raw = bytes(r.randrange(256) for _ in range(r.randrange(0, 400)))
            text = raw.decode("utf-8", "replace")
            for fn in (cal.parse_bls, cal.parse_census, cal.parse_ecb, cal.parse_boe, cal.parse_boj, cal.fed_decisions):
                try:
                    fn(text)
                except Exception as e:  # noqa: BLE001
                    self.fail(f"{fn.__name__} случай {n}: {type(e).__name__}")
            for fn in (cal.parse_bea, lambda x: cal.parse_okx(x, False), lambda x: cal.parse_bybit(x, True)):
                fn(cal._json(raw))
                fn(r.choice(JUNK))


if __name__ == "__main__":
    unittest.main()
