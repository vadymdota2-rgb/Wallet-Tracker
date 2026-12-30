"""Макро-глобус на случайных и испорченных наборах ОЭСР, Евростата и
Всемирного банка (npm test).

Не «пример → ответ», а правила, которые обязаны выполняться на любом входе.
Генератор детерминированный (зерно SEED) — найденное нарушение
воспроизводится, номер случая есть в сообщении.

Наборы отвечают то годным, то мусором: обрезанный CSV, вставленные байты,
перепутанные цифры, чужой JSON, пропавшие столбцы и поля. Сборка не падает
никогда, индекс и цвет страны всегда сходятся со своим (независимым) расчётом
по правилу владельца из оценок показателей, а каждый ответ сервера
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
    (0.62, lambda r, body: body.replace(b'"value"', b'"valu"')),
    (0.66, lambda r, body: body.replace(b'"FR"', b'"F\\u0000"').replace(b'"geo"', b'"time"')),
)


def index_of(inds: dict, parts: tuple) -> int | None:
    """Индекс по правилу владельца 30.12.2026 — свой расчёт, независимо от модуля."""
    pillars = []
    for members in (("gdp", "ip", "cli"), ("une",), ("cpi",)):
        got = []
        for i in members:
            xs = [inds[i][k] for k in parts if k in inds.get(i, {})]
            if xs:
                got.append(sum(xs) / len(xs))
        if got:
            pillars.append(sum(got) / len(got))
    if len(pillars) < 2:
        return None
    return math.floor(50 + 50 * sum(pillars) / len(pillars) + 0.5)


def color_of(x: int | None) -> str:
    return "n" if x is None else "g" if x >= 60 else "r" if x <= 40 else "y"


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
            for k, ind in c["i"].items():
                self.assertIn(k, mac.IND, n)
                self.assertIn(set(ind), ({"v", "p", "at", "pat", "m", "d", "s"},
                                         {"v", "p", "at", "pat", "m", "d", "s", "l", "n"}), n)
                _, lo, hi = mac.IND[k]
                for x in ("v", "p"):
                    self.assertTrue(math.isfinite(ind[x]) and lo - 0.01 <= ind[x] <= hi + 0.01, (n, k, ind))
                self.assertLess(mac.month_of(ind["pat"])[0], mac.month_of(ind["at"])[0], n)
                self.assertTrue(-1 <= ind["m"] <= 1 and -1 <= ind.get("l", 0) <= 1, (n, k, ind))
                self.assertEqual(ind["d"], 1 if ind["m"] >= 0.25 else -1 if ind["m"] <= -0.25 else 0, n)
                self.assertIn(ind["s"], mac.SRC_ORDER, n)
                if k == "cpi":
                    self.assertEqual(ind["n"], mac.CPI_TARGETS.get(code, 2.0), n)
            # Индекс и цвет — всегда по правилу владельца из тех же оценок, фаза — по индикатору.
            # Оценки в ответе округлены до сотых — индекс сверяется с запасом в единицу.
            for key, parts in (("x", ("l", "m")), ("xl", ("l",)), ("xm", ("m",))):
                want = index_of(c["i"], parts)
                self.assertEqual(key in c, want is not None, (n, code, key))
                if want is not None:
                    self.assertLessEqual(abs(c[key] - want), 1, (n, code, key))
            self.assertIn(c["c"], ("g", "y", "r", "n"), n)
            self.assertEqual(c["c"], mac.color(c.get("x")), (n, code))
            self.assertEqual(c["c"] == "n", "x" not in c, (n, code))
            self.assertEqual(c.get("ph"), mac.phase(c["i"].get("cli")), (n, code))
            self.assertLessEqual(set(c), {"c", "x", "xl", "xm", "i", "ph"}, n)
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

    def test_model_on_random_series(self):
        r = random.Random(SEED + 1)  # noqa: S311
        now = 2027 * 12
        for n in range(1500):
            ind = r.choice(list(mac.IND))
            freq = r.choice(["M", "Q"])
            ser = {now - r.randrange(0, 60): r.uniform(-5, 5) + (100 if ind == "cli" else 0)
                   for _ in range(r.randrange(0, 50))}
            got = mac.pair(ser, freq, now)
            if not got:
                continue
            last, prev = got
            self.assertGreaterEqual(last - prev, mac.LAG, n)
            self.assertLessEqual(last - prev, mac.LAG_MAX, n)
            self.assertLessEqual(now - last, mac.FRESH_Q if freq == "Q" else mac.FRESH_M, n)
            m = mac.move(ind, ser, last, prev)
            self.assertTrue(-1 <= m <= 1, n)
            lv = mac.level(ind, ser[last], list(ser.values()))
            if lv is not None:
                self.assertTrue(-1 <= lv[0] <= 1, n)
            # Лучше последнее значение — движение и уровень не хуже.
            better = dict(ser)
            better[last] = ser[last] + (0.5 if mac.IND[ind][0] > 0 else -0.5)
            if ind != "cpi":
                self.assertGreaterEqual(mac.move(ind, better, last, prev), m - 1e-9, n)
                lv2 = mac.level(ind, better[last], list(better.values()))
                if lv is not None and lv2 is not None and ind == "cli":
                    self.assertGreaterEqual(lv2[0], lv[0], n)
            else:
                # Инфляция: ближе к цели — уровень не хуже.
                closer = 2.0 + (ser[last] - 2.0) / 2
                self.assertGreaterEqual(mac.level("cpi", closer, [])[0], mac.level("cpi", ser[last], [])[0], n)

    def test_index_and_color_on_random_scores(self):
        r = random.Random(SEED + 2)  # noqa: S311
        for n in range(3000):
            inds = {}
            for k in mac.IND:
                if r.random() < 0.6:
                    inds[k] = {"m": r.uniform(-1, 1)}
                    if r.random() < 0.7:
                        inds[k]["l"] = r.uniform(-1, 1)
            for parts in (("l", "m"), ("l",), ("m",)):
                self.assertEqual(mac._index(inds, parts), index_of(inds, parts), (n, inds, parts))
            x = mac._index(inds, ("l", "m"))
            self.assertEqual(mac.color(x), color_of(x), n)
            if x is not None:
                self.assertTrue(0 <= x <= 100, n)
                # Лучше одна оценка — индекс не ниже.
                k = r.choice(list(inds))
                up = {**inds, k: {**inds[k], "m": min(1.0, inds[k]["m"] + 0.3)}}
                self.assertGreaterEqual(mac._index(up, ("l", "m")), x, (n, inds))


if __name__ == "__main__":
    unittest.main()
