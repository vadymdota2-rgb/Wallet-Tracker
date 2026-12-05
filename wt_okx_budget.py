# © 2026 Wallet Tracker. Все права защищены — см. LICENSE.
"""Публичные запросы OKX с адреса сервера: автоторговля — в первую очередь
(правило владельца 05.12.2026: «так же в приоритете запросы на OKX для
автоторговли»).

Публичное API OKX ограничено на адрес сервера и на каждый путь отдельно, за
2 секунды. С этого адреса ходят служба автоторговли (цена и оборот бумаги
перед входом, каталог), её ночной бэктест и этот API (цены токенов,
каталоги, фандинг, опционы, статистика). Все пишут каждый запрос в общий
файл учёта (каталог модуля автоторговли, okx_budget.json, под flock):

    {"auto_at": мс — признак жизни службы (0 — не было),
     "ep": {"<путь>": {"<секунда UTC>": [запросов всех, из них торговли]}}}

Правило — одно с WhaleScanner autotrade_core.okx_decide (общие случаи —
tests/fixtures/okx_budget_cases.json): служба не ждёт никогда (только
пишет); остальные — до предела пути, а на путях торговли, пока служба жива,
— до половины предела: вторая половина — торговле.

Этот API — «остальные»: take() ждёт места до WAIT_S секунд; нет — запроса
нет (вызывающий видит его как сбой сети и берёт прошлый ответ). Модуля
автоторговли нет или файл не открыть — как раньше, без учёта.
"""
from __future__ import annotations

import os
import re
import time
from typing import Any

import wt_hl_budget

WINDOW_S = 2
LIMITS = {"/api/v5/market/ticker": 20, "/api/v5/market/tickers": 20, "/api/v5/market/books": 40,
          "/api/v5/market/candles": 40, "/api/v5/market/history-candles": 20, "/api/v5/market/index-tickers": 20,
          "/api/v5/public/instruments": 20, "/api/v5/public/funding-rate": 20,
          "/api/v5/public/funding-rate-history": 10, "/api/v5/public/open-interest": 20,
          "/api/v5/public/underlying": 20}
LIMIT_DEFAULT = 5          # путь не в списке (статистика rubik, объявления) — с запасом
TRADE_PATHS = frozenset({"/api/v5/market/ticker", "/api/v5/public/instruments"})
ALIVE_MS = 120_000
CELL_MAX = 100_000         # запросов в ячейке больше — порча записи
API_PATH = re.compile(r"/api/v5/[a-z0-9/-]{1,64}")
BASE = "https://www.okx.com"
WAIT_S, STEP_S = 2.0, 0.1  # окно — 2 с: дольше ждать незачем

PATH = os.path.join(os.path.dirname(wt_hl_budget.PATH), "okx_budget.json")


def _cnt(v: object) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= CELL_MAX else None


def decide(led: object, ep: str, trade: bool, now_ms: int) -> tuple[dict[str, Any], bool, int]:
    """Правило учёта: прочистить запись (старше окна и порча — вон), решить,
    можно ли запрос по пути ep, и если можно — записать. trade — запрос
    службы автоторговли. → (запись, можно, сколько ещё можно по пути)."""
    led = led if isinstance(led, dict) else {}
    now_s = now_ms // 1000
    keep: dict[str, dict[str, list[int]]] = {}
    raw = led.get("ep")
    for path, cells in raw.items() if isinstance(raw, dict) else ():
        if not (isinstance(path, str) and API_PATH.fullmatch(path) and isinstance(cells, dict)):
            continue
        for k, v in cells.items():
            if not (isinstance(k, str) and 0 < len(k) <= 12 and k.isascii() and k.isdigit()
                    and now_s - WINDOW_S < int(k) <= now_s and isinstance(v, list) and len(v) == 2):
                continue
            t, a = _cnt(v[0]), _cnt(v[1])
            if t is not None and a is not None and a <= t:
                keep.setdefault(path, {})[k] = [t, a]
    at = led.get("auto_at")
    at = at if isinstance(at, int) and not isinstance(at, bool) else 0
    alive = at <= now_ms and now_ms - at < ALIVE_MS
    limit = LIMITS.get(ep, LIMIT_DEFAULT)
    room = limit - (limit // 2 if alive and ep in TRADE_PATHS and not trade else 0)
    used = sum(v[0] for v in keep.get(ep, {}).values())
    ok = bool(API_PATH.fullmatch(ep)) and (trade or used + 1 <= room)
    if ok:
        cell = keep.setdefault(ep, {}).setdefault(str(now_s), [0, 0])
        cell[0] += 1
        cell[1] += 1 if trade else 0
        used += 1
    return {"auto_at": now_ms if trade else at, "ep": keep}, ok, room - used


def endpoint(url: str) -> str | None:
    """Путь публичного API OKX из адреса запроса (без параметров); не OKX — None."""
    if not url.startswith(BASE + "/api/v5/"):
        return None
    return url[len(BASE):].split("?", 1)[0].split("#", 1)[0]


def take_ledger(path: str, ep: str, now_ms: int) -> bool | None:
    """Запрос этого API по пути ep через общий учёт: True — можно (записан),
    False — нельзя, None — учёт недоступен."""
    def fn(led: object) -> tuple[dict[str, Any], bool]:
        out, ok, _left = decide(led, ep, False, now_ms)
        return out, ok
    return wt_hl_budget.ledger_update(path, fn)


_warned: list[str] = []   # о недоступном учёте — одна строка на процесс


def take(ep: str, path: str | None = None) -> bool:
    """Можно ли этому API запрос OKX по пути ep (и учесть его): места нет —
    ждём до WAIT_S; не дождались — нельзя. Учёта нет — можно (как раньше);
    каталог модуля есть, а файл не открыть — одна строка в журнал."""
    path = path or PATH
    end = time.monotonic() + WAIT_S
    while True:
        got = take_ledger(path, ep, int(time.time() * 1000))
        if got is not False:
            break
        if time.monotonic() >= end:
            return False
        time.sleep(STEP_S)
    if got is None and os.path.isdir(os.path.dirname(path)) and path not in _warned:
        _warned.append(path)
        print(f"[OKX] общий учёт запросов OKX недоступен ({path}) — запросы без учёта", flush=True)
    return True
