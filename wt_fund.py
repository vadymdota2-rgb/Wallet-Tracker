"""Перекосы фандинга — отдельный модуль API (/api/fund и доски в общей выгрузке).

Где лонги или шорты сейчас переплачивают сильнее всего: ставка фандинга по
каждой монете — отдельной доской на каждую биржу, от самой крайней.

Только децентрализованные биржи (правило владельца 19.12.2026: «только
перекосы фандинга 1 и 2 делать, все остальные биржи удалить» — оставить
децентрализованные биржи и убрать обход через CoinGecko):
  - Hyperliquid — ставки из своей базы (её наполняет бот), сюда приходят
    готовыми строками (hl_board);
  - dYdX — indexer.dydx.trade, один запрос;
  - Paradex — api.prod.paradex.trade, один запрос (только бессрочные:
    asset_kind=PERP, иначе ответ — 10 МБ опционов);
  - Lighter — mainnet.zklighter.elliot.ai, два запроса (ставки и рынки).

Права (проверено 19.12.2026, тексты условий — в разговоре с владельцем):
  - Binance, Bybit, OKX, Deribit, Coinbase и другие централизованные биржи
    запрещают показывать их рыночные данные другим (и тем более за деньги)
    без письменного согласия — их здесь нет; нет и CoinGecko: бесплатный
    план — без коммерческой лицензии;
  - Orderly — нет: их условия запрещают использовать сервисы в
    коммерческих проектах без их одобрения (решение владельца 19.12.2026);
  - dYdX (условия v4), Lighter (условия от 16.12.2026, раздел «API usage») —
    ограничений на показ данных их открытых API нет; Hyperliquid и Paradex —
    открытые данные их сетей, запретов не найдено (страница условий Paradex
    на момент проверки не открывалась);
  - на экране под досками — источник: названия бирж.

Ставки приводятся к суточным: Hyperliquid, dYdX и Lighter платят каждый
час, Paradex — раз в восемь (шаг приходит в ответе), и только суточная
ставка у них сравнима. Не годовые: ставка держится часы, а не год.

Монеты без ликвидности (оборот за сутки меньше MIN_VOL и интерес меньше
MIN_OI) отсеяны: у мёртвого контракта ставка гуляет как угодно, и
«перекос» там значит лишь, что торгов нет.

Безопасность — как у модуля страха и жадности (wt_fng.py): запросы только
по https и только к HOSTS, без перенаправлений и прокси из окружения, у
каждого ответа — предел размера и времени; JSON — без NaN, бесконечностей
и чисел из тысяч цифр; каждое число проверяется на правдоподобие, тикер —
только латиница и цифры. Снаружи модуль принимает лишь биржу из VENUES и
номер страницы (page). Какой код допустим, проверяет tests/test_fund_policy.py.

Модуль ни от чего в whale_api не зависит: сеть — через _fetch (тесты
подменяют только её), часы — через _now.
"""
from __future__ import annotations

import contextlib
import http.client
import json
import math
import re
import socket
import ssl
import sys
import threading
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, TypedDict

if TYPE_CHECKING:  # pragma: no cover — только для mypy, при запуске не выполняется
    from collections.abc import Iterable

HOUR = 3600
# Биржи в порядке приложения; ставки из сети — у всех, кроме Hyperliquid.
VENUES = ("hl", "dydx", "paradex", "lighter")
NET = ("dydx", "paradex", "lighter")
DYDX_URL = "https://indexer.dydx.trade/v4/perpetualMarkets"
PARADEX_URL = "https://api.prod.paradex.trade/v1/markets/summary?market=ALL&asset_kind=PERP"
LIGHTER_RATES_URL = "https://mainnet.zklighter.elliot.ai/api/v1/funding-rates"
LIGHTER_BOOKS_URL = "https://mainnet.zklighter.elliot.ai/api/v1/orderBookDetails"
# Настоящие ответы (19.12.2026): dYdX — 0,17 МБ, Paradex — 0,04 МБ, ставки
# Lighter — 0,05 МБ, рынки Lighter — 0,44 МБ. Предел — с запасом на рост.
DYDX_MAX = 4 << 20
PARADEX_MAX = 2 << 20
LIGHTER_RATES_MAX = 2 << 20
LIGHTER_BOOKS_MAX = 8 << 20

# Пороги ликвидности: оборот за сутки или открытый интерес, $.
MIN_VOL = 1_000_000.0
MIN_OI = 250_000.0
# Ставка больше пяти процентов за выплату — сбой на той стороне, не перекос:
# биржи ограничивают её своими же лимитами.
MAX_RATE = 0.05
# Интерес и оборот одной монеты больше этого — сбой, $.
USD_MAX = 1e13
# Сколько строк одной биржи принимаем (у крупной — сотни).
ROWS_MAX = 5000
# Тикер — латиница и цифры: всё остальное до экрана не доходит.
SYM = re.compile(r"[A-Z0-9]{1,20}")
# Строк на страницу доски и предел страницы по запросу.
PAGE = 20
LIMIT_MAX = 50

# Круг опроса бирж — раз в TTL, с. Ставки меняются раз в час-восемь.
TTL = 600.0
# Срок годности доски, с. Правило владельца (CLAUDE.md): приложение не
# показывает того, чего не знает. Биржа молчит дольше часа (шесть кругов
# подряд) — её доски нет, а не вчерашние ставки под видом нынешних: почти все
# здесь платят каждый час, и часовая ставка через час — уже прошлая.
STALE = 3600.0
# Hyperliquid из базы бота: строки часа (hour_ts — начало часа) годны, пока
# час не старше HL_AGE — текущий и прошлый, пока бот не записал новый.
HL_AGE = HOUR + int(STALE)
# Бюджет круга и предел одного запроса, с.
BUDGET = 25.0
HOP = 20.0
MIN_LEFT = 0.2
CONNECT = 4.0
ADDRS_MAX = 8

_HEADERS = {"User-Agent": "wallet-tracker/1.0", "Accept-Encoding": "identity"}
HOSTS = frozenset({"indexer.dydx.trade", "api.prod.paradex.trade", "mainnet.zklighter.elliot.ai"})
SCHEMES = frozenset({"https"})
LOG_MAX = 300
CHUNK = 65_536
INT_MAX = 20


class Row(TypedDict):
    """Строка доски — тот же договор, что FundRow в src/lib/fund.ts и
    образец tests/fixtures/fund.json."""

    sym: str
    ex: str
    rate: float   # ставка за одну выплату, %
    day: float    # она же в сутки, % — то, чем биржи сравнимы
    per: float    # выплат в сутки
    oi: float     # открытый интерес, $ (0 — биржа не отдаёт)
    vol: float    # оборот за сутки, $ (0 — биржа не отдаёт)
    next: int     # следующая выплата, unix с (0 — не знаем)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Перенаправление не выполняется: 3xx — это ошибка, а не новый адрес."""

    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


def _connect(address: tuple[str, int], timeout: object = None, source_address: object = None) -> socket.socket:
    """Соединение: адреса по очереди (IPv4 первыми), каждый не дольше CONNECT;
    только HOSTS."""
    host, port = address
    if host not in HOSTS:
        raise OSError(f"чужой хост: {host}")
    limit = timeout if isinstance(timeout, (int, float)) else HOP
    end = time.monotonic() + limit
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    infos.sort(key=lambda a: a[0] != socket.AF_INET)
    err: OSError = OSError(f"нет адреса: {host}")
    for family, kind, proto, _name, addr in infos[:ADDRS_MAX]:
        left = end - time.monotonic()
        if left <= MIN_LEFT:
            break
        sock = socket.socket(family, kind, proto)
        try:
            sock.settimeout(min(CONNECT, left))
            sock.connect(addr)
        except OSError as e:
            sock.close()
            err = e
            continue
        sock.settimeout(limit)
        return sock
    raise err


class _Conn(http.client.HTTPSConnection):
    """HTTPS-соединение через _connect (вместо socket.create_connection)."""

    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        self._create_connection = _connect


class _Https(urllib.request.HTTPSHandler):
    """HTTPS со своим соединением; сертификат проверяется как обычно."""

    def https_open(self, req: urllib.request.Request) -> http.client.HTTPResponse:
        return self.do_open(_Conn, req, context=self._context)  # type: ignore[attr-defined]


def _tls() -> ssl.SSLContext:
    """Сертификат и имя сервера проверяются, TLS — не старше 1.2 (минимум
    задан явно, а не взят из настроек системы)."""
    ctx = ssl.create_default_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx


_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect,
                                      _Https(context=_tls()))


def _allowed(url: str) -> bool:
    """https и известный адрес — иначе в сеть не идём."""
    try:
        u = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    return u.scheme in SCHEMES and u.hostname in HOSTS and not u.username and not u.password


def _log(msg: str) -> None:
    """В журнал — одной строкой, без управляющих символов и не длиннее LOG_MAX."""
    clean = "".join(c if c.isprintable() else "?" for c in msg)
    with contextlib.suppress(OSError, ValueError):
        print(f"fund: {clean[:LOG_MAX]}", file=sys.stderr)


def _now() -> int:
    return int(time.time())


_dl = threading.local()


def _fetch(url: str, limit: int) -> bytes | None:
    """GET. Ошибка сети и ответ больше limit байт — None, причина — в журнал.
    Внутри круга — не дольше, чем осталось от его бюджета (_dl.at)."""
    if not _allowed(url):
        return None
    host = urllib.parse.urlsplit(url).hostname
    dl = getattr(_dl, "at", 0.0)
    left = dl - time.monotonic() if dl else HOP
    if left <= MIN_LEFT:
        return None
    hop = min(HOP, left)
    end = time.monotonic() + hop
    try:
        with _opener.open(urllib.request.Request(url, headers=_HEADERS), timeout=hop) as r:
            buf = bytearray()
            while len(buf) <= limit:
                if time.monotonic() > end:
                    _log(f"{host}: не уложился в {hop:.0f} с")
                    return None
                chunk: bytes = r.read1(min(CHUNK, limit + 1 - len(buf)))
                if not chunk:
                    return bytes(buf)
                buf += chunk
            _log(f"{host}: ответ больше {limit} байт")
            return None
    except (OSError, ValueError, http.client.HTTPException) as e:
        _log(f"{host}: {type(e).__name__}: {e}")
        return None


def _finite(text: str) -> float:
    v = float(text)
    if not math.isfinite(v):
        raise ValueError("не конечное число")
    return v


def _short_int(text: str) -> int:
    if len(text) > INT_MAX:
        raise ValueError("слишком длинное число")
    return int(text)


def _no_constant(name: str) -> float:
    raise ValueError(f"{name} в JSON")


_DECODER = json.JSONDecoder(parse_float=_finite, parse_int=_short_int, parse_constant=_no_constant)


def _parse(raw: bytes | None) -> object:
    try:
        return _DECODER.decode(raw.decode()) if raw else None
    except (ValueError, RecursionError):  # UnicodeDecodeError — тоже ValueError
        return None


def _json(url: str, limit: int) -> object:
    return _parse(_fetch(url, limit))


# Число строкой — как его пишут биржи: «0.0000254», «-5.5e-05», «340.1». Без
# пробелов, «+», «_», «nan», «inf» и цифр других письменностей.
_NUM = re.compile(r"-?[0-9]{1,20}(\.[0-9]{1,30})?([eE][-+]?[0-9]{1,3})?")


def _num(v: object) -> float:
    """Конечное число из JSON (число или строка); не число — NaN."""
    if isinstance(v, bool) or not (isinstance(v, (int, float)) or (isinstance(v, str) and _NUM.fullmatch(v))):
        return math.nan
    f = float(v)
    return f if math.isfinite(f) else math.nan


def _usd(v: float) -> float:
    """Доллары интереса или оборота: не число, меньше нуля или больше
    USD_MAX — 0 («биржа не отдала»)."""
    return float(v) if math.isfinite(v) and 0 <= v <= USD_MAX else 0.0


def sym(raw: object) -> str:
    """Тикер биржи → тикер монеты: BTC-USD, BTC_USDC, BTCUSD → BTC; множители
    (1000PEPE, kPEPE) снимаются, XBT → BTC. Не латиница и цифры — пусто."""
    if not isinstance(raw, str):
        return ""
    s = raw.upper().strip().split("-")[0].split("_")[0]
    for quote in ("USDT", "USDC", "USD"):
        if s.endswith(quote) and len(s) > len(quote):
            s = s[: -len(quote)]
            break
    for mul in ("1000000", "100000", "10000", "1000", "1M", "1K", "K"):
        if s.startswith(mul) and len(s) > len(mul) and (mul != "K" or raw.startswith("k")):
            s = s[len(mul):]
            break
    s = "BTC" if s == "XBT" else s
    return s if SYM.fullmatch(s) else ""


def next_at(ts: float, now: int) -> int:
    """Время следующей выплаты, если оно похоже на правду (не в прошлом и не
    дальше двух суток); иначе 0 — обратный отсчёт в минус хуже, чем никакой."""
    if not math.isfinite(ts):
        return 0
    n = int(ts)
    return n if now - 60 <= n <= now + 2 * 86400 else 0


def row(name: str, rate: float, per: float, oi: float, vol: float, *,  # noqa: PLR0913 — поля строки доски целиком
        ex: str, now: int, nxt: float = 0, known: bool = True) -> Row | None:
    """Строка доски, если она проходит отбор. rate — доля за одну выплату
    (0,0001 = 0,01 %), per — выплат в сутки. known — знает ли биржа
    ликвидность вообще: не знает — по ней не отсеиваем."""
    rate, per = float(rate), float(per)
    if not name or not math.isfinite(rate) or not (0 < abs(rate) <= MAX_RATE):
        return None
    if not (math.isfinite(per) and 1 <= per <= 24):
        return None
    oi, vol = _usd(oi), _usd(vol)
    if known and vol < MIN_VOL and oi < MIN_OI:
        return None
    return {"sym": name, "ex": ex, "rate": rate * 100, "day": rate * per * 100, "per": per,
            "oi": oi, "vol": vol, "next": next_at(nxt, now)}


def _hour_next(now: int) -> int:
    return (now // HOUR + 1) * HOUR


def parse_dydx(got: object, now: int) -> list[Row]:
    """dYdX: ставка часовая (nextFundingRate), интерес — в монетах (× цена
    оракула), оборот — в долларах."""
    mk = got.get("markets") if isinstance(got, dict) else None
    out: list[Row] = []
    for t, m in (mk.items() if isinstance(mk, dict) else ()):
        if len(out) >= ROWS_MAX:
            break
        if not isinstance(m, dict) or m.get("status") != "ACTIVE":
            continue
        px = _num(m.get("oraclePrice"))
        r = row(sym(t), _num(m.get("nextFundingRate")), 24.0, _num(m.get("openInterest")) * px,
                _num(m.get("volume24H")), ex="dydx", now=now, nxt=_hour_next(now))
        if r:
            out.append(r)
    return out


def parse_paradex(got: object, now: int) -> list[Row]:
    """Paradex: ставка за выплату (funding_rate) и её шаг в минутах
    (funding_interval_minutes, обычно 480 — раз в восемь часов); интерес — в
    монетах (× марк), оборот — в долларах. Только «…-USD-PERP»."""
    rows = got.get("results") if isinstance(got, dict) else None
    out: list[Row] = []
    for r in (rows if isinstance(rows, list) else [])[:ROWS_MAX]:
        if not isinstance(r, dict):
            continue
        m = r.get("symbol")
        if not isinstance(m, str) or not m.endswith("-USD-PERP"):
            continue
        step = _num(r.get("funding_interval_minutes"))
        per = 1440.0 / step if math.isfinite(step) and step > 0 else 3.0
        px = _num(r.get("mark_price"))
        x = row(sym(m[:-9]), _num(r.get("funding_rate")), per, _num(r.get("open_interest")) * px,
                _num(r.get("volume_24h")), ex="paradex", now=now)
        if x:
            out.append(x)
    return out


def parse_lighter(rates: object, books: object, now: int) -> list[Row]:
    """Lighter: свои ставки — строки exchange == "lighter" общего списка (в нём
    есть и чужие биржи — их не берём); список приводит ставки к восьми часам,
    а платит Lighter каждый час — делим на восемь. Ликвидность — из списка
    рынков: интерес в монетах (× марк), оборот — в долларах."""
    fr = rates.get("funding_rates") if isinstance(rates, dict) else None
    ob = books.get("order_book_details") if isinstance(books, dict) else None
    mk: dict[int, dict[str, object]] = {}
    for m in (ob if isinstance(ob, list) else [])[:ROWS_MAX]:
        if isinstance(m, dict) and m.get("market_type") == "perp" and type(m.get("market_id")) is int:
            mk[m["market_id"]] = m
    out: list[Row] = []
    for r in (fr if isinstance(fr, list) else [])[:ROWS_MAX * 4]:
        if len(out) >= ROWS_MAX:
            break
        if not isinstance(r, dict) or r.get("exchange") != "lighter":
            continue
        mid = r.get("market_id")
        m = mk.get(mid) if type(mid) is int else None
        if not m:
            continue
        px = _num(m.get("mark_price"))
        if not (math.isfinite(px) and px > 0):
            px = _num(m.get("last_trade_price"))
        x = row(sym(r.get("symbol")), _num(r.get("rate")) / 8, 24.0, _num(m.get("open_interest")) * px,
                _num(m.get("daily_quote_token_volume")), ex="lighter", now=now, nxt=_hour_next(now))
        if x:
            out.append(x)
    return out


def hl_board(rows: Iterable[tuple[object, float, float, float]], now: int, known: bool = True) -> list[Row]:
    """Hyperliquid — из базы бота: (монета, часовая ставка, интерес $, оборот $).
    known — в старой базе нет столбцов ликвидности: тогда по ней не отсеиваем."""
    out: list[Row] = []
    for coin, rate, oi, vol in rows:
        if len(out) >= ROWS_MAX:
            break
        x = row(sym(coin), rate, 24.0, oi, vol, ex="hl", now=now, nxt=_hour_next(now), known=known)
        if x:
            out.append(x)
    return out


def _dydx() -> list[Row]:
    return parse_dydx(_json(DYDX_URL, DYDX_MAX), _now())


def _paradex() -> list[Row]:
    return parse_paradex(_json(PARADEX_URL, PARADEX_MAX), _now())


def _lighter() -> list[Row]:
    rates = _json(LIGHTER_RATES_URL, LIGHTER_RATES_MAX)
    if not isinstance(rates, dict):
        return []
    return parse_lighter(rates, _json(LIGHTER_BOOKS_URL, LIGHTER_BOOKS_MAX), _now())


_PULL = {"dydx": _dydx, "paradex": _paradex, "lighter": _lighter}


@dataclass
class _State:
    """Кэш модуля; меняется только под _lock."""

    # Последний непустой ответ каждой биржи: (monotonic, строки).
    got: dict[str, tuple[float, list[Row]]] = field(default_factory=dict)
    # Полные доски для листания (boards), отсортированные от крайней ставки.
    full: dict[str, list[Row]] = field(default_factory=dict)


_st = _State()
_lock = threading.Lock()


def pull(ex: str) -> bool:
    """Сходить на биржу и положить её ставки в кэш. Пустой или сломанный ответ
    прошлый не затирает: один пропущенный круг — не повод гасить доску. Но
    не дольше STALE: дальше доска пропадает (boards). True — свежие ставки."""
    fn = _PULL.get(ex)
    if fn is None:
        return False
    _dl.at = time.monotonic() + BUDGET
    try:
        rows = fn()
    except Exception as e:  # noqa: BLE001 — одна биржа не роняет круг
        _log(f"{ex}: {type(e).__name__}")
        rows = []
    finally:
        _dl.at = 0.0
    if not rows:
        _log(f"{ex}: пусто, оставляем прошлый ответ")
        return False
    with _lock:
        _st.got[ex] = (time.monotonic(), rows)
    return True


def pull_all() -> int:
    """Круг опроса: биржи разом, каждая своим потоком и своим бюджетом —
    зависшая не держит остальные дольше BUDGET. Сколько бирж ответило."""
    done: list[bool] = []
    jobs = [threading.Thread(target=lambda ex=ex: done.append(pull(ex)), daemon=True, name=f"fund-{ex}")
            for ex in NET]
    for j in jobs:
        j.start()
    end = time.monotonic() + BUDGET + 1.0
    for j in jobs:
        j.join(max(0.0, end - time.monotonic()))
    return sum(done)


def boards(hl: list[Row]) -> tuple[dict[str, list[Row]], dict[str, int]]:
    """Первые страницы досок по биржам и сколько строк в каждой. Полные
    доски — для листания (page) и дайджеста (full). Биржа без строк не
    появляется: пустая вкладка с её именем выглядела бы поломкой у нас.
    Доска старше STALE — тоже: ставки в ней уже прошлые."""
    cut = time.monotonic() - STALE
    with _lock:
        got = {ex: rows for ex, (t, rows) in _st.got.items() if t >= cut}
    got["hl"] = hl
    full: dict[str, list[Row]] = {}
    for ex in VENUES:
        rows = got.get(ex) or []
        if rows:
            full[ex] = sorted(rows, key=lambda r: (-abs(r["day"]), r["sym"]))
    with _lock:
        _st.full = full
    return {ex: rows[:PAGE] for ex, rows in full.items()}, {ex: len(rows) for ex, rows in full.items()}


def fetched() -> int:
    """Сколько бирж из сети уже дали ставки (для первой пересборки выгрузки)."""
    with _lock:
        return len(_st.got)


def counts() -> dict[str, int]:
    with _lock:
        return {ex: len(rows) for ex, rows in _st.full.items()}


def full() -> dict[str, list[Row]]:
    """Полные доски (копия списков): дайджест берёт крайние ставки отсюда."""
    with _lock:
        return {ex: list(rows) for ex, rows in _st.full.items()}


def page(ex: object, offset: object, limit: object) -> tuple[int, dict[str, object]]:
    """Ответ /api/fund?ex=&offset=&limit=: (код HTTP, тело). Только из готовых
    досок — листание наружу не ходит. Чужая биржа — 400."""
    if not isinstance(ex, str) or ex not in VENUES:
        return 400, {"ok": False, "error": "bad_venue"}
    off = _int(offset, 0)
    lim = max(1, min(LIMIT_MAX, _int(limit, PAGE)))
    with _lock:
        rows = _st.full.get(ex) or []
        part = rows[max(0, off):max(0, off) + lim]
        total = len(rows)
    return 200, {"ok": True, "ex": ex, "total": total, "rows": part}


def _int(v: object, default: int) -> int:
    """Целое из строки запроса: только цифры (и минус), не длиннее 9 знаков."""
    if isinstance(v, str) and re.fullmatch(r"-?[0-9]{1,9}", v):
        return int(v)
    return default
