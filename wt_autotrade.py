# © 2026 Wallet Tracker. Все права защищены — см. LICENSE.
"""Копирование трейдеров Hyperliquid на OKX — закрытый модуль владельца (сторона API).

Только для владельца бота (OWNER_CHAT_ID). Никто другой о модуле не узнаёт:
маршрут отвечает чужим тем же 404, что и несуществующий адрес, приложение
показывает вкладку только владельцу, а проверка — на сервере по подписи
Telegram, а не скрытием кнопки.

API сам ничего не считает и не торгует. Всё делает служба whale-autotrade
(``<WhaleScanner>/tools/autotrade_live.py``) — со своими ключами OKX и своим
пределом памяти: реальная торговля на OKX. Бэктеста нет — удалён
06.12.2026 (правило владельца: «с него толку 0»).

API только пишет в каталог модуля выбор владельца (switch.json — «Старт»/
«Стоп», сохранённые и забаненные трейдеры), а читает оттуда состояние
службы (live/state.json, live/trades.jsonl, kept.json, profiles.json).

Счета друзей (правило владельца 01.12.2026): владелец вписывает ключ OKX
друга во вкладке — API кладёт его во входящий accounts/<id>/key.inbox (600),
служба сразу шифрует его в своё хранилище и стирает входящий; список —
accounts.json (id и имя, без ключей); «Старт»/«Стоп» друга —
accounts/<id>/switch.json. Ключи API нигде не пишет в журнал и назад не
отдаёт: во вкладку — только имя, состояние и итог счёта.
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import math
import os
import re
import secrets
import shutil
import time
from collections.abc import Iterator
from typing import Any

# Каталог модуля. По умолчанию — рядом с API (в git не попадает,
# .gitignore): служба whale-api видит домашний каталог только на чтение
# (ProtectHome=read-only), писать ей можно лишь в каталоги из ReadWritePaths.
DATA_DIR = os.path.abspath(os.path.expanduser(
    os.environ.get("WT_AUTOTRADE_DIR")
    or os.path.join(os.path.dirname(os.path.abspath(__file__)), "autotrade_data")))


BLOCK_MS = 7 * 86_400_000  # как в службе (autotrade_live.BLOCK_MS): бумага исключена на неделю
TOP_MAX = 100     # кандидатов во вкладку — как в службе (autotrade_live.TOP_MAX)
KEPT_MAX = 1000   # сохранённых и забаненных во вкладку (служба их не ограничивает; владелец добавляет вручную)


def is_on(data_dir: str = DATA_DIR) -> bool:
    """Включён ли модуль. Нет файла или он испорчен — выключен."""
    try:
        with open(os.path.join(data_dir, "switch.json"), encoding="utf-8") as f:
            got = json.load(f)
    except (OSError, ValueError):
        return False
    return isinstance(got, dict) and got.get("on") is True


def _write_json(path: str, obj: Any) -> None:
    """Файл модуля — только владельцу (600: имена друзей, кошельки трейдеров),
    атомарно: через временный рядом."""
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_CLOEXEC, 0o600)
    os.fchmod(fd, 0o600)   # временный мог остаться от прежней записи с другими правами
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)
    os.replace(tmp, path)


def _set_on(on: bool, data_dir: str) -> None:
    os.makedirs(data_dir, mode=0o700, exist_ok=True)
    _write_json(os.path.join(data_dir, "switch.json"), {"on": on, "at": int(time.time())})


def _try_set(on: bool, data_dir: str) -> dict[str, Any] | None:
    """Записать выбор владельца; не вышло — ответ с причиной (а не 500,
    которое приложение показало бы как «нет связи»)."""
    try:
        _set_on(on, data_dir)
    except OSError as e:
        print(f"[AUTO] {'старт' if on else 'стоп'}: не записать {data_dir}: {e.strerror or e}", flush=True)
        return {"ok": False, "error": "no_write", "dir": data_dir}
    return None


def _f(v: Any) -> float | None:
    """Число из файла службы: конечное — да; строка, NaN, bool, мусор — None."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    x = float(v)
    return x if math.isfinite(x) else None


def _i(v: Any) -> int:
    """Время (мс или с) из файла службы — целое; мусор — 0."""
    x = _f(v)
    return int(x) if x is not None and abs(x) < 1e15 else 0


def _s(v: Any) -> str | None:
    """Поле позиции OKX (строка с числом) — строкой; число — строкой; прочее — None."""
    if isinstance(v, str):
        return v
    x = _f(v)
    return repr(x) if x is not None else None


def _list(v: Any) -> list[Any]:
    return v if isinstance(v, list) else []


def _side(v: Any) -> int | None:
    return v if v in (1, -1) and not isinstance(v, bool) else None


def _open(v: Any) -> dict[str, Any] | None:
    """Позиция бота — по договору (types.ts AtLiveOpen) или ничего."""
    if not isinstance(v, dict) or not isinstance(v.get("coin"), str) or not isinstance(v.get("inst"), str):
        return None
    side = _side(v.get("side"))
    req = {k: _f(v.get(k)) for k in ("opened", "px", "size", "notional")}
    if side is None or any(x is None for x in req.values()):
        return None
    out: dict[str, Any] = {"coin": v["coin"], "inst": v["inst"], "side": side,
                           **{k: x for k, x in req.items() if k != "size"}}  # объём — для проверки записи
    for k in ("mark", "upl", "margin_pct", "lev", "slot_cap"):
        x = _f(v.get(k))
        if x is not None:
            out[k] = x
    liq = _f(v.get("liq"))
    if liq is not None and liq > 0:
        out["liq"] = liq                      # цена ликвидации по оценке OKX
    sl = v.get("slot")
    if isinstance(sl, int) and not isinstance(sl, bool) and 0 <= sl < 100:
        out["slot"] = sl                      # стойло (0, 1, 2): треть капитала на входе — slot_cap
    if v.get("td") in ("isolated", "cross"):
        out["td"] = v["td"]                   # режим маржи позиции — как у трейдера
    if isinstance(v.get("wallet"), str) and v["wallet"]:
        out["wallet"] = v["wallet"][:66]      # трейдер, которого копируем
    ex = v.get("exit")
    if isinstance(ex, dict) and isinstance(ex.get("why"), str):
        out["exit_why"] = ex["why"]  # трейдер вышел — бот закрывает позицию
        mk = ex.get("maker")
        if isinstance(mk, dict) and mk.get("done") is not True:
            out["exit_maker"] = True     # копия в плюсе — сначала лимитом (до 20 с), остаток по рынку
    return out


FUNNEL_MAX = 24   # шагов отбора — с запасом (сейчас правил 13 и строка «все кошельки»)


def _funnel(v: Any) -> dict[str, list[list[Any]]] | None:
    """Отбор по шагам (служба: core.trader_funnel) — [правило, кошельков]
    по шагам и без одного правила «залётных»; мусорные строки — без них."""
    if not isinstance(v, dict):
        return None
    out: dict[str, list[list[Any]]] = {}
    for k in ("steps", "without"):
        rows = []
        for x in _list(v.get(k))[:FUNNEL_MAX]:
            n = _f(x[1]) if isinstance(x, list) and len(x) == 2 and isinstance(x[0], str) else None
            if n is not None:
                rows.append([x[0][:80], int(n)])
        out[k] = rows
    return out


_LEAD_EXTRA = ("entries", "dsr", "edge", "roi", "worst")


def _leaders(v: Any) -> dict[str, Any] | None:
    """Трейдеры на сутки (служба: refresh_leaders) — по договору (AtLive.leaders) или ничего."""
    if not isinstance(v, dict):
        return None
    head = {k: _f(v.get(k)) for k in ("day", "count", "wallets")}
    if any(x is None for x in head.values()):
        return None
    top = []
    # Кандидаты — до TOP_MAX и сверх них сохранённые из отбора (до KEPT_MAX, как kept).
    for w in _list(v.get("top"))[:TOP_MAX + KEPT_MAX]:
        if not isinstance(w, dict) or not isinstance(w.get("wallet"), str):
            continue
        # Сделок, в плюс, итог $, самая долгая его позиция за полгода, ч; мусор — без строки.
        nums = {k: _f(w.get(k)) for k in ("trades", "wins", "pnl", "hold_h")}
        if all(x is not None for x in nums.values()):
            # Отбор 11.12.2026: позиций, умение %, ход в его пользу %, ROI %, худшая позиция %, «похож на».
            extra = {k: x for k in _LEAD_EXTRA if (x := _f(w.get(k))) is not None}
            twin = w.get("twin")
            hl = w.get("hl")   # перепроверка по полным сделкам Hyperliquid (12.12.2026): подтверждён или проверяется
            near = w.get("near")   # найден среди пограничных: правило, которое он не прошёл по базе бота
            top.append({"wallet": w["wallet"][:66], **nums, **extra,
                        **({"twin": twin[:66]} if isinstance(twin, str) and twin else {}),
                        **({"hl": hl} if hl in ("ok", "wait") else {}),
                        **({"near": near[:120]} if isinstance(near, str) and near else {})})
    funnel = _funnel(v.get("funnel"))   # какое правило сколько отсеяло
    kept = _f(v.get("kept"))   # сохранённых трейдеров
    ban = _f(v.get("banned"))   # отобранных сегодня, но забаненных владельцем (служба их вычеркнула)
    # Отсеянные по полным сделкам Hyperliquid: кошелёк и правила, которые не прошёл бы (в базе бота сделок меньше).
    out = [{"wallet": o["wallet"][:66], "fails": [x[:120] for x in o["fails"][:16] if isinstance(x, str)]}
           for o in _list(v.get("hl_out"))[:TOP_MAX] if isinstance(o, dict) and isinstance(o.get("wallet"), str)
           and isinstance(o.get("fails"), list)]
    # Пограничные по базе, не прошедшие сверку (ревизия 13.12.2026): кошелёк, правило базы, причины сверки.
    near_out = [{"wallet": o["wallet"][:66], "rule": o["rule"][:120], "fails": [x[:120] for x in o["fails"][:16] if isinstance(x, str)]}
                for o in _list(v.get("near_out"))[:TOP_MAX] if isinstance(o, dict) and isinstance(o.get("wallet"), str)
                and isinstance(o.get("rule"), str) and isinstance(o.get("fails"), list)]
    hl = {k: int(x) for k in ("hl_ok", "hl_wait", "hl_near", "near_total", "near_wait") if (x := _f(v.get(k))) is not None}
    return {**{k: int(x or 0) for k, x in head.items()}, "top": top, **({"funnel": funnel} if funnel is not None else {}),
            **({"kept": int(kept)} if kept is not None else {}), **({"banned": int(ban)} if ban is not None else {}),
            **hl, **({"hl_out": out} if isinstance(v.get("hl_out"), list) else {}),
            **({"near_out": near_out} if isinstance(v.get("near_out"), list) else {})}


def _trade(v: Any) -> dict[str, Any] | None:
    """Закрытая сделка бота — по договору (AtLiveTrade) или ничего."""
    if not isinstance(v, dict) or not all(isinstance(v.get(k), str) for k in ("coin", "inst", "why")):
        return None
    side = _side(v.get("side"))
    req = {k: _f(v.get(k)) for k in ("opened", "closed", "px_in", "px_out", "pnl")}
    if side is None or any(x is None for x in req.values()):
        return None
    out: dict[str, Any] = {"coin": v["coin"], "inst": v["inst"], "side": side, "why": v["why"], **req}
    if isinstance(v.get("wallet"), str) and v["wallet"]:
        out["wallet"] = v["wallet"][:66]   # трейдер, за которым была сделка
    for k in ("fee", "funding"):
        x = _f(v.get(k))
        if x is not None:
            out[k] = x
    return out


def _pending(e: Any) -> dict[str, Any] | None:
    """Ордер входа (рыночный), исполнение которого ещё проверяется:
    бумага, сторона, цена OKX на решении, когда отправлен; мусор — None."""
    if not isinstance(e, dict) or not isinstance(e.get("inst"), str) or _side(e.get("side")) is None:
        return None
    px, at = _f(e.get("last")), _f(e.get("at"))
    if px is None or px <= 0 or at is None:
        return None
    return {"inst": e["inst"], "side": _side(e.get("side")), "px": px, "at": int(at)}


def _skips(raw: Any, now_ms: int) -> dict[str, int]:
    """Пропуски сигналов по причинам за сутки (служба считает по часам), по убыванию."""
    skips: dict[str, int] = {}
    for h, bucket in raw.items() if isinstance(raw, dict) else ():
        try:
            hour = int(h)
        except ValueError:
            continue
        if not isinstance(bucket, dict) or not now_ms - 24 * 3_600_000 < hour + 3_600_000:
            continue
        for code, n in bucket.items():
            x = _f(n)
            if isinstance(code, str) and x is not None and x > 0:
                skips[code] = skips.get(code, 0) + int(x)
    return dict(sorted(skips.items(), key=lambda kv: -kv[1]))


def live(data_dir: str = DATA_DIR, now: float | None = None) -> dict[str, Any] | None:
    """Реальная торговля (служба whale-autotrade, WhaleScanner/tools/autotrade_live.py):
    её состояние и закрытые сделки — из каталога модуля. Ключей там нет.
    Службы нет (не ставили) — None. Всё приводится к договору с вкладкой
    (src/lib/autotrade.ts validAutotrade): испорченная строка файла — без
    неё, а не ответ, который вкладка отвергнет целиком."""
    d = os.path.join(data_dir, "live")
    try:
        with open(os.path.join(d, "state.json"), encoding="utf-8") as f:
            st = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(st, dict):
        return None
    now_ms = int((now if now is not None else time.time()) * 1000)
    trades, stats, curve = _history(d, now_ms)
    beat = _i(st.get("heartbeat"))
    positions = [{"instId": p["instId"], **({"upl": _s(p["upl"])} if _s(p.get("upl")) not in (None, "") else {})}
                 for p in _list(st.get("positions")) if isinstance(p, dict) and isinstance(p.get("instId"), str)]
    sk = st.get("last_skip")
    skip = ({"coin": sk["coin"], "side": sk["side"], "why": sk["why"], "at": _f(sk.get("at"))}
            if isinstance(sk, dict) and isinstance(sk.get("coin"), str) and _side(sk.get("side")) is not None
            and isinstance(sk.get("why"), str) and _f(sk.get("at")) is not None else None)
    # Исключённые бумаги — на неделю (служба убирает истёкшие раз в 10 минут).
    blocked = sorted(k for k, v in (st.get("blocked") or {}).items()
                     if isinstance(k, str) and isinstance(v, dict) and v.get("permanent") is True
                     and _f(v.get("at")) is not None and now_ms - (_f(v.get("at")) or 0) < BLOCK_MS) \
        if isinstance(st.get("blocked"), dict) else []
    # Запрет ключу (OKX 50124 и т.п.): ордера на рынок не проходят — вкладка
    # показывает это сразу, а не как «нет сигналов».
    kp = st.get("key_problem")
    key_problem = kp["why"] if isinstance(kp, dict) and isinstance(kp.get("why"), str) else ""
    pend = _pending(st.get("entering"))
    # Опрос отобранных на Hyperliquid по кругу: кто последний, когда, удачно ли; сколько в круге.
    sc = st.get("scan")
    # hot — трейдеры с открытыми копиями: мимо круга, каждые 30 с (служба, 05.12.2026).
    # ws — WebSocket Hyperliquid (служба, 15.12.2026): на связи ли, на скольких подписан, последняя сделка трейдера.
    ws = sc.get("ws") if isinstance(sc, dict) else None
    scan = ({"at": _i(sc.get("at")), "wallet": sc["wallet"][:66], "wallets": _i(sc.get("wallets")),
             "hot": max(0, _i(sc.get("hot"))), "ok": sc.get("ok") is True,
             **({"ws": {"on": ws.get("on") is True, "users": min(10, max(0, _i(ws.get("users")))),
                        "event": max(0, _i(ws.get("event")))}} if isinstance(ws, dict) else {})}
            if isinstance(sc, dict) and isinstance(sc.get("wallet"), str) and _f(sc.get("at")) is not None else None)
    skips = _skips(st.get("skips"), now_ms)
    # Свои позиции бота: новых — до 3 (стойла службы), записей всего — до 12 (OPENS_KEEP).
    opens = [x for x in (_open(v) for v in _list(st.get("opens"))) if x is not None][:12]
    return {
        "alive": bool(beat) and now_ms - beat < 120_000, "heartbeat": beat, "simulated": st.get("simulated") is True,
        "error": str(st.get("error") or ""), "equity": _f(st.get("equity")), "opens": opens,
        "leaders": _leaders(st.get("leaders")),
        "positions": positions, "last_skip": skip, "blocked": blocked, "key_problem": key_problem, "pending": pend,
        "scan": scan,
        "skips_24h": skips,
        "events": [e for e in _list(st.get("events")) if isinstance(e, str)][-20:],
        "stats": stats, "equity_curve": curve,
        "trades": [{k: v for k, v in t.items() if k not in ("fee", "funding")} for t in trades[-50:]],
    }


def _history(d: str, now_ms: int) -> tuple[list[dict[str, Any]], dict[str, Any], list[list[float]]]:
    """Закрытые сделки счёта (каталог live: свой или друга) по времени
    закрытия, их статистика и кривая итога (до 500 точек); испорченная
    строка файла — без неё."""
    trades: list[dict[str, Any]] = []
    try:
        with open(os.path.join(d, "trades.jsonl"), encoding="utf-8") as f:
            for line in f:
                try:
                    t = _trade(json.loads(line))
                except ValueError:
                    continue
                if t is not None:
                    trades.append(t)
    except OSError:
        pass
    trades.sort(key=lambda x: x["closed"])
    pnl = [float(t["pnl"]) for t in trades]
    wins, losses = [x for x in pnl if x > 0], [x for x in pnl if x <= 0]
    eq = peak = dd = 0.0
    curve: list[list[float]] = []
    for t in trades:
        eq += float(t["pnl"])
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
        curve.append([int(t["closed"]), round(eq, 2)])
    first = min((int(t["opened"]) for t in trades), default=0)
    days = max(1.0, (now_ms - first) / 86_400_000) if first else 1.0
    fees = sum(t.get("fee", 0.0) for t in trades)
    funding = sum(t.get("funding", 0.0) for t in trades)
    stats = {"trades": len(pnl), "win_pct": round(100 * len(wins) / len(pnl), 1) if pnl else 0.0,
             "net": round(sum(pnl), 2), "avg_win": round(sum(wins) / len(wins), 2) if wins else 0.0,
             "avg_loss": round(sum(losses) / len(losses), 2) if losses else 0.0,
             "pf": round(sum(wins) / -sum(losses), 3) if losses and sum(losses) < 0 else None,
             "max_dd": round(dd, 2), "per_day": round(len(pnl) / days, 2) if pnl else 0.0,
             "fees": round(fees, 2), "funding": round(funding, 2)}
    return trades, stats, curve[-500:]


def status(data_dir: str = DATA_DIR) -> dict[str, Any]:
    """Ответ вкладке владельца: модуль включён ли, реальная торговля, счета
    друзей, сохранённые и забаненные трейдеры."""
    lv = live(data_dir)
    ban = banned(data_dir)
    lead = lv.get("leaders") if lv is not None else None
    if lead:   # забанен только что — служба вычеркнет его в течение минуты, во вкладке — сразу
        gone = {b["wallet"] for b in ban}
        top = [t for t in lead["top"] if t["wallet"] not in gone]
        cut = [t for t in lead["top"] if t["wallet"] in gone]
        if cut:   # и в счётчиках — как у службы: отобранных меньше, в бане больше; и в перепроверке по Hyperliquid
            lead.update(top=top, count=max(0, lead["count"] - len(cut)), banned=lead.get("banned", 0) + len(cut))
            for k, mark in (("hl_ok", "ok"), ("hl_wait", "wait")):
                if k in lead:
                    lead[k] = max(0, lead[k] - sum(1 for t in cut if t.get("hl") == mark))
    bg = bitget(data_dir)
    return {"ok": True, "on": is_on(data_dir), "live": lv, "accounts": accounts(data_dir),
            "kept": kept(data_dir), "banned": ban, **({"bitget": bg} if bg is not None else {})}


# Портфель элитного трейдера Bitget (служба: autotrade_live.BITGET_DIR) — свои live/ и switch.json.
# Обычный счёт Bitget (каталог «bitget») удалён 15.12.2026: на Bitget — только копи-трейдинг.
BITGET_DIR = "bitget_elite"


def bitget(data_dir: str = DATA_DIR, now: float | None = None) -> dict[str, Any] | None:
    """Портфель элитного трейдера Bitget (правила владельца 14–15.12.2026:
    параллельно со своим OKX, на Bitget — только копи-трейдинг, подписчики
    повторяют сделки бота): включён ли его «Старт», состояние и сделки — как у
    своего OKX (live). Служба его не подключала (ключа нет) — None."""
    home = os.path.join(data_dir, BITGET_DIR)
    if not os.path.isdir(home):
        return None
    return {"on": is_on(home), "live": live(home, now)}


def bitget_cmd(on: bool, data_dir: str = DATA_DIR) -> dict[str, Any]:
    """«Старт»/«Стоп» портфеля элитного трейдера Bitget — свой выбор, отдельно
    от OKX. Служба его не подключала — no_bitget (ключ — в /etc/whale-autotrade.env)."""
    if bitget(data_dir) is None:
        return {"ok": False, "error": "no_bitget"}
    why = _try_set(on, os.path.join(data_dir, BITGET_DIR))
    if why:
        return why
    print(f"[AUTO] Bitget {'старт' if on else 'стоп'} (владелец)", flush=True)
    return status(data_dir)


def start_cmd(data_dir: str = DATA_DIR) -> dict[str, Any]:
    """Кнопка «Старт»: включить (служба начинает входить в сделки)."""
    why = _try_set(True, data_dir)
    if why:
        return why
    print("[AUTO] старт (владелец)", flush=True)
    return status(data_dir)


def stop_cmd(data_dir: str = DATA_DIR) -> dict[str, Any]:
    """Кнопка «Стоп»: выключить — служба перестаёт входить в сделки; открытую
    позицию ведёт вслед за трейдером до выхода."""
    why = _try_set(False, data_dir)
    if why:
        return why
    print("[AUTO] стоп (владелец)", flush=True)
    return status(data_dir)


# ── счета друзей ─────────────────────────────────────────────────────────────

ACCOUNTS_MAX = 500   # как в службе (autotrade_live.ACCOUNTS_MAX; правило владельца 01.12.2026)
SERVICE_BEAT_MS = 120_000   # служба пишет service.json каждые 5 с; старше 2 минут — не работает


@contextlib.contextmanager
def _reg_lock(data_dir: str) -> Iterator[None]:
    """accounts.json правят только под блокировкой файла (запросы API идут
    параллельно — два добавления разом не теряют друга)."""
    os.makedirs(data_dir, mode=0o700, exist_ok=True)   # каталог модуля — только владельцу, как везде
    fd = os.open(os.path.join(data_dir, "accounts.lock"), os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    os.fchmod(fd, 0o600)   # создан прежней версией с другими правами — только владельцу
    with os.fdopen(fd, "r+", encoding="utf-8") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def _service(data_dir: str) -> str:
    """Можно ли отдать службе ключ друга: '' — да; иначе причина. Служба не
    работает — ключ лежал бы открытым во входящем, пока её нет; нет ключа
    хранилища — служба его не сохранит."""
    try:
        with open(os.path.join(data_dir, "service.json"), encoding="utf-8") as f:
            got = json.load(f)
    except (OSError, ValueError):
        return "service_down"
    if not isinstance(got, dict) or int(time.time() * 1000) - _i(got.get("at")) > SERVICE_BEAT_MS:
        return "service_down"
    return "" if got.get("vault") is True else "no_vault"


_ACC_ID = re.compile(r"[0-9a-f]{8}")
_KEY_FIELDS = ("key", "secret", "passphrase")


def _registry(data_dir: str) -> list[dict[str, str]]:
    try:
        with open(os.path.join(data_dir, "accounts.json"), encoding="utf-8") as f:
            got = json.load(f)
    except (OSError, ValueError):
        return []
    rows = got.get("accounts") if isinstance(got, dict) else None
    return [{"id": r["id"], "name": str(r.get("name") or "")[:40]} for r in _list(rows)
            if isinstance(r, dict) and isinstance(r.get("id"), str) and _ACC_ID.fullmatch(r["id"])][:ACCOUNTS_MAX]


def _save_registry(data_dir: str, rows: list[dict[str, str]]) -> None:
    os.makedirs(data_dir, mode=0o700, exist_ok=True)
    _write_json(os.path.join(data_dir, "accounts.json"), {"accounts": rows})


def _home(data_dir: str, acc: str) -> str:
    return os.path.join(data_dir, "accounts", acc)


# Итог закрытых сделок счёта друга: путь → (mtime_ns, размер, сделок, итог).
# Файл только растёт, а вкладку открывают часто: 500 счетов × вся история на
# каждый показ — секунды CPU; файл не менялся — итог из памяти.
_TRADES_SUM: dict[str, tuple[int, int, int, float]] = {}


def _trades_sum(path: str) -> tuple[int, float]:
    """Сделок и итог по trades.jsonl; нет файла — (0, 0)."""
    try:
        st = os.stat(path)
    except OSError:
        _TRADES_SUM.pop(path, None)
        return 0, 0.0
    hit = _TRADES_SUM.get(path)
    if hit is not None and hit[:2] == (st.st_mtime_ns, st.st_size):
        return hit[2], hit[3]
    n, net = 0, 0.0
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    t = json.loads(line)
                except ValueError:
                    continue
                pnl = _f(t.get("pnl")) if isinstance(t, dict) else None
                if pnl is not None:
                    n, net = n + 1, net + pnl
    except OSError:
        return 0, 0.0
    _TRADES_SUM[path] = (st.st_mtime_ns, st.st_size, n, net)
    return n, net


def _brief(home: str, now_ms: int) -> dict[str, Any]:
    """Коротко о счёте друга — только state.json и итог trades.jsonl (до 500
    счетов на каждый показ вкладки — без разбора всего состояния)."""
    try:
        with open(os.path.join(home, "live", "state.json"), encoding="utf-8") as f:
            st = json.load(f)
    except (OSError, ValueError):
        st = None
    if not isinstance(st, dict):
        return {"alive": False, "equity": None, "opens": 0, "trades": 0, "net": 0.0, "error": "", "simulated": False}
    n, net = _trades_sum(os.path.join(home, "live", "trades.jsonl"))
    beat = _i(st.get("heartbeat"))
    return {"alive": bool(beat) and now_ms - beat < 120_000, "equity": _f(st.get("equity")),
            "opens": len([x for x in (_open(v) for v in _list(st.get("opens"))) if x is not None])
            + (1 if isinstance(st.get("entering"), dict) else 0),   # вход идёт — уже позиция
            "trades": n, "net": round(net, 2), "error": str(st.get("error") or "")[:300],
            "simulated": st.get("simulated") is True}


def accounts(data_dir: str = DATA_DIR, now: float | None = None) -> list[dict[str, Any]]:
    """Счета друзей для вкладки: имя, включён ли, на связи ли служба по нему,
    капитал, позиций бота, итог закрытых сделок и ошибка (ключ не принят и т.п.).
    Ключей здесь нет."""
    now_ms = int((now if now is not None else time.time()) * 1000)
    return [{"id": r["id"], "name": r["name"], "on": is_on(_home(data_dir, r["id"])),
             **_brief(_home(data_dir, r["id"]), now_ms)} for r in _registry(data_dir)]


ACCOUNT_TRADES = 200   # сделок друга в развороте — последние (статистика — по всем)


def account_detail(acc: str, data_dir: str = DATA_DIR, now: float | None = None) -> dict[str, Any]:
    """Разворот друга во вкладке: статистика по всем его закрытым сделкам,
    кривая итога, история (последние ACCOUNT_TRADES сделок, с трейдером),
    позиции бота на его счёте сейчас и журнал бота по нему. Только чтение;
    ключей здесь нет. Нет такого друга — not_found."""
    if not (isinstance(acc, str) and _ACC_ID.fullmatch(acc)) or not any(r["id"] == acc for r in _registry(data_dir)):
        return {"ok": False, "error": "not_found"}
    d = os.path.join(_home(data_dir, acc), "live")
    trades, stats, curve = _history(d, int((now if now is not None else time.time()) * 1000))
    try:
        with open(os.path.join(d, "state.json"), encoding="utf-8") as f:
            st = json.load(f)
    except (OSError, ValueError):
        st = None
    state = st if isinstance(st, dict) else {}
    return {"ok": True, "id": acc, "stats": stats, "equity_curve": curve,
            "trades": [{k: v for k, v in t.items() if k not in ("fee", "funding")} for t in trades[-ACCOUNT_TRADES:]],
            "opens": [x for x in (_open(v) for v in _list(state.get("opens"))) if x is not None][:12],
            "events": [e for e in _list(state.get("events")) if isinstance(e, str)][-20:]}


def _key_of(body: dict[str, Any]) -> dict[str, str] | None:
    """Ключ OKX из запроса: три строки ASCII без пробелов, до 128 знаков; иначе None."""
    got = {k: body.get(k) for k in _KEY_FIELDS}
    if all(isinstance(v, str) and 0 < len(v) <= 128 and v.isascii() and v.strip() == v and " " not in v
           for v in got.values()):
        return {k: str(v) for k, v in got.items()}
    return None


def _write_inbox(data_dir: str, acc: str, key: dict[str, str]) -> None:
    """Входящий ключ — только владельцу службы (600); служба сразу шифрует его и стирает."""
    home = _home(data_dir, acc)
    os.makedirs(home, mode=0o700, exist_ok=True)
    path = os.path.join(home, "key.inbox")
    tmp = path + ".tmp"
    if os.path.exists(tmp):
        os.remove(tmp)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(key, f)
    os.replace(tmp, path)


def account_add(body: dict[str, Any], data_dir: str = DATA_DIR) -> dict[str, Any]:
    """Добавить друга: имя и ключ OKX (права — только «Торговля»). Новый счёт —
    выключен: торговля — после «Старт» у него."""
    name = body.get("name")
    if not (isinstance(name, str) and 0 < len(name.strip()) <= 40):
        return {"ok": False, "error": "bad_name"}
    key = _key_of(body)
    if key is None:
        return {"ok": False, "error": "bad_key"}
    why = _service(data_dir)
    if why:
        return {"ok": False, "error": why}
    with _reg_lock(data_dir):
        rows = _registry(data_dir)
        if len(rows) >= ACCOUNTS_MAX:
            return {"ok": False, "error": "too_many"}
        acc = secrets.token_hex(4)
        try:
            _write_inbox(data_dir, acc, key)
            _save_registry(data_dir, [*rows, {"id": acc, "name": name.strip()}])
        except OSError as e:
            print(f"[AUTO] счёт друга: не записать в {data_dir}: {e.strerror or e}", flush=True)
            return {"ok": False, "error": "no_write"}
    print(f"[AUTO] счёт друга добавлен: {acc} (владелец)", flush=True)
    return status(data_dir)


def account_key(body: dict[str, Any], data_dir: str = DATA_DIR) -> dict[str, Any]:
    """Заменить ключ OKX друга (ключ не принят, сменился). Под замком списка:
    иначе удаление друга между проверкой и записью оставило бы открытый ключ
    во входящем удалённого счёта — служба его уже не читает и не стирает.
    Новый ключ служба проверяет, а прежний работает, пока новый не принят."""
    key = _key_of(body)
    if key is None:
        return {"ok": False, "error": "bad_key"}
    acc = body.get("id")
    with _reg_lock(data_dir):
        if not any(r["id"] == acc for r in _registry(data_dir)):
            return {"ok": False, "error": "not_found"}
        why = _service(data_dir)
        if why:
            return {"ok": False, "error": why}
        try:
            _write_inbox(data_dir, str(acc), key)
        except OSError as e:
            print(f"[AUTO] счёт друга: не записать в {data_dir}: {e.strerror or e}", flush=True)
            return {"ok": False, "error": "no_write"}
    print(f"[AUTO] счёт друга {acc}: новый ключ (владелец)", flush=True)
    return status(data_dir)


def account_switch(body: dict[str, Any], on: bool, data_dir: str = DATA_DIR) -> dict[str, Any]:
    """«Старт»/«Стоп» счёта друга: «Стоп» — новых входов нет, открытые бот ведёт до выхода."""
    acc = body.get("id")
    with _reg_lock(data_dir):   # не воскрешать каталог удалённого счёта
        if not any(r["id"] == acc for r in _registry(data_dir)):
            return {"ok": False, "error": "not_found"}
        why = _try_set(on, _home(data_dir, str(acc)))
    if why:
        return why
    print(f"[AUTO] счёт друга {acc}: {'старт' if on else 'стоп'} (владелец)", flush=True)
    return status(data_dir)


# Сделки удалённого друга — сюда (<счёт>-<мс>.jsonl), как у службы
# (autotrade_live.archive_trades): сохранённые по ним трейдеры остаются.
KEPT_HISTORY = "kept_history"


def _archive_trades(data_dir: str, home: str, acc: str) -> None:
    src = os.path.join(home, "live", "trades.jsonl")
    with contextlib.suppress(OSError):
        if os.path.getsize(src) > 0:
            dst = os.path.join(data_dir, KEPT_HISTORY)
            os.makedirs(dst, mode=0o700, exist_ok=True)
            os.replace(src, os.path.join(dst, f"{acc}-{int(time.time() * 1000)}.jsonl"))


def account_remove(body: dict[str, Any], data_dir: str = DATA_DIR) -> dict[str, Any]:
    """Удалить друга: только остановленного и без позиций бота (иначе позиции
    на его счёте остались бы без присмотра); ключ (хранилище) — стирается,
    сделки — в KEPT_HISTORY (сохранённые трейдеры — навсегда)."""
    acc = body.get("id")
    with _reg_lock(data_dir):
        rows = _registry(data_dir)
        if not any(r["id"] == acc for r in rows):
            return {"ok": False, "error": "not_found"}
        home = _home(data_dir, str(acc))
        if is_on(home) or _brief(home, 0)["opens"]:
            return {"ok": False, "error": "busy"}
        try:
            _save_registry(data_dir, [r for r in rows if r["id"] != acc])
            _archive_trades(data_dir, home, str(acc))
            shutil.rmtree(home, ignore_errors=True)
            _TRADES_SUM.pop(os.path.join(home, "live", "trades.jsonl"), None)
        except OSError as e:
            print(f"[AUTO] счёт друга: не записать в {data_dir}: {e.strerror or e}", flush=True)
            return {"ok": False, "error": "no_write"}
    print(f"[AUTO] счёт друга {acc} удалён (владелец)", flush=True)
    return status(data_dir)


def account_switch_all(on: bool, data_dir: str = DATA_DIR) -> dict[str, Any]:
    """«Старт всем»/«Стоп всем» друзьям (свой счёт — своей кнопкой)."""
    with _reg_lock(data_dir):   # первый отказ записи — остальных не трогаем, причина — в ответ
        why = next((w for r in _registry(data_dir) if (w := _try_set(on, _home(data_dir, r["id"])))), None)
    if why:
        return why
    print(f"[AUTO] все счета друзей: {'старт' if on else 'стоп'} (владелец)", flush=True)
    return status(data_dir)


# ── трейдер целиком ─────────────────────────────────────────────────────────

_CARD = ("trades", "wins", "pnl", "hold_h", "first", "days", "entries", "liq", "plus", "minus", "deps", "acct", "roi",
         "last", "short", "edge", "worst", "down", "turn", "sr", "dsr", "deposits")
_PERIOD = re.compile(r"[A-Za-z]{1,20}")


def _row(r: Any, kinds: str) -> list[Any] | None:
    """Строка таблицы из файла службы по образцу kinds (s — строка до 24
    знаков, n — число, b — да/нет); не та длина или тип — None."""
    if not (isinstance(r, list) and len(r) == len(kinds)):
        return None
    out: list[Any] = []
    for v, k in zip(r, kinds, strict=True):
        if k == "s" and isinstance(v, str):
            out.append(v[:24])
        elif k == "b" and isinstance(v, bool):
            out.append(v)
        elif k == "n" and _f(v) is not None:
            out.append(_f(v))
        else:
            return None
    return out


def _rows(v: Any, kinds: str, limit: int = 30) -> list[list[Any]]:
    return [x for x in (_row(r, kinds) for r in _list(v)[:limit]) if x is not None]


def _nums(v: Any, keys: tuple[str, ...]) -> dict[str, float]:
    """Числовые поля словаря из файла службы; мусор — без поля."""
    d = v if isinstance(v, dict) else {}
    return {k: x for k in keys if (x := _f(d.get(k))) is not None}


def _profile(v: Any) -> dict[str, Any] | None:
    """Профиль трейдера с Hyperliquid (служба: hl_profile, раз в сутки) — по
    договору (types.ts AtProfile) или ничего."""
    if not isinstance(v, dict) or _f(v.get("at")) is None:
        return None
    perp: dict[str, Any] = {}
    for dex, st in (v.get("perp") or {}).items() if isinstance(v.get("perp"), dict) else ():
        if dex in ("main", "xyz") and isinstance(st, dict):
            perp[dex] = {**_nums(st, ("acct", "ntl", "margin", "withdrawable")), "pos": _rows(st.get("pos"), "snnnnnnbnnn")}
    port = {k: _nums(x, ("acct", "pnl", "vlm")) for k, x in list((v.get("portfolio") or {}).items())[:12]
            if isinstance(k, str) and _PERIOD.fullmatch(k)} if isinstance(v.get("portfolio"), dict) else {}
    fl = v.get("fills")
    fills: dict[str, Any] = fl if isinstance(fl, dict) else {}
    first = _i(v.get("first"))   # первая фьючерсная сделка, мс (служба: profile_first)
    return {"at": _i(v.get("at")), **({"first": first} if first > 0 else {}),
            "perp": perp, "spot": _rows(v.get("spot"), "snnn"), "portfolio": port,
            "fills": {**_nums(fills, ("n", "from", "to", "closes", "wins", "win_pct", "pnl", "plus", "minus", "fees", "volume", "liq")),
                      "coins": _rows(fills.get("coins"), "snn", 10)},
            "orders": [r for r in _rows(v.get("orders"), "ssnnnsb") if r[1] in ("buy", "sell")],
            "stake": _nums(v.get("stake"), ("delegated", "undelegated", "totalPendingWithdrawal"))}


def trader_detail(wallet: Any, data_dir: str = DATA_DIR, now: float | None = None) -> dict[str, Any]:
    """Разворот трейдера во вкладке (правило владельца 06.12.2026: «вся
    информация о трейдере»): из отбора на сутки (служба: trader_card в
    leaders.top; сохранённый не из кандидатов — его карточка отбора по сделкам
    с Hyperliquid, kept_cards.json), снимок его счёта из опроса (hl_snap), профиль с Hyperliquid
    раз в сутки (profiles.json), сохранённый ли, и наши сделки с ним на своём
    счёте. Только чтение. Ничего о нём нет — not_found."""
    if not (isinstance(wallet, str) and _WALLET.fullmatch(wallet)):
        return {"ok": False, "error": "not_found"}
    d = os.path.join(data_dir, "live")
    try:
        with open(os.path.join(d, "state.json"), encoding="utf-8") as f:
            st = json.load(f)
    except (OSError, ValueError):
        st = None
    st = st if isinstance(st, dict) else {}
    lead = st.get("leaders") if isinstance(st.get("leaders"), dict) else {}
    top = next((t for t in _list(lead.get("top")) if isinstance(t, dict) and t.get("wallet") == wallet), None)
    card: dict[str, Any] | None = _nums(top, _CARD) if top is not None else None
    # Карточка по его полным сделкам с Hyperliquid (служба: kept_cards.json — у сохранённых, кандидатов и
    # пограничных; правило владельца 12.12.2026: база бота — сито, Hyperliquid — правда) — первой; сверка —
    # один раз (14.12.2026): и прошлых суток. Нет её — цифры отбора по базе.
    hl = _kept_card(_traders(data_dir, "kept_cards.json").get(wallet))
    if hl is not None:
        card = hl
    sn = (st.get("hl_snap") or {}).get(wallet) if isinstance(st.get("hl_snap"), dict) else None
    snap = {"at": _i(sn.get("at")), "acct": _f(sn.get("acct")) or 0.0, "pos": _rows(sn.get("pos"), "snnnnbnnn")} \
        if isinstance(sn, dict) and _f(sn.get("at")) is not None else None
    profile = _profile(_traders(data_dir).get(wallet))
    trades, _stats, _curve = _history(d, int((now if now is not None else time.time()) * 1000))
    ours = [t for t in trades if t.get("wallet") == wallet]
    saved = next((k for k in kept(data_dir) if k["wallet"] == wallet), None)
    if card is None and snap is None and profile is None and saved is None and not ours:
        return {"ok": False, "error": "not_found"}
    return {"ok": True, "wallet": wallet, "card": card, "now": snap, "profile": profile, "kept": saved,
            "ours": {"trades": len(ours), "wins": sum(1 for t in ours if t["pnl"] > 0),
                     "net": round(sum(float(t["pnl"]) for t in ours), 2)},
            "trades": [{k: v for k, v in t.items() if k not in ("fee", "funding")} for t in ours[-20:]]}


# ── сохранённые трейдеры ─────────────────────────────────────────────────────

_WALLET = re.compile(r"0x[0-9a-fA-F]{40}")


def _stamps(data_dir: str, name: str = "kept_removed.json") -> dict[str, int]:
    """Файл {кошелёк: когда мс}: удалённые владельцем (kept_removed.json),
    добавленные им из отобранных (kept_added.json), забаненные (kept_banned.json)
    или последние сделки трейдеров (last_trades.json — пишет служба)."""
    try:
        with open(os.path.join(data_dir, name), encoding="utf-8") as f:
            got = json.load(f)
    except (OSError, ValueError):
        return {}
    return {w: _i(t) for w, t in got.items() if isinstance(w, str) and _WALLET.fullmatch(w)} if isinstance(got, dict) else {}


def kept(data_dir: str = DATA_DIR) -> list[dict[str, Any]]:
    """Сохранённые трейдеры — только добавленные владельцем (правило владельца
    06.12.2026: «других правил быть не должно») — с нашей статистикой из
    kept.json службы; удалённый или забаненный владельцем после расчёта — уже без него."""
    try:
        with open(os.path.join(data_dir, "kept.json"), encoding="utf-8") as f:
            got = json.load(f)
    except (OSError, ValueError):
        got = {}   # служба ещё не считала — добавленные владельцем всё равно видны
    got = got if isinstance(got, dict) else {}
    at, removed, added = _i(got.get("at")), _stamps(data_dir), _stamps(data_dir, "kept_added.json")
    out = []
    for r in _list(got.get("kept"))[:KEPT_MAX]:
        if not (isinstance(r, dict) and isinstance(r.get("wallet"), str) and _WALLET.fullmatch(r["wallet"])):
            continue
        if removed.get(r["wallet"], -1) >= at:
            continue   # владелец удалил — служба пересчитает список в течение минуты
        nums = {k: _f(r.get(k)) for k in ("trades", "wins", "pnl", "accounts", "since")}
        if all(x is not None for x in nums.values()):
            out.append({"wallet": r["wallet"], **{k: (round(x, 2) if k == "pnl" else int(x)) for k, x in nums.items() if x is not None}})
    # Добавлен владельцем после расчёта службы — уже сохранён (служба пересчитает в течение минуты).
    have = {r["wallet"] for r in out}
    for w, t in sorted(added.items(), key=lambda kv: kv[1]):
        if w not in have and t > at and t > removed.get(w, -1):
            out.append({"wallet": w, "trades": 0, "wins": 0, "pnl": 0.0, "accounts": 0, "since": t})
    traders, hist, cards = _traders(data_dir), _traders(data_dir, "perp_history.json"), _traders(data_dir, "kept_cards.json")
    last = _last_trades(data_dir, traders)
    for r in out:
        card = _kept_card(cards.get(r["wallet"]))
        if card is not None:   # отбор по его сделкам с Hyperliquid (правило владельца 11.12.2026: «всю инфу хочу видеть»)
            r["card"] = card
        if last.get(r["wallet"], 0) > 0:
            r["last"] = last[r["wallet"]]
        p = traders.get(r["wallet"])
        first = _i(p.get("first")) if isinstance(p, dict) else 0
        if first > 0:   # первая фьючерсная сделка (правило владельца 06.12.2026: «сколько дней счёту»)
            r["first"] = first
        st = _perp_stats(p, hist.get(r["wallet"]))
        if st is not None:
            r["perp"] = st
    return _rate(out)


def _kept_card(c: Any) -> dict[str, Any] | None:
    """Карточка отбора сохранённого (служба: kept_cards.json, раз в сутки — по
    его сделкам с Hyperliquid за 180 дней): числа, как у кандидата (_CARD),
    какие правила отбора он не прошёл бы (fails, по порядку) и каких по
    карточке не проверить (unsure: окно неполное, капитала нет, умение не
    посчитано), на какие сутки (day), с какой даты сделки сплошь до сегодня
    (from) и не всё ли окно (capped: Hyperliquid хранит последние 10 000
    сделок). Нет суток или мусор — None."""
    if not isinstance(c, dict) or _i(c.get("day")) <= 0:
        return None
    first = _i(c.get("from"))
    return {**_nums(c, _CARD), "fails": _names(c.get("fails")), "unsure": _names(c.get("unsure")), "day": _i(c.get("day")),
            **({"from": first} if first > 0 else {}), **({"capped": True} if c.get("capped") is True else {})}


def _names(v: Any) -> list[str]:
    """Названия правил из файла службы: строки, не длиннее 120, не больше 16; мусор — пусто."""
    return [x[:120] for x in v[:16] if isinstance(x, str)] if isinstance(v, list) else []


def _perp_stats(p: Any, h: Any) -> dict[str, Any] | None:
    """Фьючерсы трейдера за весь период его торгов (правила владельца
    06.12.2026: «рейтинг на основе его фьючерсов — винрейт, ROI и
    профит-фактор, спот не интересует», «за весь период его торгов»):
    закрытий, винрейт %, профит-фактор (плюсы / минусы; минусов нет — None:
    бесконечность) и с какой сделки — по истории службы (perp_history.json:
    все фьючерсные сделки, что отдаёт Hyperliquid, — он хранит последние
    10 000, — и всё новое потом); ROI % за всё время — итог фьючерсов за всё
    время от среднего капитала фьючерсов (profiles.json, perpAllTime; профиля
    нового вида нет или капитала не было — None). Истории ещё нет (служба не
    догнала её ни разу) или закрытий нет — None."""
    if not isinstance(h, dict) or _i(h.get("at")) <= 0:
        return None
    closes, wins, plus, minus = (_f(h.get(k)) for k in ("closes", "wins", "plus", "minus"))
    if closes is None or wins is None or plus is None or minus is None or closes <= 0 or not 0 <= wins <= closes \
            or plus < 0 or minus < 0:
        return None   # порча записи — без места, а не винрейт больше 100 %
    port = p.get("portfolio") if isinstance(p, dict) and _i(p.get("v")) >= 3 else None
    every = port.get("perpAllTime") if isinstance(port, dict) else None
    every = every if isinstance(every, dict) else {}
    pnl, avg = _f(every.get("pnl")), _f(every.get("avg"))
    return {"closes": int(closes), "wr": round(100 * wins / closes, 1), "from": _i(h.get("from")),
            "roi": round(100 * pnl / avg, 1) if pnl is not None and avg is not None and avg > 0 else None,
            "pf": round(plus / minus, 2) if minus > 0 else None}


def _rate_keys(s: dict[str, Any]) -> tuple[float, float, float]:
    """Винрейт, ROI, профит-фактор для сравнения: ROI нет — ниже всех, профит-фактор без минусов — выше всех."""
    return (float(s["wr"]), -math.inf if s["roi"] is None else float(s["roi"]), math.inf if s["pf"] is None else float(s["pf"]))


def _rate(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Рейтинг сохранённых по фьючерсам за весь период (правило владельца
    06.12.2026): место по каждому из трёх — винрейт, ROI, профит-фактор (больше — выше;
    ROI нет — ниже всех, профит-фактор без минусов — выше всех; равные —
    одно место), итог — по среднему из трёх мест (при равном — выше винрейт,
    потом ROI). В чистом убытке (ROI за всё время ниже 0 или профит-фактор
    ниже 1; правило владельца 07.12.2026) — всегда после прибыльных: места
    внутри каждой группы — так же, по трём. Без фьючерсной статистики
    (истории ещё нет) — после всех, без места."""
    rated = [r for r in rows if "perp" in r]
    for r in rated:
        s = r["perp"]
        s["loss"] = (s["roi"] is not None and s["roi"] < 0) or (s["pf"] is not None and s["pf"] < 1)
    ranked = [*_rank([r for r in rated if not r["perp"]["loss"]]), *_rank([r for r in rated if r["perp"]["loss"]])]
    for i, r in enumerate(ranked, 1):
        r["perp"]["place"] = i
    return ranked + [r for r in rows if "perp" not in r]


def _rank(rated: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Порядок группы по среднему из трёх мест (винрейт, ROI, профит-фактор)."""
    val = {r["wallet"]: _rate_keys(r["perp"]) for r in rated}
    score = {w: sum(1 + sum(o[j] > v[j] for o in val.values()) for j in range(3)) / 3 for w, v in val.items()}
    return sorted(rated, key=lambda r: (score[r["wallet"]], -val[r["wallet"]][0], -val[r["wallet"]][1]))


def _traders(data_dir: str, name: str = "profiles.json") -> dict[str, Any]:
    """Файл службы {"traders": {кошелёк: запись}} как есть: профили трейдеров с
    Hyperliquid (profiles.json, раз в сутки) или история фьючерсов сохранённых
    (perp_history.json); нет файла или порча — пусто."""
    try:
        with open(os.path.join(data_dir, name), encoding="utf-8") as f:
            got = json.load(f)
    except (OSError, ValueError):
        return {}
    traders = got.get("traders") if isinstance(got, dict) else None
    return traders if isinstance(traders, dict) else {}


def _last_trades(data_dir: str, traders: dict[str, Any]) -> dict[str, int]:
    """Последняя сделка трейдера, мс (правило владельца 06.12.2026: «возле
    каждого сохранённого — его последняя сделка»): позднее из двух — служба
    увидела, что его позиции изменились (last_trades.json, по опросу
    Hyperliquid), и последняя сделка в его профиле (profiles.json, userFills
    раз в сутки)."""
    last = _stamps(data_dir, "last_trades.json")
    for w, p in traders.items():
        fills = p.get("fills") if isinstance(p, dict) else None
        t = _i(fills.get("to")) if isinstance(fills, dict) else 0
        if isinstance(w, str) and _WALLET.fullmatch(w) and t > last.get(w, 0):
            last[w] = t
    return last


def _wallet_of(body: dict[str, Any]) -> str | None:
    """Кошелёк из запроса владельца — адрес (0x и 40 шестнадцатеричных), в
    нижнем регистре, как его пишут служба и Hyperliquid; иначе None."""
    w = body.get("wallet")
    return w.lower() if isinstance(w, str) and _WALLET.fullmatch(w) else None


def _stamp(data_dir: str, w: str, put: tuple[str, ...], drop: tuple[str, ...] = ()) -> str:
    """Списки владельца {кошелёк: когда мс}: в файлы put — кошелёк с этой
    минутой, из файлов drop — убрать его. Ошибка записи — текст, иначе пусто."""
    with _reg_lock(data_dir):
        now = int(time.time() * 1000)
        try:
            for name in (*put, *drop):
                got = _stamps(data_dir, name)
                if name in put:
                    got[w] = now
                elif w in got:
                    del got[w]
                else:
                    continue
                _write_json(os.path.join(data_dir, name), got)
        except OSError as e:
            return str(e.strerror or e)
    return ""


def kept_add(body: dict[str, Any], data_dir: str = DATA_DIR) -> dict[str, Any]:
    """Сохранить трейдера (правило владельца 06.12.2026: «торгуем только с
    сохранёнными»): из отобранных или вручную по адресу (правило владельца
    11.12.2026); с этой минуты бот входит по его сигналам; был в бане — бан снят."""
    w = _wallet_of(body)
    if w is None:
        return {"ok": False, "error": "bad_wallet"}
    err = _stamp(data_dir, w, ("kept_added.json",), ("kept_banned.json",))
    if err:
        print(f"[AUTO] сохранённый трейдер: не записать в {data_dir}: {err}", flush=True)
        return {"ok": False, "error": "no_write"}
    print(f"[AUTO] трейдер {w[:10]}… сохранён (владелец)", flush=True)
    return status(data_dir)


def banned(data_dir: str = DATA_DIR) -> list[dict[str, Any]]:
    """Забаненные владельцем кандидаты (kept_banned.json), новые — первыми:
    служба их не опрашивает и не показывает в отобранных."""
    return [{"wallet": w, "at": t} for w, t in sorted(_stamps(data_dir, "kept_banned.json").items(),
                                                     key=lambda kv: -kv[1])][:KEPT_MAX]


def kept_ban(body: dict[str, Any], data_dir: str = DATA_DIR) -> dict[str, Any]:
    """Забанить кандидата (правило владельца 06.12.2026: «чтобы при изменении
    фильтров я не смотрел их повторно»): служба его больше не опрашивает, в
    отобранных его нет и при новых фильтрах; был сохранён — удалён."""
    w = _wallet_of(body)
    if w is None:
        return {"ok": False, "error": "bad_wallet"}
    err = _stamp(data_dir, w, ("kept_banned.json", "kept_removed.json"))
    if err:
        print(f"[AUTO] бан трейдера: не записать в {data_dir}: {err}", flush=True)
        return {"ok": False, "error": "no_write"}
    print(f"[AUTO] трейдер {w[:10]}… в бане (владелец)", flush=True)
    return status(data_dir)


def kept_unban(body: dict[str, Any], data_dir: str = DATA_DIR) -> dict[str, Any]:
    """Снять бан: проходит фильтр — снова в отобранных (сохранённым — только
    если владелец снова добавит)."""
    w = _wallet_of(body)
    if w is None:
        return {"ok": False, "error": "bad_wallet"}
    err = _stamp(data_dir, w, (), ("kept_banned.json",))
    if err:
        print(f"[AUTO] бан трейдера: не записать в {data_dir}: {err}", flush=True)
        return {"ok": False, "error": "no_write"}
    print(f"[AUTO] трейдер {w[:10]}… — бан снят (владелец)", flush=True)
    return status(data_dir)


def kept_remove(body: dict[str, Any], data_dir: str = DATA_DIR) -> dict[str, Any]:
    """Удалить сохранённого трейдера (только владелец, вручную): бот с ним
    больше не торгует; снова сохранённым он станет, только если владелец
    снова добавит его."""
    w = _wallet_of(body)
    if w is None:
        return {"ok": False, "error": "bad_wallet"}
    err = _stamp(data_dir, w, ("kept_removed.json",))
    if err:
        print(f"[AUTO] сохранённый трейдер: не записать в {data_dir}: {err}", flush=True)
        return {"ok": False, "error": "no_write"}
    print(f"[AUTO] сохранённый трейдер {w[:10]}… удалён (владелец)", flush=True)
    return status(data_dir)
