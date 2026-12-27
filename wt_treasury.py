"""Биткоины публичных компаний и биржевых фондов — из их официальной
отчётности в SEC.

Компании США сдают в SEC (американский регулятор) квартальные (10-Q) и
годовые (10-K) отчёты. С 2025 года число монет компания показывает
стандартным полем отчётности us-gaap:CryptoAssetNumberOfUnits; SEC отдаёт
его открыто (data.sec.gov, «companyconcept»), это государственные открытые
данные. Чужих сводок и сайтов самих компаний модуль не читает.

Компании — список ниже (COMPANIES): только те, кто это поле действительно
заполняет. MARA, Tesla, Coinbase и другие его не сдают — их здесь нет.
CleanSpark поле сдаёт, но цифры не сходятся с его же отчётами (1 641 BTC
в первом квартале 2026 г., 1 719 000 — во втором) — тоже нет.
Цифра — на дату последнего отчёта (end), она и показывается на экране.

Поле компании заполняют по-разному: монеты бывают в единицах «Bitcoin»,
«bitcoin», «BTC», «item»… (UNITS), а встречаются и опечатки масштаба
(GameStop: «1» в годовом отчёте между 4 710 и 4 709). Значение, которое
отличается от прошлого отчёта больше чем в JUMP раз, не берём — остаётся
прошлое.

Фонды (ETF, список ETFS) сдают в SEC те же квартальные и годовые отчёты.
Поля у фондов разные: число монет — CryptoAssetNumberOfUnits или
InvestmentOwnedBalanceContracts (у IBIT, TBIT — бывший ARKB, GBTC, BTC, EZBC), у
остальных — только стоимость монет в долларах (CryptoAssetFairValue,
InvestmentOwnedAtFairValue). fund_points отдаёт по фонду запас на конец
каждого квартала как есть (монеты и/или доллары) и комиссию; в монеты
доллары переводит wt_etf — по цене, которую дают сами отчёты.

SEC требует, чтобы в запросе было видно, кто спрашивает (User-Agent с
почтой для связи): строку берём из окружения WT_SEC_UA. Её нет — компании
не собираются. Не больше 10 запросов в секунду — у нас десяток раз в
полсуток.

Безопасность — как у wt_etf: только https к data.sec.gov, без
перенаправлений и прокси из окружения, ответ ограничен по размеру, JSON без
NaN и бесконечностей. Снаружи модуль ничего не принимает.
"""
from __future__ import annotations

import calendar
import contextlib
import http.client
import json
import math
import os
import re
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, TypeGuard

# (тикер, имя, страна, CIK в SEC).
COMPANIES: tuple[tuple[str, str, str, int], ...] = (
    ("MSTR", "Strategy", "US", 1050446),
    ("XXI", "Twenty One Capital", "US", 2070457),
    ("HUT", "Hut 8", "US", 1964789),
    ("RIOT", "Riot Platforms", "US", 1167419),
    ("XYZ", "Block", "US", 1512673),
    ("ABTC", "American Bitcoin", "US", 1755953),
    ("NAKA", "Nakamoto", "US", 1946573),
    ("GME", "GameStop", "US", 1326380),
    ("FLD", "Fold Holdings", "US", 1889123),
)
# Спотовые биткоин-ETF США: (тикер, имя, CIK в SEC).
ETFS: tuple[tuple[str, str, int], ...] = (
    ("IBIT", "iShares Bitcoin Trust", 1980994),
    ("FBTC", "Fidelity Wise Origin Bitcoin Fund", 1852317),
    ("GBTC", "Grayscale Bitcoin Trust", 1588489),
    ("BTC", "Grayscale Bitcoin Mini Trust", 2015034),
    # Бывший ARKB «Ark 21Shares Bitcoin ETF»: в ноябре 2026 г. — «21Shares Bitcoin ETF»,
    # тикер TBIT (SEC: тот же CIK; в наборе TFTC — ARKB по 11.12.2026, TBIT с 14.12.2026).
    ("TBIT", "21Shares Bitcoin ETF", 1869699),
    ("BITB", "Bitwise Bitcoin ETF", 1763415),
    ("HODL", "VanEck Bitcoin ETF", 1838028),
    ("BRRR", "CoinShares Bitcoin ETF", 1841175),
    ("EZBC", "Franklin Bitcoin ETF", 1992870),
    ("BTCO", "Invesco Galaxy Bitcoin ETF", 1855781),
    ("BTCW", "WisdomTree Bitcoin Fund", 1850391),
    ("MSBT", "Morgan Stanley Bitcoin Trust", 2103612),
    # Hashdex Bitcoin ETF — отчитывается как Hashdex Commodities Trust; в
    # отчётах только стоимость монет (CryptoAssetFairValue).
    ("DEFI", "Hashdex Bitcoin ETF", 1985840),
)
# Фонд сменил тикер (тот же фонд, тот же CIK): старый → нынешний. Потоки по
# старому тикеру — история того же фонда (wt_etf), копия отчётов с диска — тоже.
RENAMED: dict[str, str] = {"ARKB": "TBIT"}
# Поля фонда: число монет (с единицами) и стоимость монет в долларах — по
# порядку предпочтения; комиссия — доля в год.
ETF_COUNT = (("CryptoAssetNumberOfUnits", frozenset({"Bitcoin", "bitcoin", "BTC", "pure"})),
             ("InvestmentOwnedBalanceContracts", frozenset({"Bitcoin", "bitcoin", "BTC", "pure", "Number", "NUMBER"})))
ETF_FAIR = ("CryptoAssetFairValue", "InvestmentOwnedAtFairValue", "InvestmentInPhysicalCommoditiesFairValueDisclosure")
ETF_FEE = ("InvestmentCompanyExpenseRatioIncludingIncentiveFee", "InvestmentCompanyExpenseRatioBeforeIncentiveAllocation",
           "InvestmentCompanyExpenseRatioExcludingIncentiveFee", "InvestmentCompanyExpenseRatioAfterIncentiveAllocation")
# Отчёты фондов — с конца 2023 г. (запас GBTC до перехода в ETF — точка отсчёта).
ETF_FROM = "2023-12-31"
# Единицы, в которых компании пишут число биткоинов.
UNITS = frozenset({"Bitcoin", "bitcoin", "BTC", "Btcoin", "Bitcoins", "bitcoinUnit", "item", "Integer"})
JUMP = 20.0
# Меньше — не прошлый запас, а случайная цифра (GameStop: «1» в годовом).
JUMP_FLOOR = 10.0
# Запас компании по отчёту — меньше этого, BTC (больше — ошибка в отчёте).
COUNT_MAX = 3_000_000.0
HOST = "data.sec.gov"
# Даты — только ASCII-цифры: \d и strptime пустили бы и «２０２６» (полноширинные).
DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
QUARTER = re.compile(r"[0-9]{4}-(?:03-31|06-30|09-30|12-31)")
# Ключ квартала в копии на диске — unix-время строкой.
STAMP = re.compile(r"[0-9]{1,12}")
# Комиссия фонда — доля в год: правдоподобно до 3 %.
FEE_MAX = 0.03
BODY_MAX = 4 << 20
TTL = 12 * 3600.0
PAUSE = 0.2

Json = Any


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


def _tls() -> ssl.SSLContext:
    """TLS не старше 1.2 — явно, как в wt_etf и wt_halving: на Debian 13
    системный минимум ниже."""
    ctx = ssl.create_default_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx


_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect,
                                      urllib.request.HTTPSHandler(context=_tls()))


def _log(msg: str) -> None:
    clean = "".join(c if c.isprintable() else "?" for c in msg)
    with contextlib.suppress(OSError, ValueError):
        print(f"treasury: {clean[:300]}", file=sys.stderr)


def _ua() -> str:
    """Подпись запроса для SEC: из окружения, только печатные символы, с почтой."""
    ua = os.environ.get("WT_SEC_UA", "").strip()
    return ua if ua.isprintable() and "@" in ua and len(ua) <= 200 else ""


# Читаем кусками: срок — на весь ответ, а не на каждый кусок.
CHUNK = 64 << 10


def _fetch(url: str, timeout: float) -> bytes | None:
    """GET к SEC. Ошибка сети, ответ больше BODY_MAX или дольше timeout
    целиком — None, причина — в журнал (ревизия 27.12.2026: раньше — молча и
    без срока на весь ответ: источник, цедящий по байту, держал бы поток
    сборки часами, а по «SEC не ответил» было не понять, что чинить). Подписи
    запроса (почты для связи) в журнале нет: только код или вид ошибки."""
    u = urllib.parse.urlsplit(url)
    ua = _ua()
    if u.scheme != "https" or u.hostname != HOST or u.username or u.password or not ua:
        return None
    req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept-Encoding": "identity"})
    end = time.monotonic() + timeout
    try:
        with _opener.open(req, timeout=timeout) as r:
            buf = bytearray()
            while len(buf) <= BODY_MAX:
                if time.monotonic() > end:
                    _log(f"SEC: не уложился в {timeout:.0f} с")
                    return None
                chunk: bytes = r.read1(min(CHUNK, BODY_MAX + 1 - len(buf)))
                if not chunk:
                    return bytes(buf)
                buf += chunk
            _log(f"SEC: ответ больше {BODY_MAX} байт")
            return None
    except urllib.error.HTTPError as e:
        _log(f"SEC: HTTP {e.code}")
        return None
    except (OSError, ValueError, http.client.HTTPException) as e:
        _log(f"SEC: {type(e).__name__}")
        return None


def _finite(text: str) -> float:
    v = float(text)
    if not math.isfinite(v):
        raise ValueError("не конечное число")
    return v


def _no_constant(name: str) -> float:
    raise ValueError(f"{name} в JSON")


# Самое длинное целое в ответе SEC: доллары фонда — 12 цифр, с большим запасом.
INT_DIGITS = 18


def _int(text: str) -> int:
    """Целое из JSON — не длиннее INT_DIGITS цифр. Целое в сотни цифр — валидный
    JSON, но float() от него бросает OverflowError, а не ValueError: одно такое
    число в ответе источника роняло бы разбор целиком. Таких чисел не бывает."""
    if len(text.lstrip("-")) > INT_DIGITS:
        raise ValueError("слишком длинное целое")
    return int(text)


_DECODER = json.JSONDecoder(parse_float=_finite, parse_int=_int, parse_constant=_no_constant)


def _parse(raw: bytes | None) -> Json:
    if not raw:
        return None
    try:
        return _DECODER.decode(raw.decode())
    except (ValueError, RecursionError):
        return None


def _day(s: object) -> int:
    """'2026-06-30' → unix полночь UTC; не дата — 0."""
    if not isinstance(s, str) or not DATE.fullmatch(s):
        return 0
    try:
        return calendar.timegm(time.strptime(s, "%Y-%m-%d"))
    except (ValueError, OverflowError):
        return 0


def holding(concept: Json) -> tuple[float, int] | None:
    """Запас по ответу companyconcept: (BTC, дата отчёта unix) или None.

    Берём отчёты 10-Q и 10-K (и их поправки) в единицах UNITS; на дату — то,
    что сдано позже всего. Идём от свежей даты назад: значение, которое
    скачет больше чем в JUMP раз от предыдущей даты, пропускаем."""
    units = concept.get("units") if isinstance(concept, dict) else None
    if not isinstance(units, dict):
        return None
    by_end: dict[int, tuple[str, float]] = {}
    for unit, rows in units.items():
        if unit not in UNITS or not isinstance(rows, list):
            continue
        for r in rows:
            if not isinstance(r, dict) or not str(r.get("form") or "").startswith("10-"):
                continue
            end, val, filed = _day(r.get("end")), r.get("val"), str(r.get("filed") or "")
            if not end or isinstance(val, bool) or not isinstance(val, (int, float)) or not 0 <= val < COUNT_MAX:
                continue
            if end not in by_end or filed >= by_end[end][0]:
                by_end[end] = (filed, float(val))
    ends = sorted(by_end, reverse=True)
    for i, end in enumerate(ends):
        v = by_end[end][1]
        prev = by_end[ends[i + 1]][1] if i + 1 < len(ends) else None
        if prev is not None and prev >= JUMP_FLOOR and (v > prev * JUMP or v * JUMP < prev):
            continue
        return v, end
    return None


class _State:
    hit: tuple[float, list[list[Any]]] | None = None


_st = _State()
_lock = threading.Lock()
# Сборка идёт (у компаний и у фондов — своя): второй поток в это время SEC не
# спрашивает, а берёт прошлое (сборка ETF не ждёт SEC дольше wt_etf.SEC_WAIT —
# следующая может начаться, пока прошлая ещё спрашивает).
_co_busy = threading.Lock()
_fund_busy = threading.Lock()

# Копии последних сборок на диске (set_cache_dir): перезапуск API не
# спрашивает SEC заново, пока копия моложе TTL; старше — годится, пока SEC
# не ответил (не дольше FILE_MAX_AGE).
FILE_MAX_AGE = 7 * 86400


class _Files:
    dir: str | None = None


_files = _Files()


def set_cache_dir(path: str | None) -> None:
    _files.dir = path


def _file_load(name: str) -> tuple[float, Any] | None:
    """(monotonic «когда собрано», данные) из копии на диске или None."""
    if not _files.dir:
        return None
    try:
        with open(os.path.join(_files.dir, name), encoding="utf-8") as f:
            got = _parse(f.read().encode())
    except (OSError, ValueError):
        return None
    if not isinstance(got, dict) or "v" not in got:
        return None
    age = time.time() - float(got.get("at") or 0) if isinstance(got.get("at"), (int, float)) else FILE_MAX_AGE + 1
    if age > FILE_MAX_AGE:
        return None
    return time.monotonic() - max(0.0, age), got["v"]


def _file_save(name: str, v: Any) -> None:
    if not _files.dir:
        return
    path = os.path.join(_files.dir, name)
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        os.makedirs(_files.dir, exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"at": time.time(), "v": v}, f, separators=(",", ":"))
        os.replace(tmp, path)
    except (OSError, TypeError, ValueError) as e:
        _log(f"копия на диске: {e}")
        with contextlib.suppress(OSError):
            os.remove(tmp)


_CO = {t: (n, c) for t, n, c, _ in COMPANIES}


def _company_row(r: object) -> list[Any] | None:
    """Строка компании из копии на диске: тикер — из COMPANIES (имя и страна —
    оттуда же), запас — правдоподобный, дата — unix. Иное — копия испорчена,
    строки нет."""
    if not (isinstance(r, list) and len(r) == 6 and isinstance(r[3], str) and r[3] in _CO
            and _num_ok(r[4]) and 1 <= r[4] < COUNT_MAX and type(r[5]) is int and r[5] > 0):
        return None
    name, country = _CO[r[3]]
    return [name, "COMPANY", country, r[3], float(r[4]), r[5]]


def _build(prev: list[list[Any]]) -> tuple[list[list[Any]], int]:
    """(строки, сколько компаний SEC отдал). Компания, по которой SEC не
    ответил, — из прошлой сборки, а не пропадает."""
    old = {r[3]: r for r in prev}
    out: list[list[Any]] = []
    answered = 0
    for i, (ticker, name, country, cik) in enumerate(COMPANIES):
        if i:
            time.sleep(PAUSE)
        got = _parse(_fetch(f"https://{HOST}/api/xbrl/companyconcept/CIK{cik:010d}/us-gaap/CryptoAssetNumberOfUnits.json", 20))
        if got is None:
            if ticker in old:
                out.append(old[ticker])
            continue
        answered += 1
        h = holding(got)
        if h and h[0] >= 1:
            out.append([name, "COMPANY", country, ticker, round(h[0], 2), h[1]])
    return out, answered


def companies() -> list[list[Any]]:
    """Компании: [имя, "COMPANY", страна, тикер, BTC, дата отчёта unix].

    Собирается раз в TTL; не собралось (нет WT_SEC_UA, SEC молчит) — прошлое.
    Зовёт сборка экрана ETF из своего фонового потока."""
    with _lock:
        hit = _st.hit
    if hit is None:
        saved = _file_load("sec_companies.json")
        if saved and isinstance(saved[1], list):
            hit = (saved[0], [row for r in saved[1] if (row := _company_row(r))])
            with _lock:
                _st.hit = hit
    if hit and time.monotonic() - hit[0] < TTL:
        return hit[1]
    if not _ua() or not _co_busy.acquire(blocking=False):
        return hit[1] if hit else []
    try:
        rows, answered = _build(hit[1] if hit else [])
    finally:
        _co_busy.release()
    if not answered:
        # SEC не ответил — прошлое (или пусто); спросим снова со следующей сборкой.
        _log("SEC не ответил")
        return hit[1] if hit else []
    with _lock:
        _st.hit = (time.monotonic(), rows)
    _file_save("sec_companies.json", rows)
    return rows


def _quarter_end(s: str) -> bool:
    """Конец квартала «ГГГГ-ММ-ДД» — только ASCII-цифры: «２０２６-06-30» (полноширинные)
    прошло бы по длине и концу строки, а дальше уронило бы разбор даты."""
    return QUARTER.fullmatch(s) is not None


def _latest(rows: Json, units: frozenset[str] | None) -> dict[str, float]:
    """Мгновенные значения на концы кварталов из 10-Q/10-K: дата → значение,
    на дату — сданное позже всего."""
    best: dict[str, tuple[str, float]] = {}
    for unit, items in (rows.items() if isinstance(rows, dict) else ()):
        if (units is not None and unit not in units) or not isinstance(items, list):
            continue
        for r in items:
            if not isinstance(r, dict) or "start" in r or not str(r.get("form") or "").startswith("10-"):
                continue
            end, val, filed = str(r.get("end") or ""), r.get("val"), str(r.get("filed") or "")
            if not _quarter_end(end) or end < ETF_FROM or isinstance(val, bool) or not isinstance(val, (int, float)):
                continue
            if not _num_ok(val) or val < 0:
                continue
            if end not in best or filed >= best[end][0]:
                best[end] = (filed, float(val))
    return {k: v[1] for k, v in best.items()}


def _num_ok(v: object) -> TypeGuard[float]:
    # Огромное целое: math.isfinite бросает OverflowError — это не число для нас.
    try:
        return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
    except OverflowError:
        return False


def _point(v: object) -> bool:
    """Отчёт на дату из копии на диске: [монет или None, долларов или None],
    числа — конечные и неотрицательные. Иное — копия испорчена, этой точки нет."""
    return isinstance(v, list) and len(v) == 2 and all(x is None or (_num_ok(x) and x >= 0) for x in v)


def fund_points(facts: Json) -> dict[str, Any]:
    """Отчёты фонда по ответу companyfacts: {"q": {дата конца квартала unix:
    [монет или None, долларов или None]}, "fee": доля в год или None}."""
    root = facts.get("facts") if isinstance(facts, dict) else None
    g = root.get("us-gaap") if isinstance(root, dict) else None
    if not isinstance(g, dict):
        return {"q": {}, "fee": None}

    def units(tag: str) -> Json:
        item = g.get(tag)
        return item.get("units") if isinstance(item, dict) else None
    count: dict[str, float] = {}
    for tag, us in ETF_COUNT:
        for end, v in _latest(units(tag), us).items():
            # Десяток монет посевного взноса до запуска — не запас фонда.
            if v >= 100:
                count.setdefault(end, v)
    fair: dict[str, float] = {}
    for tag in ETF_FAIR:
        for end, v in _latest(units(tag), frozenset({"USD"})).items():
            fair.setdefault(end, v)
    fee: float | None = None
    fee_end = ""
    for tag in ETF_FEE:
        for r in ((units(tag) or {}).get("pure") or []) if isinstance(units(tag), dict) else []:
            if not isinstance(r, dict) or "start" not in r:
                continue
            val, end = r.get("val"), str(r.get("end") or "")
            if isinstance(val, (int, float)) and not isinstance(val, bool) and 0 < val < FEE_MAX and end >= fee_end:
                fee, fee_end = float(val), end
    q: dict[int, list[float | None]] = {}
    for end in sorted(set(count) | set(fair)):
        q[calendar.timegm(time.strptime(end, "%Y-%m-%d"))] = [count.get(end), fair.get(end)]
    return {"q": q, "fee": fee}


class _FundState:
    hit: tuple[float, dict[str, dict[str, Any]]] | None = None


_fst = _FundState()
_ETF = {t: n for t, n, _ in ETFS}


def _funds_hit() -> tuple[float, dict[str, dict[str, Any]]] | None:
    """Прошлая сборка фондов: из памяти, после перезапуска — с диска. Из копии
    берутся только фонды из ETFS (имя — из списка) и правдоподобные отчёты."""
    with _lock:
        hit = _fst.hit
    if hit is None:
        saved = _file_load("sec_funds.json")
        if saved and isinstance(saved[1], dict):
            # В JSON ключи кварталов — строки: обратно в числа.
            funds = {}
            # Нынешний тикер — первым: есть и он, и старый (копия до смены тикера) — берётся нынешний.
            for t0, f in sorted(saved[1].items(), key=lambda kv: kv[0] in RENAMED):
                t = RENAMED.get(t0, t0)   # копия до смены тикера — тот же фонд
                if t in _ETF and t not in funds and isinstance(f, dict) and isinstance(f.get("q"), dict):
                    q = {int(k): v for k, v in f["q"].items() if STAMP.fullmatch(str(k)) and _point(v)}
                    fee = f.get("fee")
                    funds[t] = {"n": _ETF[t], "q": q, "fee": float(fee) if _num_ok(fee) and 0 < fee < FEE_MAX else None}
            hit = (saved[0], funds)
            with _lock:
                _fst.hit = hit
    return hit


def funds_cached() -> dict[str, dict[str, Any]]:
    """Отчёты фондов без запроса к SEC: прошлая сборка или копия с диска."""
    hit = _funds_hit()
    return hit[1] if hit else {}


def etf_funds() -> dict[str, dict[str, Any]]:
    """Фонды: тикер → {"n": имя, "q": отчёты на концы кварталов, "fee"}.

    Собирается раз в TTL; не собралось (нет WT_SEC_UA, SEC молчит) — прошлое.
    Фонд, чей отчёт не прочитался, берётся из прошлой сборки."""
    hit = _funds_hit()
    if hit and time.monotonic() - hit[0] < TTL:
        return hit[1]
    if not _ua() or not _fund_busy.acquire(blocking=False):
        return hit[1] if hit else {}
    out: dict[str, dict[str, Any]] = {}
    answered = 0
    try:
        for i, (ticker, name, cik) in enumerate(ETFS):
            if i:
                time.sleep(PAUSE)
            p = fund_points(_parse(_fetch(f"https://{HOST}/api/xbrl/companyfacts/CIK{cik:010d}.json", 30)))
            if p["q"]:
                answered += 1
                out[ticker] = {"n": name, **p}
            elif hit and ticker in hit[1]:
                out[ticker] = hit[1][ticker]
    finally:
        _fund_busy.release()
    if not answered:
        # Ни один фонд не прочитался — прошлое как есть (и не как свежее:
        # спросим снова со следующей сборкой).
        _log("SEC не ответил (фонды)")
        return hit[1] if hit else {}
    with _lock:
        _fst.hit = (time.monotonic(), out)
    _file_save("sec_funds.json", out)
    return out
