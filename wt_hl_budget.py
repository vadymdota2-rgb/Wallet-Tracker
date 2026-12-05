# © 2026 Wallet Tracker. Все права защищены — см. LICENSE.
"""Общий бюджет запросов к Hyperliquid на весь сервер (правило владельца
05.12.2026: «бюджет HL в первую очередь идёт на обслуживание
автотрейдинга, а остаток — на остальные нужды»).

Лимит Hyperliquid — 1200 единиц веса в минуту на адрес; его делят бот
WhaleScanner, этот API и служба автоторговли (WhaleScanner
tools/autotrade_live.py). Каждый запрос каждого из них — в общий файл
учёта (каталог модуля автоторговли, hl_budget.json, под flock) за
последние 60 секунд:

    {"auto_at": мс — признак жизни службы автоторговли (0 — не было),
     "sec": {"<секунда UTC>": [вес всех запросов, из них службы]}}

Правило — одно на три процесса (WhaleScanner hl_budget.h и
autotrade_live.hl_decide; общие случаи — tests/fixtures/hl_budget_cases.json):
служба тратит до всего бюджета сервера; остальные вместе (бот и этот API) —
до него минус резерв службы (её расход за минуту × 2, от 120 до 600), пока
служба жива (признак жизни моложе 2 минут); не взятое ею — остальным сразу.

Этот API — «остальные»: take() отвечает, можно ли сейчас запрос такого
веса; нельзя — запроса нет (вызывающий видит его как сбой сети и берёт
прошлый ответ). Файла учёта не завести (модуль автоторговли не установлен,
нет прав) — как раньше, без общего учёта: приоритет нужен только там, где
служба есть.
"""
from __future__ import annotations

import fcntl
import json
import math
import os
import time
from collections.abc import Callable
from typing import Any

SERVER_PER_MINUTE = 1150   # все процессы сервера (лимит адреса 1200, запас 50)
RESERVE_MIN, RESERVE_MAX = 120, 600
ALIVE_MS = 120_000
CELL_MAX = 100_000         # вес в ячейке больше — порча записи
# Лёгкие запросы (вес 2 по документации Hyperliquid); остальные — 20.
LIGHT = frozenset({"clearinghouseState", "allMids", "l2Book", "orderStatus", "spotClearinghouseState", "exchangeStatus"})

PATH = os.path.join(os.path.abspath(os.path.expanduser(
    os.environ.get("WT_AUTOTRADE_DIR") or "~/WalletTracker/autotrade_data")), "hl_budget.json")


# Свечи (candleSnapshot): 20 и ещё 1 за каждые 60 свечей ответа (до 5000 свечей).
CANDLE_MS = {"1m": 60_000, "3m": 180_000, "5m": 300_000, "15m": 900_000, "30m": 1_800_000, "1h": 3_600_000,
             "2h": 7_200_000, "4h": 14_400_000, "8h": 28_800_000, "12h": 43_200_000, "1d": 86_400_000,
             "3d": 259_200_000, "1w": 604_800_000, "1M": 2_592_000_000}
CANDLES_MAX = 5000


def weight(payload: dict[str, Any]) -> int:
    """Вес запроса Hyperliquid: лёгкие — 2; свечи — 20 и по 1 за каждые 60
    свечей окна (неизвестно сколько — как за 5000); остальные — 20."""
    kind = payload.get("type")
    if kind in LIGHT:
        return 2
    if kind != "candleSnapshot":
        return 20
    req = payload.get("req")
    req = req if isinstance(req, dict) else {}
    step, start, end = CANDLE_MS.get(str(req.get("interval"))), _int(req.get("startTime")), _int(req.get("endTime"))
    n = CANDLES_MAX if step is None or start is None or end is None or end <= start else min(CANDLES_MAX, (end - start) // step + 1)
    return 20 + math.ceil(n / 60)


def _int(v: object) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def other_room(total: int, auto_used: int, alive: bool) -> int:
    """Сколько ещё можно остальным (не службе) по прочищенной записи."""
    reserve = min(RESERVE_MAX, max(RESERVE_MIN, 2 * auto_used)) if alive else 0
    # И не больше остатка всего бюджета: служба могла взять больше своего резерва.
    return min(SERVER_PER_MINUTE - reserve - (total - auto_used), SERVER_PER_MINUTE - total)


def decide(led: object, w: int, autotrade: bool, now_ms: int) -> tuple[dict[str, Any], bool, int]:
    """Правило учёта: прочистить запись (старше 60 с и порча — вон), решить,
    можно ли потратить w, и если можно — записать. → (запись, можно, сколько
    ещё можно)."""
    led = led if isinstance(led, dict) else {}
    now_s = now_ms // 1000
    keep: dict[str, list[int]] = {}
    total = auto_used = 0
    sec = led.get("sec")
    for k, v in sec.items() if isinstance(sec, dict) else ():
        if not (isinstance(k, str) and 0 < len(k) <= 12 and k.isascii() and k.isdigit()):
            continue
        if not (now_s - 60 < int(k) <= now_s and isinstance(v, list) and len(v) == 2):
            continue
        t, a = _int(v[0]), _int(v[1])
        if t is None or a is None or not 0 <= a <= t <= CELL_MAX:
            continue
        total, auto_used = total + t, auto_used + a
        keep[k] = [t, a]
    at = _int(led.get("auto_at")) or 0
    alive = at <= now_ms and now_ms - at < ALIVE_MS
    ok = w >= 0 and (total + w <= SERVER_PER_MINUTE if autotrade else w <= other_room(total, auto_used, alive))
    if ok and w > 0:
        cell = keep.setdefault(str(now_s), [0, 0])
        cell[0] += w
        cell[1] += w if autotrade else 0
        total, auto_used = total + w, auto_used + (w if autotrade else 0)
    left = SERVER_PER_MINUTE - total if autotrade else other_room(total, auto_used, alive)
    return {"auto_at": now_ms if autotrade else at, "sec": keep}, ok, left


def ledger_update(path: str, fn: Callable[[object], tuple[dict[str, Any], bool]]) -> bool | None:
    """Общий файл учёта под flock (этот и wt_okx_budget): прочитать (порча,
    больше 1 МБ — с нуля), решить fn, записать. → решение fn; файл
    недоступен — None."""
    try:
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o660)
    except OSError:
        return None
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        raw = b""
        while len(raw) <= 1 << 20:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            raw += chunk
        try:
            led: object = json.loads(raw)
        except ValueError:
            led = {}
        out, ok = fn(led)
        os.ftruncate(fd, 0)
        os.pwrite(fd, json.dumps(out, separators=(",", ":")).encode(), 0)
        return ok
    except OSError:
        return None
    finally:
        os.close(fd)


def take_ledger(path: str, w: int, now_ms: int) -> bool | None:
    """Запрос этого API через общий учёт: True — можно (записано), False —
    нельзя, None — учёт недоступен."""
    def fn(led: object) -> tuple[dict[str, Any], bool]:
        out, ok, _left = decide(led, w, False, now_ms)
        return out, ok
    return ledger_update(path, fn)


_warned: list[str] = []   # о недоступном учёте — одна строка на процесс


def take(payload: dict[str, Any], path: str | None = None) -> bool:
    """Можно ли этому API сейчас запрос к Hyperliquid (и учесть его); учёта
    нет — можно (как до общего бюджета). Каталог модуля есть, а файл учёта
    не открыть (права) — приоритет автоторговли не работает: одна строка в
    журнал."""
    path = path or PATH
    got = take_ledger(path, weight(payload), int(time.time() * 1000))
    if got is None and os.path.isdir(os.path.dirname(path)) and path not in _warned:
        _warned.append(path)
        print(f"[HL] общий учёт бюджета Hyperliquid недоступен ({path}) — запросы без учёта", flush=True)
    return got is not False
