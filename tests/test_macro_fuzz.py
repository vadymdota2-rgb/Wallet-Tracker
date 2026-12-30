"""Макро-глобус на случайных и испорченных наборах ОЭСР (npm test).

Не «пример → ответ», а правила, которые обязаны выполняться на любом входе.
Генератор детерминированный (зерно SEED) — найденное нарушение
воспроизводится, номер случая есть в сообщении.

Наборы отвечают то годным, то мусором: обрезанный CSV, вставленные байты,
перепутанные цифры, чужой JSON, пропавшие столбцы. Сборка не падает никогда,
цвет страны всегда сходится с правилом владельца, а каждый ответ сервера
приложение принимает целиком (validMacro в src/lib/macro.ts).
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
import macro_fake as fake  # noqa: E402

import wt_macro as mac  # noqa: E402 — модуль лежит в корне репозитория

SEED = 0x6E0
CASES = 120
JUNK = [None, "", "x", "1e999", "NaN", True, [], {}, {"a": 1}, -1, 0, 1e300, "<script>", "\x00\x1b[31m", 10**30]


def _digits(r: random.Random, body: bytes) -> bytes:
    b = bytearray(body)
    for _ in range(r.randrange(1, 40)):
        i = r.randrange(len(b)) if b else 0
        if b and chr(b[i]).isdigit():
            b[i] = ord(str(r.randrange(10)))
    return bytes(b)


def _insert(r: random.Random, body: bytes) -> bytes:
    i = r.randrange(0, len(body) + 1)
    return body[:i] + bytes(r.randrange(256) for _ in range(r.randrange(1, 40))) + body[i:]


SPOILERS = (
    (0.08, lambda r, body: None),
    (0.16, lambda r, body: body[: r.randrange(0, len(body) + 1)]),
    (0.24, _insert),
    (0.40, _digits),
    (0.46, lambda r, body: json.dumps(r.choice(JUNK)).encode()),
    (0.52, lambda r, body: body.replace(b"OBS_VALUE", b"VALUE")),
    (0.58, lambda r, body: body.replace(b"USA", b"US\x00")),
)


def spoil(r: random.Random, body: bytes) -> bytes | None:
    x = r.random()
    return next((fn(r, body) for edge, fn in SPOILERS if x < edge), body)


class FuzzTest(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch.object(mac, "_now", lambda: fake.NOW), mock.patch("sys.stderr", io.StringIO())):
            p.start()
            self.addCleanup(p.stop)

    def check(self, n: int, reply: dict) -> None:
        self.assertEqual((reply["ok"], reply["at"]), (True, fake.NOW), n)
        for code, c in reply["countries"].items():
            self.assertIn(code, mac.COUNTRIES, n)
            self.assertTrue(c["i"], n)
            dirs = {}
            for k, ind in c["i"].items():
                self.assertIn(k, mac.IND, n)
                self.assertEqual(set(ind), {"v", "p", "at", "pat", "d"}, n)
                _, lo, hi = mac.IND[k]
                for x in ("v", "p"):
                    self.assertTrue(math.isfinite(ind[x]) and lo - 0.01 <= ind[x] <= hi + 0.01, (n, k, ind))
                self.assertLess(mac.month_of(ind["pat"])[0], mac.month_of(ind["at"])[0], n)
                self.assertEqual(ind["d"], mac.direction(k, ind["v"], ind["p"]), n)
                dirs[k] = ind["d"]
            # Цвет — всегда по правилу владельца из тех же показателей, фаза — по индикатору.
            self.assertEqual(c["c"], mac.color(dirs), (n, code))
            self.assertEqual(c.get("ph"), mac.phase(c["i"].get("cli")), (n, code))
            self.assertLessEqual(set(c), {"c", "i", "ph"}, n)
        json.dumps(reply, allow_nan=False)

    def test_any_source_never_breaks_the_build(self):
        r = random.Random(SEED)  # noqa: S311 — нужна повторяемость, а не криптостойкость
        replies = []
        for n in range(CASES):
            mac._st = mac._State()
            pages = {k: spoil(r, v) for k, v in fake.PAGES.items()}
            with mock.patch.object(mac, "_fetch", fake.Net(pages).fetch):
                try:
                    reply = mac.build()
                except Exception as e:  # noqa: BLE001
                    self.fail(f"случай {n}: {type(e).__name__}: {e}")
            self.check(n, reply)
            if n % 6 == 0:
                replies.append(reply)
        # Приложение — тем же ответам (без Node — на сервере Debian — только
        # правила сервера выше; договор с приложением проверяет CI на Ubuntu).
        if shutil.which("node"):
            self.app_accepts_everything(replies)

    def app_accepts_everything(self, replies: list) -> None:
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
            json.dump(replies, f)
            path = f.name
        self.addCleanup(os.remove, path)
        script = (
            "import { validMacro } from './src/lib/macro.ts';"
            "import { readFileSync } from 'node:fs';"
            f"const all = JSON.parse(readFileSync({json.dumps(path)}, 'utf8'));"
            "const bad = all.map((r, i) => [i, Object.keys(r.countries).length, Object.keys(validMacro(r)?.countries ?? {}).length])"
            ".filter(([, a, b]) => a !== b);"
            "console.log(JSON.stringify(bad));"
        )
        out = subprocess.run(["node", "--import", "./tests/ts-resolve.mjs", "--input-type=module", "-e", script],
                             cwd=ROOT, capture_output=True, text=True, timeout=120, check=False)
        self.assertEqual(out.returncode, 0, out.stderr[-2000:])
        self.assertEqual(json.loads(out.stdout.strip().splitlines()[-1]), [])
        self.assertTrue(replies)

    def test_trend_and_color_on_random_series(self):
        r = random.Random(SEED + 1)  # noqa: S311
        now = 2027 * 12
        for n in range(2000):
            ser = {now - r.randrange(0, 12): r.uniform(-5, 5) for _ in range(r.randrange(0, 8))}
            freq = r.choice(["M", "Q"])
            t = mac.trend(ser, freq, now)
            if t:
                self.assertGreaterEqual(mac.month_of(t["at"])[0] - mac.month_of(t["pat"])[0], mac.LAG, n)
                self.assertLessEqual(now - max(ser), mac.FRESH_Q if freq == "Q" else mac.FRESH_M, n)
            dirs = {k: r.choice([-1, 0, 1]) for k in mac.IND if r.random() < 0.7}
            c = mac.color(dirs)
            # Свой расчёт в дробях с плавающей точкой — независимо от модуля.
            shares = []
            for members in mac.PILLARS.values():
                got = [dirs[i] for i in members if i in dirs]
                if got:
                    shares.append((sum(got) / len(got) + 1) / 2)
            share = sum(shares) / len(shares) if shares else 0
            want = "n" if len(shares) < mac.MIN_PILLARS else "g" if share >= 2 / 3 - 1e-12 else "r" if share <= 1 / 3 + 1e-12 else "y"
            self.assertEqual(c, want, (n, dirs))
            # Улучшение одного показателя цвет не ухудшает.
            worse = [k for k, d in dirs.items() if d < 1]
            if worse and c != "n":
                better = dict(dirs, **{worse[0]: dirs[worse[0]] + 1})
                self.assertGreaterEqual("ryg".index(mac.color(better)), "ryg".index(c), (n, dirs))

if __name__ == "__main__":
    unittest.main()
