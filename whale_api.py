#!/usr/bin/env python3
"""Read-only(+mutations) JSON API over whale_bot.db + hyperliquid.db.
Stdlib only. Run from WhaleScanner working directory on the VPS."""
from __future__ import annotations

import base64
import bisect
import calendar
import gzip
import hashlib
import html
import hmac
import json
import math
import os
import re
import secrets
import socket
import sqlite3
import http.client
import ssl
import statistics
import struct
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler

# Щит лежит рядом: находим его, откуда бы API ни запускали.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wt_shield as shield  # noqa: E402
import wt_halving as halving  # noqa: E402
import wt_etf as etf  # noqa: E402
import wt_dom  # noqa: E402
import wt_fng  # noqa: E402
import wt_liqmap  # noqa: E402
import wt_markets  # noqa: E402
import wt_screen  # noqa: E402
import wt_btc  # noqa: E402
import wt_mcap
import wt_autotrade as autotrade
import wt_hl_budget  # noqa: E402 — общий бюджет Hyperliquid сервера (автоторговля — в первую очередь)
import wt_okx_budget  # noqa: E402 — публичные запросы OKX сервера (автоторговля — в первую очередь)
import wt_treasury as treasury
import wt_digest_img as dgi
import wt_load  # noqa: E402 — раз в час: нагрузка потоков и память в журнал
from urllib.parse import parse_qs, unquote, urlparse, urlsplit

# Петля по умолчанию: наружу API выходит только через nginx. Раньше здесь
# было 0.0.0.0, и обе базы бота слушали любой IP.
HOST = os.environ.get("WHALE_API_HOST", "127.0.0.1")
PORT = int(os.environ.get("WHALE_API_PORT", "8090"))
WS_DIR = os.environ.get("WHALE_SCANNER_DIR") or (
    "/home/vadymdota2/WhaleScanner"
    if os.path.isdir("/home/vadymdota2/WhaleScanner")
    else os.path.abspath(os.path.expanduser("~/WhaleScanner"))
)
if not os.path.isdir(WS_DIR):
    WS_DIR = os.path.abspath(".")


def _db_path(env_key: str, name: str) -> str:
    env = os.environ.get(env_key)
    if env and os.path.isfile(env):
        return os.path.abspath(env)
    for folder in (WS_DIR, os.path.abspath("."), os.path.expanduser("~/WhaleScanner")):
        p = os.path.join(folder, name)
        if os.path.isfile(p):
            return os.path.abspath(p)
    return os.path.abspath(os.path.join(WS_DIR, name))


DB = _db_path("WHALE_DB", "whale_bot.db")
HL_DB = _db_path("WHALE_HL_DB", "hyperliquid.db")
BOT_TOKEN = os.environ.get("WHALE_TG_TOKEN", "")
HL_INFO = "https://api.hyperliquid.xyz/info"

# Кому разрешено обращаться из браузера. Пустой список = заголовок не
# отдаётся вовсе. Звёздочка означала бы, что любой сайт может дёргать API
# из вкладки жертвы её же правами.
ALLOWED_ORIGINS = {
    o.strip().rstrip("/")
    for o in os.environ.get("WHALE_API_ORIGIN", "").split(",")
    if o.strip()
}
# Срок годности подписи Telegram. Без него однажды перехваченная initData
# работала бы вечно.
INIT_DATA_TTL = int(os.environ.get("WHALE_API_INITDATA_TTL", "86400"))
# Те же числа, что в premium.cpp и main.cpp бота. Раньше API их не знал и
# пускал мимо лимитов.
#
# Без Премиума приложение закрыто целиком (замок во весь экран), и сервер
# данных не отдаёт вовсе — см. for_plan и PAID_PATHS. Лимит бесплатного —
# только на кошельки в боте: алерты в Telegram идут с основного.
FREE_MAX_WALLETS = 3
PREMIUM_MAX_WALLETS = 50
# Сервисный аккаунт бота — тот, что держит базу кошельков: без лимита, и бот
# сканирует все его кошельки (main.cpp, SERVICE_CHAT_ID). Премиума у него нет
# и быть не может — см. is_service. Номер тот же, что в боте.
SERVICE_CHAT_ID = os.environ.get("WHALE_SERVICE_CHAT", "7479880531").strip()
SERVICE_MAX_WALLETS = 1_000_000
# Глубина доски трейдеров — PREMIUM_TOP_TRADERS в premium.cpp.
RANK_MAX_DEPTH = 100
# Последние завершённые сделки кошелька — FREE.premiumDeals в приложении.
DEALS_MAX = 50
# Запросы с данными: без Премиума приложение закрыто, и сервер их не
# отдаёт (403 «premium»). Открыты выгрузка (план, цены — нужны замку),
# «Бонусы», «Токен проекта» и приглашения: через них Премиум и получают.
# Открыт и халвинг: отсчёт стоит внизу меню у всех, а без Премиума там было
# пусто (сервер отвечал 403). Это общедоступные данные блокчейна.
PAID_PATHS = frozenset(
    p for name in (
    "flow", "fund", "rot", "ls", "deals", "token",
    "wallet", "fng", "btc/flow", "btc/big", "btc/rank", "bsc/exflow",
    # mcap — доминация CoinMarketCap: тоже только подписчикам (их данные — внутри
    # продукта, не открытой выдачей для сборщиков).
    "btc/wallet", "dom", "mcap", "etf", "liqcoins", "liqmap", "options", "liqs", "oihist", "calendar", "digest",
    "digest/translate", "digest/comments", "unlocks", "symbols", "big", "chart/liqs", "chart/whales", "markets",
    "markets/candles", "screener",
    ) for p in ("/" + name, "/api/" + name)
)
# Цена и срок — те же, что в premium.cpp: бот и приложение обязаны продавать
# одно и то же, иначе «премиум» значит разное в двух местах.
PREMIUM_DAYS = 30
PREMIUM_STARS = 250
PREMIUM_PAYLOAD = "premium_30_days"
# Тарифы. Нагрузка, цена и срок — те же, что STAR_PLANS в premium.cpp: бот
# сверяет их перед выдачей подписки.
#
#   m     — месяц;
#   y     — год, около трети дешевле двенадцати месяцев;
#   intro — первый месяц по вводной цене: 48 часов после конца пробной
#           недели и только тем, кто ещё ни разу не платил.
#
# Все тарифы — разовые: автопродления (подписки Telegram) нет. Продлить или
# нет — каждый раз решает человек; за 3 дня до конца бот напоминает.
STAR_PLANS = {
    "m": {"payload": PREMIUM_PAYLOAD, "stars": PREMIUM_STARS, "days": 30},
    "y": {"payload": "premium_365_days", "stars": 1990, "days": 365},
    "intro": {"payload": "premium_30_intro", "stars": 150, "days": 30},
}
INTRO_WINDOW_SEC = 48 * 3600
# Цена в USDT. Отдельным числом, а не пересчётом звёзд: курс звезды плавает,
# а ценник в долларах человек видит заранее и без сюрпризов.
PREMIUM_USDT = float(os.environ.get("WHALE_PREMIUM_USDT", "3.99"))
PREMIUM_USDT_YEAR = float(os.environ.get("WHALE_PREMIUM_USDT_YEAR", "29.99"))
USDT_PLANS = {"m": {"usdt": PREMIUM_USDT, "days": 30}, "y": {"usdt": PREMIUM_USDT_YEAR, "days": 365}}
# Кошелёк, на который приходят деньги. Тот же самый и тем же способом, что в
# tonWallet() из premium.cpp: переменная окружения, а если её нет — адрес по
# умолчанию. Требовать переменную только здесь нельзя: у бота и у API разные
# службы, и приложение осталось бы без кнопки оплаты на ровном месте.
TON_WALLET = (os.environ.get("TON_WALLET_ADDRESS", "").strip()
              or "UQDAiNYvy2KUIwjEcgD1ZxPVw-CPwdk4WbBQwpVsQQ5jsO6o")
# USD₮ в сети TON: мастер-контракт и шесть знаков после запятой. Сверяет
# контракт при приёме перевода бот (USDT_MASTER в premium_logic.h).
USDT_MASTER_UI = "EQCxE6mUtQJKFnGfaROTKOt1lZbDiiX1kCixRv7Nw2Id_sDs"
USDT_DECIMALS = 6
# Счёт показываем час. Оплату по нему бот принимает сутки (pollUsdtPayments):
# человек, заплативший с опозданием, не должен терять деньги. Тарифы, памятка,
# кошелёк и столбцы счёта — договор с ботом: tests/fixtures/premium_contract.json.
PAY_TTL = 3600
TONCENTER = "https://toncenter.com/api/v3/"
TONCENTER_KEY = os.environ.get("TONCENTER_API_KEY", "")
MIN_THRESHOLD_USD = 50.0
MAX_THRESHOLD_USD = 1_000_000_000.0
# Потолок запросов с одного адреса: перебор chat_id упирается в него.
RATE_LIMIT_RPM = int(os.environ.get("WHALE_API_RPM", "120"))
# Общий секрет с nginx. Порт 8090 виден Cloud Run, а значит и всем прочим;
# ключ делает прямое обращение в обход прокси бесполезным.
API_KEY = os.environ.get("WHALE_API_KEY", "")

NANOS = 1_000_000_000.0
ADDR_RE = re.compile(r"^0x[a-fA-F0-9]{40}$")

_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_BECH = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"


def _bech32_ok(a: str) -> bool:
    gen = (0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3)
    if not a.startswith("bc1") or not 14 <= len(a) <= 74:
        return False
    vals = [3, 3, 0, 2, 3]
    for ch in a[3:]:
        i = _BECH.find(ch)
        if i < 0:
            return False
        vals.append(i)
    chk = 1
    for v in vals:
        top = chk >> 25
        chk = (chk & 0x1FFFFFF) << 5 ^ v
        for i in range(5):
            if (top >> i) & 1:
                chk ^= gen[i]
    return chk in (1, 0x2BC830A3)


def _b58check_ok(a: str) -> bool:
    if a[:1] not in ("1", "3") or not 26 <= len(a) <= 35 or any(c not in _B58 for c in a):
        return False
    n = 0
    for c in a:
        n = n * 58 + _B58.index(c)
    raw = n.to_bytes(25, "big") if n.bit_length() <= 200 else b""
    if len(raw) != 25:
        return False
    return hashlib.sha256(hashlib.sha256(raw[:21]).digest()).digest()[:4] == raw[21:]


def btc_addr(raw: str) -> str:
    """Адрес биткоина как пишется (bc1 — строчными), или пусто.

    Base58 проверяется по контрольной сумме: опечатка в одной букве дала бы
    чужой, но с виду правильный адрес, и человек ждал бы алертов, которых
    не будет."""
    a = (raw or "").strip()
    if a[:3].lower() == "bc1":
        if a != a.lower() and a != a.upper():
            return ""
        a = a.lower()
        return a if _bech32_ok(a) else ""
    return a if _b58check_ok(a) else ""


def wallet_key(raw: str) -> tuple[str, str]:
    """Ключ кошелька в user_whales и его настоящее написание.

    Ключ всегда строчными — так адреса хранит и бот. У base58 регистр значим,
    поэтому настоящее написание уходит отдельно, в btc_case базы биткоина."""
    a = (raw or "").strip()
    if ADDR_RE.match(a):
        return a.lower(), a.lower()
    b = btc_addr(a)
    if b:
        return b.lower(), b
    # Строчная форма base58 — так адрес приходит на удаление и переименование.
    low = a.lower()
    if low[:1] in ("1", "3") and 26 <= len(low) <= 35 and low.isalnum():
        return low, low
    return "", ""


def is_btc_key(key: str) -> bool:
    return bool(key) and not key.startswith("0x")
# Те же шестнадцать языков, что в ru.h бота. Мини-апп и чат пишут выбор в
# одну строку users, поэтому список обязан совпадать.
LANG_CODES = {
    "en", "ru", "es", "pt", "fr", "tr", "ar", "pl",
    "de", "uk", "hi", "id", "vi", "ko", "zh", "ja",
}
COIN_RE = re.compile(r"\b([A-Z]{2,12})\b")
_hl_cache: dict[str, tuple[float, dict]] = {}
_hl_lock = threading.Lock()
HL_TTL = 20.0
# Цены спотовых токенов Hyperliquid: один запрос на всех, живёт пять минут.
_spot_px: dict = {"t": 0.0, "map": {}}
_spot_px_lock = threading.Lock()
SPOT_PX_TTL = 300.0
_pub_lock = threading.Lock()
_pub: dict = {"t": 0.0, "data": None}
PUB_TTL = 30.0
# Сколько секунд отводится на сборку общего кэша. Восьми не хватало:
# rank, flow, trades и feed съедали их целиком, и coins, funding и
# rot не выполнялись НИ РАЗУ — мини-апп оставался без цен и фандинга.
# Ограничение имело смысл, пока ответа ждал пользователь; сейчас сборка
# идёт в фоне, а запросам отдаётся прошлый кэш, так что спешить некуда.
BUILD_BUDGET = float(os.environ.get("WHALE_API_BUILD_BUDGET", "25"))
_addr_by_sym: dict[str, str] = {}
_px_hist: dict[str, tuple[float, list]] = {}
_hl_candles: dict[str, tuple[float, list]] = {}
# Крупнейшие сделки считаются по запросу: четыре окна в общий кэш не лезут,
# а ходят по ним редко. Тридцати секунд хватает, чтобы не долбить базу.
_big_cache: dict[str, tuple[float, dict]] = {}
_big_lock = threading.Lock()
# Дольше, чем пауза refresher: тот переписывает все окна по часам, и между
# его кругами запись не должна протухать — иначе первое нажатие на «7д»
# после паузы опять уходило бы в базу.
BIG_TTL = 150.0
_big_busy: set[str] = set()
# Те же окна, что у бота в big_trades.cpp. Между часом и сутками без шести
# часов слишком большой прыжок: за час по монете бывает две сделки, а за
# сутки всё уже размазано.
BIG_WINDOWS = {"1h": 1, "6h": 6, "24h": 24, "7d": 168, "30d": 720}
HL_COIN = {
    "PEPE": "kPEPE",
    "FLOKI": "kFLOKI",
    "SHIB": "kSHIB",
    "BONK": "kBONK",
    "NVDA": "xyz:NVDA",
    "INTC": "xyz:INTC",
    "GOOGL": "xyz:GOOGL",
    "GOOG": "xyz:GOOGL",
}


# --- EIP-55 checksum: PancakeSwap и TrustWallet отдают логотипы только по
# --- адресу в смешанном регистре; в token_cache адреса в нижнем.
_KEC_RC=[0x0000000000000001,0x0000000000008082,0x800000000000808A,0x8000000080008000,
0x000000000000808B,0x0000000080000001,0x8000000080008081,0x8000000000008009,
0x000000000000008A,0x0000000000000088,0x0000000080008009,0x000000008000000A,
0x000000008000808B,0x800000000000008B,0x8000000000008089,0x8000000000008003,
0x8000000000008002,0x8000000000000080,0x000000000000800A,0x800000008000000A,
0x8000000080008081,0x8000000000008080,0x0000000080000001,0x8000000080008008]
_KEC_R=[[0,36,3,41,18],[1,44,10,45,2],[62,6,43,15,61],[28,55,25,21,56],[27,20,39,8,14]]
M=(1<<64)-1
def _rol(x,n): return ((x<<n)|(x>>(64-n)))&M
def _keccak_f(A):
    for rnd in range(24):
        C=[A[x][0]^A[x][1]^A[x][2]^A[x][3]^A[x][4] for x in range(5)]
        D=[C[(x-1)%5]^_rol(C[(x+1)%5],1) for x in range(5)]
        for x in range(5):
            for y in range(5): A[x][y]^=D[x]
        B=[[0]*5 for _ in range(5)]
        for x in range(5):
            for y in range(5): B[y][(2*x+3*y)%5]=_rol(A[x][y],_KEC_R[x][y])
        for x in range(5):
            for y in range(5): A[x][y]=B[x][y]^((~B[(x+1)%5][y])&B[(x+2)%5][y])&M
        A[0][0]^=_KEC_RC[rnd]
    return A
def keccak256(data: bytes) -> bytes:
    rate=136
    A=[[0]*5 for _ in range(5)]
    pad=data+b'\x01'+b'\x00'*((-len(data)-1)%rate)
    pad=bytearray(pad); pad[-1]^=0x80
    for off in range(0,len(pad),rate):
        blk=pad[off:off+rate]
        for i in range(rate//8):
            x,y=(i%5),(i//5)
            A[x][y]^=int.from_bytes(blk[i*8:i*8+8],'little')
        _keccak_f(A)
    out=b''
    for i in range(4):
        x,y=(i%5),(i//5)
        out+=A[x][y].to_bytes(8,'little')
    return out[:32]
def to_checksum(addr: str) -> str:
    a=(addr or '').lower().replace('0x','')
    if len(a)!=40: return addr or ''
    h=keccak256(a.encode()).hex()
    return '0x'+''.join(c.upper() if c.isalpha() and int(h[i],16)>=8 else c for i,c in enumerate(a))


# Логотипы, скачанные fetch_logos.py и уехавшие в образ Cloud Run.
# Манифест нужен, чтобы не предлагать фронту локальный адрес того, чего
# на диске нет: иначе каждый такой значок стоил бы лишнего запроса и 404.
LOGO_MANIFEST = os.environ.get(
    "WHALE_LOGO_MANIFEST",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "coins_manifest.json"),
)
_logo_local: dict[str, set[str]] = {"bsc": set(), "hl": set()}
_logo_mtime = 0.0


def _load_logo_manifest() -> None:
    global _logo_mtime
    try:
        m = os.path.getmtime(LOGO_MANIFEST)
    except OSError:
        return
    if m == _logo_mtime:
        return
    try:
        with open(LOGO_MANIFEST, encoding="utf-8") as f:
            raw = json.load(f)
        _logo_local["bsc"] = {str(x) for x in (raw.get("bsc") or [])}
        _logo_local["hl"] = {str(x) for x in (raw.get("hl") or [])}
        _logo_mtime = m
    except (OSError, ValueError):
        pass


def coin_icon(sym: str, addr: str = "") -> list[str]:
    """Список кандидатов по убыванию доверия. Площадку определяет адрес:
    он есть только у спотовых токенов BSC, у перпов Hyperliquid его нет.
    TradingView убран: он ищет по тикеру, а тикеры не уникальны — под PUMP
    и HYPE там лежали чужие проекты, и картинка грузилась успешно, из-за
    чего до правильной очередь не доходила. Источники по адресу контракта
    такой подмены не допускают: адрес уникален."""
    _load_logo_manifest()
    key = (sym or "").upper().replace(" ", "")
    out: list[str] = []
    a = (addr or "").lower()
    if a.startswith("0x") and len(a) == 42:
        sumaddr = to_checksum(a)
        if sumaddr in _logo_local["bsc"]:
            out.append(f"/coins/bsc/{sumaddr}.png")
        out.append(f"/pcslogo/{sumaddr}.png")
        out.append(f"/twlogo/{sumaddr}/logo.png")
        # DexScreener добирает то, чего нет у первых двух: на живой выдаче
        # это одиннадцать токенов из двадцати девяти безымянных. Адрес ему
        # нужен в нижнем регистре, в отличие от соседей.
        out.append(f"/dslogo/{a}.png")
        # Последний шаг — сервер: он ищет по адресу ещё и в GeckoTerminal,
        # у которого есть картинки монет, не попавших ни в один список.
        out.append(f"/bsclogo/{a}")
        return out
    if not key:
        return out
    # Полное имя инструмента HIP-3 — «xyz:SP500», строчными. Биржа раздаёт
    # значки только по нему: и на «SP500.svg», и на «XYZ:SP500.svg» она
    # отвечает страницей приложения, причём с кодом 200 — на ошибку не похоже,
    # перебор шёл дальше и заканчивался буквой.
    #
    # Ищем по короткому имени: в базе оно встречается и с приставкой, и без, а
    # ключи карты короткие.
    bare = key.split(":")[-1]
    if ":" in key:
        # Приставка уже есть — значит площадка известна, и подменять её картой
        # нельзя: «ANTH» торгуется и на io, и на para, а значки у них разные.
        # Биржа пишет площадку строчными, тикер прописными.
        head, _, tail = key.partition(":")
        alias = f"{head.lower()}:{tail}"
    else:
        alias = HL_COIN.get(key) or hl_markets().get(key) or key
    for name in (alias, key) if alias != key else (alias,):
        if name in _logo_local["hl"]:
            safe = name.replace(":", "_").replace("/", "_")
            out.append(f"/coins/hl/{safe}.svg")
    out.append(f"/hllogo/{alias}.svg")
    for name in (key, bare):
        if name != alias:
            out.append(f"/hllogo/{name}.svg")
    return out


# Логотип токена BSC по одному адресу: /bsclogo/0x… (nginx) → /api/logo/bsc/0x….
#
# Нужен там, где у приложения есть только адрес контракта: контрольную сумму
# адреса, по которой лежат файлы PancakeSwap и Trust Wallet, считает сервер.
# Он же — последний шаг в списке coin_icon: у части монет нет картинки ни в
# одном списке, но она есть у GeckoTerminal. На живой выдаче BSC так находится
# ещё половина тех, кто оставался буквой в кружке.
#
# Ответ — переадресация на нашу же раздачу картинок (её кэширует nginx) или
# 404. Найденное помнится здесь и в кэше nginx: повторно источники не
# опрашиваются.
LOGO_PROBE = (
    ("/pcslogo/{cs}.png", "https://tokens.pancakeswap.finance/images/{cs}.png"),
    ("/twlogo/{cs}/logo.png",
     "https://raw.githubusercontent.com/trustwallet/assets/master/blockchains/smartchain/assets/{cs}/logo.png"),
    ("/dslogo/{a}.png", "https://dd.dexscreener.com/ds-data/tokens/bsc/{a}.png"),
)
LOGO_GT = "https://api.geckoterminal.com/api/v2/networks/bsc/tokens/{a}"
LOGO_HIT_TTL = 7 * 86400
LOGO_MISS_TTL = 86400
# GeckoTerminal даёт 30 запросов в минуту на адрес — берём меньше.
LOGO_GT_RPM = 20
_logo_seen: dict[str, tuple[str, float]] = {}
_logo_gt_calls: list[float] = []
_logo_lock = threading.Lock()


def _logo_is_image(url: str) -> bool:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Range": "bytes=0-0"})
    try:
        with urllib.request.urlopen(req, timeout=4) as r:
            return r.status in (200, 206) and (r.headers.get("Content-Type") or "").startswith("image/")
    except Exception:
        return False


def _logo_gt_slot() -> bool:
    t = time.monotonic()
    with _logo_lock:
        _logo_gt_calls[:] = [x for x in _logo_gt_calls if t - x < 60]
        if len(_logo_gt_calls) >= LOGO_GT_RPM:
            return False
        _logo_gt_calls.append(t)
        return True


def _logo_gt(a: str) -> str | None:
    """Картинка GeckoTerminal: путь для <img>, "" — картинки нет, None — не
    спросили (лимит или сбой), тогда «нет» запоминать нельзя."""
    if not _logo_gt_slot():
        return None
    req = urllib.request.Request(LOGO_GT.format(a=a),
                                 headers={"Accept": "application/json", "User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=6) as r:
            img = ((json.loads(r.read().decode()).get("data") or {}).get("attributes") or {}).get("image_url") or ""
    except urllib.error.HTTPError as e:
        return "" if e.code == 404 else None
    except Exception:
        return None
    if not isinstance(img, str) or not img.startswith("https://") or "missing" in img:
        return ""
    # Картинки CoinGecko — через нашу раздачу, как и весь остальной CoinGecko.
    cg = "https://coin-images.coingecko.com/"
    if img.startswith(cg):
        return "/cglogo/" + img[len(cg):]
    return img if img.startswith("https://assets.geckoterminal.com/") else ""


_logo_slots = threading.BoundedSemaphore(8)


def bsc_logo(addr: str) -> tuple[str, int]:
    """Куда отправить за картинкой и на сколько секунд это запомнить;
    пустой адрес — картинки нет."""
    a = (addr or "").strip().lower()
    if not re.fullmatch(r"0x[0-9a-f]{40}", a):
        return "", LOGO_MISS_TTL
    _load_logo_manifest()
    cs = to_checksum(a)
    if cs in _logo_local["bsc"]:
        return f"/coins/bsc/{cs}.png", LOGO_HIT_TTL
    t = time.time()
    with _logo_lock:
        hit = _logo_seen.get(a)
    if hit and t < hit[1]:
        return hit[0], int(hit[1] - t)
    # Каждый неизвестный адрес — дюжина запросов наружу. Поток случайных
    # адресов превратил бы нас в усилитель чужой атаки, поэтому проверок
    # одновременно — не больше восьми; остальным «спроси через минуту».
    if not _logo_slots.acquire(blocking=False):
        return "", 60
    try:
        # Источники опрашиваются разом, а берётся первый по порядку доверия:
        # подряд это до двенадцати секунд ожидания на одну картинку.
        with ThreadPoolExecutor(len(LOGO_PROBE)) as ex:
            found = list(ex.map(lambda pr: _logo_is_image(pr[1].format(cs=cs, a=a)), LOGO_PROBE))
    finally:
        _logo_slots.release()
    url = next((pr[0].format(cs=cs, a=a) for pr, ok in zip(LOGO_PROBE, found) if ok), "")
    ttl = LOGO_HIT_TTL if url else LOGO_MISS_TTL
    if not url:
        gt = _logo_gt(a)
        if gt is None:
            # Не спросили — не запоминаем: спросим при следующем показе.
            return "", 300
        url = gt
        ttl = LOGO_HIT_TTL if url else LOGO_MISS_TTL
    with _logo_lock:
        if len(_logo_seen) > 50_000:
            _logo_seen.clear()
        _logo_seen[a] = (url, t + ttl)
    return url, ttl


def now() -> int:
    return int(time.time())


class _Con(sqlite3.Connection):
    """Соединение, помнящее свой файл.

    Нужно кэшу table_exists: баз две, и без файла в ключе ответ про одну
    молча подставляется для другой.
    """
    path: str = ""


def open_db(path: str, write: bool = False) -> sqlite3.Connection | None:
    if not path or not os.path.isfile(path):
        return None
    con = sqlite3.connect(path, timeout=8, check_same_thread=False, factory=_Con)
    con.path = path
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA busy_timeout=8000")
    if not write:
        try:
            con.execute("PRAGMA query_only=ON")
        except sqlite3.Error:
            pass
    return con


_table_ok: dict[tuple[str, str], bool] = {}
_sym_cache: dict[str, str] = {}
_building = False


def cap_cache(d: dict, limit: int) -> None:
    """Словари-кэши росли без предела. Переполнился — выкидываем половину
    самых старых по порядку вставки."""
    if len(d) <= limit:
        return
    for k in list(d.keys())[: len(d) - limit // 2]:
        d.pop(k, None)


def table_exists(con: sqlite3.Connection, name: str) -> bool:
    """Есть ли таблица — с кэшем на каждую базу отдельно.

    Раньше ключом было одно имя таблицы. Баз две: в whale_bot.db нет
    hl_fills, в hyperliquid.db нет trades. Кто спросил первым, тот и записал
    ответ на всех: один вопрос про чужую таблицу навсегда выключал целую
    ветку в другой базе, и она молча возвращала пустоту — без ошибки, без
    записи в журнал.
    """
    key = (getattr(con, "path", ""), name)
    hit = _table_ok.get(key)
    if hit is not None:
        return hit
    row = con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    ok = bool(row)
    _table_ok[key] = ok
    return ok


def cols(con: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in con.execute(f"PRAGMA table_info({table})")}


def usd(nanos) -> float:
    try:
        return float(nanos or 0) / NANOS
    except (TypeError, ValueError):
        return 0.0


def ago(ts: int) -> str:
    d = max(0, now() - int(ts or 0))
    if d < 60:
        return f"{d} сек"
    if d < 3600:
        return f"{d // 60} мин"
    if d < 86400:
        return f"{d // 3600} ч"
    return f"{d // 86400} д"


def short_addr(a: str) -> str:
    a = a or ""
    if len(a) < 12:
        return a
    return a[:6] + "…" + a[-4:]


def verify_init_data(raw: str) -> dict | None:
    """Разбирает initData Telegram и возвращает пользователя ТОЛЬКО при
    сошедшейся подписи. Любая неудача — None, вызывающий обязан считать
    запрос анонимным."""
    # Проверять подпись нечем — значит доверять нечему. Раньше при пустом
    # токене данные принимались как есть.
    if not raw or not BOT_TOKEN or len(raw) > shield.MAX_INIT_DATA:
        return None
    parts = {}
    for chunk in raw.split("&"):
        if "=" not in chunk:
            continue
        k, v = chunk.split("=", 1)
        parts[k] = unquote(v)
    got = parts.pop("hash", "")
    # hash обязателен. Раньше условие было `if BOT_TOKEN and got`, поэтому
    # запрос БЕЗ hash проверку целиком пропускал: достаточно было прислать
    # user={"id":...} и любой чужой аккаунт открывался.
    if not got:
        return None
    check = "\n".join(f"{k}={parts[k]}" for k in sorted(parts))
    secret = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
    expect = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expect, got):
        return None
    # Срок годности. Telegram кладёт время выдачи в auth_date; без проверки
    # однажды утёкшая строка оставалась бы ключом навсегда.
    try:
        auth_date = int(parts.get("auth_date") or 0)
    except ValueError:
        return None
    if auth_date <= 0:
        return None
    age = now() - auth_date
    # Небольшой запас назад: часы клиента могут немного убежать вперёд.
    if age > INIT_DATA_TTL or age < -300:
        return None
    user_raw = parts.get("user") or ""
    try:
        user = json.loads(user_raw) if user_raw else {}
    except json.JSONDecodeError:
        return None
    uid = user.get("id")
    # id обязан быть целым числом: строкой сюда можно было бы протащить
    # что угодно, а он идёт прямо в chat_id.
    if not isinstance(uid, int) or uid <= 0:
        return None
    return {"id": str(uid), "lang": user.get("language_code") or "ru",
            # Имя — только для подписи под комментарием дайджеста.
            "first": str(user.get("first_name") or ""), "last": str(user.get("last_name") or ""),
            "username": str(user.get("username") or ""),
            # Параметр ссылки запуска (t.me/…?startapp=…) — подписан вместе
            # со всем остальным, подделать его нельзя.
            "start": str(parts.get("start_param") or "")[:64]}


class RateLimiter:
    """Скользящее окно на минуту по ключу. Держим в памяти: процесс один."""

    def __init__(self, rpm: int):
        self.rpm = max(1, rpm)
        self.hits: dict[str, list[float]] = {}
        self.lock = threading.Lock()

    def allow(self, key: str) -> bool:
        t = time.monotonic()
        with self.lock:
            # Заодно подметаем чужие протухшие записи, иначе словарь растёт
            # ровно на столько адресов, сколько к нам стучалось.
            if len(self.hits) > 4096:
                for k in [k for k, v in self.hits.items() if not v or t - v[-1] > 60.0]:
                    self.hits.pop(k, None)
            seq = [x for x in self.hits.get(key, ()) if t - x < 60.0]
            if len(seq) >= self.rpm:
                self.hits[key] = seq
                return False
            seq.append(t)
            self.hits[key] = seq
            return True


_limiter = RateLimiter(RATE_LIMIT_RPM)


def wallet_banned(con: sqlite3.Connection, addr: str) -> bool:
    """Тот же критерий, что в isPermanentlyBanned() бота."""
    if not table_exists(con, "ignored_wallets"):
        return False
    row = con.execute(
        "SELECT 1 FROM ignored_wallets WHERE wallet=? AND permanent=1", (addr.lower(),)
    ).fetchone()
    return row is not None


def is_service(chat: str) -> bool:
    """Сервисный аккаунт бота: держит всю базу кошельков, лимита у него нет.
    Подписчиком он не бывает никогда: Премиум ему не выдаётся ни оплатой, ни
    пробой, ни бонусами, а приложение для него закрыто, как для любого без
    Премиума. Бот сканирует его кошельки сам (refreshWatchers в main.cpp)."""
    return bool(SERVICE_CHAT_ID) and str(chat or "") == SERVICE_CHAT_ID


def is_premium(con: sqlite3.Connection, chat: str) -> bool:
    """Действует ли подписка — та же проверка, что isPremium() в premium.cpp."""
    if not chat or is_service(chat) or not table_exists(con, "users"):
        return False
    if "is_premium" not in cols(con, "users"):
        return False
    row = con.execute(
        "SELECT is_premium, premium_expire FROM users WHERE chat_id=?", (chat,)
    ).fetchone()
    return bool(row and row["is_premium"] and int(row["premium_expire"] or 0) > now())


def premium_of(con: sqlite3.Connection, chats: list[str]) -> set[str]:
    """Кто из chats с действующей подпиской — одним запросом на пачку, те же
    правила, что is_premium(). Для рассылки: миллион подписчиков — это две
    тысячи запросов по 500, а не миллион открытий базы."""
    if not chats or not table_exists(con, "users") or "is_premium" not in cols(con, "users"):
        return set()
    marks = ",".join("?" * len(chats))
    rows = con.execute(
        f"SELECT chat_id, is_premium, premium_expire FROM users WHERE chat_id IN ({marks})",  # noqa: S608 — только «?»
        chats).fetchall()
    t = now()
    return {str(r[0]) for r in rows if r[1] and int(r[2] or 0) > t and not is_service(str(r[0]))}


# Подписка по chat_id — до какого времени её можно не перепроверять в базе.
# Каждый платный запрос открывал базу заново (~0,13 мс — больше половины
# стоимости ответа /api/etf). Помним только «да» и не дольше PREMIUM_MEMO
# секунд и не дольше конца подписки: купил — открывается сразу (на «нет»
# памяти нет), снятая вручную подписка закрывается не позже чем через
# PREMIUM_MEMO. Записей не больше PREMIUM_MEMO_MAX — дальше память
# начинается заново.
PREMIUM_MEMO = 30
PREMIUM_MEMO_MAX = 200_000
_premium_memo: dict[str, int] = {}


def chat_premium(chat: str) -> bool:
    """is_premium() для обработчика, у которого своей базы под рукой нет."""
    if not chat:
        return False
    t = now()
    if _premium_memo.get(chat, 0) > t:
        return True
    con = open_db(DB)
    if not con:
        return False
    try:
        if not is_premium(con, chat):
            _premium_memo.pop(chat, None)
            return False
        row = con.execute("SELECT premium_expire FROM users WHERE chat_id=?", (chat,)).fetchone()
    except sqlite3.Error:
        return False
    finally:
        con.close()
    if len(_premium_memo) >= PREMIUM_MEMO_MAX:
        _premium_memo.clear()
    _premium_memo[chat] = min(t + PREMIUM_MEMO, int(row[0] or 0) if row else t)
    return True


# Что из выгрузки нужно закрытому приложению: профиль (план, пробный
# срок, язык), цены для оплаты и подарок первого открытия.
PLAN_OPEN_KEYS = ("ok", "live", "error", "me", "pay", "gift", "partial", "cachedAt")


def for_plan(data: dict, prem: bool) -> dict:
    """Без Премиума — без данных.

    Приложение без подписки закрыто замком во весь экран: купить Премиум или
    получить дни в «Бонусах». Значит, и с сервера не уходит ничего, кроме
    того, что нужно самому замку. Выгрузка не копируется глубоко: общий кэш
    остаётся целым для подписчиков.
    """
    if prem or not isinstance(data, dict):
        return data
    return {k: v for k, v in data.items() if k in PLAN_OPEN_KEYS}


def plan_of(boot: dict) -> bool:
    """Подписка по самой выгрузке: замки и строка «Премиум» не разойдутся."""
    me = boot.get("me") if isinstance(boot, dict) else None
    return isinstance(me, dict) and me.get("plan") == "premium"


# Защита от накруток по IP ---------------------------------------------------
#
# Новый аккаунт Telegram — это новая проба на TRIAL_DAYS, а приглашённый
# «друг» — +REF_DAYS пригласившему. С одного телефона можно наделать
# аккаунтов и жить бесплатно. Один IP у мобильного оператора делят тысячи
# людей, поэтому правило не «один IP — одна проба», а то, что отличает
# ферму от людей:
#   • проба — не больше TRIAL_PER_IP_DAY новых аккаунтов с одного IP за сутки;
#   • награда за друга — нет, если «друг» заходил с того же IP, что и
#     пригласивший, или что другой уже засчитанный друг этого человека.
# Сам адрес не храним: только необратимый отпечаток (HMAC с секретом из
# токена бота; у IPv6 — по сети /64, её фермы и перебирают). Отпечатки
# старше IP_KEEP_SEC удаляются.
TRIAL_PER_IP_DAY = 3
IP_KEEP_SEC = 90 * 86400
REF_IP_WINDOW_SEC = 30 * 86400
IP_SCHEMA = """
CREATE TABLE IF NOT EXISTS ip_seen (
    ip TEXT NOT NULL,
    chat_id TEXT NOT NULL,
    day TEXT NOT NULL,
    at INTEGER NOT NULL,
    PRIMARY KEY (ip, chat_id, day)
);
CREATE INDEX IF NOT EXISTS idx_ip_seen_chat ON ip_seen(chat_id, at);
CREATE TABLE IF NOT EXISTS trial_ip (
    ip TEXT NOT NULL,
    chat_id TEXT NOT NULL,
    at INTEGER NOT NULL,
    PRIMARY KEY (ip, chat_id)
);
CREATE INDEX IF NOT EXISTS idx_trial_ip_at ON trial_ip(ip, at);
"""
_IP_KEY = hashlib.sha256(("wt-ip:" + BOT_TOKEN).encode()).digest()
_ip_seen_mem: set[tuple] = set()
_ip_lock = threading.Lock()


def ip_tag(ip: str) -> str:
    """Отпечаток адреса. Пусто — адреса нет (тогда защита не срабатывает)."""
    ip = (ip or "").strip()
    if ip.lower().startswith("::ffff:") and "." in ip:
        ip = ip[7:]  # IPv4, записанный как IPv6
    if not ip or ip in ("127.0.0.1", "::1"):
        return ""
    if ":" in ip:
        # IPv6: сеть /64 — первые четыре группы.
        groups = ip.split("%")[0].split(":")
        if "" in groups:
            i = groups.index("")
            groups = groups[:i] + ["0"] * (8 - len(groups) + 1) + groups[i + 1:]
        ip = ":".join(g.lower().lstrip("0") or "0" for g in groups[:4]) + "::/64"
    return hmac.new(_IP_KEY, ip.encode(), hashlib.sha256).hexdigest()[:20]


def ip_note(chat: str, ip: str) -> None:
    """Запомнить, что человек заходил с этого адреса сегодня (раз в сутки)."""
    tag = ip_tag(ip)
    if not chat or not tag or is_service(chat):
        return
    day = time.strftime("%Y-%m-%d", time.gmtime())
    key = (tag, chat, day)
    with _ip_lock:
        if key in _ip_seen_mem:
            return
        if len(_ip_seen_mem) > 200_000:
            _ip_seen_mem.clear()
        _ip_seen_mem.add(key)
    con = open_db(DB, write=True)
    if not con:
        return
    try:
        con.executescript(IP_SCHEMA)
        con.execute("INSERT OR IGNORE INTO ip_seen(ip, chat_id, day, at) VALUES(?,?,?,?)", (tag, chat, day, now()))
        con.commit()
    except sqlite3.Error as e:
        sys.stderr.write(f"[api] ip note: {e}\n")
    finally:
        con.close()


def ip_prune(con: sqlite3.Connection) -> None:
    """Отпечатки старше IP_KEEP_SEC не нужны ни одной проверке."""
    try:
        cut = now() - IP_KEEP_SEC
        con.execute("DELETE FROM ip_seen WHERE at<?", (cut,))
        con.execute("DELETE FROM trial_ip WHERE at<?", (cut,))
        con.commit()
    except sqlite3.OperationalError:
        pass  # таблиц ещё нет


def _ips_of(con: sqlite3.Connection, chats: list[str], since: int) -> set[str]:
    if not chats:
        return set()
    try:
        marks = ",".join("?" * len(chats))
        return {r[0] for r in con.execute(f"SELECT DISTINCT ip FROM ip_seen WHERE at>=? AND chat_id IN ({marks})",
                                          (since, *chats))}
    except sqlite3.OperationalError:
        return set()


def ref_suspicious(con: sqlite3.Connection, inviter: str, invitee: str) -> bool:
    """Друг заходил с адреса пригласившего или другого уже засчитанного
    друга этого человека — похоже на аккаунты с одного телефона."""
    since = now() - REF_IP_WINDOW_SEC
    mine = _ips_of(con, [invitee], since)
    if not mine:
        return False
    if mine & _ips_of(con, [inviter], since):
        return True
    others = [r[0] for r in con.execute("SELECT invitee FROM referrals WHERE inviter=? AND rewarded>0 AND invitee!=?",
                                        (inviter, invitee))]
    return bool(mine & _ips_of(con, others, since))



# Бесплатная неделя премиума — при первом открытии мини-аппа. Раньше её
# выдавал бот по /start, и кто открывал только приложение, не получал ничего,
# а кто писал боту и в приложение не заходил — получал неделю впустую.
# Отметка «уже выдавалась» — та же таблица trial_granted, что вёл бот: второй
# раз неделю не дадут ни тем, кто получил её в боте, ни после удаления данных.
TRIAL_DAYS = 14


def grant_trial(chat: str, lang: str = "", ip: str = "") -> bool:
    """Выдать неделю, если человеку её ещё не давали. True — выдали сейчас.

    Всё одной транзакцией: отметка и продление либо вместе, либо никак. Два
    одновременных первых запроса не выдадут неделю дважды — INSERT OR IGNORE
    в trial_granted пропустит только один. Продление — как grantPremiumDays в
    premium.cpp: к действующей подписке дни прибавляются, а не заменяют её.
    С одного IP — не больше TRIAL_PER_IP_DAY проб за сутки (ферма аккаунтов);
    отказ ничего не помечает: с другого адреса или на другой день проба
    выдастся."""
    if not chat or is_service(chat):
        return False
    con = open_db(DB, write=True)
    if not con:
        return False
    try:
        if not (table_exists(con, "trial_granted") and table_exists(con, "users")):
            return False
        ucols = cols(con, "users")
        if not {"is_premium", "premium_expire"} <= ucols:
            return False
        tag = ip_tag(ip)
        if tag:
            con.executescript(IP_SCHEMA)
        con.isolation_level = None
        con.execute("BEGIN IMMEDIATE")
        try:
            t = now()
            if con.execute("SELECT 1 FROM trial_granted WHERE chat_id=?", (chat,)).fetchone():
                con.execute("ROLLBACK")
                return False
            if tag and con.execute("SELECT COUNT(*) FROM trial_ip WHERE ip=? AND at>?",
                                   (tag, t - 86400)).fetchone()[0] >= TRIAL_PER_IP_DAY:
                con.execute("ROLLBACK")
                sys.stderr.write(f"[api] trial: отказ {chat} — {TRIAL_PER_IP_DAY}+ проб с одного IP за сутки\n")
                track(chat, "abuse", "trial_ip")
                return False
            if con.execute("INSERT OR IGNORE INTO trial_granted(chat_id, granted_at) VALUES(?,?)",
                           (chat, t)).rowcount != 1:
                con.execute("ROLLBACK")
                return False
            if tag:
                con.execute("INSERT OR IGNORE INTO trial_ip(ip, chat_id, at) VALUES(?,?,?)", (tag, chat, t))
            code = (lang or "").strip().lower()[:2]
            con.execute("INSERT OR IGNORE INTO users(chat_id, language, threshold_nanos, created_at) VALUES(?,?,?,?)",
                        (chat, code if code in LANG_CODES else "en", 100000000000, t))
            has_start = "premium_start" in ucols
            row = con.execute(
                "SELECT is_premium, premium_expire" + (", premium_start" if has_start else "") +
                " FROM users WHERE chat_id=?", (chat,)).fetchone()
            expire = int(row["premium_expire"] or 0)
            active = bool(row["is_premium"]) and expire > t
            new_expire = (expire if active else t) + TRIAL_DAYS * 86400
            if has_start:
                start = int(row["premium_start"] or 0)
                new_start = start if active and start > 0 else t
                con.execute("UPDATE users SET is_premium=1, premium_start=?, premium_expire=? WHERE chat_id=?",
                            (new_start, new_expire, chat))
            else:
                con.execute("UPDATE users SET is_premium=1, premium_expire=? WHERE chat_id=?",
                            (new_expire, chat))
            con.execute("COMMIT")
            sys.stderr.write(f"[api] trial: {TRIAL_DAYS} days for {chat}\n")
            return True
        except sqlite3.Error:
            try:
                con.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
    except sqlite3.Error as e:
        sys.stderr.write(f"[api] trial {chat}: {e}\n")
        return False
    finally:
        con.close()


def wallet_limit(con: sqlite3.Connection, chat: str) -> int:
    """Лимит кошельков по подписке — как в premium.cpp."""
    if is_service(chat):
        return SERVICE_MAX_WALLETS
    return PREMIUM_MAX_WALLETS if is_premium(con, chat) else FREE_MAX_WALLETS


def read_capped(r, max_bytes: int = 0) -> bytes:
    """Тело ответа; max_bytes > 0 — не больше стольких байт: длиннее — ValueError
    (источник, отдавший гигабайт, не съест память сервера)."""
    if max_bytes <= 0:
        return r.read()
    raw = r.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ValueError(f"ответ длиннее {max_bytes} байт")
    return raw


def hl_post(payload: dict, timeout: float = 6.0, max_bytes: int = 0):
    """Запрос к Hyperliquid. Сначала — общий бюджет сервера
    (wt_hl_budget: автоторговля — в первую очередь, этому API — остаток):
    нельзя сейчас — None, как сбой сети (вызывающий берёт прошлый ответ)."""
    if not wt_hl_budget.take(payload):
        return None
    req = urllib.request.Request(
        HL_INFO,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(read_capped(r, max_bytes).decode())
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError):
        return None


# Свечи Hyperliquid для графика приложения (/klines-hl: nginx кэширует 4 с и
# отдаёт сюда): раньше nginx ходил в Hyperliquid сам — мимо общего бюджета
# сервера (автоторговля — в первую очередь). Теперь — только запрос свечей,
# поле за полем по образцу, и через бюджет (вес — по числу свечей).
_HL_KLINE_COIN = re.compile(r"(?:[a-z0-9]{1,12}:)?[A-Za-z0-9]{1,24}")
HL_KLINES_MAX_BYTES = 4 << 20


def klines_hl_body(body: dict) -> dict | None:
    """Тело запроса свечей Hyperliquid от графика — только известные поля и
    годные значения; иначе None."""
    req = body.get("req")
    if set(body) != {"type", "req"} or body.get("type") != "candleSnapshot" or not isinstance(req, dict) \
            or set(req) != {"coin", "interval", "startTime", "endTime"}:
        return None
    coin, iv, start, end = req["coin"], req["interval"], req["startTime"], req["endTime"]
    ok_int = all(isinstance(x, int) and not isinstance(x, bool) for x in (start, end))
    if not (isinstance(coin, str) and _HL_KLINE_COIN.fullmatch(coin) and iv in wt_hl_budget.CANDLE_MS and ok_int
            and 0 <= start < end <= int(time.time() * 1000) + 86_400_000):
        return None
    return {"type": "candleSnapshot", "req": {"coin": coin, "interval": iv, "startTime": start, "endTime": end}}


def klines_hl(body: dict) -> tuple[int, object]:
    """Свечи для графика: (код, ответ). Тело не то — 400; бюджет сервера занят
    (автоторговля — в первую очередь) или Hyperliquid не ответил — 503 (nginx
    его не кэширует; график возьмёт другой источник или повторит)."""
    clean = klines_hl_body(body)
    if clean is None:
        return 400, {"ok": False, "error": "bad_request"}
    got = hl_post(clean, timeout=15.0, max_bytes=HL_KLINES_MAX_BYTES)
    if not isinstance(got, list):
        return 503, {"ok": False, "error": "busy"}
    return 200, got


def spot_prices() -> dict[int, float]:
    """
    Индекс спотового токена Hyperliquid → цена в долларах.

    Нужна, потому что в spotClearinghouseState поле `total` — это КОЛИЧЕСТВО
    токенов, а не их стоимость. Складывать эти числа как доллары нельзя:
    кошелёк с 2 271 MAX (по $0,0000003) и 100 HREKT показывал «баланс»
    в тысячи долларов, а на живых кошельках счёт шёл на миллиарды.

    Берём только пары к USDC — цена в них и есть цена в долларах. Сам USDC
    считаем за единицу. Не ответил сервер — возвращаем пустую карту, и
    вызывающий не подставляет вместо цен количества.
    """
    now = time.monotonic()
    with _spot_px_lock:
        if _spot_px["map"] and now - _spot_px["t"] < SPOT_PX_TTL:
            return _spot_px["map"]
    raw = hl_post({"type": "spotMetaAndAssetCtxs"})
    if not isinstance(raw, list) or len(raw) < 2:
        return _spot_px["map"] if _spot_px["map"] else {}
    meta, ctxs = raw[0] or {}, raw[1] or []
    mid = {}
    for c in ctxs:
        if not isinstance(c, dict):
            continue
        try:
            v = float(c.get("midPx") or c.get("markPx") or 0)
        except (TypeError, ValueError):
            continue
        if v > 0:
            mid[c.get("coin")] = v
    out: dict[int, float] = {}
    for u in meta.get("universe") or []:
        pair = u.get("tokens") or []
        if len(pair) != 2 or pair[1] != 0:  # котировка не в USDC — не наша
            continue
        px = mid.get(u.get("name"))
        if px:
            out[pair[0]] = px
    out[0] = 1.0  # USDC
    if out:
        with _spot_px_lock:
            _spot_px["t"] = now
            _spot_px["map"] = out
    return out


# Перпы и спот одного кошелька — двумя запросами разом, а не по очереди:
# каждый ждёт до 6 с, и по очереди кошелёк отвечал до 12 с, а приложение
# ждёт 15 с при четырёх кошельках в работе — «клиент ушёл» про /api/wallet.
_HL_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="hlstate")


class HLDown(OSError):
    """Hyperliquid не ответил про кошелёк — это не «кошелёк пуст»."""


def hl_state(addr: str) -> dict:
    key = addr.lower()
    hit = _hl_cache.get(key)
    if hit and time.monotonic() - hit[0] < HL_TTL:
        return hit[1]
    perp_f = _HL_POOL.submit(hl_post, {"type": "clearinghouseState", "user": addr})
    spot_f = _HL_POOL.submit(hl_post, {"type": "spotClearinghouseState", "user": addr})
    perp, spot = perp_f.result(), spot_f.result()
    # Не ответил хоть один — ошибка, и в кэш не кладём. Раньше на его месте
    # был пустой словарь: кошелёк 20 секунд показывал ноль на балансе и ни
    # одной позиции, как будто он пуст, — неправда вместо «нет связи».
    if not isinstance(perp, dict) or not isinstance(spot, dict):
        raise HLDown(f"Hyperliquid не ответил: {'perp' if not isinstance(perp, dict) else 'spot'}")
    out = {"perp": perp, "spot": spot}
    # Прогрев идёт из нескольких потоков: словарь чистим под замком, иначе
    # обход на удаление спотыкается о чужую вставку.
    with _hl_lock:
        _hl_cache[key] = (time.monotonic(), out)
        cap_cache(_hl_cache, 4096)
    return out


def parse_positions(addr: str) -> tuple[list, dict, float]:
    st = hl_state(addr)
    perp = st.get("perp") or {}
    spot = st.get("spot") or {}
    ms = perp.get("marginSummary") or {}
    equity = {
        "total": float(ms.get("accountValue") or 0),
        "spot": 0.0,
        "perp": float(ms.get("accountValue") or 0),
        "hip3": 0.0,
        "vaults": 0.0,
    }
    # Количество токенов умножаем на цену. Нет цены — пропускаем позицию:
    # прошлая версия складывала сами количества, и спот выходил в миллиарды.
    px_map = spot_prices()
    for b in spot.get("balances") or []:
        try:
            qty = float(b.get("total") or 0)
        except (TypeError, ValueError):
            continue
        px = px_map.get(b.get("token"))
        if qty > 0 and px:
            equity["spot"] += qty * px
    equity["total"] = equity["spot"] + equity["perp"]
    pos = []
    for ap in perp.get("assetPositions") or []:
        p = ap.get("position") or ap
        try:
            szi = float(p.get("szi") or 0)
        except (TypeError, ValueError):
            continue
        if abs(szi) < 1e-12:
            continue
        lev = p.get("leverage") or {}
        try:
            lev_n = int(float(lev.get("value") or 1))
        except (TypeError, ValueError):
            lev_n = 1
        try:
            entry = float(p.get("entryPx") or 0)
            now_px = float(p.get("positionValue") or 0) / abs(szi) if szi else 0
            pnl = float(p.get("unrealizedPnl") or 0)
            margin = float(p.get("marginUsed") or 0)
            liq = float(p.get("liquidationPx") or 0) if p.get("liquidationPx") not in (None, "") else 0
            # cumFunding у Hyperliquid — сколько позиция заплатила: плюс —
            # заплатила, минус — получила (сверено с живыми позициями: лонг
            # при положительной ставке — плюс). Наружу — влияние на результат:
            # плюс — получила, минус — заплатила.
            fund = -float((p.get("cumFunding") or {}).get("sinceOpen") or 0)
        except (TypeError, ValueError, AttributeError):
            continue
        pos.append(
            {
                "sym": str(p.get("coin") or "?").upper(),
                "long": szi > 0,
                "lev": max(1, lev_n),
                "size": abs(szi) * now_px if now_px else abs(szi),
                "entry": entry,
                "now": now_px or entry,
                "margin": margin,
                "liq": liq,
                "pnl": pnl,
                "pct": (pnl / margin * 100.0) if margin else 0.0,
                "funding": fund if math.isfinite(fund) else 0.0,
                "held": "",
                "isolated": str(lev.get("type") or "") == "isolated",
                "hist": [],
            }
        )
    d1 = 0.0
    try:
        d1 = float((perp.get("marginSummary") or {}).get("totalNtlPos") or 0)
        if equity["total"]:
            d1 = 0.0
    except (TypeError, ValueError):
        d1 = 0.0
    return pos, equity, d1


def symbol_of(cur: sqlite3.Connection, token: str) -> str:
    token = token or ""
    hit = _sym_cache.get(token)
    if hit is not None:
        return hit
    if token.startswith("0x") and len(token) >= 8:
        if table_exists(cur, "token_cache"):
            # address=?, а не lower(address)=?: с lower() первичный ключ не
            # работает. Бот пишет адреса строчными (токены — через toLower).
            row = cur.execute(
                "SELECT symbol FROM token_cache WHERE address=?", (token.lower(),)
            ).fetchone()
            if row and row[0]:
                s = str(row[0]).upper().strip()
                if s and s != "UNKNOWN":
                    _sym_cache[token] = s
                    return s
        _sym_cache[token] = ""
        return ""
    _sym_cache[token] = (token.upper()[:12] or "")
    cap_cache(_sym_cache, 8192)
    return _sym_cache[token]


def ts_sec(ts) -> int:
    try:
        v = int(ts or 0)
    except (TypeError, ValueError):
        return 0
    if v > 10_000_000_000:
        return v // 1000
    return v


MAX_SPOT_USD_NANOS = 10_000_000_000_000_000
# Сколько монет уходит в общую выгрузку. Остальные достаются поиском.
FLOW_ROWS = 40
# Нижняя граница — та же, что в saveTrade бота: $50.
MIN_TRADE_USD_NANOS = 50_000_000_000
HL_MIN_CLOSED = 5
HL_MAX_CLOSED_30D = 200
DIR_OPEN_LONG, DIR_OPEN_SHORT = 1, 2
# Коды направления те же, что проставляет бот в hyperliquid_core.cpp.
# Переворот (5) закрывает одну сторону и тут же открывает другую, а какую
# именно — из кода не видно: «Long > Short» и «Short > Long» оба пишутся
# пятёркой.
DIR_CLOSE_LONG, DIR_CLOSE_SHORT, DIR_FLIP = 3, 4, 5
DIR_LIQ_LONG, DIR_LIQ_SHORT, DIR_LIQ_OTHER = 6, 7, 8


FLOW_BUCKETS = 12
# От скольких сделок корзины меряются от первой сделки токена, а не от начала
# окна. Ниже порога интереснее не форма накопления (её там нет), а момент:
# когда именно внутри окна это произошло.
FLOW_DENSE = 3


# Линии монет: ключ — длина окна и адрес. Страницу листают туда-сюда, и
# пересчитывать одни и те же сорок линий на каждый шаг незачем.
_FLOW_SP: dict[tuple[int, str], tuple[float, list[float]]] = {}
_flow_sp_lock = threading.Lock()


def flow_series(cur: sqlite3.Connection, tokens: list[str], since: int,
                sec: int, buckets: int = FLOW_BUCKETS) -> dict[str, list[float]]:
    """Накопленный поток денег по каждому токену внутри окна.

    Именно накопленный, а не поокошный: линия тогда заканчивается ровно там,
    где стоит итоговое число, и её направление уже не может ему противоречить.

    У монеты с тремя и более сделками корзины считаются от её первой сделки, а
    не от начала окна. Иначе у монеты, по которой за месяц прошло три сделки за
    один день, одиннадцать корзин из двенадцати были нулевыми, и все такие
    линии выглядели одинаково: полка, ступенька, полка.

    А вот при одной-двух сделках формы накопления нет в принципе, и растягивать
    её от первой сделки незачем — получится ровная полка. Такие корзины меряем
    по всему окну: ступенька встаёт туда, когда сделка на самом деле прошла, и
    линия сообщает хотя бы это.

    Линия начинается с нуля: первая точка — пустой баланс до первой сделки.
    Без неё монета с единственной сделкой рисовалась горизонтальной чертой на
    итоговом значении, будто ничего и не происходило.
    """
    if not tokens:
        return {}

    out: dict[str, list[float]] = {}
    fresh = time.monotonic()
    with _flow_sp_lock:
        for tok in tokens:
            hit = _FLOW_SP.get((sec, tok))
            if hit and fresh - hit[0] < FLOW_ROWS_TTL:
                out[tok] = hit[1]
    tokens = [t for t in tokens if t not in out]
    if not tokens:
        return out

    marks = ",".join("?" * len(tokens))
    try:
        rows = cur.execute(
            f"SELECT t.token, t.timestamp ts, "
            f"CASE WHEN t.is_buy=1 THEN t.usd_nanos ELSE -t.usd_nanos END net "
            f"FROM trades t WHERE t.timestamp >= ? AND t.usd_nanos BETWEEN ? AND ? "
            f"AND t.token IN ({marks}) ORDER BY t.token, t.timestamp",
            (since, MIN_TRADE_USD_NANOS, MAX_SPOT_USD_NANOS, *tokens),
        ).fetchall()
    except sqlite3.Error as e:
        sys.stderr.write(f"[api] flow series: {e}\n")
        return out

    per: dict[str, list[tuple[int, float]]] = {}
    for r in rows:
        per.setdefault(r["token"] or "", []).append((int(r["ts"] or 0), usd(r["net"])))

    end = now()
    for tok, pts in per.items():
        if not pts:
            continue
        start = pts[0][0] if len(pts) >= FLOW_DENSE else max(0, since)
        if start <= 0 or start >= end:
            start = pts[0][0]
        width = max(1, end - start)
        step = max(1, width // buckets)
        arr = [0.0] * buckets
        for ts, v in pts:
            i = min(buckets - 1, max(0, (ts - start) // step))
            arr[i] += v
        acc, run = [0.0], 0.0
        for v in arr:
            run += v
            acc.append(round(run, 2))
        out[tok] = acc
    with _flow_sp_lock:
        stamp = time.monotonic()
        for tok in tokens:
            _FLOW_SP[(sec, tok)] = (stamp, out.get(tok) or [])
        cap_cache(_FLOW_SP, 8192)
    return out


PX_FLOOR = {
    "BTC": 5_000.0,
    "ETH": 200.0,
    "SOL": 10.0,
    "BNB": 100.0,
    "XRP": 0.2,
    "HYPE": 1.0,
}


def _px_ok(sym: str, px: float) -> bool:
    try:
        v = float(px or 0)
    except (TypeError, ValueError):
        return False
    if v <= 0:
        return False
    floor = PX_FLOOR.get((sym or "").upper())
    if floor is None:
        return True
    return v >= floor


def _looks_spark(vals: list) -> bool:
    if not vals or len(vals) < 2:
        return False
    try:
        xs = [float(v) for v in vals]
    except (TypeError, ValueError):
        return False
    return min(xs) >= 0 and max(xs) <= 130


def _as_spark(vals: list, last: float) -> list[float]:
    if not vals:
        return []
    try:
        px = float(last or 0) or float(vals[-1] or 0)
    except (TypeError, ValueError):
        return []
    if px <= 0:
        return []
    if _looks_spark(vals) and px > 200:
        return [max(0.0, min(130.0, float(v))) for v in vals]
    out: list[float] = []
    for v in vals:
        try:
            p = float(v)
        except (TypeError, ValueError):
            continue
        if p <= 0:
            continue
        out.append(round(max(0.0, min(140.0, (p / px - 0.9) * 220.0)), 3))
    return out


def _down(vals: list[float], n: int) -> list[float]:
    if not vals:
        return []
    if len(vals) <= n:
        return vals
    last = n - 1
    return [vals[int(round(i * (len(vals) - 1) / last))] for i in range(n)]


def _chg_at(pts: list[tuple[int, float]], hours: int) -> float:
    if len(pts) < 2:
        return 0.0
    last_t, last_p = pts[-1]
    if last_p <= 0:
        return 0.0
    want = last_t - hours * 3600
    prev = pts[0][1]
    for t, p in pts:
        if t <= want:
            prev = p
        else:
            break
    if prev <= 0:
        return 0.0
    return round(100.0 * (last_p - prev) / prev, 2)


def _ensure_addr_map(cur: sqlite3.Connection) -> None:
    if _addr_by_sym or not table_exists(cur, "token_cache"):
        return
    try:
        rows = cur.execute("SELECT address, symbol FROM token_cache").fetchall()
    except sqlite3.Error:
        return
    for r in rows:
        s = str(r["symbol"] or "").upper().strip()
        a = str(r["address"] or "").lower()
        if s and s != "UNKNOWN" and a.startswith("0x") and len(a) >= 40:
            _addr_by_sym.setdefault(s, a)


def addr_of_sym(cur: sqlite3.Connection, sym: str, token: str = "") -> str:
    tok = (token or "").lower()
    if tok.startswith("0x") and len(tok) >= 40:
        return tok
    _ensure_addr_map(cur)
    return _addr_by_sym.get((sym or "").upper(), "")


def token_series(cur: sqlite3.Connection, addr: str, days: int = 90) -> list[list]:
    """
    Почасовые цены токена за три месяца — из той же таблицы, что кормит
    карточку монеты. Бот пишет по точке в час и держит их девяносто дней,
    так что из них собираются настоящие свечи: четырёхчасовые, дневные,
    недельные. Часовых свечей отсюда не бывает — точка в час это одна цена,
    у такой «свечи» нет ни тела, ни теней.
    """
    if not addr or not table_exists(cur, "token_price_history"):
        return []
    try:
        rows = cur.execute(
            "SELECT ts, price_nanos FROM token_price_history "
            "WHERE address=? AND ts>=? AND price_nanos>0 ORDER BY ts",
            (addr, now() - days * 86400),
        ).fetchall()
    except sqlite3.Error:
        return []
    return [[int(r["ts"]), usd(r["price_nanos"])] for r in rows if r["price_nanos"]]


def hist_spot(cur: sqlite3.Connection, addr: str) -> list[tuple[int, float]]:
    if not addr or not table_exists(cur, "token_price_history"):
        return []
    hit = _px_hist.get(addr)
    if hit and time.monotonic() - hit[0] < 30:
        return hit[1]
    since = now() - 30 * 86400
    try:
        rows = cur.execute(
            "SELECT ts, price_nanos FROM token_price_history "
            "WHERE address=? AND ts>=? AND price_nanos>0 ORDER BY ts",
            (addr, since),
        ).fetchall()
    except sqlite3.Error:
        rows = []
    pts = [(int(r["ts"]), usd(r["price_nanos"])) for r in rows if r["price_nanos"]]
    pts = [(t, p) for t, p in pts if p > 0]
    _px_hist[addr] = (time.monotonic(), pts)
    return pts


def hl_mids() -> dict[str, float]:
    hit = _hl_cache.get("_mids")
    if hit and time.monotonic() - hit[0] < 20:
        return hit[1]
    raw = hl_post({"type": "allMids"}, timeout=3.0) or {}
    out: dict[str, float] = {}
    if isinstance(raw, dict):
        for k, v in raw.items():
            try:
                out[str(k).upper()] = float(v)
            except (TypeError, ValueError):
                pass
    _hl_cache["_mids"] = (time.monotonic(), out)
    return out


def hist_perp(coin: str) -> list[tuple[int, float]]:
    key = (coin or "").upper()
    if not key:
        return []
    alias = HL_COIN.get(key, key)
    hit = _hl_candles.get(alias)
    if hit and time.monotonic() - hit[0] < 90:
        return hit[1]
    start = int((time.time() - 30 * 86400) * 1000)
    raw = hl_post(
        {
            "type": "candleSnapshot",
            "req": {"coin": alias, "interval": "1h", "startTime": start, "endTime": int(time.time() * 1000)},
        },
        timeout=3.0,
    )
    pts: list[tuple[int, float]] = []
    if isinstance(raw, list):
        for c in raw:
            if not isinstance(c, dict):
                continue
            try:
                px = float(c.get("c") or 0)
                ts = int(c.get("t") or 0)
            except (TypeError, ValueError):
                continue
            if px <= 0:
                continue
            if ts > 10_000_000_000:
                ts //= 1000
            pts.append((ts, px))
    pts.sort()
    _hl_candles[alias] = (time.monotonic(), pts)
    return pts


def _slices(pts: list[tuple[int, float]]) -> dict:
    if not pts:
        return {}
    tnow = pts[-1][0]
    def window(hours, n):
        cut = tnow - hours * 3600
        vals = [p for t, p in pts if t >= cut]
        if len(vals) < 2:
            vals = [p for _, p in pts[-max(2, n):]]
        return _down(vals, n)
    last = pts[-1][1]
    chg = _chg_at(pts, 24)
    return {
        "price": last,
        "chg": chg,
        "hists": {
            "1h": window(12, 12),
            "24h": window(24, 24),
            "7d": window(168, 28),
            "30d": window(720, 30),
        },
        "spark": window(24, 12),
        "c1": _chg_at(pts, 1),
        "c6": _chg_at(pts, 6),
        "c24": chg,
    }


def _sparkify(sl: dict, sym: str) -> dict:
    px = float(sl.get("price") or 0)
    if px <= 0:
        return sl
    hists = sl.get("hists") or {}
    out_h = {}
    for k, vals in hists.items():
        if not vals:
            out_h[k] = []
        elif _looks_spark(vals) and _px_ok(sym, px):
            out_h[k] = [float(v) for v in vals]
        else:
            out_h[k] = _as_spark(vals, px)
    sl["hists"] = out_h
    sp = sl.get("spark") or []
    if sp and not (_looks_spark(sp) and _px_ok(sym, px)):
        sl["spark"] = _as_spark(sp, px)
    return sl


def price_pack(cur: sqlite3.Connection, sym: str, token: str = "", http: bool = False) -> dict:
    key = (sym or "").upper()
    addr = addr_of_sym(cur, sym, token)
    pts = hist_spot(cur, addr) if addr else []
    last = pts[-1][1] if pts else 0.0
    want_perp = (
        http
        or key in PX_FLOOR
        or len(pts) < 3
        or not _px_ok(key, last)
        or _looks_spark([p for _, p in pts])
    )
    if want_perp:
        extra = hist_perp(sym)
        if extra and (not _px_ok(key, last) or len(extra) >= max(3, len(pts))):
            pts = extra
    sl = _slices(pts)
    mids = hl_mids()
    mid = mids.get(key, 0.0)
    if mid > 0 and (not sl or not _px_ok(key, sl.get("price") or 0)):
        if sl:
            sl["price"] = mid
        else:
            # Истории нет — живая цена есть, а изменения неизвестны. Ноль
            # здесь был бы враньём: на экране он читается как «цена не
            # двигалась», и рядом с графиком, где за сутки восемь процентов,
            # это видно сразу. None доедет до приложения как прочерк.
            sl = {"price": mid, "chg": None, "hists": {}, "spark": [],
                  "c1": None, "c6": None, "c24": None}
    if not sl:
        return {}
    sl = _sparkify(sl, key)
    sl["addr"] = addr
    sl["icon"] = coin_icon(sym, addr)
    sl["real"] = True
    return sl


ALERT_KEEP_SEC = 2 * 86400
ALERT_HISTORY_MAX = 200


def alert_text(msg: str) -> str:
    """Текст алерта как он пришёл бы в чат, без разметки Telegram.

    Строки сохраняются: алерт бота — это несколько строк (кто, что, сколько,
    ссылка), и сплющенный в одну он не читается.
    """
    t = re.sub(r"<br\s*/?>", "\n", msg or "", flags=re.I)
    t = re.sub(r"<[^>]+>", "", t)
    t = html.unescape(t)
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in t.split("\n")]
    out: list[str] = []
    for ln in lines:
        if ln or (out and out[-1]):
            out.append(ln)
    return "\n".join(out).strip()


# Действия алерта, которые для ленты — «вниз»: продажа, вывод на биржу,
# закрытие лонга и открытие шорта, ликвидация.
ALERT_DOWN = {"sell", "out", "hl_close_long", "hl_partial_long", "hl_open_short", "hl_add_short",
              "hl_liq_long", "hl_liquidated"}


def alert_card(raw: str | None) -> dict | None:
    """Поля алерта из alerts.data. Битое или пустое — None, тогда приложение
    покажет текст как раньше."""
    if not raw:
        return None
    try:
        card = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(card, dict) or card.get("k") not in ("bsc", "btc", "hl"):
        return None
    return card


def alert_prefs(con: sqlite3.Connection, chat: str) -> tuple[bool, int]:
    """Куда слать алерты и когда человек последний раз открыл историю.

    Колонки заводит бот; если он ещё старый — по умолчанию «в Telegram» и
    «ничего не видел»."""
    cset = cols(con, "users") if table_exists(con, "users") else set()
    if "alert_tg" not in cset:
        return True, 0
    row = con.execute(
        "SELECT alert_tg, alerts_seen_at FROM users WHERE chat_id=?", (chat,)
    ).fetchone()
    if not row:
        return True, 0
    return bool(int(row["alert_tg"] if row["alert_tg"] is not None else 1)), int(row["alerts_seen_at"] or 0)


def ensure_alert_cols(con: sqlite3.Connection) -> None:
    """Те же колонки, что заводит бот (main.cpp): API может обновиться раньше."""
    cset = cols(con, "users")
    for name, ddl in (("alert_tg", "INTEGER NOT NULL DEFAULT 1"),
                      ("alerts_seen_at", "INTEGER NOT NULL DEFAULT 0")):
        if name not in cset:
            try:
                con.execute(f"ALTER TABLE users ADD COLUMN {name} {ddl}")
            except sqlite3.OperationalError:
                pass  # бот успел первым


def unread_alerts(con: sqlite3.Connection, chat: str, seen_at: int) -> int:
    if not (table_exists(con, "alerts") and table_exists(con, "deliveries")):
        return 0
    row = con.execute(
        "SELECT COUNT(*) FROM alerts a JOIN deliveries d ON d.alert_id=a.id "
        "WHERE d.chat_id=? AND a.created_at>? AND a.created_at>=?",
        (chat, seen_at, now() - ALERT_KEEP_SEC),
    ).fetchone()
    return int(row[0] or 0)


def parse_alert(msg: str, ts: int, name: str = "") -> dict:
    text = re.sub(r"<[^>]+>", " ", msg or "")
    text = re.sub(r"\s+", " ", text).strip()
    side = "LONG"
    if re.search(r"short|шорт|прода", text, re.I):
        side = "SHORT"
    elif re.search(r"long|лонг|куп", text, re.I):
        side = "LONG"
    skip = {"USD", "USDT", "USDC", "BSC", "HL", "PNL", "ROI", "WALLET", "ALERT"}
    sym = "—"
    for m in COIN_RE.findall(text.upper()):
        if m not in skip:
            sym = m
            break
    notional = 0.0
    m = re.search(r"\$[\s]?([0-9][0-9.,]*)[kKmMб]?", text)
    if m:
        raw = m.group(1).replace(",", "")
        try:
            notional = float(raw)
            if "m" in (m.group(0) or "").lower() or "м" in m.group(0).lower():
                notional *= 1_000_000
            elif "k" in (m.group(0) or "").lower() or "к" in m.group(0).lower():
                notional *= 1_000
        except ValueError:
            notional = 0.0
    return {
        "name": name or short_addr(""),
        "side": side,
        "sym": sym,
        "notional": notional,
        "account": 0,
        "margin": 0,
        "roi": 0,
        "t": ago(ts),
        "raw": text[:240],
    }


def load_me(cur: sqlite3.Connection, chat: str) -> dict:
    plan, thr, lang, prem_until = "free", 10000.0, "ru", 0
    if table_exists(cur, "users"):
        cset = cols(cur, "users")
        fields = ["threshold_nanos", "language"]
        if "is_premium" in cset:
            fields += ["is_premium", "premium_expire"]
        row = cur.execute(
            f"SELECT {', '.join(fields)} FROM users WHERE chat_id=?", (chat,)
        ).fetchone()
        if row:
            thr = max(50.0, usd(row["threshold_nanos"]))
            lang = row["language"] or "ru"
            if "is_premium" in cset and row["is_premium"] and int(row["premium_expire"] or 0) > now():
                plan = "premium"
                prem_until = int(row["premium_expire"]) * 1000
    alert_tg, seen_at = alert_prefs(cur, chat)
    unread = unread_alerts(cur, chat, seen_at)
    service = is_service(chat)
    if service:
        # Сервисному Премиума не бывает, даже если в базе осталась отметка.
        plan, prem_until = "free", 0
    alerts_today = alerts_30 = 0
    if table_exists(cur, "deliveries") and table_exists(cur, "alerts"):
        alerts_today = cur.execute(
            "SELECT COUNT(*) FROM deliveries d JOIN alerts a ON a.id=d.alert_id "
            "WHERE d.chat_id=? AND a.created_at>=?",
            (chat, now() - 86400),
        ).fetchone()[0]
        alerts_30 = cur.execute(
            "SELECT COUNT(*) FROM deliveries d JOIN alerts a ON a.id=d.alert_id "
            "WHERE d.chat_id=? AND a.created_at>=?",
            (chat, now() - 30 * 86400),
        ).fetchone()[0]
    # Пробная неделя: премиум есть, а платежей нет. Приложение показывает,
    # сколько дней осталось и что будет после, — заранее, а не в последний час.
    trial = False
    if plan == "premium" and not service and table_exists(cur, "trial_granted") and \
            cur.execute("SELECT 1 FROM trial_granted WHERE chat_id=?", (chat,)).fetchone():
        paid = table_exists(cur, "premium_payments") and cur.execute(
            "SELECT 1 FROM premium_payments WHERE chat_id=? LIMIT 1", (chat,)).fetchone()
        paid = paid or (table_exists(cur, "ton_invoices") and cur.execute(
            "SELECT 1 FROM ton_invoices WHERE chat_id=? AND status='paid' LIMIT 1", (chat,)).fetchone())
        trial = not paid
    return {
        # Владелец — закрытая вкладка «Автоторговля». Остальным поля нет
        # вовсе: о вкладке из ответа не узнать.
        **({"owner": True} if is_owner(chat) else {}),
        "plan": plan,
        "limit": SERVICE_MAX_WALLETS if service else (PREMIUM_MAX_WALLETS if plan == "premium" else FREE_MAX_WALLETS),
        "service": service,
        "trial": trial,
        "alertTg": alert_tg,
        "unread": unread,
        "threshold": thr,
        "lang": lang,
        "alertsToday": int(alerts_today or 0),
        "alerts30d": int(alerts_30 or 0),
        "premUntil": prem_until,
        "updatedKey": "justNow",
    }


ZERO_EQUITY = {"total": 0.0, "spot": 0.0, "perp": 0.0, "hip3": 0.0, "vaults": 0.0}


def spot_open(cur: sqlite3.Connection, addr: str, dust: float = 50.0) -> list[dict]:
    """
    Покупки на BSC, ещё не проданные полностью.

    Учёт тот же, что в ranking.cpp: покупка добавляет количество и стоимость,
    продажа списывает их пропорционально. Осталось количество — значит токен
    у кошелька на руках, и это ровно то, о чём приходил алерт.

    Количество в базе лежит в атомах токена, а сколько у него знаков после
    запятой — не записано. Поэтому цены считаем на атом и переводим в
    привычные множителем 10^n: показатель берётся из отношения цены в
    истории к цене последней сделки и округляется до целой степени десяти —
    знаков после запятой не бывает дробное число, и округление снимает
    разницу между моментами замера.
    """
    if not table_exists(cur, "trades"):
        return []
    try:
        rows = cur.execute(
            "SELECT token, is_buy, usd_nanos, token_amount, timestamp FROM trades "
            "WHERE wallet=? ORDER BY token, timestamp, id",
            (addr,),
        ).fetchall()
    except sqlite3.Error as e:
        sys.stderr.write(f"[api] spot_open: {e}\n")
        return []

    held: dict[str, dict] = {}
    for r in rows:
        tok = r["token"] or ""
        try:
            amt = int(str(r["token_amount"] or "0").strip())
        except (TypeError, ValueError):
            continue
        if amt <= 0 or not tok:
            continue
        usd_n = int(r["usd_nanos"] or 0)
        h = held.setdefault(
            tok, {"qty": 0, "cost": 0, "first": 0, "last": 0, "buys": 0, "partial": False}
        )
        if r["is_buy"]:
            h["qty"] += amt
            h["cost"] += usd_n
            h["buys"] += 1
            h["first"] = h["first"] or int(r["timestamp"] or 0)
            h["last"] = int(r["timestamp"] or 0)
        else:
            # Продали больше, чем мы видели купленным, — значит часть монет
            # пришла раньше, чем кошелёк попал под наблюдение. Сделки живут
            # год, и до этого о кошельке мы не знали ничего. Дописать чужое
            # прошлое неоткуда, но сам факт виден, и о нём надо сказать.
            if amt > h["qty"]:
                h["partial"] = True
            take = min(amt, h["qty"])
            if take > 0:
                h["cost"] -= h["cost"] * take // h["qty"]
                h["qty"] -= take

    out = []
    for tok, h in held.items():
        if h["qty"] <= 0 or h["cost"] <= 0:
            continue
        pts = hist_spot(cur, tok)
        price = pts[-1][1] if pts else 0.0
        if price <= 0:
            continue
        dec = token_decimals(cur, tok)
        if dec:
            scale = 10 ** dec
        else:
            # Знаков в базе нет — восстанавливаем по данным: во сколько раз
            # привычная цена больше цены за атом. Их целое число, поэтому
            # округляем до степени десяти; это снимает и разницу во времени
            # замеров, и шум медианы.
            px_atom = token_px_atom(cur, tok)
            if px_atom <= 0:
                continue
            scale = 10 ** round(math.log10(price / px_atom))
        if not 1 <= scale <= 10 ** 30:
            continue
        qty = h["qty"] / scale                    # штуки, а не атомы
        if qty <= 0:
            continue
        cost = usd(h["cost"])
        value = qty * price
        # Смотрим на остаток, а не на вложенное: хвост в пару долларов от
        # распроданной позиции держат не нарочно, и списку он только мешает.
        if value < dust:
            continue
        pct = (value - cost) / cost * 100.0 if cost else 0.0
        # Заслон от мусора в базе: рост в сто раз бывает, в сто тысяч — нет.
        # Лучше не показать строку, чем написать «+222 000 000 000 000 %».
        if not -100.0 <= pct <= 100_000.0:
            sys.stderr.write(f"[api] spot {tok[:12]}: странная доходность {pct:.0f}%, пропуск\n")
            continue
        out.append({
            "token": tok,
            "sym": symbol_of(cur, tok) or short_addr(tok),
            "icon": coin_icon(symbol_of(cur, tok), tok),
            "cost": cost,
            "value": value,
            "pnl": value - cost,
            "pct": pct,
            "entry": cost / qty,
            "price": price,
            "buys": h["buys"],
            "partial": h["partial"],
            "since": h["first"],
        })
    out.sort(key=lambda x: -x["value"])
    return out[:20]


def token_decimals(cur: sqlite3.Connection, token: str) -> int:
    """Знаки после запятой из token_cache — их туда пишет бот при разборе
    токена. Есть настоящее значение — незачем его угадывать."""
    if not table_exists(cur, "token_cache"):
        return 0
    if "decimals" not in cols(cur, "token_cache"):
        return 0
    try:
        # По первичному ключу, как в symbol_of: адреса у бота строчные.
        r = cur.execute(
            "SELECT decimals FROM token_cache WHERE address=?", (token.lower(),)
        ).fetchone()
    except sqlite3.Error:
        return 0
    d = int((r["decimals"] if r else 0) or 0)
    return d if 0 < d <= 30 else 0


def token_px_atom(cur: sqlite3.Connection, token: str, n: int = 25) -> float:
    """
    Цена токена за один атом — медиана по последним сделкам.

    По одной последней сделке считать нельзя: одна строка с крошечным
    количеством задирала цену на девять порядков, и покупка на $923
    показывалась как два триллиона долларов прибыли. Медиана двух десятков
    сделок к такой строке равнодушна.
    """
    try:
        rows = cur.execute(
            "SELECT usd_nanos, token_amount FROM trades WHERE token=? AND usd_nanos>0 "
            "ORDER BY timestamp DESC, id DESC LIMIT ?",
            (token, n),
        ).fetchall()
    except sqlite3.Error:
        return 0.0
    px = []
    for r in rows:
        try:
            amt = int(str(r["token_amount"] or "0").strip())
        except (TypeError, ValueError):
            continue
        if amt > 0:
            px.append(usd(r["usd_nanos"]) / amt)
    if not px:
        return 0.0
    px.sort()
    return px[len(px) // 2]


def hl_account(addr: str) -> dict:
    """Счёт кошелька на Hyperliquid — из того же ответа clearinghouseState,
    что и позиции (hl_state: память, без нового запроса): маржа в работе,
    свободно для вывода, объём позиций, поддерживающая маржа."""
    perp = (hl_state(addr).get("perp") or {})
    ms = perp.get("marginSummary") or {}

    def f(v: object) -> float:
        try:
            x = float(v or 0)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return 0.0
        return x if math.isfinite(x) else 0.0

    return {"equity": f(ms.get("accountValue")), "margin": f(ms.get("totalMarginUsed")),
            "free": f(perp.get("withdrawable")), "ntl": f(ms.get("totalNtlPos")),
            "maint": f(perp.get("crossMaintenanceMarginUsed"))}


# Результат закрытых сделок кошелька — за эти окна (дней) и не больше
# PERF_ROWS закрытий в окне: у самых активных роботов их десятки тысяч, а
# графику и итогам хватает и этого (последние — самые важные).
PERF_DAYS = (7, 30)
PERF_ROWS = 20_000


def wallet_perf(hl: sqlite3.Connection | None, addr: str, t: int | None = None) -> dict:
    """Результат закрытых сделок кошелька на Hyperliquid — из нашей базы
    (hl_fills), без единого запроса к Hyperliquid.

    Те же правила, что у доски рейтинга (load_perp_rank), чтобы цифры
    сходились: закрытие — perp_close_sql, прибыль — closed_pnl минус
    комиссия, выигрыш — закрытие с closed_pnl > 0. По каждому окну: итог,
    сделки, винрейт, профит-фактор, средний выигрыш и проигрыш, лучшая и
    худшая, наибольшая просадка накопленного результата и сама кривая по
    дням (для графика). В базе нет сделок — пустой словарь.
    """
    key = (addr or "").strip().lower()
    if not hl or not ADDR_RE.match(key) or not table_exists(hl, "hl_fills"):
        return {}
    cset = cols(hl, "hl_fills")
    if "closed_pnl_nanos" not in cset:
        return {}
    fee = "COALESCE(fee_nanos,0)" if "fee_nanos" in cset else "0"
    t = int(t if t is not None else now())
    since_ms = (t - max(PERF_DAYS) * 86400) * 1000
    try:
        rows = hl.execute(
            # wallet=? и ts — индекс (wallet, ts); последние PERF_ROWS.
            f"SELECT ts, closed_pnl_nanos p, {fee} f FROM hl_fills "
            f"WHERE wallet=? AND ts>=? AND {perp_close_sql(cset)} ORDER BY ts DESC LIMIT ?",
            (key, since_ms, PERF_ROWS),
        ).fetchall()
    except sqlite3.Error as e:
        sys.stderr.write(f"[api] perf {key[:10]}: {e}\n")
        return {}
    return perf_windows(sorted((int(r[0] or 0) // 1000, usd(r[1]) - usd(r[2])) for r in rows), t)


def perf_windows(events: list[tuple[int, float]], t: int) -> dict:
    """Итоги закрытых сделок по окнам PERF_DAYS — общие для Hyperliquid
    (wallet_perf), BSC (spot_perf) и одинаковые на экране: итог, сделки,
    винрейт, профит-фактор, средний выигрыш и проигрыш, лучшая и худшая,
    наибольшая просадка накопленного результата и кривая по дням
    `[конец дня, накоплено]`, первая точка — ноль в начале окна.

    events — (время в секундах, результат сделки) по возрастанию времени.
    В окне нет сделок — окна нет."""
    out: dict = {}
    for days in PERF_DAYS:
        day0 = t - days * 86400
        part = [(ts, n) for ts, n in events if ts >= day0]
        if not part:
            continue
        nets = [n for _, n in part]
        wins = sum(1 for n in nets if n > 0)
        gain = sum(n for n in nets if n > 0)
        loss = -sum(n for n in nets if n < 0)
        cum, peak, dd, by_day = 0.0, 0.0, 0.0, {}
        for ts, n in part:
            cum += n
            peak = max(peak, cum)
            dd = max(dd, peak - cum)
            by_day[min(days - 1, max(0, (ts - day0) // 86400))] = cum
        pts, last = [[day0, 0.0]], 0.0
        for d in range(days):
            last = by_day.get(d, last)
            pts.append([day0 + (d + 1) * 86400, round(last, 2)])
        out[str(days)] = {
            "pnl": round(cum, 2), "trades": len(part), "wins": wins,
            "win": round(100.0 * wins / len(part), 1),
            "pf": round(gain / loss, 2) if loss > 0 else None,
            "avg_w": round(gain / max(1, wins), 2),
            "avg_l": round(-loss / max(1, sum(1 for n in nets if n < 0)), 2),
            "best": round(max(nets), 2), "worst": round(min(nets), 2),
            "dd": round(dd, 2), "pts": pts,
        }
    return out


def wallet_live(cur: sqlite3.Connection, chat: str, addr: str,
                hl: sqlite3.Connection | None = None) -> dict:
    """
    Позиции и остаток одного кошелька — живьём из Hyperliquid.

    Отдаём только свой: адрес сверяется со списком пользователя, иначе по
    чужому адресу можно было бы смотреть чей угодно счёт.

    Счёт (acct) — из того же ответа Hyperliquid, что и позиции; результат
    закрытых сделок (perf) — из нашей базы. Новых запросов к Hyperliquid
    это не добавляет.
    """
    key = (addr or "").strip().lower()
    if not re.fullmatch(r"0x[0-9a-f]{40}", key):
        return {"ok": False, "error": "bad_addr"}
    if not table_exists(cur, "user_whales"):
        return {"ok": False, "error": "not_found"}
    own = cur.execute(
        "SELECT 1 FROM user_whales uw JOIN whale_addresses wa ON wa.id=uw.whale_id "
        "WHERE uw.user_id=? AND lower(wa.address)=?",
        (chat, key),
    ).fetchone()
    if not own:
        return {"ok": False, "error": "not_found"}
    try:
        pos, equity, _ = parse_positions(key)
    except Exception as e:
        sys.stderr.write(f"[api] wallet {key[:10]}: {e}\n")
        return {"ok": False, "error": "upstream"}
    stats = wallet_stats(cur, key)
    bal = equity.get("total") or stats["bal"] or 0
    try:
        acct = hl_account(key)
    except Exception:  # noqa: BLE001 — счёт не разобрался: экран без него
        acct = None
    return {
        "ok": True,
        "addr": key,
        "pos": pos,
        "holds": spot_open(cur, key),
        "equity": equity,
        "bal": bal,
        "d1": (stats["net"] / bal * 100.0) if bal else 0.0,
        "acct": acct,
        "perf": wallet_perf(hl, key),
        # BSC — из нашей базы: результат продаж и поток покупок и продаж.
        "sperf": spot_perf(cur, key),
        "sflow": spot_flow(cur, key),
    }


def load_wallets(cur: sqlite3.Connection, chat: str,
                 hl: sqlite3.Connection | None = None) -> list[dict]:
    if not table_exists(cur, "user_whales"):
        return []
    uw_cols = cols(cur, "user_whales")
    primary_sql = "uw.is_primary" if "is_primary" in uw_cols else "0"
    rows = cur.execute(
        f"SELECT wa.id AS id, wa.address AS addr, uw.label AS label, {primary_sql} AS is_primary "
        "FROM user_whales uw JOIN whale_addresses wa ON wa.id=uw.whale_id "
        "WHERE uw.user_id=? ORDER BY uw.is_primary DESC, uw.created_at ASC, uw.rowid ASC",
        (chat,),
    ).fetchall() if "is_primary" in uw_cols else cur.execute(
        "SELECT wa.id AS id, wa.address AS addr, uw.label AS label, 0 AS is_primary "
        "FROM user_whales uw JOIN whale_addresses wa ON wa.id=uw.whale_id "
        "WHERE uw.user_id=? ORDER BY uw.created_at ASC",
        (chat,),
    ).fetchall()
    # Кто из них торгует на Hyperliquid — видно по базе сделок, без сети.
    # Раньше площадку выдавали открытые позиции; теперь их в списке нет, и
    # без этого признака кошелёк с перпами подписывался бы BSC.
    # По одному кошельку и до первой строки: индекс (wallet, ts) отвечает
    # сразу. Раньше было lower(wallet) IN (…) — с lower() индекс не
    # работает, и каждое открытие приложения читало всю таблицу сделок.
    # Бот пишет адреса строчными (toLower в hyperliquid_core.cpp).
    on_hl: set[str] = set()
    addrs = sorted({(r["addr"] or "").lower() for r in rows if r["addr"]})
    if hl and addrs and table_exists(hl, "hl_fills"):
        try:
            for a in addrs:
                if hl.execute("SELECT 1 FROM hl_fills WHERE wallet=? LIMIT 1", (a,)).fetchone():
                    on_hl.add(a)
        except sqlite3.Error as e:
            sys.stderr.write(f"[api] hl wallets: {e}\n")

    # В Hyperliquid за позициями отсюда не ходим. Список кошельков читают
    # при каждом открытии приложения, а два запроса на кошелёк по 400 мс
    # складывались в секунды ожидания — ради цифры, которую смотрят, только
    # когда откроют сам кошелёк. Позиции и остаток отдаёт /api/wallet.
    # Кошельки биткоина: настоящее написание адреса — для экрана и ссылок.
    cases = btc_cases([(r["addr"] or "").lower() for r in rows if is_btc_key((r["addr"] or "").lower())])
    wallets = []
    for r in rows:
        addr = (r["addr"] or "").lower()
        name = (r["label"] or "").strip() or short_addr(addr)
        pos, equity = [], dict(ZERO_EQUITY)
        stats = wallet_stats(cur, addr)
        bal = stats["bal"] or 0
        d1 = (stats["net"] / bal * 100.0) if bal else 0.0
        wallets.append(
            {
                "id": f"w{r['id']}",
                "name": name,
                "addr": addr,
                "short": short_addr(addr),
                "primary": bool(r["is_primary"]),
                "score": stats["score"],
                "bal": bal,
                "trades": stats["tr"],
                "win": stats["win"],
                "pf": stats["pf"],
                "net": stats["net"],
                "dd": stats["dd"],
                "spot": stats["spot"],
                "perp": stats["perp"],
                "d1": d1,
                "equity": equity,
                "hlActive": addr in on_hl,
                "pos": pos,
                **({"chain": "btc", "btc": cases.get(addr, addr)} if is_btc_key(addr) else {}),
            }
        )
    if wallets and not any(w["primary"] for w in wallets):
        wallets[0]["primary"] = True
    return wallets


def wallet_stats(cur: sqlite3.Connection, addr: str) -> dict:
    out = {"score": 50, "bal": 0, "tr": 0, "win": 0, "pf": 1, "net": 0, "dd": 0, "spot": "—", "perp": "—", "d1": 0}
    if table_exists(cur, "trades"):
        row = cur.execute(
            "SELECT COUNT(*) c, "
            "TOTAL(CASE WHEN is_buy=1 THEN usd_nanos ELSE 0 END) buy, "
            "TOTAL(CASE WHEN is_buy=0 THEN usd_nanos ELSE 0 END) sell "
            "FROM (SELECT is_buy, usd_nanos FROM trades WHERE wallet=? "
            "ORDER BY rowid DESC LIMIT 300)",
            (addr,),
        ).fetchone()
        buy, sell = usd(row["buy"] if row else 0), usd(row["sell"] if row else 0)
        out["d1"] = 0.0
        out["tr"] = int(row["c"] or 0) if row else 0
        out["net"] = buy - sell
    return out


def load_alerts(cur: sqlite3.Connection, chat: str, wallets: list) -> tuple[list, list]:
    names = {w["addr"]: w["name"] for w in wallets}
    alerts, feed = [], []
    if not (table_exists(cur, "alerts") and table_exists(cur, "deliveries")):
        return alerts, feed
    # История — сколько бот её хранит: доставки чистятся через двое суток.
    # data — тот же алерт полями (JSON, пишет бот): из него приложение рисует
    # карточку. У алертов от старого бота колонки или значения нет — тогда
    # остаётся текст.
    data_col = "a.data" if "data" in cols(cur, "alerts") else "''"
    rows = cur.execute(
        f"SELECT d.id, d.status, a.message, a.created_at, {data_col} AS data FROM alerts a "
        "JOIN deliveries d ON d.alert_id=a.id "
        "WHERE d.chat_id=? AND a.created_at>=? "
        "ORDER BY a.created_at DESC, d.id DESC LIMIT ?",
        (chat, now() - ALERT_KEEP_SEC, ALERT_HISTORY_MAX),
    ).fetchall()
    for r in rows:
        parsed = parse_alert(r["message"], r["created_at"], "")
        parsed["id"] = int(r["id"])
        parsed["ts"] = int(r["created_at"] or 0) * 1000
        parsed["text"] = alert_text(r["message"])
        # 6 — «только в приложении»: в чат не отправлялся и не отправится.
        parsed["tg"] = int(r["status"] or 0) != 6
        card = alert_card(r["data"])
        if card:
            parsed["d"] = card
            parsed["sym"] = card.get("sym") or parsed["sym"]
            parsed["notional"] = float(card.get("usd") or parsed["notional"] or 0)
            parsed["side"] = "SHORT" if card.get("a") in ALERT_DOWN else "LONG"
            if card.get("n"):
                parsed["name"] = str(card["n"])
        alerts.append(parsed)
        feed.append(
            {
                "t": parsed["t"],
                "sym": parsed["sym"] if parsed["sym"] != "—" else "BTC",
                "w": parsed["name"] or "бот",
                "act": "купил" if parsed["side"] == "LONG" else "продаёт",
                "v": parsed["notional"],
                "up": parsed["side"] == "LONG",
            }
        )
    if wallets:
        for a in alerts:
            if not a["name"]:
                a["name"] = wallets[0]["name"]
    _ = names
    return alerts, feed


# Лонг/шорт: во что заходят деньги на Hyperliquid.
#
# Считается по открытиям позиций, а не по всем сделкам. Закрытие лонга — это
# не ставка вниз, а снятие ставки вверх; смешав их, получили бы число, у
# которого нет смысла. «Сколько денег зашло в лонг и сколько в шорт» —
# вопрос про открытия, на него и отвечаем.
#
# Переворот позиции (dir_code 5) не участвует: и «лонг больше шорта», и
# «шорт больше лонга» пишутся одной пятёркой, направление из неё не достать.
_LS_ROWS: dict[str, tuple[float, list[dict]]] = {}
_ls_lock = threading.Lock()
_ls_busy: set[str] = set()


# Карта рынков Hyperliquid: что крипта, а что акции, индексы и металлы.
#
# Взять её из имени нельзя. Биржа зовёт такие инструменты «xyz:SP500», но в
# сделки они приходят коротким именем — «SP500», «CL», «XYZ100», — и по нему
# они неотличимы от монеты. Из-за этого раздел «Акции и металлы» показывал
# ноль строк, а нефть с индексом S&P лежали среди крипты.
#
# Поэтому спрашиваем саму биржу: список площадок HIP-3 и состав каждой. Имена
# оттуда, которых нет на основной площадке, и есть «не крипта». Вычитание
# обязательно: на HIP-3 торгуют и биткоином — «hyna:BTC», — и без него BTC
# уехал бы в акции.
_HL_FULL: dict[str, str] = {}
# Все полные имена, прописными: одна и та же бумага бывает на нескольких
# площадках — «io:ANTH» и «para:ANTH», — и отбору в SQL нужны они все.
_HL_NAMES: set[str] = set()
_hl_mkt_lock = threading.Lock()
_hl_mkt_at = 0.0
_hl_mkt_busy = False
HL_MARKETS_TTL = 6 * 3600.0


def hl_markets() -> dict[str, str]:
    """Короткое имя инструмента HIP-3 → полное, с приставкой площадки.

    Отдаёт то, что есть сейчас, и при устаревании обновляется в стороне:
    одиннадцать запросов к бирже не должны задерживать ни сборку кэша, ни
    тем более чей-то экран.
    """
    global _hl_mkt_busy
    with _hl_mkt_lock:
        fresh = time.monotonic() - _hl_mkt_at < HL_MARKETS_TTL
        if _HL_FULL and fresh:
            return _HL_FULL
        if not _hl_mkt_busy:
            _hl_mkt_busy = True
            threading.Thread(target=_hl_markets_load, daemon=True).start()
        return _HL_FULL


def hl_names() -> set[str]:
    """Полные имена инструментов HIP-3, прописными."""
    hl_markets()
    return _HL_NAMES


def _hl_markets_load() -> None:
    global _HL_FULL, _HL_NAMES, _hl_mkt_at, _hl_mkt_busy
    try:
        main = {
            str(c.get("name") or "").upper()
            for c in ((hl_post({"type": "meta"}) or {}).get("universe") or [])
        }
        dexes = [
            str(d.get("name") or "")
            for d in (hl_post({"type": "perpDexs"}) or [])
            if isinstance(d, dict) and d.get("name")
        ]
        out: dict[str, str] = {}
        names: set[str] = set()
        for dex in dexes:
            uni = (hl_post({"type": "meta", "dex": dex}) or {}).get("universe") or []
            for c in uni:
                full = str(c.get("name") or "")
                bare = full.split(":")[-1].upper()
                if not bare or bare in main:
                    continue
                out.setdefault(bare, full)
                names.add(full.upper())
        # Пустой ответ не затирает прошлую карту: сеть отвалилась — работаем
        # по той, что есть, это лучше, чем внезапно считать всё криптой.
        if out:
            with _hl_mkt_lock:
                _HL_FULL = out
                _HL_NAMES = names
                _hl_mkt_at = time.monotonic()
            sys.stderr.write(f"[api] рынки HIP-3: {len(out)} инструментов\n")
    except Exception as e:
        sys.stderr.write(f"[api] hl markets: {e}\n")
    finally:
        with _hl_mkt_lock:
            _hl_mkt_busy = False


# Справочник монет для поиска на экране графика.
#
# Поиск раньше шёл только по монетам, которые уже есть в приложении (кошельки,
# сигналы, NetFlow), и «DOT» не находился вовсе — казалось, что такой монеты
# нет. Теперь это всё, что торгуется парой к USDT на Binance и Bybit, плюс
# перпы Hyperliquid, включая акции, индексы и металлы площадок HIP-3. Каждая
# запись знает, где монета торгуется, — это видно в результатах поиска.
#
# Собирается в стороне и живёт шесть часов: листинги меняются редко, а три
# биржи на каждый запрос — это медленно и невежливо к ним.
SYMS_TTL = 6 * 3600.0
_SYMS: list[dict] = []
_syms_at = 0.0
_syms_busy = False
_syms_lock = threading.Lock()


def _symbols_build() -> list[dict]:
    venues: dict[str, set[str]] = {}
    extra: dict[str, dict] = {}

    def add(sym: str, venue: str) -> None:
        s = re.sub(r"[^A-Z0-9]", "", str(sym or "").upper())
        if 1 <= len(s) <= 20:
            venues.setdefault(s, set()).add(venue)

    for url in ("https://api.binance.com/api/v3/exchangeInfo?permissions=SPOT",
                "https://data-api.binance.vision/api/v3/exchangeInfo?permissions=SPOT"):
        bn = get_json(url, timeout=25.0)
        rows = (bn or {}).get("symbols") if isinstance(bn, dict) else None
        if rows:
            for x in rows:
                if x.get("quoteAsset") == "USDT" and x.get("status") == "TRADING":
                    add(x.get("baseAsset"), "binance")
            break
    bb = get_json("https://api.bybit.com/v5/market/instruments-info?category=spot&limit=1000", timeout=25.0)
    for x in (((bb or {}).get("result") or {}).get("list") or []) if isinstance(bb, dict) else []:
        if x.get("quoteCoin") == "USDT" and x.get("status") == "Trading":
            add(x.get("baseCoin"), "bybit")
    for c in ((hl_post({"type": "meta"}, timeout=15.0) or {}).get("universe") or []):
        if isinstance(c, dict) and not c.get("isDelisted"):
            add(c.get("name"), "hl")
    # Акции, индексы и металлы HIP-3: открывать их надо полным именем
    # (xyz:NVDA), иначе график искал бы монету NVDA к доллару.
    hl_markets()
    with _hl_mkt_lock:
        hip3 = dict(_HL_FULL)
    for bare, full in hip3.items():
        b = re.sub(r"[^A-Z0-9]", "", bare.upper())
        if b and b not in venues:
            extra[b] = {"s": b, "v": ["hl"], "t": full, "c": "rwa"}
    out = [{"s": k, "v": sorted(v)} for k, v in venues.items()]
    out.extend(extra.values())
    # Сначала то, что торгуется на большем числе бирж: у тикера-двойника
    # мелкой монеты в поиске меньше шансов обогнать настоящую.
    out.sort(key=lambda r: (-len(r["v"]), r["s"]))
    return out


def _symbols_refresh() -> None:
    global _SYMS, _syms_at, _syms_busy
    try:
        rows = _symbols_build()
        # Пустой ответ не затирает прошлый справочник: биржи не ответили —
        # ищем по вчерашнему, это лучше, чем ничего не находить.
        if rows:
            with _syms_lock:
                _SYMS = rows
                _syms_at = time.monotonic()
            sys.stderr.write(f"[api] справочник монет: {len(rows)}\n")
    except Exception as e:
        sys.stderr.write(f"[api] symbols: {e}\n")
    finally:
        with _syms_lock:
            _syms_busy = False


def symbols() -> list[dict]:
    """Справочник как есть; устаревший обновляется в фоне."""
    global _syms_busy
    with _syms_lock:
        stale = not _SYMS or time.monotonic() - _syms_at >= SYMS_TTL
        if stale and not _syms_busy:
            _syms_busy = True
            threading.Thread(target=_symbols_refresh, daemon=True).start()
        return _SYMS


# Разлоки монет: когда на рынок выходят токены команды, инвесторов и фондов.
#
# Всё считаем сами, ни от кого не завися. Платные календари (DefiLlama,
# CryptoRank, Tokenomist) и справочники вроде CoinGecko здесь не участвуют:
#
#   * расписание — условия вестинга из документации проекта (ссылка лежит
#     рядом, она же видна в приложении); даты и объёмы движок выводит из
#     этих условий, а не хранит списком;
#   * монеты в обороте — тоже наш расчёт: опорное значение на известную
#     дату («circ») плюс все наши же разлоки после неё. Поэтому доля считается
#     от оборота на момент разлока, а не на сегодня: помесячная выдача MON в
#     декабре меряется оборотом уже после ноябрьской годовщины;
#   * цена — средняя Hyperliquid, откуда приложение и так берёт все цены;
#     монету, которой там нет, — последней сделкой на споте крупной биржи.
#
# «m» — ежемесячная выдача: день месяца, первый и последний месяц, сколько
# и кому. «o» — разовая выдача: дата, сколько и кому. Время — полночь UTC:
# точный час проекты почти никогда не публикуют. Когда проект меняет
# условия, правится одна строка здесь.
#
# «est» — объёмы оценочные: проект не публикует точной помесячной раскладки
# и цифры сведены по открытым сводкам; в приложении такие помечены.
#
# Кому: team — команда и ранние участники, investors — инвесторы,
# treasury — казна компании, community — сообщество и экосистема,
# foundation — фонд, mixed — несколько групп сразу без раскладки.
def _decaying(first: str, months: int, amount: float, step: float, day: int = 1,
              who: str = "emission") -> list[tuple]:
    """Помесячная эмиссия, которая каждый месяц умножается на step: у Kaspa
    награда за блок падает в 2^(1/12) раз ежемесячно. Строка на месяц."""
    y, m = (int(x) for x in first.split("-"))
    out = []
    for k in range(months):
        ym = f"{y}-{m:02d}"
        out.append(("m", day, ym, ym, round(amount * step ** k), who))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def _by_supply(first: str, months: int, total_at, day: int = 1,
               who: str = "emission") -> list[tuple]:
    """Помесячная эмиссия по формуле выпуска: total_at(k) — сколько монет
    будет создано к началу k-го месяца от first. Строка на месяц."""
    y, m = (int(x) for x in first.split("-"))
    out = []
    for k in range(months):
        ym = f"{y}-{m:02d}"
        out.append(("m", day, ym, ym, round(total_at(k + 1) - total_at(k)), who))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def _pearl_total(k: int) -> float:
    """Pearl: к блоку h создано 2,1 млрд·h/(h+K), K = 650 226. На 28.09.2026 —
    ~120,5 тыс. блоков (328 млн PRL), ~510 блоков в сутки; k — месяцы от
    октября 2026, первый месяц начинается через 3 дня."""
    h = 120_490 + 510 * (3 + 30.44 * k)
    return 2_100_000_000 * h / (h + 650_226)


def _every(first: str, n: int, step: int = 3) -> list[str]:
    """n дат с шагом step месяцев от first (YYYY-MM-DD): квартальные выдачи."""
    y, m, d = (int(x) for x in first.split("-"))
    out = []
    for _ in range(n):
        out.append(f"{y}-{m:02d}-{d:02d}")
        m += step
        y, m = y + (m - 1) // 12, (m - 1) % 12 + 1
    return out


# deBridge выдаёт раз в квартал 17-го числа.
_DBR_Q = ["2026-10-17", "2027-01-17", "2027-04-17", "2027-07-17", "2027-10-17",
          "2028-01-17", "2028-04-17"]


UNLOCK_BOOK: list[dict] = [
    {"s": "ENA", "n": "Ethena",
     "src": "https://docs.ethena.fi/overview/ena/tokenomics",
     # По документам: участники (30%) и инвесторы (25%) — четверть через год
     # после 05.03.2024, остальное 36 месяцев до марта 2028; экосистема (28%)
     # и фонд (15%) — помесячно до того же срока. Инвесторам фонд в августе
     # 2026 свёл остаток в одну выдачу 05.10.2026 (1,41 млрд). Сумма
     # выданного по графику сходится с оборотом (10,12 против 10,10 млрд).
     "circ": ("2026-09-27", 10_095_312_500),
     "staked": ("2026-09-28", 1_188_803_170),  # ENA в контракте sENA
     "plan": [("o", "2026-10-05", 1_410_000_000, "investors"),
              ("m", 2, "2026-10", "2028-03", 93_750_000, "team"),
              ("m", 2, "2026-10", "2028-03", 54_690_000, "community"),
              ("m", 2, "2025-05", "2028-03", 40_630_000, "foundation")]},
    {"s": "2Z", "n": "DoubleZero",
     "src": "https://cryptoticker.io/en/doublezero-2z-unlock-dilution/",
     # 02.10.2026 разом: Jump, Malbec, институционалы и продажа валидаторам
     # 1,255 млрд, команда, участники и билдеры 0,4 млрд. С того же дня —
     # равномерно ~31,1 млн в неделю (здесь сложено по месяцам на 2-е):
     # инвесторам ~23,5 млн, команде ~7,7 млн, около трёх лет.
     # Сверено 29.09.2026: выдачи на 12 месяцев совпадают с графиком из документов проекта.
     "circ": ("2026-09-27", 3_469_487_454),
     "staked": None,  # стейкинг 2Z ещё не запущен
     "plan": [("o", "2026-10-02", 1_255_000_000, "investors"),
              ("o", "2026-10-02", 400_000_000, "team"),
              ("m", 2, "2026-11", "2029-10", 101_700_000, "investors"),
              ("m", 2, "2026-11", "2029-10", 33_200_000, "team")]},
    {"s": "APT", "n": "Aptos",
     "src": "https://aptosfoundation.org/currents/aptos-tokenomics-overview",
     # Последняя выдача инвесторам и команде по четырёхлетнему графику.
     # Сообществу (51%) и фонду (16,5%) — помесячно 12-го, десять лет
     # от запуска, до октября 2032.
     "circ": ("2026-09-27", 870_857_391),
     "staked": ("2026-09-28", 772_851_164, 1_209_379_181),  # stake::ValidatorSet, доля — от выпуска
     "apy": ("2026-09-29", 2.6),  # StakingRewards
     "plan": [("o", "2026-10-12", 3_960_000, "team"),
              ("o", "2026-10-12", 2_440_000, "investors"),
              ("m", 12, "2026-10", "2032-10", 3_210_145, "community"),
              ("m", 12, "2026-10", "2032-10", 1_333_333, "foundation"),
              # Эмиссия: с 2026 года стейкинг платит ~2,6% годовых вместо 5,19%
              # (жёсткий потолок 2,1 млрд) — около 23 млн APT в год.
              ("m", 1, "2026-10", None, 1_900_000, "emission", "est")]},
    {"s": "ARB", "n": "Arbitrum",
     "src": "https://docs.arbitrum.foundation/token-supply",
     # Команда 26,94% и инвесторы 17,53% от 10 млрд: четверть через год,
     # остальное равными долями 36 месяцев.
     "circ": ("2026-09-27", 6_785_574_605),
     "staked": None,  # стейкинга нет
     "plan": [("m", 16, "2024-04", "2027-03", 56_125_000, "team"),
              ("m", 16, "2024-04", "2027-03", 36_520_000, "investors")]},
    {"s": "STRK", "n": "Starknet",
     "src": "https://docs.starknet.io/learn/protocol/strk",
     "circ": ("2026-09-27", 7_350_605_580),
     "staked": ("2026-09-28", 1_590_000_000),  # StakingRewards
     "apy": ("2026-09-29", 7.52),  # StakingRewards
     "plan": [("m", 15, "2025-04", "2027-03", 64_000_000, "team"),
              ("m", 15, "2025-04", "2027-03", 63_000_000, "investors"),
              # Эмиссия стейкинга: 1,6% × √(доля в стейкинге) от 10 млрд —
              # при ~8% в стейкинге около 45 млн STRK в год.
              ("m", 1, "2026-10", None, 3_750_000, "emission", "est")]},
    {"s": "ZK", "n": "ZKsync",
     "src": "https://docs.zknation.io/zk-token/zk-token",
     # Инвесторы 19,78% и команда 13,55% от 21 млрд: 3,6% в июне 2025,
     # остальное 36 месяцев до июня 2028.
     "circ": ("2026-09-27", 10_816_539_153),
     "plan": [("m", 17, "2025-07", "2028-06", 102_940_000, "investors"),
              ("m", 17, "2025-07", "2028-06", 70_500_000, "team")]},
    {"s": "EIGEN", "n": "EigenCloud",
     "src": "https://docs.eigenfoundation.org/eigen-token/key-info",
     # Инвесторы 29,5% и ранние участники 25,5% начального выпуска:
     # по 4% в месяц после годовой блокировки.
     "circ": ("2026-09-27", 927_642_651),
     "staked": ("2026-09-28", 289_776_236),  # bEIGEN в стратегии EigenLayer
     "plan": [("m", 1, "2025-11", "2027-09", 19_750_000, "investors"),
              ("m", 1, "2025-11", "2027-09", 17_070_000, "team"),
              # Эмиссия: 4% начального выпуска в год стейкерам и операторам.
              ("m", 1, "2026-10", None, 5_578_822, "emission")]},
    {"s": "MON", "n": "Monad",
     "src": "https://cryptoticker.io/en/monad-mon-unlock-lock-up-expiry/",
     # Сверено 29.09.2026: выдачи на 12 месяцев совпадают с графиком из документов проекта.
     # Годовщина основной сети: команда получает 10,7 млрд сразу, инвесторы
     # и казна — 12/48 своей доли; дальше всё помесячно до ноября 2029.
     "circ": ("2026-09-27", 11_825_165_000),
     "staked": ("2026-09-28", 15_480_000_000, 100_682_925_000),  # StakingRewards, доля — от выпуска
     "apy": ("2026-09-29", 12.13),  # StakingRewards
     "plan": [("o", "2026-11-24", 10_700_000_000, "team"),
              ("o", "2026-11-24", 4_920_750_000, "investors"),
              ("o", "2026-11-24", 988_250_000, "treasury"),
              ("m", 24, "2026-12", "2029-11", 452_470_000, "team"),
              ("m", 24, "2026-12", "2029-11", 410_060_000, "investors"),
              ("m", 24, "2026-12", "2029-11", 82_350_000, "treasury"),
              # Эмиссия: 18 MON за блок (с июля 2026), около 1,9 млрд в год.
              ("m", 1, "2026-10", None, 157_700_000, "emission")]},
    {"s": "ONDO", "n": "Ondo",
     "src": "https://docs.ondo.foundation/ondo-token",
     "circ": ("2026-09-27", 4_869_330_647),
     "staked": None,  # стейкинга нет
     "plan": [("o", "2027-01-18", 1_940_000_000, "mixed"),
              ("o", "2028-01-18", 1_940_000_000, "mixed")]},
    {"s": "PYTH", "n": "Pyth Network",
     "src": "https://www.pyth.network/blog/understanding-the-pyth-tokenomics",
     # 85% выпуска заперто и выходит четырьмя равными частями через 6, 18,
     # 30 и 42 месяца после запуска (20 ноября 2023).
     "circ": ("2026-09-27", 7_874_959_375),
     "staked": ("2026-09-28", 1_000_000_000),  # ~1 млрд в Oracle Integrity Staking
     "plan": [("o", "2027-05-20", 2_125_000_000, "mixed")]},
    {"s": "HYPE", "n": "Hyperliquid",
     "src": "https://cryptoticker.io/en/hyperliquid-hype-unlock-dilution/",
     # Ключевые участники: 238 млн после годовой блокировки, 24 равные
     # выдачи 6-го числа. Забирают на деле малую долю — это право, не продажа.
     "circ": ("2026-09-27", 222_445_714),
     "staked": ("2026-09-28", 440_931_752, 955_307_079),  # валидаторы Hyperliquid, доля — от выпуска
     "apy": ("2026-09-29", 2.23),  # StakingRewards
     "plan": [("m", 6, "2026-01", "2027-12", 9_920_000, "team")]},
    {"s": "SEI", "n": "Sei",
     "src": "https://www.sei.io/",
     # Команда: 20% от 10 млрд, помесячно 15-го до августа 2027.
     "circ": ("2026-09-27", 6_733_333_333),
     "staked": ("2026-09-28", 4_124_710_393),  # staking/pool
     "apy": ("2026-09-29", 3.98),  # StakingRewards
     "plan": [("m", 15, "2024-09", "2027-08", 55_560_000, "team")]},
    {"s": "ZRO", "n": "LayerZero",
     "src": "https://cryptoticker.io/en/layerzero-zro-unlock-monthly-dilution/",
     # Стратегические партнёры 32,2% и команда 25,5%: год блокировки, потом
     # помесячно 20-го до мая 2027.
     "circ": ("2026-09-27", 353_313_325),
     "staked": None,  # стейкинга нет
     "plan": [("m", 20, "2025-07", "2027-05", 14_000_000, "investors"),
              ("m", 20, "2025-07", "2027-05", 11_080_000, "team")]},
    {"s": "JTO", "n": "Jito",
     "src": "https://www.jito.network/",
     # Команда 24,5% и инвесторы 16,2%: последние выдачи 7-го, до ноября 2026.
     "circ": ("2026-09-27", 525_958_473),
     "plan": [("m", 7, "2025-01", "2026-11", 6_810_000, "team"),
              ("m", 7, "2025-01", "2026-11", 4_500_000, "investors")]},
    {"s": "PUMP", "n": "Pump.fun",
     "src": "https://cryptobriefing.com/pump-fun-pump-token-unlock-pressure/",
     # Команда 20% и инвесторы 13% от триллиона: четверть в июле 2026,
     # остальное 36 месяцев 12-го числа.
     "circ": ("2026-09-27", 465_964_405_618),
     "staked": None,  # стейкинга нет
     "plan": [("m", 12, "2026-08", "2029-07", 4_166_670_000, "team"),
              ("m", 12, "2026-08", "2029-07", 2_708_330_000, "investors")]},
    {"s": "BERA", "n": "Berachain",
     "src": "https://docs.berachain.com/general/tokens/bera",
     # Сверено 29.09.2026: выдачи на 12 месяцев совпадают с графиком из документов проекта.
     # Помесячно 6-го: инвесторы, команда, сообщество и экосистема. Конец —
     # по двухлетнему графику после годовщины запуска (февраль 2028).
     "circ": ("2026-09-27", 335_324_207),
     "staked": ("2026-09-28", 230_970_000),  # стейк 55 валидаторов
     "plan": [("m", 6, "2026-03", "2028-01", 5_950_000, "investors"),
              ("m", 6, "2026-03", "2028-01", 2_920_000, "team"),
              ("m", 6, "2026-03", "2028-01", 4_390_000, "community"),
              # Эмиссия BGT (меняется на BERA один к одному): с 2026 года ~5%
              # в год против прежних ~8% — около 27 млн в год.
              ("m", 1, "2026-10", None, 2_250_000, "emission", "est")]},
    {"s": "SUI", "n": "Sui",
     "src": "https://blog.sui.io/sui-tokenomics/",
     "est": True,
     # Объём у Sui меняется от месяца к месяцу; до конца 2026 — около
     # 64 млн 1-го числа, дальше проект помесячной раскладки не публикует.
     "circ": ("2026-09-27", 4_096_537_146),
     "staked": ("2026-09-28", 7_016_957_602, 10_000_000_000),  # набор валидаторов, доля — от выпуска
     "apy": ("2026-09-29", 1.49),  # StakingRewards
     "plan": [("m", 1, "2026-10", "2026-12", 64_200_000, "mixed")]},
    {"s": "OP", "n": "Optimism",
     "src": "https://community.optimism.io/op-token/op-token-overview",
     # Участники (19%) и инвесторы (17%): помесячно с мая 2023 по 31.05.2027 —
     # 36% от 4,29 млрд за 49 месяцев, ~31,3 млн.
     "circ": ("2026-09-27", 2_299_624_975),
     "staked": None,  # стейкинга нет
     "plan": [("m", 30, "2026-05", "2027-05", 31_340_000, "mixed")]},
    {"s": "TIA", "n": "Celestia",
     "src": "https://docs.celestia.org/learn/TIA/staking-governance-supply/",
     # По документам Celestia (запуск 31.10.2023): основным участникам —
     # треть через год, остальное непрерывно до 30.10.2026; фонду R&D и
     # экосистемы — 75% непрерывно со 2-го по 4-й год (до 30.10.2027).
     # Ранние инвесторы получили всё к октябрю 2025. Линейная выдача
     # сложена по месяцам — в последний день месяца.
     "circ": ("2026-09-27", 973_802_843),
     "staked": ("2026-09-28", 473_849_697),  # staking/pool
     "apy": ("2026-09-29", 5.53),  # StakingRewards
     "plan": [("m", 31, "2026-10", "2026-10", 4_900_000, "team"),
              ("m", 31, "2026-10", "2027-10", 5_580_000, "foundation"),
              # Эмиссия стейкинга: ~2,5% годовых, около 55 млн TIA в год; ставка
              # снижается на 6,7% в год до 1,5%.
              ("m", 1, "2026-10", "2027-10", 4_580_000, "emission"),
              ("m", 1, "2027-11", None, 4_270_000, "emission", "est")]},
    {"s": "XPL", "n": "Plasma",
     "src": "https://www.plasma.org/docs/get-started/xpl/tokenomics",
     # Команда и инвесторы по 25% от 10 млрд: треть 25.09.2026, остальное
     # 24 месяца; экосистема 3,2 млрд — 36 месяцев. Всё — до 25.09.2028.
     "circ": ("2026-09-27", 4_533_333_333),
     "staked": None,  # стейкинг ещё не запущен
     "plan": [("m", 25, "2026-10", "2028-09", 69_444_444, "team"),
              ("m", 25, "2026-10", "2028-09", 69_444_444, "investors"),
              ("m", 25, "2025-10", "2028-09", 88_888_889, "community")]},
    {"s": "CRO", "n": "Cronos",
     "src": "https://crypto.com/en/market-updates/crypto-market-pulse-weekly-10-03-2025",
     # Стратегический резерв: 70 млрд, возвращённые голосованием в 2025-м,
     # выходят равными долями 60 месяцев, 17-го числа.
     "circ": ("2026-09-27", 49_746_917_935),
     "staked": ("2026-09-28", 14_473_775_421),  # Cronos POS, staking/pool
     "apy": ("2026-09-29", 4.3),  # инфляция 0,74% × (1 − 15%) ÷ 14,6% в стейкинге
     "plan": [("m", 17, "2025-04", "2030-03", 1_166_666_667, "treasury")]},
    {"s": "WLD", "n": "World",
     "src": "https://world.org/blog/foundational-topics/tokenomics-milestone-wld-unlock-rate-to-decrease-by-43-in-july",
     # Ставки — из объявления World (официальный блог), не оценка.
     # Выдача ежедневная: с 24.07.2026 — 1,3 млн в день инвесторам и команде
     # TFH и 1,6 млн сообществу. Здесь сложена по месяцам на 1-е число;
     # следующее снижение ставки проект пока не объявлял — считаем на год.
     "circ": ("2026-09-27", 3_716_605_842),
     "staked": None,  # стейкинга нет
     "plan": [("m", 1, "2026-10", "2027-07", 39_540_000, "investors"),
              ("m", 1, "2026-10", "2027-07", 48_670_000, "community")]},
    {"s": "ASTER", "n": "Aster",
     "src": "https://www.kucoin.com/news/flash/aster-extends-team-token-unlock-period-for-400m-aster-until-september-2027",
     # Команда: 400 млн заперты до 17.09.2027, дальше по 10 млн в месяц —
     # объявление Aster от 01.09.2026 (отсечку сдвинули на год).
     # Экосистема с 2026-го выходит только наградами за стейкинг.
     "circ": ("2026-09-27", 2_710_487_455),
     "plan": [("m", 17, "2027-09", "2030-12", 10_000_000, "team")]},
    {"s": "LIT", "n": "Lighter",
     "src": "https://insights.unlocks.app/lighter-lit-tokenomics-robinhood-hype-a-real-burn-and-the-december-2026-cliff-2/",
     # Сверено 29.09.2026: выдачи на 12 месяцев совпадают с графиком из документов проекта.
     # Команда 26% и инвесторы 24% от миллиарда: год блокировки до
     # 27.12.2026, потом три года равномерно (~3,2 млн в неделю). Здесь
     # сложено по месяцам на 27-е.
     "circ": ("2026-09-27", 250_000_000),
     "staked": ("2026-07-01", 125_000_000),  # стейкинг для доступа к LLP
     "plan": [("m", 27, "2027-01", "2029-12", 7_222_222, "team"),
              ("m", 27, "2027-01", "2029-12", 6_666_667, "investors")]},
    {"s": "MOVE", "n": "Movement",
     "src": "https://www.movementnetwork.xyz/article/movement-foundation-move-token",
     # Сверено 29.09.2026: выдачи на 12 месяцев совпадают с графиком из документов проекта.
     # Ранние инвесторы 22,5% и участники 17,5%: помесячно 9-го.
     "circ": ("2026-09-27", 4_495_833_333),
     "plan": [("m", 9, "2026-01", "2027-12", 92_580_000, "investors"),
              ("m", 9, "2026-01", "2027-12", 72_000_000, "team")]},
    {"s": "PENGU", "n": "Pudgy Penguins",
     "src": "https://www.coindesk.com/markets/2026/04/27/pudgy-penguins-rally-coincides-with-token-unlock-as-analyst-flags-exit-liquidity-risk",
     # Сверено 29.09.2026: выдачи на 12 месяцев совпадают с графиком из документов проекта.
     "circ": ("2026-09-27", 62_860_396_090),
     "staked": None,  # стейкинга нет
     "plan": [("m", 17, "2026-01", "2027-12", 723_000_000, "mixed")]},
    {"s": "KAITO", "n": "Kaito",
     "src": "https://cryptodaily.co.uk/2026/07/kaito-unlock-core-contributors-july-20",
     # Доли — из документов Kaito: участники 25%, ранние инвесторы 8,3%,
     # фонд 10% — по 1/36 20-го числа с 20.02.2026 по 20.01.2029. Выдачи
     # экосистемы (32,2%) проект не расписывает — оценка.
     "circ": ("2026-09-27", 241_388_889),
     "staked": ("2026-09-28", 20_301_195),  # totalAssets sKAITO на Base
     "plan": [("m", 20, "2026-02", "2029-01", 6_944_444, "team"),
              ("m", 20, "2026-02", "2029-01", 2_305_556, "investors"),
              ("m", 20, "2026-02", "2029-01", 2_777_778, "foundation"),
              ("m", 20, "2026-01", "2027-12", 5_780_000, "community", "est")]},
    {"s": "TRUMP", "n": "Official Trump",
     "src": "https://tokenomist.ai/official-trump",
     "est": True,
     # Доли создателей и CIC Digital выходят до 18.12.2027; остаток после
     # августа 2026 (~279 млн) разложен поровну на оставшиеся месяцы.
     "circ": ("2026-09-27", 281_867_936),
     "staked": None,  # стейкинга нет
     "plan": [("m", 18, "2026-09", "2027-12", 17_440_000, "team")]},
    {"s": "MANTA", "n": "Manta Network",
     "src": "https://www.coingabbar.com/en/crypto-blogs-details/crypto-token-unlocks-august-2026-full-breakdown",
     "est": True,
     "circ": ("2026-09-27", 482_016_891),
     "staked": None,  # стейкинг MANTA закрыт: награды остановлены 20.05.2026
     "plan": [("m", 18, "2026-01", "2027-01", 3_490_000, "investors"),
              ("m", 18, "2026-01", "2027-01", 3_370_000, "community"),
              ("m", 18, "2026-01", "2027-01", 6_940_000, "mixed")]},
    {"s": "MYX", "n": "MYX Finance",
     "src": "https://www.coingabbar.com/en/crypto-blogs-details/crypto-token-unlocks-august-2026-full-breakdown",
     "est": True,
     "circ": ("2026-09-27", 235_212_849),
     "plan": [("m", 6, "2026-01", "2027-04", 8_330_000, "team"),
              ("m", 6, "2026-01", "2027-04", 7_290_000, "investors")]},
    {"s": "FF", "n": "Falcon Finance",
     "src": "https://cryptoticker.io/en/falcon-ff-unlock-lock-up-expiry/",
     # Год блокировки с запуска 29.09.2025, дальше каждый месяц 29-го
     # одинаковыми долями до июля 2029: экосистема, фонд, команда, инвесторы.
     "circ": ("2026-09-27", 3_140_000_000),
     "plan": [("m", 29, "2026-09", "2029-07", 75_000_000, "community"),
              ("m", 29, "2026-09", "2029-07", 60_000_000, "foundation"),
              ("m", 29, "2026-09", "2029-07", 55_555_556, "team"),
              ("m", 29, "2026-09", "2029-07", 12_500_000, "investors")]},
    {"s": "STABLE", "n": "Stable",
     "src": "https://docs.stable.xyz/en/reference/tokenomics/",
     "est": True,
     # Команда и инвесторы по 25% от 100 млрд: по документам — год блокировки
     # до 08.12.2026, потом равномерно, без выдачи на отметке года. Срок
     # (36 месяцев) и помесячная экосистема (~0,89 млрд до конца 2028) в
     # документах не названы — это оценка.
     "circ": ("2026-09-27", 26_705_049_725),
     "plan": [("m", 8, "2027-01", "2029-12", 694_444_444, "team"),
              ("m", 8, "2027-01", "2029-12", 694_444_444, "investors"),
              ("m", 8, "2026-01", "2028-12", 888_888_889, "community")]},
    {"s": "BEAT", "n": "Audiera",
     "src": "https://docs.audiera.fi/protocol-design/system-architecture/economic-flow/editor",
     # Миллиард, запуск 1.11.2025, выдачи 1-го числа. Сообщество 40% и фонд
     # 14% — 48 месяцев; советники 13,07% и команда 8% — год блокировки и
     # 36 месяцев; второй аирдроп 2% — после года четырьмя долями.
     "circ": ("2026-09-27", 341_766_666),
     "plan": [("m", 1, "2025-12", "2029-11", 8_333_333, "community"),
              ("m", 1, "2025-12", "2029-11", 2_916_667, "foundation"),
              ("m", 1, "2026-11", "2029-10", 3_630_556, "investors"),
              ("m", 1, "2026-11", "2029-10", 2_222_222, "team"),
              ("m", 1, "2026-11", "2027-02", 5_000_000, "community")]},
    {"s": "RIVER", "n": "River",
     "src": "https://www.bittime.com/en/blog/apa-itu-river-crypto",
     "est": True,
     # Сто миллионов, запуск 22.09.2025, выдачи раз в полгода — 22 марта и
     # 22 сентября. Команда 15% и советники 3%: год блокировки, потом 30
     # месяцев полугодовыми долями; фонд 10% — по миллиону раз в полгода.
     # График инвесторов (15%, 24 месяца) проект по долям не раскрывает.
     "circ": ("2026-09-27", 19_600_000),
     # Советники идут вместе с командой: 2,5 млн + 0,5 млн за раз.
     "plan": [("o", d, 3_000_000, "team") for d in (
                  "2027-03-22", "2027-09-22", "2028-03-22", "2028-09-22", "2029-03-22")]
             + [("o", d, 1_000_000, "foundation") for d in (
                  "2027-03-22", "2027-09-22", "2028-03-22", "2028-09-22",
                  "2029-03-22", "2029-09-22", "2030-03-22", "2030-09-22")]},
    {"s": "AVNT", "n": "Veranta (Avantis)",
     "src": "https://bingx.com/en/learn/article/what-is-avantis-avnt-rwa-and-how-does-it-work",
     "est": True,
     # Запуск 09.09.2025, выдачи 9-го. Инвесторы 266 млн — год блокировки,
     # потом 20 месяцев; команда 133 млн — год, потом 30 месяцев; награды
     # 286 млн — 42 месяца с запуска.
     "circ": ("2026-09-27", 354_800_647),
     "plan": [("m", 9, "2026-10", "2028-05", 13_300_000, "investors"),
              ("m", 9, "2026-10", "2029-03", 4_433_333, "team"),
              ("m", 9, "2025-10", "2029-03", 6_809_524, "community")]},
    {"s": "SOL", "n": "Solana",
     "src": "https://247wallst.com/investing/cryptocurrency/2026/09/26/solana-doubles-its-disinflation-implications-for-sol-supply/",
     "est": True,
     # Разлоков нет — давит эмиссия стейкинга. В сентябре 2026 — 3,63% в
     # год от ~635 млн (~23 млн SOL); с августа 2026 ставка снижается на 30%
     # в год, пол 1,5% — в первой половине 2029-го.
     "circ": ("2026-09-27", 587_781_945),
     "staked": ("2026-09-28", 440_549_807),  # голоса валидаторов, getVoteAccounts
     "apy": ("2026-09-29", 5.02),  # StakingRewards
     "plan": [("m", 1, "2026-10", "2027-08", 1_920_000, "emission"),
              ("m", 1, "2027-09", "2028-08", 1_390_000, "emission"),
              ("m", 1, "2028-09", "2029-05", 990_000, "emission"),
              ("m", 1, "2029-06", None, 850_000, "emission")]},
    {"s": "ETH", "n": "Ethereum",
     "src": "https://ethereum.org/roadmap/merge/issuance/",
     "est": True,
     # Награды валидаторам ~2 800 ETH в день (~1 млн в год). Сжигание комиссий
     # в 2026-м мало, прирост предложения около 0,8% в год.
     "circ": ("2026-09-27", 122_087_473),
     "staked": ("2026-09-28", 43_450_000),  # StakingRewards, 35,6% выпуска
     "apy": ("2026-09-29", 2.55),  # StakingRewards
     "plan": [("m", 1, "2026-10", None, 85_000, "emission")]},
    {"s": "NEAR", "n": "NEAR Protocol",
     "src": "https://cryptorank.io/news/feed/de98d-near-protocol-near-slashes-inflation-to-2-5-after-successful-halving-upgrade",
     # С 30.10.2025 инфляция 2,5% в год — около 32 млн NEAR.
     "circ": ("2026-09-27", 1_307_529_810),
     "staked": ("2026-09-28", 540_266_594),  # RPC validators
     "apy": ("2026-09-29", 5.45),  # StakingRewards
     "plan": [("m", 1, "2026-10", None, 2_670_000, "emission")]},
    {"s": "DOT", "n": "Polkadot",
     "src": "https://phemex.com/blogs/polkadot-halving-tokenomics-explained",
     # Разлоков у Polkadot нет — давит эмиссия. С 14.03.2026 выпуск ~56,88 млн
     # DOT в год (стейкинг и казна), здесь сложен по месяцам на 1-е число;
     # 14.03.2028 он снижается на 13,14%.
     "circ": ("2026-09-27", 1_704_879_082),
     "staked": ("2026-09-28", 907_680_000),  # StakingRewards
     "apy": ("2026-09-29", 2.76),  # StakingRewards
     "plan": [("m", 1, "2026-10", "2028-03", 4_740_000, "emission"),
              ("m", 1, "2028-04", None, 4_117_000, "emission")]},
    # --- По капитализации сверху вниз (сентябрь 2026) ---------------------
    {"s": "BTC", "n": "Bitcoin",
     "src": "https://en.bitcoin.it/wiki/Controlled_supply",
     # Разлоков нет — майнинг: 3,125 BTC за блок, ~144 блока в сутки
     # (450 BTC в день). Халвинг — около апреля 2028.
     "circ": ("2026-09-27", 20_090_481),
     "staked": None,  # майнинг
     "plan": [("m", 1, "2026-10", "2028-04", 13_690, "emission"),
              ("m", 1, "2028-05", None, 6_845, "emission")]},
    {"s": "XRP", "n": "XRP",
     "src": "https://crypto.news/how-ripples-xrp-escrow-works-monthly-unlock-explained/",
     "est": True,
     # Эскроу Ripple: 1-го числа открывается 1 млрд XRP, 60–80% Ripple в тот
     # же месяц кладёт обратно. На рынок остаётся ~200–300 млн — берём 250.
     "circ": ("2026-09-27", 62_879_209_849),
     "staked": None,  # стейкинга нет
     "plan": [("m", 1, "2026-10", None, 250_000_000, "treasury")]},
    {"s": "TRX", "n": "TRON",
     "src": "https://trondao.org/research/tron-q1-2026-quarterly-report",
     "est": True,
     # Выпуск ~117 млн TRX в месяц, сжигание ~90 млн: чистый прирост в
     # 2026-м — 70–87 млн за квартал. Берём чистый, ~26 млн в месяц.
     "circ": ("2026-09-27", 94_972_937_401),
     "staked": ("2026-09-28", 44_070_000_000),  # StakingRewards
     "apy": ("2026-09-29", 3.24),  # StakingRewards
     "plan": [("m", 1, "2026-10", None, 26_000_000, "emission")]},
    {"s": "ZEC", "n": "Zcash",
     "src": "https://z.cash/learn/what-is-the-zcash-halving/",
     # Майнинг: 1,5625 ZEC за блок, 1 152 блока в сутки (1 800 ZEC в день).
     # Халвинг — около ноября 2028.
     "circ": ("2026-09-27", 16_954_918),
     "staked": None,  # майнинг
     "plan": [("m", 1, "2026-10", "2028-11", 54_750, "emission"),
              ("m", 1, "2028-12", None, 27_375, "emission")]},
    {"s": "DOGE", "n": "Dogecoin",
     "src": "https://dogecoin.com/dogepedia/faq/",
     # 10 000 DOGE каждую минуту, без потолка и халвингов.
     "circ": ("2026-09-27", 156_104_906_383),
     "staked": None,  # майнинг
     "plan": [("m", 1, "2026-10", None, 438_300_000, "emission")]},
    {"s": "LINK", "n": "Chainlink",
     "src": "https://coinpedia.org/news/chainlink-unlocks-19m-link-165m-moved-to-market/",
     "est": True,
     # Раз в квартал Chainlink выводит из некотирующихся адресов ~19–21 млн
     # LINK (часть — сразу на биржу). Точный день в квартале плавает.
          # Запас по сети (29.09.2026): ~250,9 млн в девяти кошельках Chainlink
     # (семь по 30 млн, 22 и 18,9 млн) — они не менялись полтора года;
     # квартальные выдачи шли из других, уже пустых кошельков. Графика
     # проект не публикует — ~19 млн в квартал остаётся оценкой.
     "circ": ("2026-09-27", 748_099_970),
     "staked": ("2026-09-28", 42_525_191),  # пулы стейкинга v0.2
     "apy": ("2026-09-29", 4.76),  # StakingRewards
     "plan": [("o", d, 19_000_000, "treasury") for d in (
                  "2026-10-01", "2027-01-01", "2027-04-01", "2027-07-01", "2027-10-01",
                  "2028-01-01", "2028-04-01", "2028-07-01", "2028-10-01")]},
    {"s": "XMR", "n": "Monero",
     "src": "https://www.getmonero.org/resources/moneropedia/tail-emission.html",
     # Хвостовая эмиссия навсегда: 0,6 XMR за блок, ~720 блоков в сутки.
     "circ": ("2026-09-27", 18_810_613),
     "staked": None,  # майнинг
     "plan": [("m", 1, "2026-10", None, 13_150, "emission")]},
    {"s": "ADA", "n": "Cardano",
     "src": "https://docs.cardano.org/about-cardano/explore-more/monetary-policy",
     "est": True,
     # Из резерва выходит 0,3% за эпоху (5 дней) — около 2% в год от
     # оборота, стейкерам и в казну.
     "circ": ("2026-09-27", 37_535_193_928),
     "staked": ("2026-09-28", 21_320_779_780),  # активный стейк эпохи 658
     "apy": ("2026-09-29", 2.1),  # StakingRewards
     "plan": [("m", 1, "2026-10", None, 62_000_000, "emission")]},
    {"s": "BCH", "n": "Bitcoin Cash",
     "src": "https://en.wikipedia.org/wiki/Bitcoin_Cash",
     # Майнинг как у BTC: 3,125 BCH за блок, 144 блока в сутки. Халвинг —
     # около апреля 2028.
     "circ": ("2026-09-27", 20_095_599),
     "staked": None,  # майнинг
     "plan": [("m", 1, "2026-10", "2028-04", 13_690, "emission"),
              ("m", 1, "2028-05", None, 6_845, "emission")]},
    {"s": "LTC", "n": "Litecoin",
     "src": "https://litecoin.info/docs/key-concepts/halving",
     # Майнинг: 6,25 LTC за блок, 576 блоков в сутки (3 600 LTC в день).
     # Халвинг — около июля 2027.
     "circ": ("2026-09-27", 77_657_260),
     "staked": None,  # майнинг
     "plan": [("m", 1, "2026-10", "2027-07", 109_500, "emission"),
              ("m", 1, "2027-08", None, 54_750, "emission")]},
    {"s": "AVAX", "n": "Avalanche",
     "src": "https://www.stakingrewards.com/asset/avalanche/analytics",
     "est": True,
     # Награды стейкинга чеканятся под потолок 720 млн: ~6,6% годовых на
     # застейканные — около 15 млн AVAX в год. Комиссии сжигаются.
     "circ": ("2026-09-27", 469_753_866),
     "staked": ("2026-09-28", 203_719_053),  # platform.getTotalStake
     "apy": ("2026-09-29", 5.6),  # StakingRewards
     "plan": [("m", 1, "2026-10", None, 1_250_000, "emission")]},
    {"s": "GRAM", "n": "Toncoin",
     "src": "https://www.dextools.io/tutorials/ton-tokenomics-toncoin-supply-distribution-inflation-guide-2026",
     # Фонд «верующих»: ~1,32 млрд TON ранних майнеров и инвесторов выходят
     # помесячно 24-го с октября 2025 по октябрь 2028. 21.02.2027 кончается
     # заморозка 171 кошелька неактивных майнеров (голосование валидаторов
     # 2023 года: 1 081 389 417 TON на 48 месяцев) — монеты снова можно
     # двигать. Плюс эмиссия валидаторов ~88 тыс. в день (оценка).
     "circ": ("2026-09-27", 2_815_210_027),
     "staked": ("2026-09-28", 548_363_232),  # ставки валидаторов TON
     "plan": [("m", 24, "2025-11", "2028-10", 36_583_333, "investors"),
              ("o", "2027-02-21", 1_081_389_417, "mixed"),
              ("m", 1, "2026-10", None, 2_680_000, "emission", "est")]},
    {"s": "TAO", "n": "Bittensor",
     "src": "https://www.bittensor.com/docs/concepts/emissions",
     # С халвинга декабря 2025 — 0,5 TAO за блок, ~3 600 TAO в день. Следующий
     # халвинг — при выпуске 15,75 млн, при нынешнем темпе к концу 2029-го.
     "circ": ("2026-09-27", 11_339_645),
     "staked": ("2026-09-28", 7_450_000),  # StakingRewards
     "apy": ("2026-09-29", 4.47),  # StakingRewards
     "plan": [("m", 1, "2026-10", None, 109_500, "emission")]},
    {"s": "ICP", "n": "Internet Computer",
     "src": "https://internetcomputer.org/whitepapers/mission70.pdf",
     "est": True,
     # Награды за голосование и операторам узлов. «Mission 70» снижает
     # инфляцию с 9,72% (январь 2026) до ~5,4% к январю 2027.
     "circ": ("2026-09-27", 556_920_108),
     "staked": ("2026-09-28", 289_658_816),  # нейроны NNS
     "plan": [("m", 1, "2026-10", "2026-12", 2_800_000, "emission"),
              ("m", 1, "2027-01", None, 2_500_000, "emission")]},
    {"s": "KAS", "n": "Kaspa",
     "src": "https://kaspa.org/tokenomics-emission-and-mining/",
     # Хроматический халвинг: награда падает каждый месяц в 2^(1/12) раз. В
     # сентябре 2026 — 57,4 млн KAS за месяц.
     "circ": ("2026-09-27", 27_726_432_137),
     "staked": None,  # майнинг
     "plan": _decaying("2026-10", 36, 57_400_000 * 0.943874, 0.943874)},
    {"s": "ATOM", "n": "Cosmos Hub",
     "src": "https://github.com/gavinly/CosmosParametersWiki/blob/master/Mint.md",
     "est": True,
     # Инфляция плавает 7–10% в год по доле в стейкинге; по сети 29.09.2026
     # (mint/inflation) — 10% от 532 млн, ~4,44 млн ATOM в месяц.
     "circ": ("2026-09-27", 533_071_893),
     "staked": ("2026-09-28", 337_000_338),  # staking/pool
     "apy": ("2026-09-29", 15.49),  # инфляция 10% × (1 − 2% в казну) ÷ 63,3% в стейкинге
     "plan": [("m", 1, "2026-10", None, 4_437_000, "emission")]},
    {"s": "ETC", "n": "Ethereum Classic",
     "src": "https://coinpaper.com/15757/ethereum-classic-halving-dates",
     # С 22.07.2026 (блок 25 млн) — 1,6384 ETC за блок, ~6 600 блоков в сутки.
     # Следующее снижение на 20% — через 5 млн блоков, около июля 2028.
     "circ": ("2026-09-27", 158_311_851),
     "staked": None,  # майнинг
     "plan": [("m", 1, "2026-10", "2028-07", 329_000, "emission"),
              ("m", 1, "2028-08", None, 263_000, "emission")]},
    {"s": "PI", "n": "Pi Network",
     "src": "https://crypto.news/pi-network-token-unlocks-2026-supply-demand/",
     "est": True,
     # Намайненные пользователями PI разблокируются по их срокам — в 2026-м
     # около 6,5 млн в день (~195 млн за месяц), пик выдач тянется в 2027-й.
     "circ": ("2026-09-27", 11_243_022_455),
     "staked": None,  # стейкинга нет
     "plan": [("m", 1, "2026-10", "2027-12", 195_000_000, "community")]},
    {"s": "NIGHT", "n": "Midnight",
     "src": "https://midnight.network/blog/guide-to-the-night-token-launch-and-redemption",
     # «Оттепель» (правила Midnight): ~4,55 млрд NIGHT раздачи — четыре доли
     # по 25% через 90 дней, первый день у адреса случайный с 10.12.2025.
     # Последняя доля выходит с 07.09 по 04.12.2026 — ~1,14 млрд за 90 дней,
     # ~12,6 млн в день.
     "circ": ("2026-09-27", 16_607_399_400),
     "plan": [("m", 1, "2026-10", "2026-10", 391_900_000, "community"),
              ("m", 1, "2026-11", "2026-11", 379_200_000, "community"),
              ("o", "2026-12-04", 50_600_000, "community")]},
    {"s": "FIL", "n": "Filecoin",
     "src": "https://cryptoticker.io/en/filecoin-vesting-ends-fil-emission/",
     # Награды майнерам ~58,7 тыс. FIL в день. Вестинг продажи 2017 года
     # (~187 тыс. в день) заканчивается к середине октября 2026 — остаток.
     "circ": ("2026-09-27", 831_242_083),
     "staked": ("2026-09-28", 63_922_568),  # залог майнеров
     "plan": [("o", "2026-10-01", 2_800_000, "investors"),
              ("m", 1, "2026-10", None, 1_786_000, "emission", "est")]},
    {"s": "FLR", "n": "Flare",
     "src": "https://bitcoinethereumnews.com/finance/flares-fip-16-tokenomics-overhaul-goes-live-with-lower-inflation-higher-burn-rate-and-new-protocol-revenue-pool/",
     "est": True,
     # FIP.16 (июнь 2026): инфляция 3% в год (~2,6 млрд), сжигание ~0,3 млрд
     # в год — чистыми около 2,3 млрд FLR.
     "circ": ("2026-09-27", 86_949_015_480),
     "staked": ("2026-09-28", 22_811_555_504),  # P-chain getTotalStake
     "plan": [("m", 1, "2026-10", None, 192_000_000, "emission")]},
    {"s": "CRV", "n": "Curve DAO",
     "src": "https://news.curve.finance/crv-emission-rate-gets-a-cut-as-programmed/",
     # С августа 2026 — 97,2 млн CRV в год; каждый август на ~15,9% меньше.
     "circ": ("2026-09-27", 1_569_646_454),
     "staked": ("2026-09-28", 840_833_060),  # CRV в veCRV
     "plan": [("m", 1, "2026-10", "2027-08", 8_100_000, "emission"),
              ("m", 1, "2027-09", "2028-08", 6_820_000, "emission"),
              ("m", 1, "2028-09", None, 5_740_000, "emission")]},
    {"s": "PENDLE", "n": "Pendle",
     "src": "https://docs.pendle.finance/pendle-v2/ProtocolMechanics/Mechanisms/Tokenomics",
     # С апреля 2026 — постоянные 2% в год на стимулы (~5,6 млн PENDLE).
     "circ": ("2026-09-27", 173_621_879),
     "staked": ("2026-09-28", 63_546_918),  # PENDLE в vePENDLE
     "plan": [("m", 1, "2026-10", None, 469_000, "emission")]},
    {"s": "STX", "n": "Stacks",
     "src": "https://docs.stacks.co/concepts/stacks-101/stx-tokenomics",
     # 500 STX за каждый блок Биткоина (~144 в сутки); с халвингом Биткоина
     # в 2028-м — 250.
     "circ": ("2026-09-27", 1_870_091_031),
     "staked": ("2026-09-28", 448_329_576),  # стекинг PoX, цикл 144
     "apy": ("2026-09-29", 6.58),  # StakingRewards
     "plan": [("m", 1, "2026-10", "2028-04", 2_190_000, "emission"),
              ("m", 1, "2028-05", None, 1_095_000, "emission")]},
    {"s": "BSV", "n": "Bitcoin SV",
     "src": "https://en.wikipedia.org/wiki/Bitcoin_Satoshi_Vision",
     # Майнинг как у BTC: 3,125 за блок, 144 блока в сутки; халвинг — 2028.
     "circ": ("2026-09-27", 20_089_853),
     "staked": None,  # майнинг
     "plan": [("m", 1, "2026-10", "2028-04", 13_690, "emission"),
              ("m", 1, "2028-05", None, 6_845, "emission")]},
    {"s": "GRT", "n": "The Graph",
     "src": "https://thegraph.com/docs/en/resources/tokenomics/",
     "est": True,
     # Выпуск индексаторам и делегатам ~3% в год от ~11,6 млрд.
     "circ": ("2026-09-27", 10_941_320_353),
     "staked": ("2026-09-28", 2_101_612_693),  # контракты стейкинга в Ethereum и Arbitrum
     "apy": ("2026-09-29", 14.47),  # StakingRewards
     "plan": [("m", 1, "2026-10", None, 29_000_000, "emission")]},
    {"s": "DASH", "n": "Dash",
     "src": "https://www.dash.org/news/dashs-yearly-emission/",
     "est": True,
     # ~1,64 DASH за блок (майнеры, мастерноды, казна), 576 блоков в сутки;
     # каждые ~383 дня на 7,14% меньше.
     "circ": ("2026-09-27", 12_846_155),
     "plan": [("m", 1, "2026-10", "2027-08", 28_800, "emission"),
              ("m", 1, "2027-09", "2028-08", 26_740, "emission"),
              ("m", 1, "2028-09", None, 24_830, "emission")]},
    {"s": "VVV", "n": "Venice",
     "src": "https://www.bitget.com/news/detail/12560605486043",
     # С 01.10.2026 — 2 млн VVV в год (было 14 млн на старте).
     "circ": ("2026-09-27", 48_210_709),
     "staked": ("2026-09-28", 33_200_000),  # застейканный VVV, ~25% из него — под DIEM
     "plan": [("m", 1, "2026-10", None, 166_700, "emission")]},
    {"s": "KAIA", "n": "Kaia",
     "src": "https://docs.kaia.io/learn/token-economics/token-economy/",
     # 9,6 KAIA за блок (блок в секунду) — около 300 млн в год: половина
     # валидаторам и сообществу, по четверти в фонды экосистемы.
     "circ": ("2026-09-27", 6_430_762_267),
     "plan": [("m", 1, "2026-10", None, 25_000_000, "emission")]},
    {"s": "XEC", "n": "eCash",
     "src": "https://e.cash/tokenomics",
     # Майнинг как у BTC: 3 125 000 XEC за блок, 144 блока в сутки; халвинг
     # — вместе с Биткоином в 2028-м.
     "circ": ("2026-09-27", 20_089_839_047_580),
     "plan": [("m", 1, "2026-10", "2028-04", 13_690_000_000, "emission"),
              ("m", 1, "2028-05", None, 6_845_000_000, "emission")]},
    {"s": "RAIN", "n": "Rain",
     "src": "https://www.bitrue.com/blog/september-token-unlocks",
     "est": True,
     # Линейная выдача резерва, маркетинга, экосистемы и команды: за 30 дней
     # выходит ~6,35% оборота. Проект раскладку не публикует, конец — 2027.
     "circ": ("2026-09-27", 709_245_362_584),
     "plan": [("m", 1, "2026-10", "2027-06", 45_000_000_000, "mixed")]},
    {"s": "CC", "n": "Canton",
     "src": "https://docs.canton.network/overview/reference/canton-coin-tokenomics",
     "est": True,
     # Ступенчатая эмиссия: 40 → 20 → 10 млрд в год (месяцы 19–60), потом 5 и
     # 2,5 млрд. Сейчас ~10 млрд в год; сжигание за комиссии частично гасит.
     "circ": ("2026-09-27", 39_706_020_978),
     "staked": None,  # стейкинга нет
     "plan": [("m", 1, "2026-10", "2029-06", 833_000_000, "emission"),
              ("m", 1, "2029-07", None, 417_000_000, "emission")]},
    {"s": "M", "n": "MemeCore",
     "src": "https://cryptoticker.io/en/memecore-unlock-september-2026/",
     # Сверено 29.09.2026: выдачи на 12 месяцев совпадают с графиком из документов проекта.
     # Помесячные доли по ~56,1 млн 2-го числа (модель выдач DefiLlama).
     "circ": ("2026-09-27", 2_279_737_202),
     "plan": [("m", 2, "2026-10", "2027-12", 56_111_112, "mixed")]},
    {"s": "BTW", "n": "Bitway",
     "src": "https://cryptorank.io/price/bitway/vesting",
     "est": True,
     # Запуск 02.03.2026: 49 выдач 2-го числа до марта 2030, ~1% выпуска.
     "circ": ("2026-09-27", 2_708_142_280),
     "plan": [("m", 2, "2026-10", "2030-03", 101_622_256, "mixed")]},
    {"s": "MORPHO", "n": "Morpho",
     "src": "https://docs.morpho.org/learn/governance/morpho-token/",
     # Основатели (15,2%) переподписали вестинг: год блокировки от 17.05.2025,
     # потом 24 месяца равными долями — ~6,3 млн в месяц до мая 2028.
     # Стратегические партнёры, 3-я когорта (6,7%): год блокировки от
     # 21.11.2024, потом 24 месяца — ~2,8 млн в месяц до ноября 2027.
     # Выдачи DAO и резервов — по решениям, без графика.
     "circ": ("2026-09-27", 699_612_259),
     "staked": None,  # стейкинга нет
     "plan": [("m", 17, "2026-06", "2028-05", 6_333_333, "team"),
              ("m", 21, "2025-12", "2027-11", 2_791_667, "investors")]},
    {"s": "AERO", "n": "Aerodrome",
     "src": "https://medium.com/@aerodromefi/the-aero-fed-fueling-the-future-13e4f2273dea",
     "est": True,
     # Еженедельная эмиссия под управлением голосующих («Aero Fed»): в 2026-м
     # около 10,9% в год — ~18 млн AERO в месяц.
     "circ": ("2026-09-27", 995_776_144),
     "staked": ("2026-09-28", 992_272_955, 1_988_034_891),  # AERO в veAERO; оборот считают без него — доля от выпуска
     "plan": [("m", 1, "2026-10", None, 18_000_000, "emission")]},
    {"s": "AKE", "n": "Akedo",
     "src": "https://www.kucoin.com/news/flash/akedo-token-unlock-of-2-11b-ake-sparks-sell-pressure-fears-amid-300-weekly-rally",
     "est": True,
     # 21-го числа: инвесторам 1 млрд, советникам и ранним участникам ещё
     # ~1,1 млрд — до 21.08.2029.
     "circ": ("2026-09-27", 22_796_250_000),
     "plan": [("m", 21, "2026-10", "2029-08", 1_000_000_000, "investors"),
              ("m", 21, "2026-10", "2029-08", 1_107_800_000, "mixed")]},
    {"s": "XDC", "n": "XDC Network",
     "src": "https://arxiv.org/html/2409.07420",
     "est": True,
     # Эмиссия ~194,4 млн XDC в год (мастерноды, стейкеры, фонд) и доля
     # основателей — 3% от 15 млрд в год.
     "circ": ("2026-09-27", 19_946_688_440),
     "staked": ("2026-09-28", 3_130_878_898),  # мастерноды, xdcscan
     "apy": ("2026-09-29", 7.3),  # StakingRewards
     "plan": [("m", 1, "2026-10", None, 16_200_000, "emission"),
              ("m", 1, "2026-10", "2029-09", 37_500_000, "team")]},
    {"s": "BDX", "n": "Beldex",
     "src": "https://beldex.io/blog/bdx-tokenomics-update-and-release-schedule",
     "est": True,
     # Раз в квартал из кошелька развития выходит ~130,7 млн (осталось
     # ~1,6 млрд), плюс 6,25 BDX за блок стейкерам.
     "circ": ("2026-09-27", 7_870_913_426),
     "plan": [("o", d, 130_680_000, "foundation") for d in (
                  "2026-09-30", "2026-12-31", "2027-03-31", "2027-06-30", "2027-09-30",
                  "2027-12-31", "2028-03-31", "2028-06-30", "2028-09-30", "2028-12-31",
                  "2029-03-31", "2029-06-30")]
             + [("m", 1, "2026-10", None, 137_000, "emission")]},
    {"s": "RAY", "n": "Raydium",
     "src": "https://docs.raydium.io/raydium/protocol/the-ray-token",
     "est": True,
     # Новый выпуск отключён; из резерва наград выходит ~1,9 млн RAY в год.
     "circ": ("2026-09-27", 269_738_729),
     "plan": [("m", 1, "2026-10", None, 158_000, "community")]},
    {"s": "PIEVERSE", "n": "Pieverse",
     "src": "https://app.tokenomics.com/tokenomics/pieverse/unlocks",
     "est": True,
     # 37 выдач 14-го числа с 14.11.2025 по 14.11.2028 (~16,7 млн); у
     # инвесторов год блокировки до ноября 2026, потом 18 месяцев.
     "circ": ("2026-09-27", 274_750_000),
     "plan": [("m", 14, "2026-10", "2028-11", 16_744_662, "mixed")]},
    {"s": "GRASS", "n": "Grass",
     "src": "https://tokenomist.ai/grass/unlock-events",
     # По графику проекта, 29-го: ранним инвесторам — последние 10,5 млн;
     # участникам (220 млн) — до августа 2028; будущим стимулам — до октября
     # 2027; фонду и экосистеме — до октября 2030; награды роутерам —
     # ежедневно до апреля 2027. Сумма выданного сходится с оборотом.
     "circ": ("2026-09-27", 699_492_325),
     "plan": [("o", "2026-10-29", 10_500_000, "investors"),
              ("m", 29, "2026-10", "2028-08", 4_891_333, "team"),
              ("m", 29, "2026-10", "2027-10", 2_710_556, "community"),
              ("m", 29, "2026-10", "2030-10", 2_610_600, "foundation"),
              ("m", 28, "2026-10", "2027-04", 1_000_219, "community")]},
    {"s": "DRV", "n": "Derive",
     "src": "https://www.datawallet.com/crypto/derive-explained",
     # Основная команда: 230 млн из выпуска, одобренного голосованием Derive, —
     # четыре года равными долями с июля 2025. Доля маркет-мейкеров (270 млн)
     # вышла за год после одобрения.
     "circ": ("2026-09-27", 999_659_042),
     "plan": [("m", 1, "2026-10", "2029-06", 4_791_667, "team")]},
    {"s": "KITE", "n": "Kite",
     "src": "https://cryptorank.io/price/kite-ai-chain/vesting",
     # По документам Kite: команде 20% и инвесторам 12% — год блокировки,
     # всего четыре года (четверть на отсечке, дальше 36 месяцев). Выдача
     # экосистемы (70% от 48% за 4 года) с оборотом не сходится — оценка.
     # Экосистема — 62,5 млн 3-го числа. 03.11.2026 кончается год
     # блокировки: инвесторам 300 млн и команде 500 млн сразу, дальше
     # остаток помесячно 36 месяцев.
     "circ": ("2026-09-27", 2_391_196_012),
     "plan": [("m", 3, "2026-10", "2028-12", 62_500_000, "community", "est"),
              ("o", "2026-11-03", 300_000_000, "investors"),
              ("o", "2026-11-03", 500_000_000, "team"),
              ("m", 3, "2026-12", "2029-11", 25_000_000, "investors"),
              ("m", 3, "2026-12", "2029-11", 41_666_667, "team")]},
    {"s": "CFX", "n": "Conflux",
     "src": "https://doc.confluxnetwork.org/docs/general/conflux-basics/economics",
     # Майнинг ~50,5 млн CFX в год и награды стейкинга ~72,1 млн.
     "circ": ("2026-09-27", 5_243_144_386),
     "staked": ("2026-09-28", 978_255_677),  # ConfluxScan
     "plan": [("m", 1, "2026-10", None, 10_220_000, "emission")]},
    {"s": "IOTA", "n": "IOTA",
     "src": "https://docs.iota.org/about-iota/tokenomics/iota-token",
     # 767 тыс. IOTA каждую эпоху (сутки) стейкерам — ~280 млн в год.
     "circ": ("2026-09-27", 4_657_854_073),
     "staked": ("2026-09-28", 2_390_000_000),  # StakingRewards
     "apy": ("2026-09-29", 11.73),  # StakingRewards
     "plan": [("m", 1, "2026-10", None, 23_330_000, "emission")]},
    {"s": "SHFL", "n": "Shuffle",
     "src": "https://shfl.shuffle.com/shfl-airdrop-3",
     # Третья раздача игрокам (правила Shuffle): после 20 недель — до 1 млн
     # SHFL в неделю, последняя неделя — 27.02–06.03.2027.
     # На биржах из подключённых не торгуется — без долларов.
     "circ": ("2026-09-27", 484_622_085),
     "plan": [("m", 1, "2026-10", "2027-03", 4_330_000, "community")]},
    {"s": "BR", "n": "Bedrock",
     "src": "https://cryptorank.io/price/bedrockdefi/vesting",
     "est": True,
     # Инвесторам 0,52% в месяц (с апреля 2026, 17 месяцев); команде раз в
     # полгода с 20.12.2026; аирдропы 20% — 5 лет, маркетинг 18,5% — 8 лет.
     "circ": ("2026-09-27", 296_666_666),
     "plan": [("m", 20, "2026-10", "2027-08", 5_200_000, "investors"),
              ("m", 20, "2026-10", "2030-03", 3_333_333, "community"),
              ("m", 20, "2026-10", None, 1_927_083, "mixed")]
             + [("o", d, 50_000_000, "team") for d in (
                  "2026-12-20", "2027-06-20", "2027-12-20", "2028-06-20")]},
    {"s": "KMNO", "n": "Kamino",
     "src": "https://tokenomist.ai/kamino/unlock-events",
     # Ключевые участники и основная команда (55% от 10 млрд): год
     # блокировки, потом 24 месяца — 229,17 млн 30-го числа до апреля 2027.
     "circ": ("2026-09-27", 5_637_671_581),
     "plan": [("m", 30, "2026-09", "2027-04", 229_166_667, "team")]},
    {"s": "AKT", "n": "Akash Network",
     "src": "https://ownyourmind.ai/projects/akash/",
     "est": True,
     # Инфляция стейкинга ~8–9% в год (потолок Proposal 283).
     "circ": ("2026-09-27", 298_280_768),
     "staked": ("2026-09-28", 90_124_854),  # staking/pool
     "apy": ("2026-09-29", 3.97),  # инфляция 4% × (1 − 70% в казну) ÷ 30,2% в стейкинге
     "plan": [("m", 1, "2026-10", None, 2_200_000, "emission")]},
    {"s": "MINA", "n": "Mina Protocol",
     "src": "https://minaprotocol.com/blog/mina-token-distribution-and-supply",
     "est": True,
     # 720 MINA за блок; инфляция дошла до постоянных ~7% в год.
     "circ": ("2026-09-27", 1_293_631_019),
     "staked": ("2026-09-28", 1_200_000_000),  # делегировано
     "apy": ("2026-09-29", 6.96),  # StakingRewards
     "plan": [("m", 1, "2026-10", None, 7_550_000, "emission")]},
    {"s": "XCN", "n": "Onyxcoin",
     "src": "https://tokenomist.ai/chain-2/unlock-events",
     "est": True,
     # Помесячно 15-го — в казну DAO и стейкинг, до конца 2030.
     "circ": ("2026-09-27", 39_330_672_904),
     "plan": [("m", 15, "2026-10", "2030-10", 296_380_000, "treasury")]},
    {"s": "CARDS", "n": "Collector Crypt",
     "src": "https://tokenomist.ai/collector-crypt",
     "est": True,
     # ~59,3 млн (3% выпуска) 29-го числа; график тянется в 2027-й.
     "circ": ("2026-09-27", 952_516_853),
     "plan": [("m", 29, "2026-09", "2027-12", 59_260_000, "mixed")]},
    {"s": "A", "n": "Vaulta",
     "src": "https://vaulta.gitbook.io/vaulta-guides/vaulta-token/tokenomics",
     "est": True,
     # Бывший EOS: потолок 2,1 млрд, награды из резерва — ~76 млн в год,
     # раз в четыре года вдвое меньше.
     "circ": ("2026-09-27", 1_669_883_685),
     "staked": ("2026-09-28", 398_908_359),  # REX
     "plan": [("m", 1, "2026-10", None, 6_330_000, "community")]},
    {"s": "AIOZ", "n": "AIOZ Network",
     "src": "https://docs.aioz.network/overview/aioz-tokenomics",
     # Инфляция дошла до постоянных 5% в год: половина валидаторам,
     # половина в казну.
     "circ": ("2026-09-27", 1_281_022_053),
     "plan": [("m", 1, "2026-10", None, 5_340_000, "emission")]},
    {"s": "S", "n": "Sonic",
     "src": "https://blog.soniclabs.com/sonics-airdrop-economics-update/",
     # Сверено 29.09.2026: выдачи на 12 месяцев совпадают с графиком из документов проекта.
     # 1,5% в год (47,6 млн) на развитие экосистемы — шесть лет, неизрасходованное
     # сжигается; остаток аирдропов ~92,2 млн — на 2026–2027 годы.
     "circ": ("2026-09-27", 3_885_497_663),
     "staked": ("2026-09-28", 1_188_025_747),  # SFC totalStake
     "plan": [("m", 1, "2026-10", None, 3_970_000, "emission"),
              ("m", 1, "2026-10", "2027-12", 6_150_000, "community")]},
    {"s": "ULTIMA", "n": "Ultima",
     "src": "https://coinmarketcap.com/cmc-ai/ultima/latest-updates/",
     # С халвинга 18.01.2026 — 6 ULTIMA в сутки; потолок 100 тыс.
     "circ": ("2026-09-27", 84_708),
     "plan": [("m", 1, "2026-10", None, 182, "emission")]},
    {"s": "EGLD", "n": "MultiversX",
     "src": "https://www.coinspeaker.com/broken-promises-multiversx-proposes-removing-egld-supply-cap/",
     "est": True,
     # С октября 2025 потолка нет: бессрочная инфляция ~9,47% в год,
     # 10% комиссий сжигается.
     "circ": ("2026-09-27", 30_841_917),
     "staked": ("2026-09-28", 14_333_447),  # api.multiversx.com/economics
     "apy": ("2026-09-29", 8.82),  # api.multiversx.com/economics
     "plan": [("m", 1, "2026-10", None, 243_000, "emission")]},
    {"s": "SKR", "n": "Seeker",
     "src": "https://app.tokenomics.com/tokenomics/seeker-solana-mobile/unlocks",
     # 49 выдач 21-го числа с 21.01.2026 по 21.01.2030 (100 млн) — раскладка
     # сводок; в документах только «команде 25%: год отсечки и 3 года» — оценка.
     # Эмиссия стейкинга: 10% в первый год и на четверть меньше каждый год;
     # по сети с запуска начеканено 622 млн (выпуск 10,622 млрд) — её мерим.
     "circ": ("2026-09-27", 7_122_285_965),
     "plan": [("m", 21, "2026-10", "2030-01", 100_000_000, "mixed", "est"),
              ("m", 1, "2026-10", "2027-01", 58_000_000, "emission", "est"),
              ("m", 1, "2027-02", "2028-01", 44_000_000, "emission"),
              ("m", 1, "2028-02", None, 33_000_000, "emission")]},
    {"s": "ATH", "n": "Aethir",
     "src": "https://docs.aethir.com/aethir-tokenomics/ath-circulating-supply",
     # Сверено 29.09.2026: выдачи на 12 месяцев совпадают с графиком из документов проекта.
     # 55 выдач 12-го числа до 12.12.2028; 12 октября 2026 — 1,26 млрд, дальше
     # по прогнозу оборота проекта ~0,7 млрд в месяц.
     "circ": ("2026-09-27", 20_128_764_593),
     "plan": [("o", "2026-10-12", 1_260_000_000, "mixed"),
              ("m", 12, "2026-11", "2028-12", 700_000_000, "mixed")]},
    {"s": "PLUME", "n": "Plume",
     "src": "https://tokenomist.ai/plume/unlock-events",
     # Сверено 29.09.2026: выдачи на 12 месяцев совпадают с графиком из документов проекта.
     # Помесячно 21-го ~211,8 млн (экосистема, инвесторы, команда), до 2028.
     "circ": ("2026-09-27", 6_606_142_167),
     "plan": [("m", 21, "2026-10", "2027-12", 211_800_435, "mixed")]},
    {"s": "XTZ", "n": "Tezos",
     "src": "https://api.tzkt.io/v1/statistics/daily",
     "est": True,
     # Плавающая ставка по доле в стейкинге. По факту блокчейна: +2,65 млн XTZ
     # с 28.08 по 27.09.2026, +8,06 млн за 90 дней — около 2,9% в год.
     "circ": ("2026-09-27", 1_117_284_169),
     "staked": ("2026-09-28", 336_525_804),  # TzKT: свой и внешний стейк
     "apy": ("2026-09-29", 7.69),  # StakingRewards
     "plan": [("m", 1, "2026-10", None, 2_650_000, "emission")]},
    {"s": "DCR", "n": "Decred",
     "src": "https://dcrdata.decred.org/api/supply",
     # Награда 31,19582664·(100/101)^⌊h/6144⌋ DCR за блок, блок в 5 минут:
     # на блоке 1 119 158 — 5,10 DCR, ~45 тыс. DCR в месяц, каждый месяц на
     # 1,4% меньше. Создано 17 624 044 из 21 млн.
     "circ": ("2026-09-28", 17_624_044),
     "staked": ("2026-09-28", 11_337_132),  # пул билетов
     "apy": ("2026-09-29", 4.2),  # 89% выпуска ~477 тыс. в год ÷ 11,3 млн в билетах
     "plan": _decaying("2026-10", 36, 44_700, 0.9859)},
    {"s": "PRL", "n": "Pearl",
     "src": "https://hashrateindex.com/blog/pearl-prl-ai-compute-cryptocurrency/",
     "est": True, "nopx": True,
     # Честный запуск без долей: весь выпуск — майнинг. Награда плавно
     # падает с каждым блоком, половина 2,1 млрд — за первые четыре года.
     "circ": ("2026-09-28", 328_294_616),
     "staked": None,  # майнинг
     "plan": _by_supply("2026-10", 36, _pearl_total)},
    {"s": "UB", "n": "Unibase",
     "src": "https://unibaseio.gitbook.io/unibase-docs/unibase-whitepaper-summary",
     # Сверено 29.09.2026 с таблицей долей в документах Unibase.
     # Запуск 12.09.2025. Экосистема 10%, казна 20%, команда 18%: полгода
     # заморозки и 24 месяца по 12-м числам (март 2026 — февраль 2028).
     # Сообщество 35%: 5% сразу, остальное 29 месяцев. Сводки пишут оборот
     # 2,5 млрд с запуска и не обновляют; по графику к сентябрю 2026 —
     # 1,625 млрд на запуске + 0,575 маркетинг + 12 выдач сообществу по
     # 103 млн + 7 выдач по 200 млн = ~4,84 млрд.
     "circ": ("2026-09-28", 4_841_000_000),
     "plan": [("m", 12, "2026-10", "2028-02", 75_000_000, "team"),
              ("m", 12, "2026-10", "2028-02", 83_333_333, "treasury"),
              ("m", 12, "2026-10", "2028-02", 41_666_667, "community"),
              ("m", 12, "2026-10", "2028-02", 103_448_276, "community")]},
    {"s": "ZAMA", "n": "Zama",
     "src": "https://docs.zama.org/protocol/zama-protocol-litepaper",
     # Запуск 02.02.2026, 11 млрд. Команда 20%, фонды 20%, ангелы 10%: год
     # заморозки, на отсечке 1/10, остальное — команде 3 года, фондам и
     # ангелам — год. Казна 20% — 2 года, рост 10% — 4 года, без отсечки;
     # в обороте их пока не видно. Эмиссия стейкинга 5% в год: с запуска
     # выпуск вырос до 11,31 млрд — ~39 млн в месяц.
     "circ": ("2026-09-28", 2_516_188_176),
     "plan": [("o", "2027-02-02", 220_000_000, "team"),
              ("m", 2, "2027-03", "2030-02", 55_000_000, "team"),
              ("o", "2027-02-02", 220_000_000, "investors"),
              ("m", 2, "2027-03", "2028-02", 165_000_000, "investors"),
              ("o", "2027-02-02", 110_000_000, "investors"),
              ("m", 2, "2027-03", "2028-02", 82_500_000, "investors"),
              ("m", 2, "2026-10", "2028-02", 91_666_667, "treasury", "est"),
              ("m", 2, "2026-10", "2030-02", 22_916_667, "community", "est"),
              ("m", 1, "2026-10", None, 39_000_000, "emission")]},
    {"s": "EDGE", "n": "edgeX",
     "src": "https://pro.edgex.exchange/en-US/tokenomics",
     # Запуск 31.03.2026, 1 млрд. Фонд 5% и экосистема 5% — год заморозки и
     # 24 месяца; резерв 30% — полтора года и 24 месяца; команда и
     # инвесторы 25% — два года и 24 месяца. Выдачи в последний день месяца.
     "circ": ("2026-09-28", 350_000_000),
     "plan": [("m", 31, "2027-04", "2029-03", 2_083_333, "foundation"),
              ("m", 31, "2027-04", "2029-03", 2_083_333, "community"),
              ("m", 31, "2027-10", "2029-09", 12_500_000, "treasury"),
              ("m", 31, "2028-04", "2030-03", 10_416_667, "mixed")]},
    {"s": "MET", "n": "Meteora",
     "src": "https://docs.meteora.ag/protocol/met/tokenomics",
     # Запуск 23.10.2025. Команда 18% и резерв Meteora 34% — по 1/72 каждое
     # 23-е число с ноября 2025 по октябрь 2031.
     "circ": ("2026-09-28", 557_019_363),
     "plan": [("m", 23, "2026-10", "2031-10", 2_500_000, "team"),
              ("m", 23, "2026-10", "2031-10", 4_722_222, "treasury")]},
    {"s": "VSN", "n": "Vision",
     "src": "https://www.findas.org/tokenomics-review/coins/the-tokenomics-of-vision-vsn/r/MZDc9UQrf8aSTKz6Jo5cRk",
     "est": True,
     # Бывшие BEST и PAN, 4,2 млрд. Стейкинг выпускает новые монеты — 5% в
     # первый год, ~17,5 млн в месяц; фонд временами сжигает из казны
     # (1,47 млрд), её выдачи без графика.
     "circ": ("2026-09-28", 3_793_113_090),
     "plan": [("m", 1, "2026-10", None, 17_500_000, "emission")]},
    {"s": "H", "n": "Humanity Protocol",
     "src": "https://defillama.com/unlocks/humanity",
     # Запуск 25.06.2025, 49 выдач 25-го числа до июня 2029. Команде,
     # инвесторам и стратегическому резерву — до ноября 2027. Инвесторам
     # предлагали взять раньше со скидкой, их доля — верхняя граница.
     "circ": ("2026-09-28", 2_050_466_197),
     "plan": [("m", 25, "2026-10", "2027-11", 105_555_556, "team"),
              ("m", 25, "2026-10", "2027-11", 55_555_556, "investors", "est"),
              ("m", 25, "2026-10", "2027-11", 26_388_889, "treasury"),
              ("m", 25, "2026-10", "2029-05", 42_857_143, "community"),
              ("m", 25, "2026-10", "2029-05", 50_000_000, "community"),
              ("m", 25, "2026-10", "2029-06", 12_500_000, "foundation")]},
    {"s": "SENT", "n": "Sentient",
     "src": "https://sentient.foundation/news/sent-tokenomics",
     # По документам фонда. Запуск 29.01.2026, 2^35 монет. С тех пор в обороте
     # ровно то, что вышло на запуске (7,238 млрд), — значит, линейная часть
     # сообщества и экосистемы начнётся после года (это вывод, не цитата):
     # сообщество 70% от 44% и
     # экосистема 70% от 19,55% за 4 года, команда 22% за 6 лет, инвесторы
     # 12,45% за 4 года. Эмиссия 2% в год — в пул сообщества.
     "circ": ("2026-09-28", 7_237_882_055),
     "plan": [("m", 29, "2027-01", "2030-12", 220_475_322, "community", "est"),
              ("m", 29, "2027-01", "2030-12", 97_958_589, "community", "est"),
              ("m", 29, "2027-01", "2032-12", 104_988_645, "team"),
              ("m", 29, "2027-01", "2030-12", 89_119_571, "investors"),
              ("m", 1, "2026-10", None, 57_266_231, "emission")]},
    {"s": "DBR", "n": "deBridge",
     "src": "https://defillama.com/unlocks/debridge",
     # Раз в квартал 17-го: 618,3 млн до января 2028, в апреле 2028 —
     # последние 260 млн валидаторам, команде и партнёрам.
     "circ": ("2026-09-28", 5_928_741_329),
     "plan": [("o", d, 13_333_333, "community") for d in _DBR_Q] +
             [("o", d, 133_333_333, "team") for d in _DBR_Q] +
             [("o", d, 113_333_333, "investors") for d in _DBR_Q] +
             [("o", d, 191_666_667, "community") for d in _DBR_Q[:-1]] +
             [("o", d, 83_333_333, "community") for d in _DBR_Q[:-1]] +
             [("o", d, 83_333_333, "foundation") for d in _DBR_Q[:-1]]},
    {"s": "SOSO", "n": "SoSoValue",
     "src": "https://defillama.com/unlocks/sosovalue",
     # Посуточно: инвесторам до июля 2027, команде и партнёрам до июля
     # 2029, фонду до января 2030. Здесь — суммой за месяц.
     "circ": ("2026-09-28", 342_001_548),
     "plan": [("m", 1, "2026-10", "2027-07", 9_165_328, "investors"),
              ("m", 1, "2026-10", "2029-07", 9_165_328, "team"),
              ("m", 1, "2026-10", "2029-07", 972_080, "mixed"),
              ("m", 1, "2026-10", "2029-12", 1_575_345, "foundation")]},
    {"s": "PEAQ", "n": "peaq",
     "src": "https://defillama.com/unlocks/peaq",
     # 14-го числа: инвесторам 58,9 млн в октябре-ноябре, потом 33,1 млн до
     # мая 2027; команде и EOT Labs по 23,3 млн до июля 2028. Инфляция
     # стейкинга и казны ~10,6 млн в месяц, каждый год на ~7% меньше.
     "circ": ("2026-09-28", 2_543_726_257),
     "plan": [("m", 14, "2026-10", "2026-11", 58_880_208, "investors"),
              ("m", 14, "2026-12", "2027-05", 33_096_875, "investors"),
              ("m", 14, "2026-10", "2028-07", 23_333_333, "team"),
              ("o", "2026-10-14", 2_625_000, "community"),
              ("m", 1, "2026-10", "2027-11", 10_600_000, "emission"),
              ("m", 1, "2027-12", "2028-11", 9_800_000, "emission"),
              ("m", 1, "2028-12", None, 9_050_000, "emission")]},
    {"s": "ARKM", "n": "Arkham",
     "src": "https://defillama.com/unlocks/arkham",
     # Посуточно, здесь — суммой за месяц: инвесторам и советникам до июля
     # 2027, команде и экосистеме до июля 2028, фонду до июля 2030.
     "circ": ("2026-09-28", 713_140_638),
     "plan": [("m", 1, "2026-10", "2027-07", 4_860_401, "investors"),
              ("m", 1, "2026-10", "2027-07", 833_212, "team"),
              ("m", 1, "2026-10", "2028-07", 4_167_009, "team"),
              ("m", 1, "2026-10", "2028-07", 5_051_106, "community"),
              ("m", 1, "2026-10", "2030-07", 1_690_450, "foundation")]},
    {"s": "QTUM", "n": "Qtum",
     "src": "https://x.com/qtum/status/1898329769856356641",
     # С халвинга 30.11.2025 — 0,25 QTUM за блок раз в 32 секунды, ~20,5 тыс.
     # в месяц; следующий халвинг — декабрь 2029.
     "circ": ("2026-09-28", 106_116_787),
     "staked": ("2026-09-28", 20_521_031),  # вес стейкинга qtum.info
     "apy": ("2026-09-29", 1.2),  # весь выпуск ~246 тыс. в год ÷ 20,5 млн в стейкинге
     "plan": [("m", 1, "2026-10", "2029-11", 20_540, "emission"),
              ("m", 1, "2029-12", None, 10_270, "emission")]},
    {"s": "SN51", "n": "Celium (Bittensor SN51)",
     "src": "https://docs.learnbittensor.org/learn/emissions",
     "est": True,
     # Альфа-токен подсети: участникам ~1 альфа за блок, 7200 блоков в сутки
     # (41% майнерам, 41% валидаторам, 18% владельцу). Свои халвинги — с
     # 2028-2029. Добавка в пул не считается.
     "circ": ("2026-09-28", 4_775_333),
     "plan": [("m", 1, "2026-10", None, 219_000, "emission")]},
    {"s": "SN64", "n": "Chutes (Bittensor SN64)",
     "src": "https://docs.learnbittensor.org/learn/emissions",
     "est": True,
     # Как у всех подсетей: ~1 альфа за блок участникам, ~219 тыс. в месяц.
     "circ": ("2026-09-28", 6_039_103),
     "plan": [("m", 1, "2026-10", None, 219_000, "emission")]},
    {"s": "Q", "n": "Quack AI",
     "src": "https://quackai.gitbook.io/docs/tokenomics/allocation",
     # Сверено 29.09.2026 с таблицей долей в документах Quack AI.
     # Запуск 02.09.2025, 10 млрд. Сообщество 30%, экосистема 15% (2,26% на
     # запуске) и казна 11% (4%) — 36 месяцев после месяца заморозки; команда
     # 10% и инвесторы 11% — год заморозки и 24 месяца. 2-го числа.
     "circ": ("2026-09-28", 4_481_222_303),
     "plan": [("m", 2, "2026-10", "2028-09", 83_333_333, "community"),
              ("m", 2, "2026-10", "2028-09", 35_388_889, "community"),
              ("m", 2, "2026-10", "2028-09", 19_444_444, "treasury"),
              ("m", 2, "2026-10", "2028-08", 41_666_667, "team"),
              ("m", 2, "2026-10", "2028-08", 45_833_333, "investors")]},
    {"s": "DGAI", "n": "DGrid AI",
     "src": "https://cryptobriefing.com/dgrid-ai-token-jumps-93-percent-launch/",
     "est": True,
     # Запуск 19.08.2026, 1 млрд. Узлам 50% за 10 лет, каждые два года
     # вдвое меньше; сообществу 15% (30% сразу, остальное 2 года); команде
     # и инвесторам по 10% — год заморозки и 2 года. 19-го числа.
     "circ": ("2026-09-28", 150_000_000),
     "plan": [("m", 19, "2026-10", "2028-07", 10_752_688, "community"),
              ("m", 19, "2028-08", "2030-07", 5_376_344, "community"),
              ("m", 19, "2030-08", "2032-07", 2_688_172, "community"),
              ("m", 19, "2032-08", "2034-07", 1_344_086, "community"),
              ("m", 19, "2034-08", "2036-07", 672_043, "community"),
              ("m", 19, "2026-10", "2028-08", 4_375_000, "community"),
              ("m", 19, "2027-09", "2029-08", 4_166_667, "team"),
              ("m", 19, "2027-09", "2029-08", 4_166_667, "investors")]},
    {"s": "SOON", "n": "SOON",
     "src": "https://www.bitrue.com/blog/soon-token-unlock-september-2026",
     "est": True,
     # 23-го числа ~20,24 млн (сообщество 78%, команда 13,7%, фонд 8,2%);
     # остатка графика ~630 млн хватает до весны 2029. Инфляция 3% в год.
     "circ": ("2026-09-28", 339_791_742),
     "plan": [("m", 23, "2026-10", "2029-04", 20_242_222, "mixed"),
              ("m", 1, "2026-10", None, 2_500_000, "emission")]},
    # --- места 301-400 ---
    {"s": "HNT", "n": "Helium",
     "src": "https://defillama.com/unlocks/helium-network",
     # Выпуск посуточно, вдвое меньше каждые два года 1 августа: покрытию
     # сети и основателям с инвесторами вместе ~291 тыс. HNT в месяц до
     # июля 2027.
     "circ": ("2026-09-28", 192_281_746),
     "plan": [("m", 1, "2026-10", "2027-07", 290_655, "emission"),
              ("m", 1, "2027-08", "2028-07", 137_514, "emission"),
              ("m", 1, "2028-08", "2029-07", 129_701, "emission"),
              ("m", 1, "2029-08", "2030-07", 60_944, "emission"),
              ("m", 1, "2030-08", None, 57_037, "emission")]},
    {"s": "PROS", "n": "Pharos",
     "src": "https://defillama.com/unlocks/pharos",
     # Посуточно, здесь — суммой за месяц. Команде и инвесторам — с мая 2027
     # по апрель 2030.
     "circ": ("2026-09-28", 135_600_000),
     "plan": [("m", 1, "2026-10", "2029-04", 3_732_788, "foundation"),
              ("m", 1, "2027-05", "2030-04", 5_554_745, "team"),
              ("m", 1, "2027-05", "2030-04", 5_554_745, "investors"),
              ("m", 1, "2026-10", "2030-04", 2_916_906, "community"),
              ("m", 1, "2026-10", "2031-04", 1_500_329, "treasury"),
              ("m", 1, "2026-10", "2031-04", 1_667_032, "community")]},
    {"s": "WAL", "n": "Walrus",
     "src": "https://defillama.com/unlocks/walrus-protocol",
     # Ранним участникам — в конце месяца до февраля 2029; субсидиям, Mysten
     # Labs и резерву сообщества — 27-го.
     "circ": ("2026-09-28", 2_563_750_000),
     "plan": [("m", 30, "2026-09", "2029-02", 20_833_333, "team"),
              ("m", 27, "2026-10", "2029-05", 10_000_000, "community"),
              ("m", 27, "2026-10", "2030-03", 7_500_000, "team"),
              ("m", 27, "2026-10", "2033-03", 15_208_333, "community")]},
    {"s": "CAP", "n": "Cap",
     "src": "https://defillama.com/unlocks/cap",
     # 25.06.2027 — год заморозки: по четверти инвесторам, команде и
     # участникам продажи на Echo; дальше 36 выдач 25-го числа.
     "circ": ("2026-09-28", 1_560_000_000),
     "plan": [("o", "2027-06-25", 500_000_000, "investors"),
              ("o", "2027-06-25", 500_000_000, "team"),
              ("o", "2027-06-25", 82_000_000, "investors"),
              ("m", 25, "2027-07", "2030-06", 41_666_667, "investors"),
              ("m", 25, "2027-07", "2030-06", 41_666_667, "team"),
              ("m", 25, "2027-07", "2030-06", 6_833_333, "investors")]},
    {"s": "KNTQ", "n": "Kinetiq",
     "src": "https://defillama.com/unlocks/kinetiq",
     # 24 выдачи 28-го числа с ноября 2026: команде 23,5%, инвесторам 7,5%.
     "circ": ("2026-09-28", 280_476_290),
     "plan": [("m", 28, "2026-11", "2028-10", 9_791_667, "team"),
              ("m", 28, "2026-11", "2028-10", 3_125_000, "investors")]},
    {"s": "SAFE", "n": "Safe",
     "src": "https://defillama.com/unlocks/safe",
     # Казна Safe DAO посуточно до сентября 2030, здесь — суммой за месяц.
     "circ": ("2026-09-28", 775_307_296),
     "staked": ("2026-09-28", 40_350_031),  # контракт блокировки SAFE
     "plan": [("m", 1, "2026-10", "2030-09", 3_646_133, "treasury")]},
    {"s": "RED", "n": "RedStone",
     "src": "https://defillama.com/unlocks/redstone-finance",
     # Посуточно, здесь — суммой за месяц.
     "circ": ("2026-09-28", 526_779_233),
     "plan": [("m", 1, "2026-10", "2027-08", 17_606_141, "investors"),
              ("m", 1, "2026-10", "2027-08", 5_547_718, "community"),
              ("m", 1, "2026-10", "2028-02", 2_914_911, "foundation"),
              ("m", 1, "2026-10", "2029-02", 5_554_745, "team")]},
    {"s": "ZETA", "n": "ZetaChain",
     "src": "https://defillama.com/unlocks/zetachain",
     # 2-го числа: команде и покупателям до января 2027, фондам роста и
     # казне до января 2028; награды валидаторам — из готовой доли.
     "circ": ("2026-09-28", 1_607_083_333),
     "staked": ("2026-09-28", 399_288_187),  # staking/pool
     "apy": ("2026-09-29", 10.39),  # StakingRewards
     "plan": [("m", 2, "2026-10", "2027-01", 13_125_000, "team"),
              ("m", 2, "2026-10", "2027-01", 9_333_333, "investors"),
              ("m", 2, "2026-10", "2027-07", 2_625_000, "community"),
              ("m", 2, "2026-10", "2028-01", 5_250_000, "community"),
              ("m", 2, "2026-10", "2028-01", 12_833_333, "treasury"),
              ("m", 2, "2026-10", "2028-02", 1_093_750, "community"),
              ("m", 1, "2026-10", "2028-01", 4_375_453, "community")]},
    {"s": "SPK", "n": "Spark",
     "src": "https://defillama.com/unlocks/spark",
     # Команде посуточно до июня 2029, ~25 млн в месяц; доля фарминга
     # раздаётся без графика.
     "circ": ("2026-09-28", 3_352_097_962),
     "staked": ("2026-08-12", 633_500_000),  # итог 4-го сезона Spark Points
     "plan": [("m", 1, "2026-10", "2029-06", 24_996_350, "team")]},
    {"s": "AXL", "n": "Axelar",
     "src": "https://defillama.com/unlocks/axelar-network",
     # Хвост выдач команде до декабря 2026. Инфляция сети сейчас нулевая:
     # mint/annual_provisions = 0, выпуск стоит на 1,2557 млрд.
     "circ": ("2026-09-28", 1_245_232_247),
     "staked": ("2026-09-28", 298_734_126),  # staking/pool
     "apy": ("2026-09-29", 0.0),  # инфляция сети 0 — платят только комиссии
     "plan": [("m", 1, "2026-10", "2026-12", 3_541_958, "team")]},
    {"s": "GAS", "n": "Neo GAS",
     "src": "https://neo.org/blog/details/4336?language=en",
     # С 27.04.2026 — 1 GAS за блок раз в 3 секунды: 28 800 GAS в сутки.
     "circ": ("2026-09-28", 65_093_581),
     "staked": None,  # стейкают NEO, GAS — награда
     "plan": [("m", 1, "2026-10", None, 876_672, "emission")]},
    {"s": "ZANO", "n": "Zano",
     "src": "https://docs.zano.org/docs/learn/emission/",
     "est": True,
     # 1 ZANO за блок, блок в минуту — ~43,8 тыс. в месяц; комиссии
     # сжигаются. В сентябре 2026 сеть откатывали из-за ошибки выпуска.
     "circ": ("2026-09-28", 15_433_475),
     "plan": [("m", 1, "2026-10", None, 43_830, "emission")]},
    {"s": "KSM", "n": "Kusama",
     "src": "https://wiki.polkadot.com/kusama/kusama-inflation/",
     "est": True,
     # Инфляция ~10% в год — стейкерам и казне; снижение до 5% пока только
     # предложено.
     "circ": ("2026-09-28", 18_901_962),
     "staked": ("2026-09-28", 8_760_000),  # StakingRewards
     "apy": ("2026-09-29", 15.38),  # StakingRewards
     "plan": [("m", 1, "2026-10", None, 157_500, "emission")]},
    {"s": "DGB", "n": "DigiByte",
     "src": "https://github.com/DigiByte-Core/digibyte/wiki/Technical-Specifications",
     "est": True,
     # ~251 DGB за блок раз в 15 секунд, награда падает на 1% в месяц;
     # потолок 21 млрд — к 2035-му.
     "circ": ("2026-09-28", 18_492_173_119),
     "staked": None,  # майнинг
     "plan": _decaying("2026-10", 36, 44_000_000, 0.99)},
    {"s": "LPT", "n": "Livepeer",
     "src": "https://docs.livepeer.org/v2/delegators/concepts/purpose",
     "est": True,
     # Инфляция за раунд подстраивается под долю в стейкинге: при ~52% —
     # около 25% в год, ~1 млн LPT в месяц.
     "circ": ("2026-09-28", 49_688_955),
     "staked": ("2026-09-28", 29_664_650),  # getTotalBonded
     "apy": ("2026-09-29", 42.93),  # StakingRewards
     "plan": [("m", 1, "2026-10", None, 1_000_000, "emission")]},
    {"s": "TFUEL", "n": "Theta Fuel",
     "src": "https://coinmarketcap.com/cmc-ai/theta-fuel/price-prediction/",
     "est": True,
     # Награды валидаторам, стражам и узлам — ~5% в год, часть комиссий
     # сжигается.
     "circ": ("2026-09-28", 7_481_082_518),
     "staked": ("2026-09-28", 2_515_063_854),  # стейк узлов Elite Edge
     "plan": [("m", 1, "2026-10", None, 31_000_000, "emission")]},
    {"s": "VTHO", "n": "VeThor",
     "src": "https://docs.vechain.org/introduction-to-vechain/dual-token-economic-model/vethor-vtho",
     "est": True,
     # После Hayabusa (декабрь 2025) VTHO даёт только стейкинг VET — вдвое
     # меньше прежних 0,000432 на VET в сутки, ~6,8 млрд в год.
     "circ": ("2026-09-28", 103_319_399_588),
     "staked": None,  # VTHO даёт стейкинг VET, сам не стейкается
     "plan": [("m", 1, "2026-10", None, 565_000_000, "emission")]},
    {"s": "ASTR", "n": "Astar",
     "src": "https://docs.astar.network/docs/use/how-to-guides/faq/tokenomics-3.0/",
     "est": True,
     # Токеномика 3.0: с начала 2026 выпуск за блок падает на 4·10⁻⁸ каждый
     # блок (−19% в год), потолок ~10 млрд. Сейчас ~17,5 млн в месяц.
     "circ": ("2026-09-28", 8_769_675_522),
     "plan": _decaying("2026-10", 36, 17_500_000, 0.9826)},
    {"s": "CKB", "n": "Nervos Network",
     "src": "https://api.explorer.nervos.org/api/v1/statistics",
     "est": True,
     # Основной выпуск 2,1 млрд в год, вдвое меньше каждые 8760 эпох:
     # сейчас эпоха 15 014, следующее снижение (17 520) — около ноября 2027.
     # Вторичный выпуск 1,344 млрд возмещает вкладчикам NervosDAO и сюда
     # не входит.
     "circ": ("2026-09-28", 49_604_341_407),
     "staked": ("2026-09-28", 8_119_502_271),  # вклады NervosDAO
     "apy": ("2026-09-29", 2.0),  # NervosDAO, estimated_apc
     "plan": [("m", 1, "2026-10", "2027-10", 175_000_000, "emission"),
              ("m", 1, "2027-11", None, 87_500_000, "emission")]},
    {"s": "ROSE", "n": "Oasis",
     "src": "https://docs.oasis.io/general/oasis-network/token-metrics-and-distribution/",
     # Раз в квартал 18-го: 12,5 млн стратегическим партнёрам, 18,5 млн
     # сообществу, 25 млн фонду — до ноября 2030. Награды стейкинга — из
     # готового резерва.
     "circ": ("2026-09-28", 8_041_437_564),
     "staked": ("2026-09-28", 2_544_007_672),  # Oasis Nexus
     "plan": [("o", d, 12_500_000, "investors") for d in _every("2026-11-18", 17)] +
             [("o", d, 18_500_000, "community") for d in _every("2026-11-18", 17)] +
             [("o", d, 25_000_000, "foundation") for d in _every("2026-11-18", 17)]},
    {"s": "W", "n": "Wormhole",
     "src": "https://wormhole.com/blog/wormhole-announces-w-token-2-0-upgrade",
     "est": True,
     # W 2.0: с 03.10.2025 вместо годовых отсечек — раз в две недели
     # (~50,4 млн в марте 2026). Остатка 3,47 млрд хватает до середины 2029.
     "circ": ("2026-09-28", 6_528_430_531),
     "plan": [("m", 3, "2026-10", "2029-06", 50_410_000, "mixed"),
              ("m", 17, "2026-10", "2029-06", 50_410_000, "mixed")]},
    {"s": "LINEA", "n": "Linea",
     "src": "https://docs.linea.build/network/overview/tokenomics",
     "est": True,
     # Фонд экосистемы 75% — за 10 лет, в первые годы ~10% выпуска в год, к
     # десятому году 2%. С запуска 10.09.2025 оборот вырос с 22% до 34%.
     # Доля Consensys 15% заперта на пять лет — до сентября 2030.
     "circ": ("2026-09-28", 24_527_101_521),
     "staked": None,  # стейкинга нет
     "plan": [("m", 10, "2026-10", "2027-08", 600_000_000, "community"),
              ("m", 10, "2027-09", "2028-08", 480_000_000, "community"),
              ("m", 10, "2028-09", "2029-08", 360_000_000, "community")]},
    {"s": "GPS", "n": "GoPlus Security",
     "src": "https://cryptodaily.co.uk/2026/07/goplus-gps-unlock-utility-before-supply",
     "est": True,
     # Запуск 16.01.2025. Выдачи 16-го числа, в июле 2026 — 163,9 млн
     # (команда, инвесторы, экосистема); остатка 4,06 млрд хватает до 2028.
     "circ": ("2026-09-28", 5_937_088_889),
     "plan": [("m", 16, "2026-10", "2028-10", 163_875_000, "mixed")]},
    {"s": "ALLO", "n": "Allora",
     "src": "https://www.allora.network/blog/the-allora-foundation-unveils-allo-tokenomics-for-the-allora-network",
     # Доли и сроки — из объявления фонда; объём эмиссии сети — оценка.
     # Запуск 11.11.2025. Инвесторам 31,05% и команде 17,5%: через год
     # треть, остальное 24 месяца. Фонду и экосистеме — остаток за 2 года.
     # Эмиссия сети 21,45% с халвингами, как у биткоина.
     "circ": ("2026-09-28", 250_222_763),
     "plan": [("o", "2026-11-11", 102_465_000, "investors"),
              ("o", "2026-11-11", 57_750_000, "team"),
              ("m", 11, "2026-12", "2028-11", 8_668_000, "investors"),
              ("m", 11, "2026-12", "2028-11", 4_886_000, "team"),
              ("m", 11, "2026-10", "2027-11", 1_844_000, "foundation"),
              ("m", 11, "2026-10", "2027-11", 1_844_000, "community"),
              ("m", 1, "2026-10", None, 2_230_000, "emission", "est")]},
    {"s": "ESP", "n": "Espresso",
     "src": "https://paragraph.com/@espressofndn/esp-introducing-the-espresso-token",
     # По объявлению фонда. Запуск 12.02.2026, 3,59 млрд. Команде 27,36% и
     # инвесторам 14,32%: год заморозки, четверть на отсечке, дальше 1/48 в
     # месяц. Бонусы стейкинга 3,01% копятся 2 года и выходят на 3-м, 12-м и
     # 24-м месяце; стартовой площадке 1% — половина через год, дальше 1/24
     # в месяц; фонду 15% — 6 лет. Стимулы 24,81% (6 лет) — оценка.
     "circ": ("2026-09-28", 690_942_644),
     "plan": [("o", "2027-02-12", 245_563_000, "team"),
              ("o", "2027-02-12", 128_522_000, "investors"),
              ("o", "2027-02-12", 17_950_000, "community"),
              ("m", 12, "2027-03", "2030-02", 20_463_000, "team"),
              ("m", 12, "2027-03", "2030-02", 10_710_000, "investors"),
              ("m", 12, "2027-03", "2028-02", 1_495_833, "community"),
              ("o", "2027-02-12", 40_522_500, "community"),
              ("o", "2028-02-12", 54_030_000, "community"),
              ("m", 12, "2026-10", "2032-02", 12_370_000, "community", "est"),
              ("m", 12, "2026-10", "2032-02", 7_479_000, "foundation")]},
    {"s": "NXPC", "n": "NEXPACE",
     "src": "https://docs.nexpace.io/tokenomics/nxpc/unlocked-supply-schedule",
     "est": True,
     # 80% выпуска выходит по функции предложения циклами; с 17 по 28
     # сентября 2026 оборот вырос с 305,8 до 309,4 млн — ~9,8 млн в месяц.
     "circ": ("2026-09-28", 309_371_092),
     "plan": [("m", 1, "2026-10", None, 9_800_000, "community")]},
    {"s": "CHIP", "n": "USD.AI",
     "src": "https://docs.usd.ai/governance/tokenomics",
     # По документам USD.AI (сверено 29.09.2026). Запуск весной 2026, 10 млрд.
     # Инвесторам 29,6% и команде 23,5%: год
     # заморозки, на отсечке треть, остальное 24 месяца. Стимулы 27,5% и
     # резерв 19,5% — без графика.
     "circ": ("2026-09-28", 2_000_000_000),
     "plan": [("o", "2027-04-21", 976_800_000, "investors"),
              ("o", "2027-04-21", 775_500_000, "team"),
              ("m", 21, "2027-05", "2029-04", 82_630_000, "investors"),
              ("m", 21, "2027-05", "2029-04", 65_600_000, "team")]},
    {"s": "US", "n": "Talus",
     "src": "https://app.tokenomics.com/tokenomics/talus-network/unlocks",
     # Запуск 11.12.2025, выдачи 11-го числа. По документам Talus Foundation:
     # участникам 22% — год отсечки и 36 месяцев, инвесторам 20,5% — год и
     # 24 месяца. Сообщество 30% и фонд 20% — линейно 36 месяцев, но долю на
     # запуске документы не называют — 92,23 млн в месяц по сводкам, оценка.
     "circ": ("2026-09-28", 2_912_441_177),
     "plan": [("m", 11, "2026-10", "2028-12", 92_230_000, "community", "est"),
              ("m", 11, "2027-01", "2029-12", 61_111_111, "team"),
              ("m", 11, "2027-01", "2028-12", 85_416_667, "investors")]},
    {"s": "YZY", "n": "YZY",
     "src": "https://tokenomist.ai/yzy",
     "est": True,
     # 70% у Yeezy Investments тремя долями. 16.08.2026 вышло 120,8 млн
     # (12,5 + 8,33 + 100 млн); дальше помесячно 15-го до 2027-го.
     "circ": ("2026-09-28", 298_963_598),
     "staked": None,  # стейкинга нет
     "plan": [("m", 15, "2026-10", "2027-08", 12_500_000, "team"),
              ("m", 15, "2026-10", "2027-08", 8_333_333, "team")]},
    {"s": "ADI", "n": "ADI",
     "src": "https://docs.adi.foundation/adi-token/adi-tokenomics-overview",
     # Доли, отсечки и сроки — из документов ADI Foundation (сверено 29.09.2026).
     # Запуск 09.12.2025, 1 млрд, выдачи 9-го числа. Сообществу 35% — 72
     # месяца, казне 25% — 108 месяцев; команде 10%, инвесторам 12% и
     # партнёрам 10% — год заморозки и 72 месяца. Сводки пишут оборот 9,4
     # млн; по графику — ~123 млн.
     "circ": ("2026-09-28", 123_000_000),
     "plan": [("m", 9, "2026-10", "2031-12", 4_861_111, "community"),
              ("m", 9, "2026-10", "2034-12", 2_314_815, "treasury"),
              ("m", 9, "2026-12", "2032-11", 1_388_889, "team"),
              ("m", 9, "2026-12", "2032-11", 1_666_667, "investors"),
              ("m", 9, "2026-12", "2032-11", 1_388_889, "mixed")]},
    {"s": "RE", "n": "Re",
     "src": "https://re.xyz/insights/re-tge-launch",
     "est": True,
     # Запуск 18.06.2026, 1 млрд. Экосистеме — остаток 340,4 млн за 48
     # месяцев; команде 20% и инвесторам 17% — год заморозки и 36 месяцев.
     "circ": ("2026-09-28", 159_600_000),
     "plan": [("m", 18, "2026-10", "2030-06", 7_091_667, "community"),
              ("m", 18, "2027-07", "2030-06", 5_555_556, "team"),
              ("m", 18, "2027-07", "2030-06", 4_722_222, "investors")]},
    # --- места 401-500 ---
    {"s": "BABY", "n": "Babylon",
     "src": "https://defillama.com/unlocks/babylon-protocol",
     # Посуточно, здесь — суммой за месяц: разработке и экосистеме до марта 2028,
     # инвесторам, команде и советникам до марта 2029; инфляция 8% в год стейкерам.
     "circ": ("2026-09-28", 4_624_895_730),
     "plan": [("m", 1, "2026-10", "2028-03", 56_216_142, "treasury"),
              ("m", 1, "2026-10", "2028-03", 56_216_142, "community"),
              ("m", 1, "2026-10", "2029-03", 74_121_122, "investors"),
              ("m", 1, "2026-10", "2029-03", 36_453_011, "team"),
              ("m", 1, "2026-10", "2029-03", 8_505_703, "team"),
              ("m", 1, "2026-10", None, 75_006_160, "emission")]},
    {"s": "CFG", "n": "Centrifuge",
     "src": "https://defillama.com/unlocks/centrifuge",
     # Посуточно: стимулы до марта 2029, команде до февраля 2030; инфляция ~1,8 млн в месяц.
     "circ": ("2026-09-28", 380_384_016),
     "plan": [("m", 1, "2026-10", "2029-03", 2_566_610, "community"),
              ("m", 1, "2026-10", "2030-02", 1_939_589, "team"),
              ("m", 1, "2026-10", None, 1_800_000, "emission")]},
    {"s": "BLUR", "n": "Blur",
     "src": "https://defillama.com/unlocks/blur",
     # Хвост посуточных выдач до 13.02.2027: казне сообщества, команде, инвесторам.
     "circ": ("2026-09-28", 2_898_150_387),
     "plan": [("m", 1, "2026-10", "2027-02", 9_751_009, "community"),
              ("m", 1, "2026-10", "2027-02", 7_550_781, "team"),
              ("m", 1, "2026-10", "2027-02", 4_700_486, "investors")]},
    {"s": "CELO", "n": "Celo",
     "src": "https://defillama.com/unlocks/celo",
     # Операционные гранты 2-го числа до апреля 2030; вторая половина начального
     # резерва — 31.03.2030. Награды стейкинга — из готового резерва.
     "circ": ("2026-09-28", 606_869_634),
     "plan": [("m", 2, "2026-10", "2030-04", 208_333, "foundation"),
              ("o", "2030-03-31", 60_000_000, "treasury")]},
    {"s": "DEEP", "n": "DeepBook",
     "src": "https://defillama.com/unlocks/deepbook",
     # Посуточно: инвесторам и ранним участникам до октября 2027, Mysten Labs до
     # октября 2028, сообществу до октября 2031.
     "circ": ("2026-09-28", 2_500_000_000),
     "plan": [("m", 1, "2026-10", "2027-09", 30_259_553, "investors"),
              ("m", 1, "2026-10", "2027-09", 20_820_793, "team"),
              ("m", 1, "2026-10", "2028-09", 18_751_540, "team"),
              ("m", 1, "2026-10", "2031-09", 56_832_444, "community")]},
    {"s": "ALT", "n": "AltLayer",
     "src": "https://defillama.com/unlocks/altlayer",
     # 27-го числа: инвесторам до декабря 2026, советникам до января 2027,
     # команде, экосистеме, казне и разработке до декабря 2027.
     "circ": ("2026-09-28", 7_367_187_496),
     "plan": [("m", 27, "2026-10", "2026-12", 64_250_000, "investors"),
              ("m", 27, "2026-10", "2027-01", 16_680_000, "team"),
              ("m", 27, "2026-10", "2027-12", 36_444_444, "team"),
              ("m", 27, "2026-10", "2027-12", 29_166_667, "community"),
              ("m", 27, "2026-10", "2027-12", 52_250_000, "treasury"),
              ("m", 27, "2026-10", "2027-12", 41_305_556, "foundation")]},
    {"s": "RHEA", "n": "Rhea Finance",
     "src": "https://defillama.com/unlocks/rhea-finance",
     # Команде и советникам посуточно до июля 2028; остальное без графика.
     "circ": ("2026-09-28", 412_070_409),
     "plan": [("m", 1, "2026-10", "2028-07", 3_934_195, "team")]},
    {"s": "ARX", "n": "Arcium",
     "src": "https://defillama.com/unlocks/arcium",
     # Всё начинается с 22.06.2027 и идёт посуточно: ангелам до декабря 2028,
     # ранним инвесторам и валидаторам до июня 2029, команде до сентября 2029,
     # экосистеме и сообществу до декабря 2030.
     "circ": ("2026-09-28", 208_831_342),
     "plan": [("m", 1, "2027-07", "2028-12", 3_110_657, "investors"),
              ("m", 1, "2027-07", "2029-06", 11_284_870, "investors"),
              ("m", 1, "2027-07", "2029-06", 2_207_004, "community"),
              ("m", 1, "2027-07", "2029-09", 7_813_674, "team"),
              ("m", 1, "2027-07", "2030-12", 2_777_156, "community"),
              ("m", 1, "2027-07", "2030-12", 1_855_236, "community")]},
    {"s": "BARD", "n": "Lombard",
     "src": "https://defillama.com/unlocks/lombard",
     # Посуточно: экосистеме до сентября 2027, фонду до сентября 2028, инвесторам
     # и команде до сентября 2029.
     "circ": ("2026-09-28", 363_750_000),
     "plan": [("m", 1, "2026-10", "2027-08", 5_942_055, "community"),
              ("m", 1, "2026-10", "2028-08", 4_374_361, "foundation"),
              ("m", 1, "2026-10", "2029-08", 5_554_745, "investors"),
              ("m", 1, "2026-10", "2029-08", 6_943_431, "team")]},
    {"s": "0G", "n": "0G",
     "src": "https://0g.ai/blog/how-0g-unlocks-token-release-schedule-and-vesting-explained",
     # Команда и инвесторы — по блогу 0G; срок сообщества там «24–36 месяцев» — оценка.
     # Запуск 22.09.2025. Команде и инвесторам 44% — год заморозки и 36 месяцев;
     # сообществу — остаток 62% его доли за 24–36 месяцев.
     "circ": ("2026-09-28", 213_199_722),
     "plan": [("m", 22, "2026-10", "2029-09", 12_222_222, "mixed"),
              ("m", 22, "2026-10", "2029-03", 11_600_000, "community", "est")]},
    {"s": "AZTEC", "n": "Aztec",
     "src": "https://app.tokenomics.com/tokenomics/aztec/unlocks",
     "est": True,
     # Запуск 12.02.2026. 12.02.2027 — 1,92 млрд; остаток ~5,04 млрд помесячно до
     # января 2029.
     "circ": ("2026-09-28", 2_944_914_100),
     "plan": [("o", "2027-02-12", 1_916_695_455, "mixed"),
              ("m", 12, "2027-03", "2029-01", 219_300_000, "mixed")]},
    {"s": "HOLO", "n": "Holoworld",
     "src": "https://cryptorank.io/price/holoworld/vesting",
     # По документам Holoworld, запуск 11.09.2025, 2,048 млрд: инвесторам
     # 13,46% и советникам 3,5% — год отсечки и 3 года; участникам 15,6% —
     # год и 4 года; росту сообщества 20,93% — 15% сразу, остальное 4 года
     # после 3 месяцев. Фонду 18,4% — 38 месяцев после полугода, но долю на
     # запуске документы не называют — оценка.
     "circ": ("2026-09-28", 786_778_769),
     "plan": [("m", 11, "2026-10", "2029-09", 7_657_000, "investors"),
              ("m", 11, "2026-10", "2030-09", 6_656_000, "team"),
              ("m", 11, "2026-10", "2029-09", 1_991_000, "team"),
              ("m", 11, "2025-12", "2029-11", 7_591_000, "community"),
              ("m", 11, "2026-03", "2029-04", 9_917_000, "foundation", "est")]},
    {"s": "HUMA", "n": "Huma Finance",
     "src": "https://tokenomist.ai/huma-finance",
     # По блогу Huma: команде 19,3% и инвесторам 20,6% — блокировка 18 месяцев
     # (продлена в апреле 2026), потом 12 равных квартальных выдач до конца
     # 2029. Казне 11,1% — 1% на запуске, остальное восемью кварталами; с
     # запуска оборот не менялся (17,33%), так что начало — оценка.
     "circ": ("2026-09-28", 1_733_333_333),
     "plan": [("o", d, 160_833_333, "team") for d in _every("2027-02-26", 12)] +
             [("o", d, 171_666_667, "investors") for d in _every("2027-02-26", 12)] +
             [("o", d, 137_362_500, "treasury", "est") for d in _every("2026-11-26", 8)]},
    {"s": "ACU", "n": "Acurast",
     "src": "https://acurast.medium.com/acurast-tokenomics-fueling-decentralized-compute-with-acu-be4f33632f41",
     # По блогу Acurast. Запуск в ноябре 2025. Операционным 11,5% и казне 24%
     # — 3 месяца и 24 месяца; активации сообщества 5% и ранним инвесторам
     # 6,5% — 24 месяца; команде 24% — полгода и 36.
     "circ": ("2026-09-28", 395_846_264),
     "plan": [("m", 1, "2026-10", "2028-01", 4_791_667, "foundation"),
              ("m", 1, "2026-10", "2028-01", 10_000_000, "treasury"),
              ("m", 1, "2026-10", "2027-10", 2_083_333, "community"),
              ("m", 1, "2026-10", "2029-04", 6_666_667, "team"),
              ("m", 1, "2026-10", "2027-10", 2_708_333, "investors")]},
    {"s": "RAVE", "n": "RaveDAO",
     "src": "https://ravedao.gitbook.io/ravedao-whitepaper/readme/ravedao-tokenomics/token-distribution-schedule",
     # Запуск 12.12.2025. С 12.12.2026 — 36 выдач 12-го: сообществу 30%,
     # команде 20%, фонду 6%, ранним 5%, экосистеме — остаток 15,97%.
     "circ": ("2026-09-28", 270_224_999),
     "plan": [("m", 12, "2026-12", "2029-11", 8_333_333, "community"),
              ("m", 12, "2026-12", "2029-11", 5_555_556, "team"),
              ("m", 12, "2026-12", "2029-11", 1_666_667, "foundation"),
              ("m", 12, "2026-12", "2029-11", 1_388_889, "investors"),
              ("m", 12, "2026-12", "2029-11", 4_436_111, "community")]},
    {"s": "IO", "n": "io.net",
     "src": "https://tokenomist.ai/io",
     "est": True,
     # Выдачи 11-го числа, в ноябре 2026 — 2,11 млн; награды GPU с июня 2026
     # платит движок IDE из готовой доли 300 млн под заработок сети.
     "circ": ("2026-09-28", 397_416_158),
     "plan": [("m", 11, "2026-10", "2030-06", 2_110_000, "mixed")]},
    {"s": "QUBIC", "n": "Qubic",
     "src": "https://qubic.org/blog-detail/qubic-second-halving-epoch-227",
     "est": True,
     # 1 трлн в неделю, с эпохи 227 (19.08.2026) 77,5% сжигается — чистыми
     # 225 млрд в неделю, ~978 млрд в месяц.
     "circ": ("2026-09-28", 143_181_989_857_234),
     "plan": [("m", 1, "2026-10", None, 978_000_000_000, "emission")]},
    {"s": "FLOW", "n": "Flow",
     "src": "https://www.flow.com/token-distribution",
     "est": True,
     # Награды стейкинга минус комиссии: ~1,47 млн FLOW в неделю.
     "circ": ("2026-09-28", 1_691_717_261),
     "plan": [("m", 1, "2026-10", None, 6_390_000, "emission")]},
    {"s": "DUSK", "n": "Dusk",
     "src": "https://docs.dusk.network/learn/tokenomics/",
     "est": True,
     # 500 млн за 36 лет с мейннета 07.01.2025, вдвое меньше каждые 4 года:
     # первые четыре — ~5,2 млн в месяц.
     "circ": ("2026-09-28", 606_341_711),
     "plan": [("m", 1, "2026-10", "2028-12", 5_208_333, "emission"),
              ("m", 1, "2029-01", None, 2_604_167, "emission")]},
    {"s": "SC", "n": "Siacoin",
     "src": "https://docs.sia.tech/miscellaneous/siacoin-total-supply",
     # 30 тыс. SC майнеру и 30 тыс. фонду за блок, блок в 10 минут.
     "circ": ("2026-09-28", 49_751_295_000),
     "plan": [("m", 1, "2026-10", None, 263_000_000, "emission")]},
    {"s": "POLYX", "n": "Polymesh",
     "src": "https://polymesh.network/polyx",
     # Выпуск перешёл на фиксированные 140 млн POLYX в год.
     "circ": ("2026-09-28", 1_323_427_329),
     "plan": [("m", 1, "2026-10", None, 11_666_667, "emission")]},
    {"s": "CCD", "n": "Concordium",
     "src": "https://docs.concordium.com/en/mainnet/learn/tokenomics.html",
     # Выпуск 4% в год от 14,68 млрд: 90% стейкерам, 10% фонду.
     "circ": ("2026-09-28", 12_731_673_653),
     "plan": [("m", 1, "2026-10", None, 48_900_000, "emission")]},
    {"s": "ENJ", "n": "Enjin Coin",
     "src": "https://enjin.subscan.io/",
     # Инфляция релейчейна 4,89% в год от 2,03 млрд.
     "circ": ("2026-09-28", 2_003_953_700),
     "staked": ("2026-09-29", 458_062_000),  # Subscan: 22,67% выпуска
     "plan": [("m", 1, "2026-10", None, 8_260_000, "emission")]},
    {"s": "PHA", "n": "Phala",
     "src": "https://ownyourmind.ai/projects/phala/",
     "est": True,
     # Майнинг: 720 тыс. PHA в сутки на старте, на четверть меньше каждые 180
     # дней — сейчас ~1,2 млн в месяц.
     "circ": ("2026-09-28", 857_128_884),
     "plan": _decaying("2026-10", 36, 1_200_000, 0.9526)},
    {"s": "CTC", "n": "Creditcoin",
     "src": "https://creditcoin.subscan.io/",
     "est": True,
     # Инфляция ~4% в год — награды стейкинга.
     "circ": ("2026-09-28", 549_564_264),
     "plan": [("m", 1, "2026-10", None, 1_830_000, "emission")]},
    {"s": "QRL", "n": "QRL",
     "src": "https://docs.theqrl.org/build/fundamentals/qrl-emission/",
     "est": True,
     # Экспоненциальный спад на 200 лет, после QIP-16 на 60% меньше: ~1,8 QRL
     # за блок раз в минуту.
     "circ": ("2026-09-28", 78_392_960),
     "plan": [("m", 1, "2026-10", None, 77_700, "emission")]},
    {"s": "SN120", "n": "Affine (Bittensor SN120)",
     "src": "https://docs.learnbittensor.org/learn/emissions",
     "est": True,
     # Как у всех подсетей: ~1 альфа за блок участникам, ~219 тыс. в месяц.
     "circ": ("2026-09-28", 4_173_980),
     "plan": [("m", 1, "2026-10", None, 219_000, "emission")]},
    {"s": "SN44", "n": "Score (Bittensor SN44)",
     "src": "https://docs.learnbittensor.org/learn/emissions",
     "est": True,
     # Как у всех подсетей: ~1 альфа за блок участникам, ~219 тыс. в месяц.
     "circ": ("2026-09-28", 5_574_219),
     "plan": [("m", 1, "2026-10", None, 219_000, "emission")]},
    {"s": "SN53", "n": "EfficientFrontier (Bittensor SN53)",
     "src": "https://docs.learnbittensor.org/learn/emissions",
     "est": True,
     # Как у всех подсетей: ~1 альфа за блок участникам, ~219 тыс. в месяц.
     "circ": ("2026-09-28", 5_572_639),
     "plan": [("m", 1, "2026-10", None, 219_000, "emission")]},
    # --- Граница первых 500: CoinGecko отсюда недоступен, места 493 и 495–500
    # неизвестны точно — взята вся полоса вокруг (CoinPaprika, 45–58 млн).
    {"s": "MEGA", "n": "MegaETH",
     "src": "https://www.megaeth.com/token",
     "est": True,
     # Запуск 30.04.2026, 10 млрд. 53% выходят по KPI сети — без дат. По
     # времени: остаток раунда Fluffle 30.10.2026; раунд Echo — 125 млн через
     # год и 36 месяцев; команде и инвесторам — год отсечки и 3 года
     # (график выдач DefiLlama по документам; с оборотом сходится не вполне).
     "circ": ("2026-09-29", 1_129_792_788),
     "plan": [("o", "2026-10-30", 20_833_333, "community"),
              ("o", "2027-04-30", 125_000_000, "investors"),
              ("m", 28, "2027-05", "2030-04", 7_638_889, "investors"),
              ("m", 28, "2027-05", "2030-04", 26_385_036, "team"),
              ("m", 28, "2027-05", "2030-04", 40_827_372, "investors")]},
    {"s": "PROVE", "n": "Succinct",
     "src": "https://cryptoslate.com/a-massive-100-million-prove-tokens-unlock-today-but-razor-thin-exchange-liquidity-reveals-a-market-completely-unprepared-for-a-51-supply-shock/",
     "est": True,
     # Запуск 05.08.2025, 1 млрд. Участникам 29,5% и инвесторам 10,5%: четверть
     # через год (05.08.2026, 100 млн — уже вышло), остальное равномерно; срок
     # (36 месяцев) фонд не публикует — оценка. Экосистема — без графика.
     "circ": ("2026-09-29", 195_000_000),
     "plan": [("m", 5, "2026-10", "2029-08", 6_145_833, "team"),
              ("m", 5, "2026-10", "2029-08", 2_187_500, "investors")]},
    {"s": "MOCA", "n": "Moca Network",
     "src": "https://tokenomist.ai/mocaverse",
     "est": True,
     # Линейно (сложено по месяцам на 10-е): стратегическим партнёрам — до
     # января 2027, участникам запуска — до июля 2027, команде и экосистеме —
     # до июля 2028. С оборотом график сходится не вполне — оценка.
     "circ": ("2026-09-29", 4_233_186_230),
     "plan": [("m", 10, "2026-10", "2027-01", 64_204_195, "investors"),
              ("m", 10, "2026-10", "2027-07", 34_571_490, "mixed"),
              ("m", 10, "2026-10", "2028-07", 35_559_247, "team"),
              ("m", 10, "2026-10", "2028-07", 33_336_794, "foundation")]},
    {"s": "RON", "n": "Ronin",
     "src": "https://docs.roninchain.com/basics/tokenomics",
     "est": True,
     # Ежедневно, здесь по месяцам на 28-е: Sky Mavis и фонд экосистемы — до
     # мая 2028 с плавным снижением; награды стейкинга из готового пула —
     # ~1,9 млн в месяц, на ~6% меньше каждый квартал, до 2031.
     "circ": ("2026-09-29", 772_401_679),
     "plan": [("m", 28, "2026-10", "2027-02", 2_616_322, "team"),
              ("m", 28, "2027-03", "2027-08", 2_504_915, "team"),
              ("m", 28, "2027-09", "2028-02", 2_402_242, "team"),
              ("m", 28, "2028-03", "2028-05", 2_307_619, "team"),
              ("m", 28, "2026-10", "2027-02", 1_375_247, "foundation"),
              ("m", 28, "2027-03", "2027-08", 1_299_630, "foundation"),
              ("m", 28, "2027-09", "2028-02", 1_229_942, "foundation"),
              ("m", 28, "2028-03", "2028-05", 1_176_984, "foundation")]
             + _decaying("2026-10", 36, 1_901_483, 0.9806, 28, "community")},
    {"s": "ARK", "n": "Ark",
     "src": "https://api.ark.io/api/blockchain",
     "est": True,
     # Награда делегатам за блок — новые монеты, ~0,66 млн ARK в месяц;
     # выпуск читается из сети и через неделю заменяет оценку.
     "circ": ("2026-09-29", 199_437_208),
     "plan": [("m", 1, "2026-10", None, 657_000, "emission")]},
    {"s": "CSPR", "n": "Casper",
     "src": "https://api.cspr.live/supply",
     "est": True,
     # Выпуск 8% в год (6% — стейкинг, 2% — экосистема), по данным сети:
     # ~133 млн CSPR в месяц; выпуск читается из сети.
     "circ": ("2026-09-29", 17_294_469_107),
     "plan": [("m", 1, "2026-10", None, 133_300_000, "emission")]},
]
# Выпуск монет книги (CoinPaprika и CoinGecko, 29.09.2026): (всего создано,
# потолок). «Всего» стоит только там, где сверх оборота и выдач по графику
# есть доли без графика — казна, резервы, пулы наград; у сетей с эмиссией
# остаток до потолка — будущий выпуск, а не запертое, и «всего» там нет.
# Потолок нужен для полной оценки (FDV). 0 — неизвестно или не нужно.
# Ручные поправки: потолок DOT 2,1 млрд (референдум 2025), 21 млн у подсетей
# Bittensor — tools/sync-supply.py их не затирает.
# Когда справочник сверяли в последний раз: tools/sync-supply.py --write.
UNLOCK_SUPPLY_AT = "2026-09-29"
UNLOCK_SUPPLY: dict[str, tuple[int, int]] = {
    "ENA": (15_000_000_000, 0),
    "2Z": (0, 10_000_000_000),
    "APT": (0, 2_100_000_000),
    "ARB": (10_000_000_000, 10_000_000_000),
    "STRK": (0, 10_000_000_000),
    "ZK": (21_000_000_000, 21_000_000_000),
    "MON": (0, 100_000_000_000),
    "ONDO": (10_000_000_000, 10_000_000_000),
    "PYTH": (0, 10_000_000_000),
    "HYPE": (955_307_079, 1_000_000_000),
    "SEI": (10_000_000_000, 0),
    "ZRO": (1_000_000_000, 1_000_000_000),
    "JTO": (999_999_768, 0),
    "PUMP": (831_048_929_114, 1_000_000_000_000),
    "SUI": (10_000_000_000, 10_000_000_000),
    "OP": (4_294_967_296, 4_294_967_296),
    "CRO": (0, 100_000_000_000),
    "WLD": (10_000_000_000, 10_000_000_000),
    "ASTER": (8_000_000_000, 8_000_000_000),
    "LIT": (1_000_000_000, 1_000_000_000),
    "MOVE": (10_000_000_000, 10_000_000_000),
    "PENGU": (88_888_888_888, 88_888_888_888),
    "KAITO": (1_000_000_000, 1_000_000_000),
    "TRUMP": (999_999_550, 999_999_993),
    "MANTA": (1_000_000_000, 1_000_000_000),
    "MYX": (1_000_000_000, 1_000_000_000),
    "FF": (0, 10_000_000_000),
    "STABLE": (0, 100_000_000_000),
    "BEAT": (0, 1_000_000_000),
    "RIVER": (100_000_000, 100_000_000),
    "AVNT": (1_000_000_000, 1_000_000_000),
    "DOT": (0, 2_100_000_000),
    "BTC": (0, 21_000_000),
    "XRP": (99_985_622_230, 100_000_000_000),
    "ZEC": (0, 21_000_000),
    "LINK": (1_000_000_000, 1_000_000_000),
    "ADA": (0, 45_000_000_000),
    "BCH": (0, 21_000_000),
    "LTC": (0, 84_000_000),
    "AVAX": (0, 720_000_000),
    "TAO": (0, 21_000_000),
    "KAS": (0, 28_704_026_601),
    "ETC": (0, 210_700_000),
    "PI": (0, 100_000_000_000),
    "NIGHT": (24_000_000_000, 24_000_000_000),
    "FIL": (0, 1_960_598_432),
    "PENDLE": (0, 258_446_028),
    "BSV": (0, 21_000_000),
    "GRT": (0, 10_796_188_903),
    "DASH": (0, 18_900_000),
    "XEC": (0, 21_000_000_000_000),
    "RAIN": (1_142_408_526_966, 1_150_000_000_000),
    "M": (5_419_512_076, 10_000_000_000),
    "BTW": (10_000_000_000, 10_000_000_000),
    "MORPHO": (1_000_000_000, 1_000_000_000),
    "AKE": (100_000_000_000, 100_000_000_000),
    "RAY": (554_999_194, 0),
    "PIEVERSE": (1_000_000_000, 1_000_000_000),
    "GRASS": (0, 1_000_000_000),
    "DRV": (0, 1_000_000_000),
    "KITE": (10_000_000_000, 10_000_000_000),
    "SHFL": (950_696_794, 1_000_000_000),
    "BR": (1_000_000_000, 1_000_000_000),
    "KMNO": (10_000_000_000, 10_000_000_000),
    "AKT": (0, 388_539_008),
    "XCN": (0, 68_892_071_757),
    "CARDS": (1_999_705_634, 2_000_000_000),
    "A": (2_100_000_000, 2_100_000_000),
    "ULTIMA": (0, 100_000),
    "EGLD": (0, 31_415_926),
    "ATH": (42_000_000_000, 42_000_000_000),
    "PLUME": (10_000_000_000, 10_000_000_000),
    "DCR": (0, 21_000_000),
    "PRL": (0, 2_100_000_000),
    "UB": (0, 10_000_000_000),
    "EDGE": (0, 1_000_000_000),
    "MET": (0, 1_000_000_000),
    "VSN": (0, 4_200_000_000),
    "H": (10_000_000_000, 10_000_000_000),
    "SENT": (0, 34_359_738_368),
    "DBR": (10_000_000_000, 10_000_000_000),
    "SOSO": (1_000_000_000, 1_000_000_000),
    "PEAQ": (0, 5_667_620_229),
    "ARKM": (0, 1_000_000_000),
    "SN51": (0, 21_000_000),
    "SN64": (0, 21_000_000),
    "Q": (10_000_000_000, 10_000_000_000),
    "DGAI": (1_000_000_000, 1_000_000_000),
    "HNT": (0, 223_000_000),
    "PROS": (1_000_000_000, 0),
    "WAL": (0, 5_000_000_000),
    "CAP": (10_000_000_000, 10_000_000_000),
    "KNTQ": (1_000_000_000, 1_000_000_000),
    "SAFE": (1_000_000_000, 1_000_000_000),
    "RED": (0, 1_000_000_000),
    "ZETA": (0, 2_100_000_000),
    "SPK": (10_000_000_000, 10_000_000_000),
    "GAS": (0, 100_000_000),
    "DGB": (0, 21_000_000_000),
    "ASTR": (0, 10_000_000_000),
    "ROSE": (10_000_000_000, 10_000_000_000),
    "W": (10_000_000_000, 10_000_000_000),
    "LINEA": (72_009_990_000, 72_009_990_000),
    "GPS": (0, 10_000_000_000),
    "ALLO": (0, 1_000_000_000),
    "ESP": (0, 3_590_000_000),
    "NXPC": (1_000_000_000, 1_000_000_000),
    "CHIP": (10_000_000_000, 10_000_000_000),
    "US": (10_000_000_000, 10_000_000_000),
    "YZY": (999_999_989, 1_000_000_000),
    "ADI": (999_999_999, 999_999_999),
    "RE": (1_000_000_000, 1_000_000_000),
    "BLUR": (0, 3_000_000_000),
    "CELO": (1_000_000_000, 1_000_000_000),
    "DEEP": (10_000_000_000, 10_000_000_000),
    "ALT": (0, 10_000_000_000),
    "RHEA": (999_199_423, 1_000_000_000),
    "ARX": (0, 1_000_000_000),
    "BARD": (1_000_000_000, 1_000_000_000),
    "AZTEC": (10_350_000_000, 10_350_000_000),
    "HOLO": (2_048_000_000, 2_048_000_000),
    "HUMA": (10_000_000_000, 10_000_000_000),
    "ACU": (1_030_549_198, 0),
    "RAVE": (0, 1_000_000_000),
    "IO": (799_999_953, 800_000_000),
    "QUBIC": (0, 200_000_000_000_000),
    "DUSK": (0, 1_000_000_000),
    "PHA": (0, 1_000_000_000),
    "QRL": (0, 105_000_000),
    "SN120": (0, 21_000_000),
    "SN44": (0, 21_000_000),
    "SN53": (0, 21_000_000),
}

# Эмиссия — новые монеты сети (награды стейкинга, блоков), давит на цену так
# же, как разлок. У монет выше она записана строкой «emission»; у остальных
# её нет, и почему — сказано здесь. Новая монета в книге обязана попасть или
# туда, или сюда: это проверяет tools/guard.py.
#
# Код: fixed — весь выпуск создан сразу (награды из готовых долей),
# notyet — эмиссия предусмотрена, но ещё не запущена.
NO_EMISSION = {
    "MEGA": ("fixed", "10 млрд созданы сразу"),
    "PROVE": ("fixed", "1 млрд создан сразу"),
    "MOCA": ("fixed", "8,89 млрд созданы сразу"),
    "RON": ("fixed", "1 млрд создан сразу, награды стейкинга — из готового пула"),
    "ENA": ("fixed", "выпуск 15 млрд создан сразу"),
    "2Z": ("fixed", "валидаторам платят из платы подписчиков, а не выпуском"),
    "ARB": ("fixed", "10 млрд созданы сразу; право DAO на 2% в год не используется"),
    "ZK": ("fixed", "21 млрд под потолком, награды из готовых долей"),
    "ONDO": ("fixed", "10 млрд созданы сразу"),
    "PYTH": ("fixed", "10 млрд созданы сразу"),
    "HYPE": ("fixed", "1 млрд, награды из заранее выделенной доли"),
    "SEI": ("fixed", "награды стейкинга из заранее созданного резерва экосистемы"),
    "ZRO": ("fixed", "1 млрд создан сразу"),
    "JTO": ("fixed", "1 млрд создан сразу"),
    "PUMP": ("fixed", "1 трлн создан сразу"),
    "SUI": ("fixed", "10 млрд созданы сразу, награды из фонда субсидий"),
    "OP": ("notyet", "инфляция 2% в год предусмотрена, но не включена"),
    "XPL": ("notyet", "эмиссия 5% начнётся с внешними валидаторами — ещё не запущена"),
    "CRO": ("fixed", "потолок 100 млрд, резерв уже учтён разлоками"),
    "WLD": ("fixed", "10 млрд созданы сразу"),
    "ASTER": ("fixed", "8 млрд созданы сразу, награды из доли экосистемы"),
    "LIT": ("fixed", "1 млрд создан сразу"),
    "MOVE": ("fixed", "10 млрд созданы сразу"),
    "PENGU": ("fixed", "выпуск создан сразу"),
    "KAITO": ("fixed", "1 млрд создан сразу"),
    "TRUMP": ("fixed", "1 млрд создан сразу"),
    "MANTA": ("fixed", "1 млрд создан сразу"),
    "MYX": ("fixed", "1 млрд создан сразу"),
    "FF": ("fixed", "10 млрд созданы сразу"),
    "STABLE": ("fixed", "100 млрд созданы сразу"),
    "BEAT": ("fixed", "1 млрд создан сразу"),
    "RIVER": ("fixed", "100 млн созданы сразу"),
    "AVNT": ("fixed", "1 млрд создан сразу, награды из доли"),
    "XRP": ("fixed", "100 млрд созданы сразу, выход — только из эскроу Ripple"),
    "LINK": ("fixed", "1 млрд создан сразу, выход — из некотирующихся адресов"),
    "PI": ("fixed", "выход — разблокировка намайненного, отдельной эмиссии нет"),
    "UB": ("fixed", "10 млрд созданы сразу"),
    "EDGE": ("fixed", "1 млрд создан сразу"),
    "MET": ("fixed", "1 млрд создан сразу"),
    "H": ("fixed", "10 млрд созданы сразу"),
    "DBR": ("fixed", "10 млрд созданы сразу"),
    "SOSO": ("fixed", "1 млрд создан сразу"),
    "ARKM": ("fixed", "1 млрд создан сразу"),
    "Q": ("fixed", "10 млрд созданы сразу"),
    "DGAI": ("fixed", "1 млрд создан сразу, узлам — из готовой доли"),
    "PROS": ("fixed", "1 млрд создан сразу"),
    "WAL": ("fixed", "5 млрд созданы сразу"),
    "CAP": ("fixed", "10 млрд созданы сразу"),
    "KNTQ": ("fixed", "1 млрд создан сразу"),
    "SAFE": ("fixed", "1 млрд создан сразу"),
    "RED": ("fixed", "1 млрд создан сразу"),
    "ZETA": ("fixed", "2,1 млрд созданы сразу, награды валидаторам — из доли"),
    "SPK": ("fixed", "10 млрд созданы сразу"),
    "AXL": ("fixed", "инфляция сети выключена: годовой выпуск 0"),
    "ROSE": ("fixed", "10 млрд созданы сразу, награды стейкинга — из резерва"),
    "W": ("fixed", "10 млрд созданы сразу"),
    "LINEA": ("fixed", "72 млрд созданы сразу"),
    "GPS": ("fixed", "10 млрд созданы сразу"),
    "ESP": ("notyet", "выпуск под награды стейкинга предусмотрен, но пока не включён"),
    "NXPC": ("fixed", "1 млрд создан сразу, выход — по функции предложения"),
    "CHIP": ("fixed", "10 млрд созданы сразу"),
    "US": ("fixed", "10 млрд созданы сразу"),
    "YZY": ("fixed", "1 млрд создан сразу"),
    "ADI": ("fixed", "1 млрд создан сразу"),
    "RE": ("fixed", "1 млрд создан сразу, без инфляции"),
    "BLUR": ("fixed", "3 млрд созданы сразу"),
    "CELO": ("fixed", "1 млрд создан сразу, награды — из резерва"),
    "DEEP": ("fixed", "10 млрд созданы сразу"),
    "ALT": ("fixed", "10 млрд созданы сразу"),
    "RHEA": ("fixed", "1 млрд создан сразу"),
    "ARX": ("fixed", "1 млрд создан сразу"),
    "BARD": ("fixed", "1 млрд создан сразу"),
    "0G": ("fixed", "1 млрд создан сразу"),
    "AZTEC": ("fixed", "10,35 млрд созданы сразу"),
    "HOLO": ("fixed", "2,048 млрд созданы сразу"),
    "HUMA": ("fixed", "10 млрд созданы сразу"),
    "ACU": ("fixed", "1 млрд создан сразу"),
    "RAVE": ("fixed", "1 млрд создан сразу"),
    "IO": ("fixed", "800 млн, награды GPU — из готовой доли"),
    "NIGHT": ("fixed", "24 млрд созданы сразу"),
    "RAIN": ("fixed", "выпуск создан сразу"),
    "M": ("fixed", "10 млрд созданы сразу"),
    "BTW": ("fixed", "10 млрд созданы сразу"),
    "MORPHO": ("fixed", "1 млрд создан сразу"),
    "AKE": ("fixed", "100 млрд созданы сразу"),
    "RAY": ("fixed", "выпуск отключён, выход — из резерва наград"),
    "PIEVERSE": ("fixed", "1 млрд создан сразу"),
    "GRASS": ("fixed", "1 млрд создан сразу"),
    "DRV": ("fixed", "выпуск создан сразу"),
    "KITE": ("fixed", "10 млрд созданы сразу"),
    "SHFL": ("fixed", "1 млрд создан сразу"),
    "BR": ("fixed", "1 млрд создан сразу"),
    "KMNO": ("fixed", "10 млрд созданы сразу"),
    "XCN": ("fixed", "выпуск создан сразу"),
    "CARDS": ("fixed", "выпуск создан сразу"),
    "A": ("fixed", "потолок 2,1 млрд, награды из резерва"),
    "ATH": ("fixed", "42 млрд созданы сразу"),
    "PLUME": ("fixed", "10 млрд созданы сразу"),
}
# Проверены по капитализации, но в календарь не попали: ни разлоков, ни
# эмиссии нет, или данных нет, которым можно верить. Держим списком, чтобы
# при проходе по рейтингу было видно, что монета не пропущена, а отсеяна.
#
# Код причины уходит в приложение и там переводится на язык интерфейса:
#   done    — разлоков и эмиссии нет, весь выпуск уже в обороте;
#   burn    — выпуск есть, но сжигание его перекрывает;
#   undated — выдачи бывают, но без дат и объёмов (по решениям компании, DAO);
#   nodata  — надёжного графика не нашли (нет, только в платных сервисах,
#             или цифры расходятся с фактом);
#   pegged  — стейблкоин, фонд или токенизированный актив: выпускается под
#             спрос и гасится при выкупе, разлоков и эмиссии нет.
# Русский текст рядом — пояснение для нас, в приложение он не уходит.
UNLOCK_SKIPPED = {
    "REP": ("done", "11 млн, все в обороте"),
    "XNO": ("done", "выпуск роздан в 2017-м, нового нет"),
    "MOG": ("done", "мем, выпуск в обороте"),
    "NEET": ("done", "мем, выпуск в обороте"),
    "PEOPLE": ("done", "весь выпуск в обороте"),
    "MOODENG": ("done", "мем, выпуск в обороте"),
    "TROLL": ("done", "мем, выпуск в обороте"),
    "MASK": ("done", "100 млн, все в обороте"),
    "WIN": ("done", "почти весь выпуск в обороте, графика нет"),
    "FOLKS": ("undated", "инвесторам, команде и советникам — «12–30 месяцев» без раскладки"),
    "KUB": ("undated", "~21 млн у компании Bitkub, графика выдач нет"),
    "AURORA": ("undated", "~260 млн в казне DAO, выдачи по решениям"),
    "BDCA": ("nodata", "проект не публикует график"),
    "JETT": ("nodata", "проект не публикует график"),
    "FREN PET": ("nodata", "проект не публикует график"),
    "BNB": ("done", "выпуск закончен, раз в квартал сжигание"),
    "LEO": ("done", "без выпуска, выкупы и сжигание"),
    "XLM": ("done", "инфляция отключена в 2019-м"),
    "UNI": ("done", "выдачи закончились в 2024-м, инфляция не включена"),
    "WBT": ("done", "токен биржи, графика выдач нет"),
    "HBAR": ("undated", "казна Совета, ~2,65 млрд: выдачи раз в квартал, план — только на квартал вперёд"),
    "QNT": ("done", "выпуск закончен"),
    "SHIB": ("done", "выпуск закончен, сжигание"),
    "OKB": ("done", "21 млн созданы сразу, выкупы и сжигание"),
    "AAVE": ("done", "выпуск закончен, выкупы"),
    "PEPE": ("done", "выпуск закончен"),
    "HTX": ("done", "выпуск закончен"),
    "BGB": ("done", "токен биржи, сжигание раз в квартал"),
    "GT": ("done", "токен биржи, сжигание"),
    "JST": ("done", "выпуск закончен"),
    "KCS": ("done", "токен биржи, выкупы"),
    "NEXO": ("done", "1 млрд создан сразу, всё в обороте"),
    "VET": ("done", "эмиссия идёт в VTHO, а не в VET"),
    "ETHFI": ("done", "в обороте уже ~97%"),
    "POL": ("burn", "эмиссия 2% в год перекрыта сжиганием комиссий"),
    "INJ": ("burn", "выкупы и сжигание больше выпуска"),
    "BP": ("undated", "выдачи по «вехам» компании, без дат"),
    "MNT": ("undated", "казна без графика выдач"),
    "SKY": ("done", "награды из выкупов, нового выпуска нет"),
    "WLFI": ("undated", "следующая выдача ранним — не раньше мая 2028, объём не раскрыт"),
    "ALGO": ("done", "нового выпуска нет"),
    "JUP": ("undated", "выдачи команде остановлены голосованием"),
    "CAKE": ("burn", "сжигание больше выпуска"),
    "VIRTUAL": ("done", "выпуск закончен"),
    "FET": ("done", "выпуск закончен (ASI)"),
    "SPX": ("done", "выпуск закончен"),
    "LDO": ("undated", "казна DAO без графика"),
    "GNO": ("done", "выпуск закончен"),
    "BONK": ("done", "выпуск закончен"),
    "RENDER": ("undated", "эмиссия малая и по решениям DAO"),
    "BTT": ("done", "раздача закончилась в 2025-м, дальше выкупы и сжигание"),
    "SUN": ("done", "майнинг закончился в июне 2026-го"),
    "HASH": ("undated", "доли фонда и Figure без опубликованного графика; инфляция 1% при стейкинге от 60%"),
    # --- места 151–300 по капитализации ---
    "TIBBIR": ("done", "весь выпуск в обороте, эмиссии нет"),
    "APEPE": ("done", "весь выпуск в обороте, эмиссии нет"),
    "FLOKI": ("done", "весь выпуск в обороте, эмиссии нет"),
    "JASMY": ("done", "весь выпуск в обороте, эмиссии нет"),
    "USELESS": ("done", "весь выпуск в обороте, эмиссии нет"),
    "NFT": ("done", "весь выпуск в обороте, эмиссии нет"),
    "COMP": ("done", "весь выпуск в обороте, эмиссии нет"),
    "WIF": ("done", "весь выпуск в обороте, эмиссии нет"),
    "KOGE": ("done", "весь выпуск в обороте, эмиссии нет"),
    "AI": ("done", "весь выпуск в обороте, эмиссии нет"),
    "THETA": ("done", "весь выпуск в обороте, эмиссии нет"),
    "STONK": ("done", "весь выпуск в обороте, эмиссии нет"),
    "ZBCN": ("done", "весь выпуск в обороте, эмиссии нет"),
    "CASHCAT": ("done", "весь выпуск в обороте, эмиссии нет"),
    "NPC": ("done", "весь выпуск в обороте, эмиссии нет"),
    "B": ("done", "весь выпуск в обороте, эмиссии нет"),
    "BORG": ("done", "весь выпуск в обороте, эмиссии нет"),
    "FARTCOIN": ("done", "весь выпуск в обороте, эмиссии нет"),
    "CHZ": ("done", "весь выпуск в обороте, эмиссии нет"),
    "COCO": ("done", "весь выпуск в обороте, эмиссии нет"),
    "RAIL": ("done", "весь выпуск в обороте, эмиссии нет"),
    "MARSCOIN": ("done", "весь выпуск в обороте, эмиссии нет"),
    "GOMINING": ("done", "весь выпуск в обороте, эмиссии нет"),
    "SFP": ("done", "весь выпуск в обороте, эмиссии нет"),
    "APE": ("done", "весь выпуск в обороте, эмиссии нет"),
    "BAT": ("done", "весь выпуск в обороте, эмиссии нет"),
    "META": ("done", "весь выпуск в обороте, эмиссии нет"),
    "CASH": ("done", "весь выпуск в обороте, эмиссии нет"),
    "AWE": ("done", "весь выпуск в обороте, эмиссии нет"),
    "GLM": ("done", "весь выпуск в обороте, эмиссии нет"),
    "RLB": ("done", "весь выпуск в обороте, эмиссии нет"),
    "牛来": ("done", "весь выпуск в обороте, эмиссии нет"),
    "CHEEMS": ("done", "весь выпуск в обороте, эмиссии нет"),
    "MELANIA": ("done", "весь выпуск в обороте, эмиссии нет"),
    "ORDI": ("done", "весь выпуск в обороте, эмиссии нет"),
    "DOG": ("done", "весь выпуск в обороте, эмиссии нет"),
    "1INCH": ("done", "весь выпуск в обороте, эмиссии нет"),
    "SNX": ("done", "весь выпуск в обороте, эмиссии нет"),
    "SYRUP": ("done", "весь выпуск в обороте, эмиссии нет"),
    "IMX": ("done", "весь выпуск в обороте, эмиссии нет"),
    "ZEN": ("done", "весь выпуск в обороте, эмиссии нет"),
    "RUNE": ("done", "весь выпуск в обороте, эмиссии нет"),
    "AR": ("done", "весь выпуск в обороте, эмиссии нет"),
    "NXM": ("done", "весь выпуск в обороте, эмиссии нет"),
    "SPX6900": ("done", "весь выпуск в обороте, эмиссии нет"),
    "DYDX": ("undated", "казна или фонд без графика выдач"),
    "NEO": ("undated", "казна или фонд без графика выдач"),
    "ENS": ("undated", "казна или фонд без графика выдач"),
    "TWT": ("undated", "казна или фонд без графика выдач"),
    "MANA": ("undated", "казна или фонд без графика выдач"),
    "MX": ("undated", "казна или фонд без графика выдач"),
    "BTSE": ("undated", "казна или фонд без графика выдач"),
    "ZRX": ("undated", "казна или фонд без графика выдач"),
    "RSR": ("undated", "казна или фонд без графика выдач"),
    "LUNC": ("burn", "сжигание больше выпуска"),
    "GALA": ("done", "выпуск 50,28 млрд выше потолка 50 млрд — эмиссия 0,25% от разрыва стоит, пока сжигание не вернёт под потолок"),
    "OHM": ("undated", "эмиссией управляет механизм протокола, без графика"),
    "AXS": ("done", "выдачи по графику закончились в марте 2026-го, награды — из казны"),
    "TRAC": ("done", "500 млн созданы в 2018-м, всё в обороте"),
    "SUPER": ("done", "выдачи по графику закончились, остаток — на кошельках проекта"),
    "BC": ("undated", "выдачи фазами майнинга и эйрдропов без дат: 2 млрд майнинга, 1,4 млрд эйрдропа, 1 млрд советникам"),
    "FLUID": ("done", "выдачи по графику закончились в 2025-м"),
    "GEOD": ("nodata", "награда 6 GEOD в сутки на станцию с 01.07.2026, число станций не публикуется"),
    "FORM": ("nodata", "бывший BNX: в обороте 382 из 580 млн, график остатка не опубликован"),
    "ONYC": ("pegged", "токенизированное перестрахование: выпуск под депозиты"),
    "BEAM": ("done", "выдачи по графику закончились"),
    "GENIUS": ("nodata", "запуск 13.04.2026, доли и сроки выдач не опубликованы"),
    "ORCA": ("done", "выдачи закончились, остаток — казна DAO"),
    "WEMIX": ("undated", "остаток ~60 млн переводит фонд по своему плану, суммы по месяцам не публикуются"),
    "PROM": ("undated", "в обороте 18,25 из 19,25 млн, остаток у проекта без графика"),
    "GRX": ("undated", "в обороте 95%, остаток у проекта без графика"),
    "OZO": ("undated", "в обороте 96%, остаток у проекта без графика"),
    # --- остаток рейтинга: стейблкоины, фонды, токенизированные активы ---
    "USDT": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "USDC": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "FIGR_HELOC": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "USDS": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "USDE": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "DAI": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "USD1": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "USDG": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "XAUT": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "PYUSD": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "RLUSD": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "USYC": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "BUIDL": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "USDY": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "PAXG": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "USDD": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "U": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "EURSAFO": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "USDGO": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "USDF": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "BFUSD": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "BCAP": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "USTB": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "EUTBL": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "GHO": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "JAAA": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "USD0": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "YLDS": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "TUSD": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "USDTB": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "币安人生": ("done", "мем, весь выпуск в обороте"),
    "A7A5": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "EURC": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "PONS": ("done", "разлоки закончились в 2026-м, выкупы и сжигание"),
    # --- места 301-400 ---
    "MAG7.SSI": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "LISUSD": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "FXUSD": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "CUSD": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "USDAT": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "USD3": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "GGBR": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "SPCXB": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "PGOLD": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "WM": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "FXSAVE": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "CRCLX": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "MGLO": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "TRUSD": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "USDA": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "PC0000101": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "USDSUI": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "DOLA": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "CGUSD": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "PC0000019": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "FEUSD": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "MTBILL": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "IVVON": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "BSPX": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "TSLAX": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "XAUM": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "MGLOBAL": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "BULLA": ("done", "весь выпуск в обороте, эмиссии нет"),
    "BANANAS31": ("done", "весь выпуск в обороте, эмиссии нет"),
    "龙虾": ("done", "весь выпуск в обороте, эмиссии нет"),
    "ORBIO": ("done", "весь выпуск в обороте, эмиссии нет"),
    "TURBO": ("done", "весь выпуск в обороте, эмиссии нет"),
    "ARC": ("done", "весь выпуск в обороте, эмиссии нет"),
    "BOME": ("done", "весь выпуск в обороте, эмиссии нет"),
    "APES": ("done", "весь выпуск в обороте, эмиссии нет"),
    "RIF": ("done", "весь выпуск в обороте, эмиссии нет"),
    "FUN": ("done", "весь выпуск в обороте, эмиссии нет"),
    "HOT": ("done", "весь выпуск в обороте, эмиссии нет"),
    "SUSHI": ("done", "весь выпуск в обороте, эмиссии нет"),
    "YFI": ("done", "весь выпуск в обороте, эмиссии нет"),
    "ZCAT": ("done", "весь выпуск в обороте, эмиссии нет"),
    "BABYDOGE": ("done", "весь выпуск в обороте, эмиссии нет"),
    "DIEM": ("pegged", "выпуск под залог застейканного VVV, погашается обратно"),
    "TEMPLE": ("pegged", "обеспечен казной, выпуск и выкуп по цене казны"),
    "EXOD": ("pegged", "токенизированные акции Exodus, 10,45 млн — весь выпуск"),
    "KAVA": ("done", "инфляция выключена (mint 0), весь выпуск 1,083 млрд в обороте"),
    "ZIL": ("nodata", "после перехода на PoS 05.02.2026 размер наград из остатка до 21 млрд не опубликован"),
    "XPR": ("nodata", "награды стейкинга — из инфляции, размер не опубликован"),
    "LSK": ("undated", "300 млн после сжигания доли DAO; остаток ~64 млн у фонда без графика"),
    "NMR": ("undated", "выплаты турниров Numerai из казны без графика"),
    "COW": ("done", "выдачи по графику закончились в 2026-м, остаток — казна DAO"),
    "PURR": ("done", "весь выпуск в обороте, остаток до 1 млрд сожжён"),
    "GAL": ("done", "Galxe перешёл на G (Gravity), старый токен не выпускается"),
    "VELO": ("done", "выдачи по графику закончились в 2025-м, остаток — резерв"),
    "TAG": ("undated", "74% выпуска — награды за разметку данных, раздаются по работе без графика"),
    "PRIZE": ("undated", "выдача за просмотры через Gems, без графика"),
    "ANSEM": ("undated", "мем: остаток выпуска заперт у команды без опубликованного графика"),
    "ZIG": ("undated", "доля основателей продлевается по году, график не публикуется"),
    "O": ("nodata", "16% на запуске, инвесторам 18% — год заморозки и 36 месяцев; дата отсчёта и доли команды не раскрыты"),
    "UAI": ("nodata", "доли опубликованы, сроки выдач — нет"),
    "UNT": ("nodata", "график выдач не опубликован"),
    "DATA": ("nodata", "график выдач не опубликован"),
    "MCAT": ("nodata", "график выдач не опубликован"),
    "NILA": ("nodata", "график выдач не опубликован"),
    "ONE": ("nodata", "график выдач не опубликован"),
    # --- места 401-500 ---
    "MF-ONE": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "BRLV": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "PC0000049": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "USDON": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "SPYX": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "SECZ": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "MSTRB": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "VBILL": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "PC0000081": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "DUSD": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "BRZ": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "ACRDX": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "FIDD": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "PC0016245": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "BRSRV": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "USDKG": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "BAN": ("done", "весь выпуск в обороте, эмиссии нет"),
    "SWOP": ("done", "весь выпуск в обороте, эмиссии нет"),
    "NOXO": ("done", "весь выпуск в обороте, эмиссии нет"),
    "MHORSE": ("done", "весь выпуск в обороте, эмиссии нет"),
    "MUBARAK": ("done", "весь выпуск в обороте, эмиссии нет"),
    "MERL": ("done", "весь выпуск в обороте, эмиссии нет"),
    "RSC": ("done", "весь выпуск в обороте, эмиссии нет"),
    "JELLYJELLY": ("done", "весь выпуск в обороте, эмиссии нет"),
    "ONT": ("done", "весь выпуск в обороте, эмиссии нет"),
    "T": ("done", "весь выпуск в обороте, эмиссии нет"),
    "BRETT": ("done", "весь выпуск в обороте, эмиссии нет"),
    "ALCH": ("done", "весь выпуск в обороте, эмиссии нет"),
    "PNUT": ("done", "весь выпуск в обороте, эмиссии нет"),
    "POPCAT": ("done", "весь выпуск в обороте, эмиссии нет"),
    "TOSHI": ("done", "весь выпуск в обороте, эмиссии нет"),
    "ANKR": ("done", "весь выпуск в обороте, эмиссии нет"),
    "NEFE": ("done", "весь выпуск в обороте, эмиссии нет"),
    "FONQ": ("done", "весь выпуск в обороте, эмиссии нет"),
    "BIM": ("done", "весь выпуск в обороте, эмиссии нет"),
    "ARIAX": ("done", "весь выпуск в обороте, эмиссии нет"),
    "PC": ("done", "весь выпуск в обороте, эмиссии нет"),
    "XYO": ("done", "весь выпуск в обороте, эмиссии нет"),
    "NOT": ("done", "весь выпуск в обороте, эмиссии нет"),
    "AB": ("done", "весь выпуск в обороте, эмиссии нет"),
    "XVG": ("done", "выпуск почти выбран: 16,52 из 16,555 млрд"),
    "ARRR": ("done", "выпуск почти выбран: 196,2 из 200 млн, награда за блок — доли монеты"),
    "DEXE": ("undated", "~87% в обороте, остаток у казны без графика"),
    "FT": ("undated", "всё продано публично; доли фонда и команды выходят только под выкупы"),
    "ELF": ("undated", "остаток ~173 млн — награды майнинга и доли без графика"),
    "XVS": ("undated", "остаток 13 млн раздаёт протокол как награды, без графика"),
    "VVS": ("undated", "выпуск выбран, остаток на кошельках протокола без графика"),
    "AMP": ("undated", "~10 млрд в резерве без графика"),
    "OMI": ("undated", "остаток у проекта, выпуск и сжигание без графика"),
    "METAL": ("undated", "остаток до 666,7 млн у фонда без графика"),
    "ELG": ("undated", "в обороте 223 из 250 млн, остаток без графика"),
    "FP": ("undated", "в обороте 7,1 из 10 млн, остаток без графика"),
    "OZA": ("undated", "в обороте 910 из 997 млн, остаток без графика"),
    "NOCK": ("nodata", "майнинг идёт, размер награды после обновлений не опубликован; доля Zorp 603 млн выходит с мая 2026"),
    "TRB": ("nodata", "инфляция есть, размер после переезда на Tellor Layer не опубликован"),
    "BIO": ("nodata", "сроки выдач по долям не опубликованы, график до 2030"),
    "ID": ("nodata", "суммы выдач до 2028 не опубликованы"),
    "BAS": ("nodata", "команде и инвесторам — 4 года линейно, их доли не раскрыты"),
    "COAI": ("nodata", "команде и инвесторам — год заморозки и 36 месяцев, доли не раскрыты"),
    "UNP": ("nodata", "график выдач не опубликован"),
    "ATOS": ("nodata", "график выдач не опубликован"),
    "ANVL": ("nodata", "график выдач не опубликован"),
    "GEKKO": ("nodata", "график выдач не опубликован"),
    "NEX": ("nodata", "график выдач не опубликован"),
    "GMX": ("undated", "эмиссия закончилась; остаток до потолка 13,25 млн — только решением DAO"),
    "KAU": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "JTRSY": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "SOFID": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "FDUSD": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "APXUSD": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "OUSG": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "REUSD": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "KAG": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "AUSD": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "CRVUSD": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "USDAI": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "FRAX": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "USX": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "SAFO": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "PC0000031": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "CVX": ("done", "выпущено 99,7 млн из 100 млн — эмиссия почти исчерпана"),
    "EURCV": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "USAT": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "APYUSD": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "USTBL": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "PC0000033": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "STRCX": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "GUSD": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "JPYC": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "PC0000097": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "JPYSC": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "SAND": ("done", "вестинг закончился в 2025-м"),
    "AVUSD": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "CRCLB": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "THBILL": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "PC0000023": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "ALFW": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "NOPAL": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "PC0000015": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "FRXUSD": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "STAC": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "CRCLON": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "MSTRX": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "PC0000085": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "PC0000077": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "UUSD": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "BGBTC": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
    "SHX": ("undated", "эскроу до 1 млрд 15-го числа, неиспользованное возвращается — сколько выходит, не публикуется"),
    "ACRED": ("pegged", "стейблкоин, фонд или токенизированный актив — выпуск под спрос"),
}

# Эмиссия бессрочна: строка без последнего месяца тянется на столько вперёд.
EMISSION_MONTHS = 36


def _day_ts(y: int, m: int, d: int) -> int:
    """Полночь UTC; 31-е в коротком месяце становится последним днём."""
    import calendar
    d = min(d, calendar.monthrange(y, m)[1])
    return calendar.timegm((y, m, d, 0, 0, 0))


def _date_ts(s: str) -> int:
    y, m, d = (int(x) for x in s.split("-"))
    return _day_ts(y, m, d)


def _plan_steps(coin: dict, now: float | None = None) -> list[tuple[int, str, float, str, bool]]:
    """Все выдачи монеты по её условиям: (день, вид, сколько, кому, оценка).

    Последним элементом строки может стоять "est" — оценка именно этой
    выдачи, когда остальное у монеты точное. Месяц окончания None — строка
    бессрочная (эмиссия) и тянется на EMISSION_MONTHS вперёд от сегодня.
    """
    out = []
    for step in coin["plan"]:
        est = step[-1] == "est"
        step = step[:-1] if est else step
        if step[0] == "o":
            out.append((_date_ts(step[1]), "cliff", step[2], step[3], est))
            continue
        day, first, last, amt, who = step[1:]
        y, m = (int(x) for x in first.split("-"))
        if last is None:
            t = time.gmtime(now if now is not None else time.time())
            k = t.tm_year * 12 + t.tm_mon - 1 + EMISSION_MONTHS
            ly, lm = k // 12, k % 12 + 1
        else:
            ly, lm = (int(x) for x in last.split("-"))
        while (y, m) <= (ly, lm):
            out.append((_day_ts(y, m, day), "monthly", amt, who, est))
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def unlock_events(now: float, book: list[dict] | None = None) -> list[dict]:
    """Будущие разлоки по книге, ближайшие первыми.

    Выдачи одной монеты в один день складываются в одно событие с раскладкой
    по получателям. У события есть «circ» — монеты в обороте накануне
    разлока по нашему же расчёту: опорное значение плюс всё, что книга
    выдала после опорной даты и до этого дня.
    """
    day0 = int(now // 86400 * 86400)
    out: list[dict] = []
    for coin in book if book is not None else UNLOCK_BOOK:
        by: dict[int, dict] = {}
        for ts, kind, amt, who, est in _plan_steps(coin, now):
            ev = by.setdefault(ts, {
                "sym": coin["s"], "name": coin["n"], "ts": ts, "tokens": 0.0,
                "kind": kind, "who": {}, "src": coin["src"],
                # Часть цифр — оценка по сводкам, а не условие из документов
                # проекта: приложение так и подписывает.
                "est": bool(coin.get("est")),
            })
            ev["tokens"] += amt
            ev["who"][who] = ev["who"].get(who, 0.0) + amt
            if est:
                ev["est"] = True
            # Разовая выдача в день регулярной — всё равно обвал предложения.
            if kind == "cliff":
                ev["kind"] = "cliff"
        anchor = coin.get("circ")
        base_ts = _date_ts(anchor[0]) if anchor else 0
        circ = float(anchor[1]) if anchor else 0.0
        for ts in sorted(by):
            ev = by[ts]
            ev["circ"] = round(circ) if anchor else None
            if anchor and ts > base_ts:
                circ += ev["tokens"]
            if ts >= day0:
                out.append(ev)
    return sorted(out, key=lambda e: (e["ts"], e["sym"]))


# Цена монеты, которой нет на Hyperliquid (CRO, MYX, RIVER), — последняя сделка на
# споте: Bybit, потом OKX, KuCoin, Gate, Bitget и MEXC — кто первым ответит. Пять минут в памяти,
# и неудача тоже: монеты без спота не должны каждый раз ждать трёх бирж.
SPOT_PX_TTL_S = 300.0
_spot_px_cache: dict[str, tuple[float, float]] = {}


def spot_px(sym: str) -> float:
    s = re.sub(r"[^A-Z0-9]", "", (sym or "").upper())
    if not s:
        return 0.0
    hit = _spot_px_cache.get(s)
    if hit and time.monotonic() - hit[0] < SPOT_PX_TTL_S:
        return hit[1]
    px = 0.0
    bb = get_json(f"https://api.bybit.com/v5/market/tickers?category=spot&symbol={s}USDT", timeout=5.0)
    for x in (((bb or {}).get("result") or {}).get("list") or []) if isinstance(bb, dict) else []:
        px = _fnum(x.get("lastPrice"))
    if not px:
        ok = get_json(f"https://www.okx.com/api/v5/market/ticker?instId={s}-USDT", timeout=5.0)
        for x in ((ok or {}).get("data") or []) if isinstance(ok, dict) else []:
            px = _fnum(x.get("last"))
    if not px:
        kc = get_json(f"https://api.kucoin.com/api/v1/market/orderbook/level1?symbol={s}-USDT", timeout=5.0)
        px = _fnum(((kc or {}).get("data") or {}).get("price")) if isinstance(kc, dict) else 0.0
    if not px:
        gt = get_json(f"https://api.gateio.ws/api/v4/spot/tickers?currency_pair={s}_USDT", timeout=5.0)
        for x in gt if isinstance(gt, list) else []:
            px = _fnum(x.get("last"))
    if not px:
        bg = get_json(f"https://api.bitget.com/api/v2/spot/market/tickers?symbol={s}USDT", timeout=5.0)
        for x in ((bg or {}).get("data") or []) if isinstance(bg, dict) else []:
            px = _fnum(x.get("lastPr"))
    if not px:
        mx = get_json(f"https://api.mexc.com/api/v3/ticker/price?symbol={s}USDT", timeout=5.0)
        px = _fnum((mx or {}).get("price")) if isinstance(mx, dict) else 0.0
    _spot_px_cache[s] = (time.monotonic(), px)
    return px


# --- Живые снимки стейкинга -------------------------------------------------
# Снимки в книге («staked», «apy») ставятся руками и стареют. Где сеть
# отдаёт это открыто, сервер сам перечитывает цифру раз в 12 часов и
# держит её в файле рядом с базой бота: после перезапуска ничего не теряется.
# Чужих агрегаторов тут нет — только сами блокчейны и их обозреватели.
STAKE_LIVE_TTL_S = 12 * 3600
STAKE_LIVE_FILE = os.path.join(os.path.dirname(DB), "unlocks_live.json")
_STAKE_LIVE: dict[str, dict] = {}
_stake_live_lock = threading.Lock()


def _rpc(url: str, body: dict, timeout: float = 20.0):
    """POST JSON → JSON. Ошибка сети — None."""
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json",
                                          "User-Agent": "wallet-tracker/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError, OSError):
        return None


_EVM_RPC = {"eth": "https://ethereum-rpc.publicnode.com", "base": "https://base-rpc.publicnode.com",
            "arb": "https://arbitrum-one-rpc.publicnode.com", "sonic": "https://rpc.soniclabs.com"}


def _eth_call(chain: str, to: str, data: str) -> float:
    r = _rpc(_EVM_RPC[chain], {"jsonrpc": "2.0", "id": 1, "method": "eth_call",
                                 "params": [{"to": to, "data": data}, "latest"]})
    try:
        return int(r["result"], 16) if r and r.get("result") not in (None, "0x") else 0.0
    except (TypeError, ValueError):
        return 0.0


def _erc20_bal(chain: str, token: str, holder: str, dec: int = 18) -> float:
    return _eth_call(chain, token, "0x70a08231" + holder[2:].lower().rjust(64, "0")) / 10 ** dec


def _cosmos(base: str, denom: str, dec: float) -> tuple[float, float | None]:
    """Застейкано и доходность Cosmos-сети: инфляция × (1 − налог в казну) ÷
    доля в стейкинге."""
    pool = get_json(base + "/cosmos/staking/v1beta1/pool", 20) or {}
    bonded = _fnum((pool.get("pool") or {}).get("bonded_tokens"))
    sup = _fnum(((get_json(f"{base}/cosmos/bank/v1beta1/supply/by_denom?denom={denom}", 20) or {})
                 .get("amount") or {}).get("amount"))
    infl = get_json(base + "/cosmos/mint/v1beta1/inflation", 20)
    tax = ((get_json(base + "/cosmos/distribution/v1beta1/params", 20) or {}).get("params") or {})
    apy = None
    if infl and "inflation" in infl and bonded and sup:
        apy = _fnum(infl["inflation"]) * (1 - _fnum(tax.get("community_tax"))) / (bonded / sup) * 100
    return bonded / dec, apy


_X64 = (1 << 64) - 1


def _xxh64(data: bytes, seed: int = 0) -> int:
    """xxHash64 — им Substrate (Polkadot, Kusama, Bittensor) хэширует ключи
    хранилища. Короткие ключи, поэтому без ветки для длинных данных."""
    p1, p2, p3, p4, p5 = (11400714785074694791, 14029467366897019727, 1609587929392839161,
                          9650029242287828579, 2870177450012600261)
    rol = lambda x, r: ((x << r) | (x >> (64 - r))) & _X64  # noqa: E731
    n, i = len(data), 0
    assert n < 32
    h = (seed + p5 + n) & _X64
    while i + 8 <= n:
        k = (rol((int.from_bytes(data[i:i + 8], "little") * p2) & _X64, 31) * p1) & _X64
        h ^= k
        h = (rol(h, 27) * p1 + p4) & _X64
        i += 8
    if i + 4 <= n:
        h ^= (int.from_bytes(data[i:i + 4], "little") * p1) & _X64
        h = (rol(h, 23) * p2 + p3) & _X64
        i += 4
    while i < n:
        h ^= (data[i] * p5) & _X64
        h = (rol(h, 11) * p1) & _X64
        i += 1
    h ^= h >> 33
    h = (h * p2) & _X64
    h ^= h >> 29
    h = (h * p3) & _X64
    return h ^ (h >> 32)


def _substrate(url: str, key: str) -> bytes:
    r = _rpc(url, {"jsonrpc": "2.0", "id": 1, "method": "state_getStorage", "params": ["0x" + key]}) or {}
    v = r.get("result")
    return bytes.fromhex(v[2:]) if isinstance(v, str) and v.startswith("0x") else b""


def _era_total_stake(url: str, dec: float) -> float:
    """Staking.ErasTotalStake(ActiveEra) — весь стейк текущей эры. Стейкинг
    Polkadot и Kusama живёт на Asset Hub с переезда 2025 года."""
    era = _substrate(url, "5f3e4907f716ac89b6347d15ececedca487df464e44a534ba6b0cbb32407b587")
    if len(era) < 4:
        return 0.0
    e = era[:4]
    key = ("5f3e4907f716ac89b6347d15ececedcaa141c4fe67c2d11f4a10c6aca7a79a04"
           + _xxh64(e).to_bytes(8, "little").hex() + e.hex())
    return int.from_bytes(_substrate(url, key), "little") / dec


def _stake_fetchers() -> dict:
    """Тикер → функция, возвращающая (застейкано, доходность % или None)."""
    def sol():
        r = (_rpc("https://api.mainnet-beta.solana.com",
                  {"jsonrpc": "2.0", "id": 1, "method": "getVoteAccounts"}) or {}).get("result") or {}
        return sum(int(v["activatedStake"]) for v in (r.get("current") or []) + (r.get("delinquent") or [])) / 1e9, None

    def near():
        r = (_rpc("https://rpc.mainnet.near.org",
                  {"jsonrpc": "2.0", "id": 1, "method": "validators", "params": [None]}) or {}).get("result") or {}
        return sum(int(v["stake"]) for v in r.get("current_validators") or []) / 1e24, None

    def apt():
        r = get_json("https://api.mainnet.aptoslabs.com/v1/accounts/0x1/resource/0x1::stake::ValidatorSet", 20) or {}
        return _fnum((r.get("data") or {}).get("total_voting_power")) / 1e8, None

    def sui():
        r = _rpc("https://graphql.mainnet.sui.io/graphql",
                 {"query": "{ epoch { validatorSet { contents { json } } } }"}) or {}
        j = ((((r.get("data") or {}).get("epoch") or {}).get("validatorSet") or {}).get("contents") or {}).get("json") or {}
        return _fnum(j.get("total_stake")) / 1e9, None

    def egld():
        r = get_json("https://api.multiversx.com/economics", 20) or {}
        return _fnum(r.get("staked")), (_fnum(r.get("apr")) * 100 or None)

    def stx():
        r = get_json("https://api.hiro.so/v2/pox", 20) or {}
        return _fnum((r.get("current_cycle") or {}).get("stacked_ustx")) / 1e6, None

    def icp():
        r = get_json("https://ic-api.internetcomputer.org/api/v3/governance-metrics", 20) or {}
        for m in r.get("metrics") or []:
            if m.get("name") == "governance_total_staked_e8s":
                return _fnum(m["subsets"][0]["value"][1]) / 1e8, None
        return 0.0, None

    def xtz():
        r = get_json("https://api.tzkt.io/v1/statistics/current", 20) or {}
        return (_fnum(r.get("totalOwnStaked")) + _fnum(r.get("totalExternalStaked"))) / 1e6, None

    def hype():
        body = {"type": "validatorSummaries"}
        r = _rpc(HL_INFO, body) if wt_hl_budget.take(body) else None
        return sum(_fnum(v.get("stake")) for v in r or []) / 1e8, None

    def ada():
        tip = get_json("https://api.koios.rest/api/v1/tip", 20) or []
        if not tip:
            return 0.0, None
        ep = get_json(f"https://api.koios.rest/api/v1/epoch_info?_epoch_no={tip[0]['epoch_no']}", 20) or []
        return (_fnum(ep[0].get("active_stake")) / 1e6 if ep else 0.0), None

    def pchain(url):
        def f():
            r = _rpc(url, {"jsonrpc": "2.0", "id": 1, "method": "platform.getTotalStake",
                           "params": {"subnetID": "11111111111111111111111111111111LpoYY"}}) or {}
            return _fnum((r.get("result") or {}).get("stake")) / 1e9, None
        return f

    def dcr():
        r = get_json("https://dcrdata.decred.org/api/block/best", 20) or {}
        return _fnum((r.get("ticket_pool") or {}).get("value")), None

    def fil():
        r = get_json("https://filfox.info/api/v1/overview", 20) or {}
        return _fnum(r.get("totalPledgeCollateral")) / 1e18, None

    def ton():
        r = get_json("https://elections.toncenter.com/getValidationCycles?limit=1", 20) or []
        c = r[0] if r else {}
        return _fnum((c.get("cycle_info") or {}).get("total_stake", c.get("total_stake"))) / 1e9, None

    def rose():
        r = get_json("https://nexus.oasis.io/v1/consensus/validators?limit=1", 20) or {}
        return _fnum((r.get("stats") or {}).get("total_staked_balance")) / 1e9, None

    def ckb():
        req = urllib.request.Request("https://mainnet-api.explorer.nervos.org/api/v1/contracts/nervos_dao",
                                     headers={"Accept": "application/vnd.api+json",
                                              "Content-Type": "application/vnd.api+json",
                                              "User-Agent": "wallet-tracker/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                a = json.loads(r.read().decode())["data"]["attributes"]
            return _fnum(a.get("total_deposit")) / 1e8, (_fnum(a.get("estimated_apc")) or None)
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError, OSError, KeyError, TypeError):
            return 0.0, None

    def cfx():
        r = get_json("https://api.confluxscan.org/statistics/supply", 20) or {}
        return _fnum((r.get("data") or {}).get("totalStaking")) / 1e18, None

    def qtum():
        r = get_json("https://qtum.info/api/info", 20) or {}
        return _fnum(r.get("netStakeWeight")) / 1e8, None

    def theta():
        r = get_json("https://explorer-api.thetatoken.org/api/stake/totalAmount?type=tfuel", 20) or {}
        return _fnum((r.get("body") or {}).get("totalAmount")) / 1e18, None

    def vaulta():
        r = _rpc("https://eos.greymass.com/v1/chain/get_table_rows",
                 {"code": "eosio", "scope": "eosio", "table": "rexpool", "json": True}) or {}
        rows = r.get("rows") or []
        return (_fnum(str(rows[0].get("total_lendable", "0")).split()[0]) if rows else 0.0), None

    def erc(chain, token, *holders, dec=18):
        return lambda: (sum(_erc20_bal(chain, token, h, dec) for h in holders), None)

    def eth():
        r = get_json("https://ultrasound.money/api/v2/fees/supply-parts", 20) or {}
        return _fnum(r.get("beaconBalancesSum")) / 1e9, None

    def iota():
        r = (_rpc("https://api.mainnet.iota.cafe",
                  {"jsonrpc": "2.0", "id": 1, "method": "iotax_getLatestIotaSystemState", "params": []}) or {})
        return _fnum((r.get("result") or {}).get("totalStake")) / 1e9, None

    def xdc():
        r = _rpc("https://erpc.xinfin.network", {"jsonrpc": "2.0", "id": 1, "method": "eth_getBalance",
                                                  "params": ["0x0000000000000000000000000000000000000088", "latest"]}) or {}
        try:
            return int(r.get("result") or "0x0", 16) / 1e18, None
        except ValueError:
            return 0.0, None

    def trx():
        r = _rpc("https://api.trongrid.io/wallet/listwitnesses", {}) or {}
        return sum(_fnum(w.get("voteCount")) for w in r.get("witnesses") or []), None

    def tao():
        v = _substrate("https://entrypoint-finney.opentensor.ai",
                       "658faa385070e074c85bf6b568cf05554f85a3603259384a5fa5494b7d7fdb8c")
        return int.from_bytes(v, "little") / 1e9, None

    def strk():
        r = _rpc("https://starknet-rpc.publicnode.com", {
            "jsonrpc": "2.0", "id": 1, "method": "starknet_call",
            "params": [{"contract_address": "0x04718f5a0fc34cc1af16a1cdee98ffb20c31f5cd61d6ab07201858f4287c938d",
                        "entry_point_selector": "0x2e4263afad30923c891518314c3c95dbe830a16874e8abc5777a9a20b54c76e",
                        "calldata": ["0x00ca1702e64c81d9a07b86bd2c540188d92a2c73cf5cc0e508d949015e7e84a7"]}, "latest"]}) or {}
        res = r.get("result") or []
        try:
            return (int(res[0], 16) + (int(res[1], 16) << 128)) / 1e18, None
        except (IndexError, ValueError, TypeError):
            return 0.0, None

    out = {
        "ETH": eth, "IOTA": iota, "XDC": xdc, "TRX": trx, "TAO": tao, "STRK": strk,
        "DOT": lambda: (_era_total_stake("https://polkadot-asset-hub-rpc.polkadot.io", 1e10), None),
        "KSM": lambda: (_era_total_stake("https://kusama-asset-hub-rpc.polkadot.io", 1e12), None),
        "VVV": lambda: (_eth_call("base", "0x321b7ff75154472B18EDb199033fF4D116F340Ff", "0x18160ddd") / 1e18, None),
        "SOL": sol, "NEAR": near, "APT": apt, "SUI": sui, "EGLD": egld, "STX": stx, "ICP": icp,
        "XTZ": xtz, "HYPE": hype, "ADA": ada, "DCR": dcr, "FIL": fil, "GRAM": ton, "ROSE": rose,
        "CKB": ckb, "CFX": cfx, "QTUM": qtum, "TFUEL": theta, "A": vaulta,
        "AVAX": pchain("https://api.avax.network/ext/bc/P"),
        "FLR": pchain("https://flare-api.flare.network/ext/bc/P"),
        "S": lambda: (_eth_call("sonic", "0xFC00FACE00000000000000000000000000000000", "0x8b0e9f3f") / 1e18, None),
        "LPT": lambda: (_eth_call("arb", "0x35Bcf3c30594191d53231E4FF333E8A770453e40", "0x5c50c356") / 1e18, None),
        "KAITO": lambda: (_eth_call("base", "0x548d3b444da39686d1a6f1544781d154e7cd1ef7", "0x01e1d114") / 1e18, None),
        "ENA": erc("eth", "0x57e114B691Db790C35207b2e685D4A43181e6061", "0x8bE3460A480c80728a8C4D7a5D5303c85ba7B3b9"),
        "CRV": erc("eth", "0xD533a949740bb3306d119CC777fa900bA034cd52", "0x5f3b5DfEb7B28CDbD7FAba78963EE202a494e2A2"),
        "PENDLE": erc("eth", "0x808507121B80c02388fAd14726482e061B8da827", "0x4f30A9D41B80ecC5B94306AB4364951AE3170210"),
        "EIGEN": erc("eth", "0x83E9115d334D248Ce39a6f36144aEaB5b3456e75", "0xaCB55C530Acdb2849e6d4f36992Cd8c9D50ED8F7"),
        "SAFE": erc("eth", "0x5aFE3855358E112B5647B952709E6165e1c1eEEe", "0x0a7CB434f96f65972D46A5c1A64a9654dC9959b2"),
        "LINK": erc("eth", "0x514910771AF9Ca656af840dff83E8264EcF986CA",
                    "0xBc10f2E862ED4502144c7d632a3459F49DFCDB5e", "0xA1d76A7cA72128541E9FCAcafBdA3a92EF94fDc5"),
        "AERO": erc("base", "0x940181a94A35A4569E4529A3CDfB74e38FD98631", "0xeBf418Fe2512e7E6bd9b87a8F0f294aCDC67e6B4"),
        "GRT": lambda: (_erc20_bal("eth", "0xc944E90C64B2c07662A292be6244BDf05Cda44a7", "0xF55041E37E12cD407ad00CE2910B8269B01263b9")
                        + _erc20_bal("arb", "0x9623063377AD1B27544C965cCd7342f7EA7e88C7", "0x00669A4CF01450B64E8A2A20E9b1FCB71E61eF03"), None),
    }
    for sym, (host, denom, dec) in {"ATOM": ("cosmos", "uatom", 1e6), "TIA": ("celestia", "utia", 1e6),
                                    "SEI": ("sei", "usei", 1e6), "AKT": ("akash", "uakt", 1e6),
                                    "AXL": ("axelar", "uaxl", 1e6), "CRO": ("cronos-pos", "basecro", 1e8)}.items():
        out[sym] = (lambda h=host, d=denom, k=dec: _cosmos(f"https://{h}-rest.publicnode.com", d, k))
    return out


# --- Фактическая эмиссия ---------------------------------------------------
# У сетей с бессрочной эмиссией её размер в книге — оценка по документам.
# Сервер раз в сутки записывает общий выпуск прямо из сети и, накопив неделю
# наблюдений, подставляет в календарь фактический прирост за месяц. У ETH это
# чистый выпуск с учётом сжигания — ровно то, что давит на рынок.
SUPPLY_MIN_DAYS = 7
SUPPLY_KEEP_DAYS = 60


_SUBTENSOR = "658faa385070e074c85bf6b568cf0555"  # twox128("SubtensorModule"); дальше twox128 элемента хранилища
# Счета долей RAY из документов Raydium: резерв майнинга, партнёрства и
# экосистема, команда, ликвидность, сообщество и сид, советники.
RAY_RESERVES = ("fArUAncZwVbMimiWv5cPUfFsapdLd8QMXZE4VXqFagR", "DmKR61BQk5zJTNCK9rrt8fM8HrDH6DSdE3Rt7sXKoAKb",
                "HoVhs7NAzcAaavr2tc2aaTynJ6kwhdfC2B2Z7EthKpeo", "85WdjCsxksAoCo6NNZSU4rocjUHsJwXrzpHJScg8oVNZ",
                "HuBBhoS81jyHTKMbhz8B3iYa8HSNShnRwXRzPzmFFuFr", "5unqG9sYX995czHCtHkkJvd2EaTE58jdvmjfz1nVvo5x")


def _supply_fetchers() -> dict:
    """Тикер → функция, возвращающая весь выпуск монеты сейчас."""
    def eth():
        r = get_json("https://ultrasound.money/api/v2/fees/supply-parts", 20) or {}
        return (_fnum(r.get("beaconBalancesSum")) / 1e9 + _fnum(r.get("executionBalancesSum")) / 1e18
                - _fnum(r.get("beaconDepositsSum")) / 1e9)

    def sol():
        r = (_rpc("https://api.mainnet-beta.solana.com",
                  {"jsonrpc": "2.0", "id": 1, "method": "getSupply",
                   "params": [{"excludeNonCirculatingAccountsList": True}]}) or {}).get("result") or {}
        return _fnum((r.get("value") or {}).get("total")) / 1e9

    def ada():
        tip = get_json("https://api.koios.rest/api/v1/tip", 20) or []
        if not tip:
            return 0.0
        t = get_json(f"https://api.koios.rest/api/v1/totals?_epoch_no={tip[0]['epoch_no']}", 20) or []
        return _fnum(t[0].get("supply")) / 1e6 if t else 0.0

    def avax():
        r = (_rpc("https://api.avax.network/ext/bc/P",
                  {"jsonrpc": "2.0", "id": 1, "method": "platform.getCurrentSupply", "params": {}}) or {})
        return _fnum((r.get("result") or {}).get("supply")) / 1e9

    def issuance(url, dec):
        def f():
            return int.from_bytes(_substrate(url, "c2261276cc9d1f8598ea4b6a74b15c2f57c875e4cff74148e4628f264b974c80"),
                                  "little") / dec
        return f

    def bank(host, denom, dec):
        def f():
            r = get_json(f"https://{host}-rest.publicnode.com/cosmos/bank/v1beta1/supply/by_denom?denom={denom}", 20) or {}
            return _fnum((r.get("amount") or {}).get("amount")) / dec
        return f

    def icp():
        r = get_json("https://ic-api.internetcomputer.org/api/v3/governance-metrics", 20) or {}
        for m in r.get("metrics") or []:
            if m.get("name") == "governance_total_supply_icp":
                return _fnum(m["subsets"][0]["value"][1])
        return 0.0

    def ckb():
        req = urllib.request.Request("https://mainnet-api.explorer.nervos.org/api/v1/market_data/total_supply",
                                     headers={"Accept": "application/vnd.api+json",
                                              "Content-Type": "application/vnd.api+json",
                                              "User-Agent": "wallet-tracker/1.0"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return _fnum(json.loads(r.read().decode()))

    def mina():
        r = _rpc("https://api.minascan.io/node/mainnet/v1/graphql",
                 {"query": "{ bestChain(maxLength:1){ protocolState{ consensusState{ totalCurrency } } } }"}) or {}
        chain = (r.get("data") or {}).get("bestChain") or [{}]
        return _fnum(((chain[0].get("protocolState") or {}).get("consensusState") or {}).get("totalCurrency")) / 1e9

    def flow():
        # FlowToken.totalSupply скриптом Cadence через REST узла Flow.
        src = b"import FlowToken from 0x1654653399040a61\naccess(all) fun main(): UFix64 { return FlowToken.totalSupply }"
        r = _rpc("https://rest-mainnet.onflow.org/v1/scripts", {"script": base64.b64encode(src).decode(), "arguments": []})
        return _fnum(json.loads(base64.b64decode(r)).get("value")) if isinstance(r, str) else 0.0

    def vtho():
        # Энергия VeChain — встроенный контракт «Energy», totalSupply().
        r = _rpc("https://mainnet.vechain.org/accounts/*",
                 {"clauses": [{"to": "0x0000000000000000000000000000456e65726779", "value": "0x0", "data": "0x18160ddd"}]})
        return int(r[0]["data"], 16) / 1e18 if isinstance(r, list) and r and not r[0].get("reverted") else 0.0

    def grt():
        # GRT выпускается на Arbitrum: на L1 — всё, минус запертое в мосту,
        # плюс всё на L2 (мостовое и новое).
        l1 = _eth_call("eth", "0xc944E90C64B2c07662A292be6244BDf05Cda44a7", "0x18160ddd") / 1e18
        esc = _erc20_bal("eth", "0xc944E90C64B2c07662A292be6244BDf05Cda44a7", "0x36aFF7001294dAE4C2Ed4fDEFC478a00De77F090")
        l2 = _eth_call("arb", "0x9623063377AD1B27544C965cCd7342f7EA7e88C7", "0x18160ddd") / 1e18
        return l1 - esc + l2 if l1 and esc and l2 else 0.0

    def subnet(netuid):
        # Весь alpha подсети Bittensor: у участников (SubnetAlphaOut) и в пуле
        # (SubnetAlphaIn). Обмен перекладывает alpha между ними, сумму растит
        # только эмиссия.
        def f():
            n = netuid.to_bytes(2, "little").hex()
            out = _substrate("https://entrypoint-finney.opentensor.ai", _SUBTENSOR + "7837978cc6746112a2c9e680a18cfcb9" + n)
            pool = _substrate("https://entrypoint-finney.opentensor.ai", _SUBTENSOR + "2ce12f7007574647d692ac7edf8b7a53" + n)
            return (int.from_bytes(out, "little") + int.from_bytes(pool, "little")) / 1e9 if out and pool else 0.0
        return f

    def vaulta():
        # Выпуск A зафиксирован (2,1 млрд); награды платятся из резерва на
        # счёте eosio — выданное = 2,1 млрд минус остаток резерва.
        r = _rpc("https://eos.greymass.com/v1/chain/get_currency_balance",
                 {"code": "core.vaulta", "account": "eosio", "symbol": "A"})
        a = _fnum(r[0].split()[0]) if isinstance(r, list) and r else 0.0
        r = _rpc("https://eos.greymass.com/v1/chain/get_currency_balance",
                 {"code": "eosio.token", "account": "eosio", "symbol": "EOS"})
        e = _fnum(r[0].split()[0]) if isinstance(r, list) and r else 0.0
        return 2_100_000_000 - a - e if a + e > 0 else 0.0

    def ray():
        # Счета долей из документов Raydium; выдано = весь выпуск минус остатки.
        def bal(acc):
            r = (_rpc("https://api.mainnet-beta.solana.com",
                      {"jsonrpc": "2.0", "id": 1, "method": "getTokenAccountBalance", "params": [acc]}) or {})
            v = ((r.get("result") or {}).get("value") or {}).get("uiAmount")
            if v is None:
                raise ValueError(acc)
            return float(v)
        sup = (_rpc("https://api.mainnet-beta.solana.com",
                    {"jsonrpc": "2.0", "id": 1, "method": "getTokenSupply",
                     "params": ["4k3Dyjzvzp8eMZWUXbBCjEvwSkkk59S5iCNLY3QrkX6R"]}) or {})
        total = _fnum((((sup.get("result") or {}).get("value")) or {}).get("uiAmount"))
        return total - sum(bal(a) for a in RAY_RESERVES) if total else 0.0

    def cryptoid(coin):
        return lambda: _fnum(get_json(f"https://chainz.cryptoid.info/{coin}/api.dws?q=totalcoins", 20))

    return {
        "SN51": subnet(51), "SN64": subnet(64), "SN120": subnet(120), "SN44": subnet(44), "SN53": subnet(53),
        "DUSK": lambda: _fnum(get_json("https://supply.dusk.network/", 20)),
        "A": vaulta, "RAY": ray,
        "ARK": lambda: _fnum(((get_json("https://api.ark.io/api/blockchain", 20) or {}).get("data") or {})
                             .get("supply")) / 1e8,
        "CSPR": lambda: _fnum(((get_json("https://api.cspr.live/supply", 20) or {}).get("data") or {})
                              .get("total")),
        # Инфляция SKR чеканит новые монеты: выпуск токена в Solana растёт.
        "SKR": lambda: _fnum((((_rpc("https://api.mainnet-beta.solana.com",
                                     {"jsonrpc": "2.0", "id": 1, "method": "getTokenSupply",
                                      "params": ["SKRbvo6Gf7GondiT3BbTfuRDPqLWei4j2Qy2NPGZhW3"]}) or {})
                                .get("result") or {}).get("value") or {}).get("uiAmount")),
        "DASH": cryptoid("dash"), "DGB": cryptoid("dgb"), "CKB": ckb, "MINA": mina, "FLOW": flow,
        "VTHO": vtho, "GRT": grt,
        "AERO": lambda: _eth_call("base", "0x940181a94A35A4569E4529A3CDfB74e38FD98631", "0x18160ddd") / 1e18,
        "FLR": lambda: _fnum((get_json("https://flare-explorer.flare.network/api?module=stats&action=coinsupply", 20)
                              or {}).get("result")),
        "QUBIC": lambda: _fnum(((get_json("https://rpc.qubic.org/v1/latest-stats", 20) or {}).get("data") or {})
                               .get("circulatingSupply")),
        "QRL": lambda: _fnum((get_json("https://explorer.theqrl.org/api/emission", 20) or {}).get("emission")),
        "ZANO": lambda: _fnum(((get_json("https://explorer.zano.org/api/get_info/4294967295", 20) or {})
                               .get("result") or {}).get("total_coins")) / 1e12,
        "ASTR": issuance("https://astar.api.onfinality.io/public", 1e18),
        "CTC": issuance("https://mainnet3.creditcoin.network", 1e18),
        "ETH": eth, "SOL": sol, "ADA": ada, "AVAX": avax, "ICP": icp,
        "TRX": lambda: _fnum((get_json("https://apilist.tronscanapi.com/api/funds", 20) or {}).get("totalTurnOver")),
        "FIL": lambda: _fnum((get_json("https://filfox.info/api/v1/overview", 20) or {}).get("totalSupply")) / 1e18,
        "XTZ": lambda: _fnum((get_json("https://api.tzkt.io/v1/statistics/current", 20) or {}).get("totalSupply")) / 1e6,
        "EGLD": lambda: _fnum((get_json("https://api.multiversx.com/economics", 20) or {}).get("totalSupply")),
        "TFUEL": lambda: _fnum((get_json("https://explorer-api.thetatoken.org/api/supply/tfuel", 20) or {}).get("total_supply")),
        "DOT": issuance("https://polkadot-asset-hub-rpc.polkadot.io", 1e10),
        "KSM": issuance("https://kusama-asset-hub-rpc.polkadot.io", 1e12),
        "TAO": lambda: int.from_bytes(_substrate("https://entrypoint-finney.opentensor.ai",
                                                 "658faa385070e074c85bf6b568cf055557c875e4cff74148e4628f264b974c80"),
                                      "little") / 1e9,
        "ATOM": bank("cosmos", "uatom", 1e6), "AKT": bank("akash", "uakt", 1e6),
        "TIA": bank("celestia", "utia", 1e6), "CRO": bank("cronos-pos", "basecro", 1e8),
        "LPT": lambda: _eth_call("arb", "0x289ba1701C2F088cf0faf8B3705246331cB8A839", "0x18160ddd") / 1e18,
    }


# Счета Ripple (метка «Ripple N» в обозревателе XRPScan): на них лежат
# условные депонирования (escrow) XRP. Каждое 1-е число депо на 1 млрд
# открывается, часть Ripple тут же запирает обратно — на рынок уходит разница.
# Ripple перекладывает депо между этими счетами, поэтому смотрим все.
XRP_ESCROW_OWNERS = (
    "r9UUEXn3cx2seufBkDa8F86usfjWM6HiYp", "rB3WNZc45gxzW31zxfXdkx8HusAhoqscPn",
    "rDdXiA3M4mYTQ4cFpWkVXfc2UaAXCFWeCK", "rKDvgGUsNPZxsgmoemfrgXPS2Not4co2op",
    "rKwJaGmB5Hz24Qs2iyCaTdUuL1WsEXUWy5", "rN8pqRwLYuuvY7pUHurybPC8P6rLqVsu6o",
    "rNASJdZjY9dToHnNURi3HAUku3duPwbtD1", "rU9qmGM4Y6WWDhiNzkwVKBwwatcoE7YL1T",
    "rfWPPQBYqYmoFMdVnjzXCagJbz5uajSBXL", "rh2EsAe2xVE71ZBjx7oEL2zpD4zmSs3sY9",
    "rBg2FuZT91C52Nny68houguJ4vt5x1o91m", "rhEwsCWDCVxDiKxGJAKM6VuXC8EFtJP5gQ",
    "rncKvRcdDq9hVJpdLdTcKoxsS3NSkXsvfM", "rp6aTJmW3nq1aKt3Jmuz4DPRxksT5PBjpH",
    "rsjFB8mPWqiZgPUaVh8XYqdfa59PE2d5LG", "rw2hzLZgiQ9q62KCuaTWuFHWfiX7JWg3wY",
    "rDqGA2GfveHypDguQ1KXrJzYymFZmKxEsF", "rGKHDyj4L6pc7DzRB6LWCR4YfZfzXj2Bdh",
    "rHGfmgv54kpc3QCZGRXEQKUhLPndbasbQr", "rMhkqz3DeU7GUUJKGZofusbrTwZe6bDyb1",
    "rMQ98K56yXJbDGv49ZSmW51sLn94Xe1mu1", "r4LxkCUXYTCUgwquN3BnsUxFacoVLjGFyF",
    "r4MoybfgCHDoUByYyMejimaX6a8CEtWtav", "r93oSNBKuFjuKt8GxhF8VYaGzzwsNDPaX5",
    "rDbWJ9C7uExThZYAwV8m6LsZ5YSX3sa6US", "rLAdBWnD6qufUTByWJXyBtC4hR3GSXaEbn",
    "rfakn148pevQPbpn38Hnn1mk7WxfdHdfAf", "rhyp1uMC9Xyj3Px8amUH3xVv6tbjYJkojs",
    "rDahLhHJaowRYn4hRkS9S2YpAeiTR8mjBF", "rEi8BzmV1mMZ9pN1nUd111mmX3zuZuvw8W",
    "rGtASNaiZMC2Xvjg2bR6b816TUz1gHgbZk", "rKveEyR1SrkWbJX214xcfH43ZsoGMb3PEv",
    "rNz6HfHBA3nReSbVPwM6YE39MQoeS5SqLU", "rNuF65SoNFRgi7KomddPeSpLhdB2Y7RnsN",
    "rGo1CzUcLiVBEQSqcf32pz5nEm38jTbhtk", "rU3hoiEM3uQb7ihCZiLJpk6Hm2UDYNiXSq",
    "rNKpohy2aF3ZJg27QLAhQHT5muoXYNrzSu", "rN6mwh6XAtwNH53sFLWySfMsqPcW1mzEnb",
    "rJAMeVrUyezc5TVrzwq7HUM4VzW4xUYZzR", "rE5Ekd2hTy62WNbCfpsN9DEC4bd8utr5Cx",
    "rpynXLU7rAHtdKmdwgiVqLSfz9xwDvK4hy", "rBZz5VCEXpYzvhN8jWCC2Sb2QVDzsM5WKs",
    "rffYK32pnicbmUvodKsLxTyQFJyEb23gaZ", "rBzM1P5zH3cssjqKqUT6uuxLWQAZkGmrrY",
    "r3F5NsyiGwVYs2Rs3cCcrVw4t5wZP2ZxRr", "rjWXZ8rKLz7B3w4nueAA12h9JmRDbHuuW",
    "rpQhAu8n7WwwNPFeqXPDVZyNx8ShAQrYZU", "r9NpyVfLfUG8hatuCCHKzosyDtKnBdsEN3",
    "rP61PT2XWpvD5dJRHj6naiZcUYpJDhTfpq", "r8TR1AeB1RDQFabM6i8UoFsRF5basqoHJ",
    "rB8ZssQ2DH7txEtJqyEA2ujKL1tkn6Cfue", "rDGgTp2TYfoTJ93AA5LTv8XhGvwC6ZTELG",
    "rfCrdBHBtJJaYd7MshSd5Ehs1A4c21gzj", "rhbWRsNE4v4neB5KvscrwCvcETv7c1vDJf",
    "rHowF3PqzyuaEVHzDmB9EqLJB8iJp5hWLa", "rhtufNsYfrozs4GvSq4HMYcR9y3dg8FWdC",
    "rhzCneCQznmXnPAh2CvCyNsDHeXr9K1rJ6", "rhzVLsX7yA57th3SS4cTYpPtVGADYaq9hb",
    "rJKuhw1toKvKjzHZCdHMkuUtGk1TdCxSBX", "rKL9wcwfcGft86TJhpWUzhNsjTa6fdHdrQ",
    "rLckToYxU7BpqAmFfoGgtoHZhF9NjvsK2D", "rMND5vHirAL1AUCDfqvGtBkgnEgVeB4X7h",
    "rN6dUmErSSHKAbevj96eJLuXSij7bW2Wmc", "rNBHWTdsxsg5SL86zb9DnCrEG2ZwGjjQ5r",
    "rNdTucQTbPSCM8zrmBYF98kvwQsNYG4RBi", "rNkXGevtbUNK1hz1dYE7Xen2pVq4ufkP4S",
    "rNRQcC1iDhSMachKVqVouNBM3bh6YtUsf3", "rP3YT2cmSznWXsieW8TLwknPPSxwwExXPx",
    "rPcmJZVwSa9NYn4ypyGjTtvLWnvySsRmVF", "rpQVujdWMw2odm8gQHiyGM7qrbkyQmf1sZ",
    "rUBvr8E4mBv5eTha45bB1f1uAwjGguBXSx", "rw73hpdbB5RgSGUFVx5jzZpahZKxrYkaMF",
    "rW7S8ZWyjkFic35o34khdSCv8d3LgJyYj", "rJqiMb94hyz41SBTNr2AyPNW8AzELa8nE",
    "r3kmLJN5D28dHuH8vZNUZpMC43pEHpaocV", "rGSxFjoqmWz54PycrgQBQ5dB6e7TUpMxzq",
    "rP5xpZ5KzPih69fLhG3NYvZEDfLmSEViUk", "rMY6Wm2RWQLN4d3Jjz15MKP74GJWVQE2pb",
    "rHH2gS6XikKoEt9i1xAxEBvXLHKFr7oLn8", "re3LGjhrCvthtWWwrfKbVJjXN9PYDeQDJ",
    "rLW75SfEdnGVsa3fTFkSaDTzXuFapwNYtf", "r9oLueGJ78wpDtx5R5Xtfx5P2fjFppcCuS",
    "rkPA5RwLVPnJgpcsrzYvHwx1HVfDb6zD3", "rBUDHw8us7ePyr1Qd1iFFRRZ58TkUUzWGD",
)
RATE_WINDOW_DAYS = 180


def _xrp_escrow(ledger) -> float:
    """Сколько XRP заперто в депо Ripple на данном леджере."""
    total = 0
    for acc in XRP_ESCROW_OWNERS:
        marker = None
        for _ in range(20):
            p = {"account": acc, "type": "escrow", "limit": 400, "ledger_index": ledger}
            if marker:
                p["marker"] = marker
            r = (_rpc("https://xrplcluster.com", {"method": "account_objects", "params": [p]}) or {}).get("result") or {}
            if r.get("error") == "actNotFound":  # счёта тогда ещё не было или он закрыт
                break
            if r.get("status") != "success":
                raise ValueError(f"xrpl {acc}: {r.get('error')}")
            total += sum(int(o["Amount"]) for o in r.get("account_objects", [])
                         if o.get("LedgerEntryType") == "Escrow" and o.get("Account") == acc)
            marker = r.get("marker")
            if not marker:
                break
    return total / 1e6


def _rate_fetchers() -> dict:
    """Тикер → функция, дающая (прирост оборота в месяц, за сколько дней)
    прямо по истории сети — без недели ожидания, как у _supply_fetchers."""

    def xrp():
        r = (_rpc("https://xrplcluster.com", {"method": "ledger", "params": [{"ledger_index": "validated"}]}) or {})
        cur = int(r["result"]["ledger"]["ledger_index"])
        # Леджер закрывается раз в 3,9 с: так находим леджер полгода назад.
        back = cur - int(RATE_WINDOW_DAYS * 86400 / 3.9)
        return (_xrp_escrow(back) - _xrp_escrow(cur)) / RATE_WINDOW_DAYS * 30.44, RATE_WINDOW_DAYS

    return {"XRP": xrp}


# Какой строкой книги считается измеренный прирост: у сетей — «emission»,
# у XRP — выдача из депо Ripple («treasury»).
MEASURE_KIND = {"XRP": "treasury", "A": "community", "RAY": "community"}


def _rate_record(today: str) -> None:
    """Пересчитать прирост по истории сети (раз в сутки)."""
    with _stake_live_lock:
        rates = _STAKE_LIVE.setdefault("_rate", {})
    for sym, fn in _rate_fetchers().items():
        if (rates.get(sym) or [None, None, ""])[2] == today:
            continue
        try:
            rate, days = fn()
        except Exception:  # noqa: BLE001 — одна сеть не должна ронять остальные
            continue
        with _stake_live_lock:
            rates[sym] = [round(rate), days, today]


def _supply_record(today: str) -> None:
    """Записать выпуск за сегодня: одна точка в сутки, 60 суток истории."""
    with _stake_live_lock:
        hist = _STAKE_LIVE.setdefault("_sup", {})
    for sym, fn in _supply_fetchers().items():
        try:
            v = fn()
        except Exception:  # noqa: BLE001 — одна сеть не должна ронять остальные
            continue
        if not v or v <= 0:
            continue
        with _stake_live_lock:
            rows = [r for r in hist.get(sym, []) if r[0] != today]
            # Скачок больше 5% за сутки — сбой источника, а не эмиссия.
            if rows and abs(v / rows[-1][1] - 1) > 0.05:
                continue
            rows.append([today, round(v, 4)])
            hist[sym] = rows[-SUPPLY_KEEP_DAYS:]


def measured_emission() -> dict[str, tuple[float, int]]:
    """Тикер → (прирост выпуска в месяц, за сколько дней измерено), от недели
    наблюдений. Отрицательный прирост — сжигание больше выпуска."""
    out = {}
    with _stake_live_lock:
        hist = dict(_STAKE_LIVE.get("_sup", {}))
    for sym, rows in hist.items():
        if len(rows) < 2:
            continue
        d0 = time.mktime(time.strptime(rows[0][0], "%Y-%m-%d"))
        d1 = time.mktime(time.strptime(rows[-1][0], "%Y-%m-%d"))
        days = round((d1 - d0) / 86400)
        if days >= SUPPLY_MIN_DAYS:
            out[sym] = ((rows[-1][1] - rows[0][1]) / days * 30.44, days)
    with _stake_live_lock:
        rates = dict(_STAKE_LIVE.get("_rate", {}))
    for sym, (rate, days, _at) in rates.items():
        out[sym] = (rate, days)
    return out


def _book_measured(now: float | None = None) -> tuple[list[dict], dict[str, dict]]:
    """Книга с фактом вместо оценки. Строка, что идёт сейчас (у сетей —
    «emission», у XRP — выдача из депо), получает прирост, измеренный по
    сети; следующие строки того же рода — прежнее снижение по правилам
    протокола, но от измеренного уровня (тот же множитель). Если сжигание
    больше выпуска (прирост отрицательный), в календаре остаётся выдача
    наградой — она и есть давление продаж, — а факт уходит в ответ отдельно,
    и приложение пишет, что монет на деле становится меньше.
    Возвращает книгу и {тикер: {d: дней, r: прирост в месяц}}."""
    meas = measured_emission()
    if not meas:
        return UNLOCK_BOOK, {}
    ym = time.strftime("%Y-%m", time.gmtime(now or time.time()))

    def kind(st):
        return st[-2] if st[-1] == "est" else st[-1]

    book, used = [], {}
    for c in UNLOCK_BOOK:
        m = meas.get(c["s"])
        want = MEASURE_KIND.get(c["s"], "emission")
        steps = c["plan"] if isinstance(c["plan"], list) else []
        runs = [st for st in steps if st[0] == "m" and kind(st) == want]
        # Строка, что идёт сейчас: начата и не кончилась; до начала — ближайшая.
        cur = next((st for st in runs if st[2] <= ym and (st[3] is None or st[3] >= ym)), None) \
            or next((st for st in sorted(runs, key=lambda st: st[2]) if st[2] > ym), None)
        if not m or not cur or not cur[4]:
            book.append(c)
            continue
        rate, days = m
        used[c["s"]] = {"d": days, "r": round(rate)}
        if rate <= 0:
            book.append(c)
            continue
        k = rate / cur[4]
        plan = [("m", st[1], st[2], st[3], round(st[4] * k), want) if st in runs and st[2] >= cur[2] else st
                for st in steps]
        c2 = dict(c, plan=plan)
        # Оценкой монета остаётся, только если оценено что-то ещё.
        if all(st in runs for st in steps):
            c2.pop("est", None)
        book.append(c2)
    return book, used


def _stake_live_load() -> None:
    try:
        with open(STAKE_LIVE_FILE, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            with _stake_live_lock:
                _STAKE_LIVE.update(data)
    except (OSError, ValueError):
        pass


def stake_live_refresh() -> int:
    """Один проход по сетям. Цифра принимается, только если она не дальше
    чем втрое от записанной в книге: сбой обозревателя не должен показать
    ноль или триллион. Возвращает, сколько монет обновлено."""
    book = {c["s"]: c for c in UNLOCK_BOOK}
    today = time.strftime("%Y-%m-%d", time.gmtime())
    done = 0
    _supply_record(today)
    _rate_record(today)
    for sym, fn in _stake_fetchers().items():
        coin = book.get(sym)
        snap = coin.get("staked") if coin else None
        if not snap:
            continue
        try:
            n, apy = fn()
        except Exception:  # noqa: BLE001 — одна сеть не должна ронять остальные
            continue
        if not n or not (snap[1] / 3 <= n <= snap[1] * 3):
            continue
        row = {"at": today, "n": round(n)}
        if apy is not None and 0 <= apy < 200:
            row["y"] = round(apy, 2)
        with _stake_live_lock:
            _STAKE_LIVE[sym] = row
        done += 1
    try:
        tmp = STAKE_LIVE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            with _stake_live_lock:
                json.dump(_STAKE_LIVE, f)
        os.replace(tmp, STAKE_LIVE_FILE)
    except OSError:
        pass
    return done


def stake_live_refresher() -> None:
    _stake_live_load()
    while True:
        try:
            n = stake_live_refresh()
            sys.stderr.write(f"[api] staking snapshots refreshed: {n}\n")
            with _stake_live_lock:
                sup = len(_STAKE_LIVE.get("_sup", {}))
                rates = {k: v[0] for k, v in _STAKE_LIVE.get("_rate", {}).items()}
            sys.stderr.write(f"[api] supply recorded: {sup} coins, measured: {len(measured_emission())}, "
                             f"direct rates: {rates}\n")
        except Exception as e:  # noqa: BLE001
            sys.stderr.write(f"[api] staking refresh failed: {e}\n")
        time.sleep(STAKE_LIVE_TTL_S)


def unlock_stakes() -> dict:
    """Сколько монет в стейкинге у монет книги: {тикер: {n, p, at} | None}.

    Снимок из книги (поле «staked»): n — монет, p — % от оборота на ту же
    дату, at — дата снимка. None — у монеты стейкинга нет вовсе (майнинг,
    мем, токен без механизма). Монеты без поля не попадают сюда — приложение
    пишет «нет данных», а не ноль.
    """
    out: dict = {}
    for c in UNLOCK_BOOK:
        if "staked" not in c:
            continue
        st = c["staked"]
        if st is None:
            out[c["s"]] = None
            continue
        at, n = st[0], st[1]
        live = _STAKE_LIVE.get(c["s"])
        if live and live.get("at", "") > at:
            at, n = live["at"], live["n"]
        # Третье число — база доли вместо оборота: у APT, SUI, HYPE в
        # стейкинге и ещё запертые доли, у AERO оборот считают без veAERO.
        base = st[2] if len(st) > 2 else (c["circ"][1] if c.get("circ") else 0)
        row = {"n": round(n), "p": round(n / base * 100, 1) if base else None, "at": at,
               "of": "supply" if len(st) > 2 else "circ"}
        # Доходность стейкинга, % в год (снимок «apy»): сколько платят тем,
        # кто застейкал. Рядом приложение ставит рост выпуска — видно, растёт
        # ли доля стейкера на деле.
        if c.get("apy"):
            row["y"] = c["apy"][1]
        if live and "y" in live and live.get("at", "") > (c.get("apy") or ("",))[0]:
            row["y"] = live["y"]
        out[c["s"]] = row
    return out


# --- Объём торгов --------------------------------------------------------------
# Разлок в долях оборота не говорит, переварит ли его рынок: 1% оборота у
# ликвидной монеты — пустяк, у неликвидной — обвал. Мерило — сколько дней
# всех торгов монетой занимает выходящая сумма. Объём — сумма спотовых
# торгов к доллару на семи биржах, по одному запросу на биржу за всё сразу.
VOL_TTL_S = 3600
_VOL_RAW: tuple[float, dict] = (0.0, {})
_vol_lock = threading.Lock()


def _spot_tickers() -> dict[str, list[tuple[float, float]]]:
    """Монета → [(цена, объём за сутки в $)] по биржам, пары к USDT/USDC."""
    out: dict[str, list[tuple[float, float]]] = {}

    def add(base: str, last, vol) -> None:
        px, v = _fnum(last), _fnum(vol)
        if base and px > 0 and v > 0:
            out.setdefault(base.upper(), []).append((px, v))

    def split(sym: str, sep: str = "") -> tuple[str, bool]:
        for q in ("USDT", "USDC"):
            tail = sep + q
            if sym.endswith(tail):
                return sym[: -len(tail)], True
        return "", False

    for url, rows, pick in (
        ("https://data-api.binance.vision/api/v3/ticker/24hr", lambda j: j if isinstance(j, list) else [],
         lambda x: (split(x.get("symbol", "")), x.get("lastPrice"), x.get("quoteVolume"))),
        ("https://api.bybit.com/v5/market/tickers?category=spot", lambda j: ((j or {}).get("result") or {}).get("list") or [],
         lambda x: (split(x.get("symbol", "")), x.get("lastPrice"), x.get("turnover24h"))),
        ("https://www.okx.com/api/v5/market/tickers?instType=SPOT", lambda j: (j or {}).get("data") or [],
         lambda x: (split(x.get("instId", ""), "-"), x.get("last"), x.get("volCcy24h"))),
        ("https://api.gateio.ws/api/v4/spot/tickers", lambda j: j if isinstance(j, list) else [],
         lambda x: (split(x.get("currency_pair", ""), "_"), x.get("last"), x.get("quote_volume"))),
        ("https://api.bitget.com/api/v2/spot/market/tickers", lambda j: (j or {}).get("data") or [],
         lambda x: (split(x.get("symbol", "")), x.get("lastPr"), x.get("quoteVolume"))),
        ("https://api.kucoin.com/api/v1/market/allTickers", lambda j: ((j or {}).get("data") or {}).get("ticker") or [],
         lambda x: (split(x.get("symbol", ""), "-"), x.get("last"), x.get("volValue"))),
        ("https://api.mexc.com/api/v3/ticker/24hr", lambda j: j if isinstance(j, list) else [],
         lambda x: (split(x.get("symbol", "")), x.get("lastPrice"), x.get("quoteVolume"))),
    ):
        j = get_json(url, 25)
        for x in rows(j) if j is not None else []:
            if not isinstance(x, dict):
                continue
            (base, ok), last, vol = pick(x)
            if ok:
                add(base, last, vol)
    return out


def spot_volumes(ref_px: dict[str, float]) -> dict[str, float]:
    """Суточный объём по монетам книги. Биржа засчитывается, только если её
    цена в пределах 15% от нашей: у тезок (PRL — Pearl и Perle) чужой объём
    иначе попал бы в чужую монету."""
    at, raw = _VOL_RAW
    if time.time() - at > VOL_TTL_S and _vol_lock.acquire(blocking=False):
        # Семь бирж — это секунды двадцать; календарь их не ждёт: объёмы
        # догружаются в стороне и появятся со следующей сборкой.
        def pull() -> None:
            global _VOL_RAW
            try:
                fresh = _spot_tickers()
                if fresh:
                    _VOL_RAW = (time.time(), fresh)
            finally:
                _vol_lock.release()
        threading.Thread(target=pull, daemon=True, name="volumes").start()
    out = {}
    for sym, ref in ref_px.items():
        if not ref:
            continue
        v = sum(vol for px, vol in raw.get(sym, []) if abs(px / ref - 1) <= 0.15)
        if v > 0:
            out[sym] = round(v)
    return out


# --- Как цена встречала прошлые разлоки -------------------------------------
# По прошлым выдачам той же книги (последние два года, от 0,3% оборота):
# цена накануне против цены через неделю, и то же самое против BTC — чтобы
# отделить разлок от общего движения рынка. Свечи — дневные, Binance, при
# неудаче Gate. Пересчёт раз в сутки своим потоком.
REACT_TTL_S = 24 * 3600
REACT_MIN_SHARE = 0.003
_REACT: dict[str, dict] = {}


def _daily_closes(sym: str) -> dict[int, float]:
    """День (полночь UTC, сек) → цена закрытия."""
    out: dict[int, float] = {}
    j = get_json(f"https://data-api.binance.vision/api/v3/klines?symbol={sym}USDT&interval=1d&limit=1000", 20)
    if isinstance(j, list) and j:
        for k in j:
            out[int(k[0]) // 1000] = _fnum(k[4])
        return out
    j = get_json(f"https://api.gateio.ws/api/v4/spot/candlesticks?currency_pair={sym}_USDT&interval=1d&limit=1000", 20)
    if isinstance(j, list):
        for k in j:
            out[int(_fnum(k[0]))] = _fnum(k[2])
    return out


def _past_unlocks(coin: dict, now: float) -> list[int]:
    """Дни прошлых разлоков монеты за два года, от 0,3% оборота."""
    days: dict[int, float] = {}
    for ts, _kind, amt, who, _est in _plan_steps(coin, now):
        if who == "emission" or ts >= now - 8 * 86400 or ts < now - 2 * 365 * 86400:
            continue
        days[ts] = days.get(ts, 0.0) + amt
    circ = coin["circ"][1] or 1
    return sorted(ts for ts, a in days.items() if a / circ >= REACT_MIN_SHARE)


def unlock_reactions(now: float | None = None) -> dict[str, dict]:
    now = now or time.time()
    btc = _daily_closes("BTC")
    mids = hl_mids()
    out: dict[str, dict] = {}
    nopx = {c["s"] for c in UNLOCK_BOOK if c.get("nopx")}
    for coin in UNLOCK_BOOK:
        sym = coin["s"]
        if sym in nopx:
            continue
        days = _past_unlocks(coin, now)[-12:]
        if len(days) < 2:
            continue
        closes = _daily_closes(sym)
        if not closes:
            continue
        # Та ли это монета: последняя свеча рядом с нашей ценой.
        ref = mids.get(sym) or spot_px(sym)
        last = closes[max(closes)]
        if ref and last and abs(last / ref - 1) > 0.25:
            continue
        moves, vs_btc = [], []
        for d in days:
            p0, p7 = closes.get(d - 86400), closes.get(d + 7 * 86400)
            if not p0 or not p7:
                continue
            r = p7 / p0 - 1
            moves.append(r)
            b0, b7 = btc.get(d - 86400), btc.get(d + 7 * 86400)
            if b0 and b7:
                vs_btc.append(r - (b7 / b0 - 1))
        # Медиана, а не среднее: пара взлётов на новостях не должна
        # выдавать себя за обычную реакцию на разлок.
        if len(moves) >= 3:
            out[sym] = {"n": len(moves), "med": round(statistics.median(moves) * 100, 1),
                        "down": sum(1 for r in moves if r < 0),
                        "btc": round(statistics.median(vs_btc) * 100, 1) if vs_btc else None}
    return out


def reactions_refresher() -> None:
    global _REACT
    time.sleep(20)
    while True:
        try:
            fresh = unlock_reactions()
            if fresh:
                _REACT = fresh
            sys.stderr.write(f"[api] unlock reactions: {len(fresh)} coins\n")
        except Exception as e:  # noqa: BLE001
            sys.stderr.write(f"[api] unlock reactions failed: {e}\n")
        time.sleep(REACT_TTL_S)


def _unlocks_build() -> dict:
    """Календарь разлоков с ценой и долей от оборота — сборка целиком.

    Не ответил Hyperliquid — список всё равно отдаётся, с количеством монет
    и долей оборота, без долларов. Цены монет, которых на Hyperliquid нет,
    спрашиваются у бирж все сразу, а не по одной: по одной это было по
    секунде-две на монету, и первый после паузы запрос ждал их все.
    """
    now = time.time()
    book, measured = _book_measured()
    events = unlock_events(now, book)
    mids = hl_mids()
    # Тезки: у Pearl тикер PRL, а биржи под PRL торгуют Perle. Чужую цену
    # не показываем — такие монеты идут без долларов.
    nopx = {c["s"] for c in UNLOCK_BOOK if c.get("nopx")}
    need = sorted({e["sym"] for e in events if not mids.get(e["sym"]) and e["sym"] not in nopx})
    spot: dict[str, float] = {}
    if need:
        with ThreadPoolExecutor(max_workers=min(8, len(need))) as pool:
            for sym, px in zip(need, pool.map(spot_px, need)):
                spot[sym] = px
    items = []
    for e in events:
        price = 0.0 if e["sym"] in nopx else mids.get(e["sym"], 0.0) or spot.get(e["sym"], 0.0)
        circ = e["circ"]
        e["price"] = price or None
        e["usd"] = round(e["tokens"] * price) if price else None
        # Давление на цену — доля от того, что уже в обороте: 1% от оборота
        # у монеты с тонкой ликвидностью весит больше, чем круглая сумма.
        e["pct"] = round(e["tokens"] / circ * 100, 2) if circ else None
        e["mcap"] = round(circ * price) if circ and price else None
        items.append(e)
    return {"ok": True, "at": int(now), "priced": bool(mids), "items": items,
            # Все проверенные монеты вне календаря и монеты календаря без
            # эмиссии — кодом причины: приложение пишет, почему их нет,
            # а не молчит, как будто монету не нашли.
            "none": {k: v[0] for k, v in UNLOCK_SKIPPED.items()},
            "noEmit": {k: v[0] for k, v in NO_EMISSION.items()},
            "stake": unlock_stakes(),
            # Выпуск: всего создано (где есть доли без графика) и потолок —
            # для полного круга и полной оценки (FDV).
            "supply": {k: {"t": v[0], "m": v[1]} for k, v in UNLOCK_SUPPLY.items()},
            # Суточный объём торгов, $: разлок в днях торгов считает приложение.
            "vol": spot_volumes({e["sym"]: e["price"] or 0.0 for e in items}),
            # Как цена встречала прошлые разлоки: за неделю, в среднем.
            "react": _REACT,
            # Эмиссия по факту сети: тикер → {d: дней измерения, r: прирост
            # выпуска в месяц, отрицательный — сжигание больше}.
            "measured": measured}


# Готовый календарь в памяти. Раньше он собирался на каждый запрос, и экран
# открывался секунды: цены с Hyperliquid живут двадцать секунд, биржевые —
# минуту, и первый запрос после них ждал сеть. Теперь запрос отдаёт готовое
# сразу, а свежее собирается в стороне раз в минуту.
UNLOCKS_TTL_S = 60.0
_UNL_READY: dict = {}
_unl_ready_at = 0.0
_unl_building = False
_unl_ready_lock = threading.Lock()


def _unlocks_refresh() -> None:
    global _UNL_READY, _unl_ready_at, _unl_building
    try:
        data = _unlocks_build()
        with _unl_ready_lock:
            # Без цен свежая сборка хуже прошлой с ценами — оставляем прошлую.
            if data["priced"] or not _UNL_READY:
                _UNL_READY = data
            _unl_ready_at = time.monotonic()
    except Exception as e:
        sys.stderr.write(f"[api] unlocks: {e}\n")
    finally:
        with _unl_ready_lock:
            _unl_building = False


def unlocks() -> dict:
    """Календарь из памяти; устаревший обновляется в фоне. Прошедшие дни
    отсекаются на каждом ответе — сборка могла случиться до полуночи."""
    global _unl_building
    with _unl_ready_lock:
        have = bool(_UNL_READY)
        if not have:
            _unl_building = True
    if not have:
        _unlocks_refresh()
    with _unl_ready_lock:
        if time.monotonic() - _unl_ready_at >= UNLOCKS_TTL_S and not _unl_building:
            _unl_building = True
            threading.Thread(target=_unlocks_refresh, daemon=True, name="unlocks").start()
        data = _UNL_READY
    day0 = int(time.time() // 86400 * 86400)
    return {**data, "items": [e for e in data.get("items", []) if e["ts"] >= day0]}


# Токенизированные металлы торгуются и обычным перпом, без двоеточия в имени.
# Держим список отдельно, чтобы они не оседали в крипте: XAU — золото, XAG —
# серебро, XPT — платина, XPD — палладий; остальное это их обёртки.
METAL_SYMS = {
    "XAU", "PAXG", "XAUT", "KAU", "GOLD",
    "XAG", "KAG", "SILVER",
    "XPT", "XPD",
}


def hl_full_name(sym: str) -> str:
    """Имя инструмента так, как его пишет биржа: «xyz:SP500».

    Контракта у перпов нет — это не токен, а рынок, — и единственное, что тут
    можно скопировать и куда-то вставить, это его полное имя.
    """
    key = (sym or "").upper().replace(" ", "")
    if not key:
        return ""
    if ":" in key:
        head, _, tail = key.partition(":")
        return f"{head.lower()}:{tail}"
    return HL_COIN.get(key) or hl_markets().get(key) or key


def coin_class(coin: str) -> str:
    """Крипта или «не крипта» — акции, индексы, металлы, сырьё.

    Главный признак — состав площадок HIP-3, взятый у самой биржи. Пока карта
    не загрузилась, работает запасное правило: двоеточие в имени и список
    тикеров металлов. Оно ловит меньше, зато не требует сети.
    """
    c = (coin or "").upper()
    # Имя приходит по-разному: у одних площадок с приставкой — «XYZ:CL», — у
    # других коротким. Смотрим в карту по короткому: в ней ключи такие.
    bare = c.split(":")[-1]
    # Металлы остаются металлами даже когда торгуются обычным перпом на
    # основной площадке: PAXG и XAUT это золото, а не монета сама по себе.
    if bare in METAL_SYMS:
        return "rwa"
    mkt = hl_markets()
    if mkt:
        # Приставка сама по себе ничего не решает: на HIP-3 торгуют и
        # биткоином, «HYNA:BTC», а он крипта. В карте таких имён нет —
        # они отсеяны по основной площадке, — поэтому ответ верный.
        return "rwa" if bare in mkt else "crypto"
    return "rwa" if ":" in c or c in METAL_SYMS else "crypto"


def ls_scan(hl: sqlite3.Connection | None, since: int) -> list[dict] | None:
    """Все монеты окна: сколько денег двинуло цену вверх и сколько вниз.

    Считается всё движение, а не одни открытия: закрытие позиции — такая же
    сделка на рынке, как и открытие, и ликвидация тоже. Раньше сюда шли
    только открытия, и карточка показывала «96% в лонге» в час, когда киты
    лонги как раз распродавали.
    """
    if not hl or not table_exists(hl, "hl_fills"):
        return []
    cset = cols(hl, "hl_fills")
    if "dir_code" not in cset:
        return []
    # Переворот позиции в dir_code потерял направление: и «Long > Short», и
    # «Short > Long» записаны одной пятёркой. Исходный текст лежит рядом, в
    # колонке dir, и по нему направление восстанавливается. Нет колонки —
    # перевороты просто не считаем, как было раньше.
    has_dir = "dir" in cset
    flip_up = " OR (dir_code=5 AND dir LIKE '%Short > Long%')" if has_dir else ""
    flip_dn = " OR (dir_code=5 AND dir LIKE '%Long > Short%')" if has_dir else ""
    flip_any = (" OR (dir_code=5 AND (dir LIKE '%Short > Long%' "
                "OR dir LIKE '%Long > Short%'))") if has_dir else ""
    ban = (
        "AND wallet NOT IN (SELECT wallet FROM hl_banned) "
        if table_exists(hl, "hl_banned")
        else ""
    )
    try:
        # Вверх тянут не только открытые лонги: закрытый шорт — это выкуп,
        # то есть та же покупка, а вынесенный по ликвидации шорт — выкуп
        # принудительный. Вниз — открытый шорт, закрытый лонг и вынесенный
        # лонг. Считать одни открытия значило не видеть распродажи вовсе:
        # кит мог сливать лонг на миллион, а карточка показывала «в лонге»,
        # потому что кто-то рядом открыл лонг на тысячу.
        #
        #   1 открыл лонг   4 закрыл шорт   7 вынесло шорт   → вверх
        #   2 открыл шорт   3 закрыл лонг   6 вынесло лонг   → вниз
        #
        # Код 8 — ликвидация, у которой сторона неизвестна: её не считаем
        # ни туда, ни сюда, приписывать наугад хуже, чем пропустить.
        rows = hl.execute(
            "SELECT coin, "
            f"SUM(CASE WHEN dir_code IN (1,4,7){flip_up} "
            "     THEN notional_nanos ELSE 0 END) lng, "
            f"SUM(CASE WHEN dir_code IN (2,3,6){flip_dn} "
            "     THEN notional_nanos ELSE 0 END) shrt, "
            "COUNT(DISTINCT wallet) w "
            "FROM hl_fills "
            "WHERE ts >= ? AND notional_nanos > 0 "
            f"AND (dir_code IN (1,2,3,4,6,7){flip_any}) "
            f"{ban}"
            "GROUP BY coin",
            (since * 1000,),
        ).fetchall()
    except sqlite3.Error as e:
        # Сбой чтения — не «за окно ничего нет». Пустой список ушёл бы в
        # кэш на полторы минуты, и экран всё это время писал бы «данных нет».
        sys.stderr.write(f"[api] ls scan: {e}\n")
        return None

    out: list[dict] = []
    for r in rows:
        lng, shrt = usd(r["lng"]), usd(r["shrt"])
        total = lng + shrt
        if total <= 0:
            continue
        sym = str(r["coin"] or "?").upper()
        out.append({
            "sym": sym,
            # Полное имя — то, что можно скопировать. Считает сервер: у него
            # карта площадок, а в базе имя лежит вперемешку, с приставкой и без.
            "full": hl_full_name(sym),
            # Значок собирает сервер: только он знает, под каким полным именем
            # инструмент лежит у биржи.
            "icon": coin_icon(sym),
            "cls": coin_class(sym),
            "long": lng,
            "short": shrt,
            "net": lng - shrt,
            # Доля денег в лонге, в процентах. Читается без деления в уме:
            # 70 — семь десятых денег ставят на рост.
            "pct": round(lng / total * 100, 1),
            "w": int(r["w"] or 0),
        })
    # По обороту, а не по перекосу: монета с миллионом в лонге интереснее той,
    # где сто долларов и все в лонг.
    out.sort(key=lambda r: -(r["long"] + r["short"]))
    return out


def ls_rows_cached(hl: sqlite3.Connection | None, win: str) -> list[dict]:
    """Список монет окна из памяти, с фоновым обновлением — как у потока."""
    sec = FLOW_WINDOWS.get(win)
    if not sec:
        return []
    with _ls_lock:
        hit = _LS_ROWS.get(win)
        if hit:
            if time.monotonic() - hit[0] >= FLOW_ROWS_TTL and win not in _ls_busy:
                _ls_busy.add(win)
                threading.Thread(target=_ls_rebuild, args=(win, sec), daemon=True).start()
            return hit[1]
    rows = ls_scan(hl, now() - sec)
    if rows is None:
        return []
    ls_rows_put(win, rows)
    return rows


def ls_rows_put(win: str, rows: list[dict]) -> None:
    with _ls_lock:
        _LS_ROWS[win] = (time.monotonic(), rows)


def _ls_rebuild(win: str, sec: int) -> None:
    con = None
    try:
        con = open_db(HL_DB)
        if con:
            rows = ls_scan(con, now() - sec)
            # Сбой — оставляем прошлый список, а не пустоту.
            if rows is not None:
                ls_rows_put(win, rows)
    except Exception as e:
        sys.stderr.write(f"[api] ls rows {win}: {e}\n")
    finally:
        if con:
            try:
                con.close()
            except Exception:
                pass
        with _ls_lock:
            _ls_busy.discard(win)


def ls_totals(rows: list[dict]) -> dict:
    """Итог по списку монет: сколько денег на рост, сколько на падение."""
    lng = sum(c["long"] for c in rows)
    shrt = sum(c["short"] for c in rows)
    return {
        "long": lng,
        "short": shrt,
        "net": lng - shrt,
        "pct": round(lng / (lng + shrt) * 100, 1) if lng + shrt > 0 else 0.0,
        "coins": len(rows),
    }


def ls_pack(rows_by_win: dict[str, list[dict]]) -> dict:
    """Лонг/шорт по окнам в виде выгрузки: итоги и первая страница монет.

    Итоги считаются отдельно для крипты и для акций с золотом: у них разные
    размеры и разные настроения, и общая цифра, где сотня миллионов биткоина
    смешана с парой миллионов в акциях, не говорит ни о том, ни о другом."""
    by_win = {}
    for key, coins in rows_by_win.items():
        crypto = [c for c in coins if c["cls"] == "crypto"]
        rwa = [c for c in coins if c["cls"] == "rwa"]
        by_win[key] = {
            **ls_totals(coins),
            "crypto": {**ls_totals(crypto), "rows": [dict(c) for c in crypto[:FLOW_ROWS]]},
            "rwa": {**ls_totals(rwa), "rows": [dict(c) for c in rwa[:FLOW_ROWS]]},
            "rows": [dict(c) for c in coins[:FLOW_ROWS]],
        }
    return by_win


def load_ls(hl: sqlite3.Connection | None) -> dict:
    """Лонг/шорт по окнам — в общую выгрузку, как и поток.

    Из памяти (ls_rows_cached), а не пятью свежими проходами по таблице
    сделок за год на каждую сборку раз в полминуты: это было тяжело, сборка
    не укладывалась в бюджет, кусок пропускался, и экран писал «данных нет».
    Память обновляется своим потоком раз в FLOW_ROWS_TTL."""
    return ls_pack({key: ls_rows_cached(hl, key) for key in FLOW_WINDOWS})


def ls_from_memory() -> dict:
    """Лонг/шорт из памяти без похода в базу — на случай, когда сборке не
    хватило времени: лучше чуть старые цифры, чем пустой экран."""
    with _ls_lock:
        got = {k: v[1] for k, v in _LS_ROWS.items() if k in FLOW_WINDOWS}
    return ls_pack(got) if got else {}


def ls_search(hl: sqlite3.Connection | None, win: str, q: str, limit: int = 40,
              offset: int = 0, side: str = "all", cls: str = "crypto") -> dict:
    """Страница лонг/шорта: те же поиск, фильтр и смещение, что у потока."""
    if win not in FLOW_WINDOWS:
        return {"rows": [], "total": 0}
    limit = max(1, min(int(limit or 40), 100))
    offset = max(0, min(int(offset or 0), 5000))
    allrows = ls_rows_cached(hl, win)
    if cls in ("crypto", "rwa"):
        allrows = [r for r in allrows if r["cls"] == cls]
    needle = (q or "").strip().upper()
    if needle:
        allrows = [r for r in allrows if needle in (r["sym"] or "")]
    # «Лонг» и «шорт» здесь — перевес, а не знак: монета попадает в лонговые,
    # если больше половины денег зашло на рост.
    if side == "in":
        allrows = [r for r in allrows if r["pct"] >= 50]
    elif side == "out":
        allrows = [r for r in allrows if r["pct"] < 50]
    # Итог по выбранному — для сводки над списком, когда в общей выгрузке
    # раздела нет (сборка его пропустила): экран не остаётся пустым.
    return {"rows": [dict(r) for r in allrows[offset:offset + limit]], "total": len(allrows),
            "sum": ls_totals(allrows)}


def load_flow(cur: sqlite3.Connection) -> dict:
    windows = (("1", 3600), ("6", 21600), ("24", 86400), ("168", 604800), ("720", 2592000))
    tnow = now()
    by_win = {}
    for key, sec in windows:
        coins = flow_scan(cur, tnow - sec)
        # Тот же список пригодится страницам и фильтрам — незачем считать его
        # там заново.
        flow_rows_put(key, coins)
        buy_t = sum(c["buy"] for c in coins)
        sell_t = sum(c["sell"] for c in coins)
        # Копии: строки показанной страницы обрастают логотипом, хвостом
        # адреса и линией, а в кэше должен лежать чистый результат обхода.
        shown = [dict(c) for c in coins[:FLOW_ROWS]]
        flow_finish(cur, shown, tnow - sec, sec)
        by_win[key] = {
            "net": buy_t - sell_t,
            # Число монет окна целиком, а не длина показанного куска.
            "coins": len(coins),
            "buy": buy_t,
            "sell": sell_t,
            # Сколько монет в притоке и сколько в оттоке. Одна крупная монета
            # способна увести общий итог в плюс, когда продают почти всё
            # остальное; счёт монет — единственное, что это показывает. Он же
            # служит счётчиком для отфильтрованного списка, поэтому число над
            # списком видно до первого запроса.
            "up": sum(1 for c in coins if c["net"] > 0),
            "dn": sum(1 for c in coins if c["net"] < 0),
            "tr": market_trend(cur, tnow - sec, sec),
            "rows": shown,
        }
    # Здесь стоял проход по всем показанным строкам с price_pack ради полей
    # c1, c6 и c24 — изменения цены за час, шесть часов и сутки. Их не читает
    # ни один экран: карточка монеты берёт эти числа из своего справочника
    # coins, а не из строки потока. А стоил проход дорого — двести вызовов,
    # каждый с выборкой истории цены, восемьдесят секунд на боевой базе. И
    # это на каждую перестройку тридцатисекундного кэша.
    #
    # Адрес контракта в строке уже есть: его кладёт flow_scan.
    return by_win


FLOW_WINDOWS = {"1": 3600, "6": 21600, "24": 86400, "168": 604800, "720": 2592000}


_SYM_MAP: dict[str, str] = {}
_SYM_MAP_AT = 0.0


def symbol_map(cur: sqlite3.Connection) -> dict[str, str]:
    """Все тикеры разом — вместо похода в базу на каждую строку.

    Отбор «у токена есть тикер» раньше стоял прямо в запросе, через EXISTS с
    lower() по обе стороны. lower() убивает индекс token_cache: на боевой
    базе один такой запрос занимал 109 секунд вместо 0,24, а выполнялся он
    по разу на каждое из пяти окон плюс столько же на подсчёт. Перестройка
    кэша не заканчивалась никогда, и приложение теряло сервер.

    Альтернатива — спрашивать тикер построчно, как symbol_of, — не лучше:
    двенадцать тысяч отдельных SELECT'ов это девять секунд. Один обход
    таблицы отдаёт тот же ответ за миллисекунды.
    """
    global _SYM_MAP, _SYM_MAP_AT
    if _SYM_MAP and time.time() - _SYM_MAP_AT < 60:
        return _SYM_MAP
    out: dict[str, str] = {}
    if table_exists(cur, "token_cache"):
        try:
            for a, sym in cur.execute("SELECT address, symbol FROM token_cache"):
                s = str(sym or "").upper().strip()
                if a and s and s != "UNKNOWN":
                    out[str(a).lower()] = s
        except sqlite3.Error as e:
            sys.stderr.write(f"[api] symbol map: {e}\n")
            return _SYM_MAP
    _SYM_MAP, _SYM_MAP_AT = out, time.time()
    return out


TREND_BUCKETS = 24


def market_trend(cur: sqlite3.Connection, since: int, sec: int,
                 buckets: int = TREND_BUCKETS) -> list[float]:
    """Накопленный поток по всему окну — одной линией на весь рынок.

    Считается по тем же монетам, что стоят в списке: только с известным
    тикером. Иначе конец линии не сошёлся бы с числом над ней, а это ровно та
    ошибка, из-за которой линия монеты когда-то противоречила своему итогу.

    Поэтому группируем по паре «монета и корзина», а не по одной корзине:
    отсев по тикеру возможен только когда монета в строке есть.
    """
    if not table_exists(cur, "trades") or sec <= 0:
        return []
    ban = (
        "AND NOT EXISTS (SELECT 1 FROM ignored_wallets iw "
        "WHERE iw.wallet = t.wallet AND iw.permanent = 1) "
        if table_exists(cur, "ignored_wallets")
        else ""
    )
    step = max(1, sec // buckets)
    try:
        rows = cur.execute(
            "SELECT t.token, (t.timestamp - ?) / ? b, "
            "TOTAL(CASE WHEN t.is_buy=1 THEN t.usd_nanos ELSE -t.usd_nanos END) net "
            "FROM trades t "
            "WHERE t.timestamp >= ? AND t.usd_nanos BETWEEN ? AND ? "
            f"{ban}"
            "GROUP BY t.token, b",
            (since, step, since, MIN_TRADE_USD_NANOS, MAX_SPOT_USD_NANOS),
        ).fetchall()
    except sqlite3.Error as e:
        sys.stderr.write(f"[api] market trend: {e}\n")
        return []

    syms = symbol_map(cur)
    arr = [0.0] * buckets
    for r in rows:
        if not syms.get((r["token"] or "").lower()):
            continue
        i = min(buckets - 1, max(0, int(r["b"] or 0)))
        arr[i] += usd(r["net"])
    # Первая точка — ноль: отсчёт начинается с пустого баланса, и тогда высота
    # линии в любой момент читается как «столько денег пришло с начала окна».
    out, run = [0.0], 0.0
    for v in arr:
        run += v
        out.append(round(run, 2))
    return out


# Полный список монет каждого окна — тот самый, из которого собираются и
# счётчик, и любая страница. Держим его в памяти: обход месяца сделок занимает
# на боевой базе 1,4 секунды, а делался он заново на каждое нажатие «вперёд» и
# на каждую смену фильтра. Заполняется при перестройке общего кэша, то есть
# даром: load_flow этот список и так считает.
_FLOW_ROWS: dict[str, tuple[float, list[dict]]] = {}
_flow_rows_lock = threading.Lock()
_flow_busy: set[str] = set()
FLOW_ROWS_TTL = 90.0


def flow_rows_cached(cur: sqlite3.Connection, win: str) -> list[dict]:
    """Список монет окна из памяти.

    Устаревший список отдаётся сразу, а пересчёт уходит в фоновый поток.
    Срок жизни здесь — повод обновиться, а не повод заставить ждать: мерил,
    перестройка общего кэша на боевой базе идёт дольше этого срока, и запись
    успевала протухнуть между кругами. Тогда очередной страницей человек
    оплачивал обход месяца сделок — полторы секунды вместо двадцати
    миллисекунд.

    Синхронно считаем только когда в памяти нет вообще ничего: первый запрос
    после запуска, если планового обновления ещё не было.
    """
    sec = FLOW_WINDOWS.get(win)
    if not sec:
        return []
    with _flow_rows_lock:
        hit = _FLOW_ROWS.get(win)
        if hit:
            if time.monotonic() - hit[0] >= FLOW_ROWS_TTL and win not in _flow_busy:
                _flow_busy.add(win)
                threading.Thread(target=_flow_rows_rebuild, args=(win, sec),
                                 daemon=True).start()
            return hit[1]
    rows = flow_scan(cur, now() - sec)
    flow_rows_put(win, rows)
    return rows


def _flow_rows_rebuild(win: str, sec: int) -> None:
    """Пересчёт списка окна в стороне от запроса, со своим соединением."""
    con = None
    try:
        con = open_db(DB)
        if con:
            flow_rows_put(win, flow_scan(con, now() - sec))
    except Exception as e:
        sys.stderr.write(f"[api] flow rows {win}: {e}\n")
    finally:
        if con:
            try:
                con.close()
            except Exception:
                pass
        with _flow_rows_lock:
            _flow_busy.discard(win)


def flow_rows_put(win: str, rows: list[dict]) -> None:
    with _flow_rows_lock:
        _FLOW_ROWS[win] = (time.monotonic(), rows)


def flow_scan(cur: sqlite3.Connection, since: int, tokens: list[str] | None = None) -> list[dict]:
    """Все монеты окна с их потоком, по убыванию модуля потока.

    Без ограничения строк: отсюда берётся и число монет в шапке, и любая
    страница списка. Считать по обрезанному списку нельзя — на экране стояло
    «40 монет» при сорок первой, доступной по кнопке.

    Строки без тикера отсеиваются здесь же, по общему справочнику. Раз и
    список, и счётчик, и страницы строятся из одного массива, смещение не
    может разъехаться с тем, что человек видит.
    """
    if not table_exists(cur, "trades"):
        return []
    ban = (
        "AND NOT EXISTS (SELECT 1 FROM ignored_wallets iw "
        "WHERE iw.wallet = t.wallet AND iw.permanent = 1) "
        if table_exists(cur, "ignored_wallets")
        else ""
    )
    where_tok, args = "", [since, MIN_TRADE_USD_NANOS, MAX_SPOT_USD_NANOS]
    if tokens is not None:
        if not tokens:
            return []
        where_tok = f"AND t.token IN ({','.join('?' * len(tokens))}) "
        args += tokens
    try:
        rows = cur.execute(
            "SELECT t.token, "
            "TOTAL(CASE WHEN t.is_buy=1 THEN t.usd_nanos ELSE 0 END) buy, "
            "TOTAL(CASE WHEN t.is_buy=0 THEN t.usd_nanos ELSE 0 END) sell, "
            "COUNT(DISTINCT t.wallet) w "
            "FROM trades t "
            "WHERE t.timestamp >= ? AND t.usd_nanos BETWEEN ? AND ? "
            f"{ban}{where_tok}"
            "GROUP BY t.token "
            "ORDER BY ABS(TOTAL(CASE WHEN t.is_buy=1 THEN t.usd_nanos ELSE -t.usd_nanos END)) DESC",
            args,
        ).fetchall()
    except sqlite3.Error as e:
        sys.stderr.write(f"[api] flow scan: {e}\n")
        return []

    syms = symbol_map(cur)
    out: list[dict] = []
    for r in rows:
        tok = (r["token"] or "")
        sym = syms.get(tok.lower())
        if not sym:
            continue
        b, sl = usd(r["buy"]), usd(r["sell"])
        out.append({
            "sym": sym,
            "token": tok,
            "addr": tok,
            "net": b - sl,
            "buy": b,
            "sell": sl,
            "w": int(r["w"] or 0),
            "sp": [],
        })
    return out


def flow_finish(cur: sqlite3.Connection, rows: list[dict], since: int, sec: int) -> list[dict]:
    """Логотипы, линии и различение одинаковых тикеров.

    Под одним тикером на BSC живут разные контракты — копии популярных имён
    делаются в два клика. Сгруппировано по адресу, поэтому в списке честно
    оказываются две строки «幻想», и выглядит это как дубликат. Раз имена
    совпадают, к повторам дописываем хвост адреса: он у контрактов
    единственное, что действительно различается.
    """
    for r in rows:
        r["icon"] = coin_icon(r["sym"], r.get("token") or "")

    groups: dict[str, list[dict]] = {}
    for r in rows:
        groups.setdefault(r["sym"], []).append(r)
    for grp in groups.values():
        if len(grp) < 2:
            continue
        toks = [(r.get("token") or "") for r in grp]
        if any(len(t) < 42 for t in toks):
            continue
        # Ставим адрес контракта — в сокращённом виде, но узнаваемом: «0x» и
        # многоточие говорят, что это адрес, а не случайные буквы.
        #
        # Раньше здесь стоял голый хвост в четыре знака, и две разные копии
        # 4STOCK получили одинаковое «ffff»: метка не сделала ровно того,
        # ради чего существует. Хвосты как раз совпадают чаще всего — их
        # подбирают нарочно, чтобы адрес красиво заканчивался.
        #
        # Поэтому длина начала подбирается: берём столько знаков, сколько
        # нужно, чтобы контракты в этой группе различались. Совпадут и
        # начало, и конец — покажем адрес целиком, лишь бы не выдать два
        # разных контракта за один.
        for k in (4, 6, 8, 12, 16):
            short = [f"{t[:2 + k]}…{t[-4:]}" for t in toks]
            if len(set(short)) == len(short):
                break
        else:
            short = toks
        for r, tag in zip(grp, short):
            r["tag"] = tag
    series = flow_series(cur, [r.get("token") or "" for r in rows], since, sec)
    for r in rows:
        r["sp"] = series.get(r.get("token") or "") or []
    return rows


def flow_search(cur: sqlite3.Connection, win: str, q: str, limit: int = 40,
                offset: int = 0, side: str = "all") -> dict:
    """Страница потока: по всем монетам окна или по совпадению тикера.

    Фильтр по тикеру сводится к списку адресов заранее: считать поток по
    всей базе, чтобы потом оставить одну монету, значит суммировать месяц
    сделок впустую.

    Знак потока отбирается уже на готовом списке: он посчитан, и второй
    проход по базе ради сравнения с нулём ничего не ускорит. Порядок
    сохраняется — список и так идёт по убыванию модуля, то есть внутри
    притока сверху самый крупный приток, внутри оттока — самый крупный отток.
    """
    sec = FLOW_WINDOWS.get(win)
    if not sec:
        return {"rows": [], "total": 0}
    since = now() - sec
    limit = max(1, min(int(limit or 40), 100))
    offset = max(0, min(int(offset or 0), 5000))

    allrows = flow_rows_cached(cur, win)

    # Поиск и фильтр по знаку — на готовом списке. Раньше поиск уходил в базу
    # отдельным обходом, хотя искать нужно среди тех же самых монет, которые
    # уже посчитаны и лежат в памяти.
    needle = (q or "").strip().upper()
    if needle:
        allrows = [r for r in allrows if needle in (r["sym"] or "").upper()]
    if side == "in":
        allrows = [r for r in allrows if r["net"] > 0]
    elif side == "out":
        allrows = [r for r in allrows if r["net"] < 0]

    # Копия страницы: flow_finish дописывает строкам логотип, хвост адреса и
    # линию, а строки эти общие — они лежат в кэше и раздаются всем.
    page = [dict(r) for r in allrows[offset:offset + limit]]
    return {"rows": flow_finish(cur, page, since, sec), "total": len(allrows)}


def _map_rank(arr, days: int, n: int = 100, offset: int = 0) -> list:
    mapped = []
    for e in arr[offset:offset + n]:
        if not isinstance(e, dict):
            continue
        hold_s = int(e.get("h") or 0)
        mapped.append(
            {
                "a": e.get("w") or "",
                "pnl": usd(e.get("p")),
                # Поля roi здесь нет намеренно: доски ROI по споту не
                # существует, и число, которое никому не показывают, лучше не
                # возить — однажды его покажут.
                "win": float(e.get("wr") or 0),
                "tr": int(e.get("t") or 0),
                "dd": 0,
                "days": days,
                # Секунды, а не «9ч»: бот пишет «21д 15ч» и «8ч 30м», а строка
                # с русской буквой ещё и не переводилась.
                "hold": hold_s or None,
            }
        )
    return mapped


def _rank_payload(cur, key: str) -> list:
    """Сырой разобранный массив доски из кэша бота."""
    row = cur.execute("SELECT payload FROM ranking_cache WHERE cache_key=?", (key,)).fetchone()
    if not row or not row[0]:
        return []
    raw = row[0]
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "ignore")
    if not (isinstance(raw, str) and raw.lstrip().startswith("[")):
        return []
    try:
        arr = json.loads(raw)
    except json.JSONDecodeError:
        return []
    return arr if isinstance(arr, list) else []


def _read_rank_key(cur, key: str, days: int) -> list:
    """Доска целиком — сто мест, как в боте."""
    return _map_rank(_rank_payload(cur, key), days, RANK_MAX_DEPTH)


def perp_closed_usd(px, sz, side, start_pos, notional_nanos) -> float:
    """Сколько долларов номинала закрыла строка филов.

    Закрыто не больше, чем стояло в позиции: у переворота (лонг в шорт)
    половина объёма открывает новую, и закрытой она не была. Долив в ту же
    сторону не закрывает ничего — ноль. Размера позиции или стороны нет —
    считаем по всему филу: строка сюда попадает как закрывающая.
    """
    try:
        price = float(px or 0)
        size = float(sz or 0)
    except (TypeError, ValueError):
        return 0.0
    if size <= 0:
        return 0.0
    if start_pos is None or side not in ("A", "B"):
        shut = size
    else:
        had = int(start_pos) / NANOS
        buy = side == "B"
        if had > 0 and not buy:
            shut = min(size, had)
        elif had < 0 and buy:
            shut = min(size, -had)
        else:
            shut = 0.0
    if shut <= 0:
        return 0.0
    if price > 0:
        return shut * price
    return usd(notional_nanos) * (shut / size)


def perp_close_sql(cset: set, alias: str = "") -> str:
    """Условие «строка что-то закрыла» — одно на числитель и знаменатель.

    Пока условий было два, доска врала: прибыль считалась по каждому
    закрытию, а маржа — только по строкам `flat=1` или `dir_code>=5`, то есть
    по полным закрытиям, переворотам и ликвидациям. Частичное закрытие у бота
    получает код 3 или 4 (`dirCode()` в hyperliquid_internal.h) и флага
    `flat` не имеет: прибыль с него шла в числитель, а маржа в знаменатель не
    попадала. Кто выходит из позиции частями, получал доходность в разы
    выше настоящей — у 0x767a…ace выходило 31660% вместо 188%.
    """
    a = f"{alias}." if alias else ""
    parts = [f"{a}closed_pnl_nanos != 0"] if "closed_pnl_nanos" in cset else []
    if "flat" in cset:
        parts.append(f"{a}flat = 1")
    if "dir_code" in cset:
        # 3 и 4 — закрытие лонга и шорта (в том числе частичное), 5 —
        # переворот, 6..8 — ликвидации.
        parts.append(f"{a}dir_code >= 3")
    return "(%s)" % " OR ".join(parts) if parts else "1"


def perp_margin(hl: sqlite3.Connection, wallets: list[str] | None, since_ms: int) -> dict[str, float]:
    """Маржа, которой человек рисковал в закрытых сделках, — знаменатель ROI.

    Считаем по самим закрытиям: сколько номинала строка закрыла, делённое на
    плечо. Закрытый номинал — это размер фила по его цене, но не больше, чем
    было в позиции: у переворота (лонг в шорт) половина объёма открывает
    новую, и считать её закрытой нельзя. Строки, которые позицию только
    наращивают, в знаменатель не идут вовсе.

    Прежний способ брал наибольшую маржу среди филов серии, а маржа бралась
    из снимка позиции. Снимок есть не у каждого фила, и открытия у нас вообще
    могут отсутствовать — кошелёк попал в наблюдение позже, — тогда как
    прибыль приходит с закрытий и в расчёт попадает целиком. Размер позиции
    биржа сообщает в каждом филе, поэтому новый счёт от собранного не зависит.

    wallets=None — посчитать всем, кто торговал в окне: доска ROI обязана
    быть глобальной, а не «ROI среди самой прибыльной сотни».
    """
    if wallets is not None and not wallets:
        return {}
    cset = cols(hl, "hl_fills")
    if "leverage" not in cset and "margin_nanos" not in cset:
        return {}
    marg = "COALESCE(margin_nanos,0)" if "margin_nanos" in cset else "0"
    lev = "COALESCE(leverage,0)" if "leverage" in cset else "0"
    ntl = "COALESCE(notional_nanos,0)" if "notional_nanos" in cset else "0"
    start = "start_pos_nanos" if "start_pos_nanos" in cset else "NULL"
    px = "COALESCE(px,'0')" if "px" in cset else "'0'"
    sz = "COALESCE(sz,'0')" if "sz" in cset else "'0'"
    side = "COALESCE(side,'')" if "side" in cset else "''"
    out: dict[str, float] = {}
    where = "ts >= ? AND " + perp_close_sql(cset)
    args: tuple = (since_ms,)
    if wallets is not None:
        where += " AND wallet IN (%s)" % ",".join("?" * len(wallets))
        args = (since_ms, *wallets)
    sql = (
        f"SELECT wallet, {marg} m, {lev} lv, {ntl} n, "
        f"{start} sp, {px} px, {sz} sz, {side} sd "
        f"FROM hl_fills WHERE {where}"
    )
    # Строки идут из базы по одной, а не fetchall(): закрытий за 30 дней —
    # сотни тысяч (в октябре 2026 — 893 тысячи), разом они занимали ~400 МБ,
    # и вместе с остальными кешами служба упиралась в MemoryMax и падала.
    # Теперь в памяти — по числу кошельков, а не сделок.
    try:
        # Среднее плечо кошелька — на случай филов, где его не записали.
        # Считает база: для него нужен отдельный проход по тем же строкам.
        avg_lev = {
            w: max(1, int(round(total / n)))
            for w, total, n in hl.execute(
                f"SELECT wallet, SUM(CAST({lev} AS INTEGER)), COUNT(*) FROM hl_fills "
                f"WHERE {where} AND CAST({lev} AS INTEGER) > 0 GROUP BY wallet",
                args,
            )
        }
        for r in hl.execute(sql, args):
            w = r["wallet"]
            ntl_usd = perp_closed_usd(r["px"], r["sz"], r["sd"], r["sp"], r["n"])
            if ntl_usd <= 0:
                # Строка ничего не закрыла — доливка в ту же сторону. Снимок
                # маржи брать тем более нельзя: он про всю позицию целиком.
                continue
            lv = int(r["lv"] or 0)
            if lv <= 0:
                lv = avg_lev.get(w, 0)
            if lv > 0:
                out[w] = out.get(w, 0.0) + ntl_usd / lv
            elif int(r["m"] or 0) > 0:
                # Плеча нет вовсе — остаётся снимок маржи позиции.
                out[w] = out.get(w, 0.0) + usd(r["m"])
    except sqlite3.Error as e:
        sys.stderr.write(f"[api] perp margin: {e}\n")
        return {}
    return out


def load_perp_rank(hl: sqlite3.Connection | None, days: int = 30) -> dict:
    empty = {"pnl": [], "roi": [], "win": [], "act": []}
    if not hl or not table_exists(hl, "hl_fills"):
        return empty
    since_ms = (now() - days * 86400) * 1000
    max_tr = max(HL_MIN_CLOSED, (HL_MAX_CLOSED_30D * days + 29) // 30)
    cset = cols(hl, "hl_fills")
    if "closed_pnl_nanos" not in cset:
        return empty
    fee = "COALESCE(fee_nanos,0)" if "fee_nanos" in cset else "0"
    lev = "leverage" if "leverage" in cset else "0"
    ban = (
        "AND NOT EXISTS (SELECT 1 FROM hl_banned b WHERE b.wallet = f.wallet)"
        if table_exists(hl, "hl_banned")
        else ""
    )
    # То же условие, что у знаменателя: две разные формулы уже разошлись
    # однажды и завысили доходность в разы.
    close_f = "AND " + perp_close_sql(cset, "f")
    # Без LIMIT и без сортировки по прибыли: доски строятся каждая по своему
    # признаку, и отбирать кандидатов прибылью значило бы показывать «лучший
    # винрейт среди самых прибыльных», а не лучший винрейт вообще. Перебор
    # всё равно идёт по всем строкам окна — отсечение сотней экономило только
    # передачу результата.
    sql = (
        f"SELECT f.wallet, "
        f"SUM(f.closed_pnl_nanos) pnl, SUM({fee}) fees, COUNT(*) trades, "
        f"SUM(CASE WHEN f.closed_pnl_nanos > 0 THEN 1 ELSE 0 END) wins, "
        f"AVG(CASE WHEN {lev} > 0 THEN {lev} END) lev "
        f"FROM hl_fills f WHERE f.ts >= ? {close_f} {ban} "
        f"GROUP BY f.wallet HAVING COUNT(*) >= ? AND COUNT(*) <= ?"
    )
    try:
        rows = hl.execute(sql, (since_ms, HL_MIN_CLOSED, max_tr)).fetchall()
    except sqlite3.Error as e:
        sys.stderr.write(f"[api] perp rank: {e}\n")
        return empty
    mapped = []
    # Знаменатель ROI — вложенная маржа, как в боте. Формула
    # 100*pnl/max(|pnl|*0.4,1) здесь когда-то давала ровно ±250 почти всем.
    # Считаем всем, кто торговал в окне: на базе в четверть миллиона филов
    # обход занимает меньше секунды, а доска от этого становится настоящей.
    t0 = time.monotonic()
    margins = perp_margin(hl, None, since_ms)
    for r in rows:
        pnl = usd(r["pnl"]) - usd(r["fees"])
        tr = int(r["trades"] or 0)
        wins = int(r["wins"] or 0)
        lev_v = float(r["lev"] or 0)
        marg = margins.get(r["wallet"] or "", 0.0)
        # Сотня долларов маржи — порог здравого смысла: на меньшей одна
        # удачная сделка даёт тысячи процентов, и доска превращается в
        # витрину случайностей.
        mapped.append(
            {
                "a": r["wallet"] or "",
                "pnl": pnl,
                "roi": (100.0 * pnl / marg) if marg >= 100.0 else None,
                "win": int(round(100.0 * wins / tr)) if tr else 0,
                "tr": tr,
                "dd": 0,
                "days": days,
                "lev": int(round(lev_v)) if lev_v else None,
            }
        )
    sys.stderr.write(
        f"[api] перпы: {len(rows)} кошельков, маржа у {len(margins)}, "
        f"{time.monotonic() - t0:.1f}с\n")

    def top(rows_in, key):
        return sorted(rows_in, key=key)[:RANK_MAX_DEPTH]

    return {
        # Каждая доска — своя сотня, отобранная по своему признаку.
        "pnl": top(mapped, lambda x: -x["pnl"]),
        # Доска ROI была пуста, пока знаменателя не существовало: делить
        # прибыль оказалось не на что, и вместо рейтинга получался выдуманный
        # порядок. Теперь маржа считается обходом филов, и доска собирается из
        # тех строк, где её удалось посчитать. Кошельки без маржи не
        # обнуляются, а не попадают на доску вовсе: ноль там означал бы
        # «торговал без прибыли», а это неправда — про них просто нечего
        # сказать.
        "roi": top([r for r in mapped if r["roi"] is not None], lambda x: -x["roi"]),
        # При равном проценте выше тот, кто сделал больше сделок: сто
        # процентов на пяти сделках — это удача, а не мастерство. Тот же
        # порядок, что у спотовых досок бота.
        "win": top(mapped, lambda x: (-x["win"], -x["tr"])),
        "act": top(mapped, lambda x: (-x["tr"], -x["pnl"])),
    }


def rank_presence(cur: sqlite3.Connection) -> dict[str, dict[str, int]]:
    """Сколько дней кошелёк держится в топе — по площадкам. Одним запросом
    на всех: бот спрашивает по одному кошельку, нам так нельзя."""
    out: dict[str, dict[str, int]] = {"spot": {}, "perp": {}}
    if not table_exists(cur, "rank_presence"):
        return out
    try:
        rows = cur.execute(
            "SELECT venue, wallet, COUNT(*) n FROM rank_presence GROUP BY venue, wallet"
        ).fetchall()
    except sqlite3.Error as e:
        sys.stderr.write(f"[api] rank_presence: {e}\n")
        return out
    for r in rows:
        v = str(r["venue"] or "")
        if v in out and r["wallet"]:
            out[v][str(r["wallet"]).lower()] = int(r["n"] or 0)
    return out


# Доски Hyperliquid за 90/180/365 дней — обход сделок за год, дороже
# 30-дневной в разы: считаем каждую не чаще раза в PERP_LONG_SEC и не больше
# одной за сборку кэша (её бюджет — BUILD_BUDGET), в промежутке — прежняя.
# Раньше их не считали вовсе: вкладка «Топ трейдеров» показывала на 90, 180 и
# 365 днях «рейтинг формируется» навсегда (жалоба 07.12.2026: «не показывает
# больше 30 дней»).
PERP_LONG_SEC = 1800
_perp_long: dict[int, tuple[float, dict]] = {}


def perp_rank_long(hl: sqlite3.Connection | None, days: int, may: list[bool]) -> dict:
    """Доска Hyperliquid за days (> 30) дней: свежая — из памяти; устарела и в
    этой сборке ещё ничего не считали (may[0]) — посчитать и запомнить; иначе
    — прежняя (ещё не было — пустая: «рейтинг формируется»)."""
    hit = _perp_long.get(days)
    t = time.monotonic()
    if (hit is None or t - hit[0] >= PERP_LONG_SEC) and may[0]:
        may[0] = False
        hit = (t, load_perp_rank(hl, days))
        _perp_long[days] = hit
    return hit[1] if hit is not None else {"pnl": [], "roi": [], "win": [], "act": []}


def load_rank(cur: sqlite3.Connection, hl: sqlite3.Connection | None = None) -> dict:
    empty = {"pnl": [], "roi": [], "win": [], "act": []}
    may = [True]   # долгая доска Hyperliquid — одна за сборку (perp_rank_long)
    seen = rank_presence(cur)
    rank = {"spot": {k: [] for k in empty}, "perp": {k: [] for k in empty}, "wins": {}}
    kind_map = {"pnl": "pnl", "roi": "roi", "winrate": "win", "active": "act"}
    has_cache = table_exists(cur, "ranking_cache")
    for days in (30, 90, 180, 365):
        spot = {k: [] for k in empty}
        if has_cache:
            for kind, key in kind_map.items():
                # ROI по споту не отдаём вовсе: знаменатель собирается из цен
                # DEX на момент покупки, часть монет куплена по ценам, которых
                # уже не восстановить, а порог отсечения у бота — десять
                # долларов оборота. Доски ROI для BSC нет ни в боте, ни здесь;
                # остаётся абсолютный PnL, который считается из тех же сделок,
                # но ни на что не делится.
                if key == "roi":
                    continue
                rows = _read_rank_key(cur, f"global_{kind}_{days}", days)
                if not rows and days == 30:
                    rows = _read_rank_key(cur, f"global_{kind}", 30)
                spot[key] = rows
            if not spot["act"]:
                spot["act"] = list(spot["pnl"])
        perp = load_perp_rank(hl, days) if days == 30 else perp_rank_long(hl, days, may)
        for venue, table in (("spot", spot), ("perp", perp)):
            for board in table.values():
                for row in board:
                    row["top"] = seen[venue].get(str(row.get("a") or "").lower()) or None
        rank["wins"][str(days)] = {"spot": spot, "perp": perp}
        if days == 30:
            rank["spot"] = spot
            rank["perp"] = perp
    return rank


def wallet_deals(cur: sqlite3.Connection, hl: sqlite3.Connection | None,
                 addr: str, venue: str, n: int = 10) -> list[dict]:
    """Последние завершённые сделки одного кошелька из рейтинга.

    Завершённые, а не отдельные переводы: покупка сама по себе ничего не
    говорит о трейдере, смысл появляется, когда видно за сколько взял, за
    сколько отдал и что осталось в кармане.

    Ничего нового наружу это не открывает: доска и так публикует прибыль и
    число сделок каждого кошелька, а лента крупных сделок — их адреса,
    монеты и суммы.

    Сторона сделки уходит флагом, а не словом: в ленте крупных сделок стоит
    захардкоженное русское «покупка», и повторять эту ошибку в новом месте
    незачем — подписи есть в словаре на всех шестнадцати языках.
    """
    key = (addr or "").strip().lower()
    if not ADDR_RE.match(key):
        return []
    n = max(1, min(int(n or 10), 50))

    if venue == "perp":
        return _perp_deals(hl, key, n)
    return _spot_deals(cur, key, n)


def _perp_deals(hl: sqlite3.Connection | None, key: str, n: int) -> list[dict]:
    """Закрытия позиций на Hyperliquid.

    Закрытие — это фил с ненулевым closed_pnl: биржа сама считает результат
    и кладёт его в филл. Цену входа она не хранит, но из результата её видно
    точно: у лонга прибыль это (выход − вход) × объём, у шорта наоборот,
    значит вход = выход ∓ прибыль/объём.

    ROI берём от маржи, как «ROI за сделку» в боте: это те деньги, которыми
    трейдер рисковал. Маржа не записана — считаем от номинала и плеча.
    """
    if not hl or not table_exists(hl, "hl_fills"):
        return []
    cset = cols(hl, "hl_fills")
    if "closed_pnl_nanos" not in cset:
        return []
    dirc = "dir_code" if "dir_code" in cset else "0"
    lev = "leverage" if "leverage" in cset else "0"
    marg = "margin_nanos" if "margin_nanos" in cset else "0"

    # Что считать закрытием — ровно то же, что считает доска в
    # load_perp_rank: одно условие на всех, `perp_close_sql`. Одного лишь
    # ненулевого closed_pnl мало: бот помечает закрытия ещё и флагом flat, а
    # направление кодом от тройки. По узкому условию история оказывалась
    # пустой у кошельков, у которых доска показывает десятки сделок, и
    # получалось, что рейтинг считает одно, а история — другое.
    close_f = "AND " + perp_close_sql(cset)
    sp = "start_pos_nanos" if "start_pos_nanos" in cset else "NULL"
    side = "COALESCE(side,'')" if "side" in cset else "''"
    try:
        rows = hl.execute(
            f"SELECT coin, px, sz, notional_nanos, closed_pnl_nanos pnl, "
            f"{dirc} dirc, {lev} lev, {marg} marg, {sp} sp, {side} sd, ts "
            # wallet=?, а не lower(wallet)=?: с lower() индекс (wallet, ts)
            # не работает, и каждый запрос читал всю таблицу сделок — десятки
            # секунд, приложение не дожидалось («клиент ушёл» в журнале).
            # Бот пишет адреса строчными (toLower в hyperliquid_core.cpp).
            f"FROM hl_fills WHERE wallet=? {close_f} "
            f"ORDER BY ts DESC LIMIT ?",
            (key, n),
        ).fetchall()
    except sqlite3.Error as e:
        sys.stderr.write(f"[api] deals perp {key[:10]}: {e}\n")
        return []

    out: list[dict] = []
    for r in rows:
        code = int(r["dirc"] or 0)
        liq = code in (DIR_LIQ_LONG, DIR_LIQ_SHORT, DIR_LIQ_OTHER)
        long_side = code in (DIR_CLOSE_LONG, DIR_LIQ_LONG)
        known_side = code in (DIR_CLOSE_LONG, DIR_CLOSE_SHORT, DIR_LIQ_LONG, DIR_LIQ_SHORT)
        pnl = usd(r["pnl"])
        exit_px = _f(r["px"])
        size = _f(r["sz"])
        entry_px = None
        # У переворота сторона неизвестна, а от неё зависит знак: посчитать
        # вход, не зная, что закрывали, значит получить цену наугад.
        #
        # Нулевой результат тоже не годится: вход вышел бы равен выходу, а
        # это ничего не сообщает — и вдобавок ноль в базе значит не только
        # «в ноль», но и «биржа результата не прислала».
        if known_side and pnl != 0 and exit_px > 0 and size > 0:
            entry_px = exit_px - pnl / size if long_side else exit_px + pnl / size
            if entry_px <= 0:
                entry_px = None
        lv = int(r["lev"] or 0)
        # Знаменатель тот же, что на доске: маржа закрытой части, а не всей
        # позиции. Снимок `margin_nanos` — про позицию целиком, и у
        # частичного закрытия он занижал доходность сделки во столько раз,
        # какую долю позиции закрыли.
        closed = perp_closed_usd(r["px"], r["sz"], r["sd"], r["sp"], r["notional_nanos"])
        margin = closed / lv if lv > 0 and closed > 0 else usd(r["marg"])
        sym = str(r["coin"] or "?").upper()
        out.append({
            "sym": sym,
            "icon": coin_icon(sym),
            "v": usd(r["notional_nanos"]),
            "long": long_side if known_side else None,
            "liq": liq,
            "lev": lv or None,
            "buy": entry_px,
            "sell": exit_px or None,
            "pnl": pnl,
            "roi": (100.0 * pnl / margin) if margin > 0 else None,
            "ts": ts_sec(r["ts"]),
        })
    return out


def _spot_closed(cur: sqlite3.Connection, key: str) -> list[dict]:
    """Продажи кошелька на BSC со стоимостью проданного по средней цене
    покупки (учёт как в ranking.cpp и spot_open): {tok, take, cost,
    proceeds, ts} — по порядку токенов и времени. Продажа без покупки в
    нашей истории пропускается: цены входа нет, а выдуманная — выдуманная
    прибыль."""
    if not table_exists(cur, "trades"):
        return []
    try:
        rows = cur.execute(
            "SELECT token, is_buy, usd_nanos, token_amount, timestamp FROM trades "
            # Те же границы, что у рейтинга: сделки с выдуманными decimals не
            # должны всплыть в истории после того, как их убрали из доски.
            "WHERE wallet=? AND usd_nanos BETWEEN ? AND ? "
            "ORDER BY token ASC, timestamp ASC, id ASC",
            (key, MIN_TRADE_USD_NANOS, MAX_SPOT_USD_NANOS),
        ).fetchall()
    except sqlite3.Error as e:
        sys.stderr.write(f"[api] deals spot {key[:10]}: {e}\n")
        return []

    held: dict[str, dict] = {}
    closed: list[dict] = []
    for r in rows:
        tok = (r["token"] or "").lower()
        try:
            amt = int(r["token_amount"] or 0)
        except (TypeError, ValueError):
            continue
        if amt <= 0:
            continue
        usd_n = int(r["usd_nanos"] or 0)
        h = held.setdefault(tok, {"qty": 0, "cost": 0})
        if r["is_buy"]:
            h["qty"] += amt
            h["cost"] += usd_n
            continue
        if h["qty"] <= 0:
            # Продажа без покупки в нашей истории: цену входа брать неоткуда,
            # а выдумывать её — то же самое, что выдумывать прибыль.
            continue
        take = min(amt, h["qty"])
        cost = h["cost"] * take // h["qty"]
        proceeds = usd_n * take // amt
        h["cost"] -= cost
        h["qty"] -= take
        closed.append({
            "tok": tok,
            "take": take,
            "cost": usd(cost),
            "proceeds": usd(proceeds),
            "ts": int(r["timestamp"] or 0),
        })
    return closed


def spot_perf(cur: sqlite3.Connection, addr: str, t: int | None = None) -> dict:
    """Результат продаж кошелька на BSC за окна PERF_DAYS — как у
    Hyperliquid (perf_windows): сделка — продажа, результат — выручка минус
    стоимость проданного по средней цене покупки. Из нашей базы."""
    key = (addr or "").strip().lower()
    if not ADDR_RE.match(key):
        return {}
    t = int(t if t is not None else now())
    ev = sorted((d["ts"], d["proceeds"] - d["cost"]) for d in _spot_closed(cur, key))
    return perf_windows(ev, t)


SPOT_FLOW_DAYS = 30


def spot_flow(cur: sqlite3.Connection, addr: str, t: int | None = None) -> dict | None:
    """Покупки и продажи кошелька на BSC за SPOT_FLOW_DAYS дней, $ и число —
    куда он двигает деньги: копит или фиксирует. Из нашей базы."""
    key = (addr or "").strip().lower()
    if not ADDR_RE.match(key) or not table_exists(cur, "trades"):
        return None
    since = int(t if t is not None else now()) - SPOT_FLOW_DAYS * 86400
    try:
        r = cur.execute(
            "SELECT TOTAL(CASE WHEN is_buy=1 THEN usd_nanos END) b, TOTAL(CASE WHEN is_buy=0 THEN usd_nanos END) s, "
            "SUM(is_buy=1) nb, SUM(is_buy=0) ns FROM trades WHERE wallet=? AND timestamp>=? AND usd_nanos BETWEEN ? AND ?",
            (key, since, MIN_TRADE_USD_NANOS, MAX_SPOT_USD_NANOS)).fetchone()
    except sqlite3.Error as e:
        sys.stderr.write(f"[api] flow spot {key[:10]}: {e}\n")
        return None
    if not r or not (r[2] or r[3]):
        return None
    return {"buy": round(usd(r[0]), 2), "sell": round(usd(r[1]), 2), "nb": int(r[2] or 0), "ns": int(r[3] or 0),
            "days": SPOT_FLOW_DAYS}


def _spot_deals(cur: sqlite3.Connection, key: str, n: int) -> list[dict]:
    """Продажи на BSC со средней ценой покупки.

    Учёт тот же, что в ranking.cpp и в spot_open: покупка добавляет
    количество и стоимость, продажа списывает их пропорционально. Поэтому
    пройти нужно всю историю кошелька, а не последние десять строк — без
    покупок не из чего считать цену входа.

    Количество лежит в атомах. Для прибыли это неважно — она считается в
    долларах, — а для цены нужны знаки после запятой. Нет их в token_cache —
    показываем сделку без цен, но с результатом: врать про цену хуже, чем
    её не показать.

    ROI по споту не отдаём. Знаменатель — вложенное — восстанавливается из
    цен DEX на момент покупки и для старых монет недостоверен; ровно по этой
    причине доску ROI по BSC сняли и в боте, и в приложении.
    """
    closed = _spot_closed(cur, key)
    closed.sort(key=lambda d: d["ts"], reverse=True)
    out: list[dict] = []
    for d in closed[:n]:
        dec = token_decimals(cur, d["tok"])
        qty = d["take"] / (10 ** dec) if dec else 0.0
        sym = symbol_of(cur, d["tok"]) or short_addr(d["tok"])
        out.append({
            "sym": sym,
            # Логотип ищется по адресу контракта, а не по тикеру: тикеры не
            # уникальны, и под чужим PEPE подставилась бы чужая картинка.
            "icon": coin_icon(sym, d["tok"]),
            "v": d["proceeds"],
            "buy": (d["cost"] / qty) if qty > 0 else None,
            "sell": (d["proceeds"] / qty) if qty > 0 else None,
            "pnl": d["proceeds"] - d["cost"],
            "ts": d["ts"],
        })
    return out


def _f(v) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


# Сколько крупнейших сделок отдаём на каждую сторону в каждом окне.
BIG_ROWS = 100


def load_trades(cur: sqlite3.Connection, hl: sqlite3.Connection | None, hours: int = 24) -> dict:
    """Крупнейшие сделки за окно. Окна те же, что в big_trades.cpp бота:
    час, сутки, неделя, месяц."""
    spot, perp = [], []
    since = now() - max(1, int(hours)) * 3600
    ign = table_exists(cur, "ignored_wallets")
    if table_exists(cur, "trades"):
        ban = (
            "AND NOT EXISTS (SELECT 1 FROM ignored_wallets iw "
            "WHERE iw.wallet = t.wallet AND iw.permanent = 1) "
            if ign
            else ""
        )
        # Покупки и продажи выбираются порознь, по сотне каждых. Одним
        # запросом с общим пределом так не выйдет: в окне, где продают почти
        # всё, сотня крупнейших сделок оказалась бы сплошь продажами, и
        # кнопка «Покупки» вела бы на три строки.
        #
        # По одной сделке на кошелёк и на сторону: иначе один кит с десятком
        # заходов занимал бы всю доску собой. Раньше сторона в группировке не
        # участвовала, и у кошелька, который в этом окне и покупал, и
        # продавал, одна из сделок пропадала вовсе.
        syms = symbol_map(cur)
        for want_buy in (1, 0):
            # MAX стоит в выборке, а не в HAVING: только в этой форме SQLite
            # обещает, что остальные поля строки — монета и время — возьмутся
            # именно из той сделки, где достигнут максимум. Прежняя запись
            # давала тот же ответ, но опиралась на поведение, которого никто
            # не обещал.
            #
            # Берём с запасом: у части адресов нет тикера, такие строки
            # отсеиваются уже здесь, и без запаса вместо сотни доходило
            # девяносто с небольшим.
            rows = cur.execute(
                "SELECT t.wallet, t.token, MAX(t.usd_nanos) v, t.timestamp "
                "FROM trades t "
                "WHERE t.timestamp >= ? AND t.usd_nanos > 0 AND t.usd_nanos <= ? "
                "AND t.is_buy = ? "
                f"{ban}"
                "GROUP BY t.wallet "
                "ORDER BY v DESC LIMIT ?",
                (since, MAX_SPOT_USD_NANOS, want_buy, BIG_ROWS * 2),
            ).fetchall()
            taken = 0
            for r in rows:
                if taken >= BIG_ROWS:
                    break
                sym = syms.get((r["token"] or "").lower())
                if not sym:
                    continue
                taken += 1
                spot.append(
                    {
                        "sym": sym,
                        "v": usd(r["v"]),
                        "side": "покупка" if want_buy else "продажа",
                        # Сторона отдельным полем: по слову её приходилось
                        # угадывать разбором текста, а слово ещё и переводится.
                        "buy": bool(want_buy),
                        "w": short_addr(r["wallet"] or ""),
                        # Полный адрес — чтобы подписаться прямо из ленты. В
                        # сокращённом виде «0x9702b7…d193» кошелёк не найти:
                        # подписка требует всех сорока двух знаков.
                        "wa": (r["wallet"] or "").lower(),
                        "t": ago(r["timestamp"]),
                        # Время числом — для «N минут назад» в приложении.
                        "ts": int(r["timestamp"] or 0),
                    }
                )
    if hl and table_exists(hl, "hl_fills"):
        since_ms = since * 1000
        ban = (
            "AND wallet NOT IN (SELECT wallet FROM hl_banned) "
            if table_exists(hl, "hl_banned")
            else ""
        )
        cset = cols(hl, "hl_fills")
        dirc = "dir_code" if "dir_code" in cset else "0"
        lev = "leverage" if "leverage" in cset else "0"
        # Крипта и «не крипта» выбираются порознь, по сотне каждых. Одним
        # запросом с общим пределом акции с металлами не показать: их обороты
        # на порядок меньше, и в сотне крупнейших позиций не окажется ни
        # одной — ровно поэтому раздел и показывал ноль строк.
        #
        # Не загрузилась карта рынков — берём одним запросом, как раньше:
        # лучше общий список, чем пустой.
        # В базе имя лежит и коротким, и с приставкой — «CL» и «XYZ:CL», — а
        # сравнение идёт по верхнему регистру. Кладём в список обе формы,
        # иначе отбор не находил ничего и раздел «Акции и металлы» доставался
        # из общей сотни остатками.
        mkt = hl_markets()
        rwa = sorted(set(mkt) | hl_names())
        packs: list[tuple[str, list]] = []
        if rwa:
            marks = ",".join("?" * len(rwa))
            packs.append((f"AND upper(coin) IN ({marks}) ", rwa))
            packs.append((f"AND upper(coin) NOT IN ({marks}) ", rwa))
        else:
            packs.append(("", []))
        # Лонги и шорты тоже порознь. Причина та же, что у покупок с продажами
        # на споте: в окне, где рынок стоит в шорт, сотня крупнейших позиций
        # окажется сплошь шортами, и вкладка лонгов будет почти пустой.
        #
        # Нет колонки направления — деления нет: одним запросом, как раньше.
        dirs = [(DIR_OPEN_LONG, True), (DIR_OPEN_SHORT, False)] if dirc != "0" else [(0, None)]
        for extra, args in packs:
          for want, is_long in dirs:
            one = f"AND {dirc} = ? " if is_long is not None else f"AND {dirc} IN (1,2) "
            dir_args = [want] if is_long is not None else []
            q = (
                f"SELECT wallet, coin, dir, notional_nanos, {lev} lev, {dirc} dirc, ts "
                f"FROM hl_fills WHERE ts >= ? AND notional_nanos > 0 {ban} "
                f"{one}{extra}"
                f"GROUP BY wallet HAVING notional_nanos = MAX(notional_nanos) "
                f"ORDER BY notional_nanos DESC LIMIT ?"
            )
            try:
                for r in hl.execute(q, (since_ms, *dir_args, *args, BIG_ROWS)):
                    code = int(r["dirc"] or 0)
                    lv = int(r["lev"] or 0)
                    side = f"{'лонг' if code == DIR_OPEN_LONG else 'шорт'} {lv}×" if lv else ("лонг" if code == 1 else "шорт")
                    psym = str(r["coin"] or "?").upper()
                    perp.append(
                        {
                            "sym": psym,
                            "icon": coin_icon(psym),
                            # Класс считает сервер: карта площадок есть только
                            # у него, а по короткому имени «SP500» приложение
                            # отличить индекс от монеты не может.
                            "cls": coin_class(psym),
                            # Направление отдельным полем: подпись «лонг 5×»
                            # переводится, и разбирать её приложению нельзя.
                            "long": code == DIR_OPEN_LONG,
                            "v": usd(r["notional_nanos"]),
                            "side": side,
                            "w": short_addr(r["wallet"] or ""),
                            "wa": (r["wallet"] or "").lower(),
                            "t": ago(ts_sec(r["ts"])),
                        }
                    )
            except sqlite3.Error as e:
                sys.stderr.write(f"[api] perp trades: {e}\n")
        perp.sort(key=lambda x: -x["v"])
    # По сотне на каждое сочетание: у спота это покупка и продажа, у перпа
    # площадка (крипта или акции с металлами) и направление. Общий предел
    # выкинул бы одну из сторон целиком.
    return {"spot": spot[:BIG_ROWS * 2], "perp": perp[:BIG_ROWS * 4]}


def _big_rebuild(win: str, hours: int) -> None:
    """Обновление окна крупных сделок в стороне от запроса."""
    try:
        big_trades(win, hours, force=True)
    except Exception as e:
        sys.stderr.write(f"[api] big rebuild {win}: {e}\n")
    finally:
        with _big_lock:
            _big_busy.discard(win)


def big_trades(win: str, hours: int, force: bool = False) -> dict:
    """Крупнейшие сделки за окно, со своим кэшем.

    force — для планового обновления: запись перезаписывается, не дожидаясь,
    пока протухнет. Так все пять окон всегда готовы, и человек, который
    впервые за день нажал «30д», не ждёт обхода месяца сделок.
    """
    if not force:
        with _big_lock:
            hit = _big_cache.get(win)
            if hit:
                if time.monotonic() - hit[0] >= BIG_TTL and win not in _big_busy:
                    _big_busy.add(win)
                    threading.Thread(target=_big_rebuild, args=(win, hours),
                                     daemon=True).start()
                return hit[1]
    cur = open_db(DB)
    hl = open_db(HL_DB)
    if not cur:
        return {"spot": [], "perp": [], "win": win}
    try:
        data = load_trades(cur, hl, hours)
        data["win"] = win
    except Exception as e:
        sys.stderr.write(f"[api] big {win}: {e}\n")
        data = {"spot": [], "perp": [], "win": win}
    finally:
        try:
            cur.close()
        except Exception:
            pass
        if hl:
            try:
                hl.close()
            except Exception:
                pass
    with _big_lock:
        _big_cache[win] = (time.monotonic(), data)
        cap_cache(_big_cache, 16)
    return data


def load_feed_market(cur: sqlite3.Connection, hl: sqlite3.Connection | None) -> list:
    items = []
    ign = table_exists(cur, "ignored_wallets")
    if table_exists(cur, "trades"):
        ban = (
            "AND NOT EXISTS (SELECT 1 FROM ignored_wallets iw "
            "WHERE iw.wallet = t.wallet AND iw.permanent = 1) "
            if ign
            else ""
        )
        for r in cur.execute(
            "SELECT t.wallet, t.token, t.is_buy, t.usd_nanos, t.timestamp FROM trades t "
            f"WHERE t.usd_nanos > 0 AND t.usd_nanos <= ? {ban} "
            "ORDER BY t.timestamp DESC LIMIT 20",
            (MAX_SPOT_USD_NANOS,),
        ):
            sym = symbol_of(cur, r["token"])
            if not sym:
                continue
            items.append(
                {
                    "t": ago(r["timestamp"]),
                    "sym": sym,
                    "w": short_addr(r["wallet"] or ""),
                    "act": "купил" if r["is_buy"] else "продал",
                    "v": usd(r["usd_nanos"]),
                    "up": bool(r["is_buy"]),
                    "_ts": int(r["timestamp"] or 0),
                    "venue": "spot",
                }
            )
    if hl and table_exists(hl, "hl_fills"):
        ban = (
            "AND wallet NOT IN (SELECT wallet FROM hl_banned) "
            if table_exists(hl, "hl_banned")
            else ""
        )
        cset = cols(hl, "hl_fills")
        dirc = "dir_code" if "dir_code" in cset else "0"
        for r in hl.execute(
            f"SELECT wallet, coin, dir, notional_nanos, ts, {dirc} dirc FROM hl_fills "
            f"WHERE notional_nanos > 0 {ban} ORDER BY ts DESC LIMIT 20"
        ):
            code = int(r["dirc"] or 0)
            up = code in (DIR_OPEN_LONG, 4, DIR_LIQ_SHORT)
            items.append(
                {
                    "t": ago(ts_sec(r["ts"])),
                    "sym": str(r["coin"] or "?").upper(),
                    "w": short_addr(r["wallet"] or ""),
                    "act": r["dir"] or "сделка",
                    "v": usd(r["notional_nanos"]),
                    "up": up,
                    "_ts": ts_sec(r["ts"]),
                    "venue": "perp",
                }
            )
    items.sort(key=lambda x: -x.get("_ts", 0))
    for it in items:
        it["ts"] = it.pop("_ts", 0)
    return items[:24]


# ——— Фандинг ————————————————————————————————————————————————————————————
#
# Ставка сама по себе ничего не говорит: Hyperliquid платит каждый час,
# остальные — раз в четыре или восемь, и «-0,08%» у первого и у второго
# отличаются в разы. Поэтому всё приводится к суточным: и сравнивать, и
# сортировать можно только их.
#
# Именно к суточным, а не к годовым: в годовых те же числа превращаются в
# «-1971%», и это не преувеличение, а бессмыслица — ставка держится часы, а
# не год, и годовой пересчёт обещает то, чего никогда не случится.
#

# Пороги ликвидности. Без них в вершине списка стояли монеты, которых нет:
# у мёртвого контракта ставка гуляет как угодно, потому что её некому
# сбивать, и «перекос» там означает лишь, что торгов нет.
FUND_MIN_VOL = 1_000_000.0
FUND_MIN_OI = 250_000.0
# Ставка больше пяти процентов за выплату — это не перекос, а сбой на той
# стороне: биржи такие значения ограничивают своими же лимитами.
FUND_MAX_RATE = 0.05
FUND_TTL = 600.0

# Биржи, с которых берём ставки. Порядок — тот же, что в приложении.
FUND_VENUES = ("hl", "binance", "bybit", "okx", "bitget", "bingx",
               "gate", "mexc", "kucoin", "kraken", "coinbase", "aster",
               "htx", "deribit", "dydx", "lighter", "paradex", "woo", "backpack", "orderly", "delta")
# Строк на биржу в общей выгрузке — ровно одна страница. Остальные доски
# достаются по запросу: перекосов на крупной бирже под тысячу, и возить их
# все каждому запуску незачем.
FUND_PAGE = 20
_FUND: dict[str, tuple[float, list]] = {}
_fund_lock = threading.Lock()


# Binance и Bybit закрывают фьючерсные API для части стран — в том числе для
# той, где стоит эта машина. nginx же живёт в Cloud Run в Европе, и оттуда
# они отвечают. Поэтому запрос к ним, который отсюда не прошёл, повторяется
# через nginx (/xr/…), подписанный тем же ключом, что nginx ставит нам. Раз
# биржа отказала напрямую, следующие полчаса к ней сразу идём через nginx.
RELAY = (os.environ.get("WHALE_RELAY") or next(
    (o.strip() for o in os.environ.get("WHALE_API_ORIGIN", "").split(",") if o.strip().startswith("https://")), "")).rstrip("/")
RELAY_HOSTS = {
    "https://fapi.binance.com/": "/xr/binance-f/",
    "https://api.bybit.com/": "/xr/bybit/",
    # Опционы Binance — свой адрес, закрыт по стране так же.
    "https://eapi.binance.com/": "/xr/binance-o/",
    # Bullish — если и он закрыт по стране; полторы тысячи тикеров за проход.
    "https://api.exchange.bullish.com/": "/xr/bullish/",
    # Объявления Binance о листингах — для календаря.
    "https://www.binance.com/": "/xr/binance-www/",
}
_relay_first: dict[str, float] = {}


def _geo_refused(got) -> bool:
    """Отказ по стране, пришедший телом ответа, а не кодом HTTP."""
    if not isinstance(got, dict):
        return False
    msg = str(got.get("msg") or got.get("retMsg") or "").lower()
    return any(w in msg for w in ("restricted", "country", "region", "location"))


def _get_json_raw(url: str, timeout: float, headers: dict | None = None, max_bytes: int = 0):
    req = urllib.request.Request(url, headers={"User-Agent": "wallet-tracker/1.0", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(read_capped(r, max_bytes).decode())
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError, OSError):
        return None


def get_json(url: str, timeout: float = 10.0, max_bytes: int = 0):
    """GET с разбором JSON. Ошибка сети — это None, а не исключение;
    max_bytes > 0 — ответ длиннее тоже None. Публичный OKX — через общий
    учёт адреса сервера (wt_okx_budget: автоторговля — в первую очередь);
    места нет — тоже None, без запроса."""
    ep = wt_okx_budget.endpoint(url)
    if ep is not None and not wt_okx_budget.take(ep):
        return None
    host = next((h for h in RELAY_HOSTS if url.startswith(h)), "")
    if not host or not RELAY or not API_KEY:
        return _get_json_raw(url, timeout, max_bytes=max_bytes)
    via = RELAY + RELAY_HOSTS[host] + url[len(host):]
    if time.monotonic() < _relay_first.get(host, 0.0):
        got = _get_json_raw(via, timeout, {"X-Api-Key": API_KEY}, max_bytes)
        return got if got is not None else _get_json_raw(url, timeout, max_bytes=max_bytes)
    got = _get_json_raw(url, timeout, max_bytes=max_bytes)
    if got is not None and not _geo_refused(got):
        return got
    _relay_first[host] = time.monotonic() + 1800
    return _get_json_raw(via, timeout, {"X-Api-Key": API_KEY}, max_bytes)


def _fnum(v) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return 0.0
    return f if f == f and abs(f) != float("inf") else 0.0


# Обёртки BingX на чужие рынки: акции, товары, индексы и валютные пары.
# Внутри имени — настоящий инструмент, снаружи — четыре буквы и валюта
# расчёта. Перечислены поимённо: «NC» с двумя буквами встречается и у монет
# (NCASH), и правило по маске съело бы их.
FUND_WRAP = ("NCSK", "NCCO", "NCSI", "NCFX")


def fund_sym(raw: str) -> str:
    """Тикер биржи → тикер монеты: BTC-USDT, BTC_USDT, BTCUSDT → BTC.

    Множители в имени (1000PEPE, 1MBABYDOGE) снимаются: ставка от размера
    лота не зависит, а значок и название монеты находятся только по чистому
    тикеру.

    Обёртки BingX на акции и индексы приходят как NCSKSOXX2USD — под этим
    именем ни человек, ни справочник значков ничего не найдут. Разворачиваем
    так же, как это делает бот: снимаем приставку и хвост, остаётся SOXX.
    """
    s = str(raw or "").upper().strip()
    s = s.split("-")[0].split("_")[0]
    if s[:4] in FUND_WRAP and len(s) > 8:
        kind, inner, cur = s[2:4], s[4:], ""
        # Хвост — «2» и валюта расчёта: 2USD у американских бумаг, 2JPY у
        # японских. Снимаем любую, иначе часть имён так и осталась бы
        # нечитаемой.
        if len(inner) > 4 and inner[-4] == "2" and inner[-3:].isalpha():
            cur, inner = inner[-3:], inner[:-4]
        else:
            # Часть обёрток идёт без «2»: NCSKSITMUSDT — это SITM, а не
            # SITMUSDT. Валюту расчёта снимаем и в этом случае.
            for quote in ("USDT", "USDC", "USD"):
                if inner.endswith(quote) and len(inner) > len(quote):
                    inner = inner[: -len(quote)]
                    break
        # У валютных пар вторая валюта — половина смысла: NCFXEUR2JPY это
        # EURJPY, а не EUR. У остальных обёрток это лишь валюта расчёта.
        if kind == "FX" and cur:
            inner += cur
        if inner and len(inner) <= 12:
            return inner
    for quote in ("USDT", "USDC", "USD"):
        if s.endswith(quote) and len(s) > len(quote):
            s = s[: -len(quote)]
            break
    for mul in ("1000000", "100000", "10000", "1000", "1M", "1K"):
        if s.startswith(mul) and len(s) > len(mul):
            s = s[len(mul):]
            break
    # Биткоин у Kraken и BitMEX — XBT.
    return "BTC" if s == "XBT" else s


def fund_next(ts: float) -> int:
    """Время следующей выплаты, если оно похоже на правду.

    Биржи иногда отдают ноль или прошлогоднюю метку — показывать по ней
    обратный отсчёт хуже, чем не показывать ничего: часы, идущие в минус,
    выглядят как поломка.
    """
    n = int(ts or 0)
    return n if now() - 60 <= n <= now() + 2 * 86400 else 0


def fund_row(sym: str, rate: float, per: float, oi: float, vol: float, ex: str,
             known: bool = True, nxt: float = 0) -> dict | None:
    """Строка фандинга, если она проходит отбор.

    rate — доля за одну выплату (0,0001 = 0,01%), per — выплат в сутки.
    known говорит, знаем ли мы ликвидность вообще: если биржа не отдаёт ни
    интереса, ни оборота, отбрасывать по ним нельзя — так отсеялись бы все.
    """
    if not sym or not (abs(rate) > 0) or abs(rate) > FUND_MAX_RATE or per <= 0:
        return None
    if known and vol < FUND_MIN_VOL and oi < FUND_MIN_OI:
        return None
    return {
        "sym": sym,
        "ex": ex,
        "rate": rate * 100,
        # Суточная ставка — то, чем биржи сравнимы между собой.
        "day": rate * per * 100,
        "per": per,
        "oi": oi,
        "vol": vol,
        # Когда биржа спишет следующую выплату, в секундах эпохи.
        "next": fund_next(nxt),
    }


def fund_hl(hl: sqlite3.Connection | None) -> list:
    """Hyperliquid — из своей же базы: её наполняет бот, ходить некуда."""
    if not hl or not table_exists(hl, "hl_funding_rate"):
        return []
    cset = cols(hl, "hl_funding_rate")
    oi_sel = "oi_nanos" if "oi_nanos" in cset else "0"
    vol_sel = "day_vlm_nanos" if "day_vlm_nanos" in cset else "0"
    # Старая база без этих столбцов ликвидности не знает — тогда и отбирать по
    # ней нельзя, иначе Hyperliquid исчезнет из раздела целиком.
    known = oi_sel != "0" or vol_sel != "0"
    try:
        rows = hl.execute(
            f"SELECT coin, rate_nanos, {oi_sel} oi, {vol_sel} vol FROM hl_funding_rate "
            "WHERE hour_ts=(SELECT MAX(hour_ts) FROM hl_funding_rate)"
        ).fetchall()
    except sqlite3.Error:
        return []
    # Hyperliquid списывает фандинг в начале каждого часа — своего времени
    # выплаты у монеты нет, оно общее и считается от часов.
    nxt = (now() // 3600 + 1) * 3600
    out = []
    for r in rows:
        # Ставка Hyperliquid — часовая, поэтому выплат в сутки двадцать четыре.
        row = fund_row(str(r["coin"] or "").upper(), usd(r["rate_nanos"]), 24.0,
                       usd(r["oi"]), usd(r["vol"]), "hl", known, nxt)
        if row:
            out.append(row)
    return out


def fund_bingx() -> list:
    """BingX: ставки одним запросом, оборот — вторым."""
    prem = get_json("https://open-api.bingx.com/openApi/swap/v2/quote/premiumIndex")
    data = (prem or {}).get("data")
    if not isinstance(data, list):
        return []
    tick = get_json("https://open-api.bingx.com/openApi/swap/v2/quote/ticker")
    vols: dict[str, float] = {}
    for it in ((tick or {}).get("data") or []):
        if isinstance(it, dict):
            vols[str(it.get("symbol") or "")] = _fnum(it.get("quoteVolume"))
    out = []
    for it in data:
        if not isinstance(it, dict):
            continue
        raw = str(it.get("symbol") or "")
        hours = _fnum(it.get("fundingIntervalHours")) or 8.0
        row = fund_row(fund_sym(raw), _fnum(it.get("lastFundingRate")), 24.0 / hours,
                       0.0, vols.get(raw, 0.0), "bingx",
                       nxt=_fnum(it.get("nextFundingTime")) / 1000.0)
        if row:
            out.append(row)
    return out


CG_DERIV = {"binance": "binance_futures", "bybit": "bybit"}
# У бесплатного ключа CoinGecko счёт запросов месячный, а ставки там всё
# равно восьмичасовые: обновлять их чаще, чем раз в двадцать минут, незачем.
FUND_CG_TTL = 1200.0
_FUND_CG: dict[str, tuple[float, list]] = {}


def fund_cg(ex: str) -> list:
    """Запасной источник ставок — доска деривативов CoinGecko.

    Binance и Bybit отвечают на облачные адреса отказом по региону (451 и
    403), и с наших машин их собственный API недоступен. Тогда берём ставки
    у CoinGecko: там те же пары, открытый интерес и оборот в долларах.

    Чего там нет — шага выплат и времени следующей. У обеих бирж шаг по
    умолчанию восемь часов, отсчёт ведём до ближайшей границы 00/08/16 UTC.
    Для пар с другим шагом (у Binance такие есть) это приблизительно —
    точные значения приходят, только когда доступен API самой биржи.
    """
    slug = CG_DERIV.get(ex)
    if not slug:
        return []
    was = _FUND_CG.get(ex)
    if was and time.monotonic() - was[0] < FUND_CG_TTL:
        return list(was[1])
    data = get_json("https://api.coingecko.com/api/v3/derivatives/exchanges/"
                    f"{slug}?include_tickers=unexpired", timeout=25.0)
    rows_in = (data or {}).get("tickers")
    if not isinstance(rows_in, list):
        # Чаще всего это лимит запросов бесплатного ключа. Доска при этом не
        # обнуляется: fund_pull оставляет прошлый ответ до следующего круга.
        sys.stderr.write(f"[api] фандинг {ex}: CoinGecko не ответил\n")
        return []
    nxt = (int(time.time()) // 28800 + 1) * 28800
    out = []
    for it in rows_in:
        if not isinstance(it, dict) or it.get("contract_type") != "perpetual":
            continue
        # funding_rate у CoinGecko — проценты за выплату, у нас доля.
        vol = (it.get("converted_volume") or {}).get("usd")
        row = fund_row(fund_sym(str(it.get("symbol") or "")),
                       _fnum(it.get("funding_rate")) / 100.0, 3.0,
                       _fnum(it.get("open_interest_usd")), _fnum(vol),
                       ex, nxt=nxt)
        if row:
            out.append(row)
    if out:
        _FUND_CG[ex] = (time.monotonic(), out)
        sys.stderr.write(f"[api] фандинг {ex}: биржа недоступна, взяли CoinGecko ({len(out)})\n")
    return out


# Тот же API Binance отдаёт и основной домен фьючерсов, и домен сайта.
# Первый отказывает облачным адресам по региону (451), второй — не всегда,
# и лишний домен в списке дешевле, чем приблизительные ставки с CoinGecko.
BINANCE_HOSTS = ("https://fapi.binance.com", "https://www.binance.com")


def fund_binance() -> list:
    """Binance: ставки и обороты двумя запросами.

    Шаг выплат в premiumIndex не приходит: у большинства пар он восемь часов,
    у остальных его отдаёт fundingInfo — оттуда и берём исключения.

    Если не ответил ни один домен, остаётся CoinGecko: там те же пары, но без
    шага выплат и времени следующей.
    """
    host, prem = "", None
    for h in BINANCE_HOSTS:
        prem = get_json(f"{h}/fapi/v1/premiumIndex")
        if isinstance(prem, list) and prem:
            host = h
            break
    if not host:
        return fund_cg("binance")
    tick = get_json(f"{host}/fapi/v1/ticker/24hr")
    vols: dict[str, float] = {}
    for it in (tick if isinstance(tick, list) else []):
        if isinstance(it, dict):
            vols[str(it.get("symbol") or "")] = _fnum(it.get("quoteVolume"))
    steps: dict[str, float] = {}
    for it in (get_json(f"{host}/fapi/v1/fundingInfo") or []):
        if isinstance(it, dict):
            h = _fnum(it.get("fundingIntervalHours"))
            if h > 0:
                steps[str(it.get("symbol") or "")] = h
    out = []
    for it in prem:
        if not isinstance(it, dict):
            continue
        raw = str(it.get("symbol") or "")
        row = fund_row(fund_sym(raw), _fnum(it.get("lastFundingRate")),
                       24.0 / steps.get(raw, 8.0), 0.0, vols.get(raw, 0.0), "binance",
                       nxt=_fnum(it.get("nextFundingTime")) / 1000.0)
        if row:
            out.append(row)
    return out


def fund_gate() -> list:
    """Gate: ставка, шаг и открытый интерес приходят одним списком контрактов.

    Открытый интерес там в контрактах, а не в долларах: умножаем на размер
    контракта и цену — иначе порог ликвидности сравнивал бы штуки с долларами.
    """
    data = get_json("https://api.gateio.ws/api/v4/futures/usdt/contracts")
    if not isinstance(data, list):
        return []
    out = []
    for it in data:
        if not isinstance(it, dict) or it.get("in_delisting"):
            continue
        step = _fnum(it.get("funding_interval")) or 28800.0
        mark = _fnum(it.get("mark_price"))
        oi = _fnum(it.get("position_size")) * _fnum(it.get("quanto_multiplier")) * mark
        row = fund_row(fund_sym(it.get("name")), _fnum(it.get("funding_rate")),
                       86400.0 / step, oi, 0.0, "gate",
                       nxt=_fnum(it.get("funding_next_apply")))
        if row:
            out.append(row)
    return out




def fund_pull(ex: str) -> None:
    """Сходить на биржу и положить её ставки в кэш.

    Биржа, до которой не достучались, просто не появляется в приложении:
    пустая вкладка с её именем выглядела бы как поломка у нас, хотя отказали
    там. Прошлый ответ при этом не затирается — ставки живут часами, и вчерашний
    перекос ближе к правде, чем пустота.
    """
    fn = FUND_FETCH.get(ex)
    if not fn:
        return
    try:
        rows = fn()
    except Exception as e:
        sys.stderr.write(f"[api] фандинг {ex}: {e}\n")
        return
    if not rows:
        sys.stderr.write(f"[api] фандинг {ex}: пусто, оставляем прошлый ответ\n")
        return
    with _fund_lock:
        _FUND[ex] = (time.monotonic(), rows)


# Первый круг опроса бирж пройден. До этого в выгрузке есть только
# Hyperliquid (он из своей базы), и приложение по метке «fund:later»
# переспрашивает через пару секунд, а не через три минуты.
_fund_ready = threading.Event()


def fund_refresher() -> None:
    """Опрос бирж своим потоком, а не внутри сборки общего кэша.

    У сборки есть бюджет в двадцать пять секунд, и пять из них, потраченные
    на три чужих сервера, отнимались бы у того, что считается после, — у
    ротации и справочника монет. Здесь же ожидание никому не мешает: ставки
    меняются раз в час-восемь, и десятиминутный круг их не упускает.

    Биржи опрашиваются разом, а не по очереди: одна зависшая больше не держит
    остальные, и первый круг после перезапуска занимает секунды, а не минуту.
    После первого круга общий кэш пересобирается сразу — иначе первые три
    минуты после перезапуска в приложении была бы одна биржа.
    """
    with ThreadPoolExecutor(max_workers=6, thread_name_prefix="fund") as pool:
        while True:
            futs = [pool.submit(fund_pull, ex) for ex in FUND_FETCH]
            # Зависшая биржа не держит остальных дольше 25 секунд: обычный
            # опрос занимает одну-три, её ставки придут следующим кругом.
            wait(futs, timeout=25)
            if not _fund_ready.is_set():
                # Идущая сборка могла начаться до ставок — ждём её конца и
                # собираем свою. Метку снимаем, только когда ставки уже в
                # кэше: до этого приложение пусть переспрашивает.
                with _fund_lock:
                    want = len(_FUND)
                builds = 0
                for _ in range(90):
                    with _pub_lock:
                        busy = _building
                        have = len(((_pub["data"] or {}).get("fund")) or {})
                    if want == 0 or have >= want or builds >= 3:
                        break
                    if not busy:
                        builds += 1
                        try:
                            _bg_refresh()
                        except Exception as e:  # noqa: BLE001
                            sys.stderr.write(f"[api] фандинг, пересборка: {e}\n")
                            break
                        continue
                    time.sleep(1.0)
                with _boot_lock:
                    for k, (_, d) in list(_BOOT.items()):
                        _BOOT[k] = (0.0, d)
                _fund_ready.set()
            time.sleep(FUND_TTL)


def fund_bybit() -> list:
    """Bybit: ставки и ликвидность одним запросом, шаг выплат — вторым."""
    tick = get_json("https://api.bybit.com/v5/market/tickers?category=linear")
    rows_in = (((tick or {}).get("result") or {}).get("list")) or []
    if not rows_in:
        return fund_cg("bybit")
    steps: dict[str, float] = {}
    info = get_json("https://api.bybit.com/v5/market/instruments-info?category=linear&limit=1000")
    for it in ((((info or {}).get("result") or {}).get("list")) or []):
        if isinstance(it, dict):
            # fundingInterval приходит в минутах
            mins = _fnum(it.get("fundingInterval"))
            if mins > 0:
                steps[str(it.get("symbol") or "")] = mins / 60.0
    out = []
    for it in rows_in:
        if not isinstance(it, dict):
            continue
        raw = str(it.get("symbol") or "")
        row = fund_row(fund_sym(raw), _fnum(it.get("fundingRate")),
                       24.0 / steps.get(raw, 8.0),
                       _bybit_oi(it, value=True), _fnum(it.get("turnover24h")),
                       "bybit", nxt=_fnum(it.get("nextFundingTime")) / 1000.0)
        if row:
            out.append(row)
    return out


def fund_okx() -> list:
    """OKX: ставки всех бессрочных одним запросом — instId=ANY.

    Шаг выплат у OKX разный (четыре часа и восемь), но в ответе есть время
    прошлой и следующей: разница между ними и есть шаг.
    """
    prem = get_json("https://www.okx.com/api/v5/public/funding-rate?instId=ANY", timeout=20.0)
    data = (prem or {}).get("data")
    if not isinstance(data, list):
        return []
    # Оборот считаем по тикерам: объём там в монетах, переводим ценой.
    vols: dict[str, float] = {}
    tick = get_json("https://www.okx.com/api/v5/market/tickers?instType=SWAP", timeout=20.0)
    for it in ((tick or {}).get("data") or []):
        if isinstance(it, dict):
            vols[str(it.get("instId") or "")] = _fnum(it.get("volCcy24h")) * _fnum(it.get("last"))
    out = []
    for it in data:
        if not isinstance(it, dict):
            continue
        inst = str(it.get("instId") or "")
        nxt = _fnum(it.get("nextFundingTime")) / 1000.0
        prev = _fnum(it.get("fundingTime")) / 1000.0
        step = (nxt - prev) / 3600.0
        row = fund_row(fund_sym(inst.replace("-SWAP", "")), _fnum(it.get("fundingRate")),
                       24.0 / step if 0.9 <= step <= 24.5 else 3.0,
                       0.0, vols.get(inst, 0.0), "okx", nxt=nxt)
        if row:
            out.append(row)
    return out


def fund_kraken() -> list:
    """Kraken Futures: всё одним запросом.

    Ставка там абсолютная — столько долларов на контракт, — и сравнивать её
    с процентами других бирж нельзя, пока не поделишь на цену.
    """
    data = (get_json("https://futures.kraken.com/derivatives/api/v3/tickers") or {}).get("tickers")
    if not isinstance(data, list):
        return []
    out = []
    for it in data:
        if not isinstance(it, dict) or it.get("tag") != "perpetual" or it.get("suspended"):
            continue
        mark = _fnum(it.get("markPrice"))
        if mark <= 0:
            continue
        sym = str(it.get("symbol") or "").upper()
        if sym.startswith("PF_"):
            sym = sym[3:]
        # Kraken платит фандинг каждый час.
        row = fund_row(fund_sym(sym), _fnum(it.get("fundingRate")) / mark, 24.0,
                       _fnum(it.get("openInterest")) * mark, _fnum(it.get("volumeQuote")),
                       "kraken", nxt=(now() // 3600 + 1) * 3600)
        if row:
            out.append(row)
    return out


def fund_coinbase() -> list:
    """Coinbase International: ставка, шаг и ликвидность — в списке инструментов."""
    data = get_json("https://api.international.coinbase.com/api/v1/instruments", timeout=20.0)
    if not isinstance(data, list):
        return []
    out = []
    for it in data:
        if not isinstance(it, dict) or it.get("type") != "PERP":
            continue
        q = it.get("quote") or {}
        mark = _fnum(q.get("mark_price"))
        # Шаг выплат приходит в наносекундах.
        step = _fnum(it.get("funding_interval")) / 3.6e12
        row = fund_row(fund_sym(str(it.get("symbol") or "").replace("-PERP", "")),
                       _fnum(q.get("predicted_funding")),
                       24.0 / step if 0.9 <= step <= 24.5 else 24.0,
                       _fnum(it.get("open_interest")) * mark, _fnum(it.get("notional_24hr")),
                       "coinbase", nxt=(now() // 3600 + 1) * 3600)
        if row:
            out.append(row)
    return out


def fund_bitget() -> list:
    """Bitget: ставки и шаг выплат одним запросом, ликвидность — вторым.

    Шаг приходит прямо в часах, а время следующей выплаты — отдельным полем:
    гадать, как у бирж без этих полей, не приходится. Открытый интерес там в
    монетах, поэтому переводим его ценой.
    """
    data = get_json("https://api.bitget.com/api/v2/mix/market/"
                    "current-fund-rate?productType=USDT-FUTURES", timeout=20.0)
    rows_in = (data or {}).get("data")
    if not isinstance(rows_in, list):
        return []
    tick = get_json("https://api.bitget.com/api/v2/mix/market/"
                    "tickers?productType=USDT-FUTURES", timeout=20.0)
    liq: dict[str, tuple[float, float]] = {}
    for it in ((tick or {}).get("data") or []):
        if isinstance(it, dict):
            mark = _fnum(it.get("markPrice")) or _fnum(it.get("lastPr"))
            liq[str(it.get("symbol") or "")] = (_fnum(it.get("holdingAmount")) * mark,
                                                _fnum(it.get("usdtVolume")))
    out = []
    for it in rows_in:
        if not isinstance(it, dict):
            continue
        raw = str(it.get("symbol") or "")
        step = _fnum(it.get("fundingRateInterval"))
        oi, vol = liq.get(raw, (0.0, 0.0))
        row = fund_row(fund_sym(raw), _fnum(it.get("fundingRate")),
                       24.0 / step if 0.9 <= step <= 24.5 else 3.0, oi, vol, "bitget",
                       nxt=_fnum(it.get("nextUpdate")) / 1000.0)
        if row:
            out.append(row)
    return out


MEXC_SIZE_TTL = 21600.0
_MEXC_SIZE: tuple[float, dict[str, float]] = (0.0, {})


def mexc_sizes() -> dict[str, float]:
    """Размер контракта по каждой паре MEXC.

    Без него открытый интерес остаётся в контрактах и сравнивать его с
    долларовым порогом нельзя. Выгрузка на два мегабайта и меняется редко —
    держим её шесть часов, а не тянем каждый круг.
    """
    global _MEXC_SIZE
    was = _MEXC_SIZE
    if was[1] and time.monotonic() - was[0] < MEXC_SIZE_TTL:
        return was[1]
    data = get_json("https://api.mexc.com/api/v1/contract/detail", timeout=30.0)
    out: dict[str, float] = {}
    for it in ((data or {}).get("data") or []):
        if isinstance(it, dict):
            size = _fnum(it.get("contractSize"))
            if size > 0:
                out[str(it.get("symbol") or "")] = size
    if not out:
        return was[1]
    _MEXC_SIZE = (time.monotonic(), out)
    return out


def fund_mexc() -> list:
    """MEXC: ставка с шагом одним запросом, ликвидность — вторым.

    Домен фьючерсов (contract.mexc.com) отказывает облачным адресам, тот же
    API отдаёт api.mexc.com — по нему и ходим. Открытый интерес приходит в
    контрактах: переводим его размером контракта и ценой.
    """
    data = get_json("https://api.mexc.com/api/v1/contract/funding_rate", timeout=25.0)
    rows_in = (data or {}).get("data")
    if not isinstance(rows_in, list):
        return []
    tick = get_json("https://api.mexc.com/api/v1/contract/ticker", timeout=25.0)
    sizes = mexc_sizes()
    liq: dict[str, tuple[float, float]] = {}
    for it in ((tick or {}).get("data") or []):
        if isinstance(it, dict):
            raw = str(it.get("symbol") or "")
            price = _fnum(it.get("fairPrice")) or _fnum(it.get("lastPrice"))
            liq[raw] = (_fnum(it.get("holdVol")) * sizes.get(raw, 0.0) * price,
                        _fnum(it.get("amount24")))
    out = []
    for it in rows_in:
        if not isinstance(it, dict):
            continue
        raw = str(it.get("symbol") or "")
        # collectCycle — шаг выплат в часах.
        step = _fnum(it.get("collectCycle"))
        oi, vol = liq.get(raw, (0.0, 0.0))
        row = fund_row(fund_sym(raw), _fnum(it.get("fundingRate")),
                       24.0 / step if 0.9 <= step <= 24.5 else 3.0,
                       oi, vol, "mexc",
                       nxt=_fnum(it.get("nextSettleTime")) / 1000.0)
        if row:
            out.append(row)
    return out


def fund_kucoin() -> list:
    """KuCoin Futures: ставка, шаг, интерес и оборот — одним запросом.

    Имена там свои: биткойн зовётся XBT, а к контракту добавлена M. Берём
    базовую валюту из ответа, а не разбираем имя — так надёжнее.
    """
    data = get_json("https://api-futures.kucoin.com/api/v1/contracts/active", timeout=20.0)
    rows_in = (data or {}).get("data")
    if not isinstance(rows_in, list):
        return []
    out = []
    for it in rows_in:
        if not isinstance(it, dict) or it.get("status") != "Open" or it.get("expireDate"):
            continue
        if str(it.get("settleCurrency") or "").upper() != "USDT":
            continue
        base = str(it.get("baseCurrency") or "").upper()
        if base == "XBT":
            base = "BTC"
        mark = _fnum(it.get("markPrice"))
        # Шаг выплат приходит в миллисекундах.
        step = _fnum(it.get("currentFundingRateGranularity")
                     or it.get("fundingRateGranularity")) / 3.6e6
        row = fund_row(fund_sym(base), _fnum(it.get("fundingFeeRate")),
                       24.0 / step if 0.9 <= step <= 24.5 else 3.0,
                       _fnum(it.get("openInterest")) * _fnum(it.get("multiplier")) * mark,
                       _fnum(it.get("turnoverOf24h")), "kucoin",
                       nxt=_fnum(it.get("nextFundingRateDateTime")) / 1000.0)
        if row:
            out.append(row)
    return out


# Последний ответ Aster ticker/24hr (время, строки): его берут рынки в меню
# как запасной источник золота и нефти (wt_markets.ASTER) — без своих запросов.
_ASTER_TICK: tuple[int, list] | None = None


def fund_aster() -> list:
    """Aster: порядок тот же, что у Binance, — её API построен по образцу."""
    global _ASTER_TICK
    prem = get_json("https://fapi.asterdex.com/fapi/v1/premiumIndex", timeout=20.0)
    if not isinstance(prem, list):
        return []
    tick = get_json("https://fapi.asterdex.com/fapi/v1/ticker/24hr", timeout=20.0)
    if isinstance(tick, list):
        _ASTER_TICK = (now(), tick)  # запас золота и нефти для рынков в меню — без своего запроса
    vols: dict[str, float] = {}
    for it in (tick if isinstance(tick, list) else []):
        if isinstance(it, dict):
            vols[str(it.get("symbol") or "")] = _fnum(it.get("quoteVolume"))
    steps: dict[str, float] = {}
    for it in (get_json("https://fapi.asterdex.com/fapi/v1/fundingInfo", timeout=20.0) or []):
        if isinstance(it, dict):
            h = _fnum(it.get("fundingIntervalHours"))
            if h > 0:
                steps[str(it.get("symbol") or "")] = h
    out = []
    for it in prem:
        if not isinstance(it, dict):
            continue
        raw = str(it.get("symbol") or "")
        row = fund_row(fund_sym(raw), _fnum(it.get("lastFundingRate")),
                       24.0 / steps.get(raw, 8.0), 0.0, vols.get(raw, 0.0), "aster",
                       nxt=_fnum(it.get("nextFundingTime")) / 1000.0)
        if row:
            out.append(row)
    return out


def _fund_8h_next() -> float:
    """Ближайшая из 00:00, 08:00, 16:00 UTC — у кого время выплаты не отдаётся."""
    return float((now() // 28800 + 1) * 28800)


def fund_dydx() -> list:
    """dYdX: ставка часовая, интерес в монетах, оборот в долларах — одним запросом."""
    mk = (get_json("https://indexer.dydx.trade/v4/perpetualMarkets", timeout=20.0) or {}).get("markets") or {}
    out = []
    for t, m in mk.items():
        if not isinstance(m, dict) or m.get("status") != "ACTIVE":
            continue
        px = _fnum(m.get("oraclePrice"))
        row = fund_row(fund_sym(t), _fnum(m.get("nextFundingRate")), 24.0, _fnum(m.get("openInterest")) * px,
                       _fnum(m.get("volume24H")), "dydx", nxt=(now() // 3600 + 1) * 3600)
        if row:
            out.append(row)
    return out


def fund_paradex() -> list:
    """Paradex: ставка за восемь часов, начисляется непрерывно."""
    rows = (get_json("https://api.prod.paradex.trade/v1/markets/summary?market=ALL", timeout=30.0) or {}).get("results") or []
    out = []
    for r in rows:
        m = str(r.get("symbol") or "")
        if not m.endswith("-USD-PERP"):
            continue
        px = _fnum(r.get("mark_price"))
        row = fund_row(fund_sym(m[:-9]), _fnum(r.get("funding_rate")), 3.0, _fnum(r.get("open_interest")) * px,
                       _fnum(r.get("volume_24h")), "paradex")
        if row:
            out.append(row)
    return out


def fund_orderly() -> list:
    """Orderly: ожидаемая ставка ближайшей восьмичасовой выплаты."""
    rows = ((get_json("https://api.orderly.org/v1/public/futures", timeout=20.0) or {}).get("data") or {}).get("rows") or []
    out = []
    for r in rows:
        m = str(r.get("symbol") or "")
        if not m.startswith("PERP_"):
            continue
        px = _fnum(r.get("mark_price"))
        row = fund_row(fund_sym(m[5:]), _fnum(r.get("est_funding_rate")), 3.0, _fnum(r.get("open_interest")) * px,
                       _fnum(r.get("24h_amount")), "orderly", nxt=_fnum(r.get("next_funding_time")) / 1000.0 or _fund_8h_next())
        if row:
            out.append(row)
    return out


def fund_delta() -> list:
    """Delta Exchange India: ставка — в процентах за восемь часов."""
    rows = (get_json("https://api.india.delta.exchange/v2/tickers?contract_types=perpetual_futures", timeout=20.0)
            or {}).get("result") or []
    out = []
    for r in rows:
        row = fund_row(fund_sym(r.get("underlying_asset_symbol")), _fnum(r.get("funding_rate")) / 100, 3.0,
                       _fnum(r.get("oi_value_usd")), _fnum(r.get("turnover_usd")), "delta", nxt=_fund_8h_next())
        if row:
            out.append(row)
    return out


def fund_deribit() -> list:
    """Deribit: funding_8h — ставка, приведённая к восьми часам. Обратные BTC и
    ETH считают интерес в долларах, линейные USDC — в монетах."""
    out = []
    for cur in ("BTC", "ETH", "USDC"):
        for r in (get_json("https://www.deribit.com/api/v2/public/get_book_summary_by_currency"
                           f"?kind=future&currency={cur}", timeout=20.0) or {}).get("result") or []:
            name = str(r.get("instrument_name") or "")
            if not name.endswith("-PERPETUAL"):
                continue
            px = _fnum(r.get("mark_price"))
            oi = _fnum(r.get("open_interest")) * (px if cur == "USDC" else 1.0)
            row = fund_row(fund_sym(name.split("-")[0]), _fnum(r.get("funding_8h")), 3.0, oi,
                           _fnum(r.get("volume_usd")) or _fnum(r.get("volume_notional")), "deribit", nxt=_fund_8h_next())
            if row:
                out.append(row)
    return out


def fund_htx() -> list:
    """HTX: ставки, интерес и оборот — три общих запроса."""
    rates = (get_json("https://api.hbdm.com/linear-swap-api/v1/swap_batch_funding_rate", timeout=20.0) or {}).get("data") or []
    ois = {str(r.get("contract_code")): _fnum(r.get("value")) for r in
           (get_json("https://api.hbdm.com/linear-swap-api/v1/swap_open_interest?business_type=swap", timeout=20.0)
            or {}).get("data") or [] if isinstance(r, dict)}
    vols = {str(r.get("contract_code")): _fnum(r.get("trade_turnover")) for r in
            (get_json("https://api.hbdm.com/linear-swap-ex/market/detail/batch_merged?business_type=swap", timeout=20.0)
             or {}).get("ticks") or [] if isinstance(r, dict)}
    out = []
    for r in rates:
        code = str(r.get("contract_code") or "")
        if not code.endswith("-USDT"):
            continue
        row = fund_row(fund_sym(code), _fnum(r.get("funding_rate")), 3.0, ois.get(code, 0.0), vols.get(code, 0.0),
                       "htx", nxt=_fnum(r.get("funding_time")) / 1000.0)
        if row:
            out.append(row)
    return out


def fund_woo() -> list:
    """WOO X: шаг выплаты у каждой монеты свой — его отдаёт сама биржа."""
    rows = (get_json("https://api.woox.io/v1/public/futures", timeout=20.0) or {}).get("rows") or []
    steps = {str(r.get("symbol")): _fnum(r.get("est_funding_rate_interval")) for r in
             (get_json("https://api.woox.io/v1/public/funding_rates", timeout=20.0) or {}).get("rows") or [] if isinstance(r, dict)}
    out = []
    for r in rows:
        m = str(r.get("symbol") or "")
        if not m.startswith("PERP_"):
            continue
        px = _fnum(r.get("mark_price"))
        row = fund_row(fund_sym(m[5:]), _fnum(r.get("est_funding_rate")), 24.0 / (steps.get(m) or 8.0),
                       _fnum(r.get("open_interest")) * px, _fnum(r.get("24h_amount")), "woo",
                       nxt=_fnum(r.get("next_funding_time")) / 1000.0)
        if row:
            out.append(row)
    return out


def fund_backpack() -> list:
    """Backpack: ставка часовая; интерес — в монетах, отдельным запросом."""
    marks = get_json("https://api.backpack.exchange/api/v1/markPrices", timeout=20.0)
    ois = {str(r.get("symbol")): _fnum(r.get("openInterest")) for r in
           (get_json("https://api.backpack.exchange/api/v1/openInterest", timeout=20.0) or []) if isinstance(r, dict)}
    vols = {str(r.get("symbol")): _fnum(r.get("quoteVolume")) for r in
            (get_json("https://api.backpack.exchange/api/v1/tickers", timeout=20.0) or []) if isinstance(r, dict)}
    out = []
    for r in marks if isinstance(marks, list) else []:
        m = str(r.get("symbol") or "")
        if not m.endswith("_PERP"):
            continue
        px = _fnum(r.get("markPrice"))
        row = fund_row(fund_sym(m), _fnum(r.get("fundingRate")), 24.0, ois.get(m, 0.0) * px, vols.get(m, 0.0),
                       "backpack", nxt=_fnum(r.get("nextFundingTimestamp")) / 1000.0)
        if row:
            out.append(row)
    return out


def fund_lighter() -> list:
    """Lighter: свои ставки из общего списка, ликвидность — из списка рынков.
    Список сравнивает Lighter с Binance и Bybit, поэтому ставки в нём приведены
    к восьми часам (у Hyperliquid там — его часовая, умноженная на восемь)."""
    rates = (get_json("https://mainnet.zklighter.elliot.ai/api/v1/funding-rates", timeout=20.0) or {}).get("funding_rates") or []
    mk = {r.get("market_id"): r for r in
          (get_json("https://mainnet.zklighter.elliot.ai/api/v1/orderBookDetails", timeout=25.0) or {}).get("order_book_details") or []
          if isinstance(r, dict) and r.get("market_type") == "perp"}
    out = []
    for r in rates:
        m = mk.get(r.get("market_id")) if r.get("exchange") == "lighter" else None
        if not m:
            continue
        px = _fnum(m.get("mark_price")) or _fnum(m.get("last_trade_price"))
        # Платит Lighter каждый час — восьмичасовую ставку делим на восемь.
        row = fund_row(fund_sym(r.get("symbol")), _fnum(r.get("rate")) / 8, 24.0, _fnum(m.get("open_interest")) * px,
                       _fnum(m.get("daily_quote_token_volume")), "lighter", nxt=(now() // 3600 + 1) * 3600)
        if row:
            out.append(row)
    return out


# --- Воронка продаж ------------------------------------------------------------
#
# Без замера не понять, что продаёт: где человек упёрся в замок, сколько из
# этих людей открыли экран оплаты и сколько заплатили. Событие пишется раз в
# сутки на человека, вид и источник — таблица не растёт от того, что кто-то
# десять раз открыл приложение, а «сколько людей» считается одной строкой.
#
#   open      — открыл приложение;          trial — получил пробную неделю;
#   wallet    — добавил кошелёк;            paywall — увидел экран премиума
#                                            (src — откуда пришёл);
#   checkout  — нажал оплату (src — stars или usdt);
#   paid      — оплатил; пишет бот при выдаче подписки (premium.cpp).
#
# Таблицу заводит и бот: он хозяин базы и читает её для /stats.
FUNNEL_SCHEMA = """
CREATE TABLE IF NOT EXISTS funnel_events (
    chat_id TEXT NOT NULL,
    ev TEXT NOT NULL,
    src TEXT NOT NULL DEFAULT '',
    day TEXT NOT NULL,
    at INTEGER NOT NULL,
    PRIMARY KEY (chat_id, ev, src, day)
);
CREATE INDEX IF NOT EXISTS idx_funnel_day ON funnel_events(day, ev);
"""
FUNNEL_FROM_APP = ("paywall",)
_FUNNEL_SRC_RE = re.compile(r"^[a-z0-9_]{0,24}$")
_funnel_ready = False
# Уже записанное за сегодня: выгрузку приложение просит часто, и без этого
# каждый запрос открывал бы базу на запись ради строки, которая уже есть.
_funnel_seen: set[tuple] = set()
_funnel_lock = threading.Lock()


def track(chat: str, ev: str, src: str = "") -> None:
    """Записать событие воронки. Сбой записи не мешает ответу человеку."""
    global _funnel_ready
    if not chat or is_service(chat) or not _FUNNEL_SRC_RE.match(src or ""):
        return
    key = (chat, ev, src or "", time.strftime("%Y-%m-%d", time.gmtime()))
    with _funnel_lock:
        if key in _funnel_seen:
            return
        if len(_funnel_seen) > 200_000:
            _funnel_seen.clear()
        _funnel_seen.add(key)
    con = open_db(DB, write=True)
    if not con:
        return
    try:
        if not _funnel_ready:
            con.executescript(FUNNEL_SCHEMA)
            _funnel_ready = True
        t = now()
        con.execute("INSERT OR IGNORE INTO funnel_events(chat_id, ev, src, day, at) VALUES(?,?,?,?,?)",
                    (chat, ev, src or "", time.strftime("%Y-%m-%d", time.gmtime(t)), t))
        con.commit()
    except sqlite3.Error as e:
        sys.stderr.write(f"[api] funnel {ev}: {e}\n")
    finally:
        con.close()


# --- Приглашения ---------------------------------------------------------------
#
# Пригласил друга — +7 дней премиума обоим. Ссылка ведёт прямо в приложение
# (t.me/<бот>?startapp=ref_<код>); Telegram передаёт параметр в подписанных
# данных запуска, и при первом открытии новичок сразу получает к пробе ещё
# семь дней. Пригласивший — не сразу, а когда друг правда начал пользоваться:
# добавил кошелёк и открывал приложение в REF_ACTIVE_DAYS разных дней, не
# позже REF_WAIT_SEC после прихода (ref_settle). Иначе ссылку крутили бы
# пустыми аккаунтами и сидели на бесплатном Премиуме вечно. Наград — не
# больше REF_MAX_30D за 30 дней.
# Код — случайный, а не номер чата: номер аккаунта в чужие руки не уходит.
# Токен проекта ---------------------------------------------------------------
#
# Токена ещё нет: раздел в приложении говорит, что он готовится, и
# предлагает подписаться на уведомление о запуске. Список подписавшихся —
# в базе бота: рассылку делает бот командой владельца /tokencast, когда
# будут готовы токеномика, адрес контракта и дата. Подписка — это только
# «сообщите мне», никаких денег, адресов кошельков и обещаний.
TOKEN_SCHEMA = "CREATE TABLE IF NOT EXISTS token_subs (chat_id TEXT PRIMARY KEY, at INTEGER NOT NULL)"


def token_state(chat: str, on: bool | None = None) -> dict:
    """Подписан ли человек на уведомление о токене; `on` — включить или
    выключить. Без подписи — просто «не подписан»."""
    if not chat:
        return {"ok": True, "on": False}
    con = open_db(DB, write=on is not None)
    if not con:
        return {"ok": False, "error": "db"}
    try:
        if on is not None:
            con.execute(TOKEN_SCHEMA)
            if on:
                con.execute("INSERT OR IGNORE INTO token_subs(chat_id, at) VALUES(?,?)", (chat, now()))
            else:
                con.execute("DELETE FROM token_subs WHERE chat_id=?", (chat,))
            con.commit()
        # Без table_exists: его кэш запомнил бы «таблицы нет» с первого
        # запроса, и подписка, созданная потом, навсегда читалась бы как «нет».
        try:
            row = con.execute("SELECT 1 FROM token_subs WHERE chat_id=?", (chat,)).fetchone()
        except sqlite3.OperationalError:
            row = None  # таблицы ещё нет: никто не подписывался
        return {"ok": True, "on": bool(row)}
    except sqlite3.Error as e:
        sys.stderr.write(f"[api] token {chat}: {e}\n")
        return {"ok": False, "error": "db"}
    finally:
        con.close()


# Бонусы: дни Премиума за подписку на соцсети ---------------------------------
#
# Канал и сообщество в Telegram проверяем по-настоящему — getChatMember (боту
# нужны права администратора; без них Telegram отвечает ошибкой, и тогда дни
# выдаются через BONUS_WAIT_SEC после открытия). У X, TikTok, Instagram и
# YouTube открытой проверки нет: нажатие «Подписаться» открывает страницу и
# ставит бонус «на проверку», а через BONUS_DELAY_SEC фоновый проход
# (bonus_settle) начисляет день и бот пишет «подписка подтверждена». Каждый
# бонус — один раз на аккаунт (bonus_claims, ключ — человек и сеть).
SOCIAL_BONUS = {"tg": 3, "tgc": 3, "x": 1, "tiktok": 1, "instagram": 1, "youtube": 1}
SOCIAL_NAMES = {"tg": "Telegram Channel", "tgc": "Wallet Tracker Community", "x": "Twitter", "tiktok": "TikTok",
                "instagram": "Instagram", "youtube": "YouTube"}
TG_CHANNEL = os.environ.get("WHALE_TG_CHANNEL", "@WalletTrackerOfficial").strip()
# Чаты Telegram, подписку на которые проверяем по-настоящему (getChatMember):
# канал и сообщество. Для проверки бот должен быть в них администратором;
# без прав — дни через BONUS_WAIT_SEC после открытия, как раньше у канала.
TG_CHATS = {"tg": TG_CHANNEL,
            "tgc": os.environ.get("WHALE_TG_COMMUNITY", "@wallettrackercommunity").strip()}
BONUS_WAIT_SEC = 10
BONUS_DELAY_SEC = 5 * 60
BONUS_SCHEMA = """
CREATE TABLE IF NOT EXISTS bonus_claims (
    chat_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    opened_at INTEGER NOT NULL DEFAULT 0,
    claimed_at INTEGER NOT NULL DEFAULT 0,
    days INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (chat_id, kind)
);
"""
BONUS_NOTE = {
    "en": "✅ Your {name} subscription is confirmed — +{n} d of Premium.",
    "ru": "✅ Подписка на {name} подтверждена — +{n} дн. Премиума.",
    "uk": "✅ Підписку на {name} підтверджено — +{n} дн. Преміуму.",
    "es": "✅ Tu suscripción a {name} está confirmada: +{n} d de Premium.",
    "pt": "✅ Sua inscrição no {name} foi confirmada — +{n} d de Premium.",
    "de": "✅ Dein {name}-Abo ist bestätigt — +{n} T Premium.",
    "fr": "✅ Votre abonnement à {name} est confirmé — +{n} j de Premium.",
    "tr": "✅ {name} aboneliğiniz onaylandı — +{n} gün Premium.",
    "pl": "✅ Subskrypcja {name} potwierdzona — +{n} dn. Premium.",
    "id": "✅ Langganan {name} Anda terkonfirmasi — +{n} hari Premium.",
    "vi": "✅ Đã xác nhận bạn theo dõi {name} — +{n} ngày Premium.",
    "ja": "✅ {name}のフォローを確認しました — プレミアム+{n}日。",
    "ko": "✅ {name} 팔로우가 확인되었습니다 — 프리미엄 +{n}일.",
    "zh": "✅ 已确认你关注了 {name}——高级版 +{n} 天。",
    "hi": "✅ {name} सदस्यता की पुष्टि हुई — +{n} दिन Premium।",
    "ar": "✅ تم تأكيد اشتراكك في {name} — +{n} يوم Premium.",
}


def _bonus_grant(con: sqlite3.Connection, chat: str, kind: str, t: int) -> int:
    """Начислить бонус одной транзакцией. Вернёт дни или 0 (уже начислен)."""
    days = SOCIAL_BONUS[kind]
    con.isolation_level = None
    con.execute("BEGIN IMMEDIATE")
    try:
        if con.execute("UPDATE bonus_claims SET claimed_at=?, days=? WHERE chat_id=? AND kind=? AND claimed_at=0",
                       (t, days, chat, kind)).rowcount != 1 or not extend_premium(con, chat, days):
            con.execute("ROLLBACK")
            return 0
        con.execute("COMMIT")
    except sqlite3.Error:
        con.execute("ROLLBACK")
        raise
    return days


def _bonus_note(chat: str, kind: str, days: int, lang: str) -> None:
    tg_api("sendMessage", {"chat_id": chat, "text": BONUS_NOTE.get(lang, BONUS_NOTE["en"])
                           .replace("{name}", SOCIAL_NAMES.get(kind, kind)).replace("{n}", str(days))})


def bonus_settle(chat: str = "", notify: bool = True) -> int:
    """Начислить бонусы, у которых прошла «проверка» (BONUS_DELAY_SEC с
    нажатия). Без `chat` — всем: так зовёт фоновый проход. Возвращает,
    сколько начислено."""
    con = open_db(DB, write=True)
    if not con:
        return 0
    done: list[tuple[str, str, int, str]] = []
    try:
        t = now()
        try:
            rows = con.execute(
                "SELECT b.chat_id, b.kind, COALESCE(u.language, 'en') AS lang FROM bonus_claims b "
                "LEFT JOIN users u ON u.chat_id = b.chat_id "
                "WHERE b.claimed_at=0 AND b.kind NOT IN ('tg', 'tgc') AND b.opened_at>0 AND b.opened_at<=?"
                + (" AND b.chat_id=?" if chat else "") + " LIMIT 200",
                (t - BONUS_DELAY_SEC, chat) if chat else (t - BONUS_DELAY_SEC,)).fetchall()
        except sqlite3.OperationalError:
            return 0  # таблицы ещё нет
        for r in rows:
            if r["kind"] not in SOCIAL_BONUS:
                continue
            days = _bonus_grant(con, r["chat_id"], r["kind"], t)
            if days:
                done.append((r["chat_id"], r["kind"], days, r["lang"] or "en"))
    except sqlite3.Error as e:
        sys.stderr.write(f"[api] bonus settle: {e}\n")
    finally:
        con.close()
    for c, k, d, lang in done:
        boot_drop(c)
        track(c, "bonus", k)
        if notify:
            threading.Thread(target=_bonus_note, args=(c, k, d, lang), daemon=True).start()
    return len(done)


def _bonus_loop() -> None:
    """Фоновый проход: раз в полминуты начисляет бонусы, чья «проверка»
    закончилась, и исполняет решения владельца по заявкам с биржи, раз в пять минут — дни за друзей, начавших пользоваться;
    даже если приложение у человека закрыто."""
    n = 0
    while True:
        try:
            bonus_settle()
        except Exception as e:  # проход не должен умирать от одной ошибки
            sys.stderr.write(f"[api] bonus loop: {e}\n")
        try:
            exch_settle()
        except Exception as e:
            sys.stderr.write(f"[api] exch loop: {e}\n")
        # Друзья, начавшие пользоваться, — раз в пять минут: дни дня
        # открытия считаются по суткам, спешить некуда.
        if n % 10 == 0:
            try:
                ref_settle()
            except Exception as e:
                sys.stderr.write(f"[api] ref loop: {e}\n")
            # Подписки на каналы партнёров, чья трёхдневная проверка подошла.
            try:
                partner_settle()
            except Exception as e:
                sys.stderr.write(f"[api] partner loop: {e}\n")
        n += 1
        time.sleep(30)


def bonus_state(chat: str) -> dict:
    """Что из бонусов за подписки человек уже забрал, что «на проверке» (до
    какого времени) и сколько за что дают; плюс заявки с бирж."""
    out = {"ok": True, "items": [{"id": k, "days": d} for k, d in SOCIAL_BONUS.items()],
           "got": {}, "opened": {}, "pending": {},
           "exItems": [{"id": k, "days": d, "name": EXCH_NAMES[k], "link": EXCH_LINKS[k], "code": EXCH_CODES[k],
                        "minDep": EXCH_MIN_DEP[k], "gift": EXCH_GIFT[k]} for k, d in EXCH_BONUS.items()],
           "exch": {k: {"status": "none"} for k in EXCH_BONUS}}
    if not chat:
        return out
    bonus_settle(chat)
    con = open_db(DB)
    if not con:
        return out
    try:
        for r in con.execute("SELECT kind, opened_at, claimed_at, days FROM bonus_claims WHERE chat_id=?", (chat,)):
            if int(r["claimed_at"] or 0):
                out["got"][r["kind"]] = int(r["days"] or 0)
            elif int(r["opened_at"] or 0):
                if r["kind"] in TG_CHATS:
                    out["opened"][r["kind"]] = int(r["opened_at"])
                else:
                    out["pending"][r["kind"]] = int(r["opened_at"]) + BONUS_DELAY_SEC
    except sqlite3.OperationalError:
        pass  # таблицы ещё нет: никто ничего не забирал
    try:
        out["exch"] = exch_state(con, chat)
        out.update(partner_state(con, chat))
    finally:
        con.close()
    return out


def bonus_act(chat: str, kind: str, act: str) -> dict:
    """open — человек нажал «Подписаться»: у Telegram (канал и сообщество) это
    начало проверки, у остальных — бонус «на проверке» до BONUS_DELAY_SEC.
    claim — забрать дни за чат Telegram (проверка подписки)."""
    if kind not in SOCIAL_BONUS:
        return {"ok": False, "error": "bad_kind"}
    con = open_db(DB, write=True)
    if not con:
        return {"ok": False, "error": "db"}
    try:
        con.executescript(BONUS_SCHEMA)
        row = con.execute("SELECT opened_at, claimed_at FROM bonus_claims WHERE chat_id=? AND kind=?",
                          (chat, kind)).fetchone()
        if row and int(row["claimed_at"] or 0):
            return {"ok": False, "error": "already"}
        t = now()
        opened = int(row["opened_at"] or 0) if row else 0
        if act == "open":
            if not opened:
                con.execute("INSERT INTO bonus_claims(chat_id, kind, opened_at) VALUES(?,?,?) "
                            "ON CONFLICT(chat_id, kind) DO UPDATE SET opened_at=excluded.opened_at "
                            "WHERE bonus_claims.opened_at=0", (chat, kind, t))
                con.commit()
                opened = t
            return {"ok": True} if kind in TG_CHATS else {"ok": True, "pending": True, "due": opened + BONUS_DELAY_SEC}
        if kind not in TG_CHATS:
            # Дни за остальные сети начисляет только «проверка» по времени.
            return {"ok": False, "error": "pending", "due": opened + BONUS_DELAY_SEC} if opened \
                else {"ok": False, "error": "not_opened"}
        if not opened:
            return {"ok": False, "error": "not_opened"}
        # Канал и сообщество проверяем по-настоящему; нет прав — ждём BONUS_WAIT_SEC.
        member = tg_member(TG_CHATS[kind], chat)
        if member is False:
            return {"ok": False, "error": "not_member"}
        if member is None and t - opened < BONUS_WAIT_SEC:
            return {"ok": False, "error": "wait", "left": BONUS_WAIT_SEC - (t - opened)}
        days = _bonus_grant(con, chat, kind, t)
        if not days:
            return {"ok": False, "error": "already"}
    except sqlite3.Error as e:
        sys.stderr.write(f"[api] bonus {chat} {kind}: {e}\n")
        return {"ok": False, "error": "db"}
    finally:
        con.close()
    boot_drop(chat)
    track(chat, "bonus", kind)
    return {"ok": True, "days": days}


# Бонус за регистрацию на бирже по нашей ссылке ------------------------------
#
# Условие — новый аккаунт, созданный по нашей ссылке или коду (уже
# существующие аккаунты не засчитываются), и депозит с покупкой от EXCH_MIN_DEP. Проверить приглашённых у биржи
# открыто нельзя, поэтому проверка ручная: человек присылает свой UID, владельцу бота приходит сообщение с кнопками
# «Одобрить» / «Отклонить» (callback «ex:ok:<id>» / «ex:no:<id>» — их ловит
# бот и меняет status). Дни начисляет и человеку пишет фоновый проход
# exch_settle: так начисление идёт одной транзакцией с отметкой о нём, как у
# бонусов за подписки. Один UID — одна награда навсегда; у человека одна
# действующая заявка на биржу, после отказа можно прислать другой UID.
EXCH_BONUS = {"okx": 30}
EXCH_NAMES = {"okx": "OKX"}
# Ссылка без языка в адресе (не /ua-eu/join/…): OKX сам открывает страницу на
# языке телефона человека, код приглашения при этом сохраняется.
EXCH_LINKS = {"okx": os.environ.get("WHALE_OKX_REF", "https://my.okx.com/join/SY5IQVFB").strip()}
# Код — для тех, кто регистрируется не по ссылке (вводят при регистрации).
# Работает только для новых аккаунтов.
EXCH_CODES = {"okx": os.environ.get("WHALE_OKX_CODE", "SY5IQVFB").strip()}
# Условие награды: депозит и покупка криптовалюты от этой суммы (его же
# партнёру засчитывает OKX). И что человек получит от самой биржи.
EXCH_MIN_DEP = {"okx": "200 €"}
EXCH_GIFT = {"okx": "400 €"}
EXCH_MAX_TRIES = 5
EXCH_SCHEMA = """
CREATE TABLE IF NOT EXISTS exch_claims (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id TEXT NOT NULL,
    ex TEXT NOT NULL,
    uid TEXT NOT NULL,
    at INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'wait',
    decided_at INTEGER NOT NULL DEFAULT 0,
    granted_at INTEGER NOT NULL DEFAULT 0,
    days INTEGER NOT NULL DEFAULT 0,
    notified INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_exch_chat ON exch_claims(chat_id, ex);
CREATE UNIQUE INDEX IF NOT EXISTS idx_exch_uid ON exch_claims(ex, uid) WHERE status!='no';
"""
EXCH_OK_NOTE = {
    "en": "✅ Your {name} registration is confirmed — +{n} days of Premium. Thank you!",
    "ru": "✅ Регистрация на {name} подтверждена — +{n} дней Премиума. Спасибо!",
    "uk": "✅ Реєстрацію на {name} підтверджено — +{n} днів Преміуму. Дякуємо!",
    "es": "✅ Tu registro en {name} está confirmado: +{n} días de Premium. ¡Gracias!",
    "pt": "✅ Seu cadastro na {name} foi confirmado — +{n} dias de Premium. Obrigado!",
    "de": "✅ Deine {name}-Registrierung ist bestätigt — +{n} Tage Premium. Danke!",
    "fr": "✅ Votre inscription sur {name} est confirmée — +{n} jours de Premium. Merci !",
    "tr": "✅ {name} kaydınız onaylandı — +{n} gün Premium. Teşekkürler!",
    "pl": "✅ Rejestracja na {name} potwierdzona — +{n} dni Premium. Dziękujemy!",
    "id": "✅ Pendaftaran {name} Anda terkonfirmasi — +{n} hari Premium. Terima kasih!",
    "vi": "✅ Đã xác nhận bạn đăng ký {name} — +{n} ngày Premium. Cảm ơn bạn!",
    "ja": "✅ {name}の登録を確認しました — プレミアム+{n}日。ありがとうございます！",
    "ko": "✅ {name} 가입이 확인되었습니다 — 프리미엄 +{n}일. 감사합니다!",
    "zh": "✅ 已确认你在 {name} 注册——高级版 +{n} 天。谢谢！",
    "hi": "✅ {name} पर आपका पंजीकरण पुष्ट हुआ — +{n} दिन प्रीमियम। धन्यवाद!",
    "ar": "✅ تم تأكيد تسجيلك في {name} — +{n} يومًا من بريميوم. شكرًا!",
}
EXCH_NO_NOTE = {
    "en": "❌ UID {uid}: we couldn't find a {name} sign-up with our link or code, or a deposit and purchase of {m}+. Check the terms and send it again in the app: More → Bonuses.",
    "ru": "❌ UID {uid}: не нашли регистрацию на {name} по нашей ссылке или коду либо депозит и покупку от {m}. Проверьте условия и отправьте снова в приложении: Ещё → Бонусы.",
    "uk": "❌ UID {uid}: не знайшли реєстрацію на {name} за нашим посиланням чи кодом або депозит і купівлю від {m}. Перевірте умови й надішліть знову в застосунку: Ще → Бонуси.",
    "es": "❌ UID {uid}: no encontramos un registro en {name} con nuestro enlace o código, o un depósito y compra desde {m}. Revisa las condiciones y envíalo de nuevo en la app: Más → Bonos.",
    "pt": "❌ UID {uid}: não encontramos cadastro na {name} pelo nosso link ou código, ou depósito e compra a partir de {m}. Confira as condições e envie de novo no app: Mais → Bônus.",
    "de": "❌ UID {uid}: Keine {name}-Registrierung über unseren Link oder Code oder keine Einzahlung und kein Kauf ab {m} gefunden. Prüfe die Bedingungen und sende erneut in der App: Mehr → Boni.",
    "fr": "❌ UID {uid} : aucune inscription sur {name} via notre lien ou code, ou aucun dépôt et achat dès {m}. Vérifiez les conditions et renvoyez-le dans l'app : Plus → Bonus.",
    "tr": "❌ UID {uid}: bağlantımız veya kodumuzla {name} kaydı ya da en az {m} yatırma ve alım bulunamadı. Koşulları kontrol edip uygulamada tekrar gönderin: Daha fazla → Bonuslar.",
    "pl": "❌ UID {uid}: nie znaleźliśmy rejestracji na {name} z naszego linku lub kodu albo wpłaty i zakupu od {m}. Sprawdź warunki i wyślij ponownie w aplikacji: Więcej → Bonusy.",
    "id": "❌ UID {uid}: kami tidak menemukan pendaftaran {name} lewat tautan atau kode kami, atau deposit dan pembelian mulai {m}. Periksa syaratnya lalu kirim lagi di aplikasi: Lainnya → Bonus.",
    "vi": "❌ UID {uid}: không tìm thấy đăng ký {name} qua liên kết hoặc mã của chúng tôi, hoặc khoản nạp và mua từ {m}. Hãy kiểm tra điều kiện rồi gửi lại trong ứng dụng: Thêm → Phần thưởng.",
    "ja": "❌ UID {uid}：当リンク・コードでの{name}登録、または{m}以上の入金と購入が確認できませんでした。条件を確認してアプリで再送してください：その他 → ボーナス。",
    "ko": "❌ UID {uid}: 저희 링크·코드로 가입한 {name} 내역이나 {m} 이상 입금·구매 내역을 찾지 못했습니다. 조건을 확인하고 앱에서 다시 보내 주세요: 더 보기 → 보너스.",
    "zh": "❌ UID {uid}：未找到通过我们链接或邀请码的 {name} 注册，或不少于 {m} 的充值和购买。请检查条件后在应用中重新提交：更多 → 奖励。",
    "hi": "❌ UID {uid}: हमारे लिंक या कोड से {name} पर पंजीकरण, या {m} से जमा और खरीद नहीं मिली। शर्तें जाँचें और ऐप में दोबारा भेजें: और → बोनस।",
    "ar": "❌ UID {uid}: لم نجد تسجيلًا في {name} عبر رابطنا أو رمزنا، أو إيداعًا وشراءً من {m}. تحقّق من الشروط وأرسله مجددًا في التطبيق: المزيد ← المكافآت.",
}


def exch_uid_ok(uid: str) -> bool:
    """UID биржи — только цифры: у OKX это 15–18 знаков, берём с запасом."""
    return uid.isascii() and uid.isdigit() and 6 <= len(uid) <= 20


def _exch_history(ex: str, uid: str, chat: str, cid: int) -> str:
    """Что уже было с этим UID и у этого человека — владельцу перед решением."""
    con = open_db(DB)
    if not con:
        return ""
    try:
        uid_no = con.execute("SELECT COUNT(*), COUNT(DISTINCT chat_id) FROM exch_claims "
                             "WHERE ex=? AND uid=? AND status='no' AND id!=?", (ex, uid, cid)).fetchone()
        mine_no = con.execute("SELECT COUNT(*) FROM exch_claims WHERE ex=? AND chat_id=? AND status='no'",
                              (ex, chat)).fetchone()[0]
    except sqlite3.Error:
        return ""
    finally:
        con.close()
    lines = []
    if uid_no[0]:
        lines.append(f"⚠️ Этот UID уже отклоняли: {uid_no[0]} раз(а), людей: {uid_no[1]}")
    if mine_no:
        lines.append(f"⚠️ У этого человека отклонённых заявок: {mine_no}")
    return "\n".join(lines)


def _exch_owner_note(cid: int, chat: str, ex: str, uid: str, who: str) -> None:
    """Владельцу — заявка с кнопками. Не дошла — заявка всё равно лежит в
    базе, и бот покажет её по /okx."""
    hist = _exch_history(ex, uid, chat, cid)
    text = (f"🏦 <b>{EXCH_NAMES.get(ex, ex)}: заявка #{cid}</b>\n"
            f"UID: <code>{html.escape(uid)}</code>\n"
            f"Пользователь: <a href=\"tg://user?id={html.escape(chat)}\">{html.escape(who or chat)}</a> "
            f"(<code>{html.escape(chat)}</code>)\n"
            + (f"\n{hist}\n" if hist else "")
            + f"\nПроверьте в кабинете партнёра: UID среди приглашённых, депозит и покупка "
              f"от {EXCH_MIN_DEP.get(ex, '')}.")
    tg_api("sendMessage", {"chat_id": OWNER_CHAT_ID, "text": text, "parse_mode": "HTML",
                           "reply_markup": {"inline_keyboard": [[
                               {"text": "✅ Одобрить", "callback_data": f"ex:ok:{cid}"},
                               {"text": "❌ Отклонить", "callback_data": f"ex:no:{cid}"}]]}})


def exch_state(con: sqlite3.Connection, chat: str) -> dict:
    """Последняя заявка человека по каждой бирже: status none / wait / ok / no."""
    out = {ex: {"status": "none"} for ex in EXCH_BONUS}
    try:
        for r in con.execute("SELECT ex, uid, status, days FROM exch_claims WHERE chat_id=? ORDER BY id", (chat,)):
            if r["ex"] in out and out[r["ex"]]["status"] != "ok":
                out[r["ex"]] = {"status": r["status"], "uid": r["uid"],
                                "days": int(r["days"] or 0) or EXCH_BONUS[r["ex"]]}
    except sqlite3.OperationalError:
        pass  # таблицы ещё нет: заявок не было
    return out


def exch_submit(chat: str, ex: str, uid: str, who: str = "") -> dict:
    """Человек прислал UID на бирже — заявка уходит владельцу на проверку."""
    # Ведущие нули отбрасываем: «0123…» и «123…» — один и тот же UID, и
    # нулём спереди нельзя обойти «один UID — одна награда».
    uid = re.sub(r"\s+", "", uid or "").lstrip("0")
    if ex not in EXCH_BONUS:
        return {"ok": False, "error": "bad_kind"}
    if not exch_uid_ok(uid):
        return {"ok": False, "error": "bad_uid"}
    con = open_db(DB, write=True)
    if not con:
        return {"ok": False, "error": "db"}
    try:
        con.executescript(EXCH_SCHEMA)
        con.isolation_level = None
        con.execute("BEGIN IMMEDIATE")
        try:
            mine = con.execute("SELECT status FROM exch_claims WHERE chat_id=? AND ex=?", (chat, ex)).fetchall()
            if any(r["status"] == "ok" for r in mine):
                con.execute("ROLLBACK")
                return {"ok": False, "error": "already"}
            if any(r["status"] == "wait" for r in mine):
                con.execute("ROLLBACK")
                return {"ok": False, "error": "pending"}
            if len(mine) >= EXCH_MAX_TRIES:
                con.execute("ROLLBACK")
                return {"ok": False, "error": "limit"}
            if con.execute("SELECT 1 FROM exch_claims WHERE ex=? AND uid=? AND status!='no'", (ex, uid)).fetchone():
                con.execute("ROLLBACK")
                return {"ok": False, "error": "uid_taken"}
            cid = con.execute("INSERT INTO exch_claims(chat_id, ex, uid, at) VALUES(?,?,?,?)",
                              (chat, ex, uid, now())).lastrowid
            con.execute("COMMIT")
        except sqlite3.Error:
            con.execute("ROLLBACK")
            raise
    except sqlite3.IntegrityError:
        return {"ok": False, "error": "uid_taken"}
    except sqlite3.Error as e:
        sys.stderr.write(f"[api] exch {chat} {ex}: {e}\n")
        return {"ok": False, "error": "db"}
    finally:
        con.close()
    track(chat, "exch", ex + "_sent")
    threading.Thread(target=_exch_owner_note, args=(cid, chat, ex, uid, who), daemon=True).start()
    return {"ok": True, "status": "wait", "uid": uid}


def exch_settle(notify: bool = True) -> int:
    """Решения владельца, принятые в боте: одобренным — дни (одной
    транзакцией с отметкой granted_at), отклонённым — сообщение. Возвращает,
    сколько заявок обработано."""
    con = open_db(DB, write=True)
    if not con:
        return 0
    done: list[tuple[str, str, str, str, int, str]] = []
    try:
        try:
            rows = con.execute(
                "SELECT e.id, e.chat_id, e.ex, e.uid, e.status, COALESCE(u.language, 'en') AS lang "
                "FROM exch_claims e LEFT JOIN users u ON u.chat_id = e.chat_id "
                "WHERE (e.status='ok' AND e.granted_at=0) OR (e.status='no' AND e.notified=0) LIMIT 100").fetchall()
        except sqlite3.OperationalError:
            return 0  # таблицы ещё нет
        t = now()
        con.isolation_level = None
        for r in rows:
            con.execute("BEGIN IMMEDIATE")
            try:
                days = 0
                if r["status"] == "ok":
                    days = EXCH_BONUS.get(r["ex"], 0)
                    # Вторая линия защиты (первая — уникальный индекс): если
                    # за этот UID дни уже выдавались, второй раз — ноль.
                    if con.execute("SELECT 1 FROM exch_claims WHERE ex=? AND uid=? AND id!=? AND days>0",
                                   (r["ex"], r["uid"], r["id"])).fetchone():
                        sys.stderr.write(f"[api] exch #{r['id']}: UID {r['uid']} already rewarded\n")
                        days = 0
                    if con.execute("UPDATE exch_claims SET granted_at=?, days=?, notified=1 "
                                   "WHERE id=? AND status='ok' AND granted_at=0", (t, days, r["id"])).rowcount != 1:
                        con.execute("ROLLBACK")
                        continue
                    # Человека нет (удалил данные) или это сервисный аккаунт —
                    # заявка закрывается без дней, иначе проход крутил бы её вечно.
                    if not days or not r["chat_id"] or not extend_premium(con, r["chat_id"], days):
                        con.execute("UPDATE exch_claims SET days=0 WHERE id=?", (r["id"],))
                        days = 0
                elif con.execute("UPDATE exch_claims SET notified=1 WHERE id=? AND status='no' AND notified=0",
                                 (r["id"],)).rowcount != 1:
                    con.execute("ROLLBACK")
                    continue
                con.execute("COMMIT")
            except sqlite3.Error:
                con.execute("ROLLBACK")
                raise
            if r["chat_id"] and (r["status"] == "no" or days):
                done.append((r["chat_id"], r["ex"], r["uid"], r["status"], days, r["lang"] or "en"))
    except sqlite3.Error as e:
        sys.stderr.write(f"[api] exch settle: {e}\n")
    finally:
        con.close()
    for c, ex, uid, st, d, lang in done:
        name = EXCH_NAMES.get(ex, ex)
        if st == "ok":
            boot_drop(c)
            track(c, "exch", ex)
            text = EXCH_OK_NOTE.get(lang, EXCH_OK_NOTE["en"]).replace("{name}", name).replace("{n}", str(d))
        else:
            text = EXCH_NO_NOTE.get(lang, EXCH_NO_NOTE["en"]).replace("{name}", name).replace("{uid}", uid) \
                .replace("{m}", EXCH_MIN_DEP.get(ex, ""))
        if notify:
            threading.Thread(target=tg_api, args=("sendMessage", {"chat_id": c, "text": text}), daemon=True).start()
    return len(done)


# Каналы партнёров: подписка на канал блогера за дни Премиума ----------------
#
# Взаимная реклама: блогер рекламирует приложение своей аудитории по своей
# ссылке t.me/<бот>?startapp=p_<канал> (кто пришёл — пишется в partner_refs),
# а мы в «Бонусах» даём дни за подписку на его канал. Каналы заводит владелец
# командой /partner в боте (partner_channels). Подписку проверяем
# по-настоящему — getChatMember, для этого бот должен быть админом канала.
# Дни — не сразу, а через PARTNER_WAIT_SEC, если человек всё ещё подписан:
# блогеру нужны живые подписчики, а не отписавшиеся сразу после награды.
# За все каналы партнёров вместе — не больше PARTNER_MAX_DAYS дней.
PARTNER_WAIT_SEC = 3 * 86400
PARTNER_RETRY_SEC = 6 * 3600
PARTNER_MAX_DAYS = 7
PARTNER_SCHEMA = """
CREATE TABLE IF NOT EXISTS partner_channels (
    handle TEXT PRIMARY KEY,
    title TEXT NOT NULL DEFAULT '',
    days INTEGER NOT NULL DEFAULT 2,
    active INTEGER NOT NULL DEFAULT 1,
    slug TEXT NOT NULL DEFAULT '',
    added_at INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS partner_claims (
    chat_id TEXT NOT NULL,
    handle TEXT NOT NULL,
    joined_at INTEGER NOT NULL,
    check_at INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'wait',
    done_at INTEGER NOT NULL DEFAULT 0,
    days INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (chat_id, handle)
);
CREATE INDEX IF NOT EXISTS idx_partner_claims_due ON partner_claims(status, check_at);
CREATE TABLE IF NOT EXISTS partner_refs (
    chat_id TEXT PRIMARY KEY,
    slug TEXT NOT NULL,
    at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_partner_refs_slug ON partner_refs(slug);
"""
PARTNER_OK_NOTE = {
    "en": "✅ You've stayed subscribed to {name} — +{n} d of Premium.",
    "ru": "✅ Вы остались подписаны на {name} — +{n} дн. Премиума.",
    "uk": "✅ Ви залишилися підписані на {name} — +{n} дн. Преміуму.",
    "es": "✅ Sigues suscrito a {name}: +{n} d de Premium.",
    "pt": "✅ Você continua inscrito em {name} — +{n} d de Premium.",
    "de": "✅ Du bist {name} treu geblieben — +{n} T Premium.",
    "fr": "✅ Vous êtes resté abonné à {name} — +{n} j de Premium.",
    "tr": "✅ {name} aboneliğinizi sürdürdünüz — +{n} gün Premium.",
    "pl": "✅ Nadal subskrybujesz {name} — +{n} dn. Premium.",
    "id": "✅ Anda tetap berlangganan {name} — +{n} hari Premium.",
    "vi": "✅ Bạn vẫn theo dõi {name} — +{n} ngày Premium.",
    "ja": "✅ {name}の購読が続いています — プレミアム+{n}日。",
    "ko": "✅ {name} 구독을 유지하셨네요 — 프리미엄 +{n}일.",
    "zh": "✅ 你一直关注着 {name}——高级版 +{n} 天。",
    "hi": "✅ आप {name} से जुड़े रहे — +{n} दिन Premium।",
    "ar": "✅ بقيت مشتركًا في {name} — +{n} يوم Premium.",
}
PARTNER_LEFT_NOTE = {
    "en": "You unsubscribed from {name}, so the bonus for it wasn't added.",
    "ru": "Вы отписались от {name}, поэтому бонус за подписку не начислен.",
    "uk": "Ви відписалися від {name}, тому бонус за підписку не нараховано.",
    "es": "Cancelaste la suscripción a {name}, así que no se añadió el bono.",
    "pt": "Você saiu de {name}, por isso o bônus não foi adicionado.",
    "de": "Du hast {name} entfolgt, daher wurde der Bonus nicht gutgeschrieben.",
    "fr": "Vous vous êtes désabonné de {name}, le bonus n'a donc pas été ajouté.",
    "tr": "{name} aboneliğinden çıktınız, bu yüzden bonus eklenmedi.",
    "pl": "Anulowałeś subskrypcję {name}, więc bonus nie został dodany.",
    "id": "Anda berhenti berlangganan {name}, jadi bonusnya tidak ditambahkan.",
    "vi": "Bạn đã bỏ theo dõi {name} nên phần thưởng không được cộng.",
    "ja": "{name}の購読を解除したため、ボーナスは付与されませんでした。",
    "ko": "{name} 구독을 취소하셔서 보너스가 지급되지 않았습니다.",
    "zh": "你已取消关注 {name}，因此奖励未发放。",
    "hi": "आपने {name} की सदस्यता छोड़ दी, इसलिए बोनस नहीं जुड़ा।",
    "ar": "ألغيت الاشتراك في {name}، لذلك لم تُضف المكافأة.",
}
_PARTNER_HANDLE_RE = re.compile(r"^@[A-Za-z0-9_]{4,32}$")


def tg_member(channel: str, chat: str) -> bool | None:
    """Подписан ли человек на канал. None — проверить нельзя (у бота нет прав
    в канале или Telegram недоступен)."""
    res = tg_api("getChatMember", {"chat_id": channel, "user_id": int(chat)}, timeout=8.0) \
        if chat.lstrip("-").isdigit() else None
    if not isinstance(res, dict):
        return None
    return res.get("status") in ("creator", "administrator", "member", "restricted")


def partner_state(con: sqlite3.Connection, chat: str) -> dict:
    """Действующие каналы партнёров и что по ним у человека."""
    out = {"partners": [], "pclaims": {}, "pMax": PARTNER_MAX_DAYS, "pGot": 0, "pWait": PARTNER_WAIT_SEC}
    try:
        out["partners"] = [{"handle": r["handle"], "title": r["title"] or r["handle"], "days": int(r["days"])}
                           for r in con.execute("SELECT handle, title, days FROM partner_channels "
                                                "WHERE active=1 ORDER BY added_at")]
        if chat:
            for r in con.execute("SELECT handle, status, check_at, days FROM partner_claims WHERE chat_id=?", (chat,)):
                out["pclaims"][r["handle"]] = {"status": r["status"], "checkAt": int(r["check_at"]),
                                               "days": int(r["days"] or 0)}
                if r["status"] == "ok":
                    out["pGot"] += int(r["days"] or 0)
    except sqlite3.OperationalError:
        pass  # таблиц ещё нет: каналов не заводили
    return out


def partner_join(chat: str, handle: str) -> dict:
    """Человек подписался на канал партнёра и нажал «Проверить»: подписка
    есть — ставим проверку через PARTNER_WAIT_SEC."""
    handle = (handle or "").strip().lower()
    if not _PARTNER_HANDLE_RE.match(handle):
        return {"ok": False, "error": "bad_kind"}
    con = open_db(DB, write=True)
    if not con:
        return {"ok": False, "error": "db"}
    try:
        con.executescript(PARTNER_SCHEMA)
        ch = con.execute("SELECT days FROM partner_channels WHERE handle=? AND active=1", (handle,)).fetchone()
        if not ch:
            return {"ok": False, "error": "bad_kind"}
        if con.execute("SELECT 1 FROM partner_claims WHERE chat_id=? AND handle=?", (chat, handle)).fetchone():
            return {"ok": False, "error": "already"}
        got = con.execute("SELECT COALESCE(SUM(days), 0) FROM partner_claims WHERE chat_id=? AND status='ok'",
                          (chat,)).fetchone()[0]
        if int(got or 0) >= PARTNER_MAX_DAYS:
            return {"ok": False, "error": "cap"}
    finally:
        con.close()
    # Сетевой запрос — без открытой базы.
    member = tg_member(handle, chat)
    if member is None:
        return {"ok": False, "error": "check"}
    if not member:
        return {"ok": False, "error": "not_member"}
    t = now()
    con = open_db(DB, write=True)
    if not con:
        return {"ok": False, "error": "db"}
    try:
        if con.execute("INSERT OR IGNORE INTO partner_claims(chat_id, handle, joined_at, check_at) VALUES(?,?,?,?)",
                       (chat, handle, t, t + PARTNER_WAIT_SEC)).rowcount != 1:
            return {"ok": False, "error": "already"}
        con.commit()
    except sqlite3.Error as e:
        sys.stderr.write(f"[api] partner {chat} {handle}: {e}\n")
        return {"ok": False, "error": "db"}
    finally:
        con.close()
    track(chat, "pjoin", handle[1:25])
    return {"ok": True, "status": "wait", "checkAt": t + PARTNER_WAIT_SEC}


def partner_settle(notify: bool = True) -> int:
    """Проверка через PARTNER_WAIT_SEC: подписан — дни (в пределах
    PARTNER_MAX_DAYS за все каналы), отписался — без дней. Проверить нельзя
    (бота убрали из админов, Telegram не ответил) — повтор через
    PARTNER_RETRY_SEC. Возвращает, сколько заявок закрыто."""
    con = open_db(DB, write=True)
    if not con:
        return 0
    try:
        rows = con.execute(
            "SELECT p.chat_id, p.handle, c.title, c.days, COALESCE(u.language, 'en') AS lang FROM partner_claims p "
            "JOIN partner_channels c ON c.handle = p.handle LEFT JOIN users u ON u.chat_id = p.chat_id "
            "WHERE p.status='wait' AND p.check_at<=? LIMIT 100", (now(),)).fetchall()
    except sqlite3.OperationalError:
        return 0  # таблиц ещё нет
    finally:
        con.close()
    done: list[tuple[str, str, str, int, str]] = []
    for r in rows:
        member = tg_member(r["handle"], r["chat_id"])
        con = open_db(DB, write=True)
        if not con:
            break
        try:
            t = now()
            if member is None:
                con.execute("UPDATE partner_claims SET check_at=? WHERE chat_id=? AND handle=? AND status='wait'",
                            (t + PARTNER_RETRY_SEC, r["chat_id"], r["handle"]))
                con.commit()
                continue
            con.isolation_level = None
            con.execute("BEGIN IMMEDIATE")
            try:
                days = 0
                if member:
                    got = con.execute("SELECT COALESCE(SUM(days), 0) FROM partner_claims "
                                      "WHERE chat_id=? AND status='ok'", (r["chat_id"],)).fetchone()[0]
                    days = max(0, min(int(r["days"]), PARTNER_MAX_DAYS - int(got or 0)))
                status = ("ok" if days else "cap") if member else "left"
                if con.execute("UPDATE partner_claims SET status=?, done_at=?, days=? "
                               "WHERE chat_id=? AND handle=? AND status='wait'",
                               (status, t, days, r["chat_id"], r["handle"])).rowcount != 1:
                    con.execute("ROLLBACK")
                    continue
                if days and not extend_premium(con, r["chat_id"], days):
                    con.execute("UPDATE partner_claims SET status='cap', days=0 WHERE chat_id=? AND handle=?",
                                (r["chat_id"], r["handle"]))
                    status, days = "cap", 0
                con.execute("COMMIT")
            except sqlite3.Error:
                con.execute("ROLLBACK")
                raise
            if status != "cap":
                done.append((r["chat_id"], r["title"] or r["handle"], status, days, r["lang"] or "en"))
        except sqlite3.Error as e:
            sys.stderr.write(f"[api] partner settle: {e}\n")
        finally:
            con.close()
    for c, name, st, d, lang in done:
        if st == "ok":
            boot_drop(c)
            track(c, "bonus", "partner")
            text = PARTNER_OK_NOTE.get(lang, PARTNER_OK_NOTE["en"]).replace("{name}", name).replace("{n}", str(d))
        else:
            text = PARTNER_LEFT_NOTE.get(lang, PARTNER_LEFT_NOTE["en"]).replace("{name}", name)
        if notify:
            threading.Thread(target=tg_api, args=("sendMessage", {"chat_id": c, "text": text}), daemon=True).start()
    return len(done)


def partner_ref(chat: str, start: str) -> None:
    """Новичок пришёл по ссылке блогера (p_<канал>): запомнить, от кого, —
    /partner в боте покажет, сколько пришло и сколько из них платит."""
    slug = start[2:].strip().lower() if start.startswith("p_") else ""
    if not re.fullmatch(r"[a-z0-9_]{4,32}", slug) or is_service(chat):
        return
    con = open_db(DB, write=True)
    if not con:
        return
    try:
        con.executescript(PARTNER_SCHEMA)
        if con.execute("SELECT 1 FROM partner_channels WHERE slug=?", (slug,)).fetchone():
            con.execute("INSERT OR IGNORE INTO partner_refs(chat_id, slug, at) VALUES(?,?,?)", (chat, slug, now()))
            con.commit()
    except sqlite3.Error as e:
        sys.stderr.write(f"[api] partner ref {chat}: {e}\n")
        return
    finally:
        con.close()
    track(chat, "pref", slug[:24])


REF_DAYS = 7
REF_MAX_30D = 10
REF_ACTIVE_DAYS = 3
REF_WAIT_SEC = 30 * 86400
REF_SCHEMA = """
CREATE TABLE IF NOT EXISTS ref_codes (
    chat_id TEXT PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS referrals (
    invitee TEXT PRIMARY KEY,
    inviter TEXT NOT NULL,
    at INTEGER NOT NULL,
    rewarded INTEGER NOT NULL DEFAULT 0,
    rewarded_at INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_referrals_inviter ON referrals(inviter, at);
"""


def ref_schema(con: sqlite3.Connection) -> None:
    """Таблицы приглашений и столбец rewarded_at у базы, заведённой раньше."""
    con.executescript(REF_SCHEMA)
    if "rewarded_at" not in cols(con, "referrals"):
        try:
            con.execute("ALTER TABLE referrals ADD COLUMN rewarded_at INTEGER NOT NULL DEFAULT 0")
            # Прежние награды — временем прихода друга: лимит за 30 дней
            # считается по ним так же, как раньше.
            con.execute("UPDATE referrals SET rewarded_at=at WHERE rewarded>0")
            con.commit()
        except sqlite3.OperationalError:
            pass
REF_LINK_BASE = os.environ.get("WHALE_REF_LINK", "").strip()
_ref_base_cache: list[str] = []

REF_NOTE = {
    "en": "🎁 Your friend has started using Wallet Tracker — +{n} days of Premium for you.",
    "ru": "🎁 Ваш друг начал пользоваться Wallet Tracker — вам +{n} дней Премиума.",
    "uk": "🎁 Ваш друг почав користуватися Wallet Tracker — вам +{n} днів Преміуму.",
    "es": "🎁 Tu amigo empezó a usar Wallet Tracker: +{n} días de Premium para ti.",
    "pt": "🎁 Seu amigo começou a usar o Wallet Tracker — +{n} dias de Premium para você.",
    "de": "🎁 Dein Freund nutzt jetzt Wallet Tracker — +{n} Tage Premium für dich.",
    "fr": "🎁 Votre ami a commencé à utiliser Wallet Tracker — +{n} jours de Premium pour vous.",
    "tr": "🎁 Arkadaşın Wallet Tracker'ı kullanmaya başladı — sana +{n} gün Premium.",
    "pl": "🎁 Twój znajomy zaczął korzystać z Wallet Tracker — +{n} dni Premium dla ciebie.",
    "id": "🎁 Teman Anda mulai memakai Wallet Tracker — +{n} hari Premium untuk Anda.",
    "vi": "🎁 Bạn của bạn đã bắt đầu dùng Wallet Tracker — bạn được +{n} ngày Premium.",
    "ja": "🎁 友だちが Wallet Tracker を使い始めました — プレミアム+{n}日。",
    "ko": "🎁 친구가 Wallet Tracker를 쓰기 시작했습니다 — 프리미엄 +{n}일.",
    "zh": "🎁 你的朋友开始使用 Wallet Tracker 了——你获得 +{n} 天高级版。",
    "hi": "🎁 आपके दोस्त ने Wallet Tracker इस्तेमाल करना शुरू किया — आपको +{n} दिन प्रीमियम।",
    "ar": "🎁 بدأ صديقك باستخدام Wallet Tracker — لك +{n} أيام من بريميوم.",
}


def extend_premium(con: sqlite3.Connection, chat: str, days: int) -> bool:
    """Прибавить дни премиума — к действующему сроку, а не вместо него.
    Тот же расчёт, что grantPremiumDays в premium.cpp. Без своей транзакции:
    её ведёт вызывающий. Сервисному аккаунту дней не прибавляет: он держит
    базу кошельков, а не подписку."""
    if is_service(chat):
        return False
    ucols = cols(con, "users")
    if not {"is_premium", "premium_expire"} <= ucols:
        return False
    t = now()
    row = con.execute("SELECT is_premium, premium_expire" + (", premium_start" if "premium_start" in ucols else "")
                      + " FROM users WHERE chat_id=?", (chat,)).fetchone()
    if not row:
        return False
    expire = int(row["premium_expire"] or 0)
    active = bool(row["is_premium"]) and expire > t
    new_expire = (expire if active else t) + days * 86400
    if "premium_start" in ucols:
        start = int(row["premium_start"] or 0)
        con.execute("UPDATE users SET is_premium=1, premium_start=?, premium_expire=? WHERE chat_id=?",
                    (start if active and start > 0 else t, new_expire, chat))
    else:
        con.execute("UPDATE users SET is_premium=1, premium_expire=? WHERE chat_id=?", (new_expire, chat))
    return True


def ref_link_base() -> str:
    """Начало ссылки-приглашения. По умолчанию — главное мини-приложение бота
    (t.me/<бот>?startapp=); имя бота спрашиваем у Telegram один раз."""
    if REF_LINK_BASE:
        return REF_LINK_BASE
    if not _ref_base_cache:
        me = tg_api("getMe", {})
        name = me.get("username") if isinstance(me, dict) else ""
        if not name:
            return ""
        _ref_base_cache.append(f"https://t.me/{name}?startapp=")
    return _ref_base_cache[0]


def app_link() -> str:
    """Ссылка на мини-приложение бота: t.me/<бот>?startapp."""
    return ref_link_base().rstrip("=")


def ref_info(chat: str) -> dict:
    """Ссылка человека и сколько он уже пригласил."""
    if not chat:
        return {"ok": False, "error": "unauthorized"}
    con = open_db(DB, write=True)
    if not con:
        return {"ok": False, "error": "db"}
    try:
        ref_schema(con)
        row = con.execute("SELECT code FROM ref_codes WHERE chat_id=?", (chat,)).fetchone()
        code = row["code"] if row else ""
        while not code:
            cand = "".join(secrets.choice("23456789abcdefghjkmnpqrstuvwxyz") for _ in range(8))
            if con.execute("INSERT OR IGNORE INTO ref_codes(chat_id, code, at) VALUES(?,?,?)",
                           (chat, cand, now())).rowcount == 1:
                code = cand
        con.commit()
        r = con.execute("SELECT COUNT(*) n, COALESCE(SUM(CASE WHEN rewarded>0 THEN rewarded ELSE 0 END), 0) d, "
                        "COALESCE(SUM(rewarded=0 AND at>?), 0) w FROM referrals WHERE inviter=?",
                        (now() - REF_WAIT_SEC, chat)).fetchone()
        base = ref_link_base()
        # waiting — друзья, которые пришли, но ещё не начали пользоваться:
        # дни за них придут позже (ref_settle).
        return {"ok": True, "code": code, "link": base + "ref_" + code if base else "",
                "invited": int(r["n"] or 0), "days": int(r["d"] or 0), "waiting": int(r["w"] or 0),
                "bonus": REF_DAYS, "activeDays": REF_ACTIVE_DAYS}
    except sqlite3.Error as e:
        sys.stderr.write(f"[api] ref {chat}: {e}\n")
        return {"ok": False, "error": "db"}
    finally:
        con.close()


def apply_referral(invitee: str, start: str) -> int:
    """Новичок пришёл по ссылке: +REF_DAYS ему сразу. Пригласившему — позже,
    когда новичок начнёт пользоваться (ref_settle). Возвращает, сколько дней
    добавлено новичку (0 — ссылки не было или она не годится). Зовётся только
    сразу после выдачи пробы — то есть ровно один раз в жизни аккаунта."""
    if not start.startswith("ref_") or is_service(invitee):
        return 0
    code = start[4:].strip().lower()
    con = open_db(DB, write=True)
    if not con:
        return 0
    try:
        ref_schema(con)
        row = con.execute("SELECT chat_id FROM ref_codes WHERE code=?", (code,)).fetchone()
        inviter = row["chat_id"] if row else ""
        if not inviter or inviter == invitee:
            return 0
        con.isolation_level = None
        con.execute("BEGIN IMMEDIATE")
        try:
            if con.execute("INSERT OR IGNORE INTO referrals(invitee, inviter, at) VALUES(?,?,?)",
                           (invitee, inviter, now())).rowcount != 1:
                con.execute("ROLLBACK")
                return 0
            extend_premium(con, invitee, REF_DAYS)
            con.execute("COMMIT")
        except sqlite3.Error:
            con.execute("ROLLBACK")
            raise
    except sqlite3.Error as e:
        sys.stderr.write(f"[api] referral {invitee}: {e}\n")
        return 0
    finally:
        con.close()
    track(invitee, "ref")
    return REF_DAYS


def ref_settle() -> int:
    """Наградить пригласивших за друзей, которые начали пользоваться: добавили
    кошелёк и открывали приложение в REF_ACTIVE_DAYS разных дней, не позже
    REF_WAIT_SEC после прихода. Лимит — REF_MAX_30D наград за 30 дней; кто
    упёрся в лимит, получит награду, когда окно освободится (пока друг не
    вышел за REF_WAIT_SEC). Возвращает, сколько наград выдано."""
    con = open_db(DB, write=True)
    if not con:
        return 0
    done: list[tuple[str, str]] = []
    try:
        ref_schema(con)
        if not (table_exists(con, "funnel_events") and table_exists(con, "user_whales")):
            return 0
        t = now()
        rows = con.execute(
            "SELECT r.invitee, r.inviter FROM referrals r "
            "WHERE r.rewarded=0 AND r.at>? "
            "AND EXISTS (SELECT 1 FROM user_whales w WHERE w.user_id=r.invitee) "
            "AND (SELECT COUNT(DISTINCT f.day) FROM funnel_events f "
            "     WHERE f.chat_id=r.invitee AND f.ev='open') >= ? "
            "ORDER BY r.at", (t - REF_WAIT_SEC, REF_ACTIVE_DAYS)).fetchall()
        ip_prune(con)
        for r in rows:
            invitee, inviter = r["invitee"], r["inviter"]
            # Похоже на аккаунт с того же телефона — награды не будет
            # (rewarded=-1: больше не проверяем и в «ждут» не считаем).
            if ref_suspicious(con, inviter, invitee):
                con.execute("UPDATE referrals SET rewarded=-1, rewarded_at=? WHERE invitee=? AND rewarded=0",
                            (t, invitee))
                con.commit()
                sys.stderr.write(f"[api] ref: отказ {inviter} за {invitee} — общий IP\n")
                track(inviter, "abuse", "ref_ip")
                continue
            con.isolation_level = None
            con.execute("BEGIN IMMEDIATE")
            try:
                recent = con.execute("SELECT COUNT(*) FROM referrals WHERE inviter=? AND rewarded>0 "
                                     "AND rewarded_at>?", (inviter, t - 30 * 86400)).fetchone()[0]
                if recent < REF_MAX_30D and extend_premium(con, inviter, REF_DAYS):
                    con.execute("UPDATE referrals SET rewarded=?, rewarded_at=? WHERE invitee=? AND rewarded=0",
                                (REF_DAYS, t, invitee))
                    done.append((inviter, invitee))
                con.execute("COMMIT")
            except sqlite3.Error:
                con.execute("ROLLBACK")
                raise
        langs = {}
        for inviter, _ in done:
            row = con.execute("SELECT language FROM users WHERE chat_id=?", (inviter,)).fetchone()
            langs[inviter] = (row["language"] if row else "en") or "en"
    except sqlite3.Error as e:
        sys.stderr.write(f"[api] ref settle: {e}\n")
        return 0
    finally:
        con.close()
    for inviter, _ in done:
        boot_drop(inviter)
        tg_api("sendMessage", {"chat_id": inviter,
                               "text": REF_NOTE.get(langs.get(inviter, "en"), REF_NOTE["en"]).replace("{n}", str(REF_DAYS))})
    return len(done)


# --- Оплата премиума из приложения ------------------------------------------
#
# Своей выдачи подписки здесь нет намеренно: она уже написана в premium.cpp и
# должна остаться в одном месте. Бот проверяет оплату, продлевает срок и
# пишет платёж в историю — что для звёзд, что для USD₮.
#
# Звёзды: счёт создаёт этот API (createInvoiceLink), подтверждение Telegram
# шлёт боту — он и выдаёт подписку, как при покупке из чата.
#
# USD₮: счёт кладётся в таблицу ton_invoices бота с пометкой kind='usdt', а
# приход денег видит его же опрос (pollUsdtPayments) и выдаёт подписку.


def tg_api(method: str, data: dict, timeout: float = 15.0):
    """Вызов Bot API. Ошибка сети или отказ Telegram — это None."""
    if not BOT_TOKEN:
        return None
    body = json.dumps(data).encode()
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{BOT_TOKEN}/{method}",
        data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            out = json.loads(r.read().decode())
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError, OSError) as e:
        sys.stderr.write(f"[api] {method}: {e}\n")
        return None
    if not isinstance(out, dict) or not out.get("ok"):
        sys.stderr.write(f"[api] {method}: {str(out)[:200]}\n")
        return None
    return out.get("result")


def usdt_ready(con: sqlite3.Connection | None) -> bool:
    """Готов ли бот принимать USD₮.

    Признак — столбец kind в его таблице счетов: он появляется вместе с
    опросом переводов USD₮. Пока бот старый, кнопку показывать нельзя: счёт
    выставился бы, деньги ушли, а подписку выдать было бы некому.
    """
    if not TON_WALLET or not con or not table_exists(con, "ton_invoices"):
        return False
    return "kind" in cols(con, "ton_invoices")


def pay_memo() -> str:
    """Памятка к переводу. Буквы без похожих друг на друга: человек иногда
    перебивает её руками, и «0» с «O» в этот момент стоят денег."""
    abc = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
    return "WT-" + "".join(secrets.choice(abc) for _ in range(5))


# Названия счёта на языке человека. Их всего два, и тащить ради них весь
# словарь приложения незачем — но и по-английски человеку, который выбрал
# русский, счёт показывать не дело.
PAY_TEXT = {
    "title": {
        "en": "Wallet Tracker Premium", "ru": "Wallet Tracker Премиум",
        "uk": "Wallet Tracker Преміум", "es": "Wallet Tracker Premium",
        "pt": "Wallet Tracker Premium", "de": "Wallet Tracker Premium",
        "fr": "Wallet Tracker Premium", "tr": "Wallet Tracker Premium",
        "pl": "Wallet Tracker Premium", "id": "Wallet Tracker Premium",
        "vi": "Wallet Tracker Premium", "ja": "Wallet Tracker プレミアム",
        "ko": "Wallet Tracker 프리미엄", "zh": "Wallet Tracker 高级版",
        "hi": "Wallet Tracker प्रीमियम", "ar": "Wallet Tracker بريميوم",
    },
    "desc": {
        "en": "{n} days: 50 wallets, Hyperliquid futures, full Top-100",
        "ru": "{n} дней: 50 кошельков, фьючерсы Hyperliquid, полный Топ-100",
        "uk": "{n} днів: 50 гаманців, ф’ючерси Hyperliquid, повний Топ-100",
        "es": "{n} días: 50 carteras, futuros de Hyperliquid, Top-100 completo",
        "pt": "{n} dias: 50 carteiras, futuros da Hyperliquid, Top-100 completo",
        "de": "{n} Tage: 50 Wallets, Hyperliquid-Futures, komplette Top-100",
        "fr": "{n} jours : 50 portefeuilles, futures Hyperliquid, Top-100 complet",
        "tr": "{n} gün: 50 cüzdan, Hyperliquid vadeli işlemler, tam Top-100",
        "pl": "{n} dni: 50 portfeli, kontrakty Hyperliquid, pełny Top-100",
        "id": "{n} hari: 50 dompet, futures Hyperliquid, Top-100 penuh",
        "vi": "{n} ngày: 50 ví, futures Hyperliquid, Top-100 đầy đủ",
        "ja": "{n}日間：ウォレット50個、Hyperliquid先物、トップ100すべて",
        "ko": "{n}일: 지갑 50개, Hyperliquid 선물, 전체 Top-100",
        "zh": "{n} 天：50 个钱包、Hyperliquid 合约、完整前 100",
        "hi": "{n} दिन: 50 वॉलेट, Hyperliquid फ्यूचर्स, पूरा टॉप-100",
        "ar": "{n} يومًا: 50 محفظة، عقود Hyperliquid، أفضل 100 كاملة",
    },
}


def t_pay(lang: str, key: str, days: int = PREMIUM_DAYS) -> str:
    box = PAY_TEXT[key]
    return box.get((lang or "en").lower(), box["en"]).replace("{n}", str(days))


def intro_until(con: sqlite3.Connection | None, chat: str) -> int:
    """До какого времени человеку доступна вводная цена; 0 — недоступна.

    Только тем, у кого кончилась пробная неделя и кто ещё ни разу не платил:
    48 часов с конца премиума. Это не скидка всем, а повод решиться у тех, кто
    неделю пользовался и видит, что потерял.

    Конец — настоящий, users.premium_expire, а не «выдача + 7 дней»: у
    пришедшего по приглашению проба длится две недели, пригласившему каждый
    друг добавляет по неделе. Считая от выдачи, окно скидки закрывалось ещё
    до конца пробы, а бот в конце пробы обещал скидку, которой на экране уже
    не было."""
    if not con or not chat or is_service(chat) or not table_exists(con, "trial_granted"):
        return 0
    try:
        row = con.execute("SELECT granted_at FROM trial_granted WHERE chat_id=?", (chat,)).fetchone()
        if not row:
            return 0
        end = int(row["granted_at"] or 0) + TRIAL_DAYS * 86400
        if "premium_expire" in cols(con, "users"):
            exp = con.execute("SELECT premium_expire FROM users WHERE chat_id=?", (chat,)).fetchone()
            if exp and int(exp["premium_expire"] or 0) > end:
                end = int(exp["premium_expire"])
        t = now()
        if not (end <= t < end + INTRO_WINDOW_SEC) or is_premium(con, chat):
            return 0
        if table_exists(con, "premium_payments") and con.execute(
                "SELECT 1 FROM premium_payments WHERE chat_id=? LIMIT 1", (chat,)).fetchone():
            return 0
        if table_exists(con, "ton_invoices") and con.execute(
                "SELECT 1 FROM ton_invoices WHERE chat_id=? AND status='paid' LIMIT 1", (chat,)).fetchone():
            return 0
        return end + INTRO_WINDOW_SEC
    except sqlite3.Error as e:
        sys.stderr.write(f"[api] intro {chat}: {e}\n")
        return 0


def pay_stars(chat: str, lang: str, plan: str = "m") -> dict:
    """Ссылка на счёт в звёздах.

    Полезная нагрузка и сумма — ровно те, что ждёт бот: он проверяет их у
    себя и с чужим счётом подписку не выдаст. Счёт всегда разовый: звёзды
    сами не списываются, продлевает человек.
    """
    p = STAR_PLANS.get(plan)
    if not p:
        return {"ok": False, "error": "bad_plan"}
    payload = p["payload"]
    if plan == "intro":
        con = open_db(DB)
        try:
            until = intro_until(con, chat)
        finally:
            if con:
                con.close()
        if not until:
            return {"ok": False, "error": "intro_gone"}
        # Ссылку на счёт Telegram не гасит: её можно сохранить или переслать.
        # Покупатель и срок в нагрузке — бот сверит их перед оплатой
        # (introBinding в premium.cpp), и скидка достанется только своему.
        payload = f"{payload}:{chat}:{until}"
    req = {
        "title": t_pay(lang, "title"),
        "description": t_pay(lang, "desc", p["days"]),
        "payload": payload,
        # Для звёзд поставщик не нужен, и поле обязано быть пустым.
        "provider_token": "",
        "currency": "XTR",
        "prices": [{"label": t_pay(lang, "title"), "amount": p["stars"]}],
    }
    link = tg_api("createInvoiceLink", req)
    if not isinstance(link, str) or not link:
        return {"ok": False, "error": "invoice_failed"}
    return {"ok": True, "link": link, "stars": p["stars"], "days": p["days"], "plan": plan}


def pay_usdt(chat: str, plan: str = "m") -> dict:
    """Счёт на USD₮: памятка, сумма и кошелёк.

    Строка кладётся в таблицу счетов бота — ту же, что он завёл для TON, с
    пометкой вида. Проверять оплату и выдавать подписку будет он.

    Пока счёт жив, повторный запрос отдаёт тот же: два счёта на одного
    человека означали бы, что один перевод закрывает не тот из них.
    """
    p = USDT_PLANS.get(plan)
    if not p:
        return {"ok": False, "error": "bad_plan"}
    con = open_db(DB, write=True)
    if not con:
        return {"ok": False, "error": "db_missing"}
    try:
        if not usdt_ready(con):
            return {"ok": False, "error": "ton_off"}
        # Срок счёта: месяц или год. Колонку заводит и бот (premium.cpp) —
        # кто обновился первым, тот и добавил.
        if "days" not in cols(con, "ton_invoices"):
            try:
                con.execute("ALTER TABLE ton_invoices ADD COLUMN days INTEGER NOT NULL DEFAULT 30")
            except sqlite3.OperationalError:
                pass
        units = int(round(p["usdt"] * (10 ** USDT_DECIMALS)))
        # Живой счёт того же тарифа отдаётся снова: два счёта на одного
        # человека значили бы, что один перевод закрывает не тот из них.
        row = con.execute(
            "SELECT memo, nano_amount, created_at FROM ton_invoices "
            "WHERE chat_id=? AND status='active' AND kind='usdt' AND created_at>? AND days=? "
            "ORDER BY created_at DESC LIMIT 1",
            (chat, now() - PAY_TTL, p["days"])).fetchone()
        if row:
            memo, units, made = row["memo"], int(row["nano_amount"]), int(row["created_at"])
        else:
            memo, made = pay_memo(), now()
            con.execute(
                "INSERT INTO ton_invoices(memo, chat_id, nano_amount, status, created_at, kind, days) "
                "VALUES(?,?,?,'active',?,'usdt',?)", (memo, chat, units, made, p["days"]))
            con.commit()
    except sqlite3.Error as e:
        sys.stderr.write(f"[api] счёт USD₮: {e}\n")
        return {"ok": False, "error": "db_error"}
    finally:
        con.close()
    return {
        "ok": True,
        "memo": memo,
        "units": units,
        "amount": units / (10 ** USDT_DECIMALS),
        "wallet": TON_WALLET,
        "jetton": USDT_MASTER_UI,
        "decimals": USDT_DECIMALS,
        "until": made + PAY_TTL,
        "days": p["days"],
    }


def pay_jetton(owner: str) -> dict:
    """Адрес кошелька USD₮ у плательщика.

    Перевод жетона отправляется не получателю, а собственному жетонному
    кошельку отправителя — он и рассылает дальше. Адрес считает сеть, и
    спрашиваем её мы, а не приложение: ходить наружу из браузера незачем.
    """
    own = (owner or "").strip()
    # Кошелёк отдаёт сырой вид (`0:…`), сервер — человеческий: годятся оба.
    if not (re.fullmatch(r"[A-Za-z0-9_-]{48}", own) or re.fullmatch(r"-?\d+:[0-9a-fA-F]{64}", own)):
        return {"ok": False, "error": "bad_owner"}
    url = (f"{TONCENTER}jetton/wallets?owner_address={urllib.parse.quote(own)}"
           f"&jetton_address={USDT_MASTER_UI}&limit=1")
    if TONCENTER_KEY:
        url += f"&api_key={TONCENTER_KEY}"
    data = get_json(url, timeout=20.0)
    rows = (data or {}).get("jetton_wallets")
    if not isinstance(rows, list) or not rows:
        # Кошелька USD₮ нет — значит этих денег у человека тоже нет.
        return {"ok": False, "error": "no_usdt"}
    book = (data or {}).get("address_book") or {}
    raw = str(rows[0].get("address") or "")
    nice = (book.get(raw) or {}).get("user_friendly") or raw
    return {"ok": True, "address": nice}


def pay_check(chat: str) -> dict:
    """Что со счётом и с подпиской.

    Оплату находит бот своим опросом раз в двадцать секунд — здесь только
    смотрим, что он уже записал.
    """
    con = open_db(DB)
    if not con:
        return {"ok": False, "error": "db_missing"}
    try:
        status, until = "none", 0
        if table_exists(con, "ton_invoices") and "kind" in cols(con, "ton_invoices"):
            row = con.execute(
                "SELECT status, created_at FROM ton_invoices "
                "WHERE chat_id=? AND kind='usdt' ORDER BY created_at DESC LIMIT 1",
                (chat,)).fetchone()
            if row:
                status = row["status"]
                until = int(row["created_at"]) + PAY_TTL
                if status == "active" and until < now():
                    status = "expired"
        prem = is_premium(con, chat)
        row = con.execute(
            "SELECT premium_expire FROM users WHERE chat_id=?", (chat,)).fetchone() if prem else None
        return {
            "ok": True,
            "status": status,
            "plan": "premium" if prem else "free",
            "premUntil": int(row["premium_expire"]) * 1000 if row else 0,
            "until": until,
        }
    except sqlite3.Error as e:
        sys.stderr.write(f"[api] pay_check: {e}\n")
        return {"ok": False, "error": "db_error"}
    finally:
        con.close()


FUND_FETCH = {
    "bingx": fund_bingx,
    "bitget": fund_bitget,
    "mexc": fund_mexc,
    "kucoin": fund_kucoin,
    "aster": fund_aster,
    "binance": fund_binance,
    "bybit": fund_bybit,
    "okx": fund_okx,
    "gate": fund_gate,
    "kraken": fund_kraken,
    "coinbase": fund_coinbase,
    "htx": fund_htx,
    "deribit": fund_deribit,
    "dydx": fund_dydx,
    "lighter": fund_lighter,
    "paradex": fund_paradex,
    "woo": fund_woo,
    "backpack": fund_backpack,
    "orderly": fund_orderly,
    "delta": fund_delta,
}


def fund_venue(ex: str, hl: sqlite3.Connection | None) -> list:
    """Строки одной биржи. Hyperliquid — из своей базы, прочие — из кэша."""
    if ex == "hl":
        return fund_hl(hl)
    with _fund_lock:
        hit = _FUND.get(ex)
    return hit[1] if hit else []


# Полные доски по биржам, из которых нарезаются страницы. Подменяются
# целиком, как и столбцы ротации: читающий поток видит либо прошлый набор,
# либо новый, но не половину нового.
_FUND_ALL: dict[str, list] = {}


def load_funding(hl: sqlite3.Connection | None) -> dict:
    """Первые страницы досок по биржам. Полные лежат в _FUND_ALL.

    Общей доски «со всех бирж» больше нет: одна и та же монета стояла в ней
    несколько раз — по строке на биржу, — и список превращался в перечень
    повторов, где биржа была единственным различием. Вопрос «где сейчас
    платят» — это вопрос про конкретную биржу, ей и отвечаем.

    Перекосы отдаём все, а не первые сорок: на крупной бирже их под тысячу, и
    обрывать список там, где кончается витрина, значит прятать половину.
    Возить их все каждому запуску незачем — остальные страницы достаются по
    запросу, как страницы ротации.
    """
    global _FUND_ALL
    out: dict[str, list] = {}
    full: dict[str, list] = {}
    for ex in FUND_VENUES:
        rows = fund_venue(ex, hl)
        if not rows:
            continue
        rows.sort(key=lambda r: -abs(r["day"]))
        full[ex] = rows
        out[ex] = rows[:FUND_PAGE]
    _FUND_ALL = full
    return out


def fund_counts() -> dict:
    """Сколько перекосов на каждой бирже: по ним рисуются страницы."""
    return {ex: len(rows) for ex, rows in _FUND_ALL.items()}


# Окна ротации — те же пять, что у потока: раздел отвечает на тот же вопрос
# «за какой срок», и два разных набора окон в соседних разделах человек
# читал бы как разные сроки под одинаковыми подписями.
ROT_WINDOWS = FLOW_WINDOWS
# Монет в каждом столбце общей выгрузки — ровно одна страница. Пятёрки
# хватало на витрину, но не на ответ: за месяц монет, из которых выходят,
# сотни. Возить их все каждому запуску незачем — остальные страницы
# достаются по запросу, как страницы потока.
ROT_COINS = 15
# Сколько монет держим для листания. Дальше идут монеты на сотню-другую
# долларов: это уже не ротация, а пыль, и листать до неё никто не станет.
ROT_KEEP = 400

# Полные столбцы окна, из которых нарезаются страницы. Пересобираются вместе
# с общим кэшем и подменяются целиком: читающий поток видит либо прошлый
# набор, либо новый, но не половину нового.
_ROT_ALL: dict[str, dict[str, list]] = {}


def empty_rot() -> dict:
    return {k: None for k in ROT_WINDOWS}


def rot_page(rows: list, offset: int, limit: int) -> list[dict]:
    """Страница столбца: (тикер, сумма, адрес) — в то, что понимает приложение.
    Адрес — самый крупный контракт под этим тикером: по нему ищется логотип и
    открывается монета; по одному тикеру картинку токена BSC не найти."""
    out = []
    for row in rows[max(0, offset):max(0, offset) + limit]:
        s, u = row[0], row[1]
        a = row[2] if len(row) > 2 else ""
        out.append({"sym": s, "usd": u, "token": a, "icon": coin_icon(s, a)})
    return out


def load_rot(cur: sqlite3.Connection) -> dict:
    """Переходы денег из монеты в монету по всем окнам за один обход базы.

    Пара считается так: кошелёк что-то продал, а следующей покупкой взял
    другую монету — значит, деньги переложили. В окно пара попадает, только
    если в него попали обе половины; продажа трёхдневной давности ничего не
    говорит о том, что происходило за последний час.

    Окна раньше считались отдельными запросами — сутки и неделя. Пять
    отдельных запросов стоили бы пяти сортировок сотен тысяч строк, а нужен
    ровно один: строки идут по кошельку и времени, и каждая найденная пара
    сразу раскладывается по всем окнам, куда она попадает. Обходится это
    одним сравнением на окно, а самый длинный запрос — тот же, что и был.

    Отдаётся не список пар, а свод по монетам: из каких деньги уходили и в
    какие приходили, со своими суммами. Пары нужны, чтобы это посчитать, но
    показывать их отдельным списком незачем — он говорит то же самое, только
    дробно: одна и та же монета расходится по нему десятком строк, и
    насколько из неё вышли всего, по списку не сложить.

    Суммы столбцов считаются по всем парам окна, а не по тем, что доехали до
    приложения: там лежат только верхние монеты, и сложить их значило бы
    выдать часть за целое.
    """
    global _ROT_ALL
    out = empty_rot()
    # Новый набор собирается отдельно и подменяет прежний одним присваиванием
    # в самом конце: до тех пор страницы листаются по прошлому.
    page: dict[str, dict[str, list]] = {}
    if not table_exists(cur, "trades"):
        return out
    ign = table_exists(cur, "ignored_wallets")
    ban = (
        "AND NOT EXISTS (SELECT 1 FROM ignored_wallets iw "
        "WHERE iw.wallet = t.wallet AND iw.permanent = 1) "
        if ign
        else ""
    )
    stamp = now()
    # От самого длинного окна к короткому: длинное включает в себя все
    # остальные, поэтому обходим строки один раз.
    cuts = sorted(((k, stamp - sec) for k, sec in ROT_WINDOWS.items()), key=lambda x: x[1])
    agg: dict[str, dict[tuple[str, str], list]] = {k: {} for k in ROT_WINDOWS}
    # Тикер из общего справочника, а не отдельным запросом на строку: за
    # неделю строк сотни тысяч, и поход в базу на каждую превращал сбор
    # ротации в десять секунд на каждой перестройке кэша.
    syms = symbol_map(cur)
    last_sell: dict[str, tuple[str, int]] = {}
    # Сколько прошло через каждый контракт тикера — чтобы назвать главный.
    sym_addr: dict[str, dict[str, float]] = {}
    # Курсор читаем на ходу, без fetchall: за месяц это полмиллиона строк, и
    # держать их все в памяти незачем — каждая нужна ровно один раз.
    #
    # Порядок — по времени, а не «кошелёк, время»: последняя продажа хранится
    # на каждый кошелёк отдельно, и общего хода времени для этого хватает.
    # Зато это просмотр отрезка индекса по времени без сортировки выборки —
    # с сортировкой месяц сделок разбирался дольше, чем сборке кэша отведено
    # всего, и ротация на проде не доживала до ответа.
    rows = cur.execute(
        "SELECT t.wallet, t.token, t.is_buy, t.usd_nanos, t.timestamp FROM trades t "
        f"WHERE t.timestamp >= ? AND t.usd_nanos > 0 AND t.usd_nanos <= ? {ban} "
        "ORDER BY t.timestamp, t.id",
        (cuts[0][1], MAX_SPOT_USD_NANOS),
    )
    for r in rows:
        w = (r["wallet"] or "").lower()
        addr = (r["token"] or "").lower()
        tok = syms.get(addr)
        if not tok:
            continue
        per = sym_addr.setdefault(tok, {})
        per[addr] = per.get(addr, 0.0) + usd(r["usd_nanos"])
        if r["is_buy"]:
            prev = last_sell.get(w)
            if prev and prev[0] != tok:
                src, sold_at = prev
                val = usd(r["usd_nanos"])
                # Строки кошелька идут по времени, поэтому покупка не раньше
                # своей продажи: хватает проверить попадание продажи.
                for key, cut in cuts:
                    if sold_at < cut:
                        continue
                    slot = agg[key].setdefault((src, tok), [0.0, set()])
                    slot[0] += val
                    slot[1].add(w)
        else:
            last_sell[w] = (tok, r["timestamp"])

    for key in ROT_WINDOWS:
        a = agg[key]
        src_sum: dict[str, float] = {}
        dst_sum: dict[str, float] = {}
        seen: set[str] = set()
        total = 0.0
        pairs = 0
        for (s, d), v in a.items():
            if v[0] <= 0:
                continue
            pairs += 1
            total += v[0]
            src_sum[s] = src_sum.get(s, 0.0) + v[0]
            dst_sum[d] = dst_sum.get(d, 0.0) + v[0]
            seen |= v[1]
        def keep(m: dict[str, float]) -> list[tuple[str, float, str]]:
            top = sorted(m.items(), key=lambda kv: -kv[1])[:ROT_KEEP]
            return [(k, v, max((sym_addr.get(k) or {"": 0}).items(), key=lambda kv: kv[1])[0])
                    for k, v in top]

        full_src, full_dst = keep(src_sum), keep(dst_sum)
        page[key] = {"src": full_src, "dst": full_dst}
        out[key] = {
            "usd": total,
            "pairs": pairs,
            "w": len(seen),
            "src": rot_page(full_src, 0, ROT_COINS),
            "dst": rot_page(full_dst, 0, ROT_COINS),
            # Сколько монет в столбце. Это число — и подпись в заголовке, и
            # число страниц: сколько написано, столько и можно пролистать.
            # Поэтому считается по тому, что оставлено для листания, а не по
            # всем найденным: обещать монету, до которой не долистать, хуже,
            # чем не назвать хвост, в котором лежат сотни долларов.
            "msrc": len(full_src),
            "mdst": len(full_dst),
        }
    _ROT_ALL = page
    return out


# Ротация считается своим потоком, как ставки бирж, а не внутри сборки кэша.
#
# Внутри сборки она стояла почти последней, с бюджетом в двадцать пять секунд
# на всё, и на проде до неё не доходила очередь: каждая сборка начиналась с
# пустой ротации и такой же её отдавала — «за это окно данных пока нет» во
# всех пяти окнах. Здесь её ничто не торопит, а сборка берёт готовое.
ROT_TTL = 180.0
_ROT_SUM: dict = {}
_rot_lock = threading.Lock()


def rot_latest() -> dict:
    """Последний посчитанный свод; до первого круга — пустые окна."""
    with _rot_lock:
        return _ROT_SUM or empty_rot()


def rot_refresh_once() -> float:
    """Один пересчёт; сколько он занял. Неудача оставляет прошлый свод."""
    global _ROT_SUM
    t0 = time.monotonic()
    cur = open_db(DB)
    if not cur:
        return 0.0
    try:
        data = load_rot(cur)
        if any(data.values()):
            with _rot_lock:
                _ROT_SUM = data
        took = time.monotonic() - t0
        sys.stderr.write(f"[api] ротация: {took:.1f}с, пар за сутки "
                         f"{(data.get('24') or {}).get('pairs', 0)}\n")
        return took
    except Exception as e:
        sys.stderr.write(f"[api] ротация: {e}\n")
        return time.monotonic() - t0
    finally:
        try:
            cur.close()
        except Exception:
            pass


def rot_refresher() -> None:
    while True:
        took = rot_refresh_once()
        # Долгий пересчёт — реже: база не должна быть занята им постоянно.
        time.sleep(max(ROT_TTL, took * 4))


def load_coins(cur: sqlite3.Connection, flow: dict, wallets: list) -> dict:
    coins = {}
    flow24 = {(r.get("sym") or ""): r for r in ((flow.get("24") or {}).get("rows") or []) if r.get("sym")}
    rows = []
    for k in ("24", "6", "1", "168", "720"):
        rows.extend((flow.get(k) or {}).get("rows") or [])
    who_by: dict[str, list] = {}
    extra_sym = []
    entry_w: dict[str, list[tuple[float, float]]] = {}
    for w in wallets or []:
        for p in w.get("pos") or []:
            sym = p.get("sym") or ""
            if not sym:
                continue
            who_by.setdefault(sym, []).append({"w": w.get("name") or "", "v": p.get("size") or 0, "t": "сейчас"})
            extra_sym.append({"sym": sym, "net": 0, "buy": 0, "sell": 0, "w": 0, "token": "", "c24": 0, "sp": []})
            try:
                ent = float(p.get("entry") or 0)
                sz = abs(float(p.get("size") or 0))
            except (TypeError, ValueError):
                continue
            if ent > 0 and sz > 0:
                entry_w.setdefault(sym, []).append((ent, sz))
    seen = set()
    need_http: list[str] = []
    ordered = rows + extra_sym
    for r in ordered:
        sym = r.get("sym") or ""
        if not sym or sym in seen:
            continue
        seen.add(sym)
        r24 = flow24.get(sym) or r
        pack = price_pack(cur, sym, r24.get("token") or r.get("token") or r.get("addr") or "", http=True)
        if not pack.get("hists") or not _px_ok(sym, pack.get("price") or 0):
            need_http.append(sym)
        # Последним звеном стоял генератор выдуманной линии от знака потока.
        # Его больше нет: нет точек — нет графика, экран скажет об этом
        # словами. Рисовать зигзаг, похожий на данные, хуже, чем не рисовать.
        hist24 = (pack.get("hists") or {}).get("24h") or pack.get("spark") or r.get("sp") or []
        ww = int(r24.get("w") or r.get("w") or 0)
        wsum = 0.0
        wtot = 0.0
        for ent, sz in entry_w.get(sym) or []:
            wsum += ent * sz
            wtot += sz
        entry = (wsum / wtot) if wtot else 0.0
        coins[sym] = {
            "price": pack.get("price") or 0,
            "chg": pack.get("chg") if pack else (r24.get("c24") or 0),
            "entry": entry,
            "hist": hist24,
            "hists": pack.get("hists") or {},
            "real": bool(pack.get("real")),
            "addr": pack.get("addr") or r.get("addr") or "",
            "icon": pack.get("icon") or coin_icon(sym, pack.get("addr") or r.get("addr") or ""),
            "spark": pack.get("spark") or hist24,
            # `or 0` тут превращало «неизвестно» в «ноль процентов»: любое
            # ложное значение, включая None, становилось уверенным нулём.
            # Неизвестное обязано доехать неизвестным.
            "c1": pack.get("c1"),
            "c6": pack.get("c6"),
            "c24": (pack.get("c24") if pack.get("c24") is not None
                    else pack.get("chg") if pack.get("chg") is not None
                    else (r24.get("c24") or 0)),
            "net": r24.get("net") or 0,
            "buy": r24.get("buy") or 0,
            "sell": r24.get("sell") or 0,
            "w": ww,
            "mcap": "—",
            "liq": "—",
            "who": who_by.get(sym, []),
            "cons": {"top": min(24, ww), "of": max(ww, 24), "first": "—", "also": []},
        }
    if need_http:
        lock = threading.Lock()

        def pull(sym: str):
            pts = hist_perp(sym)
            if len(pts) < 3:
                return
            sl = _sparkify(_slices(pts), sym)
            if not sl:
                return
            with lock:
                c = coins.get(sym)
                if not c:
                    return
                if _px_ok(sym, sl.get("price") or 0):
                    c["price"] = sl["price"]
                c["chg"] = sl["chg"]
                c["hist"] = (sl.get("hists") or {}).get("24h") or sl.get("spark") or c["hist"]
                c["hists"] = sl.get("hists") or {}
                c["spark"] = sl.get("spark") or c.get("spark")
                for fld in ("c1", "c6", "c24"):
                    v = sl.get(fld)
                    c[fld] = v if v is not None else c.get(fld)
                c["real"] = True
                c["icon"] = c.get("icon") or coin_icon(sym)

        th = []
        for sym in need_http[:24]:
            t = threading.Thread(target=pull, args=(sym,), daemon=True)
            t.start()
            th.append(t)
        for t in th:
            t.join(timeout=6.0)
    mids = hl_mids()
    for sym, c in coins.items():
        mid = mids.get(sym.upper())
        if mid and (not _px_ok(sym, c.get("price") or 0)):
            c["price"] = mid
        elif mid and not c.get("price"):
            c["price"] = mid
    return coins


def build_public(cur: sqlite3.Connection, hl: sqlite3.Connection | None) -> dict:
    t0 = time.monotonic()
    ls: dict = {}
    rot = empty_rot()
    flow, rank, trades, market_feed, funding = {}, {}, {"spot": [], "perp": []}, [], {}

    def take(name, fn, fallback, must=False):
        if not must and time.monotonic() - t0 > BUILD_BUDGET:
            sys.stderr.write(f"[api] cache skip {name} (бюджет {BUILD_BUDGET:.0f}с исчерпан)\n")
            return fallback
        started = time.monotonic()
        try:
            return fn()
        except Exception as e:
            sys.stderr.write(f"[api] cache {name}: {e}\n")
            return fallback
        finally:
            sys.stderr.write(f"[api] cache {name}: {time.monotonic() - started:.1f}с\n")

    # Необязательные куски при нехватке времени или сбое берут прошлую сборку,
    # а не пустоту: раньше пропущенный фандинг уходил в приложение пустым, и
    # раздел писал «нет аномалий», хотя ставки у сервера были.
    with _pub_lock:
        was = _pub["data"] or {}
    # Фандинг — первым: он собирается из памяти (биржи опрашивает свой поток)
    # и из одной таблицы Hyperliquid, и не должен ждать тяжёлых кусков.
    funding = take("funding", lambda: load_funding(hl), was.get("fund") or funding)
    rank = take("rank", lambda: load_rank(cur, hl), rank, True)
    flow = take("flow", lambda: load_flow(cur), flow, True)
    trades = take("trades", lambda: load_trades(cur, hl), trades, True)
    market_feed = take("feed", lambda: load_feed_market(cur, hl), market_feed, True)
    # Ротацию считает свой поток (rot_refresher) — здесь только готовое.
    rot = rot_latest()
    ls = take("ls", lambda: load_ls(hl), ls_from_memory() or was.get("ls") or {})
    coins = take("coins", lambda: load_coins(cur, flow, []), was.get("coins") or {})
    return {
        "flow": flow,
        "ls": ls,
        "rank": rank,
        "trades": trades,
        "marketFeed": market_feed,
        # Ключ funding сменился на fund: под прежним лежал один список с
        # Hyperliquid, а теперь это доски по биржам. Старая сборка, открытая в
        # этот момент, увидит пустой фандинг, а не строки не с той биржи.
        "fund": funding,
        # Сколько перекосов на каждой бирже всего: в выгрузке лежит первая
        # страница, и без этих чисел приложению не из чего считать страницы.
        "fundN": fund_counts(),
        # Ключ rot больше не отдаётся: там лежал список пар, которого в
        # приложении нет. Старая сборка, открытая в этот момент, увидит на
        # месте ротации «данных нет» и исправится сама при следующем запуске.
        "rotSum": rot or {},
        "coins": coins,
        "cachedAt": now(),
        "buildSec": round(time.monotonic() - t0, 1),
    }


def get_public(cur: sqlite3.Connection, hl: sqlite3.Connection | None) -> dict:
    global _building
    with _pub_lock:
        data, ts = _pub["data"], _pub["t"]
        building = _building
    if data is not None and (time.monotonic() - ts) < PUB_TTL:
        return data
    if data is not None:
        if not building:
            threading.Thread(target=_bg_refresh, daemon=True).start()
        return data
    started = False
    with _pub_lock:
        if not _building:
            _building = True
            started = True
    if not started:
        t_end = time.monotonic() + 12.0
        while time.monotonic() < t_end:
            time.sleep(0.05)
            with _pub_lock:
                if _pub["data"] is not None:
                    return _pub["data"]
        return {}
    try:
        data = build_public(cur, hl)
        with _pub_lock:
            _pub["data"] = data
            _pub["t"] = time.monotonic()
        return data
    except Exception as e:
        sys.stderr.write(f"[api] build_public: {e}\n")
        return {}
    finally:
        with _pub_lock:
            _building = False


def _bg_refresh() -> None:
    """Перестройка по требованию: кто-то пришёл за данными, а они протухли.

    Обычно до этого не доходит — кэш обновляет refresher по часам. Остаётся
    на случай, когда тот ещё не успел сделать первый круг.
    """
    cur = open_db(DB)
    hl = open_db(HL_DB)
    if not cur:
        return
    try:
        build_public_into_cache(cur, hl)
    finally:
        for c in (cur, hl):
            if c:
                try:
                    c.close()
                except Exception:
                    pass


def warmup() -> None:
    time.sleep(0.3)
    # Карта площадок нужна до первой сборки кэша: без неё акции и индексы
    # уедут в крипту, а значки запросятся по короткому имени — и то и другое
    # продержится до следующего обновления. Одиннадцать запросов к бирже
    # занимают пару секунд и идут в стороне от чьего-либо экрана.
    _hl_markets_load()
    # Рынки в меню — сборка сразу при запуске (в фоне), не через 5 секунд
    # cache_refresher: запросы людей только читают кэш и ждут лишь её.
    markets_refresh()
    screener_refresh()  # скринер графика — тоже в фоне, люди только читают кэш
    # Ставки бирж — своим потоком: первый круг успевает до первой сборки, а
    # дальше он обновляет их сам и в бюджет сборки не лезет.
    threading.Thread(target=fund_refresher, daemon=True, name="funding").start()
    threading.Thread(target=rot_refresher, daemon=True, name="rotation").start()
    threading.Thread(target=exflow_warmer, daemon=True, name="exflow").start()
    threading.Thread(target=bscx_warmer, daemon=True, name="exflow-bsc").start()
    threading.Thread(target=stake_live_refresher, daemon=True, name="staking").start()
    threading.Thread(target=reactions_refresher, daemon=True, name="reactions").start()
    threading.Thread(target=digest_refresher, daemon=True, name="digest").start()
    threading.Thread(target=liq_oi_refresher, daemon=True, name="liq-oi").start()
    threading.Thread(target=liq_warm_refresher, daemon=True, name="liq-warm").start()
    threading.Thread(target=cache_refresher, daemon=True, name="cache").start()
    liqs_start()
    cur = open_db(DB)
    hl = open_db(HL_DB)
    if not cur:
        return
    try:
        get_public(cur, hl)
        sys.stderr.write("[api] public cache ready\n")
        symbols()
        # Календарь разлоков — сразу, чтобы первый открывший экран не ждал.
        unlocks()
    except Exception as e:
        sys.stderr.write(f"[api] warmup: {e}\n")
    finally:
        try:
            cur.close()
        except Exception:
            pass
        if hl:
            try:
                hl.close()
            except Exception:
                pass


# История сделок кошелька и история цены монеты. Обе открываются нажатием на
# карточку, обе одинаковы для всех, кто их открыл, и обе за минуту не
# меняются настолько, чтобы ради этого идти в базу каждому.
_DEALS: dict[tuple[str, str, int], tuple[float, list]] = {}
# Живой кошелёк: срок короче общего, потому что человек смотрит собственный
# счёт и ждёт от него сегодняшних чисел, а не минутной давности.
_WALLET: dict[tuple[str, str], tuple[float, dict]] = {}
WALLET_TTL = 20.0
_TOKEN_HIST: dict[str, tuple[float, list]] = {}
_small_lock = threading.Lock()
SMALL_TTL = 60.0


def cached_small(store: dict, key, ttl: float, build):
    """Значение из словаря-кэша, либо построенное и положенное туда.

    Считается вне замка: под замком держится только словарь. Иначе один
    медленный запрос к базе останавливал бы всех, кто в это время читает
    совсем другие ключи.
    """
    with _small_lock:
        hit = store.get(key)
        if hit and time.monotonic() - hit[0] < ttl:
            return hit[1]
    val = build()
    with _small_lock:
        store[key] = (time.monotonic(), val)
        cap_cache(store, 2048)
    return val


_bg_busy: set = set()
# Сборка, которая идёт сейчас: второй запрос того же ключа без готового
# ответа ждёт её, а не запускает вторую такую же (тяжёлый список за 30 дней
# собирался параллельно столько раз, сколько раз его открыли).
_bg_done: dict = {}
BG_WAIT = 25.0


# Кеш на диске: последний годный ответ тяжёлых сборок (потоки бирж, рейтинг,
# ETF, опционы, календарь…) лежит файлом рядом с базой. После перезапуска API
# первый запрос получает его сразу, а свежий собирается в фоне — без него
# первый человек ждал бы сборку (экран ETF — десятки секунд). Файл старше
# DISK_MAX_AGE не берётся; на хранилище — не больше DISK_KEEP файлов (ключи
# бывают с параметрами запроса, и разрастись каталогу нельзя).
#
# Каталог задаёт wire() — только при запуске службы (main), а не импорт
# модуля: тесты импортируют whale_api, и раньше импорт направлял кэш ETF,
# SEC, доминации и F&G в боевой каталог сервера. Тест с подменёнными
# отчётами SEC читал оттуда настоящие (13 фондов вместо одного) и падал на
# сервере, а сборка в тесте могла бы записать туда подделку. Пока wire() не
# вызвана, кэша на диске нет.
CACHE_DIR: str | None = None
DISK_MAX_AGE = 3 * 86400
DISK_KEEP = 128
_DISK: dict[int, str] = {}
# Новый фонд в наборе TFTC, которого нет в списке фондов SEC, — владельцу:
# потоки его видны сразу, а имя, комиссию и запас даст только строка в
# wt_treasury.ETFS (тикер, имя, CIK в SEC). Один раз на тикер — и после
# перезапуска тоже (etf_new_funds): иначе каждый выкат повторял бы сообщение.
def etf_new_fund(t: str) -> None:
    con = open_db(DB, write=True)
    if con:
        try:
            con.execute("CREATE TABLE IF NOT EXISTS etf_new_funds (t TEXT PRIMARY KEY, at INTEGER NOT NULL)")
            fresh = con.execute("INSERT OR IGNORE INTO etf_new_funds(t, at) VALUES(?,?)", (t, now())).rowcount == 1
            con.commit()
        finally:
            con.close()
        if not fresh:
            return
    tg_api("sendMessage", {
        "chat_id": OWNER_CHAT_ID,
        "text": f"🆕 ETF: в наборе TFTC новый фонд {t}. Его нет в списке фондов SEC (wt_treasury.ETFS): "
                f"потоки видны, а имени, комиссии и запаса не будет, пока его не добавить (тикер, имя, CIK в SEC)."})


def wire() -> None:
    """Привязка к боевому окружению — только из main(): кэш на диске рядом с
    базой (или WHALE_CACHE_DIR) у всех модулей, уборка старых файлов и
    сообщение владельцу о новом фонде ETF (пишет в базу и в Telegram)."""
    global CACHE_DIR, LIQ_DAY_WRITE  # noqa: PLW0603 — задаются один раз, при запуске службы
    CACHE_DIR = os.environ.get("WHALE_CACHE_DIR") or os.path.join(os.path.dirname(DB), "api_cache")
    LIQ_DAY_WRITE = True  # копилку дневных рядов карты ликвидаций пишет только служба
    etf.set_cache_file(os.path.join(CACHE_DIR, "etf.json"))
    wt_dom.set_cache_dir(CACHE_DIR)
    wt_dom.HL_TAKE = wt_hl_budget.take   # история цен доминации — тоже в общем бюджете Hyperliquid
    wt_fng.set_cache_dir(CACHE_DIR)
    wt_mcap.set_cache_dir(CACHE_DIR)
    treasury.set_cache_dir(CACHE_DIR)
    liq_disk_load()
    markets_disk_load()
    wt_markets.set_sink(markets_disk_save)
    etf.set_new_fund_hook(etf_new_fund)
    # Прежняя доминация (CoinMarketCap) держала копию в dom-<ключ>.json, прежний
    # «Страх и жадность» (с ценой Binance) — в fng-<ключ>.json, прежний
    # мини-график рынков — точки за сутки в markets_hist.json; их больше никто
    # не читает: убираем, чтобы не лежали на диске вечно.
    try:
        for old in os.listdir(CACHE_DIR):
            if (old.startswith(("dom-", "fng-")) and old.endswith(".json")) or old in OLD_CACHE_FILES:
                os.remove(os.path.join(CACHE_DIR, old))
    except OSError:
        pass
    tmp_sweep(CACHE_DIR)


# Файлы прежних версий в CACHE_DIR, которые больше никто не читает.
OLD_CACHE_FILES = frozenset({"markets_hist.json"})


# Копии пишутся во «файл.json.<pid>[.<поток>].tmp» и подменяют настоящий
# файл целиком. Сервер, убитый посреди записи (перезапуск, нехватка памяти),
# оставляет такой файл навсегда: у следующего процесса другой pid, и его
# никто не тронет, а у свечей альтсезона это мегабайты. При запуске их
# убираем; моложе TMP_KEEP — не трогаем (вдруг пишет живой процесс).
TMP_KEEP = 300
_TMP_RE = re.compile(r"\.json\.\d+(?:\.\d+)?\.tmp")


def tmp_sweep(folder: str) -> int:
    """Убрать брошенные временные файлы копий. Вернёт, сколько убрано."""
    n = 0
    try:
        names = os.listdir(folder)
    except OSError:
        return 0
    for name in names:
        path = os.path.join(folder, name)
        if not _TMP_RE.search(name) or not name.endswith(".tmp"):
            continue
        try:
            # Каталог с таким именем os.remove не тронет (ошибка — пропускаем).
            if time.time() - os.path.getmtime(path) >= TMP_KEEP:
                os.remove(path)
                n += 1
        except OSError:
            pass
    return n


def disk_cache(store: dict, name: str) -> dict:
    """Хранилище cached_bg с копией на диске под именем name."""
    _DISK[id(store)] = name
    return store


def _disk_file(name: str, key) -> str:
    return os.path.join(CACHE_DIR or "", f"{name}-{hashlib.sha256(repr(key).encode()).hexdigest()[:16]}.json")


def _disk_load(name: str, key):
    if not CACHE_DIR:
        return None
    try:
        with open(_disk_file(name, key), encoding="utf-8") as f:
            got = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(got, dict) or got.get("k") != repr(key):
        return None
    try:
        fresh = time.time() - float(got.get("at") or 0) <= DISK_MAX_AGE
    except (TypeError, ValueError):
        return None
    return got.get("v") if fresh else None


def _disk_save(name: str, key, val) -> None:
    if not CACHE_DIR:
        return
    path = _disk_file(name, key)
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"at": time.time(), "k": repr(key), "v": val}, f, separators=(",", ":"))
        os.replace(tmp, path)
        mine = [os.path.join(CACHE_DIR, x) for x in os.listdir(CACHE_DIR)
                if x.startswith(name + "-") and x.endswith(".json")]
        if len(mine) > DISK_KEEP:
            for old in sorted(mine, key=os.path.getmtime)[:len(mine) - DISK_KEEP]:
                os.remove(old)
    except (OSError, TypeError, ValueError) as e:
        sys.stderr.write(f"[api] кеш на диске {name}: {e}\n")
        if os.path.exists(tmp):
            os.remove(tmp)


def cached_bg(store: dict, key, ttl: float, build, wait: bool = False):
    """Как cached_small, но устаревший ответ отдаётся сразу, а новый
    собирается в фоне — никто не ждёт сборки, кроме самого первого запроса
    после запуска (его обычно опережает exflow_warmer).

    Неудачная сборка ({"ok": False}) годный ответ не затирает: человек
    продолжает видеть прошлые данные, а новая попытка — через полминуты.
    `wait` — собрать здесь же, без отдельного потока (так греет exflow_warmer).
    """
    bk = (id(store), key)
    disk = _DISK.get(id(store))
    if disk:
        with _small_lock:
            known = key in store
        if not known:
            # После перезапуска: прошлый ответ с диска — сразу, как устаревший
            # (свежий соберётся в фоне ниже).
            old = _disk_load(disk, key)
            if old is not None:
                with _small_lock:
                    store.setdefault(key, (time.monotonic() - ttl - 1.0, old))
    with _small_lock:
        hit = store.get(key)
        if hit and time.monotonic() - hit[0] < ttl:
            return hit[1]
        busy = bk in _bg_busy
        if not busy:
            _bg_busy.add(bk)
            _bg_done[bk] = threading.Event()
        done = _bg_done.get(bk)
    if busy:
        if hit:
            return hit[1]
        if done is not None and done.wait(BG_WAIT):
            with _small_lock:
                ready = store.get(key)
            if ready is not None:
                return ready[1]
        return build()

    def run():
        try:
            val = build()
            bad = isinstance(val, dict) and val.get("ok") is False
            with _small_lock:
                if not bad:
                    store[key] = (time.monotonic(), val)
                elif hit:
                    store[key] = (time.monotonic() - ttl + 30.0, hit[1])
                else:
                    # Годного ответа ещё не было — неудача тоже живёт полминуты,
                    # а не весь срок: раньше окно «30 дней» после одного сбоя
                    # пять минут показывало «что-то пошло не так».
                    store[key] = (time.monotonic() - max(0.0, ttl - 30.0), val)
                cap_cache(store, 2048)
            if disk and not bad and val is not None:
                _disk_save(disk, key, val)
            return val if not bad or not hit else hit[1]
        finally:
            with _small_lock:
                _bg_busy.discard(bk)
                ev = _bg_done.pop(bk, None)
            if ev is not None:
                ev.set()

    if hit and not wait:
        threading.Thread(target=run, daemon=True, name="cache-bg").start()
        return hit[1]
    return run()


_COINS: dict[str, tuple[float, dict]] = {}


def _coins_key(wallets: list) -> str:
    mark = [
        [w.get("name") or "",
         sorted((p.get("sym") or "", round(float(p.get("size") or 0)))
                for p in (w.get("pos") or []))]
        for w in (wallets or [])
    ]
    return hashlib.sha1(
        json.dumps(mark, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def coins_known(wallets: list) -> dict | None:
    """Справочник монет из памяти любой давности — без похода в сеть.

    Для быстрой выгрузки: лучше вчерашняя цена монеты на первом экране, чем
    двадцать пять секунд пустоты, пока справочник заново опрашивает биржи.
    """
    with _small_lock:
        hit = _COINS.get(_coins_key(wallets))
    return hit[1] if hit else None


def coins_cached(cur: sqlite3.Connection, flow: dict, wallets: list) -> dict:
    """Справочник монет — общий, но с оглядкой на кошельки смотрящего.

    load_coins дописывает к монетам открытые позиции владельца, поэтому в
    общую выгрузку он целиком не уходит. Зато у двух запусков одного и того
    же человека набор позиций один и тот же, а у большинства он и вовсе
    пустой — и тогда ответ общий на всех. Ключ — отпечаток позиций, так что
    сменилась позиция, сменился и ключ.
    """
    key = _coins_key(wallets)
    return cached_small(_COINS, key, SMALL_TTL,
                        lambda: load_coins(cur, flow, wallets))


# Личная выгрузка целиком: она у каждого своя, но у одного человека за
# двадцать секунд не меняется ничем, кроме его же действий, — а те кэш и
# сбрасывают. Без этого каждое нажатие «обновить» заново собирало профиль,
# кошельки, алерты и справочник монет.
_BOOT: dict[str, tuple[float, dict]] = {}
_boot_lock = threading.Lock()
_boot_busy: set[str] = set()
BOOT_TTL = 30.0


def bootstrap_cached(chat: str) -> dict:
    """Выгрузка из памяти; устаревшая отдаётся сразу, пересборка идёт в фоне.

    Пересобирать прямо в запросе оказалось нельзя. Мерил под нагрузкой:
    сборка упирается в справочник монет, а тот ходит в сеть за ценами, и на
    ответ уходило в среднем 3,6 секунды, в худшем случае 38. Человек, нажавший
    «обновить», всё это время смотрел на пустой экран — притом что данные у
    сервера уже были, просто чуть постарше.

    Ждать приходится ровно один раз: при самом первом запуске, когда в памяти
    нет ничего.
    """
    key = chat or ""
    with _boot_lock:
        hit = _BOOT.get(key)
        if hit:
            if time.monotonic() - hit[0] >= BOOT_TTL and key not in _boot_busy:
                _boot_busy.add(key)
                threading.Thread(target=_boot_rebuild, args=(key,), daemon=True).start()
            return hit[1]
    # В памяти ничего: первый заход после перезапуска службы или после
    # изменения кошельков. Полная сборка ждёт справочник монет, а тот ходит
    # в сеть — на боевом сервере это занимало до двадцати пяти секунд, дольше,
    # чем приложение ждёт ответа, и человек видел старое, пока не нажмёт
    # «обновить». Теперь сразу отдаём быструю, а полную собираем в фоне.
    data = _boot_build(key, fast=True)
    with _boot_lock:
        if key not in _boot_busy:
            _boot_busy.add(key)
            threading.Thread(target=_boot_rebuild, args=(key,), daemon=True).start()
    return data


def _boot_build(key: str, fast: bool = False) -> dict:
    data = bootstrap(key, fast)
    # Неудачную сборку не запоминаем: иначе временный сбой базы залипал бы на
    # экране до конца срока жизни записи. Быструю кладём уже устаревшей:
    # следующий же запрос возьмёт её и попросит полную.
    if data.get("ok"):
        with _boot_lock:
            _BOOT[key] = (time.monotonic() - (BOOT_TTL if fast else 0), data)
            cap_cache(_BOOT, 4096)
    return data


def _boot_rebuild(key: str) -> None:
    try:
        _boot_build(key)
    except Exception as e:
        sys.stderr.write(f"[api] boot rebuild: {e}\n")
    finally:
        with _boot_lock:
            _boot_busy.discard(key)


def boot_drop(chat: str) -> None:
    """Человек что-то изменил — его записи больше не годятся.

    Вместе с выгрузкой уходит и живой кошелёк: после удаления адрес перестал
    быть своим, и ответ по нему из памяти был бы неправдой. Справочник монет
    сбрасывать не нужно — он и так помнится по отпечатку позиций, а тот
    меняется вместе с ними.
    """
    key = chat or ""
    with _boot_lock:
        _BOOT.pop(key, None)
    with _small_lock:
        for k in [k for k in _WALLET if k[0] == key]:
            _WALLET.pop(k, None)


def refresher() -> None:
    """Держит общий кэш тёплым, не дожидаясь запроса.

    Раньше кэш перестраивался только тогда, когда кто-то за ним пришёл и
    обнаружил, что тот протух. Первый после затишья получал прошлые данные, а
    свежие доставались следующему. Теперь перестройка идёт сама по себе, и
    нажавший «обновить» забирает готовое.

    Пауза не меньше срока жизни кэша и не меньше четырёх длительностей
    последней перестройки: на медленной машине сборка не должна идти
    непрерывно, занимая базу собой.
    """
    while True:
        try:
            cur = open_db(DB)
            hl = open_db(HL_DB)
            if not cur:
                time.sleep(PUB_TTL)
                continue
            t0 = time.monotonic()
            try:
                build_public_into_cache(cur, hl)
                # Окна крупных сделок — отдельным кэшем и отдельным запросом
                # к базе, в общую выгрузку они не входят.
                for bwin, bhours in BIG_WINDOWS.items():
                    big_trades(bwin, bhours, force=True)
            finally:
                for c in (cur, hl):
                    if c:
                        try:
                            c.close()
                        except Exception:
                            pass
            took = time.monotonic() - t0
        except Exception as e:
            sys.stderr.write(f"[api] refresher: {e}\n")
            took = 0.0
        time.sleep(max(PUB_TTL, took * 4))


def build_public_into_cache(cur: sqlite3.Connection, hl: sqlite3.Connection | None) -> None:
    """Перестройка общего кэша под флагом занятости — как в _bg_refresh."""
    global _building
    with _pub_lock:
        if _building:
            return
        _building = True
    try:
        data = build_public(cur, hl)
        with _pub_lock:
            _pub["data"] = data
            _pub["t"] = time.monotonic()
    except Exception as e:
        sys.stderr.write(f"[api] refresh: {e}\n")
    finally:
        with _pub_lock:
            _building = False


def bootstrap(chat: str, fast: bool = False) -> dict:
    """Выгрузка человека. `fast` — без похода в сеть за ценами монет: справочник
    берётся из памяти (или общий), а свежий дособирается следом в фоне."""
    cur = open_db(DB)
    hl = open_db(HL_DB)
    if not cur:
        # Абсолютный путь наружу не уходит: /health от него уже избавили.
        return {"ok": False, "live": False, "error": "db_missing"}
    errors: list[str] = []
    t0 = time.monotonic()

    def piece(name: str, fn, fallback, must: bool = False):
        if not must and time.monotonic() - t0 > 18.0:
            errors.append(f"{name}:skip")
            return fallback
        try:
            return fn()
        except Exception as e:
            errors.append(f"{name}:{type(e).__name__}:{e}")
            sys.stderr.write(f"[api] bootstrap {name}: {e}\n")
            return fallback

    try:
        empty_me = {
            "plan": "free", "limit": FREE_MAX_WALLETS, "threshold": 10000, "lang": "ru",
            "alertsToday": 0, "alerts30d": 0, "premUntil": 0, "updatedKey": "justNow",
            "alertTg": True, "unread": 0,
        }
        empty_rank = {"spot": {"pnl": [], "roi": [], "win": [], "act": []}, "perp": {"pnl": [], "roi": [], "win": [], "act": []}}
        # Личное — первым: это быстрые запросы к своей базе. Общее (pub) на
        # холодном сервере, сразу после перезапуска, собирается секунды; шло
        # оно первым — и личное не укладывалось в бюджет: приложение получало
        # пустую историю алертов и ноль новых, хотя в базе их сотни.
        # Не собралось личное — его ключа в ответе нет: приложение оставит
        # показанное, а не сотрёт его пустым.
        missing: set[str] = set()

        def own(name: str, fn, fallback):
            n = len(errors)
            val = piece(name, fn, fallback)
            if len(errors) > n:
                missing.add(name)
            return val

        me = own("me", lambda: load_me(cur, chat) if chat else empty_me, empty_me)
        if isinstance(me, dict):
            me = dict(me)
            me.pop("lang", None)
        wallets = own("wallets", lambda: load_wallets(cur, chat, hl) if chat else [], [])
        alerts, feed = own(
            "alerts",
            lambda: load_alerts(cur, chat, wallets) if chat else ([], []),
            ([], []),
        )
        pub = piece("pub", lambda: get_public(cur, hl), {}, True) or {}
        flow = pub.get("flow") or {}
        ls = pub.get("ls") or {}
        rank_raw = pub.get("rank") or empty_rank
        rank = {
            "spot": (rank_raw.get("spot") if isinstance(rank_raw, dict) else None) or empty_rank["spot"],
            "perp": (rank_raw.get("perp") if isinstance(rank_raw, dict) else None) or empty_rank["perp"],
            # Доски за 90, 180 и 365 дней (BSC и Hyperliquid): без них вкладка
            # «Топ трейдеров» на долгих периодах вечно писала «рейтинг
            # формируется», хотя бот и API их считали (жалоба 07.12.2026).
            "wins": (rank_raw.get("wins") if isinstance(rank_raw, dict) else None) or {},
        }
        trades = pub.get("trades") or {"spot": [], "perp": []}
        market_feed = pub.get("marketFeed") or []
        funding = pub.get("fund") or {}
        fund_n = pub.get("fundN") or {}
        rot_sum = pub.get("rotSum") or {}
        if fast:
            coins = coins_known(wallets) or pub.get("coins") or {}
            # Приложение по этой метке переспросит через пару секунд, а не
            # через три минуты: полная выгрузка к тому времени будет готова.
            errors.append("coins:later")
        else:
            coins = piece("coins", lambda: coins_cached(cur, flow, wallets), pub.get("coins") or {})
        out = {
            "ok": True,
            "live": True,
            "me": me,
            "wallets": wallets,
            "feed": feed,
            "alerts": alerts,
            "flow": flow,
            "ls": ls,
            "rank": rank,
            "trades": trades,
            "fund": funding,
            "fundN": fund_n,
            "rotSum": rot_sum,
            "coins": coins,
            "marketFeed": market_feed,
            # Чем и почём торгуем подписку. Цены живут на сервере: менять их
            # пересборкой приложения — значит держать два источника правды, а
            # кнопку «оплатить в USDT» без кошелька показывать нечестно.
            "pay": {
                # Куда кошелёк вернёт человека после подписи перевода USDT —
                # в мини-приложение бота, а не в канал.
                "app": app_link(),
                "stars": PREMIUM_STARS,
                "usdt": PREMIUM_USDT,
                "ton": usdt_ready(cur),
                "days": PREMIUM_DAYS,
                # Тарифы: месяц и год со скидкой, оба разовые. Вводная
                # цена — только тому, кому она сейчас доступна, со сроком.
                "plans": {
                    "m": {"stars": STAR_PLANS["m"]["stars"], "usdt": USDT_PLANS["m"]["usdt"], "days": 30},
                    "y": {"stars": STAR_PLANS["y"]["stars"], "usdt": USDT_PLANS["y"]["usdt"], "days": 365},
                },
                **({"intro": {"stars": STAR_PLANS["intro"]["stars"], "days": 30, "until": intro_end}}
                   if (intro_end := intro_until(cur, chat)) else {}),
            },
        }
        for name in missing:
            out.pop(name, None)
            if name == "alerts":
                out.pop("feed", None)
        if not _fund_ready.is_set():
            errors.append("fund:later")
        if errors:
            out["partial"] = errors[:8]
        if pub.get("cachedAt"):
            out["cachedAt"] = pub["cachedAt"]
        return out
    except Exception as e:
        sys.stderr.write(f"[api] bootstrap fatal: {e}\n")
        return {"ok": False, "live": False, "error": "server_error"}
    finally:
        try:
            cur.close()
        except Exception:
            pass
        if hl:
            try:
                hl.close()
            except Exception:
                pass


# --- Карта ликвидаций ----------------------------------------------------
# Модель и кэш — отдельный модуль wt_liqmap.py (см. его описание); здесь —
# только сбор открытых данных бирж (свечи, открытый интерес, доля покупок):
# тот же сбор нужен истории открытого интереса. Окна карты — из модуля.
LIQ_RANGES = wt_liqmap.RANGES
# История открытого интереса — свои окна (сутки, неделя, месяц): длинные
# окна карты ей не нужны.
OIH_RANGES = {k: wt_liqmap.RANGES[k] for k in ("1d", "7d", "30d")}
_liq_lock = threading.Lock()


def _jd(v) -> dict:
    """Ответ биржи — словарь, иначе пусто (не тот тип не роняет разбор)."""
    return v if isinstance(v, dict) else {}


def _jl(v) -> list:
    """Ответ биржи — список, иначе пусто."""
    return v if isinstance(v, list) else []


def _jrows(v, *path) -> list:
    """Словари-строки по пути ключей в ответе JSON: где-то не тот тип — пусто;
    чужие элементы списка (None, числа, строки) — мимо. Один битый элемент
    не выкидывает из карты всю биржу."""
    for k in path:
        v = _jd(v).get(k)
    return [r for r in v if isinstance(r, dict)] if isinstance(v, list) else []


def _jlists(v, n: int, *path) -> list:
    """То же для строк-списков (свечи): только списки не короче n, и первое
    поле (время) — число или строка: им строки сводятся друг с другом."""
    for k in path:
        v = _jd(v).get(k)
    return [r for r in v if isinstance(r, list) and len(r) >= n and isinstance(r[0], (str, int, float))
            and not isinstance(r[0], bool)] if isinstance(v, list) else []


def _jt(v) -> int:
    """Время из ответа (число или строка) — целое; мусор — 0."""
    return int(_fnum(v))


def _glue_inverse(main: dict, inv: dict) -> dict:
    """Интерес основного контракта ({время: $}) плюс другого бессрочного той
    же монеты (с расчётом в монете или в USDC) — только по общим отметкам. Ряд второго короче 95 % — не клеим:
    его начало модель приняла бы за открытие позиций."""
    if not main or len(inv) < 0.95 * len(main):
        return main
    return {t: v + inv[t] for t, v in main.items() if t in inv}


def _liq_binance(sym: str, period: str, n: int) -> list | None:
    s = f"{sym}USDT"
    oi = _jrows(get_json(f"https://fapi.binance.com/futures/data/openInterestHist?symbol={s}&period={period}&limit={min(n, 500)}", 15))
    # COIN-M (BTCUSD_PERP): у BTC — ещё ~$1,5 млрд. Интерес там в монетах.
    cm = _jrows(get_json(f"https://dapi.binance.com/futures/data/openInterestHist?pair={sym}USD&contractType=PERPETUAL"
                         f"&period={period}&limit={min(n, 500)}", 15))
    # USDⓈ-M с расчётом в USDC (BTCUSDC, ETHUSDC): по CoinGecko у ETH это
    # треть интереса Binance ($2,8 млрд из $8,7 млрд), у BTC — $1,7 млрд.
    uc = _jrows(get_json(f"https://fapi.binance.com/futures/data/openInterestHist?symbol={sym}USDC&period={period}&limit={min(n, 500)}", 15))
    kl = _jlists(get_json(f"https://fapi.binance.com/fapi/v1/klines?symbol={s}&interval={period}&limit={min(n, 500)}", 15), 5)
    tk = _jrows(get_json(f"https://fapi.binance.com/futures/data/takerlongshortRatio?symbol={s}&period={period}&limit={min(n, 500)}", 15))
    if not oi or not kl:
        return None
    kmap = {_jt(k[0]) // 1000: k for k in kl}
    tmap = {_jt(r.get("timestamp")) // 1000: _fnum(r.get("buySellRatio")) for r in tk}
    usd = {_jt(r.get("timestamp")) // 1000: _fnum(r.get("sumOpenInterestValue")) for r in oi}
    # Монеты COIN-M — в доллары по цене на момент снимка (открытие свечи).
    inv = {t: _fnum(r.get("sumOpenInterestValue")) * _fnum(kmap[t][1])
           for r in cm if (t := _jt(r.get("timestamp")) // 1000) in kmap}
    usd = _glue_inverse(usd, inv)
    usd = _glue_inverse(usd, {_jt(r.get("timestamp")) // 1000: _fnum(r.get("sumOpenInterestValue")) for r in uc})
    out = []
    for t, v in sorted(usd.items()):
        k = kmap.get(t)
        if not k:
            continue
        ratio = tmap.get(t) or 1.0
        out.append((t, _fnum(k[2]), _fnum(k[3]), _fnum(k[4]), v, ratio / (1 + ratio)))
    return out


def _liq_okx(sym: str, period: str, n: int) -> list | None:
    inst = f"{sym}-USDT-SWAP"
    per = {"15m": "15m", "1h": "1H", "4h": "4H", "1d": "1D"}[period]

    def pages(url: str, key: str, width: int) -> list:
        rows: list = []
        cursor = ""
        while len(rows) < n:
            data = _jlists(get_json(url + (f"&{key}={cursor}" if cursor else ""), 15), width, "data")
            if not data:
                break
            rows += data
            cursor = str(data[-1][0])
            if len(data) < 100:
                break
        return rows

    oi = pages(f"https://www.okx.com/api/v5/rubik/stat/contracts/open-interest-history?instId={inst}&period={per}&limit=100", "end", 4)
    # И бессрочный контракт с расчётом в монете (BTC-USD-SWAP): у BTC это
    # четверть интереса OKX. Сетка времени и глубина у него те же; складываем
    # только общие отметки — иначе начало его ряда модель приняла бы за
    # открытие позиций.
    inv = {r[0]: _fnum(r[3]) for r in pages(
        f"https://www.okx.com/api/v5/rubik/stat/contracts/open-interest-history?instId={sym}-USD-SWAP&period={per}&limit=100", "end", 4)}
    if oi and len(inv) >= 0.95 * len(oi):
        oi = [[r[0], r[1], r[2], _fnum(r[3]) + inv[r[0]]] for r in oi if r[0] in inv]
    kl = pages(f"https://www.okx.com/api/v5/market/history-candles?instId={inst}&bar={per}&limit=100", "after", 5)
    tk = pages(f"https://www.okx.com/api/v5/rubik/stat/taker-volume-contract?instId={inst}&period={per}&limit=100", "end", 3)
    if not oi or not kl:
        return None
    kmap = {_jt(k[0]) // 1000: k for k in kl}
    tmap = {}
    for r in tk:
        sell, buy = _fnum(r[1]), _fnum(r[2])
        if sell + buy > 0:
            tmap[_jt(r[0]) // 1000] = buy / (sell + buy)
    out = []
    for r in oi:
        t = _jt(r[0]) // 1000
        k = kmap.get(t)
        if not k:
            continue
        out.append((t, _fnum(k[2]), _fnum(k[3]), _fnum(k[4]), _fnum(r[3]), tmap.get(t, 0.5)))
    return sorted(out)


def _liq_gate(sym: str, period: str, n: int) -> list | None:
    c = f"{sym}_USDT"
    st = _jrows(get_json(f"https://api.gateio.ws/api/v4/futures/usdt/contract_stats?contract={c}&interval={period}&limit={min(n, 400)}", 15))
    kl = _jrows(get_json(f"https://api.gateio.ws/api/v4/futures/usdt/candlesticks?contract={c}&interval={period}&limit={min(n, 400)}", 15))
    if not st or not kl:
        return None
    kmap = {_jt(k.get("t")): k for k in kl}
    out = []
    for r in st:
        t = _jt(r.get("time"))
        k = kmap.get(t)
        if not k:
            continue
        lt, stk = _fnum(r.get("long_taker_size")), _fnum(r.get("short_taker_size"))
        # open_interest_usd у Gate — лонги и шорты вместе, вдвое больше
        # открытого интереса: справочник контракта (position_size — все лонги)
        # даёт по BTC $2,15 млрд против $4,30 млрд здесь. Без деления Gate
        # весил на карте вдвое и ещё становился опорной биржей.
        out.append((t, _fnum(k.get("h")), _fnum(k.get("l")), _fnum(k.get("c")), _fnum(r.get("open_interest_usd")) / 2,
                    lt / (lt + stk) if lt + stk > 0 else 0.5))
    return sorted(out)


_LIQ_SEC = {"15m": 900, "1h": 3600, "4h": 14400, "1d": 86400}


def _bybit_oi(r: dict, value: bool = False) -> float:
    """Открытый интерес Bybit с одной стороны, как у всех бирж. Поле
    openInterest у Bybit — сумма обеих сторон (ровно вдвое больше; сверено
    на сервере по USDT- и инверсным контрактам, сейчас и в истории); с июня
    2026 рядом есть singleOpenInterest — берём его, а нет — половину.
    value — то же в долларах (openInterestValue у тикеров)."""
    key = "OpenInterestValue" if value else "OpenInterest"
    one = _fnum(r.get(f"single{key}"))
    return one if one > 0 else _fnum(r.get(key[0].lower() + key[1:])) / 2


def _liq_bybit(sym: str, period: str, n: int) -> list | None:
    s = f"{sym}USDT"
    oi_iv = {"15m": "15min", "1h": "1h", "4h": "4h", "1d": "1d"}[period]
    kl_iv = {"15m": "15", "1h": "60", "4h": "240", "1d": "D"}[period]
    base = "https://api.bybit.com/v5/market"

    def pages(cat: str, symbol: str) -> list:
        """Интерес — страницами по 200 (год по дням — две страницы)."""
        got: list = []
        cursor = ""
        while len(got) < n:
            res = _jd(_jd(get_json(f"{base}/open-interest?category={cat}&symbol={symbol}&intervalTime={oi_iv}&limit=200"
                                   + (f"&cursor={urllib.parse.quote(cursor)}" if cursor else ""), 15)).get("result"))
            page = _jrows(res, "list")
            got += page
            cursor = str(res.get("nextPageCursor") or "")
            if not cursor or not page:
                break
        return got
    oi = pages("linear", s)
    # Inverse (BTCUSD): у BTC — ещё ~$0,4 млрд; интерес там уже в долларах.
    inv = {_jt(r.get("timestamp")) // 1000: _bybit_oi(r) for r in pages("inverse", f"{sym}USD")}
    kl = _jlists(get_json(f"{base}/kline?category=linear&symbol={s}&interval={kl_iv}&limit={min(n, 1000)}", 15), 5, "result", "list")
    rt = _jrows(get_json(f"{base}/account-ratio?category=linear&symbol={s}&period={oi_iv}&limit={min(n, 500)}", 15), "result", "list")
    if not oi or not kl:
        return None
    kmap = {_jt(k[0]) // 1000: k for k in kl}
    # Доли агрессивных покупок Bybit не отдаёт — берём долю счетов в лонге.
    rmap = {_jt(r.get("timestamp")) // 1000: _fnum(r.get("buyRatio")) for r in rt}
    usd = {}
    for r in oi:
        t = _jt(r.get("timestamp")) // 1000
        if k := kmap.get(t):
            usd[t] = _bybit_oi(r) * _fnum(k[4])  # у USDT-контракта интерес — в монетах
    usd = _glue_inverse(usd, inv)
    out = []
    for t, v in sorted(usd.items()):
        k = kmap[t]
        out.append((t, _fnum(k[2]), _fnum(k[3]), _fnum(k[4]), v, rmap.get(t) or 0.5))
    return out


def _liq_htx(sym: str, period: str, n: int) -> list | None:
    c = f"{sym}-USDT"
    per = {"15m": "15min", "1h": "60min", "4h": "4hour", "1d": "1day"}[period]
    oi = _jrows(get_json(f"https://api.hbdm.com/linear-swap-api/v1/swap_his_open_interest?contract_code={c}&period={per}&amount_type=2&size={min(n, 200)}", 15), "data", "tick")
    kl = _jrows(get_json(f"https://api.hbdm.com/linear-swap-ex/market/history/kline?contract_code={c}&period={per}&size={min(n, 2000)}", 15), "data")
    rt = _jrows(get_json(f"https://api.hbdm.com/linear-swap-api/v1/swap_elite_position_ratio?contract_code={c}&period={per}", 15), "data", "list")
    if not oi or not kl:
        return None
    kmap = {_jt(k.get("id")): k for k in kl}
    rmap = {_jt(r.get("ts")) // 1000: _fnum(r.get("buy_ratio")) for r in rt}
    out = []
    for r in oi:
        t = _jt(r.get("ts")) // 1000
        k = kmap.get(t)
        if not k:
            continue
        out.append((t, _fnum(k.get("high")), _fnum(k.get("low")), _fnum(k.get("close")), _fnum(r.get("value")), rmap.get(t) or 0.5))
    return sorted(out)


def _liq_dydx(sym: str, period: str, n: int) -> list | None:
    """dYdX — децентрализованная биржа: открытый интерес лежит прямо в свече."""
    res = {"15m": "15MINS", "1h": "1HOUR", "4h": "4HOURS", "1d": "1DAY"}[period]
    out = []
    for k in _jrows(get_json(f"https://indexer.dydx.trade/v4/candles/perpetualMarkets/{sym}-USD?resolution={res}&limit={min(n, 400)}", 15), "candles"):
        try:
            t = calendar.timegm(time.strptime(str(k.get("startedAt"))[:19], "%Y-%m-%dT%H:%M:%S"))
        except ValueError:
            continue
        o = _fnum(k.get("open"))
        out.append((t, _fnum(k.get("high")), _fnum(k.get("low")), _fnum(k.get("close")),
                    _fnum(k.get("startingOpenInterest")) * o, 0.5))
    return sorted(out) or None


def _liq_kraken(sym: str, period: str, n: int) -> list | None:
    """Kraken Futures: свечи, интерес (в монетах, на начало каждого шага) и
    разница агрессивных покупок и продаж — открытой аналитикой, по дням за
    три года. Интерес в долларах — монеты × цена открытия свечи."""
    sec = _LIQ_SEC[period]
    prod = f"PF_{'XBT' if sym == 'BTC' else sym}USD"
    base = "https://futures.kraken.com/api/charts/v1"
    end = now()
    start = end - sec * (n + 1)
    raw = _jd(get_json(f"{base}/trade/{prod}/{period}?from={start}&to={end}", 15)).get("candles")
    kl = _jrows(raw)
    oi = _jd(_jd(get_json(f"{base}/analytics/{prod}/open-interest?interval={sec}&since={start}", 15)).get("result"))
    ad = _jd(_jd(get_json(f"{base}/analytics/{prod}/aggressor-differential?interval={sec}&since={start}", 15)).get("result"))
    if not isinstance(raw, list) or not isinstance(oi.get("timestamp"), list) or not isinstance(oi.get("data"), list):
        return None
    coins = {}
    for t, v in zip(oi["timestamp"], oi["data"], strict=False):
        if isinstance(v, list) and v:
            coins[_jt(t)] = _fnum(v[0])
    diff = {}
    if isinstance(ad.get("timestamp"), list) and isinstance(ad.get("data"), list):
        diff = {_jt(t): _fnum(v) for t, v in zip(ad["timestamp"], ad["data"], strict=False)}
    out = []
    for k in kl:
        t = _jt(k.get("time")) // 1000
        q = coins.get(t)
        if not q:
            continue
        o, vol = _fnum(k.get("open")), _fnum(k.get("volume"))
        # «Aggressor differential» Kraken — продажи агрессоров минус покупки
        # (в монетах): на растущих свечах он отрицательный (корреляция с ходом
        # свечи −0,2…−0,3 на BTC, ETH, SOL, XRP; у доли покупок OKX — +0,4).
        # Раньше знак брался наоборот, и новые лонги Kraken шли в шорты.
        bs = min(1.0, max(0.0, 0.5 - diff.get(t, 0.0) / (2 * vol))) if vol > 0 else 0.5
        out.append((t, _fnum(k.get("high")), _fnum(k.get("low")), _fnum(k.get("close")), q * o, bs))
    return sorted(out) or None


# Истории открытого интереса многие биржи не публикуют — только то, что
# есть сейчас, зато по всем монетам одним запросом. Для них сервер пишет
# историю сам: раз в 15 минут снимок в свою маленькую базу. Свежие двое
# суток — каждые 15 минут, до недели — раз в час, до месяца — раз в четыре
# часа, дальше до года — раз в сутки: ровно тот шаг, с которым карта их и читает. Пока у монеты на
# бирже меньше восьми точек, биржа в её карте просто не участвует.
LIQ_OI_DB = os.environ.get("LIQ_OI_DB") or os.path.join(os.path.dirname(DB) or ".", "liq_oi.db")
LIQ_OI_EVERY = 900
LIQ_OI_MIN = 50_000
LIQ_OI_KEEP = 370 * 86400  # дольше года снимки не нужны ни одному окну


def _liq_oi_ro() -> sqlite3.Connection:
    """База снимков только на чтение: сборка карты, список монет и копилка
    в отдельном процессе ничего не пишут и таблиц не создают. Базы нет —
    sqlite3.Error, как и при любом сбое чтения."""
    return sqlite3.connect(f"file:{LIQ_OI_DB}?mode=ro", uri=True, timeout=8, check_same_thread=False)


def _liq_oi_con() -> sqlite3.Connection:
    con = sqlite3.connect(LIQ_OI_DB, timeout=8, check_same_thread=False)
    con.execute("CREATE TABLE IF NOT EXISTS oi_snap (ex TEXT NOT NULL, coin TEXT NOT NULL, t INTEGER NOT NULL, "
                "oi REAL NOT NULL, px REAL NOT NULL, PRIMARY KEY (coin, ex, t)) WITHOUT ROWID")
    # Первая версия писала только Hyperliquid, в свою таблицу, — переносим.
    if con.execute("SELECT 1 FROM sqlite_master WHERE name='hl_oi'").fetchone():
        con.execute("INSERT OR IGNORE INTO oi_snap SELECT 'Hyperliquid', coin, t, oi, 0 FROM hl_oi")
        con.execute("DROP TABLE hl_oi")
        con.commit()
    return con


# Акции и фонды на фьючерсных биржах — под разными именами: TSLA (OKX, Gate,
# Bitget), TSLAX — токенизированные xStocks (Kraken, HTX, dYdX), TSLASTOCK
# (MEXC). Для карты это одна бумага. Хвост снимаем только у тикеров отсюда:
# иначе TRX, SNX или IMX стали бы чужими монетами.
LIQ_STOCKS = frozenset({
    "AAPL", "ABBV", "ABT", "ACN", "AMD", "AMZN", "ASML", "AVGO", "BABA", "BAC", "COIN", "CRCL", "CRM", "CRWD", "CSCO",
    "CVX", "DIA", "GLD", "GME", "GOOG", "GOOGL", "GS", "HD", "HOOD", "IBM", "INTC", "IWM", "JNJ", "JPM", "KO", "LLY",
    "MA", "MCD", "META", "MRK", "MRVL", "MSFT", "MSTR", "MU", "NFLX", "NKE", "NVDA", "NVO", "ORCL", "PEP", "PFE", "PG",
    "PLTR", "PYPL", "QCOM", "QQQ", "RDDT", "SBUX", "SHOP", "SLV", "SMCI", "SOXL", "SPY", "TQQQ", "TSLA", "TSM", "UBER",
    "UNH", "USO", "V", "VOO", "VTI", "WMT", "XOM",
})


def _stock_base(s: str) -> str:
    """Имя акции у биржи → наше: TSLAX и TSLASTOCK → TSLA; не акция — как есть.
    Хвост X — только у тикеров от трёх букв: MUX, HDX и MAX — криптовалюты, а
    не Micron, Home Depot и Mastercard."""
    if s.endswith("STOCK") and s[:-5] in LIQ_STOCKS:
        return s[:-5]
    if s.endswith("X") and len(s) >= 4 and s[:-1] in LIQ_STOCKS:
        return s[:-1]
    return s


def _snap_sym(raw: str) -> str:
    """Тикер биржи → наш. «1000PEPE» не приводим: цена у него в тысячу раз
    больше, и снимок лёг бы на чужую ось. Акции — к одному имени (_stock_base)."""
    s = _stock_base(str(raw or "").upper())
    s = "BTC" if s == "XBT" else s
    return s if re.fullmatch(r"[A-Z][A-Z0-9]{1,11}", s) else ""


def _snap_hl() -> dict:
    got = hl_post({"type": "metaAndAssetCtxs"}, 15)
    out = {}
    if isinstance(got, list) and len(got) == 2:
        for m, c in zip(_jl(_jd(got[0]).get("universe")), _jl(got[1])):
            if not isinstance(m, dict) or not isinstance(c, dict):
                continue  # пара по номеру: чужой элемент — мимо, соседи не сдвигаются
            name = str(m.get("name") or "")
            px = _fnum(c.get("markPx"))
            if not m.get("isDelisted") and re.fullmatch(r"[A-Z0-9]{2,12}", name):
                out[name] = (_fnum(c.get("openInterest")) * px, px)
    return out


def _snap_add(out: dict, sym: str, usd: float, px: float) -> None:
    """Ещё один рынок монеты в снимок: интерес складывается, цена — первого
    рынка (основного, USDT), он идёт первым."""
    if sym and px > 0 and usd > 0:
        prev = out.get(sym)
        out[sym] = (prev[0] + usd, prev[1]) if prev else (usd, px)


def _snap_bitget() -> dict:
    """Bitget: USDT (BTCUSDT) и USDC (BTCPERP) — интерес в монетах. Инверсные
    публичный API сейчас не отдаёт (у BTC это ~4 % интереса Bitget)."""
    out: dict = {}
    for kind, quote in (("usdt-futures", "USDT"), ("usdc-futures", "PERP")):
        for r in _jrows(get_json(f"https://api.bitget.com/api/v2/mix/market/tickers?productType={kind}", 20), "data"):
            px = _fnum(r.get("markPrice")) or _fnum(r.get("lastPr"))
            _snap_add(out, _snap_sym(_quote_cut(str(r.get("symbol") or ""), (quote,))), _fnum(r.get("holdingAmount")) * px, px)
    return out


_mexc_size: dict = {"at": 0.0, "map": {}}


def _snap_mexc() -> dict:
    # Размер контракта меняется редко, а справочник весит два мегабайта —
    # берём его раз в шесть часов и держим прошлый, если биржа не ответила.
    if not _mexc_size["map"] or time.monotonic() - _mexc_size["at"] > 6 * 3600:
        got = {str(d.get("symbol") or ""): _fnum(d.get("contractSize"))
               for d in _jrows(get_json("https://contract.mexc.com/api/v1/contract/detail", 30), "data")}
        if got:
            _mexc_size.update(at=time.monotonic(), map=got)
    size = _mexc_size["map"]
    out: dict = {}
    # USDT первым — его цена в снимке; затем USDC, USD1 (контракт в монетах)
    # и инверсные BTC_USD (контракт в долларах: у BTC — $100).
    ticks = _jrows(get_json("https://contract.mexc.com/api/v1/contract/ticker", 20), "data")
    ticks.sort(key=lambda r: not str(r.get("symbol") or "").endswith("_USDT"))
    for r in ticks:
        s = str(r.get("symbol") or "")
        px = _fnum(r.get("fairPrice")) or _fnum(r.get("lastPrice"))
        k = size.get(s, 0.0)
        if base := _quote_cut(s, ("_USDT", "_USDC", "_USD1")):
            _snap_add(out, _snap_sym(base), _fnum(r.get("holdVol")) * k * px, px)
        elif base := _quote_cut(s, ("_USD",)):
            _snap_add(out, _snap_sym(base), _fnum(r.get("holdVol")) * k, px)
    return out


def _snap_kucoin() -> dict:
    """KuCoin: USDTM и USDCM — контракт в монетах (multiplier); инверсные
    XBTUSDM — контракт $1. Срочные (XBTMZ26) не берём."""
    out: dict = {}
    rows = [r for r in _jrows(get_json("https://api-futures.kucoin.com/api/v1/contracts/active", 25), "data") if r.get("status") == "Open"]
    rows.sort(key=lambda r: not str(r.get("symbol") or "").endswith("USDTM"))
    for r in rows:
        s, px = str(r.get("symbol") or ""), _fnum(r.get("markPrice"))
        sym = _snap_sym(r.get("baseCurrency"))
        if s.endswith(("USDTM", "USDCM")) and not r.get("isInverse"):
            _snap_add(out, sym, _fnum(r.get("openInterest")) * _fnum(r.get("multiplier")) * px, px)
        elif s.endswith("USDM") and r.get("isInverse"):
            _snap_add(out, sym, _fnum(r.get("openInterest")) * abs(_fnum(r.get("multiplier"))), px)
    return out


def _snap_kraken() -> dict:
    out = {}
    for r in _jrows(get_json("https://futures.kraken.com/derivatives/api/v3/tickers", 20), "tickers"):
        pair = str(r.get("pair") or "")
        if not str(r.get("symbol") or "").startswith("PF_") or not pair.endswith(":USD"):
            continue
        px = _fnum(r.get("markPrice"))
        if sym := _snap_sym(pair[:-4]):
            out[sym] = (_fnum(r.get("openInterest")) * px, px)
    return out


def _snap_phemex() -> dict:
    """Phemex: USDT и USDC — интерес в монетах; инверсные BTCUSD и cXXXUSD —
    в контрактах по $1 (у BTC это больше половины всего интереса)."""
    out: dict = {}
    for r in _jrows(get_json("https://api.phemex.com/md/v3/ticker/24hr/all", 20), "result"):
        s = str(r.get("symbol") or "")
        px = _fnum(r.get("markRp"))
        _snap_add(out, _snap_sym(_quote_cut(s, ("USDT", "USDC"))), _fnum(r.get("openInterestRv")) * px, px)
    for r in _jrows(get_json("https://api.phemex.com/md/ticker/24hr/all", 20), "result"):
        s = str(r.get("symbol") or "")
        base = s[1:-3] if s.startswith("c") else s[:-3]
        if s.endswith("USD") and (sym := _snap_sym(base)):
            _snap_add(out, sym, _fnum(r.get("openInterest")), _fnum(r.get("markPrice")) / 1e4)
    return out


def _snap_woo() -> dict:
    out = {}
    for r in _jrows(get_json("https://api.woox.io/v1/public/futures", 20), "rows"):
        s = str(r.get("symbol") or "")
        px = _fnum(r.get("mark_price"))
        if s.startswith("PERP_") and s.endswith("_USDT") and (sym := _snap_sym(s[5:-5])):
            out[sym] = (_fnum(r.get("open_interest")) * px, px)
    return out


def _snap_whitebit() -> dict:
    out = {}
    for r in _jrows(get_json("https://whitebit.com/api/v4/public/futures", 20), "result"):
        if r.get("product_type") != "Perpetual" or r.get("money_currency") != "USDT":
            continue
        px = _fnum(r.get("last_price"))
        if sym := _snap_sym(r.get("stock_currency")):
            out[sym] = (_fnum(r.get("open_interest")) * px, px)
    return out


def _snap_bitfinex() -> dict:
    out = {}
    for r in _jl(get_json("https://api-pub.bitfinex.com/v2/status/deriv?keys=ALL", 20)):
        key = str(r[0]) if isinstance(r, list) and len(r) > 18 else ""
        if key.startswith("t") and key.endswith("F0:USTF0"):
            px = _fnum(r[15]) or _fnum(r[3])
            if sym := _snap_sym(key[1:-8]):
                out[sym] = (_fnum(r[18]) * px, px)
    return out


def _snap_deribit() -> dict:
    out: dict = {}
    base = "https://www.deribit.com/api/v2/public/get_book_summary_by_currency?kind=future&currency="
    for cur in ("BTC", "ETH", "USDC"):
        for r in _jrows(get_json(base + cur, 20), "result"):
            name = str(r.get("instrument_name") or "")
            if not name.endswith("-PERPETUAL"):
                continue
            px = _fnum(r.get("mark_price"))
            head = name[:-len("-PERPETUAL")]
            # Обратные BTC-/ETH-PERPETUAL считают интерес в долларах, линейные
            # к USDC — в монетах.
            if "_" in head:
                sym, oi = _snap_sym(head.split("_")[0]), _fnum(r.get("open_interest")) * px
            else:
                sym, oi = _snap_sym(head), _fnum(r.get("open_interest"))
            if sym:
                prev = out.get(sym, (0.0, px))
                out[sym] = (prev[0] + oi, px)
    return out


def _snap_coinex() -> dict:
    out = {}
    for r in _jrows(get_json("https://api.coinex.com/v2/futures/ticker", 20), "data"):
        m = str(r.get("market") or "")
        px = _fnum(r.get("mark_price"))
        if m.endswith("USDT") and (sym := _snap_sym(m[:-4])):
            out[sym] = (_fnum(r.get("open_interest_volume")) * px, px)
    return out


def _snap_cbintl() -> dict:
    # Цены в справочнике Coinbase International нет — интерес в монетах,
    # в доллары его переводит liq_oi_sample по ценам других бирж.
    out = {}
    for r in _jrows(get_json("https://api.international.coinbase.com/api/v1/instruments", 20)):
        if r.get("type") == "PERP" and r.get("trading_state") == "TRADING":
            if sym := _snap_sym(r.get("base_asset_name")):
                out[sym] = (_fnum(r.get("open_interest")), 0.0, True)
    return out


def _snap_cryptocom() -> dict:
    out = {}
    for r in _jrows(get_json("https://api.crypto.com/exchange/v1/public/get-tickers", 20), "result", "data"):
        i = str(r.get("i") or "")
        px = _fnum(r.get("a"))
        if i.endswith("USD-PERP") and (sym := _snap_sym(i[:-8])):
            out[sym] = (_fnum(r.get("oi")) * px, px)
    return out


def _snap_paradex() -> dict:
    out = {}
    for r in _jrows(get_json("https://api.prod.paradex.trade/v1/markets/summary?market=ALL", 30), "results"):
        m = str(r.get("symbol") or "")
        px = _fnum(r.get("mark_price"))
        if m.endswith("-USD-PERP") and (sym := _snap_sym(m[:-9])):
            out[sym] = (_fnum(r.get("open_interest")) * px, px)
    return out


def _snap_lighter() -> dict:
    out = {}
    for r in _jrows(get_json("https://mainnet.zklighter.elliot.ai/api/v1/orderBookDetails", 25), "order_book_details"):
        px = _fnum(r.get("mark_price")) or _fnum(r.get("last_trade_price"))
        if r.get("market_type") == "perp" and r.get("status") == "active" and (sym := _snap_sym(r.get("symbol"))):
            out[sym] = (_fnum(r.get("open_interest")) * px, px)
    return out


def _snap_backpack() -> dict:
    marks = {str(r.get("symbol") or ""): _fnum(r.get("markPrice"))
             for r in _jrows(get_json("https://api.backpack.exchange/api/v1/markPrices", 20))}
    out = {}
    for r in _jrows(get_json("https://api.backpack.exchange/api/v1/openInterest", 20)):
        m = str(r.get("symbol") or "")
        px = marks.get(m, 0.0)
        if m.endswith("_USDC_PERP") and px > 0 and (sym := _snap_sym(m[:-10])):
            out[sym] = (_fnum(r.get("openInterest")) * px, px)
    return out


def _snap_orderly() -> dict:
    out = {}
    for r in _jrows(get_json("https://api.orderly.org/v1/public/futures", 20), "data", "rows"):
        m = str(r.get("symbol") or "")
        px = _fnum(r.get("mark_price"))
        if m.startswith("PERP_") and m.endswith("_USDC") and (sym := _snap_sym(m[5:-5])):
            out[sym] = (_fnum(r.get("open_interest")) * px, px)
    return out


def _snap_gmx() -> dict:
    """GMX: интерес лонгов и шортов в долларах с точностью 1e30; у одной
    монеты бывает несколько пулов — складываем."""
    out: dict = {}
    for r in _jrows(get_json("https://arbitrum-api.gmxinfra.io/markets/info", 25), "markets"):
        name = str(r.get("name") or "")
        if not r.get("isListed") or "/USD" not in name:
            continue
        sym = _snap_sym(name.split("/")[0])
        # Пул, а не стакан: лонги и шорты — отдельные позиции против пула, и
        # их сумма — все позиции. У бирж со стаканом интерес — одна сторона
        # (на столько же лонгов, сколько шортов), и модель откалибрована на
        # неё: GMX без деления весил бы вдвое, как Gate и Bybit до исправления.
        oi = (_fnum(r.get("openInterestLong")) + _fnum(r.get("openInterestShort"))) / 2 / 1e30
        if sym and oi > 0:
            out[sym] = (out.get(sym, (0.0,))[0] + oi, 0.0)
    return out


def _snap_bitstamp() -> dict:
    """Bitstamp — биржа Robinhood: фьючерсы Robinhood идут через неё, а своих
    открытых данных по ним у Robinhood нет."""
    out = {}
    for r in _jrows(get_json("https://www.bitstamp.net/api/v2/ticker/", 20)):
        pair = str(r.get("pair") or "")
        if r.get("market_type") == "PERPETUAL" and pair.endswith("/USD-PERP"):
            px = _fnum(r.get("mark_price")) or _fnum(r.get("last"))
            if sym := _snap_sym(pair[:-9]):
                out[sym] = (_fnum(r.get("open_interest")) * px, px)
    return out


def _snap_bitmex() -> dict:
    """BitMEX: все бессрочные одним запросом. Интерес — openValue в валюте
    расчёта: сатоши у XBt (и у квантовых ETHUSD), миллионные доли у USDt."""
    rows = _jrows(get_json("https://www.bitmex.com/api/v1/instrument/active", 20))
    xbt = next((_fnum(r.get("markPrice")) for r in rows if r.get("symbol") == "XBTUSD"), 0.0)
    out: dict = {}
    for r in rows:
        if r.get("typ") != "FFWCSX" or r.get("state") != "Open" or r.get("quoteCurrency") not in ("USD", "USDT"):
            continue
        settl, ov, px = r.get("settlCurrency"), _fnum(r.get("openValue")), _fnum(r.get("markPrice"))
        usd = ov / 1e8 * xbt if settl == "XBt" else ov / 1e6 if settl == "USDt" else 0.0
        if (sym := _snap_sym(str(r.get("underlying") or ""))) and usd > 0 and px > 0:
            old = out.get(sym, (0.0, px))
            out[sym] = (old[0] + usd, old[1])
    return out


# ApeX отдаёт интерес только по одной монете — берём крупнейшие.
LIQ_APEX = ("BTC", "ETH", "SOL", "XRP", "DOGE", "BNB", "HYPE", "SUI", "ADA", "LINK",
            "AVAX", "LTC", "TON", "TAO", "ENA", "TRX", "NEAR", "AAVE", "WLD", "ZEC")


def _snap_apex() -> dict:
    out: dict = {}

    def one(sym: str) -> None:
        r = (_jrows(get_json(f"https://pro.apex.exchange/api/v3/ticker?symbol={sym}USDT", 15), "data") or [{}])[0]
        px = _fnum(r.get("markPrice"))
        if px > 0:
            out[sym] = (_fnum(r.get("openInterest")) * px, px)
    with ThreadPoolExecutor(max_workers=5) as pool:
        list(pool.map(lambda s: _safe(one, s), LIQ_APEX))
    return out


def _snap_top(rows, key: str, n: int, pick, oi) -> dict:
    """Биржи, что отдают интерес только по одному рынку: берём n самых
    торгуемых — дальше интерес мал, а запросов было бы сотни. Места в n —
    только рынкам, что попадут на карту (pick): истёкшие срочные, 1000PEPE
    и токены-обёртки не вытесняют настоящие монеты. Рынки одной монеты
    (USDT, USDC, USD1) складываются; цена — у самого торгуемого."""
    picked = []
    for r in rows if isinstance(rows, list) else []:
        got = pick(r) if isinstance(r, dict) else None
        if got and got[2] > 0 and _snap_mkt(got[1]):
            picked.append((_fnum(r.get(key)), *got))
    picked.sort(key=lambda x: -x[0])
    picked = picked[:n]
    usd = [0.0] * len(picked)

    def take(i: int) -> None:
        try:
            usd[i] = oi(picked[i][2], picked[i][3])
        except Exception:  # noqa: BLE001 — один рынок не ответил
            usd[i] = 0.0

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(take, range(len(picked))))
    out: dict = {}
    for (_v, sym, _m, px), u in zip(picked, usd):
        if u > 0:
            prev = out.get(sym)
            out[sym] = (prev[0] + u, prev[1]) if prev else (u, px)
    return out


def _snap_mkt(v: object) -> bool:
    """Имя рынка биржи, что ложится в адрес запроса: буквы, цифры, «-» и «_»."""
    return isinstance(v, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,40}", v) is not None


def _quote_cut(s: str, quotes: tuple) -> str:
    """Тикер без котируемой валюты из списка; пусто — котировка не та."""
    for q in quotes:
        if s.endswith(q):
            return s[: -len(q)]
    return ""


def _snap_aster() -> dict:
    def pick(r):
        s = str(r.get("symbol") or "")
        sym = _snap_sym(_quote_cut(s, ("USDT", "USDC", "USD1")))
        return (sym, s, _fnum(r.get("lastPrice"))) if sym else None

    def oi(s: str, px: float) -> float:
        return _fnum(_jd(get_json(f"https://fapi.asterdex.com/fapi/v1/openInterest?symbol={s}", 10)).get("openInterest")) * px

    return _snap_top(_jrows(get_json("https://fapi.asterdex.com/fapi/v1/ticker/24hr", 20)), "quoteVolume", 60, pick, oi)


def _snap_delta(host: str) -> dict:
    """Delta Exchange и Delta Exchange India: интерес в долларах сразу, одним запросом."""
    out: dict = {}
    for r in _jrows(get_json(f"https://{host}/v2/tickers?contract_types=perpetual_futures", 25), "result"):
        px = _fnum(r.get("mark_price"))
        if (sym := _snap_sym(r.get("underlying_asset_symbol"))) and px > 0:
            prev = out.get(sym, (0.0, px))
            out[sym] = (prev[0] + _fnum(r.get("oi_value_usd")), px)
    return out


def _snap_bullish() -> dict:
    """Bullish: интерес только по одному рынку за запрос — бессрочных у него
    около полусотни, спрашиваем все."""
    # Имя рынка ложится в адрес запроса — только буквы, цифры и дефис.
    perps = [m["symbol"] for m in _jrows(get_json("https://api.exchange.bullish.com/trading-api/v1/markets", 20))
             if m.get("marketType") == "PERPETUAL" and _snap_mkt(m.get("symbol"))]
    out: dict = {}

    def one(m) -> None:
        r = _jd(get_json(f"https://api.exchange.bullish.com/trading-api/v1/markets/{m}/tick", 10))
        px = _fnum(r.get("markPrice")) or _fnum(r.get("last"))
        if (sym := _snap_sym(str(m).split("-")[0])) and px > 0:
            out[sym] = (_fnum(r.get("openInterestUSD")), px)

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda m: _safe(one, m), perps))
    return out


def _snap_bingx() -> dict:
    def pick(r):
        s = str(r.get("symbol") or "")
        sym = _snap_sym(_quote_cut(s, ("-USDT", "-USDC")))
        return (sym, s, _fnum(r.get("lastPrice"))) if sym else None

    def oi(s: str, _px: float) -> float:
        # BingX отдаёт интерес сразу в долларах.
        return _fnum(_jd(_jd(get_json(f"https://open-api.bingx.com/openApi/swap/v2/quote/openInterest?symbol={s}", 10)).get("data")).get("openInterest"))

    ticks = _jrows(get_json("https://open-api.bingx.com/openApi/swap/v2/quote/ticker", 20), "data")
    return _snap_top(ticks, "quoteVolume", 60, pick, oi)


def _snap_blofin() -> dict:
    """BloFin: интерес всех монет одним запросом, в монетах; цена — тикеры."""
    px = {str(r.get("instId") or ""): _fnum(r.get("last"))
          for r in _jrows(get_json("https://openapi.blofin.com/api/v1/market/tickers", 20), "data")}
    out = {}
    for r in _jrows(get_json("https://openapi.blofin.com/api/v1/market/open-interest", 20), "data"):
        inst = str(r.get("instId") or "")
        p = px.get(inst, 0.0)
        if inst.endswith("-USDT") and p > 0 and (sym := _snap_sym(inst[:-5])):
            out[sym] = (_fnum(r.get("openInterestCurrency")) * p, p)
    return out


# Zoomex не берём: его общий список тикеров отдаёт интерес Bybit (BTC
# $4,86 млрд — ровно Bybit), а запрос по одной монете — свой ($12 млн).
# С Bybit на карте это был бы двойной счёт.
def _snap_xt() -> dict:
    """XT.com отдаёт интерес по одному рынку — берём 60 самых торгуемых
    бессрочных. В тикерах лежат и давно закрытые рынки со старым объёмом
    (alpaca_usdt — тикер полуторагодовой давности): их отсекаем по времени
    тикера, как и истёкшие срочные вроде btc_usdt_230331."""
    fresh = time.time() * 1000 - 86_400_000

    def pick(r):
        s = str(r.get("s") or "")
        sym = _snap_sym(_quote_cut(s, ("_usdt",))) if _fnum(r.get("t")) > fresh else ""
        return (sym, s, _fnum(r.get("c"))) if sym else None

    def oi(s: str, _px: float) -> float:
        got = _jd(_jd(get_json(f"https://fapi.xt.com/future/market/v1/public/contract/open-interest?symbol={s}", 10)).get("result"))
        return _fnum(got.get("openInterestUsd"))

    ticks = _jrows(get_json("https://fapi.xt.com/future/market/v1/public/q/agg-tickers", 20), "result")
    return _snap_top(ticks, "v", 60, pick, oi)


def _snap_orangex() -> dict:
    """OrangeX: интерес всех бессрочных одним запросом, в монетах — одна
    сторона (CoinGecko показывает вдвое больше: медиана 2,03 по 544 рынкам
    — он складывает лонги и шорты). У BEAT — шестая биржа по интересу."""
    out: dict = {}
    for r in _jrows(get_json("https://api.orangex.com/api/v1/public/tickers?currency=PERPETUAL", 20), "result"):
        px = _fnum(r.get("mark_price")) or _fnum(r.get("last_price"))
        base = _quote_cut(str(r.get("instrument_name") or ""), ("-USDT-PERPETUAL",))
        if (sym := _snap_sym(base)) and px > 0:
            _snap_add(out, sym, _fnum(r.get("open_interest")) * px, px)
    return out


def _safe(fn, *a):
    try:
        return fn(*a)
    except Exception:  # noqa: BLE001 — одна монета не ответила
        return None


LIQ_SNAPS = (("Hyperliquid", _snap_hl), ("Bitget", _snap_bitget), ("MEXC", _snap_mexc), ("KuCoin", _snap_kucoin),
             ("Kraken", _snap_kraken), ("Phemex", _snap_phemex), ("WOO X", _snap_woo), ("WhiteBIT", _snap_whitebit),
             ("Bitfinex", _snap_bitfinex), ("Deribit", _snap_deribit), ("CoinEx", _snap_coinex),
             ("Coinbase Intl", _snap_cbintl), ("Crypto.com", _snap_cryptocom), ("Paradex", _snap_paradex),
             ("Lighter", _snap_lighter), ("Backpack", _snap_backpack), ("Orderly", _snap_orderly),
             ("GMX", _snap_gmx), ("Aster", _snap_aster), ("BingX", _snap_bingx),
             ("Bitstamp", _snap_bitstamp), ("BloFin", _snap_blofin), ("XT.com", _snap_xt),
             ("Bullish", _snap_bullish), ("BitMEX", _snap_bitmex), ("ApeX", _snap_apex), ("OrangeX", _snap_orangex),
             ("Delta", lambda: _snap_delta("api.delta.exchange")),
             ("Delta India", lambda: _snap_delta("api.india.delta.exchange")))


# Версия снимка биржи: растёт, когда в снимок добавились рынки (USDC,
# инверсные). Без пересчёта старой истории скачок интереса в момент выката
# (Phemex по BTC: $178M → $1209M за 15 минут) модель приняла бы за миллиард
# новых позиций по текущей цене.
LIQ_SNAP_VER = {"Phemex": 2, "MEXC": 2, "KuCoin": 2, "Bitget": 2, "Aster": 2, "BingX": 2, "GMX": 2}


def _liq_snap_rescale(con: sqlite3.Connection, rows: list, t: int) -> None:
    """Первый снимок новой версии биржи: её прошлый ряд по каждой монете
    умножается на «новый интерес / последний старый» — рынки, что добавились,
    были и раньше, просто не считались. Последний старый снимок старше двух
    шагов (служба стояла) — за это время рынок мог сдвинуться сам: такой ряд
    не пересчитываем, а убираем, он начнётся заново."""
    con.execute("CREATE TABLE IF NOT EXISTS oi_ver (ex TEXT PRIMARY KEY, ver INTEGER NOT NULL)")
    have = dict(con.execute("SELECT ex, ver FROM oi_ver").fetchall())
    for ex, ver in LIQ_SNAP_VER.items():
        new = {coin: oi for name, coin, _t, oi, _px in rows if name == ex}
        if have.get(ex, 1) >= ver or not new:
            continue  # уже пересчитана — или не ответила: пересчёт в следующий снимок
        for coin, oi in new.items():
            last = con.execute("SELECT t, oi FROM oi_snap WHERE ex=? AND coin=? AND t<? ORDER BY t DESC LIMIT 1",
                               (ex, coin, t)).fetchone()
            if last and last[1] > 0 and t - last[0] <= 2 * LIQ_OI_EVERY:
                con.execute("UPDATE oi_snap SET oi = oi * ? WHERE ex=? AND coin=? AND t<?", (oi / last[1], ex, coin, t))
            elif last:
                con.execute("DELETE FROM oi_snap WHERE ex=? AND coin=? AND t<?", (ex, coin, t))
        con.execute("INSERT OR REPLACE INTO oi_ver VALUES (?, ?)", (ex, ver))


def liq_oi_sample() -> dict:
    t = now() // LIQ_OI_EVERY * LIQ_OI_EVERY
    rows: list = []
    counts: dict = {}

    raw: dict = {}

    def one(src) -> None:
        name, fn = src
        try:
            got = fn() or {}
        except Exception:  # noqa: BLE001 — биржа не ответила: снимок без неё
            got = {}
        # Кривой ответ одной биржи не роняет снимок остальных: только
        # (монета → (интерес, цена[, в монетах])) с числами.
        raw[name] = {k: v for k, v in got.items() if isinstance(k, str) and wt_liqmap.SYM.fullmatch(k)
                     and isinstance(v, tuple) and 2 <= len(v) <= 3
                     and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in v[:2])} \
            if isinstance(got, dict) else {}

    with ThreadPoolExecutor(max_workers=len(LIQ_SNAPS)) as pool:
        list(pool.map(one, LIQ_SNAPS))
    # Цена монеты по всем биржам снимка — для тех, кто её не отдаёт: GMX даёт
    # интерес уже в долларах, Coinbase International — в монетах.
    pxs: dict = {}
    for got in raw.values():
        for sym, v in got.items():
            if v[1] > 0:
                pxs.setdefault(sym, []).append(v[1])
    mid = {k: sorted(v)[len(v) // 2] for k, v in pxs.items()}
    for name, got in raw.items():
        part = []
        for sym, v in got.items():
            oi, px = v[0], v[1]
            if px <= 0:
                px = mid.get(sym, 0.0)
                if len(v) > 2 and v[2]:
                    oi *= px
            # Последние ворота перед базой: бесконечность (NaN отсекает и
            # сравнение) и неправдоподобные суммы — не снимок.
            if LIQ_OI_MIN <= oi < 1e13 and 0 < px < 1e9:
                part.append((name, sym, t, float(oi), float(px)))
        counts[name] = len(part)
        rows.extend(part)
    con = _liq_oi_con()
    try:
        _liq_snap_rescale(con, rows, t)
        con.executemany("INSERT OR REPLACE INTO oi_snap VALUES (?,?,?,?,?)", rows)
        # Прореживание: чем старше, тем реже — под шаг свечей карты.
        con.execute("DELETE FROM oi_snap WHERE t < ? AND t % 3600 != 0", (t - 2 * 86400,))
        con.execute("DELETE FROM oi_snap WHERE t < ? AND t % 14400 != 0", (t - 8 * 86400,))
        # Окна карты до года — дневными свечами: старше месяца — по снимку на
        # полночь, старше LIQ_OI_KEEP — ничего (самочистка).
        con.execute("DELETE FROM oi_snap WHERE t < ? AND t % 86400 != 0", (t - 32 * 86400,))
        con.execute("DELETE FROM oi_snap WHERE t < ?", (t - LIQ_OI_KEEP,))
        con.commit()
    finally:
        con.close()
    return counts


def liq_oi_refresher() -> None:
    while True:
        try:
            liq_oi_sample()
        except Exception as e:  # noqa: BLE001 — сбой одного снимка не рвёт ряд
            print(f"liq oi: {e}", file=sys.stderr)
        time.sleep(LIQ_OI_EVERY - now() % LIQ_OI_EVERY + 5)


def _liq_hl_candles(sym: str, period: str, n: int) -> list | None:
    """Свечи Hyperliquid — опора для монет, которых нет на биржах с историей."""
    sec = _LIQ_SEC[period]
    end = now() * 1000
    kl = hl_post({"type": "candleSnapshot", "req": {"coin": sym, "interval": period,
                                                    "startTime": end - sec * n * 1000, "endTime": end}}, 15)
    rows = _jrows(kl)
    if len(rows) < 8:
        return None
    return [(_jt(k.get("t")) // 1000, _fnum(k.get("h")), _fnum(k.get("l")), _fnum(k.get("c")), 0.0, 0.5) for k in rows]


def _liq_sampled(sym: str, period: str, n: int, ref: list, px: float) -> dict:
    """Ряды бирж со своей историей: снимок интереса к каждой свече опоры.

    Цены у всех бирж на одной монете почти одни и те же, поэтому свечи берём
    у опорной биржи, а от снимков — только интерес. Биржу, чья цена в
    снимке дальше 3% от опорной, не берём: под тем же тикером у неё другая
    монета."""
    sec = _LIQ_SEC[period]
    con = _liq_oi_ro()
    try:
        snaps = con.execute("SELECT ex, t, oi, px FROM oi_snap WHERE coin=? AND t >= ? ORDER BY ex, t",
                            (sym, now() - sec * (n + 2))).fetchall()
    finally:
        con.close()
    by: dict = {}
    for ex, t, oi, spx in snaps:
        by.setdefault(ex, []).append((t, oi, spx))
    out = {}
    for ex, sn in by.items():
        if len(sn) < 8 or (sn[-1][2] > 0 and px > 0 and abs(sn[-1][2] / px - 1) > 0.03):
            continue
        # Интерес строки — на начало её свечи, как у бирж со своей историей:
        # последний снимок не позже t (и не старше свечи). Раньше брался снимок
        # на конец свечи, и рост интереса ложился на свечу раньше — у окон по
        # дням на цены прошлых суток. Доля покупок — опорной биржи: своей у
        # снимка нет, а у опоры она лучше, чем «поровну».
        rows, j = [], -1
        for t, h, lo, c, _oi, bs in ref:
            while j + 1 < len(sn) and sn[j + 1][0] <= t:
                j += 1
            if j >= 0 and t - sn[j][0] < sec:
                rows.append((t, h, lo, c, sn[j][1], bs))
        if len(rows) >= 8:
            out[ex] = rows
    return out


def _liq_stock(fn):
    """Kraken, HTX и dYdX держат часть акций как токенизированные xStocks
    (TSLAX): под своим именем ряда нет — берём под этим."""
    def wrapped(sym: str, period: str, n: int):
        rows = fn(sym, period, n)
        if (not rows or len(rows) < 8) and sym in LIQ_STOCKS and len(sym) >= 3:
            return fn(f"{sym}X", period, n) or rows
        return rows
    return wrapped


def _liq_mult(fn):
    """Binance и Bybit держат дешёвые монеты как 1000PEPE: цена в свече —
    за тысячу монет, интерес в долларах — тот же. Не нашлось под своим
    именем — ищем под множителем и делим цену обратно."""
    def wrapped(sym: str, period: str, n: int):
        rows = fn(sym, period, n)
        if (rows and len(rows) >= 8) or sym in ("BTC", "ETH", "SOL", "XRP", "BNB"):
            return rows
        for m in ("1000", "1000000"):
            got = fn(m + sym, period, n)
            if got and len(got) >= 8:
                k = float(m)
                return [(t, h / k, lo / k, c / k, oi, bs) for t, h, lo, c, oi, bs in got]
        return rows
    return wrapped


LIQ_SOURCES = (("Binance", _liq_mult(_liq_binance)), ("OKX", _liq_okx), ("Bybit", _liq_mult(_liq_bybit)),
               ("Gate", _liq_gate), ("HTX", _liq_stock(_liq_htx)), ("dYdX", _liq_stock(_liq_dydx)),
               ("Kraken", _liq_stock(_liq_kraken)))


# Монеты, по которым строится карта: бессрочные фьючерсы на Binance, OKX,
# Bybit, Gate, HTX, dYdX и Hyperliquid, по обороту за сутки; метки бирж со
# своей историей интереса — по мере того, как она копится. Список раз в час, из открытых тикеров.
LIQ_COINS_TTL = 3600.0
LIQ_COINS_MIN_VOL = 50_000
_liq_coins_cache: dict = {}


def _liq_sym(raw: str) -> str:
    """«1000PEPE» → «PEPE»: у Binance дробные монеты идут тысячами."""
    s = _stock_base(re.sub(r"^(1000000|100000|10000|1000)(?=[A-Z])", "", raw.upper()))
    return s if re.fullmatch(r"[A-Z0-9]{2,12}", s) else ""


def liq_coins() -> dict:
    with _liq_lock:
        hit = _liq_coins_cache.get("all")
        if hit and time.monotonic() - hit[0] < LIQ_COINS_TTL:
            return hit[1]
        # Устаревший список отдаём сразу, новый собирается в фоне.
        if hit and "coins" not in _liq_busy:
            _liq_busy.add("coins")
            threading.Thread(target=_liq_coins_bg, daemon=True).start()
    if hit:
        return hit[1]
    return _liq_coins_build()


def _liq_coins_bg() -> None:
    try:
        _liq_coins_build()
    except Exception as e:  # noqa: BLE001
        print(f"liq coins: {e}", file=sys.stderr)
    finally:
        with _liq_lock:
            _liq_busy.discard("coins")


# Наибольшее плечо монеты на каждой бирже — из открытых справочников бирж.
# У альткоинов оно обычно 10–25× (медиана — 20×), а модель без него давала
# всем до 75×: уровни 50–75× в 1–2 % от цены, которых на бирже нет.
LIQ_LEVS_TTL = 6 * 3600.0
_liq_levs_cache: dict = {}


def _lev_num(v) -> int:
    """Плечо из справочника: целое 1–1000, иначе 0."""
    f = _fnum(v)
    return int(f) if 1 <= f <= 1000 else 0


def _liq_levs_build() -> dict:
    """{биржа: {монета: наибольшее плечо}} по открытым справочникам бирж."""
    out: dict = {}

    def put(ex: str, raw, lev) -> None:
        sym, v = _snap_sym(str(raw or "")), _lev_num(lev)
        if sym and v:
            book = out.setdefault(ex, {})
            book[sym] = max(book.get(sym, 0), v)

    def okx() -> None:
        for d in _jrows(get_json("https://www.okx.com/api/v5/public/instruments?instType=SWAP", 20), "data"):
            if (base := _quote_cut(str(d.get("instId") or ""), ("-USDT-SWAP",))):
                put("OKX", base, d.get("lever"))

    def gate() -> None:
        for d in _jrows(get_json("https://api.gateio.ws/api/v4/futures/usdt/contracts", 20)):
            if (base := _quote_cut(str(d.get("name") or ""), ("_USDT",))):
                put("Gate", base, d.get("leverage_max"))

    def bitget() -> None:
        for d in _jrows(get_json("https://api.bitget.com/api/v2/mix/market/contracts?productType=usdt-futures", 20), "data"):
            put("Bitget", d.get("baseCoin"), d.get("maxLever"))

    def mexc() -> None:
        for d in _jrows(get_json("https://contract.mexc.com/api/v1/contract/detail", 30), "data"):
            if (base := _quote_cut(str(d.get("symbol") or ""), ("_USDT",))):
                put("MEXC", base, d.get("maxLeverage"))

    def kucoin() -> None:
        for d in _jrows(get_json("https://api-futures.kucoin.com/api/v1/contracts/active", 20), "data"):
            if d.get("quoteCurrency") == "USDT":
                put("KuCoin", d.get("baseCurrency"), d.get("maxLeverage"))

    def hyper() -> None:
        for u in _jl(_jd(hl_post({"type": "meta"}, 15)).get("universe")):
            if isinstance(u, dict):
                put("Hyperliquid", u.get("name"), u.get("maxLeverage"))

    def dydx() -> None:
        for k, m in _jd(_jd(get_json("https://indexer.dydx.trade/v4/perpetualMarkets?limit=1000", 20)).get("markets")).items():
            imf = _fnum(_jd(m).get("initialMarginFraction"))
            if (base := _quote_cut(str(k), ("-USD",))) and imf > 0:
                put("dYdX", base, round(1 / imf))

    def blofin() -> None:
        for d in _jrows(get_json("https://openapi.blofin.com/api/v1/market/instruments", 20), "data"):
            if (base := _quote_cut(str(d.get("instId") or ""), ("-USDT",))):
                put("BloFin", base, d.get("maxLeverage"))

    def orangex() -> None:
        for d in _jrows(get_json("https://api.orangex.com/api/v1/public/get_instruments?currency=PERPETUAL&kind=perpetual", 20), "result"):
            if (base := _quote_cut(str(d.get("instrument_name") or ""), ("-USDT-PERPETUAL",))):
                put("OrangeX", base, d.get("leverage"))

    def phemex() -> None:
        for d in _jrows(_jd(get_json("https://api.phemex.com/public/products", 30)).get("data"), "perpProductsV2"):
            if d.get("settleCurrency") == "USDT" and (base := _quote_cut(str(d.get("symbol") or ""), ("USDT",))):
                put("Phemex", base, d.get("maxLeverage"))

    def bybit() -> None:
        cursor = ""
        for _ in range(5):
            got = _jd(_jd(get_json("https://api.bybit.com/v5/market/instruments-info?category=linear&limit=1000"
                                   + (f"&cursor={urllib.parse.quote(cursor)}" if cursor else ""), 20)).get("result"))
            for d in _jl(got.get("list")):
                if isinstance(d, dict) and d.get("quoteCoin") == "USDT" and d.get("contractType") == "LinearPerpetual":
                    put("Bybit", d.get("baseCoin"), _jd(d.get("leverageFilter")).get("maxLeverage"))
            cursor = str(got.get("nextPageCursor") or "")
            if not cursor:
                break

    def safe(fn) -> None:
        try:
            fn()
        except Exception:  # noqa: BLE001 — биржа не ответила: её плечи — по остальным
            pass

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(safe, (okx, gate, bitget, mexc, kucoin, hyper, dydx, blofin, orangex, phemex, bybit)))
    if out:
        with _liq_lock:
            _liq_levs_cache["all"] = (time.monotonic(), out)
    return out


def _liq_levs_bg() -> None:
    try:
        _liq_levs_build()
    except Exception as e:  # noqa: BLE001
        print(f"liq levs: {e}", file=sys.stderr)
    finally:
        with _liq_lock:
            _liq_busy.discard("levs")


def _liq_levs(sym: str) -> dict:
    """Наибольшее плечо монеты по биржам: {биржа: плечо}. Таблицы ещё нет
    или она старше LIQ_LEVS_TTL — собирается в фоне, карта её не ждёт."""
    with _liq_lock:
        hit = _liq_levs_cache.get("all")
        if (not hit or time.monotonic() - hit[0] >= LIQ_LEVS_TTL) and "levs" not in _liq_busy:
            _liq_busy.add("levs")
            threading.Thread(target=_liq_levs_bg, daemon=True).start()
    return {ex: book[sym] for ex, book in (hit[1] if hit else {}).items() if sym in book}


def _liq_coins_build() -> dict:
    vol: dict[str, float] = {}
    ex: dict[str, set] = {}

    def add(raw: str, v: float, name: str) -> None:
        sym = _liq_sym(raw)
        if not sym or v <= 0:
            return
        vol[sym] = vol.get(sym, 0.0) + v
        ex.setdefault(sym, set()).add(name)

    def binance() -> None:
        for r in _jrows(get_json("https://fapi.binance.com/fapi/v1/ticker/24hr", 20)):
            s = str(r.get("symbol") or "")
            if s.endswith("USDT"):
                add(s[:-4], _fnum(r.get("quoteVolume")), "Binance")

    def okx() -> None:
        for r in _jrows(get_json("https://www.okx.com/api/v5/market/tickers?instType=SWAP", 20), "data"):
            inst = str(r.get("instId") or "")
            if inst.endswith("-USDT-SWAP"):
                add(inst.split("-")[0], _fnum(r.get("volCcy24h")) * _fnum(r.get("last")), "OKX")

    def gate() -> None:
        for r in _jrows(get_json("https://api.gateio.ws/api/v4/futures/usdt/tickers", 20)):
            c = str(r.get("contract") or "")
            if c.endswith("_USDT"):
                add(c[:-5], _fnum(r.get("volume_24h_quote")), "Gate")

    def safe(fn) -> None:
        try:
            fn()
        except Exception:  # noqa: BLE001 — биржа недоступна: список без неё
            pass

    def bybit() -> None:
        for t in _jrows(get_json("https://api.bybit.com/v5/market/tickers?category=linear", 20), "result", "list"):
            s = str(t.get("symbol") or "")
            if s.endswith("USDT"):
                add(s[:-4], _fnum(t.get("turnover24h")), "Bybit")

    def htx() -> None:
        for t in _jrows(get_json("https://api.hbdm.com/linear-swap-ex/market/detail/batch_merged?business_type=swap", 20), "ticks"):
            c = str(t.get("contract_code") or "")
            if c.endswith("-USDT"):
                add(c[:-5], _fnum(t.get("trade_turnover")), "HTX")

    def dydx() -> None:
        for k, m in _jd(_jd(get_json("https://indexer.dydx.trade/v4/perpetualMarkets?limit=1000", 20)).get("markets")).items():
            if str(k).endswith("-USD") and isinstance(m, dict) and m.get("status") == "ACTIVE":
                add(str(k)[:-4], _fnum(m.get("volume24H")), "dYdX")

    def hyper() -> None:
        # Оборот Hyperliquid — для монет, которых нет больше нигде: карту им
        # строит своя история интереса и свечи Hyperliquid.
        got = hl_post({"type": "metaAndAssetCtxs"}, 15)
        if not isinstance(got, list) or len(got) < 2:
            return
        for m, c in zip(_jl(_jd(got[0]).get("universe")), _jl(got[1])):
            if not isinstance(m, dict) or not isinstance(c, dict):
                continue
            name = str(m.get("name") or "")
            if not m.get("isDelisted") and re.fullmatch(r"[A-Z0-9]{2,12}", name):
                vol[name] = vol.get(name, 0.0) + _fnum(c.get("dayNtlVlm"))
                ex.setdefault(name, set())

    with ThreadPoolExecutor(max_workers=7) as pool:
        list(pool.map(safe, (binance, okx, bybit, gate, htx, hyper, dydx)))
    # Биржи со своей историей — меткой у монеты, когда точек уже хватает.
    try:
        con = _liq_oi_ro()
        try:
            for coin, name in con.execute("SELECT coin, ex FROM oi_snap WHERE t >= ? GROUP BY coin, ex "
                                          "HAVING COUNT(*) >= 8", (now() - 3 * 86400,)):
                if coin in vol:
                    ex.setdefault(coin, set()).add(name)
        finally:
            con.close()
    except sqlite3.Error:
        pass
    for k in ex:
        if not ex[k]:
            ex[k].add("Hyperliquid")  # монета есть только там
    coins = sorted(({"s": k, "v": round(v), "ex": sorted(ex.get(k, ()))} for k, v in vol.items() if v >= LIQ_COINS_MIN_VOL),
                   key=lambda c: -c["v"])
    res = {"ok": bool(coins), "coins": coins, "at": now()}
    if coins:
        with _liq_lock:
            _liq_coins_cache["all"] = (time.monotonic(), res)
    return res


# Бюджет сбора бирж для одной карты, с: биржа, что не ответила за это время,
# в этот раз просто не участвует. Кэш и фоновый пересчёт — в wt_liqmap.
LIQ_BUDGET = 12.0
# Предыстория карты (дневные ряды за ~три года, wt_liqmap.PRE) — длиннее:
# OKX отдаёт её страницами по сто дней. Собирается в фоне, раз в несколько часов.
LIQ_PRE_BUDGET = 45.0
# Прогрев — раз в пять минут и шесть монет: карта стоит около секунды
# процессора, и тридцать карт каждые сто секунд отнимали треть ядра у общей
# сборки — та не укладывалась в бюджет и теряла фандинг. Открытая карта и так
# отдаётся сразу из памяти и обновляется в фоне.
LIQ_WARM_EVERY = 300
LIQ_WARM_COINS = 6
_liq_busy: set = set()


# Настоящие ликвидации бирж (лента liq_ev, 7 дней) — к свечам карты: на
# графике видно, где они случились на самом деле, и модель можно сверить с
# ними глазами. Модуль карты в базу не ходит — границы свечей (ohlc_t) он
# отдаёт, суммы по ним кладёт сервер. Минуту — из кэша.
LIQ_REAL_TTL = 60.0
_liq_real: dict = {}
_liq_comp: dict = {}


def _liq_real_rows(sym: str, edges: list) -> tuple | None:
    """([[лонги $, шорты $] по свечам], с какого времени есть лента) или None."""
    key = (sym, edges[0], edges[-1], len(edges))
    t = time.monotonic()
    with _liq_lock:
        hit = _liq_real.get(key)
        if hit and t - hit[0] < LIQ_REAL_TTL:
            return hit[1]
    try:
        con = _liq_oi_ro()
        try:
            ev = con.execute("SELECT t, side, usd FROM liq_ev WHERE sym=? AND t>=? AND t<?",
                             (sym, edges[0] * 1000, edges[-1] * 1000)).fetchall()
            first = con.execute("SELECT MIN(t) FROM liq_ev").fetchone()[0]
        finally:
            con.close()
    except sqlite3.Error:
        return None  # ленты ещё нет
    real = [[0.0, 0.0] for _ in range(len(edges) - 1)]
    for ts, side, usd in ev:
        i = bisect.bisect_right(edges, ts / 1000) - 1
        if 0 <= i < len(real) and isinstance(usd, (int, float)) and 0 < usd < 1e13:  # NaN в базе — мимо
            real[i][0 if side else 1] += usd  # side 1 — ликвидирован лонг
    got = ([[round(a), round(b)] for a, b in real], int(first // 1000) if first else None)
    with _liq_lock:
        if len(_liq_real) > 500:
            _liq_real.clear()
        _liq_real[key] = (t, got)
    return got


def liq_map(sym: object, rng: object, wait: float = wt_liqmap.COLD_WAIT) -> dict:
    """Ответ /api/liqmap: карта модуля и настоящие ликвидации по её свечам
    (real, real_from). Пока ни карта, ни лента не сменились — тот же объект:
    маршрут не кодирует его заново (_json_public)."""
    res = wt_liqmap.liq_map(sym, rng, wait)
    edges = res.get("ohlc_t") if res.get("ok") else None
    got = _liq_real_rows(res["sym"], edges) if edges else None
    if got is None:
        return res
    key = (res["sym"], res["range"])
    with _liq_lock:
        c = _liq_comp.get(key)
        if c and c[0] is res and c[1] is got:
            return c[2]
        out = {**res, "real": got[0], "real_from": got[1]}
        _liq_comp.pop(key, None)
        _liq_comp[key] = (res, got, out)
        while len(_liq_comp) > 300:
            _liq_comp.pop(next(iter(_liq_comp)))
    return out


# Свои разделы — халвинг, страх и жадность, альтсезон, доминация, ETF, рынки в меню —
# обновляются сами, а не запросом человека: раз в CACHE_TICK секунд сервер
# спрашивает каждый модуль, и ответ старше своего TTL модуль пересобирает в
# фоне одним потоком. Человек всегда берёт готовый кэш — и утром, когда ночью
# экран никто не открывал (раньше первый видел вчерашний ответ, а халвинг
# вообще обновлялся только запросами). Лимиты источников — те же: модуль
# идёт в сеть не чаще своего TTL (TFTC — раз в час, CoinMarketCap — по
# бюджету кредитов). Свой поток, а не круг карт ликвидаций: тот длится минуты.
CACHE_TICK = 60.0


def _cache_modules() -> tuple:
    """(имя, как спросить) — по модулю; wait=0: поток не ждёт сборку, она идёт в фоне."""
    return (
        ("halving", halving_data),
        ("fng", lambda: fng_data(wait=0)),
        ("dom", lambda: dom_data(wait=0)),
        ("mcap", lambda: mcap_data(wait=0)),
        ("etf", etf_data),
        ("markets", lambda: markets_refresh()),
        ("screener", lambda: screener_refresh()),
    )


def cache_refresher() -> None:
    """Держит свежими общие ответы разделов (см. CACHE_TICK)."""
    time.sleep(5)
    while True:
        for name, ask in _cache_modules():
            try:
                ask()
            except Exception as e:  # noqa: BLE001 — один раздел не останавливает остальные
                sys.stderr.write(f"[api] обновление кэша {name}: {type(e).__name__}: {e}\n")
        time.sleep(CACHE_TICK)


# Копия карт ликвидаций на диске (как у халвинга): после перезапуска тёплые
# карты отдаются сразу, а не через минуту сборки. Читается один раз при
# запуске (wire), пишется целиком после каждого круга прогрева — во временный
# файл и подменой; файл больше LIQ_DISK_MAX не читается (подложенный или
# испорченный), каждое поле проверяет wt_liqmap.restore.
LIQ_DISK = "liqmap.json"
LIQ_DISK_MAX = 16 * 2 ** 20


def liq_disk_load() -> int:
    """Карты из копии на диске — в кэш модуля. Вернёт, сколько принято."""
    if not CACHE_DIR:
        return 0
    path = os.path.join(CACHE_DIR, LIQ_DISK)
    try:
        if os.path.getsize(path) > LIQ_DISK_MAX:
            return 0
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError, RecursionError):
        return 0
    return wt_liqmap.restore(data)


def liq_disk_save() -> None:
    """Все карты кэша — на диск одним файлом (временный файл и подмена)."""
    if not CACHE_DIR:
        return
    path = os.path.join(CACHE_DIR, LIQ_DISK)
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        raw = json.dumps(wt_liqmap.dump(), separators=(",", ":"), allow_nan=False)
        if len(raw) > LIQ_DISK_MAX:
            return
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(raw)
        os.replace(tmp, path)
    except (OSError, TypeError, ValueError) as e:
        sys.stderr.write(f"[api] копия карт ликвидаций: {e}\n")
        try:
            os.remove(tmp)
        except OSError:
            pass


def liq_warm_refresher() -> None:
    """Держит тёплыми карты самых торгуемых монет по всем окнам."""
    time.sleep(20)
    while True:
        try:
            # Календарь — после опционов прошлого круга: в нём их экспирации;
            # первая сборка (отчёты компаний по дню за запрос) идёт здесь,
            # а не в чьём-то запросе.
            calendar_data()
        except Exception:  # noqa: BLE001
            pass
        for sym in OPT_SYMS:  # и опционы — по одной монете, без своих потоков
            try:
                cached_bg(_OPT, sym, OPT_TTL, lambda s=sym: _opt_build(s), wait=True)
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.5)
        try:
            listed = [c["s"] for c in (liq_coins().get("coins") or [])[:LIQ_WARM_COINS]]
        except Exception:  # noqa: BLE001
            listed = []
        for sym in listed or ["BTC", "ETH", "SOL", "XRP", "HYPE", "DOGE"]:
            for rng in LIQ_RANGES:
                time.sleep(1.0)  # между картами — дать поработать остальным
                try:
                    wt_liqmap.warm(sym, rng)  # свежая — ничего, иначе собирает здесь
                except Exception as e:  # noqa: BLE001
                    print(f"liq warm {sym} {rng}: {e}", file=sys.stderr)
        liq_disk_save()
        time.sleep(LIQ_WARM_EVERY)


# Дневные ряды бирж — копим у себя: Binance отдаёт историю интереса только
# за 30 дней, HTX — за 180, Gate и dYdX — за 400. Каждая загрузка предыстории
# (раз в 6 ч на монету) кладёт закрытые дни в базу, а следующая подклеивает
# сохранённые дни перед тем, что отдала биржа: история растёт на день в
# день. Запросов к биржам не прибавляется. Старше LIQ_DAY_KEEP — вон.
LIQ_DAY_KEEP = 1100 * 86400
# Писать в копилку — только сама служба (флаг ставит wire() при запуске).
# Отдельный процесс (проверка, бэктест, разовый скрипт) только читает, и
# базу открывает только на чтение: боевую базу он не трогает.
LIQ_DAY_WRITE = False


def _liq_day_k(con: sqlite3.Connection, sym: str, ex: str, rows: list) -> float:
    """Множитель сохранённых дней к свежему ряду — по дням, что есть и в
    свежем ряду, и в копилке. Тот же день у той же биржи — то же число,
    множитель 1. Иначе поменялось, что считается интересом (добавились
    USDC-рынки Binance; Bybit — с одной стороны вместо двух): без пересчёта
    на стыке была бы ступенька, и модель приняла бы её за открытие или
    закрытие позиций."""
    # По всем общим дням — медиана: самый старый день, что отдала биржа,
    # бывает выбросом, и по нему одному вся сохранённая история уехала бы.
    fresh = {r[0]: r[4] for r in rows}
    k = sorted(fresh[t] / oi for t, oi in con.execute(
        "SELECT t, oi FROM liq_day WHERE coin=? AND ex=? AND t>=?", (sym, ex, rows[0][0])).fetchall()
        if oi > 0 and fresh.get(t, 0) > 0)
    return k[len(k) // 2] if k else 1.0


def _liq_day_old(con: sqlite3.Connection, sym: str, ex: str, rows: list, k: float) -> list:
    old = con.execute("SELECT t, hi, lo, c, oi, bs FROM liq_day WHERE coin=? AND ex=? AND t<? ORDER BY t",
                      (sym, ex, rows[0][0])).fetchall()
    return [(t, hi, lo, c, oi * k, bs) for t, hi, lo, c, oi, bs in old]


def _liq_day_read(sym: str, got: dict) -> dict:
    """Ряды бирж с подклеенными сохранёнными днями — только чтение."""
    try:
        con = _liq_oi_ro()
        try:
            out = {}
            for ex, rows in got.items():
                out[ex] = _liq_day_old(con, sym, ex, rows, _liq_day_k(con, sym, ex, rows)) + list(rows)
        finally:
            con.close()
    except sqlite3.Error:
        return got  # базы или копилки ещё нет
    return out


def _liq_day_keep(sym: str, got: dict) -> dict:
    """Ряды бирж с подклеенными сохранёнными днями; закрытые дни — в базу
    (только у службы, LIQ_DAY_WRITE). База недоступна — ряды как были."""
    if not LIQ_DAY_WRITE:
        return _liq_day_read(sym, got)
    try:
        con = _liq_oi_con()
        try:
            con.execute("CREATE TABLE IF NOT EXISTS liq_day (ex TEXT NOT NULL, coin TEXT NOT NULL, t INTEGER NOT NULL, "
                        "hi REAL NOT NULL, lo REAL NOT NULL, c REAL NOT NULL, oi REAL NOT NULL, bs REAL NOT NULL, "
                        "PRIMARY KEY (coin, ex, t)) WITHOUT ROWID")
            out = {}
            for ex, rows in got.items():
                k = _liq_day_k(con, sym, ex, rows)
                if k != 1.0:  # пересчёт — в базу, чтобы стык не вернулся завтра
                    con.execute("UPDATE liq_day SET oi = oi * ? WHERE coin=? AND ex=? AND t<?", (k, sym, ex, rows[0][0]))
                out[ex] = _liq_day_old(con, sym, ex, rows, 1.0) + list(rows)
                # Последняя строка — идущий день: свеча не закрыта, не храним.
                con.executemany("INSERT OR REPLACE INTO liq_day VALUES (?,?,?,?,?,?,?,?)",
                                [(ex, sym, *r) for r in rows[:-1]])
            con.execute("DELETE FROM liq_day WHERE t < ?", (now() - LIQ_DAY_KEEP,))
            con.commit()
        finally:
            con.close()
    except sqlite3.Error as e:
        print(f"liq day: {e}", file=sys.stderr)
        return got
    return out


# Неликвидная пара: свечей без сделок больше LIQ_THIN_FLAT или закрытие в
# середине (медиана) дальше LIQ_THIN_DEV от опорной. Сверка по 7 монетам и
# трём шагам: у ликвидных рядов медиана ≤ 0,27 % и почти нет пустых свечей;
# dYdX на DOT, APT, AAVE, TIA — 54–99 % пустых свечей и медиана 0,3–1,7 %.
LIQ_THIN_FLAT = 0.2
LIQ_THIN_DEV = 0.003


def _liq_thin(rows: list, ref: list) -> bool:
    rm = {r[0]: r[3] for r in ref}
    dev = sorted(abs(r[3] / rm[r[0]] - 1) for r in rows if rm.get(r[0], 0) > 0 and r[3] > 0)
    if len(dev) < 8:
        return False
    flat = sum(1 for r in rows if r[1] <= r[2]) / len(rows)
    return flat > LIQ_THIN_FLAT or dev[len(dev) // 2] > LIQ_THIN_DEV


def _liq_on_ref(rows: list, ref: list) -> list:
    """Ряд неликвидной пары на свечах опорной биржи: интерес и доля покупок —
    свои, цены — опорной. Ликвидирует биржа по оракулу или индексу, а не по
    редким сделкам: у dYdX DOT 35 свечей из 48 без сделок, а сделки — на
    1–1,5 % в стороне; по ним модель жгла уровни, где рынка не было."""
    rm = {r[0]: r for r in ref}
    return [(t, rm[t][1], rm[t][2], rm[t][3], oi, bs) if t in rm else (t, h, lo, c, oi, bs)
            for t, h, lo, c, oi, bs in rows]


def _liq_scale(px: float, mid: float) -> float:
    """Та же монета в другом масштабе цены: OKX котирует ANTHROPIC и OPENAI
    в десять раз дешевле остальных ($137 против $1 370) — и держит 81 %
    интереса ANTHROPIC, а карта его выбрасывала как чужую монету. Цена
    ровно в 10ᵏ раз (±3 %) — множитель для свечей (интерес в долларах тот
    же); иначе 0."""
    if px <= 0 or mid <= 0:
        return 0.0
    k = round(math.log10(mid / px))
    return 10.0 ** k if 1 <= abs(k) <= 6 and abs(mid / (px * 10.0 ** k) - 1) <= 0.03 else 0.0


# Биржи с настоящей долей агрессивных покупок за свечу (по ней модель делит
# новые позиции на лонги и шорты). Остальные её не отдают: Bybit — доля
# счетов в лонге, HTX — позиции крупных трейдеров (с ходом свечи не связана
# никак: корреляция ~0 против +0,4 у OKX), dYdX — ничего. Им — рыночная доля:
# средняя по этим биржам на той же свече, по интересу.
LIQ_TAKER = frozenset({"Binance", "OKX", "Gate", "Kraken"})


def _liq_share(got: dict) -> dict:
    """Рыночная доля агрессивных покупок по свечам: {время: доля}."""
    w: dict = {}
    for name, rows in got.items():
        if name in LIQ_TAKER:
            for t, _h, _lo, _c, oi, bs in rows:
                if oi > 0:
                    a = w.setdefault(t, [0.0, 0.0])
                    a[0] += oi * bs
                    a[1] += oi
    return {t: a[0] / a[1] for t, a in w.items() if a[1] > 0}


def _liq_fin(v: object) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _liq_valid(rows: object) -> list:
    """Ворота рядов источника: (время, макс, мин, закрытие, интерес, доля
    покупок) — время целое, цены и интерес конечные, цены > 0, интерес ≥ 0,
    доля 0–1. Кривая строка выпадает одна, а не роняет всю карту монеты."""
    return [tuple(r) for r in rows if isinstance(r, (list, tuple)) and len(r) == 6
            and isinstance(r[0], int) and not isinstance(r[0], bool) and r[0] >= 0
            and all(_liq_fin(x) for x in r[1:]) and min(r[1:4]) > 0 and r[4] >= 0 and 0 <= r[5] <= 1] \
        if isinstance(rows, list) else []


def _liq_gather(sym: str, period: str, n: int) -> tuple[dict, list | None]:
    """Ряды бирж за окно: (t, макс, мин, закрытие, интерес $, доля покупок).
    Биржи со своей историей — запросом, остальные — из снимков liq_oi.db,
    приведённых к свечам опорной. Общая часть карты ликвидаций и истории
    открытого интереса."""
    found: dict[str, list] = {}

    def one(src):
        name, fn = src
        try:
            rows = _liq_valid(fn(sym, period, n))
        except Exception:  # noqa: BLE001 — биржа недоступна: карта без неё
            rows = None
        if rows and len(rows) >= 8:
            # Ровно окно, у всех бирж одно и то же: OKX отдаёт страницами по
            # сто, и в «30 дней» у него попадали 33 дня, а у остальных — 30.
            found[name] = rows[-n:]

    pool = ThreadPoolExecutor(max_workers=len(LIQ_SOURCES))
    futures = [pool.submit(one, src) for src in LIQ_SOURCES]
    wait(futures, timeout=LIQ_BUDGET if n <= 400 else LIQ_PRE_BUDGET)
    pool.shutdown(wait=False, cancel_futures=True)
    got = dict(found)
    if period == "1d" and n > 400:  # предыстория карты — с сохранёнными днями
        got = _liq_day_keep(sym, got)
    # Под одним тикером у разных бирж бывают разные монеты — и цены у них
    # расходятся в разы. Биржу, чья цена дальше 3% от средней по остальным,
    # не берём: её уровни легли бы на чужую ось.
    if len(got) > 1:
        mid = sorted(r[-1][3] for r in got.values())[len(got) // 2]
        for name, rows in list(got.items()):
            if k := _liq_scale(rows[-1][3], mid):
                got[name] = [(t, h * k, lo * k, c * k, oi, bs) for t, h, lo, c, oi, bs in rows]
        for name in [k for k, r in got.items() if mid <= 0 or abs(r[-1][3] / mid - 1) > 0.03]:
            got.pop(name)
    # Опора — биржа с наибольшим интересом; нет ни одной — свечи Hyperliquid.
    ref = max(got.values(), key=lambda r: r[-1][4]) if got else (_liq_valid(_liq_hl_candles(sym, period, n)) or None)
    if ref:
        # Опора на своих же свечах не меняется — её не исключаем.
        for name in [k for k, r in got.items() if _liq_thin(r, ref)]:
            got[name] = _liq_on_ref(got[name], ref)
        # Доля покупок — рыночная у бирж, что своей не отдают (и у снимков —
        # они берут её у опоры, а опорой бывает Bybit или HTX).
        mk = _liq_share(got)
        for name in [k for k in got if k not in LIQ_TAKER]:  # без бирж с долей mk пуст — свои
            was_ref = got[name] is ref
            got[name] = [(t, h, lo, c, oi, mk.get(t, bs)) for t, h, lo, c, oi, bs in got[name]]
            if was_ref:
                ref = got[name]
        try:
            # Снимки — только у бирж без своей истории: Kraken есть и там и
            # там, и снимок раз в 15 минут не должен заменять его настоящий ряд.
            for ex, rows in _liq_sampled(sym, period, n, ref, ref[-1][3]).items():
                got.setdefault(ex, rows)
        except (sqlite3.Error, OSError) as e:  # своя база недоступна — карта по биржам с историей
            print(f"liq sampled: {e}", file=sys.stderr)
    return got, ref


wt_liqmap.set_gather(_liq_gather)


def _liq_price(sym: str) -> float | None:
    """Текущая цена для карты — одна на все окна: средняя Hyperliquid (allMids,
    один запрос на все монеты, копия на 20 с). Под тем же тикером у Hyperliquid
    бывает другая монета: модуль сверяет цену с ценой сборки и чужую не берёт."""
    mids = hl_mids()
    v = mids.get(sym)
    if v is None and f"K{sym}" in mids:
        v = mids[f"K{sym}"] / 1000  # kPEPE — цена тысячи PEPE
    return v


wt_liqmap.set_price(_liq_price)


# --- Страх и жадность ---------------------------------------------------
# Отдельный модуль wt_fng.py: индекс alternative.me и цена биткоина
# mempool.space по дням, кэш, копия на диске, фоновое обновление, тесты.
fng_data = wt_fng.fng_data
# Запасная цена BTC — закрытия Hyperliquid, которые уже знает «Альтсезон»
# (без лишних запросов к Hyperliquid).
wt_fng.set_backup(wt_dom.btc_closes)
# Цена идущего дня, если у mempool её нет или она старше получаса, — из цен
# Hyperliquid, которые сервер и так держит (hl_mids). Копия свежее
# FNG_MIDS_AGE и с BTC — без запроса; иначе — один лёгкий allMids (зовётся не
# чаще сборки «Страха и жадности», раз в 30 мин).
FNG_MIDS_AGE = 1800.0


def _fng_btc_now() -> tuple[int, float] | None:
    hit = _hl_cache.get("_mids")
    if not hit or "BTC" not in hit[1] or time.monotonic() - hit[0] > FNG_MIDS_AGE:
        hl_mids()
        hit = _hl_cache.get("_mids")
    if not hit:
        return None
    px = hit[1].get("BTC")
    return (now() - int(time.monotonic() - hit[0]), px) if px else None


wt_fng.set_live_backup(_fng_btc_now)


# --- Халвинг -----------------------------------------------------------------
# Отдельный модуль wt_halving.py: расчёт, кэш, фоновое обновление, тесты.
halving_data = halving.halving_data


# --- Bitcoin: биржевые потоки, крупные выводы и рейтинг -----------------------
# Отдельный модуль wt_btc.py: читает базу сканера бота (btc.db) — потоки бирж,
# крупные ордера, рейтинг, карточка кошелька. Кэш, база, время и запрос
# наружу — общие, отсюда (setup).
wt_btc.setup(open_db=open_db, table_exists=table_exists, cached_bg=cached_bg, cached_small=cached_small,
             disk_cache=disk_cache, now=now, get_json=get_json, db_path=_db_path,
             big_windows=BIG_WINDOWS, trend_buckets=TREND_BUCKETS)
BTC_ADDR_RE = wt_btc.BTC_ADDR_RE
BTC_TTL = wt_btc.BTC_TTL
BTC_FLOW_WINS = wt_btc.BTC_FLOW_WINS
_BTC = wt_btc._BTC
btc_remember_case = wt_btc.btc_remember_case
btc_cases = wt_btc.btc_cases
btc_flow = wt_btc.btc_flow
btc_big = wt_btc.btc_big
btc_rank = wt_btc.btc_rank
btc_wallet = wt_btc.btc_wallet


# ── Поток бирж BSC ────────────────────────────────────────────────────────
# Пишет бот (bsc_exchanges.cpp): по часам, биржам и монетам — сколько
# долларов завели на биржи и вывели с них по всей сети. Переводы BNB и
# transfer() токенов напрямую; через контракты не видно. С DEX не смешивается:
# NetFlow DEX — свопы кошельков базы, это — переводы на биржи всей сети.
_BSCX: dict = disk_cache({}, "bscx")
# Своя база потоков бирж BSC — бот пишет её отдельно от базы DEX.
BSCX_DB = _db_path("WHALE_BSCEX_DB", "bsc_ex.db")
BSCX_COINS_MAX = 300
BSCX_SPARK = 12
# Имена главных монет BSC: стейблкоины бот считает по $1 и в свопах может их
# не встречать — тогда тикера в token_cache нет, а показать надо.
BSC_KNOWN_SYMS = {
    "0x55d398326f99059ff775485246999027b3197955": "USDT",
    "0x8ac76a51cc950d9822d68b83fe1ad97b32cd580d": "USDC",
    "0xe9e7cea3dedca5984780bafc599bd69add087d56": "BUSD",
    "0xc5f0f7b66764f6ec8c8dff7ba683102295e16409": "FDUSD",
    "0x8d0d000ee44948fc98c9b98a4fa4921476f08b0d": "USD1",
    "0x1af3f329e8be154074d8769d1ffa4ee058b1dbc3": "DAI",
    "0x7130d2a12b9bcbfae4f2634d864a1ee1ce3ead9c": "BTCB",
    "0x2170ed0880ac9a755fd29b2688956bd959f933f8": "ETH",
    "0x0e09fabb73bd3ade0a17ecc321fd13a19e81ce82": "CAKE",
    "0xbb4cdb9cbd36b01bd1cbaebf2de08d9173bc095c": "WBNB",
}


def _bscx_flow_build() -> dict:
    # Тикеры — из основной базы (token_cache, общий справочник монет), всё
    # остальное — из своей базы потоков бирж: с DEX у них общих таблиц нет.
    main = open_db(DB)
    try:
        syms = symbol_map(main) if main else {}
    finally:
        if main:
            main.close()
    cur = open_db(BSCX_DB)
    if not cur:
        return {"ok": False, "error": "no_data"}
    try:
        if not table_exists(cur, "bsc_ex_flow"):
            return {"ok": False, "error": "no_data"}
        t = now()
        first = cur.execute("SELECT MIN(ts) FROM bsc_ex_flow").fetchone()[0]
        labels = {r["how"]: int(r["n"]) for r in cur.execute(
            "SELECT how, COUNT(*) n FROM bsc_ex_labels GROUP BY how")} if table_exists(cur, "bsc_ex_labels") else {}
        wins = {}
        for key, sec in BTC_FLOW_WINS.items():
            # Строки — по 10 минут (BUCKET в bsc_exchanges.cpp): окно «1 час»
            # берёт час и текущие неполные десять минут.
            since = (t - sec) // 600 * 600
            by_ex = cur.execute(
                "SELECT ex, TOTAL(in_usd) i, TOTAL(out_usd) o, SUM(in_n) ni, SUM(out_n) no "
                "FROM bsc_ex_flow WHERE ts >= ? GROUP BY ex", (since,)).fetchall()
            tin = sum(usd(r["i"]) for r in by_ex)
            tout = sum(usd(r["o"]) for r in by_ex)
            start = max(since, int(first or since))
            arr = [0.0] * TREND_BUCKETS
            step = max(1, (t - start) // TREND_BUCKETS)
            for r in cur.execute(
                    "SELECT (ts - ?) / ? b, TOTAL(out_usd - in_usd) n FROM bsc_ex_flow "
                    "WHERE ts >= ? GROUP BY b", (start, step, since)):
                arr[min(TREND_BUCKETS - 1, max(0, int(r["b"] or 0)))] += usd(r["n"])
            tr, run = [0.0], 0.0
            for v in arr:
                run += v
                tr.append(round(run, 2))
            ex = sorted(
                ({"ex": r["ex"], "in": round(usd(r["i"]), 2), "out": round(usd(r["o"]), 2)} for r in by_ex),
                key=lambda e: -(e["in"] + e["out"]))
            # Монеты — как в NetFlow DEX: у каждой свой итог, обороты в обе
            # стороны, число переводов и своя линия накопленного вывода.
            coins = []
            for r in cur.execute(
                    "SELECT token, TOTAL(in_usd) i, TOTAL(out_usd) o, SUM(in_qty) qi, SUM(out_qty) qo, "
                    "SUM(in_n) + SUM(out_n) n FROM bsc_ex_flow WHERE ts >= ? GROUP BY token "
                    "ORDER BY ABS(TOTAL(out_usd) - TOTAL(in_usd)) DESC LIMIT ?", (since, BSCX_COINS_MAX)):
                tok = (r["token"] or "").lower()
                native = not tok.startswith("0x")
                coins.append({
                    "sym": "BNB" if native else (BSC_KNOWN_SYMS.get(tok) or syms.get(tok) or "?"),
                    "token": "" if native else tok,
                    "in": round(usd(r["i"]), 2), "out": round(usd(r["o"]), 2),
                    "net": round(usd(r["o"]) - usd(r["i"]), 2),
                    "qin": float(r["qi"] or 0), "qout": float(r["qo"] or 0),
                    "n": int(r["n"] or 0), "sp": [],
                })
            # Безымянные монеты (тикера нет нигде) не показываем: открыть и
            # различить их нельзя.
            coins = [c for c in coins if c["sym"] != "?"]
            # Логотипы — как у NetFlow DEX: по адресу контракта (локальные,
            # PancakeSwap, TrustWallet, DexScreener). По одному тикеру BTCB и
            # мелкие монеты оставались буквой.
            for c in coins:
                c["icon"] = coin_icon(c["sym"], c["token"])
            if coins:
                idx = {(c["token"] or "native"): c for c in coins}
                series: dict[str, list[float]] = {}
                spk = BSCX_SPARK
                sstep = max(1, (t - start) // spk)
                for r in cur.execute(
                        "SELECT token, (ts - ?) / ? b, TOTAL(out_usd - in_usd) n FROM bsc_ex_flow "
                        "WHERE ts >= ? GROUP BY token, b", (start, sstep, since)):
                    tok = (r["token"] or "").lower()
                    k = tok if tok.startswith("0x") else "native"
                    if k not in idx:
                        continue
                    arr2 = series.setdefault(k, [0.0] * spk)
                    arr2[min(spk - 1, max(0, int(r["b"] or 0)))] += usd(r["n"])
                for k, arr2 in series.items():
                    run2, line = 0.0, [0.0]
                    for v in arr2:
                        run2 += v
                        line.append(round(run2, 2))
                    idx[k]["sp"] = line
            wins[key] = {
                "in": round(tin, 2), "out": round(tout, 2), "net": round(tout - tin, 2),
                "nin": sum(int(r["ni"] or 0) for r in by_ex), "nout": sum(int(r["no"] or 0) for r in by_ex),
                # Ширина: сколько монет выводят с бирж и сколько заводят.
                "up": sum(1 for c in coins if c["net"] > 0), "dn": sum(1 for c in coins if c["net"] < 0),
                "ex": ex, "coins": coins, "tr": tr,
                "full": bool(first and first <= since + 600),
            }
        return {
            "ok": True, "since": int(first or 0),
            "labels": labels.get("seed", 0) + labels.get("owner", 0), "learned": labels.get("learned", 0),
            "wins": wins,
        }
    except sqlite3.Error as e:
        sys.stderr.write(f"[api] bsc ex flow: {e}\n")
        return {"ok": False, "error": "db"}
    finally:
        try:
            cur.close()
        except Exception:
            pass


def bscx_flow() -> dict:
    return cached_bg(_BSCX, "flow", BTC_TTL, _bscx_flow_build)


def _warm_loop(jobs) -> None:
    """Собирать jobs() заранее и по кругу: запрос из приложения берёт готовое
    и никогда не ждёт сборки."""
    while True:
        for store, key, ttl, build in jobs():
            try:
                cached_bg(store, key, ttl, build, wait=True)
            except Exception as e:
                sys.stderr.write(f"[api] потоки бирж, прогрев {key}: {e}\n")
        time.sleep(20)


def exflow_warmer() -> None:
    """Доски BTC: потоки бирж, крупные ордера, рейтинг (wt_btc.warm_jobs)."""
    _warm_loop(wt_btc.warm_jobs)


def bscx_warmer() -> None:
    """Потоки бирж BSC — своим потоком, а не в exflow: журнал нагрузки
    (wt_load) показывает их время отдельно от досок BTC (проверка сервера
    19.12.2026: exflow — 11 минут процессора в час, а чьих — не видно)."""
    _warm_loop(lambda: [(_BSCX, "flow", BTC_TTL, _bscx_flow_build)])


# --- Альтсезон и сила биткоина ----------------------------------------------
# Отдельный модуль wt_dom.py: свой расчёт по дневным ценам Hyperliquid
# (индекс альтсезона, сила альтов против биткоина, ETH/BTC); кэш, фоновое
# обновление, тесты.
dom_data = wt_dom.dom_data
# Доминация (доли BTC, ETH, USDT и альтов во всём рынке) — отдельный модуль
# wt_mcap.py: официальный API CoinMarketCap по ключу CMC_API_KEY из окружения.
mcap_data = wt_mcap.mcap_data


def _json_clean(o):
    """NaN и бесконечности — 0.0, ключи — строки, чужие типы — строкой
    (как в Handler._json)."""
    if isinstance(o, float):
        return 0.0 if o != o or o in (float("inf"), float("-inf")) else o
    if isinstance(o, dict):
        return {str(k): _json_clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_json_clean(v) for v in o]
    if isinstance(o, (str, int, bool)) or o is None:
        return o
    return str(o)


# Готовые ответы для всех: имя → (объект из кэша модуля, байты, ETag, те же
# байты в gzip). Сжимаем один раз на новую сводку, а не nginx на каждый
# запрос: 127 КБ JSON ETF — это ~4 мс процессора на каждого человека.
_PUBLIC: dict[str, tuple[object, bytes, str, bytes]] = {}
# Карты ликвидаций — свой, ограниченный запас готовых байтов: монет сотни, и
# общий _PUBLIC рос бы без конца. Старейшая карта уходит первой.
_PUBLIC_LIQ: dict[str, tuple[object, bytes, str, bytes]] = {}
PUBLIC_LIQ_MAX = 200


def _wants_gzip(accept: str) -> bool:
    """Клиент принимает gzip (Accept-Encoding: gzip или *, без q=0)."""
    for part in accept.lower().split(","):
        name, _, params = part.strip().partition(";")
        if name.strip() not in ("gzip", "*"):
            continue
        q = params.strip()
        if q.startswith("q="):
            try:
                return float(q[2:]) > 0
            except ValueError:
                return False
        return True
    return False


# --- ETF и крупные держатели -----------------------------------------------
# Отдельный модуль wt_etf.py: потоки фондов (TFTC), держатели (SEC), CME
# (CFTC); кэш, фоновое обновление, тесты.
etf_data = etf.etf_data


# --- История открытого интереса и фандинга --------------------------------
# Интерес — сумма бирж по тем же рядам, что и у карты ликвидаций: шесть бирж
# со своей историей и снимки двадцати трёх бирж (liq_oi.db). Цена — у
# опорной биржи. Фандинг — история шести бирж, приведённая к ставке за восемь
# часов: у Hyperliquid выплата каждый час, у части монет Binance — раз в
# четыре, и сырые числа между собой не сравнивались бы.
OIH_TTL = 120.0
_OIH: dict = disk_cache({}, "oih")
# Биржа ряда считается, если покрывает почти всё окно: иначе, появившись на
# середине, она давала бы ступеньку «интерес вырос», которой не было.
OIH_COVER = 0.9
OIH_FUND_DAYS = {"1d": 3, "7d": 7, "30d": 30}


def _oih_series(got: dict, grid: list) -> dict:
    """Биржа → интерес на каждой точке сетки (пропуски — прошлым значением)."""
    out = {}
    for name, rows in got.items():
        m = {r[0]: r[4] for r in rows if r[4] > 0}
        if len(m) < len(grid) * OIH_COVER:
            continue
        ser, last = [], None
        for t in grid:
            last = m.get(t, last)
            ser.append(last)
        first = next((v for v in ser if v is not None), None)
        if first is None:
            continue
        out[name] = [v if v is not None else first for v in ser]
    return out


def _fund_rows(name: str, sym: str, start_ms: int) -> list:
    """История ставок биржи: [(время мс, ставка за выплату)]."""
    if name == "Binance":
        r = get_json(f"https://fapi.binance.com/fapi/v1/fundingRate?symbol={sym}USDT&startTime={start_ms}&limit=1000", 15)
        return [(int(x["fundingTime"]), _fnum(x.get("fundingRate"))) for x in (r if isinstance(r, list) else [])]
    if name == "Bybit":
        out, end = [], now() * 1000
        for _ in range(5):
            r = ((get_json(f"https://api.bybit.com/v5/market/funding/history?category=linear&symbol={sym}USDT"
                           f"&startTime={start_ms}&endTime={end}&limit=200", 15) or {}).get("result") or {}).get("list") or []
            out += [(int(x["fundingRateTimestamp"]), _fnum(x.get("fundingRate"))) for x in r]
            if len(r) < 200:
                break
            end = min(int(x["fundingRateTimestamp"]) for x in r) - 1
        return out
    if name == "OKX":
        out, after = [], ""
        for _ in range(8):
            r = (get_json(f"https://www.okx.com/api/v5/public/funding-rate-history?instId={sym}-USDT-SWAP&limit=100"
                          + (f"&after={after}" if after else ""), 15) or {}).get("data") or []
            out += [(int(x["fundingTime"]), _fnum(x.get("realizedRate") or x.get("fundingRate"))) for x in r]
            if len(r) < 100 or int(r[-1]["fundingTime"]) < start_ms:
                break
            after = r[-1]["fundingTime"]
        return out
    if name == "Hyperliquid":
        out, t0 = [], start_ms
        for _ in range(4):
            r = hl_post({"type": "fundingHistory", "coin": sym, "startTime": t0}, 15)
            r = r if isinstance(r, list) else []
            out += [(int(x["time"]), _fnum(x.get("fundingRate"))) for x in r]
            if len(r) < 500:
                break
            t0 = int(r[-1]["time"]) + 1
        return out
    if name == "Gate":
        r = get_json(f"https://api.gateio.ws/api/v4/futures/usdt/funding_rate?contract={sym}_USDT&limit=1000", 15)
        return [(int(x["t"]) * 1000, _fnum(x.get("r"))) for x in (r if isinstance(r, list) else [])]
    if name == "Bitget":
        out = []
        for page in range(1, 6):
            r = (get_json(f"https://api.bitget.com/api/v2/mix/market/history-fund-rate?symbol={sym}USDT"
                          f"&productType=usdt-futures&pageSize=100&pageNo={page}", 15) or {}).get("data") or []
            out += [(int(x["fundingTime"]), _fnum(x.get("fundingRate"))) for x in r]
            if len(r) < 100 or min(int(x["fundingTime"]) for x in r) < start_ms:
                break
        return out
    return _fund_rows_more(name, sym, start_ms)


_FUND_IDS: dict = {}


def _fund_lighter_id(sym: str):
    """Номер рынка Lighter по монете — список рынков живёт час."""
    def build() -> dict:
        rows = (get_json("https://mainnet.zklighter.elliot.ai/api/v1/orderBookDetails", 25) or {}).get("order_book_details") or []
        return {str(r.get("symbol")): r.get("market_id") for r in rows if r.get("market_type") == "perp"}
    return cached_small(_FUND_IDS, "lighter", 3600.0, build).get(sym)


def _fund_rows_more(name: str, sym: str, start_ms: int) -> list:
    """Остальные биржи истории фандинга: [(время мс, ставка за выплату)]."""
    end_ms, start_s = now() * 1000, start_ms // 1000
    xbt = "XBT" if sym == "BTC" else sym
    if name == "Deribit":
        inst = f"{sym}-PERPETUAL" if sym in ("BTC", "ETH") else f"{sym}_USDC-PERPETUAL"
        r = (get_json(f"https://www.deribit.com/api/v2/public/get_funding_rate_history?instrument_name={inst}"
                      f"&start_timestamp={start_ms}&end_timestamp={end_ms}", 15) or {}).get("result") or []
        return [(int(x["timestamp"]), _fnum(x.get("interest_1h"))) for x in r]
    if name == "Kraken":
        r = (get_json(f"https://futures.kraken.com/derivatives/api/v4/historicalfundingrates?symbol=PF_{xbt}USD", 20)
             or {}).get("rates") or []
        out = []
        for x in r:
            try:
                t = calendar.timegm(time.strptime(str(x["timestamp"])[:19], "%Y-%m-%dT%H:%M:%S")) * 1000
            except (KeyError, ValueError):
                continue
            if t >= start_ms:
                out.append((t, _fnum(x.get("relativeFundingRate"))))
        return out
    if name == "dYdX":
        out, before = [], ""
        for _ in range(8):
            r = (get_json(f"https://indexer.dydx.trade/v4/historicalFunding/{sym}-USD?limit=100"
                          + (f"&effectiveBeforeOrAt={before}" if before else ""), 15) or {}).get("historicalFunding") or []
            for x in r:
                try:
                    t = calendar.timegm(time.strptime(str(x["effectiveAt"])[:19], "%Y-%m-%dT%H:%M:%S")) * 1000
                except (KeyError, ValueError):
                    continue
                out.append((t, _fnum(x.get("rate"))))
            if len(r) < 100 or not out or min(t for t, _ in out) < start_ms:
                break
            before = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(min(t for t, _ in out) / 1000 - 1))
        return out
    if name == "MEXC":
        r = (((get_json(f"https://contract.mexc.com/api/v1/contract/funding_rate/history?symbol={sym}_USDT"
                        f"&page_num=1&page_size=100", 15) or {}).get("data") or {}).get("resultList") or [])
        return [(int(x["settleTime"]), _fnum(x.get("fundingRate"))) for x in r]
    if name == "KuCoin":
        r = (get_json(f"https://api-futures.kucoin.com/api/v1/contract/funding-rates?symbol={xbt}USDTM"
                      f"&from={start_ms}&to={end_ms}", 15) or {}).get("data") or []
        return [(int(x["timepoint"]), _fnum(x.get("fundingRate"))) for x in r if isinstance(x, dict)]
    if name == "HTX":
        out = []
        for page in (1, 2, 3):
            r = ((get_json(f"https://api.hbdm.com/linear-swap-api/v1/swap_historical_funding_rate?contract_code={sym}-USDT"
                           f"&page_size=50&page_index={page}", 15) or {}).get("data") or {}).get("data") or []
            out += [(int(x["funding_time"]), _fnum(x.get("funding_rate"))) for x in r]
            if len(r) < 50 or int(r[-1]["funding_time"]) < start_ms:
                break
        return out
    if name == "BingX":
        r = (get_json(f"https://open-api.bingx.com/openApi/swap/v2/quote/fundingRate?symbol={sym}-USDT"
                      f"&startTime={start_ms}&limit=1000", 15) or {}).get("data") or []
        return [(int(x["fundingTime"]), _fnum(x.get("fundingRate"))) for x in r if isinstance(x, dict)]
    if name == "Aster":
        r = get_json(f"https://fapi.asterdex.com/fapi/v1/fundingRate?symbol={sym}USDT&startTime={start_ms}&limit=1000", 15)
        return [(int(x["fundingTime"]), _fnum(x.get("fundingRate"))) for x in (r if isinstance(r, list) else [])]
    if name == "WOO X":
        r = (get_json(f"https://api.woox.io/v1/public/funding_rate_history?symbol=PERP_{sym}_USDT"
                      f"&start_t={start_s}&size=1000", 15) or {}).get("rows") or []
        return [(int(_fnum(x["funding_rate_timestamp"])), _fnum(x.get("funding_rate"))) for x in r]
    if name == "Phemex":
        r = (((get_json(f"https://api.phemex.com/api-data/public/data/funding-rate-history?symbol=.{sym}USDTFR8H"
                        f"&start={start_ms}&limit=100", 15) or {}).get("data") or {}).get("rows") or [])
        return [(int(x["fundingTime"]), _fnum(x.get("fundingRate"))) for x in r]
    if name == "Crypto.com":
        r = (((get_json(f"https://api.crypto.com/exchange/v1/public/get-valuations?instrument_name={sym}USD-PERP"
                        f"&valuation_type=funding_hist&count=1000&start_ts={start_ms}&end_ts={end_ms}", 15)
               or {}).get("result") or {}).get("data") or [])
        return [(int(x["t"]), _fnum(x.get("v"))) for x in r]
    if name == "Backpack":
        r = get_json(f"https://api.backpack.exchange/api/v1/fundingRates?symbol={sym}_USDC_PERP&limit=1000", 15)
        out = []
        for x in r if isinstance(r, list) else []:
            try:
                t = calendar.timegm(time.strptime(str(x["intervalEndTimestamp"])[:19], "%Y-%m-%dT%H:%M:%S")) * 1000
            except (KeyError, ValueError):
                continue
            out.append((t, _fnum(x.get("fundingRate"))))
        return out
    if name == "Lighter":
        mid = _fund_lighter_id(sym)
        if mid is None:
            return []
        r = (get_json(f"https://mainnet.zklighter.elliot.ai/api/v1/fundings?market_id={mid}&resolution=1h"
                      f"&start_timestamp={start_s}&end_timestamp={end_ms // 1000}&count_back=1000", 15) or {}).get("fundings") or []
        # Ставка — в процентах, знак — в direction: «long» — платят лонги.
        return [(int(x["timestamp"]) * 1000, _fnum(x.get("rate")) / 100 * (1 if x.get("direction") == "long" else -1))
                for x in r]
    if name == "BloFin":
        r = (get_json(f"https://openapi.blofin.com/api/v1/market/funding-rate-history?instId={sym}-USDT&limit=100", 15)
             or {}).get("data") or []
        return [(int(x["fundingTime"]), _fnum(x.get("fundingRate"))) for x in r]
    if name == "XT":
        r = (((get_json(f"https://fapi.xt.com/future/market/v1/public/q/funding-rate-record?symbol={sym.lower()}_usdt"
                        f"&limit=100", 15) or {}).get("result") or {}).get("items") or [])
        return [(int(x["createdTime"]), _fnum(x.get("fundingRate"))) for x in r]
    if name == "Orderly":
        r = (((get_json(f"https://api.orderly.org/v1/public/funding_rate_history?symbol=PERP_{sym}_USDC"
                        f"&start_t={start_s}&size=500", 15) or {}).get("data") or {}).get("rows") or [])
        return [(int(_fnum(x["funding_rate_timestamp"])), _fnum(x.get("funding_rate"))) for x in r]
    return []


# Биржи истории фандинга. Нет: Coinbase International (история отстаёт на
# дни), BitMEX (бессрочные закрыты в сентябре 2026), Paradex (ставка
# начисляется непрерывно, выплат нет), CoinEx (ставки на порядок выше всех —
# собственная формула, средняя от неё врёт).
FUND_HIST_EX = ("Binance", "Bybit", "OKX", "Hyperliquid", "Gate", "Bitget", "Deribit", "Kraken", "dYdX", "MEXC",
                "KuCoin", "HTX", "BingX", "Aster", "WOO X", "Phemex", "Crypto.com", "Backpack", "Lighter", "BloFin",
                "XT", "Orderly")


def _fund_aliases(name: str, sym: str) -> list:
    """Под какими именами монета может быть на бирже: как есть, с множителем."""
    if sym in ("BTC", "ETH", "SOL", "XRP", "BNB"):
        return [sym]
    return [sym, f"k{sym}"] if name == "Hyperliquid" else [sym, f"1000{sym}", f"1000000{sym}"]


def _fund_hist(sym: str, days: int, series: bool = False) -> dict:
    """История фандинга монеты по биржам: средняя по 8-часовым периодам
    (bars), последняя ставка каждой биржи (ex). series — ещё и ряд каждой
    биржи [(время с, ставка за 8 ч, доля)] — для карты ликвидаций, в ответ
    экрана интереса он не идёт."""
    start = (now() - days * 86400) * 1000
    raw: dict = {}

    def one(name):
        # Дешёвые монеты многие биржи держат как 1000PEPE, Hyperliquid — как
        # kPEPE: на ставку множитель не влияет, ищем и под этими именами.
        rows: list = []
        for alias in _fund_aliases(name, sym):
            try:
                rows = sorted({t: r for t, r in _fund_rows(name, alias, start) if t >= start}.items())
            except Exception:  # noqa: BLE001 — биржа не ответила: без неё
                rows = []
            if len(rows) >= 2:
                break
        if len(rows) >= 2:
            raw[name] = rows

    with ThreadPoolExecutor(max_workers=len(FUND_HIST_EX)) as pool:
        list(pool.map(one, FUND_HIST_EX))
    per: dict = {}
    ex = []
    own: dict = {}
    for name, rows in raw.items():
        gaps = sorted(rows[i + 1][0] - rows[i][0] for i in range(len(rows) - 1))
        step_h = max(1.0, round(gaps[len(gaps) // 2] / 3.6e6))
        k = 8.0 / step_h
        for t, r in rows:
            b = t // 28_800_000 * 28800
            per.setdefault(b, {}).setdefault(name, []).append(r * k)
        own[name] = [(int(t // 1000), r * k) for t, r in rows]
        last = rows[-1][1] * k
        ex.append([name, round(last * 100, 5), round(last * 3 * 365 * 100, 2), int(step_h)])
    bars = []
    for b in sorted(per):
        vals = [sum(v) / len(v) for v in per[b].values()]
        bars.append([b, round(sum(vals) / len(vals) * 100, 5)])
    ex.sort(key=lambda x: -abs(x[1]))
    avg = sum(x[1] for x in ex) / len(ex) if ex else 0.0
    out = {"ex": ex, "bars": bars, "avg": round(avg, 5), "apr": round(avg * 3 * 365, 2), "days": days}
    if series:
        out["series"] = own
    return out


# Имена бирж в истории фандинга, что пишутся на карте иначе.
LIQ_FUND_NAMES = {"XT": "XT.com"}


def _liq_funding(sym: str) -> dict:
    """Фандинг монеты для карты ликвидаций, ставка за 8 часов (доля), за
    FUND_HOLD с запасом в сутки: {биржа: ряд} — позиции каждой биржи платят
    свою ставку (у HUMA шорты OKX платили −0,33 % за 8 ч при средней −0,77 %);
    "*" — средняя по биржам, для бирж без своего ряда."""
    got = _fund_hist(sym, wt_liqmap.FUND_HOLD // 86400 + 1, series=True)
    out: dict = {"*": [(int(b), float(v) / 100) for b, v in got.get("bars") or []
                       if isinstance(b, int) and isinstance(v, (int, float)) and not isinstance(v, bool)]}
    for name, rows in (got.get("series") or {}).items():
        out[LIQ_FUND_NAMES.get(name, name)] = rows
    return out


wt_liqmap.set_funding(_liq_funding)
wt_liqmap.set_levs(_liq_levs)


def _oih_build(sym: str, rng: str) -> dict:
    period, n = OIH_RANGES[rng]
    with ThreadPoolExecutor(max_workers=2) as pool:
        f_fund = pool.submit(_fund_hist, sym, OIH_FUND_DAYS[rng])
        got, ref = _liq_gather(sym, period, n)
        try:
            fund = f_fund.result()
        except Exception:  # noqa: BLE001
            fund = {"ex": [], "bars": []}
    if not ref or not got:
        return {"ok": False, "error": "no_data", "sym": sym}
    grid = [r[0] for r in ref]
    ser = _oih_series(got, grid)
    if not ser:
        return {"ok": False, "error": "no_data", "sym": sym}
    tot = [round(sum(s[i] for s in ser.values())) for i in range(len(grid))]
    px = [r[3] for r in ref]
    sec = _LIQ_SEC[period]

    def chg(series: list, hours: float):
        back = int(round(hours * 3600 / sec))
        # «За сутки» в окне ровно в сутки — от первой точки: её на одну меньше.
        if back == len(series):
            back -= 1
        if back < 1 or back >= len(series) or not series[-1 - back]:
            return None
        return round((series[-1] / series[-1 - back] - 1) * 100, 2)

    # Слои графика: пять крупнейших бирж и «остальные».
    order = sorted(ser, key=lambda k: -ser[k][-1])
    top = order[:5]
    stack = [[k, [round(v) for v in ser[k]]] for k in top]
    rest = order[5:]
    if rest:
        stack.append(["", [round(sum(ser[k][i] for k in rest)) for i in range(len(grid))]])
    span_h = (grid[-1] - grid[0]) / 3600
    return {"ok": True, "sym": sym, "range": rng, "at": now(), "t": grid, "px": px, "oi": tot, "stack": stack,
            "chg": {"1h": chg(tot, 1), "4h": chg(tot, 4), "24h": chg(tot, 24), "all": chg(tot, span_h)},
            "pchg": {"1h": chg(px, 1), "4h": chg(px, 4), "24h": chg(px, 24), "all": chg(px, span_h)},
            "ex": [[k, round(ser[k][-1]), round((ser[k][-1] / ser[k][0] - 1) * 100, 2) if ser[k][0] else None]
                   for k in order],
            "fund": fund}


def oi_hist(sym: str, rng: str) -> dict:
    sym = re.sub(r"[^A-Z0-9]", "", (sym or "BTC").upper())[:12] or "BTC"
    rng = rng if rng in OIH_RANGES else "7d"
    return cached_bg(_OIH, (sym, rng), OIH_TTL, lambda: _oih_build(sym, rng))


# --- Ликвидации в реальном времени ---------------------------------------
# Настоящие принудительные закрытия, а не оценка карты ликвидаций.
#   Binance (!forceOrder@arr), Bybit (allLiquidation.*) и OKX
#   (liquidation-orders) — вебсокетами; Binance и Bybit с этой машины закрыты
#   по стране — тогда соединение идёт через nginx в Европе (/xr/…-ws/);
#   Gate (все контракты одним запросом) и HTX (по крупным монетам) — опросом.
#   Kraken Futures — вебсокетом сделок (type = liquidation); Bitfinex (общая
#   лента ликвидаций), Deribit (поле liquidation в сделке), dYdX (LIQUIDATED),
#   Lighter (type = liquidation) и Paradex (LIQUIDATION) — опросом сделок.
#   Нет: Bitget, MEXC, KuCoin, BingX — публичных ликвидаций не отдают;
#   BitMEX закрыл бессрочные в сентябре 2026; Aster молчит в своём потоке.
# Binance отдаёт по каждой монете не больше одной ликвидации в секунду —
# так он устроен, и суммы по нему чуть занижены; так считают и Coinglass,
# и все, кто берёт этот поток.
# События лежат в liq_oi.db семь дней: ex, монета, время (мс), сторона
# (1 — ликвидирован лонг, 0 — шорт), цена, сумма в долларах.
LIQS_KEEP = 7 * 86400
LIQS_WIN = {"1h": (3600, 300), "4h": (14400, 900), "12h": (43200, 1800), "24h": (86400, 3600), "7d": (604800, 21600)}
LIQS_TTL = 10.0
LIQS_FEED = 80
# Монеты, по которым HTX спрашивается отдельно, — крупнейшие по ликвидациям.
LIQS_HTX = ("BTC", "ETH", "SOL", "XRP", "DOGE", "BNB", "SUI", "ADA", "LTC", "LINK", "AVAX", "TRX")
# Bybit не даёт общей подписки — только по монете; берём сотню самых торгуемых.
LIQS_BYBIT_TOP = 100
_liqs_q: list = []
_liqs_q_lock = threading.Lock()
# Биржа → когда она последний раз подала признак жизни: событие, сообщение
# вебсокета или удачный опрос. Тихая биржа без ликвидаций — не сломанная.
_liqs_live: dict = {}
_LIQS: dict = {}
_liqs_started = False


def _liqs_con() -> sqlite3.Connection:
    con = _liq_oi_con()
    con.execute("CREATE TABLE IF NOT EXISTS liq_ev (ex TEXT NOT NULL, sym TEXT NOT NULL, t INTEGER NOT NULL, "
                "side INTEGER NOT NULL, px REAL NOT NULL, usd REAL NOT NULL)")
    con.execute("CREATE UNIQUE INDEX IF NOT EXISTS liq_ev_u ON liq_ev (ex, t, sym, side, px, usd)")
    con.execute("CREATE INDEX IF NOT EXISTS liq_ev_t ON liq_ev (t)")
    # Карта берёт ленту по одной монете (liq_map, real) — по монете и времени.
    con.execute("CREATE INDEX IF NOT EXISTS liq_ev_st ON liq_ev (sym, t)")
    return con


def _liqs_sym(raw: str) -> tuple[str, float]:
    """BTCUSDT / BTC-USDT-SWAP / BTC_USDT / 1000PEPEUSDT → (монета, делитель цены).
    У «1000PEPE» цена контракта — за тысячу монет; сумма в долларах верна и так,
    а цену для ленты делим обратно."""
    s = str(raw or "").upper().replace("-SWAP", "")
    s = re.sub(r"[-_]?(USDT|USDC|USD|PERP)$", "", s).replace("-", "").replace("_", "")
    m = re.fullmatch(r"(1000000|10000|1000|100)([A-Z][A-Z0-9]*)", s)
    if m:
        return m.group(2), float(m.group(1))
    return ("BTC" if s == "XBT" else s), 1.0


def _liqs_put(ex: str, raw_sym: str, t_ms: int, long_liq: bool, px: float, usd: float) -> None:
    sym, div = _liqs_sym(raw_sym)
    # NaN и бесконечность — не сумма и не цена (NaN <= 0 ложно и проходил):
    # одна такая запись роняла подсчёт ликвидаций на карте по монете.
    if not sym or not (0 < usd < 1e13 and 0 < px < 1e12 and 0 < t_ms < 1e14) or not re.fullmatch(r"[A-Z][A-Z0-9]{0,14}", sym):
        return
    with _liqs_q_lock:
        _liqs_q.append((ex, sym, int(t_ms), 1 if long_liq else 0, px / div, round(usd, 2)))
    _liqs_live[ex] = time.time()


def _liqs_writer() -> None:
    """Очередь событий → база, раз в две секунды; раз в час — чистка старого."""
    last_prune = 0.0
    while True:
        time.sleep(2)
        with _liqs_q_lock:
            batch = _liqs_q[:]
            _liqs_q.clear()
        if not batch and time.time() - last_prune < 3600:
            continue
        try:
            con = _liqs_con()
            try:
                con.executemany("INSERT OR IGNORE INTO liq_ev VALUES (?,?,?,?,?,?)", batch)
                if time.time() - last_prune >= 3600:
                    con.execute("DELETE FROM liq_ev WHERE t < ?", ((now() - LIQS_KEEP) * 1000,))
                    last_prune = time.time()
                con.commit()
            finally:
                con.close()
        except sqlite3.Error as e:
            print(f"liqs write: {e}", file=sys.stderr)


# Свой маленький клиент вебсокетов: стандартной библиотеки хватает, а лишняя
# зависимость на сервере — это ещё одна вещь, которая может не встать.
class _WS:
    def __init__(self, url: str, headers: dict | None = None, timeout: float = 30.0):
        u = urlsplit(url)
        port = u.port or (443 if u.scheme == "wss" else 80)
        # Прокси из окружения — как у urllib: где он задан, напрямую не выйти.
        proxy = urllib.request.getproxies().get("https", "")
        if proxy and not urllib.request.proxy_bypass(u.hostname or ""):
            pu = urlsplit(proxy)
            raw = socket.create_connection((pu.hostname, pu.port or 80), timeout=timeout)
            raw.sendall(f"CONNECT {u.hostname}:{port} HTTP/1.1\r\nHost: {u.hostname}:{port}\r\n\r\n".encode())
            resp = b""
            while b"\r\n\r\n" not in resp:
                chunk = raw.recv(4096)
                if not chunk:
                    raise ConnectionError("ws: proxy closed")
                resp += chunk
            if b" 200" not in resp.split(b"\r\n", 1)[0]:
                raise ConnectionError("ws: proxy " + resp.split(b"\r\n", 1)[0].decode(errors="replace"))
        else:
            raw = socket.create_connection((u.hostname, port), timeout=timeout)
        self.sock = ssl.create_default_context().wrap_socket(raw, server_hostname=u.hostname) if u.scheme == "wss" else raw
        key = base64.b64encode(secrets.token_bytes(16)).decode()
        path = (u.path or "/") + (("?" + u.query) if u.query else "")
        req = (f"GET {path} HTTP/1.1\r\nHost: {u.hostname}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\nUser-Agent: wallet-tracker/1.0\r\n"
               + "".join(f"{k}: {v}\r\n" for k, v in (headers or {}).items()) + "\r\n")
        self.sock.sendall(req.encode())
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("ws: handshake closed")
            head += chunk
            if len(head) > 65536:
                raise ConnectionError("ws: handshake too long")
        top, self.buf = head.split(b"\r\n\r\n", 1)
        self.parts: list[bytes] = []
        status = top.split(b"\r\n", 1)[0].decode(errors="replace")
        if " 101 " not in status + " ":
            raise ConnectionError(f"ws: {status}")

    def send(self, data: str | bytes, opcode: int = 1) -> None:
        payload = data.encode() if isinstance(data, str) else data
        n = len(payload)
        head = bytes([0x80 | opcode])
        if n < 126:
            head += bytes([0x80 | n])
        elif n < 65536:
            head += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            head += bytes([0x80 | 127]) + struct.pack(">Q", n)
        mask = secrets.token_bytes(4)
        self.sock.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

    def _frame(self):
        """Целый кадр из буфера: (fin, код, данные) или None, если ещё не пришёл.
        Буфер не трогается, пока кадр не целый: тайм-аут чтения посреди кадра
        иначе съел бы его заголовок, и поток дальше читался бы со сдвигом."""
        b = self.buf
        if len(b) < 2:
            return None
        op, n, i = b[0] & 0x0F, b[1] & 0x7F, 2
        if n == 126:
            if len(b) < 4:
                return None
            n, i = struct.unpack(">H", b[2:4])[0], 4
        elif n == 127:
            if len(b) < 10:
                return None
            n, i = struct.unpack(">Q", b[2:10])[0], 10
        mask = b""
        if b[1] & 0x80:
            if len(b) < i + 4:
                return None
            mask, i = b[i:i + 4], i + 4
        if len(b) < i + n:
            return None
        data = b[i:i + n]
        self.buf = b[i + n:]
        if mask:
            data = bytes(x ^ mask[j % 4] for j, x in enumerate(data))
        return bool(b[0] & 0x80), op, data

    def recv(self) -> str | None:
        """Следующее текстовое сообщение; пинг отвечается сам; None — закрыто.
        Тайм-аут сокета пробрасывается наружу — уже прочитанное остаётся в буфере."""
        while True:
            f = self._frame()
            if f is None:
                chunk = self.sock.recv(65536)
                if not chunk:
                    raise ConnectionError("ws: closed")
                self.buf += chunk
                continue
            fin, op, data = f
            if op == 9:
                self.send(data, 10)
                continue
            if op == 10:
                continue
            if op == 8:
                return None
            self.parts.append(data)
            if fin:
                out = b"".join(self.parts).decode(errors="replace")
                self.parts = []
                return out

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


# Хост → до какого времени ходить сразу через nginx: биржа отказала или
# молчала напрямую (соединение есть, а событий нет — так тоже закрывают).
_liqs_relay_until: dict = {}


def _liqs_ws_open(url: str, relay_path: str) -> tuple[_WS, bool]:
    """Сначала напрямую; отказ (страна, сеть) — через nginx в Европе.
    Возвращает соединение и признак «через ретранслятор»."""
    u = urlsplit(url)
    via = RELAY.replace("https://", "wss://").replace("http://", "ws://") + relay_path + u.path.lstrip("/") \
        + (("?" + u.query) if u.query else "")
    relay_ok = bool(RELAY and API_KEY)
    if relay_ok and time.time() < _liqs_relay_until.get(u.hostname, 0.0):
        return _WS(via, {"X-Api-Key": API_KEY}), True
    try:
        return _WS(url), False
    except (OSError, ConnectionError) as e:
        if not relay_ok:
            raise
        print(f"liqs ws {u.hostname}: {e} — через ретранслятор", file=sys.stderr)
        _liqs_relay_until[u.hostname] = time.time() + 1800
        return _WS(via, {"X-Api-Key": API_KEY}), True


def _liqs_silent(url: str, relayed: bool) -> None:
    """Напрямую — тишина: следующие полчаса подключаемся через nginx."""
    if not relayed:
        _liqs_relay_until[urlsplit(url).hostname] = time.time() + 1800


def _liqs_loop(name: str, run) -> None:
    """Переподключение с паузой, растущей до минуты; удачная минута — сброс."""
    pause = 2.0
    while True:
        t0 = time.time()
        try:
            run()
        except Exception as e:  # noqa: BLE001 — обрыв: заново
            print(f"liqs {name}: {e}", file=sys.stderr)
        pause = 2.0 if time.time() - t0 > 60 else min(60.0, pause * 2)
        time.sleep(pause)


def _liqs_binance() -> None:
    url = "wss://fstream.binance.com/ws/!forceOrder@arr"
    ws, relayed = _liqs_ws_open(url, "/xr/binance-ws/")
    # Ликвидации на Binance идут каждые несколько секунд: пять минут тишины —
    # соединение мёртвое (или биржа молча не пускает).
    ws.sock.settimeout(300)
    try:
        while True:
            try:
                msg = ws.recv()
            except socket.timeout:
                _liqs_silent(url, relayed)
                raise
            if msg is None:
                return
            _liqs_live["Binance"] = time.time()
            o = (json.loads(msg) or {}).get("o") or {}
            q, ap = _fnum(o.get("z") or o.get("q")), _fnum(o.get("ap") or o.get("p"))
            # Продажа по ликвидации — закрывается лонг.
            _liqs_put("Binance", o.get("s"), int(o.get("T") or now() * 1000), o.get("S") == "SELL", ap, q * ap)
    finally:
        ws.close()


def _liqs_bybit() -> None:
    rows = ((get_json("https://api.bybit.com/v5/market/tickers?category=linear", 15) or {}).get("result") or {}).get("list") or []
    syms = [r["symbol"] for r in sorted(rows, key=lambda r: -_fnum(r.get("turnover24h")))
            if str(r.get("symbol", "")).endswith("USDT")][:LIQS_BYBIT_TOP]
    if not syms:
        raise ConnectionError("bybit: no symbols")
    url = "wss://stream.bybit.com/v5/public/linear"
    ws, relayed = _liqs_ws_open(url, "/xr/bybit-ws/")
    ws.sock.settimeout(20)
    try:
        for i in range(0, len(syms), 10):
            ws.send(json.dumps({"op": "subscribe", "args": [f"allLiquidation.{s}" for s in syms[i:i + 10]]}))
        last_ping = last_msg = time.time()
        while True:
            if time.time() - last_ping > 20:
                ws.send('{"op":"ping"}')
                last_ping = time.time()
            if time.time() - last_msg > 120:
                # Даже на пинг молчит — соединение мёртвое.
                _liqs_silent(url, relayed)
                raise ConnectionError("bybit: silent")
            try:
                msg = ws.recv()
            except socket.timeout:
                continue
            if msg is None:
                return
            last_msg = _liqs_live["Bybit"] = time.time()
            for d in (json.loads(msg) or {}).get("data") or []:
                v, p = _fnum(d.get("v")), _fnum(d.get("p"))
                # У Bybit «Buy» значит: ликвидирован лонг.
                _liqs_put("Bybit", d.get("s"), int(d.get("T") or now() * 1000), d.get("S") == "Buy", p, v * p)
    finally:
        ws.close()


_liqs_okx_ct: dict = {}


def _liqs_okx_contracts() -> None:
    """Размер контракта OKX: линейный — в монетах, инверсный — в долларах."""
    rows = (get_json("https://www.okx.com/api/v5/public/instruments?instType=SWAP", 20) or {}).get("data") or []
    for r in rows:
        _liqs_okx_ct[r.get("instId")] = (_fnum(r.get("ctVal")), r.get("ctType") == "inverse")


def _liqs_okx() -> None:
    _liqs_okx_contracts()
    ws = _WS("wss://ws.okx.com/ws/v5/public")
    ws.sock.settimeout(25)
    try:
        ws.send(json.dumps({"op": "subscribe", "args": [{"channel": "liquidation-orders", "instType": "SWAP"}]}))
        while True:
            try:
                msg = ws.recv()
            except socket.timeout:
                ws.send("ping")
                continue
            if msg is None:
                return
            _liqs_live["OKX"] = time.time()
            if msg == "pong":
                continue
            for d in (json.loads(msg) or {}).get("data") or []:
                inst = d.get("instId")
                ct, inverse = _liqs_okx_ct.get(inst, (0.0, False))
                if ct <= 0:
                    continue
                for x in d.get("details") or []:
                    sz, px = _fnum(x.get("sz")), _fnum(x.get("bkPx"))
                    usd = sz * ct if inverse else sz * ct * px
                    _liqs_put("OKX", inst, int(x.get("ts") or now() * 1000), x.get("posSide") == "long", px, usd)
    finally:
        ws.close()


def _liqs_gate_loop() -> None:
    mult: dict = {}
    seen: set = set()
    since = now() - 3600
    while True:
        try:
            if not mult or int(time.time()) % 3600 < 30:
                for r in get_json("https://api.gateio.ws/api/v4/futures/usdt/contracts", 20) or []:
                    mult[r.get("name")] = _fnum(r.get("quanto_multiplier"))
            rows = get_json(f"https://api.gateio.ws/api/v4/futures/usdt/liq_orders?from={since}&limit=1000", 15) or []
            if isinstance(rows, list):
                _liqs_live["Gate"] = time.time()
            for r in rows if isinstance(rows, list) else []:
                key = (r.get("contract"), r.get("time"), r.get("size"), r.get("fill_price"), r.get("order_price"))
                if key in seen:
                    continue
                seen.add(key)
                size, px = _fnum(r.get("size")), _fnum(r.get("fill_price"))
                usd = abs(size) * mult.get(r.get("contract"), 0.0) * px
                # Отрицательный размер — закрывался шорт.
                _liqs_put("Gate", r.get("contract"), int(r.get("time") or 0) * 1000, size > 0, px, usd)
                since = max(since, int(r.get("time") or 0))
            if len(seen) > 20000:
                seen = set(list(seen)[-5000:])
        except Exception as e:  # noqa: BLE001
            print(f"liqs gate: {e}", file=sys.stderr)
        time.sleep(20)


def _liqs_htx_loop() -> None:
    seen: set = set()
    while True:
        for c in LIQS_HTX:
            try:
                res = get_json(f"https://api.hbdm.com/linear-swap-api/v3/swap_liquidation_orders?contract={c}-USDT&trade_type=0", 15) or {}
                if res.get("code") == 200 or res.get("status") == "ok":
                    _liqs_live["HTX"] = time.time()
                for r in res.get("data") or []:
                    qid = r.get("query_id")
                    if qid in seen:
                        continue
                    seen.add(qid)
                    # Покупка на закрытие — закрывался шорт; продажа — лонг.
                    _liqs_put("HTX", r.get("contract_code"), int(r.get("created_at") or 0),
                              r.get("direction") == "sell", _fnum(r.get("price")), _fnum(r.get("trade_turnover")))
            except Exception as e:  # noqa: BLE001
                print(f"liqs htx {c}: {e}", file=sys.stderr)
            time.sleep(2)
        if len(seen) > 50000:
            seen = set(list(seen)[-10000:])
        time.sleep(30)


def _liqs_kraken() -> None:
    """Kraken Futures: лента сделок всех бессрочных PF_ — у ликвидаций
    type = liquidation. Сторона — у того, кто взял: ликвидация и берёт."""
    rows = (get_json("https://futures.kraken.com/derivatives/api/v3/tickers", 20) or {}).get("tickers") or []
    pids = [r["symbol"] for r in rows if str(r.get("symbol", "")).startswith("PF_") and not r.get("suspended")]
    if not pids:
        raise ConnectionError("kraken: no products")
    ws = _WS("wss://futures.kraken.com/ws/v1")
    ws.sock.settimeout(30)
    try:
        ws.send(json.dumps({"event": "subscribe", "feed": "heartbeat"}))
        for i in range(0, len(pids), 50):
            ws.send(json.dumps({"event": "subscribe", "feed": "trade", "product_ids": pids[i:i + 50]}))
        while True:
            try:
                msg = ws.recv()
            except socket.timeout:
                raise ConnectionError("kraken: silent")  # раз в минуту приходит хотя бы heartbeat
            if msg is None:
                return
            _liqs_live["Kraken"] = time.time()
            m = json.loads(msg) or {}
            if m.get("feed") not in ("trade", "trade_snapshot"):
                continue
            for d in m.get("trades") or [m]:
                if d.get("type") != "liquidation":
                    continue
                q, p = _fnum(d.get("qty")), _fnum(d.get("price"))
                _liqs_put("Kraken", str(d.get("product_id") or m.get("product_id") or "")[3:],
                          int(d.get("time") or now() * 1000), d.get("side") == "sell", p, q * p)
    finally:
        ws.close()


class _LiqsSeen:
    """Что из опроса уже записано: повтор того же ответа — не новое событие."""

    def __init__(self, cap: int = 20000):
        self.s: set = set()
        self.cap = cap

    def new(self, key) -> bool:
        if key in self.s:
            return False
        self.s.add(key)
        if len(self.s) > self.cap:
            self.s = set(list(self.s)[-self.cap // 4:])
        return True


def _liqs_poll(name: str, every: float, fn) -> None:
    """Опрос биржи по кругу; сбой — в журнал, круг — дальше."""
    seen = _LiqsSeen()
    while True:
        try:
            fn(seen)
            _liqs_live[name] = time.time()
        except Exception as e:  # noqa: BLE001
            print(f"liqs {name}: {e}", file=sys.stderr)
        time.sleep(every)


def _liqs_bitfinex(seen: _LiqsSeen) -> None:
    """Bitfinex: общая лента ликвидаций всех деривативов одним запросом.
    Каждая позиция — двумя строками: срабатывание и исполнение; берём одну."""
    for row in get_json("https://api-pub.bitfinex.com/v2/liquidations/hist?limit=200", 15) or []:
        r = row[0] if isinstance(row, list) and row and isinstance(row[0], list) else row
        if not isinstance(r, list) or len(r) < 12 or r[0] != "pos" or not seen.new(r[1]):
            continue
        key = str(r[4] or "")
        if not (key.startswith("t") and "F0:" in key) or key.startswith("tTEST"):
            continue
        amt, px = _fnum(r[5]), _fnum(r[11]) or _fnum(r[6])
        # Положительный размер — позиция была лонгом.
        _liqs_put("Bitfinex", key[1:key.index("F0:")], int(r[2] or 0), amt > 0, px, abs(amt) * px)


def _liqs_deribit(seen: _LiqsSeen) -> None:
    """Deribit: в сделке поле liquidation — M (ликвидирован мейкер), T (тейкер)
    или MT. Обратные BTC и ETH считают объём в долларах, линейные USDC — в монетах."""
    for cur in ("BTC", "ETH", "USDC"):
        r = (get_json(f"https://www.deribit.com/api/v2/public/get_last_trades_by_currency"
                      f"?currency={cur}&kind=future&count=1000", 15) or {}).get("result") or {}
        for x in r.get("trades") or []:
            liq = str(x.get("liquidation") or "")
            if not liq or not seen.new(x.get("trade_id")):
                continue
            name, px, amt = str(x.get("instrument_name") or ""), _fnum(x.get("price")), _fnum(x.get("amount"))
            sell = x.get("direction") == "sell"
            # Ликвидирован тейкер — его сторона та же, что у сделки; мейкер — обратная.
            long_liq = sell if "T" in liq else not sell
            _liqs_put("Deribit", name.split("-")[0].split("_")[0], int(x.get("timestamp") or 0), long_liq,
                      px, amt if cur != "USDC" else amt * px)
        time.sleep(1)


def _liqs_top(rows: list, key, n: int) -> list:
    return [r for r in sorted(rows, key=key)][:n]


def _liqs_dydx(seen: _LiqsSeen) -> None:
    """dYdX: у ликвидации в ленте сделок type = LIQUIDATED; по 20 самым торгуемым рынкам."""
    mk = ((get_json("https://indexer.dydx.trade/v4/perpetualMarkets", 20) or {}).get("markets") or {}).values()
    for m in _liqs_top([m for m in mk if m.get("status") == "ACTIVE"], lambda m: -_fnum(m.get("volume24H")), 20):
        t = m.get("ticker")
        for x in (get_json(f"https://indexer.dydx.trade/v4/trades/perpetualMarket/{t}?limit=100", 15) or {}).get("trades") or []:
            if x.get("type") != "LIQUIDATED" or not seen.new(x.get("id")):
                continue
            sz, px = _fnum(x.get("size")), _fnum(x.get("price"))
            try:
                ts = calendar.timegm(time.strptime(str(x.get("createdAt"))[:19], "%Y-%m-%dT%H:%M:%S")) * 1000
            except ValueError:
                continue
            _liqs_put("dYdX", str(t).split("-")[0], ts, x.get("side") == "SELL", px, sz * px)
        time.sleep(0.5)


def _liqs_lighter(seen: _LiqsSeen) -> None:
    """Lighter: у ликвидации type = liquidation. Ликвидирует тейкер: продал
    (мейкер — покупатель) — значит, закрывали лонг."""
    rows = (get_json("https://mainnet.zklighter.elliot.ai/api/v1/orderBookDetails", 25) or {}).get("order_book_details") or []
    rows = [r for r in rows if r.get("market_type") == "perp" and r.get("status") == "active"]
    for r in _liqs_top(rows, lambda r: -_fnum(r.get("daily_quote_token_volume")), 20):
        got = get_json(f"https://mainnet.zklighter.elliot.ai/api/v1/recentTrades?market_id={r.get('market_id')}&limit=100", 15) or {}
        for x in got.get("trades") or []:
            if x.get("type") != "liquidation" or not seen.new(x.get("trade_id")):
                continue
            _liqs_put("Lighter", str(r.get("symbol") or ""), int(x.get("timestamp") or 0),
                      not x.get("is_maker_ask"), _fnum(x.get("price")), _fnum(x.get("usd_amount")))
        time.sleep(0.5)


def _liqs_paradex(seen: _LiqsSeen) -> None:
    """Paradex: у ликвидации trade_type = LIQUIDATION, сторона — тейкера."""
    rows = (get_json("https://api.prod.paradex.trade/v1/markets/summary?market=ALL", 30) or {}).get("results") or []
    rows = [r for r in rows if str(r.get("symbol") or "").endswith("-USD-PERP")]
    for r in _liqs_top(rows, lambda r: -_fnum(r.get("volume_24h")), 15):
        m = r.get("symbol")
        for x in (get_json(f"https://api.prod.paradex.trade/v1/trades?market={m}&page_size=100", 15) or {}).get("results") or []:
            if x.get("trade_type") != "LIQUIDATION" or not seen.new(x.get("id")):
                continue
            sz, px = _fnum(x.get("size")), _fnum(x.get("price"))
            _liqs_put("Paradex", str(m)[:-9], int(x.get("created_at") or 0), x.get("side") == "SELL", px, sz * px)
        time.sleep(0.5)


# Все источники ленты — в порядке, в каком их показывает приложение.
LIQS_ALL = ("Binance", "Bybit", "OKX", "Kraken", "Gate", "HTX", "Bitfinex", "Deribit", "dYdX", "Lighter", "Paradex")
LIQS_POLL = (("Bitfinex", 60, _liqs_bitfinex), ("Deribit", 60, _liqs_deribit), ("dYdX", 90, _liqs_dydx),
             ("Lighter", 90, _liqs_lighter), ("Paradex", 120, _liqs_paradex))


def liqs_start() -> None:
    """Сборщики — по потоку на биржу и писатель; запускается один раз."""
    global _liqs_started
    if _liqs_started:
        return
    _liqs_started = True
    try:
        _liqs_con().close()
    except sqlite3.Error as e:
        print(f"liqs db: {e}", file=sys.stderr)
    threading.Thread(target=_liqs_writer, daemon=True, name="liqs-db").start()
    for name, fn in (("Binance", _liqs_binance), ("Bybit", _liqs_bybit), ("OKX", _liqs_okx), ("Kraken", _liqs_kraken)):
        threading.Thread(target=_liqs_loop, args=(name, fn), daemon=True, name=f"liqs-{name}").start()
    for name, every, fn in LIQS_POLL:
        threading.Thread(target=_liqs_poll, args=(name, every, fn), daemon=True, name=f"liqs-{name}").start()
    threading.Thread(target=_liqs_gate_loop, daemon=True, name="liqs-gate").start()
    threading.Thread(target=_liqs_htx_loop, daemon=True, name="liqs-htx").start()


def _liqs_build(win: str, sym: str, min_usd: float) -> dict:
    span, step = LIQS_WIN[win]
    end = now()
    start = end - span
    con = _liqs_con()
    try:
        q = "FROM liq_ev WHERE t >= ?" + (" AND sym = ?" if sym else "")
        args: tuple = (start * 1000,) + ((sym,) if sym else ())
        tot = con.execute(f"SELECT side, SUM(usd), COUNT(*) {q} GROUP BY side", args).fetchall()
        by_ex = con.execute(f"SELECT ex, side, SUM(usd) {q} GROUP BY ex, side", args).fetchall()
        by_sym = con.execute(f"SELECT sym, side, SUM(usd) {q} GROUP BY sym, side", args).fetchall()
        bars = con.execute(f"SELECT (t / 1000 - ?) / ?, side, SUM(usd) {q} GROUP BY 1, side",
                           (start, step) + args).fetchall()
        feed = con.execute(f"SELECT ex, sym, t, side, px, usd {q} AND usd >= ? ORDER BY t DESC LIMIT ?",
                           args + (min_usd, LIQS_FEED)).fetchall()
        big = con.execute(f"SELECT ex, sym, t, side, px, usd {q} ORDER BY usd DESC LIMIT 1", args).fetchone()
        first = con.execute("SELECT MIN(t) FROM liq_ev").fetchone()[0]
    finally:
        con.close()
    T = {"L": 0.0, "S": 0.0, "n": 0}
    for side, usd, n in tot:
        T["L" if side else "S"] += usd or 0.0
        T["n"] += n
    exs: dict = {}
    for ex, side, usd in by_ex:
        exs.setdefault(ex, [0.0, 0.0])[0 if side else 1] += usd or 0.0
    syms: dict = {}
    for s, side, usd in by_sym:
        syms.setdefault(s, [0.0, 0.0])[0 if side else 1] += usd or 0.0
    nb = span // step
    B = [[start + i * step, 0.0, 0.0] for i in range(nb)]
    for i, side, usd in bars:
        if 0 <= int(i) < nb:
            B[int(i)][1 if side else 2] += usd or 0.0

    def ev(r):
        return {"ex": r[0], "s": r[1], "t": r[2] // 1000, "L": bool(r[3]), "px": r[4], "usd": round(r[5])}

    live = {ex: int(t) for ex, t in _liqs_live.items()}
    return {"ok": True, "win": win, "sym": sym, "at": end,
            "tot": {"L": round(T["L"]), "S": round(T["S"]), "n": T["n"]},
            "ex": sorted(([e, round(v[0]), round(v[1])] for e, v in exs.items()), key=lambda x: -(x[1] + x[2])),
            "coins": sorted(([s, round(v[0]), round(v[1])] for s, v in syms.items()), key=lambda x: -(x[1] + x[2]))[:40],
            "bars": [[b[0], round(b[1]), round(b[2])] for b in B], "step": step,
            "feed": [ev(r) for r in feed], "big": ev(big) if big else None,
            "live": live, "srcs": list(LIQS_ALL), "since": (first // 1000) if first else None}


def liqs_data(win: str, sym: str = "", min_usd: float = 0.0) -> dict:
    liqs_start()
    win = win if win in LIQS_WIN else "24h"
    sym = re.sub(r"[^A-Z0-9]", "", (sym or "").upper())[:15]
    min_usd = min(10_000_000.0, max(0.0, min_usd))
    return cached_small(_LIQS, (win, sym, min_usd), LIQS_TTL, lambda: _liqs_build(win, sym, min_usd))


# --- График: ликвидации и сделки китов на свечах ---------------------------
# Для своего графика приложения. Ликвидации — настоящие принудительные
# закрытия с 11 бирж из liq_ev, сложенные по свечам нужного размера.
# Сделки китов — крупные филлы кошельков базы на Hyperliquid (от $100 000)
# за неделю: один проход по всем монетам раз в пять минут, а не запрос на
# каждого человека.
CHART_LIQ_TTL = 30
CHART_WHALE_TTL = 300
CHART_WHALE_DAYS = 7
CHART_WHALE_MIN = 100_000
CHART_WHALE_TOP = 150
_CHART: dict = disk_cache({}, "chart")


def chart_liqs(sym: str, step: int) -> dict:
    sym = re.sub(r"[^A-Z0-9]", "", (sym or "").upper())[:15]
    if not sym:
        return {"ok": False, "error": "bad_args"}
    step = max(60, min(7 * 86400, int(step or 3600)))

    def build() -> dict:
        liqs_start()
        end = now()
        # Неделя хранится; мелкими свечами столько не нужно — до 1500 свечей.
        start = end - min(LIQS_KEEP, step * 1500)
        con = _liqs_con()
        try:
            rows = con.execute(
                "SELECT (t / 1000) / ? * ?, side, SUM(usd), COUNT(*) FROM liq_ev "
                "WHERE t >= ? AND sym = ? GROUP BY 1, side", (step, step, start * 1000, sym)).fetchall()
        finally:
            con.close()
        by: dict = {}
        for t, side, usd_, n in rows:
            r = by.setdefault(int(t), [int(t), 0, 0, 0])
            r[1 if side else 2] += round(usd_ or 0)
            r[3] += n
        return {"ok": True, "sym": sym, "step": step, "rows": sorted(by.values())}

    return cached_small(_CHART, ("liq", sym, step), CHART_LIQ_TTL, build)


def _chart_whales_build() -> dict:
    hl = open_db(HL_DB)
    if not hl or not table_exists(hl, "hl_fills"):
        return {}
    since = (now() - CHART_WHALE_DAYS * 86400) * 1000
    out: dict = {}
    try:
        rows = hl.execute(
            "SELECT coin, ts, px, notional_nanos, dir_code, side, wallet FROM hl_fills "
            "WHERE ts >= ? AND notional_nanos >= ? AND wallet NOT IN (SELECT wallet FROM hl_banned)"
            if table_exists(hl, "hl_banned") else
            "SELECT coin, ts, px, notional_nanos, dir_code, side, wallet FROM hl_fills WHERE ts >= ? AND notional_nanos >= ?",
            (since, int(CHART_WHALE_MIN * 1e9))).fetchall()
    except sqlite3.Error as e:
        sys.stderr.write(f"[api] chart whales: {e}\n")
        return {}
    finally:
        hl.close()
    for coin, ts, px, notional, code, side, wallet in rows:
        out.setdefault(coin, []).append((int(ts), _f(px), usd(notional), int(code or 0), str(side or ""), wallet))
    res: dict = {}
    for coin, lst in out.items():
        lst.sort(key=lambda r: -r[2])
        res[coin] = [{"t": r[0] // 1000, "px": r[1], "usd": round(r[2]),
                      # Покупка — открыл лонг или закрыл шорт; продажа — наоборот.
                      "buy": r[3] in (DIR_OPEN_LONG, DIR_CLOSE_SHORT) or (r[3] not in (DIR_OPEN_SHORT, DIR_CLOSE_LONG) and r[4] == "B"),
                      "open": r[3] in (DIR_OPEN_LONG, DIR_OPEN_SHORT),
                      "w": r[5]} for r in lst[:CHART_WHALE_TOP]]
    return res


def chart_whales(coin: str) -> dict:
    coin = (coin or "").strip()[:24]
    if not re.fullmatch(r"(?:[a-z]{1,8}:)?[A-Za-z0-9]{1,16}", coin):
        return {"ok": False, "error": "bad_args"}
    allc = cached_bg(_CHART, "whales", CHART_WHALE_TTL, _chart_whales_build) or {}
    rows = allc.get(coin) or allc.get(coin.upper()) or []
    return {"ok": True, "coin": coin, "min": CHART_WHALE_MIN, "days": CHART_WHALE_DAYS, "rows": rows}


# --- Алерты по цене с графика ----------------------------------------------
# Человек проводит на графике горизонтальную линию и жмёт «🔔» — бот пишет
# ему в Telegram, когда цена её коснётся. Цены — раз в 10 секунд одним
# запросом на всё: Binance spot (через публичное зеркало data-api) и
# Hyperliquid allMids — для того, чего на Binance нет, и для рынков HIP-3.
# Сработавший алерт снимается (одноразовый, как у TradingView по умолчанию)
# и неделю виден в списке как «сработал».
PXA_SCHEMA = """
CREATE TABLE IF NOT EXISTS px_alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id TEXT NOT NULL,
    sym TEXT NOT NULL,
    price REAL NOT NULL,
    dir INTEGER NOT NULL,
    lang TEXT NOT NULL DEFAULT 'en',
    note TEXT NOT NULL DEFAULT '',
    created INTEGER NOT NULL,
    fired INTEGER NOT NULL DEFAULT 0,
    fired_px REAL NOT NULL DEFAULT 0,
    tries INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_px_alerts_chat ON px_alerts(chat_id, fired);
CREATE INDEX IF NOT EXISTS idx_px_alerts_open ON px_alerts(fired);
"""
PXA_MAX = 30
PXA_DAY = 200
PXA_EVERY = 10
PXA_KEEP_FIRED = 7 * 86400
PXA_LANGS = ("en", "ru", "uk", "de", "es", "fr", "pt", "pl", "tr", "id", "vi", "hi", "ar", "ja", "ko", "zh")
_PXA_SYM = re.compile(r"(?:[a-z]{1,8}:)?[A-Z0-9]{1,16}")
_pxa_px: dict = {"at": 0.0, "px": {}}


# Алерт на наклонной линии (тренд, луч): две точки — время в мс и цена; на
# лог-шкале линия прямая в логарифмах, и уровень считается так же, как она
# нарисована. Столбцы добавлены позже таблицы — для уже созданной базы их
# доливает _pxa_con.
PXA_LINE_COLS = (("kind", "TEXT NOT NULL DEFAULT 'h'"), ("t1", "INTEGER NOT NULL DEFAULT 0"), ("p1", "REAL NOT NULL DEFAULT 0"),
                 ("t2", "INTEGER NOT NULL DEFAULT 0"), ("p2", "REAL NOT NULL DEFAULT 0"), ("lg", "INTEGER NOT NULL DEFAULT 0"))


def _pxa_con():
    con = open_db(DB, write=True)
    if con:
        con.executescript(PXA_SCHEMA)
        have = cols(con, "px_alerts")
        for name, decl in PXA_LINE_COLS:
            if name not in have:
                con.execute(f"ALTER TABLE px_alerts ADD COLUMN {name} {decl}")
        con.commit()
    return con


def _pxa_line(body: dict) -> tuple | None:
    """Линия из запроса: (t1, p1, t2, p2, лог). Нет или кривая — None."""
    ln = body.get("line")
    if not isinstance(ln, dict):
        return None
    try:
        t1, p1, t2, p2 = int(ln["t1"]), float(ln["p1"]), int(ln["t2"]), float(ln["p2"])
    except (KeyError, TypeError, ValueError):
        return None
    if t1 == t2 or not all(math.isfinite(v) and v > 0 for v in (p1, p2)) or min(t1, t2) < 1_000_000_000_000:
        return None
    if t2 < t1:
        t1, p1, t2, p2 = t2, p2, t1, p1
    return t1, p1, t2, p2, 1 if ln.get("log") else 0


def _pxa_level(kind: str, price: float, t1: int, p1: float, t2: int, p2: float, lg: int, at_ms: int | None = None) -> float:
    """Уровень алерта сейчас: горизонталь — её цена, линия — её точка на текущий момент."""
    if kind != "l" or t1 == t2:
        return price
    k = ((at_ms if at_ms is not None else now() * 1000) - t1) / (t2 - t1)
    if lg:
        return math.exp(math.log(p1) + (math.log(p2) - math.log(p1)) * k)
    return p1 + (p2 - p1) * k


def _pxa_sym(raw: str) -> str:
    s = str(raw or "").strip()
    if ":" in s:
        dex, name = s.split(":", 1)
        s = f"{dex.lower()}:{name.upper()}"
    else:
        s = s.upper()
    return s if _PXA_SYM.fullmatch(s) else ""


def _pxa_prices(syms: set) -> dict:
    """Текущие цены нужных монет: Binance spot, иначе Hyperliquid."""
    out: dict = {}
    try:
        with urllib.request.urlopen("https://data-api.binance.vision/api/v3/ticker/price", timeout=8) as r:
            rows = json.loads(r.read().decode())
        bmap = {str(x.get("symbol")): float(x.get("price") or 0) for x in rows if isinstance(x, dict)}
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        bmap = {}
    for s in syms:
        v = bmap.get(f"{s}USDT") if ":" not in s else None
        if v:
            out[s] = v
    rest = [s for s in syms if s not in out]
    if rest:
        dexes = {s.split(":", 1)[0] for s in rest if ":" in s}
        mids: dict = {}
        got = hl_post({"type": "allMids"})
        if isinstance(got, dict):
            mids.update(got)
        for dx in dexes:
            got = hl_post({"type": "allMids", "dex": dx})
            if isinstance(got, dict):
                mids.update(got)
        for s in rest:
            v = mids.get(s)
            if v is None and f"k{s}" in mids:
                # kPEPE у Hyperliquid — цена тысячи PEPE.
                v = float(mids[f"k{s}"]) / 1000
            try:
                if v is not None and float(v) > 0:
                    out[s] = float(v)
            except (TypeError, ValueError):
                pass
    return out


def _pxa_fmt(v: float) -> str:
    a = abs(v)
    d = 2 if a >= 100 else 4 if a >= 1 else min(12, -int(math.floor(math.log10(a))) + 3) if a > 0 else 2
    return f"{v:,.{d}f}".replace(",", " ")


def pxa_list(chat: str) -> dict:
    con = _pxa_con()
    if not con:
        return {"ok": False, "error": "db"}
    try:
        cut = now() - PXA_KEEP_FIRED
        rows = con.execute(
            "SELECT id, sym, price, dir, note, created, fired, fired_px, kind, t1, p1, t2, p2, lg FROM px_alerts "
            "WHERE chat_id=? AND (fired=0 OR fired>=?) ORDER BY fired>0, created DESC LIMIT 100", (chat, cut)).fetchall()
        return {"ok": True, "max": PXA_MAX, "items": [
            {"id": r[0], "sym": r[1], "price": round(_pxa_level(r[8], r[2], r[9], r[10], r[11], r[12], r[13]), 12) if not r[6] else r[2],
             "dir": r[3], "note": r[4], "at": r[5], "fired": r[6], "fpx": r[7], "kind": r[8]}
            for r in rows]}
    finally:
        con.close()


def pxa_add(chat: str, body: dict) -> dict:
    sym = _pxa_sym(body.get("sym"))
    line = _pxa_line(body)
    try:
        price = float(body.get("price")) if not line else _pxa_level("l", 0, *line)
    except (TypeError, ValueError):
        price = 0.0
    if not sym or not (price > 0) or not math.isfinite(price):
        return {"ok": False, "error": "bad_args"}
    lang = str(body.get("lang") or "en")
    lang = lang if lang in PXA_LANGS else "en"
    note = re.sub(r"[\x00-\x1f\x7f]", "", str(body.get("note") or ""))[:24]
    cur = _pxa_prices({sym}).get(sym)
    if not cur:
        return {"ok": False, "error": "no_price"}
    con = _pxa_con()
    if not con:
        return {"ok": False, "error": "db"}
    try:
        n = con.execute("SELECT COUNT(*) FROM px_alerts WHERE chat_id=? AND fired=0", (chat,)).fetchone()[0]
        day = con.execute("SELECT COUNT(*) FROM px_alerts WHERE chat_id=? AND created>=?", (chat, now() - 86400)).fetchone()[0]
        if n >= PXA_MAX or day >= PXA_DAY:
            return {"ok": False, "error": "limit", "max": PXA_MAX}
        # Выше текущей цены — ждём роста до неё, ниже — падения.
        d = 1 if price >= cur else -1
        t1, p1, t2, p2, lg = line or (0, 0.0, 0, 0.0, 0)
        cur_id = con.execute(
            "INSERT INTO px_alerts(chat_id, sym, price, dir, lang, note, created, kind, t1, p1, t2, p2, lg) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (chat, sym, price, d, lang, note, now(), "l" if line else "h", t1, p1, t2, p2, lg)).lastrowid
        con.commit()
        return {"ok": True, "id": cur_id, "dir": d, "now": cur}
    finally:
        con.close()


def pxa_move(chat: str, body: dict) -> dict:
    line = _pxa_line(body)
    try:
        aid = int(body.get("id"))
        price = float(body.get("price")) if not line else _pxa_level("l", 0, *line)
    except (TypeError, ValueError):
        return {"ok": False, "error": "bad_args"}
    if not (price > 0) or not math.isfinite(price):
        return {"ok": False, "error": "bad_args"}
    con = _pxa_con()
    if not con:
        return {"ok": False, "error": "db"}
    try:
        row = con.execute("SELECT sym FROM px_alerts WHERE id=? AND chat_id=? AND fired=0", (aid, chat)).fetchone()
        if not row:
            return {"ok": False, "error": "not_found"}
        cur = _pxa_prices({row[0]}).get(row[0])
        if not cur:
            return {"ok": False, "error": "no_price"}
        d = 1 if price >= cur else -1
        t1, p1, t2, p2, lg = line or (0, 0.0, 0, 0.0, 0)
        con.execute("UPDATE px_alerts SET price=?, dir=?, kind=?, t1=?, p1=?, t2=?, p2=?, lg=? WHERE id=?",
                    (price, d, "l" if line else "h", t1, p1, t2, p2, lg, aid))
        con.commit()
        return {"ok": True, "id": aid, "dir": d}
    finally:
        con.close()


def pxa_del(chat: str, body: dict) -> dict:
    try:
        aid = int(body.get("id"))
    except (TypeError, ValueError):
        return {"ok": False, "error": "bad_args"}
    con = _pxa_con()
    if not con:
        return {"ok": False, "error": "db"}
    try:
        con.execute("DELETE FROM px_alerts WHERE id=? AND chat_id=?", (aid, chat))
        con.commit()
        return {"ok": True}
    finally:
        con.close()


def pxa_check() -> int:
    """Один проход: сверить цены, отправить сработавшие. Вернёт, сколько ушло."""
    con = _pxa_con()
    if not con:
        return 0
    try:
        rows = con.execute("SELECT id, chat_id, sym, price, dir, lang, note, tries, kind, t1, p1, t2, p2, lg "
                           "FROM px_alerts WHERE fired=0").fetchall()
        if not rows:
            return 0
        px = _pxa_prices({r[2] for r in rows})
        _pxa_px.update(at=time.time(), px=px)
        sent = 0
        for aid, chat, sym, price, d, lang, note, tries, kind, t1, p1, t2, p2, lg in rows:
            cur = px.get(sym)
            level = _pxa_level(kind, price, t1, p1, t2, p2, lg)
            if not cur or not ((d > 0 and cur >= level) or (d < 0 and cur <= level)):
                continue
            name = sym.split(":")[-1]
            key = ("pxa_lup" if d > 0 else "pxa_ldn") if kind == "l" else ("pxa_up" if d > 0 else "pxa_dn")
            text = dgi.tr(lang, key, s=name, p=_pxa_fmt(level), now=_pxa_fmt(cur))
            if note:
                text += f"\n{note}"
            ok = tg_api("sendMessage", {"chat_id": chat, "text": text, "disable_web_page_preview": True}) is not None
            # Не дошло (бот заблокирован, сеть) — ещё две попытки, потом снимаем.
            if ok or tries >= 2:
                con.execute("UPDATE px_alerts SET fired=?, fired_px=?, price=?, tries=tries+1 WHERE id=?", (now(), cur, level, aid))
                sent += 1 if ok else 0
            else:
                con.execute("UPDATE px_alerts SET tries=tries+1 WHERE id=?", (aid,))
        con.execute("DELETE FROM px_alerts WHERE fired>0 AND fired<?", (now() - PXA_KEEP_FIRED,))
        con.commit()
        return sent
    finally:
        con.close()


# --- Итоги дня ETF в Telegram ----------------------------------------------
# Один переключатель на экране «Институциональные потоки»: каждый торговый
# день, когда спотовые биткоин-ETF США купили или продали хоть сколько-то,
# подписанным с Премиумом уходит сообщение в Telegram — итог дня, кто купил и
# кто продал больше всех; на их языке, с подписью источника (цифры — из
# набора TFTC, CC BY 4.0: источник и ссылка на лицензию нужны и здесь).
# Выходные и праздники — без сообщения: торгов нет, нового дня в наборе нет.
#
# Один день — одно сообщение человеку: у подписки свой последний полученный
# день (last_day). Только свежий день (не старше ETFD_FRESH): после
# перезапуска или долгого простоя старые дни не рассылаются. Включил алерт
# после того, как день уже разослан (etf_day_sent), — этот день не придёт.
# Без Премиума подписка не удаляется, но сообщения нет (продлит — придут).
#
# Доставка (etfd_send): сбой по пути — сеть, лимит Telegram, Telegram прилёг —
# не вина человека: попробуем на следующем проходе, пока день свежий. Три
# сбоя подряд — Telegram недоступен, проход прерывается. Отписка — только
# когда Telegram ответил, что человека нет: заблокировал бота или удалил
# аккаунт (ETFD_FAILS раз подряд). Каждая запись в базу — сразу и коротко:
# база не держится запертой, пока идут сообщения.
#
# Неполный день: фонды отчитываются в разное время (IBIT — часто последним), и
# TFTC может дописывать день по мере отчётов. Поэтому рассылка — только когда
# цифры дня не менялись ETFD_STABLE (etf_day_seen): иначе сообщение ушло бы с
# неполной суммой, а то и с крупным днём, которого в итоге не было.
#
# Много подписчиков: читаем их пачками по ETFD_BATCH (по порядку включения,
# с места, где остановились), Премиум — одним запросом на пачку, шлём в
# ETFD_WORKERS потоков, но всего не чаще ETFD_RATE в секунду: у Telegram
# предел — около 30 сообщений в секунду на бота, выше — ответы 429.
# Миллион подписчиков — около 11 часов на день; день свежий пять суток.
# Порции растут 1 → 2 → 4 → 8 и после любого сбоя снова с одного: если
# Telegram лёг, проход заканчивается на трёх сообщениях, а не на тысячах.
# День свежий столько же, сколько его считает свежим экран (etf.STALE_DAYS,
# 5 суток): TFTC выкладывает день наутро, а пятницу бывает — только в
# понедельник. При трёх сутках от начала дня пятница к понедельнику уже
# «устаревала», и её итоги не приходили никому (так пропало 23 октября 2026).
ETFD_FRESH = etf.STALE_DAYS * 86400
ETFD_STABLE = 3 * 3600
ETFD_EVERY = 900
ETFD_FAILS = 3
ETFD_BATCH = 500
ETFD_WORKERS = 8
ETFD_RATE = 25.0
# Разосланные дни: нужен только последний (новому подписчику его не шлём),
# остальное — счётчик «сколько дошло» за последние ETFD_KEEP.
ETFD_KEEP = 90 * 86400
ETFD_SCHEMA = """
CREATE TABLE IF NOT EXISTS etf_day_subs (
    chat_id TEXT PRIMARY KEY,
    lang TEXT NOT NULL DEFAULT 'en',
    at INTEGER NOT NULL,
    fails INTEGER NOT NULL DEFAULT 0,
    last_day INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS etf_day_subs_at ON etf_day_subs(at, chat_id);
CREATE TABLE IF NOT EXISTS etf_day_sent (
    day INTEGER PRIMARY KEY,
    v REAL NOT NULL,
    at INTEGER NOT NULL,
    n INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS etf_day_seen (
    day INTEGER PRIMARY KEY,
    k TEXT NOT NULL,
    since INTEGER NOT NULL
);
"""


def _etfd_con():
    con = open_db(DB, write=True)
    if con:
        con.executescript(ETFD_SCHEMA)
        # Таблица из первой версии алерта — без last_day: уже разосланный день
        # прежним подписчикам повторно не шлём.
        if "last_day" not in cols(con, "etf_day_subs"):
            con.execute("ALTER TABLE etf_day_subs ADD COLUMN last_day INTEGER NOT NULL DEFAULT 0")
            con.execute("UPDATE etf_day_subs SET last_day=(SELECT COALESCE(MAX(day), 0) FROM etf_day_sent)")
            con.commit()
    return con


def etfd_get(chat: str) -> dict:
    """Включён ли алерт о крупном дне у человека."""
    con = _etfd_con()
    if not con:
        return {"ok": False, "error": "db"}
    try:
        on = con.execute("SELECT 1 FROM etf_day_subs WHERE chat_id=?", (chat,)).fetchone() is not None
        return {"ok": True, "on": on}
    finally:
        con.close()


def etfd_set(chat: str, body: dict) -> dict:
    """Включить (on: true, язык сообщений — lang) или выключить алерт."""
    on = body.get("on")
    if not isinstance(on, bool):
        return {"ok": False, "error": "bad_args"}
    lang = body.get("lang")
    lang = lang if isinstance(lang, str) and lang in LANG_CODES else "en"
    con = _etfd_con()
    if not con:
        return {"ok": False, "error": "db"}
    try:
        if on:
            # Уже разосланный день новому подписчику не шлём: он его видит на экране.
            last = con.execute("SELECT COALESCE(MAX(day), 0) FROM etf_day_sent").fetchone()[0]
            con.execute("INSERT INTO etf_day_subs(chat_id, lang, at, last_day) VALUES(?,?,?,?) "
                        "ON CONFLICT(chat_id) DO UPDATE SET lang=excluded.lang, fails=0", (chat, lang, now(), last))
        else:
            con.execute("DELETE FROM etf_day_subs WHERE chat_id=?", (chat,))
        con.commit()
        return {"ok": True, "on": on}
    finally:
        con.close()


def etfd_text(lang: str, day: int, v: float, buy: list, sell: list) -> str:
    """Текст сообщения: итог дня, кто купил и кто продал больше всех,
    источник (TFTC — с адресом лицензии) и где выключить."""
    head = dgi.tr(lang, "ef_al_in" if v >= 0 else "ef_al_out", v=dgi.usd(v, lang, True), d=dgi.date_word(lang, day))
    lines = [head]
    for key, funds in (("ef_al_buy", buy), ("ef_al_sell", sell)):
        if funds:
            lines.append(dgi.tr(lang, key, f=", ".join(f"{t} {dgi.usd(x, lang, True)}" for t, x in funds)))
    lines.append(f"{dgi.tr(lang, 'dg_etf_by')} {dgi.TFTC_BY_POST}")
    # Имя экрана — из словаря того же языка: совпадёт с тем, что человек видит в меню.
    lines.append(dgi.tr(lang, "ef_al_stop", s=dgi.tr(lang, "ef_title")))
    return "\n\n".join(lines)


def etfd_send(chat: str, text: str) -> bool | None:
    """Одно сообщение алерта. True — дошло; False — человека нет (Telegram
    ответил 403: бот заблокирован, аккаунт удалён — или «chat not found»);
    None — сбой по пути (сеть, лимит, ошибка Telegram): человек ни при чём."""
    if not BOT_TOKEN:
        return None
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
        data=json.dumps({"chat_id": chat, "text": text, "disable_web_page_preview": True}).encode(),
        headers={"Content-Type": "application/json"})
    for attempt in range(2):
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                out = json.loads(r.read().decode())
            return True if isinstance(out, dict) and out.get("ok") else None
        except urllib.error.HTTPError as e:
            try:
                err = json.loads(e.read().decode())
            except (ValueError, OSError):
                err = {}
            err = err if isinstance(err, dict) else {}
            desc = str(err.get("description") or "")[:200]
            sys.stderr.write(f"[api] etf day alert {e.code}: {desc}\n")
            if e.code == 403 or (e.code == 400 and "chat not found" in desc.lower()):
                return False
            par = err.get("parameters")
            wait = par.get("retry_after") if isinstance(par, dict) else None
            if e.code == 429 and attempt == 0 and isinstance(wait, int) and 0 < wait <= 30:
                time.sleep(wait)
                continue
            return None
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
            sys.stderr.write(f"[api] etf day alert: {e}\n")
            return None
    return None


def etfd_day() -> tuple | None:
    """Последний день набора, если он свежий и фонды в нём двигались: (начало
    суток, поток $, до трёх купивших больше всех, до трёх продавших больше
    всех [(тикер, $)]); иначе None."""
    e = ((etf_data() or {}).get("coins") or {}).get("btc") or {}
    days, funds = e.get("days") or [], e.get("funds") or []
    if not days:
        return None
    d = days[-1]
    ts, v = int(d[0]), float(d[1] or 0) * 1000
    if now() - ts > ETFD_FRESH:
        return None
    per = [(funds[i]["t"], x * 1000) for i, x in enumerate(d[4] or []) if i < len(funds) and x]
    buy = sorted((p for p in per if p[1] > 0), key=lambda p: -p[1])[:3]
    sell = sorted((p for p in per if p[1] < 0), key=lambda p: p[1])[:3]
    # Ни итога, ни движения ни у одного фонда — сказать нечего.
    if not v and not buy and not sell:
        return None
    return ts, v, buy, sell


class _Pace:
    """Не чаще rate раз в секунду на все потоки вместе."""

    def __init__(self, rate: float):
        self.gap = 1.0 / rate
        self.next = 0.0
        self.lock = threading.Lock()

    def wait(self) -> None:
        with self.lock:
            t = time.monotonic()
            at = max(t, self.next)
            self.next = at + self.gap
        if at > t:
            time.sleep(at - t)


def etfd_check() -> int:
    """Один проход: свежий день, о котором ещё не писали, — разослать.
    Вернёт, сколько сообщений дошло."""
    got = etfd_day()
    if not got:
        return 0
    ts, v, buy, sell = got
    con = _etfd_con()
    if not con:
        return 0
    try:
        # Цифры дня (итог и крупнейшие фонды) с прошлого прохода изменились —
        # день ещё дописывается: запомнить и ждать, пока не устоится.
        k = json.dumps([round(v), buy, sell])
        seen = con.execute("SELECT k, since FROM etf_day_seen WHERE day=?", (ts,)).fetchone()
        if not seen or seen[0] != k:
            con.execute("INSERT OR REPLACE INTO etf_day_seen(day, k, since) VALUES(?,?,?)", (ts, k, now()))
            con.execute("DELETE FROM etf_day_seen WHERE day<?", (ts - ETFD_FRESH,))
            con.commit()
            return 0
        if now() - seen[1] < ETFD_STABLE:
            return 0
        # День стал рассылаемым: с этой минуты включившие алерт его не получат.
        con.execute("INSERT OR IGNORE INTO etf_day_sent(day, v, at) VALUES(?,?,?)", (ts, v, now()))
        con.execute("DELETE FROM etf_day_sent WHERE day<?", (ts - ETFD_KEEP,))
        con.commit()
        with ThreadPoolExecutor(max_workers=ETFD_WORKERS, thread_name_prefix="etfd") as pool:
            return _etfd_deliver(con, pool, ts, lambda lang: etfd_text(lang, ts, v, buy, sell))
    finally:
        con.close()


def _etfd_deliver(con: sqlite3.Connection, pool: ThreadPoolExecutor, ts: int, make) -> int:
    """Разослать день ts всем, кто его ещё не получил. Подписчики — пачками
    по ETFD_BATCH с места, где остановились (без Премиума остаются с прежним
    last_day, и без этого места пачка читалась бы снова и снова)."""
    pace = _Pace(ETFD_RATE)
    texts: dict[str, str] = {}

    def one(chat: str, lang: str) -> bool | None:
        pace.wait()
        return etfd_send(chat, texts[lang])

    sent = down = 0
    step = 1
    at, last = -1, ""
    while down < 3:
        rows = con.execute(
            "SELECT chat_id, lang, at FROM etf_day_subs WHERE last_day<? AND (at, chat_id)>(?, ?) "
            "ORDER BY at, chat_id LIMIT ?", (ts, at, last, ETFD_BATCH)).fetchall()
        if not rows:
            break
        at, last = rows[-1][2], rows[-1][0]
        prem = premium_of(con, [r[0] for r in rows])
        todo = [(chat, lang) for chat, lang, _ in rows if chat in prem]
        i = 0
        while i < len(todo) and down < 3:
            part = todo[i:i + step]
            i += len(part)
            for _, lang in part:
                if lang not in texts:
                    texts[lang] = make(lang)
            outs = list(pool.map(one, *zip(*part, strict=True)))
            bad = False
            for (chat, _), ok in zip(part, outs, strict=True):
                if ok is None:
                    down += 1
                    bad = True
                    continue
                down = 0
                if ok:
                    sent += 1
                    con.execute("UPDATE etf_day_subs SET last_day=?, fails=0 WHERE chat_id=?", (ts, chat))
                    con.execute("UPDATE etf_day_sent SET n=n+1 WHERE day=?", (ts,))
                else:
                    con.execute("UPDATE etf_day_subs SET last_day=?, fails=fails+1 WHERE chat_id=?", (ts, chat))
                    con.execute("DELETE FROM etf_day_subs WHERE chat_id=? AND fails>=?", (chat, ETFD_FAILS))
            con.commit()
            step = 1 if bad else min(step * 2, ETFD_WORKERS)
    return sent


def etfd_loop() -> None:
    time.sleep(60)
    while True:
        try:
            n = etfd_check()
            if n:
                sys.stderr.write(f"[api] итоги дня ETF: отправлено {n}\n")
        except Exception as e:  # noqa: BLE001
            sys.stderr.write(f"[api] etf day alert: {e}\n")
        time.sleep(ETFD_EVERY)


# --- Рисунки и настройки графика на сервере --------------------------------
# Нарисовал на телефоне — видно в Telegram на компьютере. Рисунки — по монете
# одной записью (тело запроса до 16 КБ, nginx и щит режут больше), настройки
# (индикаторы, таймфрейм, вид) — одной записью на человека. Кто новее — тот
# и прав: у каждой записи своё время.
CHART_STATE_SCHEMA = """
CREATE TABLE IF NOT EXISTS chart_draw (
    chat_id TEXT NOT NULL,
    sym TEXT NOT NULL,
    body TEXT NOT NULL,
    at INTEGER NOT NULL,
    PRIMARY KEY (chat_id, sym)
);
CREATE TABLE IF NOT EXISTS chart_prefs (
    chat_id TEXT PRIMARY KEY,
    body TEXT NOT NULL,
    at INTEGER NOT NULL
);
"""
CHART_DRAW_SYMS = 300
CHART_BODY_MAX = 15 * 1024


def _chart_con():
    con = open_db(DB, write=True)
    if con:
        con.executescript(CHART_STATE_SCHEMA)
    return con


def chart_state_get(chat: str, sym: str) -> dict:
    sym = _pxa_sym(sym) if sym else ""
    con = _chart_con()
    if not con:
        return {"ok": False, "error": "db"}
    try:
        out: dict = {"ok": True}
        if sym:
            r = con.execute("SELECT body, at FROM chart_draw WHERE chat_id=? AND sym=?", (chat, sym)).fetchone()
            out["draw"] = {"list": json.loads(r[0]), "at": r[1]} if r else None
        r = con.execute("SELECT body, at FROM chart_prefs WHERE chat_id=?", (chat,)).fetchone()
        out["prefs"] = {"v": json.loads(r[0]), "at": r[1]} if r else None
        return out
    except ValueError:
        return {"ok": False, "error": "bad_state"}
    finally:
        con.close()


def chart_state_put(chat: str, body: dict) -> dict:
    """Сохранить рисунки одной монеты ({sym, list, at}) или настройки ({prefs, at})."""
    try:
        at = int(body.get("at") or 0)
    except (TypeError, ValueError):
        at = 0
    at = min(at, now() * 1000 + 60_000) or now() * 1000
    con = _chart_con()
    if not con:
        return {"ok": False, "error": "db"}
    try:
        if "prefs" in body:
            raw = json.dumps(body.get("prefs"), separators=(",", ":"))
            if len(raw) > CHART_BODY_MAX or not isinstance(body.get("prefs"), dict):
                return {"ok": False, "error": "too_large"}
            con.execute("INSERT INTO chart_prefs(chat_id, body, at) VALUES(?,?,?) "
                        "ON CONFLICT(chat_id) DO UPDATE SET body=excluded.body, at=excluded.at WHERE excluded.at >= chart_prefs.at",
                        (chat, raw, at))
            con.commit()
            return {"ok": True}
        sym = _pxa_sym(body.get("sym"))
        lst = body.get("list")
        if not sym or not isinstance(lst, list):
            return {"ok": False, "error": "bad_args"}
        raw = json.dumps(lst, separators=(",", ":"))
        if len(raw) > CHART_BODY_MAX:
            return {"ok": False, "error": "too_large"}
        if not lst:
            con.execute("DELETE FROM chart_draw WHERE chat_id=? AND sym=?", (chat, sym))
        else:
            n = con.execute("SELECT COUNT(*) FROM chart_draw WHERE chat_id=?", (chat,)).fetchone()[0]
            known = con.execute("SELECT 1 FROM chart_draw WHERE chat_id=? AND sym=?", (chat, sym)).fetchone()
            if n >= CHART_DRAW_SYMS and not known:
                return {"ok": False, "error": "limit"}
            con.execute("INSERT INTO chart_draw(chat_id, sym, body, at) VALUES(?,?,?,?) "
                        "ON CONFLICT(chat_id, sym) DO UPDATE SET body=excluded.body, at=excluded.at WHERE excluded.at >= chart_draw.at",
                        (chat, sym, raw, at))
        con.commit()
        return {"ok": True}
    finally:
        con.close()


# Старые таблицы — стереть один раз при запуске (пустые проходы ничего не
# стоят): алертов по биткоин-ETF больше нет. Таблицы слежки за фондами по
# цепочке в btc.db снимает сам бот (btc_etf.cpp, etfOpen): метки кошельков
# фондов — только список фонда и /import, сверки с потоками больше нет.
OLD_TABLES = ((lambda: DB, ("etf_alert_subs", "etf_alert_sent", "etf_alert_state")),)


def old_tables_drop() -> None:
    for path, names in OLD_TABLES:
        con = open_db(path(), write=True)
        if not con:
            continue
        try:
            for name in names:
                con.execute(f"DROP TABLE IF EXISTS {name}")
            con.commit()
        except sqlite3.Error as e:
            sys.stderr.write(f"[api] старые таблицы: {e}\n")
        finally:
            con.close()


def pxa_loop() -> None:
    time.sleep(20)
    while True:
        try:
            n = pxa_check()
            if n:
                sys.stderr.write(f"[api] алерты по цене: отправлено {n}\n")
        except Exception as e:  # noqa: BLE001
            sys.stderr.write(f"[api] px alerts: {e}\n")
        time.sleep(PXA_EVERY)


# --- Опционы -------------------------------------------------------------
# Открытый интерес по страйкам и датам, Max Pain, Put/Call, волатильность по
# датам и перекос, DVOL и крупные сделки — по четырнадцати монетам с восьми бирж.
#
# Каждая биржа отдаёт свои опционы в своей записи, а сервер приводит их к
# одной строке: (дата, страйк, C|P, интерес в монетах, объём за сутки в
# монетах, IV в %, форвард). У всех интерес — в монетах базового актива.
#   Deribit — BTC и ETH в монете (инверсные), а в USDC ещё SOL, XRP, HYPE,
#             AVAX, TRX и те же BTC/ETH; сделки, перекос и DVOL — тоже отсюда;
#   Bullish — BTC; интерес отдаёт только по одному опциону за запрос, их
#             около полутора тысяч, поэтому снимок собирается в фоне раз в
#             пятнадцать минут;
#   OKX — BTC, ETH, SOL, золото; Bybit и Binance — всё, что у них есть (с этой
#   машины закрыты по стране — get_json идёт через ретранслятор); Gate —
#   десяток монет; Delta Exchange и Delta Exchange India — BTC, ETH, золото.
# Нет: Derive (общий список тикеров пуст, а в тикере опциона — лимиты, а не
# позиции), CoinCall (интерес только с ключом), Thalex (полмиллиона долларов
# на 436 запросов) и Aevo (интерес только суммой, без страйков).
OPT_SYMS = ("BTC", "ETH", "SOL", "XRP", "HYPE", "BNB", "DOGE", "AVAX", "TRX", "SUI", "ADA", "LTC", "XAUT", "MNT")
# Как монету зовут на бирже, если не так, как у нас: золото у OKX — XAU.
OPT_ALIAS = {"OKX": {"XAUT": "XAU"}}
OPT_TTL = 180.0
# Крупная сделка: от миллиона долларов номинала по BTC, полумиллиона по ETH,
# ста тысяч по остальным — у них и рынок меньше.
OPT_BIG = {"BTC": 1_000_000.0, "ETH": 500_000.0}
OPT_BIG_OTHER = 100_000.0
OPT_BIG_KEEP = 40
# Лента сделок Deribit отдаётся по тысяче; за сутки по BTC — около трёх тысяч.
OPT_TRADE_PAGES = 8
_OPT: dict = disk_cache({}, "opt")
# Общие выгрузки (весь USDC Deribit, все тикеры Binance, все опционы Delta):
# одна на все монеты, живёт минуту.
_OPT_SHARED: dict = {}
_OPT_MON = {m: i + 1 for i, m in enumerate(("JAN", "FEB", "MAR", "APR", "MAY", "JUN",
                                            "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"))}


def _opt_name(name: str):
    """Имя опциона → (дата экспирации, страйк, C|P).

    Deribit и Bybit: BTC-12OCT26-84500-C (у Deribit в USDC — SOL_USDC-…,
    у Bybit бывает хвост -USDT), OKX: BTC-USD-261012-84500-C,
    Binance: BTC-261012-84500-C, Gate: BTC_USDT-20261012-84500-C.
    Страйк в записи Deribit бывает с «d» вместо точки: XRP_USDC-…-1d4-C."""
    parts = (name or "").upper().split("-")
    for i, p in enumerate(parts[:-2]):
        m = re.fullmatch(r"(\d{1,2})([A-Z]{3})(\d{2})", p)
        if m and m.group(2) in _OPT_MON:
            y, mo, d = 2000 + int(m.group(3)), _OPT_MON[m.group(2)], int(m.group(1))
        elif re.fullmatch(r"\d{6}", p):
            y, mo, d = 2000 + int(p[:2]), int(p[2:4]), int(p[4:])
        elif re.fullmatch(r"20\d{6}", p):
            y, mo, d = int(p[:4]), int(p[4:6]), int(p[6:])
        else:
            continue
        cp = parts[i + 2]
        if cp not in ("C", "P"):
            return None
        k = _fnum(parts[i + 1].replace("D", "."))
        if k <= 0 or not (1 <= mo <= 12 and 1 <= d <= 31):
            return None
        return f"{y:04d}-{mo:02d}-{d:02d}", k, cp
    return None


def _opt_base(name: str) -> str:
    return (name or "").upper().split("-")[0].split("_")[0]


def _opt_shared(key: str, build):
    return cached_small(_OPT_SHARED, key, 60.0, build)


def _opt_rows(names_rows, sym: str) -> list:
    """(имя, интерес, объём, IV, форвард) → строки одной записи, только монета sym."""
    out = []
    for name, oi, vol, iv, fwd in names_rows:
        if _opt_base(name) != sym:
            continue
        nm = _opt_name(name)
        if nm:
            out.append((nm[0], nm[1], nm[2], oi, vol, iv, fwd))
    return out


def _opt_deribit(sym: str) -> list:
    """Инверсные (BTC, ETH) и линейные в USDC — одной биржей."""
    rows = []
    if sym in ("BTC", "ETH"):
        rows += (get_json(f"https://www.deribit.com/api/v2/public/get_book_summary_by_currency?currency={sym}&kind=option", 15) or {}).get("result") or []
    rows += _opt_shared("deribit-usdc", lambda: (get_json(
        "https://www.deribit.com/api/v2/public/get_book_summary_by_currency?currency=USDC&kind=option", 20) or {}).get("result") or [])
    return _opt_rows(((r.get("instrument_name"), _fnum(r.get("open_interest")), _fnum(r.get("volume")),
                       _fnum(r.get("mark_iv")), _fnum(r.get("underlying_price"))) for r in rows), sym)


def _opt_okx(sym: str) -> list:
    fams = _opt_shared("okx-fams", lambda: [f for x in ((get_json(
        "https://www.okx.com/api/v5/public/underlying?instType=OPTION", 10) or {}).get("data") or []) for f in x])
    own = OPT_ALIAS["OKX"].get(sym, sym)
    fam = f"{own}-USD"
    if fam not in fams:
        return []
    # По uly, а не instFamily: у SOL семейство называется SOL-USD_UM, и
    # запрос по instFamily=SOL-USD отвечал ошибкой.
    oi = (get_json(f"https://www.okx.com/api/v5/public/open-interest?instType=OPTION&uly={fam}", 15) or {}).get("data") or []
    tk = (get_json(f"https://www.okx.com/api/v5/market/tickers?instType=OPTION&uly={fam}", 15) or {}).get("data") or []
    vol = {r.get("instId"): _fnum(r.get("volCcy24h")) for r in tk}
    return _opt_rows(((r.get("instId"), _fnum(r.get("oiCcy")), vol.get(r.get("instId"), 0.0), 0.0, 0.0) for r in oi), own)


def _opt_bybit(sym: str) -> list:
    rows = ((get_json(f"https://api.bybit.com/v5/market/tickers?category=option&baseCoin={sym}", 15) or {}).get("result") or {}).get("list") or []
    return _opt_rows(((r.get("symbol"), _fnum(r.get("openInterest")), _fnum(r.get("volume24h")),
                       _fnum(r.get("markIv")) * 100, _fnum(r.get("underlyingPrice"))) for r in rows), sym)


def _opt_binance(sym: str) -> list:
    tk = _opt_shared("binance-ticker", lambda: get_json("https://eapi.binance.com/eapi/v1/ticker", 15))
    if not isinstance(tk, list):
        return []
    vol = {r.get("symbol"): _fnum(r.get("volume")) for r in tk if _opt_base(r.get("symbol")) == sym}
    out = []
    for e in sorted({s.split("-")[1] for s in vol if len(s.split("-")) == 4}):
        rows = get_json(f"https://eapi.binance.com/eapi/v1/openInterest?underlyingAsset={sym}&expiration={e}", 15)
        out += [(r.get("symbol"), _fnum(r.get("sumOpenInterest")), vol.get(r.get("symbol"), 0.0), 0.0, 0.0)
                for r in (rows if isinstance(rows, list) else [])]
    return _opt_rows(out, sym)


def _opt_gate(sym: str) -> list:
    """Интерес у Gate — в контрактах, контракт — multiplier монеты."""
    unds = _opt_shared("gate-unds", lambda: [u.get("name") for u in (get_json(
        "https://api.gateio.ws/api/v4/options/underlyings", 10) or []) if isinstance(u, dict)])
    und = f"{sym}_USDT"
    if und not in unds:
        return []
    rows = get_json(f"https://api.gateio.ws/api/v4/options/contracts?underlying={und}", 15)
    return _opt_rows(((r.get("name"), _fnum(r.get("position_size")) * _fnum(r.get("multiplier")), 0.0, 0.0,
                       _fnum(r.get("underlying_price"))) for r in (rows if isinstance(rows, list) else [])), sym)


def _opt_delta(sym: str, host: str = "api.delta.exchange") -> list:
    """Delta Exchange пишет иначе: P-ETH-2500-111026 (тип, монета, страйк, ДДММГГ).
    У индийской Delta — та же запись на своём адресе."""
    rows = _opt_shared(host, lambda: (get_json(
        f"https://{host}/v2/tickers?contract_types=call_options,put_options", 20) or {}).get("result") or [])
    out = []
    for r in rows:
        p = str(r.get("symbol") or "").upper().split("-")
        if len(p) != 4 or p[1] != sym or p[0] not in ("C", "P") or not re.fullmatch(r"\d{6}", p[3]):
            continue
        d = f"20{p[3][4:]}-{p[3][2:4]}-{p[3][:2]}"
        cv = _fnum(r.get("contract_value"))
        iv = _fnum((r.get("quotes") or {}).get("mark_iv")) * 100
        out.append((d, _fnum(p[2]), p[0], _fnum(r.get("oi")), _fnum(r.get("volume")) * cv, iv, _fnum(r.get("spot_price"))))
    return out


def _opt_delta_in(sym: str) -> list:
    return _opt_delta(sym, "api.india.delta.exchange")


# Снимок Bullish: строки (имя, интерес, объём, IV, 0) и время сборки.
OPT_BULLISH_EVERY = 900.0
_opt_bullish_snap: dict = {"at": 0.0, "rows": [], "busy": False}


def _opt_bullish_pass() -> None:
    """Полный проход по опционам Bullish: список рынков и тикер каждого.
    Десять потоков, около минуты на проход."""
    try:
        ms = get_json("https://api.exchange.bullish.com/trading-api/v1/markets", 20)
        ms = [m for m in (ms if isinstance(ms, list) else []) if m.get("marketType") == "OPTION"]

        def tick(m):
            r = get_json(f"https://api.exchange.bullish.com/trading-api/v1/markets/{m.get('symbol')}/tick", 15) or {}
            return (m.get("symbol"), _fnum(r.get("openInterest")), _fnum(r.get("baseVolume")),
                    _fnum(r.get("impliedVolatility")) * 100, 0.0)

        with ThreadPoolExecutor(max_workers=10) as pool:
            rows = list(pool.map(tick, ms))
        if rows:
            _opt_bullish_snap["rows"] = rows
            _opt_bullish_snap["at"] = time.monotonic()
    except Exception as e:  # noqa: BLE001
        print(f"options bullish: {e}", file=sys.stderr)
    finally:
        _opt_bullish_snap["busy"] = False


def _opt_bullish(sym: str) -> list:
    """Из последнего снимка; устарел — следующий собирается в фоне, а до
    первого снимка Bullish в сумме просто нет."""
    snap = _opt_bullish_snap
    if time.monotonic() - snap["at"] > OPT_BULLISH_EVERY and not snap["busy"]:
        snap["busy"] = True
        threading.Thread(target=_opt_bullish_pass, daemon=True, name="opt-bullish").start()
    return _opt_rows(snap["rows"], sym)


OPT_SOURCES = (("Deribit", _opt_deribit), ("Bullish", _opt_bullish), ("OKX", _opt_okx), ("Bybit", _opt_bybit),
               ("Binance", _opt_binance), ("Gate", _opt_gate), ("Delta", _opt_delta), ("Delta India", _opt_delta_in))


def _opt_maxpain(strikes: dict) -> float:
    """Цена экспирации, при которой покупатели опционов получают меньше всего:
    по каждому страйку-кандидату — выплата всем коллам ниже и путам выше."""
    best, at = None, 0.0
    for x in sorted(strikes):
        pay = sum(c * (x - k) for k, (c, _p) in strikes.items() if k < x) \
            + sum(p * (k - x) for k, (_c, p) in strikes.items() if k > x)
        if best is None or pay < best:
            best, at = pay, x
    return at


def _opt_smile(rows: list) -> dict:
    """Дата → (волатильность на деньгах, перекос).

    На деньгах — среднее колла и пута на страйке, ближайшем к форварду.
    Перекос — как «риск-реверсал 25 дельты», только наоборот по знаку:
    волатильность пута минус колла на страйках, удалённых от форварда на
    0,674·σ·√T (там у опциона дельта около 25). Плюс — защита от падения
    дороже ставок на рост (рынок боится), минус — наоборот. Фиксированные
    ±10% не годились: у опциона на день это крайние крылья, у годового —
    почти деньги, и перекос дат не сравнивался между собой."""
    by: dict = {}
    for d, k, cp, _oi, _vol, iv, fwd in rows:
        if iv <= 0 or fwd <= 0:
            continue
        e = by.setdefault(d, {"f": fwd, "C": {}, "P": {}})
        e[cp][k] = iv

    def near(side: dict, x: float):
        return side[min(side, key=lambda k: abs(k - x))] if side else 0.0

    out = {}
    for d, e in by.items():
        f = e["f"]
        if not e["C"] or not e["P"]:
            continue
        k = min(set(e["C"]) | set(e["P"]), key=lambda k: abs(k - f))
        atm = [v for v in (e["C"].get(k), e["P"].get(k)) if v]
        if not atm:
            continue
        sig = sum(atm) / len(atm)
        days = max(0.5, (calendar.timegm(time.strptime(d, "%Y-%m-%d")) + 8 * 3600 - time.time()) / 86400)
        w = math.exp(0.674 * sig / 100 * math.sqrt(days / 365))
        out[d] = (round(sig, 1), round(near(e["P"], f / w) - near(e["C"], f * w), 1))
    return out


def _opt_dvol(sym: str) -> dict | None:
    if sym not in ("BTC", "ETH"):
        return None
    end = int(time.time() * 1000)
    rows = ((get_json(f"https://www.deribit.com/api/v2/public/get_volatility_index_data?currency={sym}"
                      f"&start_timestamp={end - 7 * 86400_000}&end_timestamp={end}&resolution=3600", 15) or {})
            .get("result") or {}).get("data") or []
    path = [round(_fnum(r[4]), 2) for r in sorted(rows) if len(r) >= 5 and _fnum(r[4]) > 0]
    if not path:
        return None
    ago = path[-25] if len(path) >= 25 else path[0]
    return {"v": path[-1], "chg": round(path[-1] - ago, 2), "path": path[-168:]}


def _opt_tape(cur: str) -> list:
    """Лента опционов Deribit за сутки по валюте расчёта (BTC, ETH или USDC)."""
    end = int(time.time() * 1000)
    start = end - 86400_000
    out = []
    for _ in range(OPT_TRADE_PAGES):
        res = (get_json(f"https://www.deribit.com/api/v2/public/get_last_trades_by_currency_and_time?currency={cur}"
                        f"&kind=option&start_timestamp={start}&end_timestamp={end}&count=1000&sorting=desc", 15) or {}).get("result") or {}
        trades = res.get("trades") or []
        out += trades
        if not res.get("has_more") or not trades:
            break
        end = int(trades[-1].get("timestamp") or start) - 1
        if end <= start:
            break
    return out


def _opt_trades(sym: str) -> tuple[list, dict]:
    """Крупные сделки и куда льются деньги (номинал по стороне агрессора:
    коллы/путы × купили/продали). BTC и ETH — инверсная лента и USDC,
    остальные — USDC."""
    tape = [t for t in _opt_shared("deribit-usdc-tape", lambda: _opt_tape("USDC"))
            if _opt_base(t.get("instrument_name")) == sym]
    if sym in ("BTC", "ETH"):
        tape += _opt_tape(sym)
    if not tape:
        return [], {}
    flow = {"cb": 0.0, "cs": 0.0, "pb": 0.0, "ps": 0.0}
    big, first = [], time.time() * 1000
    lim = OPT_BIG.get(sym, OPT_BIG_OTHER)
    for t in tape:
        nm = _opt_name(t.get("instrument_name"))
        ix = _fnum(t.get("index_price"))
        amt = _fnum(t.get("amount"))
        if not nm or ix <= 0 or amt <= 0:
            continue
        n = amt * ix
        buy = t.get("direction") == "buy"
        flow[("c" if nm[2] == "C" else "p") + ("b" if buy else "s")] += n
        first = min(first, int(t.get("timestamp") or first))
        if n >= lim:
            # Цена опциона у инверсных — в монете, у USDC — уже в долларах.
            pr = _fnum(t.get("price")) * amt * (1.0 if "_USDC" in str(t.get("instrument_name")) else ix)
            big.append({"t": int(t.get("timestamp") or 0) // 1000, "e": nm[0], "k": nm[1], "cp": nm[2],
                        "s": "b" if buy else "s", "a": round(amt, 4), "n": round(n), "pr": round(pr),
                        "iv": round(_fnum(t.get("iv")), 1), "blk": str(t.get("block_trade_id") or "")})
    big = sorted(sorted(big, key=lambda b: -b["n"])[:OPT_BIG_KEEP], key=lambda b: (-b["t"], b["blk"], b["k"]))
    flow = {k: round(v) for k, v in flow.items()}
    flow["h"] = round(max(1.0, (time.time() * 1000 - first) / 3600_000), 1)
    return big, flow


def _opt_index(sym: str) -> float:
    """Цена индекса: Deribit для BTC/ETH, иначе индекс OKX."""
    if sym in ("BTC", "ETH"):
        v = _fnum(((get_json(f"https://www.deribit.com/api/v2/public/get_index_price?index_name={sym.lower()}_usd", 10) or {})
                   .get("result") or {}).get("index_price"))
        if v > 0:
            return v
    for inst in (f"{sym}-USDT", f"{sym}-USD"):
        rows = (get_json(f"https://www.okx.com/api/v5/market/index-tickers?instId={inst}", 10) or {}).get("data") or []
        v = _fnum((rows[0] if rows else {}).get("idxPx"))
        if v > 0:
            return v
    return 0.0


def _opt_build(sym: str) -> dict:
    with ThreadPoolExecutor(max_workers=11) as pool:
        futs = {name: pool.submit(fn, sym) for name, fn in OPT_SOURCES}
        f_ix = pool.submit(_opt_index, sym)
        f_dv = pool.submit(_opt_dvol, sym)
        f_tr = pool.submit(_opt_trades, sym)
        got = {}
        for name, f in futs.items():
            try:
                got[name] = f.result() or []
            except Exception as e:  # noqa: BLE001 — одна биржа не валит остальные
                print(f"options {sym} {name}: {e}", file=sys.stderr)
                got[name] = []
        try:
            px = f_ix.result()
        except Exception:  # noqa: BLE001
            px = 0.0
        try:
            dvol = f_dv.result()
        except Exception:  # noqa: BLE001
            dvol = None
        try:
            big, flow = f_tr.result()
        except Exception:  # noqa: BLE001
            big, flow = [], {}
    # Сегодняшняя дата живёт до 12:00 UTC: в 08:00 рассчитываются Deribit,
    # OKX, Bybit, Binance, Bullish и Gate (их опционы к этому часу сами
    # исчезают из выгрузок), а Delta — в 12:00. Дальше сегодняшнее — истёкшее.
    now = time.gmtime()
    today = time.strftime("%Y-%m-%d", now)
    live_from = today if now.tm_hour < 12 else time.strftime("%Y-%m-%d", time.gmtime(time.time() + 86400))
    if px <= 0:
        # Индекса нет — берём форвард ближайшей даты у любой биржи, что его дала.
        fw = sorted((d, fwd) for rows in got.values() for d, _k, _cp, _oi, _v, _iv, fwd in rows if fwd > 0 and d >= live_from)
        px = fw[0][1] if fw else 0.0
    if px <= 0:
        return {"ok": False, "error": "no_data"}
    exp: dict = {}
    ex_oi: dict = {}
    for name, rows in got.items():
        for d, k, cp, oi, vol, _iv, _fwd in rows:
            if d < live_from or (oi <= 0 and vol <= 0):
                continue
            e = exp.setdefault(d, {"k": {}, "v": [0.0, 0.0]})
            s = e["k"].setdefault(k, [0.0, 0.0])
            j = 0 if cp == "C" else 1
            s[j] += oi
            e["v"][j] += vol
            ex_oi[name] = ex_oi.get(name, 0.0) + oi
    if not exp:
        return {"ok": False, "error": "no_data"}
    # Волатильность — с той биржи, где её больше всего: Deribit, потом Bybit,
    # Delta, Gate. У Bullish форварда нет — без него «на деньгах» не найти. Дата, которой у первой нет, берётся у следующей.
    smile: dict = {}
    for name in ("Deribit", "Bybit", "Delta India", "Delta", "Gate"):
        for d, v in _opt_smile(got.get(name) or []).items():
            smile.setdefault(d, v)
    out = []
    for d in sorted(exp):
        e = exp[d]
        ks = {k: (c, p) for k, (c, p) in e["k"].items() if c > 0 or p > 0}
        if not ks:
            continue
        c = sum(v[0] for v in ks.values())
        p = sum(v[1] for v in ks.values())
        ts = calendar.timegm(time.strptime(d, "%Y-%m-%d")) + 8 * 3600
        iv, sk = smile.get(d, (0.0, 0.0))
        out.append({"d": d, "ts": ts, "c": round(c, 4), "p": round(p, 4),
                    "vc": round(e["v"][0], 4), "vp": round(e["v"][1], 4), "mp": _opt_maxpain(ks),
                    "iv": iv, "sk": sk,
                    "k": [[k, round(cv, 4), round(pv, 4)] for k, (cv, pv) in sorted(ks.items())]})
    if not out:
        return {"ok": False, "error": "no_data"}
    hist = _opt_hist_put(sym, sum(e["c"] for e in out) * px, sum(e["p"] for e in out) * px)
    return {"ok": True, "sym": sym, "at": int(time.time()), "px": round(px, 6), "exp": out, "hist": hist,
            "ex": sorted(([n, round(v * px)] for n, v in ex_oi.items() if v > 0), key=lambda x: -x[1]),
            "dvol": dvol, "big": big, "flow": flow, "bigMin": OPT_BIG.get(sym, OPT_BIG_OTHER),
            "tape": bool(flow)}


def _opt_hist_put(sym: str, c_usd: float, p_usd: float) -> list:
    """Почасовой снимок интереса опционов монеты и история за неделю:
    [[час, коллы $, путы $]]. Хранится два месяца."""
    t = now() // 3600 * 3600
    try:
        con = _liq_oi_con()
        try:
            con.execute("CREATE TABLE IF NOT EXISTS opt_snap (coin TEXT NOT NULL, t INTEGER NOT NULL, "
                        "c REAL NOT NULL, p REAL NOT NULL, PRIMARY KEY (coin, t)) WITHOUT ROWID")
            con.execute("INSERT OR REPLACE INTO opt_snap VALUES (?,?,?,?)", (sym, t, c_usd, p_usd))
            con.execute("DELETE FROM opt_snap WHERE t < ?", (t - 60 * 86400,))
            con.commit()
            rows = con.execute("SELECT t, c, p FROM opt_snap WHERE coin=? AND t >= ? ORDER BY t",
                               (sym, t - 7 * 86400)).fetchall()
        finally:
            con.close()
    except sqlite3.Error as e:
        print(f"options hist: {e}", file=sys.stderr)
        return []
    return [[a, round(b), round(c)] for a, b, c in rows]


def options_coins() -> list:
    """Монеты экрана с их интересом в долларах — из уже собранного; ещё не
    собранные идут в конце с нулём, пока их не прогреет liq_warm_refresher."""
    with _small_lock:
        known = {s: v[1] for s, v in _OPT.items() if isinstance(v, tuple) and isinstance(v[1], dict) and v[1].get("ok")}
    rows = []
    for s in OPT_SYMS:
        r = known.get(s)
        if not r:
            rows.append([s, 0, 0, 0.0, 0.0])
            continue
        c = sum(e["c"] for e in r["exp"])
        p = sum(e["p"] for e in r["exp"])
        # Волатильность месячной даты — та, что ближе всего к тридцати дням.
        ivs = [e for e in r["exp"] if e.get("iv")]
        m = min(ivs, key=lambda e: abs(e["ts"] - time.time() - 30 * 86400)) if ivs else None
        rows.append([s, round((c + p) * r["px"]), len(r["ex"]), round(p / c, 2) if c > 0 else 0.0,
                     m["iv"] if m else 0.0])
    return sorted(rows, key=lambda x: (-x[1], OPT_SYMS.index(x[0])))


def options_data(sym: str) -> dict:
    sym = (sym or "BTC").upper()
    if sym not in OPT_SYMS:
        return {"ok": False, "error": "bad_args"}
    r = cached_bg(_OPT, sym, OPT_TTL, lambda: _opt_build(sym))
    return {**r, "coins": options_coins()} if isinstance(r, dict) else r


# --- Календарь событий ----------------------------------------------------
# Всё, что двигает рынок, одной лентой по дням:
#   macro — данные и решения центробанков всех крупных экономик из открытого
#           недельного календаря ForexFactory: по США — всё, включая мелкое
#           и выходные бирж, по остальным — важное и среднее (ставки ЕЦБ,
#           Банка Англии, Банка Японии, данные Китая, ОПЕК…). Источник
#           отдаёт только текущую неделю, поэтому увиденное копится в
#           liq_oi.db, и прошедшие дни остаются с прогнозом и прошлым;
#   fomc  — решения ФРС по расписанию на год вперёд (2026 — утверждено,
#           2027 — предварительно, без двух дат, где источники расходятся);
#   earn  — отчёты компаний, за которыми ходит крипта: Coinbase,
#           MicroStrategy, майнеры, Nvidia, большая техника (Nasdaq);
#   list  — листинги и делистинги Binance, OKX и Bybit — новости, которые
#           двигают цену монеты сильнее всего;
#   cme   — экспирация фьючерсов CME на BTC: последняя пятница месяца;
#   opt   — экспирации опционов BTC и ETH: номинал, Max Pain, Put/Call;
#   unl   — разлоки токенов из календаря разлоков, от $10M.
# Прошедшая неделя тоже в ответе — приложение показывает её по кнопке.
CAL_TTL = 300.0
CAL_FF_EVERY = 3600.0
CAL_DAYS = 45
CAL_UNL_MIN = 10_000_000.0
CAL_OPT_MIN = {"BTC": 300_000_000.0, "ETH": 100_000_000.0}
# Решения ФРС: день и 14:00 по Нью-Йорку (18:00 UTC летом, 19:00 зимой).
# Расписание раз в сутки читается с сайта ФРС; этот список — запасной, на
# случай, если сайт не ответил.
CAL_FOMC = (
    ("2026-10-28", 18), ("2026-12-09", 19),
    ("2027-01-27", 19), ("2027-03-17", 18), ("2027-04-28", 18), ("2027-06-09", 18),
    ("2027-07-28", 18), ("2027-09-15", 18), ("2027-10-27", 18), ("2027-12-08", 19),
)
CAL_FOMC_URL = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
# Отчёты каких компаний двигают крипту. Важные — те, что держат биткоин или
# зарабатывают на нём прямо; остальные — общий риск-аппетит рынка.
CAL_EARN_HIGH = {"COIN", "MSTR", "NVDA", "HOOD", "CRCL"}
CAL_EARN = CAL_EARN_HIGH | {"MARA", "RIOT", "CLSK", "CORZ", "IREN", "HUT", "CIFR", "WULF", "GLXY", "BLSH",
                            "XYZ", "PYPL", "TSLA", "AAPL", "MSFT", "GOOGL", "AMZN", "META", "AMD", "AVGO",
                            "TSM", "BLK", "GS", "JPM", "SMLR", "BITF", "BTDR"}
CAL_EARN_EVERY = 6 * 3600.0
CAL_LIST_DAYS = 7
_CAL: dict = disk_cache({}, "cal")
_CAL_SLOW: dict = {}
_cal_ff_at = 0.0


def _cal_con() -> sqlite3.Connection:
    con = _liq_oi_con()
    # cal_ev2: с кодом страны. Первая версия (cal_ev) копила только США.
    con.execute("CREATE TABLE IF NOT EXISTS cal_ev2 (id TEXT PRIMARY KEY, t INTEGER NOT NULL, cc TEXT NOT NULL, "
                "title TEXT NOT NULL, impact TEXT NOT NULL, forecast TEXT NOT NULL, previous TEXT NOT NULL)")
    if con.execute("SELECT 1 FROM sqlite_master WHERE name='cal_ev'").fetchone():
        con.execute("INSERT OR IGNORE INTO cal_ev2 SELECT id, t, 'USD', title, impact, forecast, previous FROM cal_ev")
        con.execute("DROP TABLE cal_ev")
        con.commit()
    return con


def _cal_ts(s: str) -> int | None:
    """«2026-10-04T05:15:00-04:00» → UTC, сек."""
    try:
        t = int(calendar.timegm(time.strptime(str(s)[:19], "%Y-%m-%dT%H:%M:%S")))
    except ValueError:
        return None
    off = str(s)[19:]
    if re.fullmatch(r"[+-]\d\d:\d\d", off):
        t -= (1 if off[0] == "+" else -1) * (int(off[1:3]) * 3600 + int(off[4:6]) * 60)
    return t


def _cal_ff_pull() -> None:
    """Неделя ForexFactory → база. США — всё; остальные — важное и среднее."""
    global _cal_ff_at
    if time.monotonic() - _cal_ff_at < CAL_FF_EVERY and _cal_ff_at:
        return
    rows = get_json("https://nfs.faireconomy.media/ff_calendar_thisweek.json", 20)
    if not isinstance(rows, list) or not rows:
        # Не ответил — пробуем снова через пять минут, со следующей сборкой,
        # а не через час.
        _cal_ff_at = time.monotonic() - CAL_FF_EVERY + 300
        return
    _cal_ff_at = time.monotonic()
    put = []
    for r in rows:
        cc, imp = str(r.get("country") or ""), str(r.get("impact") or "")
        if not (cc == "USD" or imp in ("High", "Medium")):
            continue
        if imp == "Holiday" and cc != "USD":
            continue
        t = _cal_ts(r.get("date") or "")
        if t is None:
            continue
        title = str(r.get("title") or "")[:80]
        put.append((f"{cc}|{title}|{t}", t, cc[:4], title, imp, str(r.get("forecast") or "")[:20],
                    str(r.get("previous") or "")[:20]))
    if not put:
        return
    con = _cal_con()
    try:
        # Перенесённое или отменённое событие исчезает из недели — убираем его
        # и из базы: всё, что лежит в границах недели, заменяется свежим.
        week = [_cal_ts(r.get("date") or "") for r in rows]
        week = [t for t in week if t is not None]
        if week:
            con.execute("DELETE FROM cal_ev2 WHERE t BETWEEN ? AND ?", (min(week), max(week)))
        con.executemany("INSERT OR REPLACE INTO cal_ev2 VALUES (?,?,?,?,?,?,?)", put)
        con.execute("DELETE FROM cal_ev2 WHERE t < ?", (now() - 120 * 86400,))
        con.commit()
    finally:
        con.close()


def _ny_hour_utc(day: int, hour: int) -> int:
    """Час по Нью-Йорку в этот день → UTC: летнее время — со второго
    воскресенья марта до первого воскресенья ноября."""
    y = time.gmtime(day).tm_year

    def sunday(m: int, n: int) -> int:
        d = calendar.timegm((y, m, 1, 0, 0, 0))
        while time.gmtime(d).tm_wday != 6:
            d += 86400
        return d + (n - 1) * 7 * 86400

    return day + (hour + (4 if sunday(3, 2) <= day < sunday(11, 1) else 5)) * 3600


_cal_fomc: list = []
_cal_fomc_at = 0.0


def _cal_fomc_dates() -> list:
    """Даты решений ФРС с её сайта — раз в сутки; при сбое — прошлые или запасные."""
    global _cal_fomc, _cal_fomc_at
    if _cal_fomc_at and time.monotonic() - _cal_fomc_at < (86400 if _cal_fomc else 3600):
        return _cal_fomc or [(calendar.timegm(time.strptime(d, "%Y-%m-%d")) + h * 3600, d >= "2027")
                             for d, h in CAL_FOMC]
    _cal_fomc_at = time.monotonic()
    out = []
    try:
        req = urllib.request.Request(CAL_FOMC_URL, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=20) as r:
            page = r.read(2_000_000).decode("utf-8", "replace")
        for blk in re.split(r'<h4><a id="\d+">', page)[1:]:
            y = blk[:4]
            if not y.isdigit():
                continue
            # «April/May» и «30-1»: заседание через границу месяцев — решение
            # во второй день, значит, берём последний месяц и последнее число.
            for m in re.finditer(r'fomc-meeting__month[^>]*>\s*<strong>([A-Za-z/]+)</strong>.*?'
                                 r'fomc-meeting__date[^>]*>\s*(\d+)(?:-(\d+))?', blk, re.S):
                try:
                    mon = time.strptime(m.group(1).split("/")[-1][:3], "%b").tm_mon
                except ValueError:
                    continue
                day = calendar.timegm((int(y), mon, int(m.group(3) or m.group(2)), 0, 0, 0))
                out.append((_ny_hour_utc(day, 14), False))
    except Exception as e:  # noqa: BLE001
        print(f"calendar fomc: {e}", file=sys.stderr)
    if len(out) >= 8:
        _cal_fomc = sorted(set(out))
    return _cal_fomc or [(calendar.timegm(time.strptime(d, "%Y-%m-%d")) + h * 3600, d >= "2027")
                         for d, h in CAL_FOMC]


_cal_earn_days: dict = {}  # день → (когда взят, отчёты)


def _cal_earnings() -> list:
    """Отчёты компаний на полтора месяца вперёд — по дню за запрос.

    Каждый день хранится отдельно: ближайшие перечитываются раз в час (время
    отчёта и прогноз меняются ближе к дате), дальние — раз в шесть часов.
    Не ответил Nasdaq — остаётся прошлый ответ за этот день, а сам день
    спрашивается снова на следующей сборке, через пять минут.
    """
    day0 = now() // 86400 * 86400
    mono = time.monotonic()

    def due(i: int) -> bool:
        hit = _cal_earn_days.get(day0 + i * 86400)
        return not hit or mono - hit[0] > (3600 if -1 <= i <= 3 else CAL_EARN_EVERY)

    def one(i: int):
        d = time.strftime("%Y-%m-%d", time.gmtime(day0 + i * 86400))
        r = _get_json_raw(f"https://api.nasdaq.com/api/calendar/earnings?date={d}", 15,
                          {"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
        if not isinstance(r, dict) or not isinstance(r.get("data"), dict):
            return None
        out = []
        for x in r["data"].get("rows") or []:
            sym = str(x.get("symbol") or "").upper()
            if sym not in CAL_EARN:
                continue
            when = str(x.get("time") or "")
            # До открытия — 13:30 UTC (9:30 в Нью-Йорке), после закрытия —
            # 20:00 UTC; время не дано — событие дня, как разлок.
            hour = 13.5 if "pre" in when else 20 if "after" in when else None
            out.append({"k": "earn", "t": day0 + i * 86400 + int((hour or 0) * 3600), "sym": sym,
                        "name": str(x.get("name") or sym)[:60], "eps": str(x.get("epsForecast") or "")[:12],
                        "when": "pre" if hour == 13.5 else "post" if hour == 20 else "day",
                        "imp": "high" if sym in CAL_EARN_HIGH else "mid"})
        return out

    todo = [i for i in range(-7, CAL_DAYS) if due(i)]
    if todo:
        with ThreadPoolExecutor(max_workers=6) as pool:
            for i, rows in zip(todo, pool.map(one, todo)):
                if rows is not None:
                    _cal_earn_days[day0 + i * 86400] = (mono, rows)
    for d in [d for d in _cal_earn_days if d < day0 - 7 * 86400]:
        del _cal_earn_days[d]
    return [e for i in range(-7, CAL_DAYS) for e in (_cal_earn_days.get(day0 + i * 86400) or (0, []))[1]]


_cal_list_last: dict = {}  # источник → последний удачный список


def _cal_listings() -> list:
    """Листинги и делистинги трёх бирж за неделю — новости, не расписание.

    Каждая лента — отдельно: не ответила одна биржа — её объявления берутся
    из прошлого удачного ответа, а не пропадают из календаря.
    """
    def build() -> list:
        since = (now() - CAL_LIST_DAYS * 86400) * 1000
        out = []

        def add(ex, title, t_ms, url, delist):
            if t_ms >= since and title:
                # Binance Alpha — витрина мелких монет внутри кошелька: шум.
                low = ex == "Binance" and str(title).startswith("Binance Alpha")
                out.append({"k": "list", "t": int(t_ms) // 1000, "ex": ex, "title": str(title)[:140],
                            "url": url, "de": delist,
                            "imp": "low" if low else "high" if ex == "Binance" and not delist else "mid"})

        def feed(key: str, url: str, ok, walk) -> None:
            r = get_json(url, 15)
            if isinstance(r, dict) and ok(r):
                got: list = []
                walk(r, lambda *a: got.append(a))
                _cal_list_last[key] = got
            for a in _cal_list_last.get(key) or []:
                add(*a)

        for cat, delist in ((48, False), (161, True)):
            feed(f"binance{cat}", f"https://www.binance.com/bapi/composite/v1/public/cms/article/list/query"
                 f"?type=1&catalogId={cat}&pageNo=1&pageSize=20",
                 lambda r: isinstance(r.get("data"), dict),
                 lambda r, put, de=delist: [put("Binance", a.get("title"), int(a.get("releaseDate") or 0),
                                                f"https://www.binance.com/en/support/announcement/{a.get('code')}", de)
                                            for c in r["data"].get("catalogs") or [] for a in c.get("articles") or []])
        for typ, delist in (("announcements-new-listings", False), ("announcements-delistings", True)):
            feed(f"okx{typ}", f"https://www.okx.com/api/v5/support/announcements?annType={typ}",
                 lambda r: str(r.get("code")) == "0",
                 lambda r, put, de=delist: [put("OKX", a.get("title"), int(a.get("pTime") or 0), a.get("url") or "", de)
                                            for blk in r.get("data") or [] for a in blk.get("details") or []])
        for typ, delist in (("new_crypto", False), ("delistings", True)):
            feed(f"bybit{typ}", f"https://api.bybit.com/v5/announcements/index?locale=en-US&type={typ}&limit=20",
                 lambda r: r.get("retCode") == 0,
                 lambda r, put, de=delist: [put("Bybit", a.get("title"),
                                                int(a.get("publishTime") or a.get("dateTimestamp") or 0),
                                                a.get("url") or "", de)
                                            for a in (r.get("result") or {}).get("list") or []])
        return out

    return cached_small(_CAL_SLOW, "list", CAL_TTL, build)


# Макро после недели ForexFactory — из календаря Nasdaq: он знает недели на
# три вперёд, но без важности — её даём сами, по названию. США — важное и
# среднее; остальные страны — только решения по ставкам, инфляция, ВВП и
# главы центробанков. Мелочь (индексы ипотеки, аукционы векселей, подсчёты
# нефти по видам) не берём — ею неделя ForexFactory и так полна.
CAL_NQ_CC = {"United States": "USD", "Euro Zone": "EUR", "Germany": "EUR", "United Kingdom": "GBP",
             "Japan": "JPY", "China": "CNY", "Canada": "CAD", "Australia": "AUD", "New Zealand": "NZD",
             "Switzerland": "CHF"}
CAL_NQ_HIGH = re.compile(
    r"^(Core )?CPI$|^(Core )?PPI$|Nonfarm Payrolls|^Unemployment Rate|^Retail Sales$|^Core Retail Sales"
    r"|^GDP|PCE Price Index|Interest Rate Decision|Deposit Facility Rate|^Rate Decision|Monetary Policy Statement"
    r"|FOMC (Meeting )?Minutes|Fed Chair|ISM (Manufacturing|Non-Manufacturing|Services) PMI$|JOLTS Job Openings$"
    r"|ECB Press Conference|BoJ Press Conference|ECB President|BoE Gov |BoJ Gov", re.I)
CAL_NQ_MID = re.compile(
    r"Initial Jobless Claims|ADP Nonfarm Employment Change$|Michigan Consumer Sentiment$|CB Consumer Confidence"
    r"|^Durable Goods Orders|Philadelphia Fed Manufacturing Index|NY Empire State Manufacturing Index"
    r"|^(Existing|New|Pending) Home Sales$|^Housing Starts$|^Building Permits$|^Crude Oil Inventories$"
    r"|Beige Book|Fed .*Speaks|FOMC Member|(10|20|30)-Year (Bond|Note) Auction|^Industrial Production$"
    r"|^Trade Balance$|S&P Global (Composite|Manufacturing|Services) PMI|OPEC|Average Hourly Earnings|Employment Cost", re.I)
CAL_NQ_DAYS = 28
_cal_nq_days: dict = {}  # день (полночь UTC по дате в Нью-Йорке) → (когда взят, события)


def _cal_nasdaq_macro() -> list:
    """Макро Nasdaq на четыре недели вперёд, по дню за запрос.

    Две странности источника: время в «gmt» — нью-йоркское, а параметр
    `date` сдвинут на день вперёд (за четверг отвечает запрос пятницы) —
    проверено по известным событиям недели ForexFactory.
    """
    day0 = now() // 86400 * 86400
    mono = time.monotonic()

    def one(i: int):
        day = day0 + i * 86400
        q = time.strftime("%Y-%m-%d", time.gmtime(day + 86400))
        r = _get_json_raw(f"https://api.nasdaq.com/api/calendar/economicevents?date={q}", 15,
                          {"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
        if not isinstance(r, dict) or not isinstance(r.get("data"), (dict, type(None))):
            return None
        out, seen = [], set()
        for x in (r.get("data") or {}).get("rows") or []:
            cc = CAL_NQ_CC.get(str(x.get("country") or ""))
            name = html.unescape(str(x.get("eventName") or "")).strip()[:80]
            if not cc or not name:
                continue
            when = str(x.get("gmt") or "")
            hol = when == "All Day"
            if hol:
                if cc != "USD":
                    continue
                t, imp = day, "mid"
            else:
                m = re.match(r"^(\d{1,2}):(\d{2})$", when)
                if not m:
                    continue
                t = _ny_hour_utc(day, int(m.group(1))) + int(m.group(2)) * 60
                imp = "high" if CAL_NQ_HIGH.search(name) else "mid" if CAL_NQ_MID.search(name) else None
                if imp is None or (cc != "USD" and imp != "high"):
                    continue
                # Решение ФРС уже есть своим событием, со временем пресс-конференции.
                if cc == "USD" and re.search(r"Interest Rate Decision|Rate Statement", name, re.I):
                    continue
            # Одно событие часто идёт строками «м/м» и «г/г» — оставляем первую.
            if (cc, name, t) in seen:
                continue
            seen.add((cc, name, t))
            clean = lambda v: html.unescape(str(v or "")).replace("\xa0", "").strip()[:20]  # noqa: E731
            out.append({"k": "macro", "t": t, "cc": cc, "title": name, "imp": _cal_imp_crypto(cc, name, imp), "hol": hol,
                        "fc": clean(x.get("consensus")), "prev": clean(x.get("previous"))})
        return out

    todo = [i for i in range(0, CAL_NQ_DAYS)
            if not (hit := _cal_nq_days.get(day0 + i * 86400)) or mono - hit[0] > (3600 if i <= 3 else CAL_EARN_EVERY)]
    if todo:
        with ThreadPoolExecutor(max_workers=6) as pool:
            for i, rows in zip(todo, pool.map(one, todo)):
                if rows is None:
                    continue
                key = day0 + i * 86400
                if not rows:
                    # Nasdaq временами отдаёт «No record found» на день, где
                    # вчера были события (решение Банка Англии пропадало и
                    # возвращалось). Пустой ответ не затирает прошлый и
                    # перепроверяется через час, а не через шесть.
                    prev = (_cal_nq_days.get(key) or (0, []))[1]
                    _cal_nq_days[key] = (mono - CAL_EARN_EVERY + 3600, prev)
                else:
                    _cal_nq_days[key] = (mono, rows)
    for d in [d for d in _cal_nq_days if d < day0 - 86400]:
        del _cal_nq_days[d]
    return [e for i in range(0, CAL_NQ_DAYS) for e in (_cal_nq_days.get(day0 + i * 86400) or (0, []))[1]]


# Важность — для крипты, а не для валютного рынка: ForexFactory метит красным
# безработицу Японии, потому что она двигает йену, но биткоину до неё дела
# почти нет. Чужие данные — на ступень ниже; решения крупных центробанков
# (ЕЦБ, Банк Англии, Банк Японии, Народный банк Китая) — важные всегда.
CAL_RATE_RE = re.compile(r"Rate Decision|Interest Rate|Main Refinancing Rate|Official Bank Rate|Policy Rate|"
                         r"Cash Rate|Overnight Rate|Deposit Facility Rate|Monetary Policy Statement|Loan Prime Rate", re.I)


def _cal_imp_crypto(cc: str, title: str, imp: str) -> str:
    if cc in ("USD", ""):
        return imp
    if CAL_RATE_RE.search(title or "") and cc in ("EUR", "GBP", "JPY", "CNY"):
        return "high"
    return "mid" if imp == "high" else "low"


def _cal_cme(lo: int, hi: int) -> list:
    """Экспирация фьючерсов CME на BTC — последняя пятница месяца, 16:00 по
    Лондону (15:00 UTC летом, 16:00 зимой)."""
    out = []
    y, m = time.gmtime(lo).tm_year, time.gmtime(lo).tm_mon
    for _ in range(3):
        nxt = calendar.timegm((y + (m == 12), m % 12 + 1, 1, 0, 0, 0))
        d = nxt - 86400
        while time.gmtime(d).tm_wday != 4:
            d -= 86400
        t = d + (15 if 4 <= m <= 10 else 16) * 3600
        if lo <= t <= hi:
            out.append({"k": "cme", "t": t, "imp": "mid"})
        y, m = y + (m == 12), m % 12 + 1
    return out


def _cal_build() -> dict:
    lo = now() // 86400 * 86400 - 7 * 86400
    hi = now() + CAL_DAYS * 86400
    ev = []
    try:
        _cal_ff_pull()
    except Exception as e:  # noqa: BLE001 — календарь без свежей недели, но с накопленным
        print(f"calendar ff: {e}", file=sys.stderr)
    ff_end = 0
    try:
        con = _cal_con()
        try:
            ff_end = (con.execute("SELECT MAX(t) FROM cal_ev2").fetchone() or [0])[0] or 0
            for _id, t, cc, title, imp, fc, prev in con.execute(
                    "SELECT * FROM cal_ev2 WHERE t BETWEEN ? AND ? ORDER BY t", (lo, hi)):
                # Решение ФРС из недели ForexFactory совпадает с нашим
                # расписанием — оставляем одно событие, своё.
                if cc == "USD" and re.search(r"Federal Funds Rate|FOMC Statement", title):
                    continue
                ev.append({"k": "macro", "t": t, "cc": cc, "title": title,
                           "imp": _cal_imp_crypto(cc, title, {"High": "high", "Medium": "mid", "Holiday": "mid"}.get(imp, "low")),
                           "hol": imp == "Holiday", "fc": fc, "prev": prev})
        finally:
            con.close()
    except sqlite3.Error as e:
        print(f"calendar db: {e}", file=sys.stderr)
    # Дальше недели ForexFactory — макро Nasdaq: неделя ForexFactory точнее
    # (своя важность), поэтому Nasdaq берётся только после её последнего события.
    try:
        ev += [e for e in _cal_nasdaq_macro() if e["t"] > max(ff_end, lo) and e["t"] <= hi]
    except Exception as e:  # noqa: BLE001
        print(f"calendar nasdaq macro: {e}", file=sys.stderr)
    for t, tent in _cal_fomc_dates():
        if lo <= t <= hi:
            ev.append({"k": "fomc", "t": t, "imp": "high", "tent": tent})
    for name, fn in (("earnings", _cal_earnings), ("listings", _cal_listings)):
        try:
            ev += [e for e in fn() if lo <= e["t"] <= hi]
        except Exception as e:  # noqa: BLE001
            print(f"calendar {name}: {e}", file=sys.stderr)
    ev += _cal_cme(lo, hi)
    for sym in ("BTC", "ETH"):
        with _small_lock:
            hit = _OPT.get(sym)
        if not hit:
            # Сразу после запуска опционы ещё не прогреты — без этого первый
            # календарь (а он живёт пять минут) вышел бы без экспираций.
            try:
                cached_bg(_OPT, sym, OPT_TTL, lambda s=sym: _opt_build(s), wait=True)
            except Exception as e:  # noqa: BLE001
                print(f"calendar options {sym}: {e}", file=sys.stderr)
            with _small_lock:
                hit = _OPT.get(sym)
        r = hit[1] if isinstance(hit, tuple) and isinstance(hit[1], dict) else None
        if not r or not r.get("ok"):
            continue
        for e in r["exp"]:
            n = (e["c"] + e["p"]) * r["px"]
            if e["ts"] < lo or e["ts"] > hi or n < CAL_OPT_MIN[sym]:
                continue
            ev.append({"k": "opt", "t": e["ts"], "sym": sym, "n": round(n), "mp": e["mp"],
                       "pcr": round(e["p"] / e["c"], 2) if e["c"] else None, "px": r["px"],
                       "imp": "high" if n >= 1e9 else "mid"})
    try:
        u = unlocks()
        for e in u.get("items") or []:
            if lo <= e["ts"] <= hi and (e.get("usd") or 0) >= CAL_UNL_MIN:
                ev.append({"k": "unl", "t": e["ts"], "sym": e["sym"], "name": e.get("name") or e["sym"],
                           "usd": round(e["usd"]), "pct": e.get("pct"), "kind": e.get("kind"),
                           "imp": "high" if (e.get("pct") or 0) >= 2 or e["usd"] >= 50e6 else "mid"})
    except Exception as e:  # noqa: BLE001
        print(f"calendar unlocks: {e}", file=sys.stderr)
    ev.sort(key=lambda x: (x["t"], x["k"]))
    return {"ok": True, "at": now(), "items": ev}


def calendar_data() -> dict:
    return cached_bg(_CAL, "all", CAL_TTL, _cal_build)


# --- Рынки в меню (wt_markets.py) -------------------------------------------
# Модуль сам в сеть не ходит: ответы источников отдаёт ему сервер. Deribit
# здесь нет: их данные (и индекс DVOL) — только для личного пользования.
def _mkt_fx():
    """Часовые свечи валют DXY с trade.xyz — ради закрытий валютного дня."""
    t = now()
    start = (t - wt_markets.FX_DAYS * 86400) * 1000
    return {c: hl_post({"type": "candleSnapshot", "req": {"coin": f"xyz:{c}", "interval": "1h",
                                                          "startTime": start, "endTime": t * 1000}},
                       15, max_bytes=wt_markets.RESP_MAX)
            for c in wt_markets.FX_HL}


def _mkt_d1():
    """Дневные свечи рынков Hyperliquid — для свечного мини-графика (модуль
    спрашивает раз в сутки: шесть запросов на весь сервер)."""
    t = now()
    start = (t - wt_markets.D1_DAYS * 86400) * 1000
    return {k: hl_post({"type": "candleSnapshot", "req": {"coin": coin, "interval": "1d",
                                                          "startTime": start, "endTime": t * 1000}},
                       15, max_bytes=wt_markets.RESP_MAX)
            for k, coin in wt_markets.D1.items()}


def _mkt_ecb():
    """Курсы ЕЦБ (Frankfurter, база USD) за последние дни — по валютам DXY."""
    start = time.strftime("%Y-%m-%d", time.gmtime(now() - wt_markets.ECB_DAYS * 86400))
    cur = ",".join(c for c, _ in wt_markets.DXY_W)
    return get_json(f"https://api.frankfurter.dev/v1/{start}..?base=USD&symbols={cur}", 15, max_bytes=wt_markets.RESP_MAX)


def _mkt_aster():
    """Запас золота и нефти — последний ответ Aster модуля фандинга, без запроса."""
    tick = _ASTER_TICK  # один раз: фандинг может заменить его в другом потоке
    return {"at": tick[0], "rows": tick[1]} if tick else None


wt_markets.set_sources({
    "xyz": lambda: hl_post({"type": "metaAndAssetCtxs", "dex": "xyz"}, 15, max_bytes=wt_markets.RESP_MAX),
    "para": lambda: hl_post({"type": "metaAndAssetCtxs", "dex": "para"}, 15, max_bytes=wt_markets.RESP_MAX),
    "mkts": lambda: hl_post({"type": "metaAndAssetCtxs", "dex": "mkts"}, 15, max_bytes=wt_markets.RESP_MAX),
    "fx": _mkt_fx,
    "ecb": _mkt_ecb,
    "d1": _mkt_d1,
    "mcap": lambda: wt_mcap.mcap_data(0),
    "aster": _mkt_aster,
})
markets_data = wt_markets.markets_data  # запрос человека: только кэш
markets_candles = wt_markets.candles  # дневные свечи для мини-графика: только память
markets_refresh = wt_markets.refresh  # обновление кэша: cache_refresher и запуск

# Свои дневные свечи рынков (мини-график в ячейке) — копией на диске: после
# перезапуска они не начинаются с пустого места (у USDT.D других нет).
# Модуль сам файлов не трогает: пишет и читает сервер (как копию карт
# ликвидаций).
MARKETS_DISK = "markets_days.json"
MARKETS_DISK_MAX = 1 << 20  # 9 пунктов × 40 свечей — ~25 КБ; больше — не наш файл


def markets_disk_load() -> int:
    """Свои свечи рынков с диска — в память модуля (каждую свечу проверяет
    wt_markets.days_restore). Вернёт, сколько свечей принято."""
    if not CACHE_DIR:
        return 0
    path = os.path.join(CACHE_DIR, MARKETS_DISK)
    try:
        if os.path.getsize(path) > MARKETS_DISK_MAX:
            return 0
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError, RecursionError):
        return 0
    return wt_markets.days_restore(data)


def markets_disk_save(days: dict) -> None:
    """Свои свечи рынков — на диск (временный файл и подмена); зовёт модуль,
    когда они поменялись (раз в ~10 минут)."""
    if not CACHE_DIR or days.get("ok") is not True:
        return
    path = os.path.join(CACHE_DIR, MARKETS_DISK)
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        raw = json.dumps(days, separators=(",", ":"), allow_nan=False)
        if len(raw) > MARKETS_DISK_MAX:
            return
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(raw)
        os.replace(tmp, path)
    except (OSError, TypeError, ValueError) as e:
        sys.stderr.write(f"[api] копия свечей рынков: {e}\n")
        try:
            os.remove(tmp)
        except OSError:
            pass


# --- Скринер графика (wt_screen.py) -------------------------------------------
# Рейтинг индикаторов всех монет Binance к USDT (спот и монеты только с
# фьючерсов) на всех таймфреймах графика.
# Hyperliquid не трогаем (его бюджет — общий); Binance spot — через то же
# публичное зеркало, что у графика приложения. Модуль сам в сеть не ходит.
SCREEN_NAME = "data-api.binance.vision"
# Сотни монет за проход: соединение держим открытым (по одному на поток
# сборки) — без нового рукопожатия TLS на каждый запрос: в разы быстрее и
# дешевле для процессора. Через прокси окружения — обычным get_json.
_screen_tls = threading.local()


def _screen_get(path: str, timeout: float = 15.0):
    """GET JSON с SCREEN_NAME по постоянному соединению потока; сбой — None
    (соединение — заново со следующим запросом). Ответ — не больше RESP_MAX."""
    if urllib.request.getproxies().get("https"):
        return get_json(f"https://{SCREEN_NAME}{path}", timeout, max_bytes=wt_screen.RESP_MAX)
    for attempt in (0, 1):
        conn = getattr(_screen_tls, "conn", None)
        if conn is None:
            conn = http.client.HTTPSConnection(SCREEN_NAME, timeout=timeout, context=ssl.create_default_context())
            _screen_tls.conn = conn
        try:
            conn.request("GET", path, headers={"User-Agent": "wallet-tracker/1.0"})
            r = conn.getresponse()
            body = read_capped(r, wt_screen.RESP_MAX)
            if r.status != 200:
                return None  # 429/418 — Binance ограничил: модуль прервёт проход
            return json.loads(body)
        except (http.client.HTTPException, OSError, ValueError, RecursionError):  # RecursionError — вложенность-бомба в JSON
            conn.close()
            _screen_tls.conn = None
            if attempt:
                return None
    return None


SCREEN_FUT = "https://fapi.binance.com/fapi/v1/"


def _screen_klines(base: str, tf: str, venue: str = "s"):
    """Свечи монеты к USDT — только известные таймфреймы и тикеры из списка
    модуля (буквы и цифры), ничего снаружи в адрес не попадает. Монеты только
    с фьючерсов — с фьючерсов Binance (FUT_BARS свечей, вес 2; закрыто по
    стране — через RELAY, как у остальных запросов к фьючерсам)."""
    if tf not in wt_screen.TFS or not (base.isascii() and base.isalnum() and len(base) <= 16):
        return None
    if venue == "f":
        return get_json(f"{SCREEN_FUT}klines?symbol={base}USDT&interval={tf}&limit={wt_screen.FUT_BARS}", 15,
                        max_bytes=wt_screen.RESP_MAX)
    return _screen_get(f"/api/v3/klines?symbol={base}USDT&interval={tf}&limit={wt_screen.BARS}")


wt_screen.set_sources(
    universe=lambda: _screen_get("/api/v3/ticker/24hr?type=MINI", 25),
    futures=lambda: get_json(f"{SCREEN_FUT}ticker/24hr", 25, max_bytes=wt_screen.RESP_MAX),
    klines=_screen_klines,
)
screener_data = wt_screen.screener_data  # запрос человека: только кэш
screener_refresh = wt_screen.refresh  # обновление: cache_refresher и запуск
screener_want = wt_screen.want  # запрос человека: «эти таймфреймы нужны», без сети


# --- Дайджест ------------------------------------------------------------
# Раз в сутки, в 12:00 по Лондону, сервер собирает выпуск: самое крупное из каждой
# вкладки аналитики за прошедшие 24 часа и ближайшие разлоки. Хранятся
# последние тридцать; под каждым — лайки и комментарии.
#
# Выпуск пишется один раз и больше не пересчитывается: это снимок того, что
# было на экранах в тот момент, а не живая выборка. Если сервер лежал в
# полдень, выпуск собирается при запуске — с честными границами окна.
#
# Таблицы заводит и бот (он хозяин базы); здесь те же CREATE — на случай,
# если API поднялся первым.
DIGEST_KEEP = 30
DIGEST_TOP = 3
DIGEST_UNL_TOP = 5
DIGEST_UNL_DAYS = 7
DIGEST_COMMENT_MAX = 500
DIGEST_COMMENT_GAP_S = 20
DIGEST_COMMENT_DAY = 30
DIGEST_COMMENTS_PAGE = 30
# Владелец бота — тот же chat_id, что OWNER_CHAT_ID в main.cpp: удаляет любые
# комментарии и может закрыть автору комментирование.
OWNER_CHAT_ID = os.environ.get("WHALE_OWNER_CHAT", "546348566").strip()


def is_owner(chat: str) -> bool:
    """Владелец — только по сошедшейся подписи Telegram (chat из _user) и
    только этот номер; пустой номер владельцем не бывает."""
    return bool(chat) and bool(OWNER_CHAT_ID) and chat == OWNER_CHAT_ID


def _owner_or_404(handler, chat: str, path: str) -> bool:
    """Закрытые маршруты владельца: чужим — тот же 404, что у несуществующего
    адреса (о модуле не узнать), и строка в журнал."""
    if is_owner(chat):
        return True
    if chat:
        print(f"[AUTO] чужой запрос {path}: chat {chat}", flush=True)
    handler._json(404, {"ok": False, "error": "not_found"})
    return False
_LINK_RE = re.compile(r"(https?://|www\.|t\.me/|telegram\.me/|\b[\w-]+\.(?:com|io|xyz|net|org|me|app|ru)\b)", re.I)
_digest_lock = threading.Lock()

DIGEST_SCHEMA = """
CREATE TABLE IF NOT EXISTS digests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    day TEXT NOT NULL UNIQUE,
    made_at INTEGER NOT NULL,
    body TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS digest_likes (
    digest_id INTEGER NOT NULL,
    chat_id TEXT NOT NULL,
    at INTEGER NOT NULL,
    PRIMARY KEY (digest_id, chat_id)
);
CREATE TABLE IF NOT EXISTS digest_views (
    digest_id INTEGER NOT NULL,
    chat_id TEXT NOT NULL,
    at INTEGER NOT NULL,
    PRIMARY KEY (digest_id, chat_id)
);
CREATE TABLE IF NOT EXISTS digest_comments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    digest_id INTEGER NOT NULL,
    chat_id TEXT NOT NULL,
    name TEXT NOT NULL,
    text TEXT NOT NULL,
    at INTEGER NOT NULL,
    anon INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS digest_tr (
    comment_id INTEGER NOT NULL,
    lang TEXT NOT NULL,
    text TEXT NOT NULL,
    src TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (comment_id, lang)
);
CREATE TABLE IF NOT EXISTS digest_subs (
    chat_id TEXT PRIMARY KEY,
    at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS digest_channel (
    day TEXT PRIMARY KEY,
    at INTEGER NOT NULL,
    ok INTEGER NOT NULL DEFAULT 0,
    tries INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS digest_mute (
    chat_id TEXT PRIMARY KEY,
    at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_digest_comments_d ON digest_comments(digest_id, at);
CREATE INDEX IF NOT EXISTS idx_digest_comments_c ON digest_comments(chat_id);
CREATE INDEX IF NOT EXISTS idx_digest_likes_c ON digest_likes(chat_id);
CREATE INDEX IF NOT EXISTS idx_digest_views_c ON digest_views(chat_id);
"""


def _digest_con() -> sqlite3.Connection | None:
    con = open_db(DB, write=True)
    if con:
        con.executescript(DIGEST_SCHEMA)
        # Столбец анонимности появился позже таблицы: у базы, где она уже
        # заведена, CREATE IF NOT EXISTS его не добавит.
        if "anon" not in cols(con, "digest_comments"):
            con.execute("ALTER TABLE digest_comments ADD COLUMN anon INTEGER NOT NULL DEFAULT 0")
            con.commit()
    return con


def _dg_coin(r: dict, *keys: str) -> dict:
    """Строка раздела: тикер, логотип и только нужные числа — без готовых
    подписей сервера («5 мин назад»): в выпуске они бы тут же устарели."""
    out = {"sym": r.get("sym") or ""}
    if r.get("icon"):
        out["icon"] = list(r["icon"])[:5]
    for k in keys:
        if r.get(k) is not None:
            out[k] = r[k]
    return out


def _dg_px(product: str) -> dict | None:
    """Цена и изменение за 24 часа — открытая статистика Coinbase."""
    j = get_json(f"https://api.exchange.coinbase.com/products/{product}/stats", 8) or {}
    try:
        last, opn = float(j["last"]), float(j["open"])
    except (KeyError, TypeError, ValueError):
        return None
    if last <= 0 or opn <= 0:
        return None
    return {"px": round(last, 2), "ch": round((last / opn - 1) * 100, 2)}


def _dg_safe(name: str, fn):
    """Раздел, который не собрался (источник молчит), выпуск не роняет: его
    просто нет, а остальное выходит."""
    try:
        return fn()
    except Exception as e:  # noqa: BLE001
        sys.stderr.write(f"[api] digest {name}: {e}\n")
        return None


# Сколько выпуск ждёт холодную сборку альтсезона и доминации, с: сразу после
# перезапуска API ответа ещё нет, а человеку модули ждут лишь секунды
# (COLD_WAIT). Выпуску спешить некуда — без ожидания раздел пропал бы из
# выпуска на весь день (как _dg_inst для ETF).
DG_COLD_WAIT = 90.0
# Индекс альтсезона в выпуске — если его последний день не старше стольких
# полных суток (как STALE_DAYS у экрана, lib/dom.ts).
DG_ALT_DAYS = 2
# Индекс страха и жадности в выпуске — если его последний день не старше
# стольких полных суток (как STALE_DAYS у экрана, lib/fng.ts): alternative.me
# замолчал — выпуск не повторяет старый индекс как сегодняшний.
DG_FNG_DAYS = 2


def _dg_market() -> dict:
    """Рынок целиком: настроение, две главные монеты и индекс альтсезона —
    то, с чего читают любой обзор."""
    out: dict = {}
    days = (fng_data(wait=DG_COLD_WAIT) or {}).get("days") or []
    if len(days) >= 8 and (now() - int(days[-1][0])) // 86400 <= DG_FNG_DAYS:
        v = int(days[-1][1])
        out["fng"] = {"v": v, "d1": v - int(days[-2][1]), "d7": v - int(days[-8][1])}
    for sym, product in (("btc", "BTC-USD"), ("eth", "ETH-USD")):
        px = _dg_px(product)
        if px:
            out[sym] = px
    # Индекс альтсезона — свой расчёт (wt_dom): сейчас и на сутки раньше.
    # Последний день старше DG_ALT_DAYS суток (Hyperliquid не присылал цен) —
    # не берём: выпуск за выпуском повторял бы его как сегодняшний (экран в
    # этом случае тоже говорит, от какого он дня, — lib/dom.ts STALE_DAYS).
    rows = (dom_data(wait=DG_COLD_WAIT) or {}).get("rows") or []
    if (len(rows) >= 2 and rows[-1][1] is not None and rows[-2][1] is not None
            and (now() - int(rows[-1][0])) // 86400 <= DG_ALT_DAYS):
        out["alt"] = {"v": int(rows[-1][1]), "d1": int(rows[-1][1]) - int(rows[-2][1])}
    # Капитализация и доминация — из кэша вкладки (wt_mcap): тот же ответ,
    # что видят люди, лишних кредитов CoinMarketCap выпуск не тратит.
    mc = mcap_data(wait=DG_COLD_WAIT)
    if mc.get("ok"):
        (cap, cap_y), (btc, btc_y) = mc["cap"], mc["btc"]
        if cap_y:
            out["cap"] = {"v": cap, "ch": round((cap / cap_y - 1) * 100, 2)}
        if btc_y is not None:
            out["dom"] = {"btc": btc, "d1": round(btc - btc_y, 2), "eth": mc["eth"][0]}
    return out


def _dg_inst() -> dict:
    """Институционалы: чистый поток спотовых ETF биткоина за последний
    отчётный день и кто из фондов купил и продал больше всех. День старше
    etf.STALE_DAYS суток (набор TFTC не обновлялся) не берём: выпуск за
    выпуском повторял бы его как свежий.

    Сразу после перезапуска API без копии на диске ответ ещё собирается:
    запрос ждёт его не дольше etf.COLD_WAIT и получает «нет данных».
    Выпуску спешить некуда — собираем сами (как _dg_halving), иначе раздел
    пропал бы из выпуска на весь день."""
    rep = etf_data() or {}
    if not rep.get("ok"):
        rep = _dg_safe("inst", etf.build) or {}
    out: dict = {"etf": []}
    e = (rep.get("coins") or {}).get("btc") or {}
    days = e.get("days") or []
    if days and (now() - int(days[-1][0])) // 86400 <= etf.STALE_DAYS:
        d = days[-1]
        out["etf"].append({"c": "btc", "day": int(d[0]), "v": round((d[1] or 0) * 1000), "n": d[2]})
        funds = e.get("funds") or []
        per = [(funds[i]["t"], (v or 0) * 1000) for i, v in enumerate(d[4] or []) if i < len(funds) and v]
        per.sort(key=lambda x: -x[1])
        out["top"] = [{"t": t, "v": round(v)} for t, v in per if v > 0][:3]
        out["bot"] = [{"t": t, "v": round(v)} for t, v in reversed(per) if v < 0][:3]
    return out


# Последний блок сканера старше трёх часов — сканер стоит или догоняет
# простой: раздела биткоина в дайджесте нет. Иначе в канал ушло бы «за сутки
# на биржи и с бирж 0 BTC» как факт (так было бы 24 октября).
DG_BTC_STALE = 3 * 3600


def _dg_btc() -> dict:
    """Bitcoin на биржах за сутки: сколько ушло и пришло, по каким биржам
    больше всего, и самые крупные выводы и заводы."""
    out: dict = {}
    fl = btc_flow() or {}
    if not fl.get("at") or now() - int(fl["at"]) > DG_BTC_STALE:
        return out
    w = (fl.get("wins") or {}).get("24")
    if w:
        ex = sorted(w.get("ex") or [], key=lambda e: -abs(e["out"] - e["in"]))[:3]
        out.update({"in": w["in"], "out": w["out"], "net": w["net"], "full": w.get("full", False),
                    "ex": [{"ex": e["ex"], "net": round(e["out"] - e["in"], 2)} for e in ex]})
    for side in ("buy", "sell"):
        rows = (btc_big("24h", side, 10) or {}).get("rows") or []
        out[side] = [{"a": r["a"], "ex": r["ex"], "btc": r["btc"], "v": r["v"], "n": r.get("n", 1)} for r in rows[:3]]
    return out


def _dg_fund_uniq(rows: list) -> list:
    """Перекосы фандинга — по монете один раз. Одна монета с перекосом
    обычно перекошена сразу на нескольких биржах, и список из трёх строк
    оказывался одной монетой трижды. Остаётся самая крайняя ставка, прочие
    биржи с той же стороной — списком рядом (also)."""
    out: list = []
    by: dict = {}
    for r in rows:
        key = (r.get("sym") or "").upper()
        if key in by:
            if len(by[key]["also"]) < 3:
                by[key]["also"].append(r["ex"])
            continue
        if len(out) >= DIGEST_TOP:
            continue
        by[key] = {**r, "also": []}
        out.append(by[key])
    return out


def _dg_leaders(pub: dict) -> dict:
    """Лидеры рейтинга за 30 дней: первое место по прибыли на BSC, на
    Hyperliquid и в биткоине — кого стоит открыть и посмотреть, что он делает."""
    out: dict = {}
    rank = pub.get("rank") or {}
    for venue in ("spot", "perp"):
        board = ((rank.get(venue) or {}).get("pnl") or [])
        if board:
            r = board[0]
            out[venue] = {"a": r.get("a"), "pnl": r.get("pnl"), "win": r.get("win"), "tr": r.get("tr")}
    br = (btc_rank(30) or {}).get("pnl") or []
    if br:
        r = br[0]
        out["btc"] = {"a": r["a"], "pnl": r["pnl"], "btc": r["btc"], "roi": r["roi"]}
    return out


def _dg_liq() -> dict:
    """Ликвидации за сутки со всех бирж: сколько, чья сторона, крупнейшая и
    самые ликвидируемые монеты."""
    r = liqs_data("24h") or {}
    if not r.get("ok") or not (r.get("tot") or {}).get("n"):
        return {}
    out = {"L": r["tot"]["L"], "S": r["tot"]["S"], "n": r["tot"]["n"], "ex": len(r.get("ex") or []),
           "coins": [{"sym": c, "L": L, "S": S} for c, L, S in (r.get("coins") or [])[:3]]}
    if r.get("big"):
        b = r["big"]
        out["big"] = {"sym": b["s"], "ex": b["ex"], "usd": b["usd"], "L": b["L"]}
    return out


def _dg_oi() -> dict:
    """Открытый интерес и фандинг BTC и ETH: изменение за сутки рядом с ценой —
    по паре видно, заходят ли новые деньги и с какой стороны."""
    out: dict = {}
    for sym in ("BTC", "ETH"):
        r = _oih_build(sym, "1d")
        if not r.get("ok"):
            continue
        f = r.get("fund") or {}
        out[sym.lower()] = {"oi": r["oi"][-1], "ch": (r.get("chg") or {}).get("24h"),
                            "pch": (r.get("pchg") or {}).get("24h"), "ex": len(r.get("ex") or []),
                            "fund": f.get("avg"), "fex": len(f.get("ex") or [])}
    return out


def _dg_opt() -> dict:
    """Опционы BTC и ETH: весь открытый интерес, Put/Call, индекс страха
    опционов DVOL и крупнейшая экспирация недели с Max Pain."""
    out: dict = {}
    for sym, big_min in (("BTC", 300e6), ("ETH", 100e6)):
        with _small_lock:
            hit = _OPT.get(sym)
        r = hit[1] if isinstance(hit, tuple) and isinstance(hit[1], dict) else None
        if not r or not r.get("ok") or not r.get("exp"):
            r = _opt_build(sym)
        if not r or not r.get("ok") or not r.get("exp"):
            continue
        px = r["px"]
        c = sum(e["c"] for e in r["exp"])
        p = sum(e["p"] for e in r["exp"])
        part = {"px": px, "n": round((c + p) * px), "pcr": round(p / c, 2) if c else None}
        if r.get("dvol"):
            part["dvol"] = r["dvol"].get("v")
        # Крупнейшая экспирация недели — обычно пятничная; дневные мелкие.
        week = [e for e in r["exp"] if now() < e["ts"] <= now() + 8 * 86400 and (e["c"] + e["p"]) * px >= big_min]
        nxt = max(week, key=lambda e: e["c"] + e["p"]) if week else None
        if nxt:
            part["next"] = {"ts": nxt["ts"], "n": round((nxt["c"] + nxt["p"]) * px), "mp": nxt["mp"],
                            "pcr": round(nxt["p"] / nxt["c"], 2) if nxt["c"] else None}
        out[sym.lower()] = part
    return out


def _dg_cal(to: int) -> list:
    """Неделя вперёд из календаря: только важное — решения центробанков,
    главные данные, крупные экспирации, разлоки и отчёты, — не больше шести."""
    items = (calendar_data() or {}).get("items") or []
    out = []
    for e in items:
        if not (to <= e["t"] <= to + 7 * 86400) or e.get("imp") != "high" or e["k"] == "list":
            continue
        x = {k: e[k] for k in ("k", "t", "sym", "cc", "title", "n", "usd", "pct", "when", "mp") if e.get(k) is not None}
        out.append(x)
    return out[:6]


def _dg_signals(body: dict) -> list:
    """Табло дня: пять независимых показателей, каждый «за рост» (1), «за
    падение» (-1) или ровно (0). Каждый — из своей вкладки и со своим
    числом рядом, чтобы вывод можно было проверить, а не принять на веру."""
    sig = []
    m, inst, b, fl = body.get("mkt") or {}, body.get("inst") or {}, body.get("btc") or {}, body.get("flow") or {}
    if m.get("fng"):
        v = m["fng"]["v"]
        # Те же границы, что у зон на вкладке «Страх и жадность»: выше 54 —
        # жадность, до 46 — страх, между ними нейтрально.
        sig.append({"k": "fng", "d": 1 if v > 54 else -1 if v <= 46 else 0, "v": v})
    etf_btc = next((e for e in inst.get("etf") or [] if e["c"] == "btc"), None)
    if etf_btc:
        sig.append({"k": "etf", "d": (etf_btc["v"] > 0) - (etf_btc["v"] < 0), "v": etf_btc["v"]})
    if "net" in b:
        # Меньше десятой доли процента оборота бирж — шум, а не сигнал.
        flat = abs(b["net"]) < 0.001 * max(1.0, b["in"] + b["out"])
        sig.append({"k": "btcx", "d": 0 if flat else (1 if b["net"] > 0 else -1), "v": b["net"]})
    if fl.get("net") is not None:
        sig.append({"k": "whales", "d": (fl["net"] > 0) - (fl["net"] < 0), "v": fl["net"]})
    lq = body.get("liq") or {}
    if lq.get("n"):
        # Чью сторону выносило больше: шорты — цену тянули вверх, лонги — вниз.
        # Перевес меньше чем в полтора раза — ровно.
        L, S = lq["L"], lq["S"]
        # Число на табло — доля лонгов в ликвидациях, %.
        sig.append({"k": "liq", "d": 1 if S > 1.5 * L else -1 if L > 1.5 * S else 0, "v": round(100 * L / (L + S))})
    oi = (body.get("oi") or {}).get("btc") or {}
    if oi.get("ch") is not None and oi.get("pch") is not None:
        # Интерес растёт вместе с ценой — заходят лонги; растёт при падении —
        # шорты; меньше процента — денег не прибавилось.
        d = 0 if abs(oi["ch"]) < 1 or oi["ch"] < 0 else (1 if oi["pch"] > 0 else -1)
        sig.append({"k": "oi", "d": d, "v": oi["ch"]})
    if oi.get("fund") is not None:
        # Фандинг за 8 ч: 0,01% — обычная плата, выше — лонги в азарте, ниже нуля — перевес шортов.
        f = oi["fund"]
        sig.append({"k": "fund", "d": 1 if f > 0.012 else -1 if f < 0 else 0, "v": f})
    op = (body.get("opt") or {}).get("btc") or {}
    if op.get("pcr") is not None:
        r = op["pcr"]
        sig.append({"k": "pcr", "d": 1 if r < 0.7 else -1 if r > 1.0 else 0, "v": r})
    return sig


def _dg_halving(to: int) -> dict | None:
    """Халвинг для выпуска: сколько блоков осталось, когда и чьи данные.

    Сразу после перезапуска API ответ ещё собирается: запрос приложения ждёт
    его не дольше COLD_WAIT и получает «нет данных». Выпуску спешить некуда —
    собираем сами (до BUDGET секунд), иначе раздел пропал бы из выпуска на
    весь день: автовыкат перезапускает API на каждый коммит. Источник — в
    выпуск рядом с числом, как у alternative.me и TFTC."""
    hv = _dg_safe("halving", halving_data) or {}
    if not hv.get("ok"):
        hv = _dg_safe("halving", halving.build) or {}
    if not (hv.get("ok") and hv.get("height")):
        return None
    left = hv["next"] - hv["height"]
    out = {"left": left, "eta": int(hv.get("eta") or to + left * hv["avg"]), "next": hv["next"]}
    if hv.get("by") in halving.HOSTS:
        out["by"] = hv["by"]
    return out


def digest_build(cur: sqlite3.Connection, hl: sqlite3.Connection | None) -> dict:
    """Содержимое выпуска за последние сутки. Раздел без данных — пустой,
    а не выдуманный: приложение так и пишет, что событий не было.

    Порядок — как у профессионального обзора: сперва итог дня одной строкой
    и табло сигналов, потом рынок целиком, институционалы, биткоин на
    биржах, киты BSC, деривативы, лидеры рейтинга и календарь."""
    to = now()
    # v2 — выпуск со сводкой, рынком, институционалами, биткоином, лидерами
    # и халвингом. v3 — ещё ликвидации, интерес с фандингом, опционы и
    # неделя вперёд из календаря; разделы в приложении свёрнуты до одной
    # строки вывода. Старые выпуски показываются как были.
    body: dict = {"v": 3, "from": to - 86400, "to": to}

    pub = get_public(cur, hl) or {}
    fw = (pub.get("flow") or {}).get("24") or {}
    flow = {k: fw.get(k) for k in ("net", "buy", "sell", "up", "dn") if fw.get(k) is not None}
    for side in ("in", "out"):
        rows = flow_search(cur, "24", "", limit=DIGEST_TOP, side=side).get("rows") or []
        flow[side] = [_dg_coin(r, "net", "w", "addr") for r in rows]
    body["flow"] = flow

    big = big_trades("24h", 24) or {}
    rows = sorted(big.get("spot") or [], key=lambda r: -(r.get("v") or 0))[:DIGEST_TOP]
    body["spot"] = [_dg_coin(r, "v", "buy", "wa", "cls") for r in rows]
    # Перпы делятся на крипту и «не крипту» — акции и металлы рынков HIP-3.
    # Общим списком их всегда вытесняла крипта: у неё суммы на порядок больше,
    # и на экране акций с золотом не было вовсе, хотя сделки по ним шли.
    perp = sorted(big.get("perp") or [], key=lambda r: -(r.get("v") or 0))
    body["perp"] = {c: [_dg_coin(r, "v", "long", "wa", "cls") for r in perp
                        if (r.get("cls") or "crypto") == c][:DIGEST_TOP] for c in ("crypto", "rwa")}

    rs = (rot_latest() or {}).get("24") or {}
    cols = _ROT_ALL.get("24") or {}
    body["rot"] = {
        **{k: rs.get(k) for k in ("usd", "pairs", "w") if rs.get(k) is not None},
        "src": rot_page(cols.get("src") or [], 0, DIGEST_TOP),
        "dst": rot_page(cols.get("dst") or [], 0, DIGEST_TOP),
    }

    lsr = [dict(r) for r in ls_rows_cached(hl, "24")] if hl else []
    body["ls"] = {}
    for c in ("crypto", "rwa"):
        part = [r for r in lsr if (r.get("cls") or "crypto") == c]
        body["ls"][c] = {
            "long": [_dg_coin(r, "net", "pct", "cls") for r in sorted((r for r in part if r["net"] > 0), key=lambda r: -r["net"])[:DIGEST_TOP]],
            "short": [_dg_coin(r, "net", "pct", "cls") for r in sorted((r for r in part if r["net"] < 0), key=lambda r: r["net"])[:DIGEST_TOP]],
        }

    # Фандинг — суточная ставка по всем биржам. Монеты без интереса и оборота
    # отсеяны: там любая ставка — случайность одной сделки.
    fr = []
    for ex, rows in list(_FUND_ALL.items()):
        for r in rows or []:
            day = r.get("day")
            if day is None:
                day = (r.get("rate") or 0) * (r.get("per") or 0)
            if (r.get("oi") or 0) < 1e6 and (r.get("vol") or 0) < 5e6:
                continue
            fr.append({"sym": r.get("sym") or "", "ex": ex, "day": round(day, 4)})
    fr.sort(key=lambda r: -r["day"])
    body["fund"] = {"hi": _dg_fund_uniq([r for r in fr if r["day"] > 0]),
                    "lo": _dg_fund_uniq([r for r in reversed(fr) if r["day"] < 0])}

    # Разлоки на неделю вперёд — по доле от оборота, без чистой эмиссии:
    # та течёт каждый день, и событием дня её не назвать.
    unl = []
    horizon = to + DIGEST_UNL_DAYS * 86400
    for e in (unlocks().get("items") or []):
        who = e.get("who") or {}
        if e["ts"] > horizon or (who and set(who) == {"emission"}):
            continue
        unl.append({k: e.get(k) for k in ("sym", "name", "ts", "tokens", "usd", "pct", "kind")})
    unl.sort(key=lambda e: (-(e.get("pct") or 0), -(e.get("usd") or 0)))
    body["unl"] = unl[:DIGEST_UNL_TOP]

    for key, fn in (("mkt", _dg_market), ("inst", _dg_inst), ("btc", _dg_btc),
                    ("lead", lambda: _dg_leaders(pub)), ("liq", _dg_liq), ("oi", _dg_oi),
                    ("opt", _dg_opt), ("cal", lambda: _dg_cal(to))):
        part = _dg_safe(key, fn)
        if part:
            body[key] = part
    halv = _dg_halving(to)
    if halv:
        body["halv"] = halv
    body["sig"] = _dg_signals(body)
    return body


DIGEST_HOUR_LONDON = 12


def _uk_summer(ts: int) -> bool:
    """Летнее время Лондона (BST, UTC+1): с 01:00 UTC последнего воскресенья
    марта до 01:00 UTC последнего воскресенья октября. Правило британское и
    не менялось с 1996 года; своя формула вместо базы часовых поясов — чтобы
    выпуск не зависел от того, стоит ли на машине tzdata."""
    y = time.gmtime(ts).tm_year

    def last_sunday(month: int) -> int:
        # Последний день месяца, откатываемся до воскресенья (tm_wday: пн=0).
        nxt = calendar.timegm((y + (month == 12), month % 12 + 1, 1, 0, 0, 0))
        last = nxt - 86400
        return last - ((time.gmtime(last).tm_wday + 1) % 7) * 86400

    return last_sunday(3) + 3600 <= ts < last_sunday(10) + 3600


def london_now(ts: int | None = None) -> time.struct_time:
    ts = int(ts if ts is not None else time.time())
    return time.gmtime(ts + (3600 if _uk_summer(ts) else 0))


def digest_make() -> bool:
    """Выпуск за сегодня (по Лондону), если его ещё нет и в Лондоне уже
    полдень. True — выпуск собран."""
    ln = london_now()
    if ln.tm_hour < DIGEST_HOUR_LONDON:
        return False
    day = time.strftime("%Y-%m-%d", ln)
    con = _digest_con()
    if not con:
        return False
    try:
        if con.execute("SELECT 1 FROM digests WHERE day=?", (day,)).fetchone():
            return False
        # Общий кэш ещё не собран — выпуск вышел бы пустым. Подождём круга.
        with _pub_lock:
            if _pub["data"] is None:
                return False
        cur = open_db(DB)
        hl = open_db(HL_DB)
        try:
            body = digest_build(cur, hl)
        finally:
            for c in (cur, hl):
                if c:
                    try:
                        c.close()
                    except Exception:
                        pass
        with _digest_lock:
            con.execute("INSERT OR IGNORE INTO digests(day, made_at, body) VALUES(?,?,?)",
                        (day, now(), json.dumps(body, ensure_ascii=False, separators=(",", ":"))))
            # Старше тридцати выпусков — вместе с лайками и комментариями.
            old = [r[0] for r in con.execute(
                "SELECT id FROM digests ORDER BY day DESC LIMIT -1 OFFSET ?", (DIGEST_KEEP,))]
            for did in old:
                con.execute("DELETE FROM digest_tr WHERE comment_id IN "
                            "(SELECT id FROM digest_comments WHERE digest_id=?)", (did,))
                con.execute("DELETE FROM digest_likes WHERE digest_id=?", (did,))
                con.execute("DELETE FROM digest_views WHERE digest_id=?", (did,))
                con.execute("DELETE FROM digest_comments WHERE digest_id=?", (did,))
                con.execute("DELETE FROM digests WHERE id=?", (did,))
            con.commit()
        sys.stderr.write(f"[api] digest {day} made\n")
        return True
    finally:
        con.close()


# Автопостинг в Telegram-канал: свежий выпуск картинкой с подписью, раз в
# день, сразу как он собран. Бот — админ канала. Пустой WHALE_DIGEST_CHANNEL
# выключает постинг. Картинку рисует wt_digest_img (Pillow); без Pillow
# в канал уходит тот же выпуск текстом — пост не пропадает.
DIGEST_CHANNEL = os.environ.get("WHALE_DIGEST_CHANNEL", "@WalletTrackerOfficial").strip()
# Канал — только на английском: язык не настраивается (переменной окружения
# нет), картинки и подпись к посту всегда по-английски.
DIGEST_CHANNEL_LANG = "en"
# Не вышло (Telegram не ответил, бот не админ) — снова через десять минут,
# но не больше шести попыток за выпуск: дальше ошибка не случайная.
DIGEST_CHANNEL_RETRY = 600
DIGEST_CHANNEL_TRIES = 6


def digest_upgrade_today() -> bool:
    """Сегодняшний выпуск в старом формате (до v3) — пересобрать в полный.

    Так бывает один раз — в день, когда сервер обновили после полудня: выпуск
    уже вышел коротким, а в канал и в приложение должен попасть полный.
    Лайки, просмотры и комментарии остаются — меняется только содержимое."""
    con = _digest_con()
    if not con:
        return False
    try:
        day = time.strftime("%Y-%m-%d", london_now())
        row = con.execute("SELECT body FROM digests WHERE day=?", (day,)).fetchone()
        if not row:
            return False
        try:
            v = int((json.loads(row[0]) or {}).get("v") or 1)
        except (ValueError, TypeError):
            v = 1
        if v >= 3:
            return False
        with _pub_lock:
            if _pub["data"] is None:
                return False
        cur, hl = open_db(DB), open_db(HL_DB)
        try:
            body = digest_build(cur, hl)
        finally:
            for c in (cur, hl):
                if c:
                    try:
                        c.close()
                    except Exception:
                        pass
        with _digest_lock:
            con.execute("UPDATE digests SET body=? WHERE day=?",
                        (json.dumps(body, ensure_ascii=False, separators=(",", ":")), day))
            con.commit()
        sys.stderr.write(f"[api] digest {day} пересобран в полный (v3)\n")
        return True
    finally:
        con.close()


def digest_channel_post() -> bool:
    """Свежий выпуск — в канал, если он там ещё не появился. True — опубликован."""
    if not DIGEST_CHANNEL or not BOT_TOKEN:
        return False
    con = _digest_con()
    if not con:
        return False
    try:
        row = con.execute("SELECT day, body FROM digests ORDER BY day DESC LIMIT 1").fetchone()
        if not row:
            return False
        day = row[0]
        # Только сегодняшний (по Лондону) выпуск: после простоя сервера
        # вчерашний в канал задним числом не уходит.
        if day != time.strftime("%Y-%m-%d", london_now()):
            return False
        done = con.execute("SELECT ok, tries, at FROM digest_channel WHERE day=?", (day,)).fetchone()
        if done and (done[0] or done[1] >= DIGEST_CHANNEL_TRIES or now() - done[2] < DIGEST_CHANNEL_RETRY):
            return False
        try:
            body = json.loads(row[1])
        except ValueError:
            return False
        body["to"] = body.get("to") or now()
        cap = dgi.caption(body, DIGEST_CHANNEL_LANG)
        try:
            # Весь выпуск — альбомом: обложка и страницы по разделам.
            pages = dgi.render_album(body, DIGEST_CHANNEL_LANG)
        except Exception as e:  # noqa: BLE001 — шрифт, Pillow: текстом
            sys.stderr.write(f"[api] канал: картинки не нарисовались: {e}\n")
            pages = []
        png = pages[0] if pages else None
        if len(pages) > 1:
            ok = tg_send_album(DIGEST_CHANNEL, pages, cap, f"wallet-tracker-digest-{day}")
        elif png:
            ok = tg_send_document(DIGEST_CHANNEL, f"wallet-tracker-digest-{day}.png", png, cap, "sendPhoto", "photo")
        else:
            ok = tg_api("sendMessage", {"chat_id": DIGEST_CHANNEL, "text": cap,
                                        "disable_web_page_preview": True}) is not None
        con.execute("INSERT INTO digest_channel(day, at, ok, tries) VALUES(?,?,?,1) "
                    "ON CONFLICT(day) DO UPDATE SET at=excluded.at, ok=excluded.ok, tries=tries+1",
                    (day, now(), 1 if ok else 0))
        con.commit()
        sys.stderr.write(f"[api] канал {DIGEST_CHANNEL}: выпуск {day} {'опубликован' if ok else 'не ушёл'}"
                         f"{'' if png else ' (текстом — нет Pillow)'}\n")
        return ok
    finally:
        con.close()


def digest_refresher() -> None:
    """Раз в минуту: наступили новые сутки — собрать выпуск и выложить в канал."""
    time.sleep(90)  # дать общему кэшу и разлокам собраться после запуска
    while True:
        try:
            digest_make()
        except Exception as e:  # noqa: BLE001
            sys.stderr.write(f"[api] digest failed: {e}\n")
        try:
            digest_upgrade_today()
        except Exception as e:  # noqa: BLE001
            sys.stderr.write(f"[api] digest upgrade failed: {e}\n")
        try:
            digest_channel_post()
        except Exception as e:  # noqa: BLE001
            sys.stderr.write(f"[api] digest channel failed: {e}\n")
        time.sleep(60)


def digest_list(chat: str) -> dict:
    """Последние выпуски: содержимое, лайки, просмотры, число комментариев, свой лайк."""
    con = _digest_con()
    if not con:
        return {"ok": False, "error": "db"}
    try:
        rows = con.execute(
            "SELECT d.id, d.day, d.made_at, d.body, "
            "(SELECT COUNT(*) FROM digest_likes l WHERE l.digest_id=d.id) likes, "
            "(SELECT COUNT(*) FROM digest_comments c WHERE c.digest_id=d.id) comments, "
            "(SELECT COUNT(*) FROM digest_views v WHERE v.digest_id=d.id) views, "
            "EXISTS(SELECT 1 FROM digest_likes l WHERE l.digest_id=d.id AND l.chat_id=?) liked "
            "FROM digests d ORDER BY d.day DESC LIMIT ?", (chat or "", DIGEST_KEEP)).fetchall()
        items = []
        for r in rows:
            try:
                body = json.loads(r["body"])
            except (TypeError, ValueError):
                continue
            items.append({"id": r["id"], "day": r["day"], "at": r["made_at"], **body,
                          "likes": r["likes"], "comments": r["comments"], "views": r["views"],
                          "liked": bool(r["liked"])})
        muted = bool(chat) and bool(con.execute("SELECT 1 FROM digest_mute WHERE chat_id=?", (chat,)).fetchone())
        notify = bool(chat) and bool(con.execute("SELECT 1 FROM digest_subs WHERE chat_id=?", (chat,)).fetchone())
        return {"ok": True, "items": items, "muted": muted, "notify": notify,
                "mod": bool(chat) and chat == OWNER_CHAT_ID}
    finally:
        con.close()


def digest_comments(chat: str, did: int, before: int = 0) -> dict:
    """Комментарии выпуска, новые снизу; страница — до `before` (id)."""
    con = _digest_con()
    if not con:
        return {"ok": False, "error": "db"}
    try:
        q = ("SELECT id, chat_id, name, text, at, anon FROM digest_comments WHERE digest_id=? "
             + ("AND id<? " if before > 0 else "") + "ORDER BY id DESC LIMIT ?")
        args = (did, before, DIGEST_COMMENTS_PAGE + 1) if before > 0 else (did, DIGEST_COMMENTS_PAGE + 1)
        rows = con.execute(q, args).fetchall()
        more = len(rows) > DIGEST_COMMENTS_PAGE
        rows = rows[:DIGEST_COMMENTS_PAGE]
        return {"ok": True, "more": more, "items": [
            # Анонимный — без имени для всех, включая владельца: имя не
            # уходит с сервера вовсе. chat_id остаётся в базе — без него не
            # удалить свой комментарий и не посчитать лимиты.
            {"id": r["id"], "name": "" if r["anon"] else r["name"], "anon": bool(r["anon"]),
             "text": r["text"], "at": r["at"], "mine": bool(chat) and r["chat_id"] == chat}
            for r in reversed(rows)]}
    finally:
        con.close()


# Перевод комментария на язык читателя. Сначала Google Translate (открытый
# адрес без ключа — лучше держит тикеры и сленг), при отказе — MyMemory.
# Перевод пишется в базу: каждый комментарий переводится на каждый язык один
# раз, сколько бы людей ни нажало «Перевести».
DIGEST_TR_LANGS = {"en", "ru", "uk", "vi", "ko", "zh", "ja", "es", "pt", "fr", "de", "tr", "hi", "id", "ar", "pl"}


def _tr_google(text: str, lang: str) -> tuple[str, str] | None:
    tl = "zh-CN" if lang == "zh" else lang
    url = ("https://translate.googleapis.com/translate_a/single?client=gtx&sl=auto&dt=t&tl="
           + tl + "&q=" + urllib.parse.quote(text))
    r = get_json(url, 10)
    if not isinstance(r, list) or not r or not isinstance(r[0], list):
        return None
    out = "".join(part[0] for part in r[0] if isinstance(part, list) and part and isinstance(part[0], str))
    src = r[2] if len(r) > 2 and isinstance(r[2], str) else ""
    return (out, src.split("-")[0]) if out else None


_TICKER_RE = re.compile(r"(?<![$\w])([A-Z][A-Z0-9]{1,9})(?!\w)")


def _tr_mymemory(text: str, lang: str) -> tuple[str, str] | None:
    """MyMemory переводит тикеры как слова («CAKE» → «ТОРТ»). Тикер со знаком
    доллара он не трогает, поэтому на время перевода знак дописывается, а
    потом снимается. Текст уже на языке читателя MyMemory переводить
    отказывается — это и есть ответ «тот же язык»."""
    added = set(_TICKER_RE.findall(text))
    guarded = _TICKER_RE.sub(r"$\1", text)
    tl = "zh-CN" if lang == "zh" else lang
    url = ("https://api.mymemory.translated.net/get?langpair=autodetect|" + tl
           + "&q=" + urllib.parse.quote(guarded))
    r = get_json(url, 10) or {}
    if "DISTINCT LANGUAGES" in str(r.get("responseDetails") or ""):
        return text, lang
    d = r.get("responseData") or {}
    out = d.get("translatedText")
    if str(r.get("responseStatus")) != "200" or not isinstance(out, str) or not out:
        return None
    out = html.unescape(out)
    for tk in added:
        out = re.sub(r"\$" + re.escape(tk) + r"(?!\w)", tk, out, flags=re.I)
    return out, str(d.get("detectedLanguage") or "").split("-")[0]


def digest_translate(cid: int, lang: str) -> dict:
    """{ok, text, src, same} — same: комментарий уже на языке читателя."""
    if lang not in DIGEST_TR_LANGS:
        return {"ok": False, "error": "bad_lang"}
    con = _digest_con()
    if not con:
        return {"ok": False, "error": "db"}
    try:
        hit = con.execute("SELECT text, src FROM digest_tr WHERE comment_id=? AND lang=?", (cid, lang)).fetchone()
        if hit:
            return {"ok": True, "text": hit["text"], "src": hit["src"], "same": hit["src"] == lang}
        row = con.execute("SELECT text FROM digest_comments WHERE id=?", (cid,)).fetchone()
        if not row:
            return {"ok": False, "error": "not_found"}
        got = _tr_google(row["text"], lang) or _tr_mymemory(row["text"], lang)
        if not got:
            return {"ok": False, "error": "unavailable"}
        text, src = got
        with _digest_lock:
            con.execute("INSERT OR REPLACE INTO digest_tr(comment_id, lang, text, src) VALUES(?,?,?,?)",
                        (cid, lang, text, src))
            con.commit()
        return {"ok": True, "text": text, "src": src, "same": src == lang}
    finally:
        con.close()


# Снимок графика: приложение рисует его само (canvas), бот присылает в чат —
# оттуда его пересылают друзьям и в каналы. Подпись с монетой и ботом.
# Не чаще CHART_SNAP_HOUR раз в час на человека; только PNG разумного размера.
CHART_SNAP_MAX = 4 * 1024 * 1024
CHART_SNAP_HOUR = 20
_snap_hits: dict = {}
_snap_lock = threading.Lock()


def _png_wh(data: bytes) -> tuple[int, int] | None:
    """Ширина и высота из заголовка PNG; не PNG — None."""
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        return None
    return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")


def chart_snap(chat: str, body: dict) -> dict:
    try:
        data = base64.b64decode(str(body.get("png") or "").split(",", 1)[-1], validate=True)
    except (ValueError, TypeError):
        return {"ok": False, "error": "bad_image"}
    wh = _png_wh(data)
    if not wh or len(data) > 3 * 1024 * 1024 or not (200 <= wh[0] <= 4000 and 200 <= wh[1] <= 4000):
        return {"ok": False, "error": "bad_image"}
    t = time.monotonic()
    with _snap_lock:
        seq = [x for x in _snap_hits.get(chat, ()) if t - x < 3600]
        if len(seq) >= CHART_SNAP_HOUR:
            return {"ok": False, "error": "rate"}
        seq.append(t)
        _snap_hits[chat] = seq
    title = re.sub(r"[\x00-\x1f\x7f<>]", "", str(body.get("title") or ""))[:60]
    caption = f"📈 {title}\n@WalletTrackerAppBot" if title else "@WalletTrackerAppBot"
    ok = tg_send_document(chat, "chart.png", data, caption, "sendPhoto", "photo")
    return {"ok": ok} if ok else {"ok": False, "error": "send"}


def tg_send_document(chat: str, name: str, data: bytes, caption: str = "", method: str = "sendDocument",
                     field: str = "document") -> bool:
    """sendDocument (или sendPhoto) файлом из памяти: multipart собираем сами —
    без библиотек."""
    if not BOT_TOKEN:
        return False
    edge = "----wt" + secrets.token_hex(12)
    parts = [f'--{edge}\r\nContent-Disposition: form-data; name="chat_id"\r\n\r\n{chat}\r\n'.encode()]
    if caption:
        parts.append(f'--{edge}\r\nContent-Disposition: form-data; name="caption"\r\n\r\n{caption}\r\n'.encode())
    parts.append(f'--{edge}\r\nContent-Disposition: form-data; name="{field}"; filename="{name}"\r\n'
                 f'Content-Type: image/png\r\n\r\n'.encode() + data + b"\r\n")
    parts.append(f"--{edge}--\r\n".encode())
    req = urllib.request.Request(f"https://api.telegram.org/bot{BOT_TOKEN}/{method}", data=b"".join(parts),
                                 headers={"Content-Type": f"multipart/form-data; boundary={edge}"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            out = json.loads(r.read().decode())
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError, OSError) as e:
        sys.stderr.write(f"[api] {method}: {e}\n")
        return False
    if not isinstance(out, dict) or not out.get("ok"):
        sys.stderr.write(f"[api] {method}: {str(out)[:200]}\n")
        return False
    return True


def tg_send_album(chat: str, pages: list, caption: str, stem: str) -> bool:
    """sendMediaGroup: до десяти фото одним альбомом, подпись — у первого."""
    if not BOT_TOKEN or not pages:
        return False
    edge = "----wt" + secrets.token_hex(12)
    media = [{"type": "photo", "media": f"attach://p{i}", **({"caption": caption} if i == 0 and caption else {})}
             for i in range(len(pages[:10]))]
    parts = [f'--{edge}\r\nContent-Disposition: form-data; name="chat_id"\r\n\r\n{chat}\r\n'.encode(),
             f'--{edge}\r\nContent-Disposition: form-data; name="media"\r\n\r\n'.encode()
             + json.dumps(media, ensure_ascii=False).encode() + b"\r\n"]
    for i, data in enumerate(pages[:10]):
        parts.append(f'--{edge}\r\nContent-Disposition: form-data; name="p{i}"; filename="{stem}-{i + 1}.png"\r\n'
                     f'Content-Type: image/png\r\n\r\n'.encode() + data + b"\r\n")
    parts.append(f"--{edge}--\r\n".encode())
    req = urllib.request.Request(f"https://api.telegram.org/bot{BOT_TOKEN}/sendMediaGroup", data=b"".join(parts),
                                 headers={"Content-Type": f"multipart/form-data; boundary={edge}"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            out = json.loads(r.read().decode())
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError, OSError) as e:
        sys.stderr.write(f"[api] sendMediaGroup: {e}\n")
        return False
    if not isinstance(out, dict) or not out.get("ok"):
        sys.stderr.write(f"[api] sendMediaGroup: {str(out)[:200]}\n")
        return False
    return True


def _dg_name(user: dict) -> str:
    """Имя автора так, как его показывает Telegram. Без управляющих символов
    и не длиннее сорока: имя — не место для второго комментария."""
    name = " ".join(x for x in (user.get("first") or "", user.get("last") or "") if x).strip()
    if not name and user.get("username"):
        name = "@" + user["username"]
    name = re.sub(r"[\x00-\x1f\x7f\u200b-\u200f\u202a-\u202e]", "", name)[:40].strip()
    return name or f"User {str(user.get('id') or '')[-4:]}"


def digest_act(user: dict, kind: str, body: dict) -> dict:
    """Лайк, комментарий, удаление комментария. user — из подписи Telegram."""
    chat = user.get("id") or ""
    if not chat:
        return {"ok": False, "error": "no_user"}
    con = _digest_con()
    if not con:
        return {"ok": False, "error": "db"}
    try:
        with _digest_lock:
            # Просмотр — человек раскрыл выпуск. Каждый считается один раз:
            # раскрыл трижды — всё равно один просмотр.
            # Присылать ли в Telegram, что вышел новый выпуск. Рассылает бот
            # (lifecycle.cpp) — по этой таблице.
            if kind == "notify":
                if body.get("on"):
                    con.execute("INSERT OR IGNORE INTO digest_subs(chat_id, at) VALUES(?,?)", (chat, now()))
                else:
                    con.execute("DELETE FROM digest_subs WHERE chat_id=?", (chat,))
                con.commit()
                return {"ok": True, "notify": bool(body.get("on"))}
            if kind == "view":
                did = int(body.get("id") or 0)
                if not con.execute("SELECT 1 FROM digests WHERE id=?", (did,)).fetchone():
                    return {"ok": False, "error": "not_found"}
                con.execute("INSERT OR IGNORE INTO digest_views(digest_id, chat_id, at) VALUES(?,?,?)", (did, chat, now()))
                con.commit()
                n = con.execute("SELECT COUNT(*) FROM digest_views WHERE digest_id=?", (did,)).fetchone()[0]
                return {"ok": True, "views": n}
            if kind == "like":
                did = int(body.get("id") or 0)
                if not con.execute("SELECT 1 FROM digests WHERE id=?", (did,)).fetchone():
                    return {"ok": False, "error": "not_found"}
                if con.execute("SELECT 1 FROM digest_likes WHERE digest_id=? AND chat_id=?", (did, chat)).fetchone():
                    con.execute("DELETE FROM digest_likes WHERE digest_id=? AND chat_id=?", (did, chat))
                    liked = False
                else:
                    con.execute("INSERT INTO digest_likes(digest_id, chat_id, at) VALUES(?,?,?)", (did, chat, now()))
                    liked = True
                con.commit()
                n = con.execute("SELECT COUNT(*) FROM digest_likes WHERE digest_id=?", (did,)).fetchone()[0]
                return {"ok": True, "liked": liked, "likes": n}
            if kind == "comment":
                did = int(body.get("id") or 0)
                if not con.execute("SELECT 1 FROM digests WHERE id=?", (did,)).fetchone():
                    return {"ok": False, "error": "not_found"}
                if con.execute("SELECT 1 FROM digest_mute WHERE chat_id=?", (chat,)).fetchone():
                    return {"ok": False, "error": "muted"}
                text = str(body.get("text") or "")
                text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f\u202a-\u202e]", "", text)
                text = re.sub(r"\n{3,}", "\n\n", text).strip()
                if not text:
                    return {"ok": False, "error": "empty"}
                if len(text) > DIGEST_COMMENT_MAX:
                    return {"ok": False, "error": "too_long", "max": DIGEST_COMMENT_MAX}
                # Ссылки закрыты целиком: под рыночной сводкой они почти всегда
                # ведут на «сигнальные каналы» и фальшивые раздачи.
                if _LINK_RE.search(text):
                    return {"ok": False, "error": "links"}
                t = now()
                last = con.execute("SELECT MAX(at) FROM digest_comments WHERE chat_id=?", (chat,)).fetchone()[0] or 0
                if t - last < DIGEST_COMMENT_GAP_S:
                    return {"ok": False, "error": "too_fast", "wait": DIGEST_COMMENT_GAP_S - (t - last)}
                day_n = con.execute("SELECT COUNT(*) FROM digest_comments WHERE chat_id=? AND at>?",
                                    (chat, t - 86400)).fetchone()[0]
                if day_n >= DIGEST_COMMENT_DAY:
                    return {"ok": False, "error": "day_limit", "max": DIGEST_COMMENT_DAY}
                anon = bool(body.get("anon"))
                # Анонимно — имя не пишется даже в базу.
                name = "" if anon else _dg_name(user)
                cid = con.execute(
                    "INSERT INTO digest_comments(digest_id, chat_id, name, text, at, anon) VALUES(?,?,?,?,?,?)",
                    (did, chat, name, text, t, int(anon))).lastrowid
                con.commit()
                return {"ok": True, "item": {"id": cid, "name": name, "anon": anon, "text": text, "at": t, "mine": True}}
            if kind == "uncomment":
                cid = int(body.get("cid") or 0)
                row = con.execute("SELECT chat_id FROM digest_comments WHERE id=?", (cid,)).fetchone()
                if not row:
                    return {"ok": False, "error": "not_found"}
                mod = chat == OWNER_CHAT_ID
                if row["chat_id"] != chat and not mod:
                    return {"ok": False, "error": "forbidden"}
                con.execute("DELETE FROM digest_tr WHERE comment_id=?", (cid,))
                con.execute("DELETE FROM digest_comments WHERE id=?", (cid,))
                # Владелец может заодно закрыть автору комментарии — за спам,
                # скам и оскорбления, как сказано в условиях.
                if mod and body.get("mute") and row["chat_id"] != chat:
                    con.execute("INSERT OR IGNORE INTO digest_mute(chat_id, at) VALUES(?,?)", (row["chat_id"], now()))
                con.commit()
                return {"ok": True}
        return {"ok": False, "error": "bad_kind"}
    finally:
        con.close()


def mutate(chat: str, kind: str, body: dict) -> dict:
    if not chat:
        return {"ok": False, "error": "no_user"}
    con = open_db(DB, write=True)
    if not con:
        return {"ok": False, "error": "db_missing"}
    try:
        # Удаление — единственная операция, которой пользователь не нужен:
        # заводить строку, чтобы через три команды её стереть, незачем, а при
        # обрыве между вставкой и удалением остался бы пустой профиль.
        if kind != "forget":
            con.execute("INSERT OR IGNORE INTO users(chat_id, language, threshold_nanos, created_at) VALUES(?,?,?,?)",
                        (chat, "ru", 100000000000, now()))
        if kind == "add":
            raw = (body.get("addr") or "").strip()
            addr, shown = wallet_key(raw)
            # Для добавления строчная форма base58 не годится: настоящее
            # написание из неё уже не восстановить.
            if not addr or (is_btc_key(addr) and not btc_addr(raw)):
                return {"ok": False, "error": "bad_addr"}
            name = (body.get("name") or "").strip()[:64] or short_addr(shown)
            # Бан кошелька в боте действует для всех, значит и здесь.
            # Раньше через мини-апп забаненного кита можно было вернуть.
            if wallet_banned(con, addr):
                return {"ok": False, "error": "banned"}
            n = con.execute("SELECT COUNT(*) FROM user_whales WHERE user_id=?", (chat,)).fetchone()[0]
            # Лимит подписки. Раньше он только СООБЩАЛСЯ фронту в load_me,
            # а на запись не проверялся — бесплатный аккаунт добавлял сколько
            # угодно кошельков в обход премиума.
            lim = wallet_limit(con, chat)
            if n >= lim:
                return {"ok": False, "error": "limit", "limit": lim}
            con.execute("INSERT OR IGNORE INTO whale_addresses(address) VALUES(?)", (addr,))
            wid = con.execute("SELECT id FROM whale_addresses WHERE address=?", (addr,)).fetchone()[0]
            exists = con.execute(
                "SELECT 1 FROM user_whales WHERE user_id=? AND whale_id=?", (chat, wid)
            ).fetchone()
            if exists:
                return {"ok": False, "error": "dup"}
            first = n == 0
            con.execute(
                "INSERT INTO user_whales(user_id,whale_id,label,created_at,is_primary) VALUES(?,?,?,?,?)",
                (chat, wid, name, now(), 1 if first else 0),
            )
            if is_btc_key(addr):
                btc_remember_case(shown)
        elif kind == "remove":
            addr = wallet_key(body.get("addr") or "")[0]
            row = con.execute("SELECT id FROM whale_addresses WHERE address=?", (addr,)).fetchone()
            if not row:
                return {"ok": False, "error": "missing"}
            con.execute("DELETE FROM user_whales WHERE user_id=? AND whale_id=?", (chat, row[0]))
        elif kind == "rename":
            addr = wallet_key(body.get("addr") or "")[0]
            name = (body.get("name") or "").strip()[:64]
            row = con.execute("SELECT id FROM whale_addresses WHERE address=?", (addr,)).fetchone()
            if not row or not name:
                return {"ok": False, "error": "missing"}
            con.execute(
                "UPDATE user_whales SET label=? WHERE user_id=? AND whale_id=?",
                (name, chat, row[0]),
            )
        elif kind == "forget":
            # Право на забвение. Меню в чате бота больше нет, и удалить свои
            # данные можно только здесь — поэтому список таблиц полный.
            # trial_granted в списке нет намеренно: строка «проба уже
            # выдавалась» — единственное, что переживает удаление. Иначе данные стирались бы ради нового
            # бесплатного премиума, и так по кругу.
            for sql in (
                "DELETE FROM user_whales WHERE user_id=?",
                "DELETE FROM deliveries WHERE chat_id=?",
                "DELETE FROM premium_payments WHERE chat_id=?",
                "DELETE FROM ton_invoices WHERE chat_id=?",
                "DELETE FROM digest_likes WHERE chat_id=?",
                "DELETE FROM digest_views WHERE chat_id=?",
                "DELETE FROM digest_tr WHERE comment_id IN (SELECT id FROM digest_comments WHERE chat_id=?)",
                "DELETE FROM digest_comments WHERE chat_id=?",
                "DELETE FROM digest_mute WHERE chat_id=?",
                "DELETE FROM digest_subs WHERE chat_id=?",
                "DELETE FROM ref_codes WHERE chat_id=?",
                "DELETE FROM token_subs WHERE chat_id=?",
                # Подписка на итоги дня ETF: chat_id и язык сообщений.
                "DELETE FROM etf_day_subs WHERE chat_id=?",
                "DELETE FROM bonus_claims WHERE chat_id=?",
                # Одобренная заявка с биржи остаётся без хозяина: UID уже
                # получил награду, и после удаления данных его не прислать снова.
                "DELETE FROM exch_claims WHERE chat_id=? AND status!='ok'",
                "DELETE FROM partner_claims WHERE chat_id=?",
                "DELETE FROM partner_refs WHERE chat_id=?",
                # Отпечатки адресов, с которых заходил. trial_ip остаётся, как
                # trial_granted: иначе удаление данных открывало бы новую пробу.
                "DELETE FROM ip_seen WHERE chat_id=?",
                "UPDATE exch_claims SET chat_id='' WHERE chat_id=?",
                "DELETE FROM users WHERE chat_id=?",
            ):
                try:
                    con.execute(sql, (chat,))
                except sqlite3.Error:
                    # Таблицы может не быть на старой базе — это не повод
                    # оборвать удаление остального.
                    pass
            # Строки users больше нет — и подписки тоже: память chat_premium
            # не должна пускать ещё PREMIUM_MEMO секунд.
            _premium_memo.pop(chat, None)
            # Адреса, за которыми больше никто не следит, держать незачем.
            con.execute(
                "DELETE FROM whale_addresses WHERE NOT EXISTS "
                "(SELECT 1 FROM user_whales uw WHERE uw.whale_id = whale_addresses.id)"
            )
        elif kind == "alerts_seen":
            # Открыл историю — счётчик обнуляется. Время — последнего алерта,
            # который человек мог увидеть, а не «сейчас»: иначе алерт, пришедший
            # между выгрузкой и нажатием, считался бы прочитанным, не показавшись.
            ensure_alert_cols(con)
            try:
                upto = int(body.get("upto") or 0) // 1000
            except (TypeError, ValueError):
                upto = 0
            upto = min(upto, now()) if upto > 0 else now()
            con.execute("UPDATE users SET alerts_seen_at=MAX(alerts_seen_at, ?) WHERE chat_id=?", (upto, chat))
        elif kind == "alerts_mode":
            tg = body.get("tg")
            if not isinstance(tg, bool):
                return {"ok": False, "error": "bad_value"}
            ensure_alert_cols(con)
            con.execute("UPDATE users SET alert_tg=? WHERE chat_id=?", (1 if tg else 0, chat))
        elif kind == "lang":
            code = str(body.get("lang") or "").strip().lower()
            if code not in LANG_CODES:
                return {"ok": False, "error": "bad_lang"}
            con.execute("UPDATE users SET language=? WHERE chat_id=?", (code, chat))
        elif kind == "threshold":
            try:
                usd_v = float(body.get("usd") or 0)
            except (TypeError, ValueError):
                return {"ok": False, "error": "bad_value"}
            # NaN и бесконечность проходили сравнение `< 50` и падали уже
            # на int(); заодно ставим верхнюю границу бота ($1B).
            if not math.isfinite(usd_v):
                return {"ok": False, "error": "bad_value"}
            if usd_v < MIN_THRESHOLD_USD:
                return {"ok": False, "error": "min"}
            if usd_v > MAX_THRESHOLD_USD:
                return {"ok": False, "error": "max"}
            con.execute(
                "UPDATE users SET threshold_nanos=? WHERE chat_id=?",
                (int(usd_v * NANOS), chat),
            )
        else:
            return {"ok": False, "error": "unknown"}
        con.commit()
        return {"ok": True}
    except Exception as e:
        try:
            con.rollback()
        except Exception:
            pass
        sys.stderr.write(f"[api] запись: {e}\n")
        return {"ok": False, "error": "db_error"}
    finally:
        con.close()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    # Тайм-аут сокета: клиент, что тянет с запросом (Slowloris), не держит
    # поток дольше этого.
    timeout = shield.CONN_TIMEOUT
    # Заголовки и тело уходят двумя записями; с алгоритмом Нейгла на
    # постоянном соединении второе ждёт подтверждения первого (~40 мс на
    # каждый ответ). Без него постоянные соединения от nginx быстрее новых.
    disable_nagle_algorithm = True

    def log_message(self, fmt, *args):
        # Без секретов: подпись Telegram и ключи в журнал не попадают.
        sys.stderr.write("[api] " + shield.redact(fmt % args) + "\n")

    def log_request(self, code="-", size="-"):
        # Удачный общий ответ (_json_public) строкой в журнал не пишем: такие
        # запросы — самые частые (каждое открытие экрана), обращение и так
        # записывает nginx, а здесь при миллионах людей это гигабайты
        # одинаковых строк в journald. Ошибки и всё остальное — как раньше.
        if getattr(self, "_quiet", False):
            self._quiet = False
            # Тихо — только удачное: сбой кодирования (500) всё равно в журнал.
            if code in (200, 304):
                return
        super().log_request(code, size)

    def _shield(self) -> bool:
        """Отказы до разбора запроса. True — ответ уже отправлен."""
        ip = self.client_address[0]
        if shield.bans.banned(ip):
            self.close_connection = True
            self._json(403, {"ok": False, "error": "banned"})
            return True
        if shield.bad_path(self.path):
            self.close_connection = True
            self._json(400, {"ok": False, "error": "bad_path"})
            return True
        return False

    def _fail(self, e: Exception, where: str) -> None:
        """Сбой обработчика: подробности — в журнал, наружу — только номер."""
        if isinstance(e, (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)):
            # Не сбой сервера: человек закрыл приложение или nginx оборвал
            # запрос раньше ответа. Писать «fail» и слать ему 500 — некуда и
            # незачем; в журнал — одна строка: какой адрес не дождались
            # (долгий ответ — повод посмотреть, почему он долгий). Только путь:
            # в строке запроса бывает подпись Telegram.
            self.close_connection = True
            sys.stderr.write(f"[api] {where}: клиент ушёл, не дождавшись ответа: {urlparse(self.path).path[:120]}\n")
            return
        eid = shield.error_id()
        sys.stderr.write(f"[api] {where} fail #{eid}: {type(e).__name__}: {shield.redact(str(e))}\n")
        try:
            self.close_connection = True
            self._json(500, {"ok": False, "error": "server_error", "id": eid})
        except Exception:
            pass

    def _cors(self):
        # Только известные адреса. Раньше стояла звёздочка, и любая страница
        # в интернете могла читать и менять данные из браузера жертвы.
        origin = (self.headers.get("Origin") or "").rstrip("/")
        if origin and origin in ALLOWED_ORIGINS:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Telegram-Init-Data")
            self.send_header("Access-Control-Allow-Methods", "GET,POST,OPTIONS")
            self.send_header("Access-Control-Max-Age", "600")

    def _json_public(self, name: str, obj: dict, store: dict | None = None, keep: int = 0):
        """Ответ, одинаковый для всех (/api/dom, /api/mcap, /api/fng, /api/etf): тот же объект
        из кэша модуля не кодируется заново на каждый запрос (сотня КБ JSON —
        миллисекунды процессора), а у телефона с той же копией (If-None-Match)
        — «304 не изменилось» без тела. Личных данных в таких ответах нет."""
        store = _PUBLIC if store is None else store
        hit = store.get(name)
        if hit is None or hit[0] is not obj:
            try:
                raw = json.dumps(_json_clean(obj), ensure_ascii=False, allow_nan=False).encode()
            except (TypeError, ValueError, RecursionError) as e:
                self._json(500, {"ok": False, "error": f"json:{type(e).__name__}"})
                return
            # mtime=0: те же данные — те же байты, без даты сжатия внутри.
            hit = (obj, raw, f'W/"{hashlib.sha256(raw).hexdigest()[:24]}"', gzip.compress(raw, 6, mtime=0))
            store.pop(name, None)  # свежая — в конец очереди
            store[name] = hit
            while keep and len(store) > keep:
                store.pop(next(iter(store)), None)
        _, raw, tag, gz = hit
        same = tag in [x.strip() for x in (self.headers.get("If-None-Match") or "").split(",")]
        self._quiet = True
        self.send_response(304 if same else 200)
        self._cors()
        self.send_header("ETag", tag)
        # Ответ зависит от Accept-Encoding — общий кэш по пути не должен
        # отдать сжатое тому, кто просил без сжатия.
        self.send_header("Vary", "Accept-Encoding")
        # Копию можно держать, но перед показом — сверить с сервером. Только
        # на телефоне подписчика (private): ответ — для Премиума, и общий
        # кэш по пути (прокси, CDN) не должен хранить его и отдавать другим.
        self.send_header("Cache-Control", "private, no-cache")
        for k, v in shield.SECURITY_HEADERS:
            self.send_header(k, v)
        if same:
            self.end_headers()
            return
        if _wants_gzip(self.headers.get("Accept-Encoding") or ""):
            raw = gz
            # nginx видит готовое сжатие и второй раз не жмёт.
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _json(self, code: int, obj: dict):
        def clean(o):
            if isinstance(o, float):
                if o != o or o in (float("inf"), float("-inf")):
                    return 0.0
                return o
            if isinstance(o, dict):
                return {str(k): clean(v) for k, v in o.items()}
            if isinstance(o, (list, tuple)):
                return [clean(v) for v in o]
            if isinstance(o, (str, int, bool)) or o is None:
                return o
            return str(o)

        try:
            raw = json.dumps(clean(obj), ensure_ascii=False, allow_nan=False).encode()
        except Exception as e:
            raw = json.dumps({"ok": False, "error": f"json:{e}"}).encode()
            code = 500
        self.send_response(code)
        self._cors()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        for k, v in shield.SECURITY_HEADERS:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def _user(self, qs: dict) -> str:
        """Возвращает chat_id только по сошедшейся подписи, иначе пустую
        строку. Прежний хвост `return qs["tg"]` пускал в чужой аккаунт по
        одному номеру в адресе запроса.

        Подпись — только из заголовка. Из адреса (?init=) её больше не берём:
        адрес оседает в журналах nginx, истории браузера и Referer, а подпись
        сутки работает как ключ от аккаунта."""
        init = self.headers.get("X-Telegram-Init-Data") or ""
        # Счётчик запросов и проверка Премиума спрашивают одно и то же — подпись
        # считается один раз на запрос. Помним в пределах той же секунды:
        # соединение живёт дольше запроса, а срок подписи — по часам.
        key = (init, now())
        if getattr(self, "_who", (None, ""))[0] != key:
            parsed = verify_init_data(init)
            self._who = (key, parsed["id"] if parsed else "")
        return self._who[1]

    def _user_full(self, qs: dict) -> dict:
        """Пользователь из подписи целиком: id и имя для комментариев."""
        init = self.headers.get("X-Telegram-Init-Data") or ""
        return verify_init_data(init) or {}

    def _keyed(self) -> bool:
        if not API_KEY:
            return True
        ok = hmac.compare_digest(self.headers.get("X-Api-Key") or "", API_KEY)
        if not ok:
            # Мимо nginx с неверным ключом — серия таких промахов даёт бан.
            # Адрес nginx сюда не попадает: его запросы ключ несут всегда.
            shield.bans.fail(self.client_address[0])
        return ok

    def _peer(self) -> str:
        """Адрес для счётчика запросов.

        nginx собирает X-Forwarded-For как `$proxy_add_x_forwarded_for`, то
        есть ДОПИСЫВАЕТ реальный адрес в конец. Первый элемент прислал сам
        клиент — раньше брали именно его, и лимит снимался подстановкой
        заголовка. Верить можно только последнему.
        """
        # Без ключа запрос мог прийти мимо nginx — тогда X-Forwarded-For
        # написал сам клиент, и верить ему нельзя совсем.
        if not API_KEY:
            return self.client_address[0]
        # С ключом — запрос от нашего nginx: берём адрес, который дописал
        # Google, а не внутренний узел Cloud Run (он один на всех людей).
        return shield.client_ip(self.headers.get("X-Forwarded-For") or "", self.client_address[0])

    def _rate_key(self, qs: dict) -> str:
        """Чей счётчик запросов: человека по подписи Telegram, без неё — адреса.

        Адрес один на всех, когда мини-апп ходит через Cloud Run: nginx там
        видит не телефон, а внутренний узел Google, и его адрес попадает в
        X-Forwarded-For последним. Минутная норма делилась на всех людей
        сразу, и в час наплыва «Добавить кошелёк» отвечал ошибкой.
        """
        chat = self._user(qs)
        return "u:" + chat if chat else self._peer()

    def _body(self, limit: int = 0) -> dict:
        """JSON тела. Длина проверяется до чтения (wt_shield.read_body);
        слишком большое тело — исключение BodyError, ответ 413."""
        raw = shield.read_body(self.rfile, self.headers, limit)
        if not raw:
            return {}
        try:
            got = json.loads(raw.decode("utf-8", "replace") or "{}")
        except (json.JSONDecodeError, RecursionError):
            return {}
        return got if isinstance(got, dict) else {}

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self):
        if self._shield():
            return
        try:
            u = urlparse(self.path)
            qs = parse_qs(u.query)
            path = u.path.rstrip("/") or "/"
            if path not in ("/health", "/api/health"):
                if not self._keyed():
                    self._json(403, {"ok": False, "error": "forbidden"})
                    return
                # Логотипы монет счётчик не тратят: экран с сотней монет
                # съедал бы минутную норму человека одними картинками, а
                # перебор их держит nginx — своим лимитом и кэшем.
                if not path.startswith("/api/logo/") and not _limiter.allow(self._rate_key(qs)):
                    self._json(429, {"ok": False, "error": "rate_limit"})
                    return
            # Без Премиума приложение закрыто — данные только подписчику.
            if path in PAID_PATHS and not chat_premium(self._user(qs)):
                self._json(403, {"ok": False, "error": "premium"})
                return
            if path in ("/health", "/api/health"):
                # Абсолютные пути к базам отсюда убраны: проверка живости не
                # обязана рассказывать наружу устройство файловой системы.
                self._json(200, {
                    "ok": True,
                    "db": os.path.isfile(DB),
                    "hl": os.path.isfile(HL_DB),
                })
                return
            if path == "/api/owner/autotrade":
                if _owner_or_404(self, self._user(qs), path):
                    self._json(200, autotrade.status())
                return
            if path == "/api/owner/autotrade/account":
                # Разворот друга: статистика и история его сделок (только чтение, без ключей).
                if _owner_or_404(self, self._user(qs), path):
                    self._json(200, autotrade.account_detail((qs.get("id", [""])[0] or "")[:16]))
                return
            if path == "/api/owner/autotrade/trader":
                # Разворот трейдера: всё о нём — отбор, снимок счёта, профиль Hyperliquid, наши сделки (только чтение).
                if _owner_or_404(self, self._user(qs), path):
                    self._json(200, autotrade.trader_detail((qs.get("wallet", [""])[0] or "")[:64]))
                return
            if path in ("/bootstrap", "/api/bootstrap", "/api/me"):
                who = verify_init_data(self.headers.get("X-Telegram-Init-Data") or "")
                chat = who["id"] if who else ""
                # Первое открытие приложения — неделя премиума в подарок.
                # Выгрузка в памяти собрана ещё без неё, поэтому её сбрасываем.
                peer = self._peer()
                gift = grant_trial(chat, who.get("lang", ""), peer) if who else False
                bonus = 0
                if gift:
                    # Пришёл по приглашению — к неделе ещё REF_DAYS дней.
                    bonus = apply_referral(chat, who.get("start", ""))
                    # Пришёл по ссылке блогера-партнёра — запомнить, от кого.
                    partner_ref(chat, who.get("start", ""))
                    boot_drop(chat)
                    track(chat, "trial")
                if chat:
                    track(chat, "open")
                    ip_note(chat, peer)
                boot = bootstrap_cached(chat)
                boot = for_plan(boot, plan_of(boot))
                if gift:
                    boot = {**boot, "gift": {"days": TRIAL_DAYS + bonus}}
                self._json(200, boot)
                return
            if path in ("/market", "/api/market"):
                # Без подписи Telegram человек неизвестен — значит, без
                # Премиума: приложение покажет замок, данных ему не нужно.
                self._json(200, {"ok": True, "live": True})
                return
            if path in ("/flow", "/api/flow"):
                win = (qs.get("win", ["24"])[0] or "24").strip()
                if win not in FLOW_WINDOWS:
                    self._json(400, {"ok": False, "error": "bad_win"})
                    return
                q = (qs.get("q", [""])[0] or "")[:32]
                side = (qs.get("side", ["all"])[0] or "all").strip()
                if side not in ("all", "in", "out"):
                    side = "all"
                try:
                    offset = int(qs.get("offset", ["0"])[0])
                except (TypeError, ValueError):
                    offset = 0
                cur = open_db(DB)
                if not cur:
                    self._json(200, {"ok": False, "error": "db"})
                    return
                try:
                    res = flow_search(cur, win, q, offset=offset, side=side)
                    self._json(200, {"ok": True, **res})
                finally:
                    try:
                        cur.close()
                    except Exception:
                        pass
                return
            if path in ("/fund", "/api/fund"):
                ex = (qs.get("ex", [""])[0] or "").strip()
                if ex not in FUND_VENUES:
                    self._json(400, {"ok": False, "error": "bad_venue"})
                    return
                try:
                    offset = int(qs.get("offset", ["0"])[0])
                except (TypeError, ValueError):
                    offset = 0
                try:
                    limit = int(qs.get("limit", [str(FUND_PAGE)])[0])
                except (TypeError, ValueError):
                    limit = FUND_PAGE
                limit = max(1, min(50, limit))
                # Из готовых досок, а не с биржи: они обновляются своим
                # потоком, и листание страниц не должно ходить наружу.
                rows = _FUND_ALL.get(ex) or []
                off = max(0, offset)
                self._json(200, {"ok": True, "ex": ex, "total": len(rows),
                                 "rows": rows[off:off + limit]})
                return
            if path in ("/rot", "/api/rot"):
                win = (qs.get("win", ["24"])[0] or "24").strip()
                if win not in ROT_WINDOWS:
                    self._json(400, {"ok": False, "error": "bad_win"})
                    return
                try:
                    offset = int(qs.get("offset", ["0"])[0])
                except (TypeError, ValueError):
                    offset = 0
                try:
                    limit = int(qs.get("limit", [str(ROT_COINS)])[0])
                except (TypeError, ValueError):
                    limit = ROT_COINS
                limit = max(1, min(60, limit))
                # Из готовых столбцов, а не из базы: они пересобираются вместе
                # с общим кэшем, и листание страниц не должно его дублировать.
                cols = _ROT_ALL.get(win) or {}
                src = cols.get("src") or []
                dst = cols.get("dst") or []
                self._json(200, {
                    "ok": True,
                    "win": win,
                    "src": rot_page(src, offset, limit),
                    "dst": rot_page(dst, offset, limit),
                    "msrc": len(src),
                    "mdst": len(dst),
                })
                return
            if path in ("/ls", "/api/ls"):
                win = (qs.get("win", ["24"])[0] or "24").strip()
                if win not in FLOW_WINDOWS:
                    self._json(400, {"ok": False, "error": "bad_win"})
                    return
                q = (qs.get("q", [""])[0] or "")[:32]
                side = (qs.get("side", ["all"])[0] or "all").strip()
                if side not in ("all", "in", "out"):
                    side = "all"
                cls = (qs.get("cls", ["crypto"])[0] or "crypto").strip()
                if cls not in ("crypto", "rwa", "all"):
                    cls = "crypto"
                try:
                    offset = int(qs.get("offset", ["0"])[0])
                except (TypeError, ValueError):
                    offset = 0
                hl = open_db(HL_DB)
                try:
                    self._json(200, {"ok": True,
                                     **ls_search(hl, win, q, offset=offset, side=side, cls=cls)})
                finally:
                    if hl:
                        try:
                            hl.close()
                        except Exception:
                            pass
                return
            if path in ("/deals", "/api/deals"):
                a = (qs.get("addr", [""])[0] or "").strip().lower()
                if not ADDR_RE.match(a):
                    self._json(400, {"ok": False, "error": "bad_addr"})
                    return
                venue = "perp" if qs.get("venue", ["spot"])[0] == "perp" else "spot"
                try:
                    n = int(qs.get("n", ["10"])[0])
                except (TypeError, ValueError):
                    n = 10
                n = max(1, min(DEALS_MAX, n))
                cur = open_db(DB)
                if not cur:
                    self._json(200, {"ok": False, "error": "db"})
                    return
                hl = open_db(HL_DB) if venue == "perp" else None
                try:
                    deals = cached_small(
                        _DEALS, (a, venue, n), SMALL_TTL,
                        lambda: wallet_deals(cur, hl, a, venue, n),
                    )
                    self._json(200, {"ok": True, "addr": a, "venue": venue, "deals": deals})
                finally:
                    for c in (cur, hl):
                        if c:
                            try:
                                c.close()
                            except Exception:
                                pass
                return
            if path in ("/token", "/api/token"):
                cur = open_db(DB)
                if not cur:
                    self._json(200, {"ok": False, "error": "db"})
                    return
                try:
                    a = (qs.get("addr", [""])[0] or "").strip().lower()
                    if not re.fullmatch(r"0x[0-9a-f]{40}", a):
                        self._json(400, {"ok": False, "error": "bad_addr"})
                        return
                    hist = cached_small(_TOKEN_HIST, a, SMALL_TTL,
                                        lambda: token_series(cur, a))
                    self._json(200, {"ok": True, "addr": a, "hist": hist})
                finally:
                    try:
                        cur.close()
                    except Exception:
                        pass
                return
            if path in ("/wallet", "/api/wallet"):
                chat = self._user(qs)
                if not chat:
                    self._json(403, {"ok": False, "error": "forbidden"})
                    return
                cur = open_db(DB)
                if not cur:
                    self._json(200, {"ok": False, "error": "db"})
                    return
                hl = open_db(HL_DB)  # результат сделок — из нашей базы, не из Hyperliquid
                try:
                    w_addr = (qs.get("addr", [""])[0] or "")
                    self._json(200, cached_small(
                        _WALLET, (chat, w_addr.strip().lower()), WALLET_TTL,
                        lambda: wallet_live(cur, chat, w_addr, hl),
                    ))
                finally:
                    for c in (cur, hl):
                        if c:
                            try:
                                c.close()
                            except Exception:
                                pass
                return
            if path in ("/fng", "/api/fng"):
                # Один ответ для всех, меняется раз в полчаса: готовые байты и ETag.
                self._json_public("fng", wt_fng.fng_data())
                return
            if path in ("/halving", "/api/halving"):
                # Карточка внизу меню у всех — самый частый запрос приложения.
                # Удачный ответ строкой в journald не пишем (обращение пишет
                # nginx); «нет данных» — в журнал, как и раньше.
                rep = halving.reply()
                self._quiet = rep.get("ok") is True
                self._json(200, rep)
                return
            if path.startswith("/api/logo/bsc/"):
                url, ttl = bsc_logo(path[len("/api/logo/bsc/"):])
                self.send_response(302 if url else 404)
                if url:
                    self.send_header("Location", url)
                self.send_header("Cache-Control", f"public, max-age={ttl}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if path in ("/bsc/exflow", "/api/bsc/exflow"):
                self._json(200, bscx_flow())
                return
            if path in ("/btc/flow", "/api/btc/flow"):
                self._json(200, btc_flow())
                return
            if path in ("/btc/big", "/api/btc/big"):
                try:
                    mn = float(qs.get("min", ["0.2"])[0])
                    # Целые — целыми: ключ кэша и ответ одинаковы для «1» и
                    # «1.0». nan и inf отсюда выходят ошибкой — и порогом 0,2.
                    mn = int(mn) if mn == int(mn) else mn
                except (TypeError, ValueError, OverflowError):
                    mn = 0.2
                bwin = qs.get("win", ["24h"])[0]
                self._json(200, btc_big(bwin, qs.get("side", ["buy"])[0], mn, qs.get("ex", [""])[0]))
                return
            if path in ("/btc/rank", "/api/btc/rank"):
                try:
                    days = int(qs.get("win", ["30"])[0])
                except (TypeError, ValueError):
                    days = 30
                self._json(200, btc_rank(days))
                return
            if path in ("/btc/wallet", "/api/btc/wallet"):
                a = (qs.get("addr", [""])[0] or "").strip()
                # Bech32 пишут и заглавными — в базе адрес строчными.
                if a[:3].lower() == "bc1":
                    a = a.lower()
                # Из «Моих кошельков» base58 может прийти строчными — так он
                # лежит в user_whales; настоящее написание — в btc_case.
                # Bech32 строчными и так настоящий — в базу за ним не ходим.
                if not BTC_ADDR_RE.match(a) or (a == a.lower() and not a.startswith("bc1")):
                    a = btc_cases([a.lower()]).get(a.lower(), a)
                if not BTC_ADDR_RE.match(a):
                    self._json(400, {"ok": False, "error": "bad_addr"})
                    return
                self._json(200, btc_wallet(a))
                return
            if path in ("/dom", "/api/dom", "/mcap", "/api/mcap"):
                dom = path.endswith("/dom")
                self._json_public("dom" if dom else "mcap", dom_data() if dom else mcap_data())
                return
            if path in ("/etf", "/api/etf"):
                # Самый большой общий ответ (все дни с января 2024 по каждому
                # фонду): готовые байты и ETag, как у /api/dom — не кодируется
                # заново на каждый запрос, телефону с той же копией — 304.
                self._json_public("etf", etf_data())
                return
            if path in ("/liqcoins", "/api/liqcoins"):
                self._json(200, liq_coins())
                return
            if path == "/api/chart/liqs":
                try:
                    step = int(qs.get("step", ["3600"])[0])
                except ValueError:
                    step = 3600
                self._json(200, chart_liqs(qs.get("sym", [""])[0], step))
                return
            if path == "/api/chart/whales":
                self._json(200, chart_whales(qs.get("coin", [""])[0]))
                return
            if path == "/api/chart/state":
                chat = self._user(qs)
                self._json(200, chart_state_get(chat, qs.get("sym", [""])[0]) if chat else {"ok": False, "error": "unauthorized"})
                return
            if path == "/api/etfwatch":
                chat = self._user(qs)
                self._json(200, etfd_get(chat) if chat else {"ok": False, "error": "unauthorized"})
                return
            if path == "/api/pxalert/list":
                chat = self._user(qs)
                self._json(200, pxa_list(chat) if chat else {"ok": False, "error": "unauthorized"})
                return
            if path in ("/oihist", "/api/oihist"):
                self._json(200, oi_hist(qs.get("sym", ["BTC"])[0], qs.get("range", ["7d"])[0]))
                return
            if path in ("/calendar", "/api/calendar"):
                self._json(200, calendar_data())
                return
            if path in ("/markets", "/api/markets"):
                # Одинаковый для всех подписчиков: кодируется раз на ответ, ETag и
                # «304», только на телефоне подписчика (private); удачный — без
                # строки в журнале. «Нет данных» — в журнал: источники молчат.
                rep = markets_data()
                if rep.get("ok") is True:
                    self._json_public("markets", rep)
                else:
                    self._json(200, rep)
                return
            if path in ("/screener", "/api/screener"):
                # Скринер — один ответ на всех подписчиков: готовые байты, ETag
                # и «304»; сборку запрос не начинает.
                # ?tf=1m,5m — какие таймфреймы фильтруют: модуль только отмечает
                # их нужными (известные), считать их будет фоновая сборка.
                screener_want(qs.get("tf", [""])[0][:120].split(","))
                scr = screener_data()
                if scr.get("ok") is True:
                    self._json_public("screener", scr)
                else:
                    self._json(200, scr)
                return
            if path in ("/markets/candles", "/api/markets/candles"):
                # Дневные свечи для мини-графика — из памяти модуля, один
                # объект, пока не поменялись: готовые байты, ETag и «304».
                cand = markets_candles()
                if cand.get("ok") is True:
                    self._json_public("markets_candles", cand)
                else:
                    self._json(200, cand)
                return
            if path in ("/liqs", "/api/liqs"):
                self._json(200, liqs_data(qs.get("win", ["24h"])[0], qs.get("sym", [""])[0],
                                          _fnum(qs.get("min", ["0"])[0])))
                return
            if path in ("/options", "/api/options"):
                self._json(200, options_data(qs.get("sym", ["BTC"])[0]))
                return
            if path in ("/liqmap", "/api/liqmap"):
                # Карта одна для всех (монета × окно), меняется с ценой: готовые
                # байты, ETag и «304», как у ETF и доминации. Ошибки — обычным ответом.
                res = liq_map(qs.get("sym", ["BTC"])[0], (qs.get("range", ["1d"])[0] or "1d"))
                if res.get("ok"):
                    self._json_public(f"liqmap:{res['sym']}:{res['range']}", res, _PUBLIC_LIQ, PUBLIC_LIQ_MAX)
                else:
                    self._json(200, res)
                return
            # Не «/api/token»: этот адрес давно занят историей цены монеты, и
            # проверка подписки попадала туда — после перезахода подписка
            # всегда читалась как «нет».
            if path in ("/bonus", "/api/bonus"):
                self._json(200, bonus_state(self._user(qs)))
                return
            if path in ("/token-launch", "/api/token-launch"):
                self._json(200, token_state(self._user(qs)))
                return
            if path in ("/ref", "/api/ref"):
                self._json(200, ref_info(self._user(qs)))
                return
            if path in ("/digest", "/api/digest"):
                self._json(200, digest_list(self._user(qs)))
                return
            if path in ("/digest/translate", "/api/digest/translate"):
                try:
                    cid = int(qs.get("cid", ["0"])[0])
                except (TypeError, ValueError):
                    cid = 0
                lang = (qs.get("lang", [""])[0] or "")[:5]
                # Перевод ходит во внешний сервис — только для подписанных
                # запросов, чтобы им нельзя было пользоваться со стороны.
                if not self._user(qs):
                    self._json(401, {"ok": False, "error": "unauthorized"})
                    return
                self._json(200, digest_translate(cid, lang))
                return
            if path in ("/digest/comments", "/api/digest/comments"):
                try:
                    did = int(qs.get("id", ["0"])[0])
                    before = int(qs.get("before", ["0"])[0])
                except (TypeError, ValueError):
                    self._json(400, {"ok": False, "error": "bad_id"})
                    return
                self._json(200, digest_comments(self._user(qs), did, before))
                return
            if path in ("/unlocks", "/api/unlocks"):
                self._json(200, unlocks())
                return
            if path in ("/symbols", "/api/symbols"):
                rows = symbols()
                self._json(200, {"ok": bool(rows), "items": rows})
                return
            if path in ("/big", "/api/big"):
                win = (qs.get("win", ["24h"])[0] or "24h").lower()
                hours = BIG_WINDOWS.get(win)
                if hours is None:
                    self._json(400, {"ok": False, "error": "bad_window"})
                    return
                self._json(200, big_trades(win, hours))
                return
            self._json(404, {"ok": False, "error": "not_found"})
        except Exception as e:
            self._fail(e, "GET")

    def do_POST(self):
        if self._shield():
            return
        try:
            u = urlparse(self.path)
            qs = parse_qs(u.query)
            path = u.path.rstrip("/") or "/"
            if not self._keyed():
                self._body()
                self._json(403, {"ok": False, "error": "forbidden"})
                return
            if not _limiter.allow(self._rate_key(qs)):
                self._body()
                self._json(429, {"ok": False, "error": "rate_limit"})
                return
            chat = self._user(qs)
            # Тело читаем всегда: иначе непрочитанные байты остаются в сокете
            # и портят следующий запрос на том же keep-alive соединении.
            body = self._body(CHART_SNAP_MAX if path == "/api/chart/snap" else 0)
            if path == "/api/klines-hl":   # свечи графика — открыты всем, как сам график
                code, out = klines_hl(body)
                self._json(code, out)
                return
            if not chat:
                self._json(401, {"ok": False, "error": "unauthorized"})
                return
            if path == "/api/chart/snap":
                self._json(200, chart_snap(chat, body))
                return
            if path in ("/api/owner/autotrade/start", "/api/owner/autotrade/stop"):
                if _owner_or_404(self, chat, path):
                    self._json(200, autotrade.start_cmd() if path.endswith("/start")
                               else autotrade.stop_cmd())
                return
            if path in ("/api/owner/autotrade/bitget/start", "/api/owner/autotrade/bitget/stop"):
                if _owner_or_404(self, chat, path):   # портфель элитного трейдера Bitget (14–15.12.2026) — свой «Старт»/«Стоп»
                    self._json(200, autotrade.bitget_cmd(path.endswith("/start")))
                return
            # Счета друзей (владелец): ключ OKX друга — только во входящий файл
            # службы (wt_autotrade.account_add); в журнал и в ответ — не попадает.
            acct_cmd = {"/api/owner/autotrade/accounts/add": lambda b: autotrade.account_add(b),
                        "/api/owner/autotrade/accounts/key": lambda b: autotrade.account_key(b),
                        "/api/owner/autotrade/accounts/start": lambda b: autotrade.account_switch(b, True),
                        "/api/owner/autotrade/accounts/stop": lambda b: autotrade.account_switch(b, False),
                        "/api/owner/autotrade/accounts/remove": lambda b: autotrade.account_remove(b),
                        "/api/owner/autotrade/accounts/start_all": lambda _b: autotrade.account_switch_all(True),
                        "/api/owner/autotrade/accounts/stop_all": lambda _b: autotrade.account_switch_all(False)}.get(path)
            if acct_cmd:
                if _owner_or_404(self, chat, path):
                    self._json(200, acct_cmd(body))
                return
            # Сохранённые трейдеры (торгуем только с ними) — добавить из отобранных и удалить,
            # бан кандидата и снятие бана — только владелец.
            kept_cmd = {"/api/owner/autotrade/kept/add": lambda b: autotrade.kept_add(b),
                        "/api/owner/autotrade/kept/remove": lambda b: autotrade.kept_remove(b),
                        "/api/owner/autotrade/kept/ban": lambda b: autotrade.kept_ban(b),
                        "/api/owner/autotrade/kept/unban": lambda b: autotrade.kept_unban(b)}.get(path)
            if kept_cmd:
                if _owner_or_404(self, chat, path):
                    self._json(200, kept_cmd(body))
                return
            dg = {"/api/digest/like": "like", "/api/digest/comment": "comment",
                  "/api/digest/uncomment": "uncomment", "/api/digest/view": "view",
                  "/api/digest/notify": "notify"}.get(path)
            if dg:
                # Отказ (часто, ссылка, лимит) — тоже 200: приложению нужна
                # причина, а на ошибочный код оно видит только «нет ответа».
                res = digest_act(self._user_full(qs), dg, body)
                self._json(200, res)
                return
            if path == "/api/chart/state":
                self._json(200, chart_state_put(chat, body))
                return
            if path == "/api/etfwatch":
                # Включить — только с Премиумом; выключить — всегда.
                if body.get("on") is True and not chat_premium(chat):
                    self._json(200, {"ok": False, "error": "premium"})
                    return
                self._json(200, etfd_set(chat, body))
                return
            pxa = {"/api/pxalert/add": pxa_add, "/api/pxalert/move": pxa_move, "/api/pxalert/del": pxa_del}.get(path)
            if pxa:
                if path == "/api/pxalert/add" and not chat_premium(chat):
                    self._json(200, {"ok": False, "error": "premium"})
                    return
                self._json(200, pxa(chat, body))
                return
            # Сервисный аккаунт Премиум не покупает и не получает бонусами.
            if is_service(chat) and (path.startswith("/api/pay/") or path.startswith("/api/bonus/")):
                self._json(200, {"ok": False, "error": "service"})
                return
            if path == "/api/bonus/partner":
                self._json(200, partner_join(chat, str(body.get("handle") or "")[:40]))
                return
            if path == "/api/bonus/exchange":
                u = self._user_full(qs)
                who = ("@" + u["username"]) if u.get("username") else " ".join(
                    x for x in (u.get("first", ""), u.get("last", "")) if x)
                self._json(200, exch_submit(chat, str(body.get("ex") or ""), str(body.get("uid") or "")[:40], who[:64]))
                return
            if path in ("/api/bonus/open", "/api/bonus/claim"):
                self._json(200, bonus_act(chat, str(body.get("kind") or ""), path.rsplit("/", 1)[-1]))
                return
            if path == "/api/token-launch/notify":
                self._json(200, token_state(chat, bool(body.get("on"))))
                return
            if path == "/api/ev":
                ev = str(body.get("ev") or "")
                if ev in FUNNEL_FROM_APP:
                    track(chat, ev, str(body.get("src") or "")[:24])
                self._json(200, {"ok": True})
                return
            if path in ("/api/pay/stars", "/api/pay/usdt", "/api/pay/check", "/api/pay/jetton"):
                lang = (body.get("lang") or "en")[:5]
                if path in ("/api/pay/stars", "/api/pay/usdt"):
                    track(chat, "checkout", path.rsplit("/", 1)[-1] + "_" + str(body.get("plan") or "m")[:5])
                plan = str(body.get("plan") or "m")
                if path == "/api/pay/stars":
                    res = pay_stars(chat, lang, plan)
                elif path == "/api/pay/usdt":
                    res = pay_usdt(chat, plan)
                elif path == "/api/pay/jetton":
                    res = pay_jetton(str(body.get("owner") or ""))
                else:
                    res = pay_check(chat)
                    if res.get("plan") == "premium":
                        # Подписка только что включилась — старая выгрузка
                        # человека показывала бы замок ещё полминуты.
                        boot_drop(chat)
                self._json(200 if res.get("ok") else 400, res)
                return
            kind = {
                "/api/wallets": "add",
                "/api/wallets/remove": "remove",
                # «Сделать основным» убрано — правило владельца 19.12.2026: «функция сделать
                # основным давно не нужна», «убери и обработчик основного кошелька на сервере».
                "/api/wallets/rename": "rename",
                "/api/threshold": "threshold",
                "/api/lang": "lang",
                "/api/alerts/seen": "alerts_seen",
                "/api/alerts/mode": "alerts_mode",
                "/api/forget": "forget",
            }.get(path)
            if not kind:
                self._json(404, {"ok": False, "error": "not_found"})
                return
            res = mutate(chat, kind, body)
            if kind == "add" and res.get("ok"):
                track(chat, "wallet")
            # Данные человека изменились — старая выгрузка больше не годится,
            # и следующий ответ должен собираться заново, а не из памяти.
            boot_drop(chat)
            # После удаления bootstrap не зовём: он завёл бы пользователя
            # заново той же строкой INSERT OR IGNORE, и «удалено» оказалось
            # бы неправдой.
            if res.get("ok") and kind != "forget":
                # Через кэш, а не мимо: сборка всё равно нужна, и пусть
                # следующее «обновить» заберёт её готовой, а не повторит.
                res = {**res, **bootstrap_cached(chat)}
            self._json(200 if res.get("ok") else 400, res)
        except shield.BodyError as e:
            # Тело не прочитано — соединение дальше не годится.
            self.close_connection = True
            self._json(e.code, {"ok": False, "error": e.error})
        except Exception as e:
            self._fail(e, "POST")


def main():
    # Без токена подпись не проверяется, а значит любой запрос анонимен и
    # мини-апп бесполезен. Раньше служба в этом случае тихо поднималась и
    # пускала всех.
    if not BOT_TOKEN:
        sys.stderr.write("[api] WHALE_TG_TOKEN не задан — запуск отменён\n")
        raise SystemExit(1)
    if not API_KEY:
        sys.stderr.write("[api] WHALE_API_KEY не задан: порт принимает запросы в обход nginx\n")
    if not ALLOWED_ORIGINS:
        sys.stderr.write("[api] WHALE_API_ORIGIN пуст: обращения из браузера напрямую будут отклонены\n")
    print(
        f"[api] ws={WS_DIR} db={DB} db_ok={os.path.isfile(DB)} "
        f"hl={HL_DB} hl_ok={os.path.isfile(HL_DB)} listen={HOST}:{PORT} "
        f"origins={len(ALLOWED_ORIGINS)} rpm={RATE_LIMIT_RPM} key={'yes' if API_KEY else 'no'}",
        flush=True,
    )
    wire()
    threading.Thread(target=warmup, daemon=True).start()
    threading.Thread(target=refresher, daemon=True).start()
    threading.Thread(target=_bonus_loop, daemon=True).start()
    threading.Thread(target=pxa_loop, daemon=True).start()
    threading.Thread(target=etfd_loop, daemon=True).start()
    # Какие функции едят процессор и сколько своей памяти у службы — строкой в
    # журнал раз в час (проверка сервера 19.12.2026: память росла, виновника снаружи не видно).
    wt_load.start()
    old_tables_drop()
    httpd = shield.ShieldServer((HOST, PORT), Handler)
    tls = shield.tls_wrap(httpd)
    sys.stderr.write(f"[api] щит: тело ≤ {shield.MAX_BODY} Б, соединений ≤ {shield.MAX_CONN}, "
                     f"тайм-аут {shield.CONN_TIMEOUT:g} с, TLS {'да' if tls else 'нет'}\n")
    httpd.serve_forever()


if __name__ == "__main__":
    main()
