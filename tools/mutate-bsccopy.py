"""Мутационная проверка копирования BSC (сторона приложения): python3 tools/mutate-bsccopy.py

Портим по одному месту проверку ответа (src/lib/bsccopy.ts), сервер
(wt_bsccopy.py) и маршруты (whale_api.py) и гоняем их тесты; порча — во временной
копии, файлы репозитория не трогаются. Службу проверяет WhaleScanner/tools/mutate-bsccopy.py.
"""
import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TS, PY, API = "src/lib/bsccopy.ts", "wt_bsccopy.py", "whale_api.py"
MUTANTS = [
    (TS, "Number.isFinite(v)", "true", "число — конечное"),
    (TS, " && addr(v[\"leader\"]) && addr(v[\"token\"])", "", "адреса сделки"),
    (TS, "STATES.includes(v[\"state\"] as string)", "true", "состояние сделки"),
    (TS, "arr(v[\"leaders\"], leader)", "Array.isArray(v[\"leaders\"])", "кошельки — по договору"),
    (TS, "&& maybe(v[\"reserve\"])", "", "запас на комиссию — число или ничего"),
    (TS, "s.now - s.beat < 60", "s.now - s.beat < 6000", "служба молчит дольше минуты"),
    (TS, "x.got + x.mark - x.cost", "x.got + x.mark", "итог без потраченного"),
    (TS, "(s.bnb - s.reserve)", "s.bnb", "запас на комиссию — не деньги на покупки"),
    (TS, "v >= l.lo && v <= l.hi", "v >= l.lo", "верхний предел настройки"),
    (TS, "return addr(w) ? w : \"\";", "return w;", "не адрес — не кошелёк"),
    (PY, 'got.get("ok") is True', "True", "отказ службы — не успех"),
    (PY, "len(b) <= MAX else None", "True else None", "предел размера ответа"),
    (PY, 're.fullmatch(r"0x[0-9a-fA-F]{40}", w.strip())', "w", "адрес — целиком"),
    (PY, "k not in SETS or ", "", "только две настройки"),
    (PY, "isinstance(v, bool) or ", "", "«да» — не число"),
    (PY, "except (OSError, ValueError)", "except ValueError", "службы нет — ответ, а не ошибка"),
    (API, """                if _owner_or_404(self, chat, path):
                    self._json(200, bsc_cmd(body))""", """                if True:
                    self._json(200, bsc_cmd(body))""", "команды — только владельцу"),
    (API, """                if _owner_or_404(self, self._user(qs), path):
                    self._json(200, bsccopy.status())""", """                if True:
                    self._json(200, bsccopy.status())""", "состояние — только владельцу"),
]


def tests(cwd: str, path: str) -> bool:
    cmd = ["node", "--import", "./tests/ts-resolve.mjs", "--test", "tests/bsccopy.test.ts"] if path == TS \
        else [sys.executable, "-m", "unittest", "tests.test_bsccopy"]
    return subprocess.run(cmd, cwd=cwd, capture_output=True, timeout=120, check=False).returncode == 0


def killed(m: tuple[str, str, str, str]) -> bool:
    path, old, new, _ = m
    with tempfile.TemporaryDirectory() as d:
        for x in os.listdir(ROOT):
            if x.endswith((".py", ".json")):
                shutil.copy(os.path.join(ROOT, x), d)
        for x in ("src", "tests"):
            shutil.copytree(os.path.join(ROOT, x), os.path.join(d, x), ignore=shutil.ignore_patterns("__pycache__"))
        p = os.path.join(d, path)
        with open(p, encoding="utf-8") as f:
            src = f.read()
        if src.count(old) != 1:
            print(f"текст порчи встречается {src.count(old)} раз: {m[3]}")
            return False
        with open(p, "w", encoding="utf-8") as f:
            f.write(src.replace(old, new))
        return not tests(d, path)


def main() -> int:
    if not (tests(ROOT, TS) and tests(ROOT, PY)):
        print("тесты падают и без мутаций — проверка недействительна")
        return 2
    with ThreadPoolExecutor(os.cpu_count()) as ex:
        alive = [m[3] for m, ok in zip(MUTANTS, ex.map(killed, MUTANTS), strict=True) if not ok]
    print(f"ИТОГ: убито {len(MUTANTS) - len(alive)} из {len(MUTANTS)}; выжили: {alive}")
    return 1 if alive else 0


if __name__ == "__main__":
    sys.exit(main())
