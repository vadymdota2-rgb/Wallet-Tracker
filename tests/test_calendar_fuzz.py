"""Календарь на случайных и испорченных источниках (npm test).

Не «пример → ответ», а правила, которые обязаны выполняться на любом входе.
Генератор детерминированный (зерно SEED) — найденное нарушение
воспроизводится, номер случая есть в сообщении.

Источники отвечают то годным, то мусором: обрезанные страницы, вставленные
байты, перепутанные цифры, чужой JSON, NaN, огромные числа, управляющие
символы. Сборка не падает никогда, а
каждый ответ сервера приложение принимает целиком (validCal в
src/lib/calendar.ts): сервер и приложение понимают ответ одинаково.
"""
import io
import json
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


# Только макро и только разрешённое (решения владельца 29.12.2026): данные
# ведомств и решения центробанков — без экспираций, листингов и разлоков.
KEYS = {
    "macro": {"k", "t", "cc", "m", "title", "imp", "src", "day"},
    "fomc": {"k", "t", "imp"},
}


class FuzzTest(unittest.TestCase):
    def setUp(self):
        self.err = io.StringIO()
        for p in (mock.patch.object(cal, "_now", lambda: fake.NOW), mock.patch("sys.stderr", self.err),
                  mock.patch.dict(os.environ, {cal.UA_ENV: "wallet-tracker-test contact@example.com"})):
            p.start()
            self.addCleanup(p.stop)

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
            self.assertTrue(cal._ev_ok(e), (n, e))
        json.dumps(reply, allow_nan=False)

    def test_any_source_never_breaks_the_build(self):
        r = random.Random(SEED)  # noqa: S311 — нужна повторяемость, а не криптостойкость
        replies = []
        for n in range(CASES):
            cal._st = cal._State()
            pages = {k: spoil(r, v) for k, v in fake.PAGES.items()}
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
            for fn in (cal.parse_bls, cal.parse_census, cal.parse_ecb, cal.parse_boj, cal.parse_boc, cal.parse_rba, cal.parse_snb,
                       cal.fed_decisions):
                try:
                    fn(text)
                except Exception as e:  # noqa: BLE001
                    self.fail(f"{fn.__name__} случай {n}: {type(e).__name__}")
            cal.parse_bea(cal._json(raw))
            cal.parse_bea(r.choice(JUNK))


if __name__ == "__main__":
    unittest.main()
