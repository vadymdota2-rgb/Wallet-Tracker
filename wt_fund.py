"""Перекосы фандинга — отдельный модуль API (/api/fund и доски в общей выгрузке).

Где лонги или шорты сейчас переплачивают сильнее всего: ставка фандинга по
каждой монете — отдельной доской на каждую биржу, от самой крайней.

Только децентрализованные биржи (правило владельца 19.12.2026: «только
перекосы фандинга 1 и 2 делать, все остальные биржи удалить» — оставить
децентрализованные биржи и убрать обход через CoinGecko):
  - Hyperliquid — api.hyperliquid.xyz, один запрос (metaAndAssetCtxs).
    Раньше — из базы бота, но бот пишет ставки только при переподключении к
    бирже: пока соединение держится (часами и сутками), ставки в базе
    стояли старые, и доска показывала их как нынешние (20.12.2026);
  - dYdX — indexer.dydx.trade, один запрос;
  - Lighter — mainnet.zklighter.elliot.ai, два запроса (ставки и рынки).

Права (проверено 19.12.2026, тексты условий — в разговоре с владельцем):
  - Binance, Bybit, OKX, Deribit, Coinbase и другие централизованные биржи
    запрещают показывать их рыночные данные другим (и тем более за деньги)
    без письменного согласия — их здесь нет; нет и CoinGecko: бесплатный
    план — без коммерческой лицензии;
  - Orderly — нет: их условия запрещают использовать сервисы в
    коммерческих проектах без их одобрения (решение владельца 19.12.2026);
  - Paradex — нет (решение владельца 20.12.2026): их условия от 15.02.2026
    запрещают «сбор и извлечение данных» из сервисов, куда входит и API
    (разд. 4.3), и название с логотипом без письменного согласия (разд. 4.4),
    а медиакит — «не использовать в своих продуктах»;
  - dYdX (условия от 12.03.2026), Lighter (условия от 16.12.2026, разделы 2
    и 5) — ограничений на показ данных их открытых API нет; Hyperliquid —
    открытые данные сети (тот же API бот и приложение берут и для других
    разделов), страница условий на 20.12.2026 не читается (403);
  - значки бирж — официальные, с их же сайтов, лежат у нас
    (html/coins/venues/) и стоят только у названия биржи; у dYdX и Lighter
    есть страницы со значками для скачивания (dydx.exchange/brand,
    lighter.xyz/brand-kit) без условий для сторонних;
  - на экране под досками — источник: названия бирж.

Ставки приводятся к суточным: Hyperliquid, dYdX и Lighter платят каждый
час; суточная ставка — то, чем доски сравнимы между собой и с другими
площадками. Не годовые: ставка держится часы, а не год.

Монеты с малым оборотом не отсеиваются (правило владельца 20.12.2026: «С
ними тоже больше информации будет»): ставка у них настоящая, а насколько
рынок живой — видно по интересу и обороту в строке.

Безопасность — как у модуля страха и жадности (wt_fng.py): запросы только
по https и только к HOSTS, без перенаправлений и прокси из окружения, у
каждого ответа — предел размера и времени; JSON — без NaN, бесконечностей
и чисел из тысяч цифр; каждое число проверяется на правдоподобие, тикер —
только латиница и цифры. Снаружи модуль принимает лишь биржу из VENUES и
номер страницы (page) и запрос поиска монеты (find). Какой код допустим,
проверяет tests/test_fund_policy.py.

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
    from collections.abc import Callable

HOUR = 3600
# Биржи в порядке приложения; ставки всех — из сети, своим запросом.
VENUES = ("hl", "dydx", "lighter")
HL_URL = "https://api.hyperliquid.xyz/info"
HL_BODY = b'{"type":"metaAndAssetCtxs"}'
DYDX_URL = "https://indexer.dydx.trade/v4/perpetualMarkets"
LIGHTER_RATES_URL = "https://mainnet.zklighter.elliot.ai/api/v1/funding-rates"
LIGHTER_BOOKS_URL = "https://mainnet.zklighter.elliot.ai/api/v1/orderBookDetails"
# Настоящие ответы (19–20.12.2026): Hyperliquid — 0,07 МБ, dYdX — 0,17 МБ,
# ставки Lighter — 0,05 МБ, рынки Lighter — 0,44 МБ. Предел — с запасом.
HL_MAX = 2 << 20
DYDX_MAX = 4 << 20
LIGHTER_RATES_MAX = 2 << 20
LIGHTER_BOOKS_MAX = 8 << 20

# Ставка больше пяти процентов за выплату — сбой на той стороне, не перекос:
# биржи ограничивают её своими же лимитами.
MAX_RATE = 0.05
# Интерес и оборот одной монеты больше этого — сбой, $.
USD_MAX = 1e13
# Сколько строк одной биржи принимаем (у крупной — сотни).
ROWS_MAX = 5000
# Тикер — латиница и цифры: всё остальное до экрана не доходит.
SYM = re.compile(r"[A-Z0-9]{1,20}")
# Запрос поиска: латиница, цифры и то, чем биржи пишут пары («-», «_»).
QUERY = re.compile(r"[A-Z0-9_-]{1,24}")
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
# Бюджет круга и предел одного запроса, с.
BUDGET = 25.0
HOP = 20.0
MIN_LEFT = 0.2
CONNECT = 4.0
ADDRS_MAX = 8

_HEADERS = {"User-Agent": "wallet-tracker/1.0", "Accept-Encoding": "identity"}
HOSTS = frozenset({"api.hyperliquid.xyz", "indexer.dydx.trade", "mainnet.zklighter.elliot.ai"})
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


# Тип сокета — под своим именем: в правилах кода (test_fund_policy) любое
# «.socket» вне _connect — это попытка сходить в сеть мимо двери.
_Sock = socket.socket


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Перенаправление не выполняется: 3xx — это ошибка, а не новый адрес."""

    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


def _connect(address: tuple[str, int], timeout: object = None, source_address: object = None) -> socket.socket:
    """Соединение: адреса по очереди (IPv4 первыми), каждый не дольше CONNECT;
    только HOSTS. Как у халвинга (ревизия 20.12.2026): DNS — со сроком, сбой
    socket() — сбой адреса, а не запроса, на всё соединение — сторож _watch."""
    host, port = address
    if host not in HOSTS:
        raise OSError(f"чужой хост: {host}")
    limit = timeout if isinstance(timeout, (int, float)) else HOP
    end = time.monotonic() + limit
    # DNS — в своём потоке: у getaddrinfo нет тайм-аута, а ждать его дольше
    # срока запроса незачем. Не успел — поток доживёт сам, ответ выбросим.
    box: list[object] = []
    dns = threading.Thread(target=_call, args=(box, socket.getaddrinfo, host, port, 0, socket.SOCK_STREAM),
                           daemon=True)
    dns.start()
    dns.join(max(0.0, end - time.monotonic()))
    if not box:
        raise OSError(f"DNS {host}: не ответил за {limit:.0f} с")
    if isinstance(box[0], BaseException):
        raise box[0]
    infos = list(box[0])  # type: ignore[call-overload]
    infos.sort(key=lambda a: a[0] != socket.AF_INET)
    err: OSError = OSError(f"нет адреса: {host}")
    for family, kind, proto, _name, addr in infos[:ADDRS_MAX]:
        left = end - time.monotonic()
        if left <= MIN_LEFT:
            break
        # На машине без IPv6 бросает уже socket() — это сбой адреса, а не
        # всего запроса: следующий адрес всё равно пробуем.
        try:
            sock = socket.socket(family, kind, proto)
        except OSError as e:
            err = e
            continue
        try:
            sock.settimeout(min(CONNECT, left))
            sock.connect(addr)
        except OSError as e:
            sock.close()
            err = e
            continue
        sock.settimeout(limit)
        _watch(sock, end)
        return sock
    raise err


def _call(box: list[object], fn: Callable[..., object], *args: object) -> None:
    """fn(*args) в чужом потоке: в box — результат или исключение."""
    try:
        box.append(fn(*args))
    except Exception as e:  # noqa: BLE001 — исключение передаётся вызывающему как есть
        box.append(e)


def _cut(watch: _Sock) -> None:
    with contextlib.suppress(OSError):
        watch.shutdown(socket.SHUT_RDWR)


def _watch(sock: _Sock, end: float) -> None:
    """Срок на всё соединение целиком — TLS, заголовки, тело. Тайм-аут сокета —
    на каждый кусок: биржа, цедящая заголовки по байту раз в пять секунд,
    держала бы поток сколько угодно. В срок соединение обрывается (shutdown
    будит и того, кто ждёт в recv). Обрывается копия дескриптора: сам сокет
    TLS забирает себе и закрывает; копию закрывает _fetch."""
    cuts = getattr(_dl, "cuts", None)
    if cuts is None:  # не из _fetch — сроком управляет вызывающий
        return
    watch = sock.dup()
    timer = threading.Timer(max(0.0, end - time.monotonic()), _cut, (watch,))
    timer.daemon = True
    timer.start()
    cuts.append((timer, watch))


class _Conn(http.client.HTTPSConnection):
    """HTTPS-соединение через _connect (вместо socket.create_connection)."""

    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        self._create_connection = _connect


class _ConnPlain(http.client.HTTPConnection):
    """То же для http: в бою его нет (SCHEMES — только https), а тесты на
    локальном сервере ходят через тот же _connect, что и бой."""

    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        self._create_connection = _connect


class _Http(urllib.request.HTTPHandler):
    def http_open(self, req: urllib.request.Request) -> http.client.HTTPResponse:
        return self.do_open(_ConnPlain, req)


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


_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect, _Http(),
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


def _fetch(url: str, limit: int, body: bytes | None = None) -> bytes | None:
    """GET, а с body — POST (JSON; так спрашивает Hyperliquid). Ошибка сети и
    ответ больше limit байт — None, причина — в журнал. Внутри круга — не
    дольше, чем осталось от его бюджета (_dl.at)."""
    if not _allowed(url):
        return None
    host = urllib.parse.urlsplit(url).hostname
    dl = getattr(_dl, "at", 0.0)
    left = dl - time.monotonic() if dl else HOP
    if left <= MIN_LEFT:
        return None
    hop = min(HOP, left)
    end = time.monotonic() + hop
    # Срок — на весь запрос: DNS и соединение ждёт _connect, а TLS, заголовки
    # и тело обрывает в end сторож _watch (его копии сокетов — в _dl.cuts).
    _dl.cuts = []
    try:
        head = _HEADERS if body is None else {**_HEADERS, "Content-Type": "application/json"}
        with _opener.open(urllib.request.Request(url, data=body, headers=head), timeout=hop) as r:
            buf = bytearray()
            while len(buf) <= limit:
                chunk: bytes = r.read1(min(CHUNK, limit + 1 - len(buf)))
                if not chunk:
                    # Конец ответа — или его в срок оборвал _watch: обрезанный
                    # ответ — не ответ.
                    if time.monotonic() < end:
                        return bytes(buf)
                    break
                buf += chunk
            _log(f"{host}: ответ больше {limit} байт" if len(buf) > limit else f"{host}: не уложился в {hop:.0f} с")
            return None
    except (OSError, ValueError, http.client.HTTPException) as e:  # URLError и таймаут — тоже OSError
        _log(f"{host}: {type(e).__name__}: {e}")
        return None
    finally:
        for timer, watch in _dl.cuts:
            timer.cancel()
            watch.close()
        _dl.cuts = None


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


def _json(url: str, limit: int, body: bytes | None = None) -> object:
    return _parse(_fetch(url, limit, body))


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


def row(name: str, rate: float, per: float, oi: float, vol: float, *,  # noqa: PLR0913 — поля строки доски целиком
        ex: str, nxt: int = 0) -> Row | None:
    """Строка доски, если ставка и шаг правдоподобны. rate — доля за одну выплату
    (0,0001 = 0,01 %), per — выплат в сутки. nxt — следующая выплата (unix с;
    0 — не знаем): её считаем сами — начало следующего часа у тех, кто платит
    каждый час, — а не берём из ответа."""
    rate, per = float(rate), float(per)
    if not name or not math.isfinite(rate) or not (0 < abs(rate) <= MAX_RATE):
        return None
    if not (math.isfinite(per) and 1 <= per <= 24):
        return None
    # Правило владельца 20.12.2026: «Без монет с малым оборотом… С ними тоже
    # больше информации будет» — по обороту и интересу не отсеиваем.
    oi, vol = _usd(oi), _usd(vol)
    # Числа — без хвостов вроде 0.30000000000000004 (ревизия 26.12.2026: доски
    # в выгрузке на 18 % легче): ставка — 6 значащих цифр (экран пишет две),
    # суточная — из неё же (договор с приложением: day = rate × per), деньги —
    # до доллара.
    pct = float(f"{rate * 100:.6g}")
    return {"sym": name, "ex": ex, "rate": pct, "day": float(f"{pct * per:.12g}"), "per": per,
            "oi": float(round(oi)), "vol": float(round(vol)), "next": nxt}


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
                _num(m.get("volume24H")), ex="dydx", nxt=_hour_next(now))
        if r:
            out.append(r)
    return out


def parse_lighter(rates: object, books: object, now: int) -> list[Row]:
    """Lighter: свои ставки — строки exchange == "lighter" общего списка (в нём
    есть и чужие биржи — их не берём); список приводит ставки к восьми часам,
    а платит Lighter каждый час — делим на восемь. Ликвидность — из списка
    рынков (только действующие): интерес в монетах (× марк), оборот — в
    долларах."""
    fr = rates.get("funding_rates") if isinstance(rates, dict) else None
    ob = books.get("order_book_details") if isinstance(books, dict) else None
    mk: dict[int, dict[str, object]] = {}
    for m in (ob if isinstance(ob, list) else [])[:ROWS_MAX]:
        # Только действующие бессрочные: у снятых («SNDK_DELISTED», status
        # inactive) тикер после sym совпадает с живым рынком.
        if (isinstance(m, dict) and m.get("market_type") == "perp" and m.get("status") == "active"
                and type(m.get("market_id")) is int):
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
                _num(m.get("daily_quote_token_volume")), ex="lighter", nxt=_hour_next(now))
        if x:
            out.append(x)
    return out


def parse_hl(got: object, now: int) -> list[Row]:
    """Hyperliquid (metaAndAssetCtxs): [описание рынков, их состояние] — два
    списка в одном порядке. Ставка часовая (funding), интерес — в монетах
    (× марк), оборот за сутки — в долларах. Снятые с торгов (isDelisted) —
    мимо; рынки HIP-3 («xyz:NVDA») отсеивает тикер."""
    if not (isinstance(got, list) and len(got) == 2 and isinstance(got[0], dict) and isinstance(got[1], list)):
        return []
    uni = got[0].get("universe")
    out: list[Row] = []
    # Списки разной длины (сбой на их стороне) — берём общую часть.
    for meta, ctx in zip(uni if isinstance(uni, list) else [], got[1][:ROWS_MAX], strict=False):
        if not (isinstance(meta, dict) and isinstance(ctx, dict)) or meta.get("isDelisted") is True:
            continue
        x = row(sym(meta.get("name")), _num(ctx.get("funding")), 24.0,
                _num(ctx.get("openInterest")) * _num(ctx.get("markPx")), _num(ctx.get("dayNtlVlm")),
                ex="hl", nxt=_hour_next(now))
        if x:
            out.append(x)
    return out


def _hl() -> list[Row]:
    return parse_hl(_json(HL_URL, HL_MAX, HL_BODY), _now())


def _dydx() -> list[Row]:
    return parse_dydx(_json(DYDX_URL, DYDX_MAX), _now())


def _lighter() -> list[Row]:
    rates = _json(LIGHTER_RATES_URL, LIGHTER_RATES_MAX)
    if not isinstance(rates, dict):
        return []
    return parse_lighter(rates, _json(LIGHTER_BOOKS_URL, LIGHTER_BOOKS_MAX), _now())


_PULL = {"hl": _hl, "dydx": _dydx, "lighter": _lighter}


@dataclass
class _State:
    """Кэш модуля; меняется только под _lock."""

    # Последний непустой ответ каждой биржи: (monotonic, строки).
    got: dict[str, tuple[float, list[Row]]] = field(default_factory=dict)
    # Полные доски для листания (boards), отсортированные от крайней ставки.
    full: dict[str, list[Row]] = field(default_factory=dict)
    # Для часовой сводки (hourly): с какого момента считаем, сколько кругов
    # и сколько раз ответила каждая биржа.
    since: float = field(default_factory=time.monotonic)
    rounds: int = 0
    ok: dict[str, int] = field(default_factory=dict)


_st = _State()
_lock = threading.Lock()
# Поток опроса каждой биржи (pull_all): не больше одного на биржу.
_jobs: dict[str, threading.Thread] = {}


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
        # Журнал — как есть: прошлой доски могло и не быть (первый круг после
        # запуска), а «оставляем» тогда читалось как «доска есть».
        with _lock:
            had = ex in _st.got
        _log(f"{ex}: нет свежих ставок; " + ("прошлая доска остаётся (до часа)" if had else "доски нет"))
        return False
    with _lock:
        _st.got[ex] = (time.monotonic(), rows)
        _st.ok[ex] = _st.ok.get(ex, 0) + 1
    return True


def pull_all() -> int:
    """Круг опроса: биржи разом, каждая своим потоком и своим бюджетом —
    зависшая не держит остальные дольше BUDGET. Сколько бирж ответило. После
    круга доски пересобираются здесь же: листание, поиск и дайджест читают
    их, и ждать для этого сборки общей выгрузки — значит держать доску
    дольше срока годности, если та сборка застряла."""
    done: list[bool] = []
    jobs: list[threading.Thread] = []
    for ex in VENUES:
        # Прошлый поток биржи ещё жив (завис там, куда срок не дотягивается, —
        # например, в поиске адреса): второй не запускаем, иначе зависшие
        # копились бы по одному на круг.
        old = _jobs.get(ex)
        if old is not None and old.is_alive():
            _log(f"{ex}: прошлый опрос ещё идёт, пропускаем круг")
            continue
        j = threading.Thread(target=lambda ex=ex: done.append(pull(ex)), daemon=True, name=f"fund-{ex}")
        try:
            j.start()
        except RuntimeError as e:  # потоков у процесса не осталось — биржа ждёт следующего круга
            _log(f"{ex}: поток не запустился: {e}")
            continue
        _jobs[ex] = j
        jobs.append(j)
    end = time.monotonic() + BUDGET + 1.0
    for j in jobs:
        j.join(max(0.0, end - time.monotonic()))
    boards()
    with _lock:
        _st.rounds += 1
    return sum(done)


# Сводка в журнал — раз в час (как строка нагрузки API): при удаче модуль
# иначе молчит, и на сервере «молчит, потому что всё хорошо» не отличить от
# «молчит, потому что поток опроса умер». Нашёл Claude на сервере 20.12.2026:
# имена потоков ОС на Python 3.13 не видит, проверять было нечем.
REPORT = 3600.0


def hourly() -> str | None:
    """Строка сводки, если с прошлой прошёл REPORT, иначе None: сколько было
    кругов, сколько раз ответила каждая биржа и сколько строк в досках
    сейчас. Счёт после строки — заново."""
    now = time.monotonic()
    with _lock:
        if now - _st.since < REPORT:
            return None
        mins = (now - _st.since) / 60
        rounds, ok = _st.rounds, dict(_st.ok)
        rows = {ex: len(r) for ex, r in _st.full.items()}
        _st.since, _st.rounds, _st.ok = now, 0, {}
    said = ", ".join(f"{ex} {ok.get(ex, 0)}" for ex in VENUES)
    have = ", ".join(f"{ex} {rows.get(ex, 0)}" for ex in VENUES)
    return f"за {mins:.0f} мин: кругов {rounds}; ответили: {said}; строк в досках: {have}"


def boards() -> tuple[dict[str, list[Row]], dict[str, int]]:
    """Первые страницы досок по биржам и сколько строк в каждой. Полные
    доски — для листания (page) и дайджеста (full). Биржа без строк не
    появляется: пустая вкладка с её именем выглядела бы поломкой у нас.
    Доска старше STALE — тоже: ставки в ней уже прошлые."""
    cut = time.monotonic() - STALE
    with _lock:
        got = {ex: rows for ex, (t, rows) in _st.got.items() if t >= cut}
    full: dict[str, list[Row]] = {}
    for ex in VENUES:
        # Одна монета — одна строка: повтор в ответе биржи (сбой или XBT и BTC
        # после sym) дал бы на доске две одинаковые строки. Остаётся первая.
        seen: set[str] = set()
        rows: list[Row] = []
        for r in got.get(ex) or []:
            if r["sym"] not in seen:
                seen.add(r["sym"])
                rows.append(r)
        if rows:
            full[ex] = sorted(rows, key=lambda r: (-abs(r["day"]), r["sym"]))
    with _lock:
        _st.full = full
    return {ex: rows[:PAGE] for ex, rows in full.items()}, {ex: len(rows) for ex, rows in full.items()}


def fetched() -> int:
    """Сколько бирж уже дали ставки (для первой пересборки выгрузки)."""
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


def find(q: object) -> tuple[int, dict[str, object]]:
    """Ответ /api/fund?q=: монета на всех биржах — проверить её нынешний
    фандинг (просьба владельца 20.12.2026). Запрос приводится так же, как
    тикеры бирж (sym: «btc», «BTC-USD» и «1000PEPE» — это BTC и PEPE).
    Тикеры, которые начинаются с запроса, — по алфавиту, внутри тикера — по
    биржам в порядке VENUES; точное совпадение так само выходит первым.
    Только из готовых досок: поиск наружу не ходит. Не латиница и цифры — 400."""
    raw = q.strip().upper() if isinstance(q, str) else ""
    # Заглавными до sym: «kaito» — это KAITO, а не «k» множителя у AITO.
    want = sym(raw) if QUERY.fullmatch(raw) else ""
    if not want:
        return 400, {"ok": False, "error": "bad_q"}
    with _lock:
        rows = [r for ex in VENUES for r in _st.full.get(ex) or [] if r["sym"].startswith(want)]
    # Сортировка устойчивая: внутри тикера остаётся порядок сборки — VENUES.
    rows.sort(key=lambda r: r["sym"])
    return 200, {"ok": True, "q": want, "rows": rows[:LIMIT_MAX]}


def _int(v: object, default: int) -> int:
    """Целое из строки запроса: только цифры (и минус), не длиннее 9 знаков."""
    if isinstance(v, str) and re.fullmatch(r"-?[0-9]{1,9}", v):
        return int(v)
    return default
