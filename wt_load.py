"""Нагрузка службы API — раз в час одна строка в журнал.

Проверка сервера 19.12.2026: whale-api держит больше гигабайта своей памяти
(растёт ~36 МБ в час) и в среднем две трети ядра, а снаружи не видно, какой
поток виноват: Python не отдаёт системе имена потоков, ставить py-spy на
боевой сервер нельзя. Поэтому служба пишет сама:

  [api] нагрузка за 60 мин: процессор 66 % ядра, потоков 40; память: RSS
  1128 МБ, своя (anon) 1102 МБ; по функциям: _liqs_loop×9 12,3 мин, …

Время каждого потока — из /proc/self/task/<id>/stat (только чтение своего
процесса), имя — из threading: у потока без имени Python пишет
«Thread-12 (функция)», и строки группируются по функции. Потоки, которые
за час начались и закончились (запросы людей), в /proc уже не видны — их
время — разница между процессом целиком и живыми потоками.

Модуль ничего не принимает снаружи и ничего не пишет, кроме строки журнала.
"""
from __future__ import annotations

import os
import re
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

FIRST_SEC = 900.0     # первая строка — через 15 минут после запуска
EVERY_SEC = 3600.0    # дальше — раз в час
TOP = 8               # столько функций в строке, остальные — одной суммой
_NAME = re.compile(r"Thread-\d+ \((.{1,60})\)")


@dataclass
class Sample:
    per: dict[int, int]   # поток → такты процессора (user + system)
    total: int            # процесс целиком, вместе с завершившимися потоками
    at: float             # time.monotonic()


def ticks(stat: str) -> int:
    """utime + stime из строки /proc/<id>/stat. Имя в скобках может содержать
    пробелы и скобки — поля считаются после последней «)»: utime — 14-е,
    stime — 15-е поле строки."""
    tail = stat.rsplit(")", 1)[-1].split()
    return int(tail[11]) + int(tail[12])


def _read(path: str) -> str:
    with open(path, encoding="ascii", errors="replace") as f:
        return f.read(4096)


def take(root: str = "/proc/self") -> Sample | None:
    """Снимок тактов процесса и каждого живого потока; /proc нет — None."""
    try:
        total = ticks(_read(f"{root}/stat"))
        tids = os.listdir(f"{root}/task")
    except (OSError, ValueError, IndexError):
        return None
    per: dict[int, int] = {}
    for t in tids:
        if not t.isdigit():
            continue
        try:
            per[int(t)] = ticks(_read(f"{root}/task/{t}/stat"))
        except (OSError, ValueError, IndexError):
            continue   # поток закончился между listdir и чтением
    return Sample(per, total, time.monotonic())


def memory(root: str = "/proc/self") -> tuple[int, int] | None:
    """(RSS, своя память anon) в килобайтах из /proc/<id>/status."""
    try:
        text = _read(f"{root}/status")
    except OSError:
        return None
    got: dict[str, int] = {}
    for row in text.splitlines():
        key, _, val = row.partition(":")
        if key in ("VmRSS", "RssAnon"):
            parts = val.split()
            if parts and parts[0].isdigit():
                got[key] = int(parts[0])
    if "VmRSS" not in got or "RssAnon" not in got:
        return None
    return got["VmRSS"], got["RssAnon"]


def group(name: str) -> str:
    """«Thread-12 (_liqs_loop)» → «_liqs_loop»; именованный поток — как есть."""
    m = _NAME.fullmatch(name)
    return m.group(1) if m else (name[:60] or "без имени")


def _dur(sec: float) -> str:
    return f"{sec:.0f} с" if sec < 60 else f"{sec / 60:.1f} мин".replace(".", ",")


def line(prev: Sample, cur: Sample, names: dict[int, str], hz: float,
         mem: tuple[int, int] | None) -> str:
    """Строка журнала за окно между двумя снимками."""
    sec = max(cur.at - prev.at, 1e-9)
    by: dict[str, list[int]] = {}
    live = 0
    for tid, tk in cur.per.items():
        was = prev.per.get(tid, 0)
        # Номер потока занят новым (старый закончился) — считаем с нуля.
        d = tk - was if tk >= was else tk
        live += d
        g = by.setdefault(group(names.get(tid, "")), [0, 0])
        g[0] += d
        g[1] += 1
    spent = max(0, cur.total - prev.total)
    gone = max(0, spent - live)
    rows = sorted(by.items(), key=lambda kv: (-kv[1][0], kv[0]))
    parts = [f"{name}{'×' + str(n) if n > 1 else ''} {_dur(t / hz)}" for name, (t, n) in rows[:TOP] if t > 0]
    rest = sum(t for _, (t, _n) in rows[TOP:])
    if rest > 0:
        parts.append(f"прочие {_dur(rest / hz)}")
    if gone > 0:
        parts.append(f"завершившиеся (запросы) {_dur(gone / hz)}")
    head = (f"[api] нагрузка за {sec / 60:.0f} мин: процессор {spent / hz / sec * 100:.0f} % ядра, "
            f"потоков {len(cur.per)}")
    if mem:
        head += f"; память: RSS {mem[0] // 1024} МБ, своя (anon) {mem[1] // 1024} МБ"
    return head + "; по функциям: " + (", ".join(parts) or "—")


def names_now() -> dict[int, str]:
    return {t.native_id: t.name for t in threading.enumerate() if t.native_id is not None}


def run(log: Callable[[str], None], sleep: Callable[[float], object] = time.sleep,
        root: str = "/proc/self") -> None:
    """Бесконечно: снимок, ждать, строка. /proc нет (не Linux) — молча выходит."""
    prev = take(root)
    if prev is None:
        return
    hz = float(os.sysconf("SC_CLK_TCK")) if hasattr(os, "sysconf") else 100.0
    wait = FIRST_SEC
    while True:
        sleep(wait)
        wait = EVERY_SEC
        cur = take(root)
        if cur is None:
            continue
        try:
            log(line(prev, cur, names_now(), hz, memory(root)))
        except Exception as e:  # noqa: BLE001 — запись нагрузки не должна ронять поток
            log(f"[api] нагрузка: сбой записи: {type(e).__name__}")
        prev = cur


def _print(s: str) -> None:
    print(s, file=sys.stdout, flush=True)


def start() -> None:
    threading.Thread(target=run, args=(_print,), daemon=True, name="load-log").start()
